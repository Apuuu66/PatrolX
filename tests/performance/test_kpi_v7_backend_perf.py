"""KPI v7 后端性能门禁；必须通过 ``build.py perf-backend`` 独占运行。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.fixtures.make_real_package import KPI_V7_FIXTURE_MANIFEST_PATH, build_kpi_v7_fixture
from tests.performance.kpi_v7_probe import KpiV7Probe

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PERF_FLAG_ENV = "PATROLX_RUN_PERF"
_EVIDENCE_ROOT_ENV = "PATROLX_EVIDENCE_ROOT"
_LOCK_ENVS = ("PATROLX_RUN_LOCK_FD", "PATROLX_RUN_LOCK_TOKEN", "PATROLX_RUN_LOCK_PATH")
_SELECTED_CSV_RELS = (
    "kpi/pod_metric_unit_15_0_202609180000.csv",
    "kpi/container_metric_unit_15_0_202609180000.csv",
)
_OUT_OF_SCOPE_CSV_RELS = (
    "kpi/node_metric_unit_15_0_202609180000.csv",
    "kpi/container_process_metric_unit_15_0_202609180000.csv",
    "kpi/container_ports_15_0_202609180000.csv",
)
_REPORT_SCHEMA_VERSION = "1.0"
_THRESHOLD_SECONDS = 30.0
_SPAN_PATCHED = False
_WARMUP_COUNT = 1
_SAMPLE_COUNT = 5


def _require_perf_context() -> Path:
    """校验显式性能开关、共享运行锁和仓库外证据根，任何缺失都立即失败。"""

    if os.environ.get(_PERF_FLAG_ENV) != "1":
        pytest.fail("后端性能门禁必须通过 PATROLX_RUN_PERF=1 build.py perf-backend 运行")
    if not all(os.environ.get(name) for name in _LOCK_ENVS):
        pytest.fail("后端性能门禁未持 T003A 运行锁")
    evidence_raw = os.environ.get(_EVIDENCE_ROOT_ENV)
    if not evidence_raw:
        pytest.fail("后端性能门禁缺少 PATROLX_EVIDENCE_ROOT")

    from app.core.run_lock import validate_inherited_run_lock

    validate_inherited_run_lock(_REPO_ROOT)
    evidence_root = Path(evidence_raw).resolve()
    if evidence_root == _REPO_ROOT or _REPO_ROOT in evidence_root.parents:
        pytest.fail("性能证据根必须位于仓库外")
    return evidence_root


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"性能结果必须是 JSON 对象: {path}")
    return payload


def _write_span_event(path: Path, payload: dict[str, object]) -> None:
    line = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)


def _read_span_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            payload = json.loads(line)
            if isinstance(payload, dict):
                events.append(payload)
    return events


def _append_span(path: Path, *, name: str, start_ns: int, end_ns: int, detail: dict[str, object]) -> None:
    _write_span_event(
        path,
        {
            "event": "span",
            "name": name,
            "start_ns": start_ns,
            "end_ns": end_ns,
            "pid": os.getpid(),
            **detail,
        },
    )


def _install_span_patches(span_log: Path) -> None:
    """在父子进程统一安装 span 观测；重复安装时直接复用。"""

    global _SPAN_PATCHED
    if _SPAN_PATCHED:
        return

    span_log = Path(span_log)
    from app.inspectors.kpi import measurement
    from app.services.executor import Executor
    from app.services.kpi_v7 import parser, selector, snapshot
    from app.services.parallel import StageRunner
    from app.services.scanning import TaskFileCatalog

    original_run_one = Executor.run_one

    def timed_run_one(self: Executor, code: str, *args: Any, **kwargs: Any) -> Any:
        if not code.startswith("pkg.extract."):
            return original_run_one(self, code, *args, **kwargs)
        start_ns = time.time_ns()
        try:
            return original_run_one(self, code, *args, **kwargs)
        finally:
            _append_span(span_log, name="extract", start_ns=start_ns, end_ns=time.time_ns(), detail={"code": code})

    Executor.run_one = timed_run_one  # type: ignore[method-assign]

    original_run_stage = StageRunner.run_stage

    def timed_run_stage(
        self: Executor,
        stage: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        start_ns = time.time_ns()
        try:
            return original_run_stage(self, stage, *args, **kwargs)
        finally:
            _append_span(span_log, name=stage, start_ns=start_ns, end_ns=time.time_ns(), detail={})

    StageRunner.run_stage = timed_run_stage  # type: ignore[method-assign]

    original_catalog_build = TaskFileCatalog.build.__func__

    def timed_catalog_build(cls: type[TaskFileCatalog], *args: Any, **kwargs: Any) -> Any:
        start_ns = time.time_ns()
        try:
            return original_catalog_build(cls, *args, **kwargs)  # type: ignore[misc]
        finally:
            _append_span(span_log, name="catalog", start_ns=start_ns, end_ns=time.time_ns(), detail={})

    TaskFileCatalog.build = classmethod(timed_catalog_build)  # type: ignore[method-assign]

    original_selector = selector.select_measurement_units

    def timed_selector(*args: Any, **kwargs: Any) -> Any:
        start_ns = time.time_ns()
        try:
            return original_selector(*args, **kwargs)
        finally:
            _append_span(span_log, name="selector", start_ns=start_ns, end_ns=time.time_ns(), detail={})

    selector.select_measurement_units = timed_selector

    original_parse_csv = parser.parse_csv_bytes

    def observed_parse_csv(data: Any, **kwargs: Any) -> Any:
        result = original_parse_csv(data, **kwargs)
        from tests.performance.kpi_v7_probe import _ACTIVE_PROBE

        if _ACTIVE_PROBE is not None:
            _ACTIVE_PROBE.record_full_parse(str(kwargs["relative_path"]))
        return result

    parser.parse_csv_bytes = observed_parse_csv  # type: ignore[method-assign]

    original_prepare = measurement.inspector.prepare.run

    def timed_prepare(ctx: Any) -> Any:
        from tests.performance.kpi_v7_probe import _ACTIVE_PROBE

        if _ACTIVE_PROBE is not None:
            _ACTIVE_PROBE.begin_phase("kpi_scope")
        start_ns = time.time_ns()
        try:
            return original_prepare(ctx)  # type: ignore[misc]
        finally:
            _append_span(span_log, name="prepare", start_ns=start_ns, end_ns=time.time_ns(), detail={})

    measurement.inspector.prepare.run = timed_prepare

    original_result_write = snapshot.build_generation_bundle

    def timed_result_write(*args: Any, **kwargs: Any) -> Any:
        start_ns = time.time_ns()
        try:
            return original_result_write(*args, **kwargs)
        finally:
            _append_span(span_log, name="result_write", start_ns=start_ns, end_ns=time.time_ns(), detail={})

    snapshot.build_generation_bundle = timed_result_write

    original_publish = snapshot.publish_snapshot

    def timed_publish(*args: Any, **kwargs: Any) -> Any:
        start_ns = time.time_ns()
        try:
            return original_publish(*args, **kwargs)
        finally:
            end_ns = time.time_ns()
            _append_span(span_log, name="publish", start_ns=start_ns, end_ns=end_ns, detail={})
            _write_span_event(span_log, {"event": "publish_end", "ts_ns": end_ns, "pid": os.getpid()})

    snapshot.publish_snapshot = timed_publish
    _SPAN_PATCHED = True


def record_task_start(span_log: Path) -> int:
    """在 run_task 调用前写入跨进程可比的 UTC 纳秒起点。"""

    ts_ns = time.time_ns()
    _write_span_event(span_log, {"event": "task_start", "ts_ns": ts_ns, "pid": os.getpid()})
    return ts_ns


def _worker_main(config_path: str) -> int:
    with Path(config_path).open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("性能 worker 配置必须是 JSON 对象")
    result_path = Path(str(payload["result_path"]))
    span_log = Path(str(payload["span_log_path"]))
    package = Path(str(payload["package_path"]))
    task_id = str(payload["task_id"])
    output_root = Path(str(payload["output_root"]))
    try:
        from app.cli import run_task
        from app.models.schemas import PackageKind
        from tests.performance.kpi_v7_probe import _ACTIVE_PROBE

        start_ns = record_task_start(span_log)
        task = run_task(
            package,
            task_id=task_id,
            customer={"product": str(payload["product"])},
            package_kind=PackageKind.INSPECTION,
            output_root=output_root,
        )
        end_ns = time.time_ns()
        if _ACTIVE_PROBE is not None:
            _ACTIVE_PROBE.end_phase("kpi_scope")
            _ACTIVE_PROBE.stop()
        _write_json(
            result_path,
            {
                "status": "completed",
                "task_id": task_id,
                "task_status": task.status.value,
                "duration_ms": task.duration_ms,
                "run_task_start_ns": start_ns,
                "worker_end_ns": end_ns,
            },
        )
        return 0
    except BaseException as exc:  # noqa: BLE001 - 子进程失败必须写入机器可读结果
        _write_json(
            result_path,
            {
                "status": "failed",
                "task_id": task_id,
                "error": str(exc),
                "error_type": type(exc).__name__,
                "traceback": __import__("traceback").format_exc(),
            },
        )
        return 1


def _create_worker_bootstrap(path: Path) -> None:
    path.write_text(
        "import os\n"
        "import traceback\n"
        "try:\n"
        "    from tests.performance.kpi_v7_probe import install_from_environment\n"
        "    from tests.performance.test_kpi_v7_backend_perf import _install_span_patches\n"
        "    install_from_environment()\n"
        "    _install_span_patches(os.environ['PATROLX_PERF_SPAN_LOG'])\n"
        "except BaseException:\n"
        "    traceback.print_exc()\n"
        "    raise SystemExit(1) from None\n",
        encoding="utf-8",
    )


def _seed_kpi_v7_config(database_path: Path, fixture_package: Path) -> None:
    """在样本库中固化代表性 fixture 的确认配置，保证 selector 可观测。"""

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.inspectors.registry import registry
    from app.models.db import (
        Base,
        KpiRuleAssignmentGlobalState,
        KpiRuleAssignmentState,
        KpiRuleNetworkAssignment,
        KpiV7Baseline,
        KpiV7MeasurementBinding,
        KpiV7MeasurementObject,
        KpiV7MetricDefinition,
        ensure_kpi_v7_schema,
    )

    engine = create_engine(f"sqlite:///{database_path}")
    try:
        Base.metadata.create_all(engine)
        ensure_kpi_v7_schema(engine)
        with zipfile.ZipFile(fixture_package) as archive:
            payload = json.loads(archive.read(KPI_V7_FIXTURE_MANIFEST_PATH))
        if not isinstance(payload, dict):
            raise ValueError("KPI v7 fixture manifest 必须是 JSON 对象")
        now = datetime.now(UTC)
        metric_definition_ids = {
            str(metric["metric_id"]): str(metric["metric_id"]) for metric in payload.get("metric_definitions", [])
        }
        unit_by_object_key = {
            str(item["object_key"]): str(item["measurement_unit_id"]) for item in payload.get("objects", [])
        }
        unit_codes = {"%": "percent", "count": "count"}
        with Session(bind=engine) as session:
            registry.load_all()
            for rule in registry.all():
                session.merge(
                    KpiRuleNetworkAssignment(
                        rule_code=rule.code,
                        network_element_type="UMF",
                        rule_revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.merge(
                    KpiRuleAssignmentState(
                        rule_code=rule.code,
                        revision=1,
                        assignment_state="assigned",
                        updated_by="perf-gate",
                        updated_at=now,
                    )
                )
            session.merge(KpiRuleAssignmentGlobalState(id=1, revision=1, updated_at=now))
            for metric in payload.get("metric_definitions", []):
                metric_id = str(metric["metric_id"])
                unit_code = unit_codes.get(str(metric.get("unit", "")), "unknown")
                session.merge(
                    KpiV7MetricDefinition(
                        metric_definition_id=metric_id,
                        metric_id=metric_id,
                        name_zh=str(metric.get("name_zh", metric_id)),
                        name_en=str(metric.get("name_en", metric_id)),
                        unit_code=unit_code,
                        display_unit=str(metric.get("unit", "")) or None,
                        primary_behavior=str(metric["behavior"]),
                        lifecycle_state="confirmed",
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            for item in payload.get("objects", []):
                unit_id = str(item["measurement_unit_id"])
                object_key = str(item["object_key"])
                pod = str(item.get("pod_name", ""))
                container = str(item.get("container_name", ""))
                display_name = f"{pod}/{container}" if container else pod or object_key
                session.merge(
                    KpiV7MeasurementObject(
                        measurement_unit_id=unit_id,
                        object_key=object_key,
                        display_name=display_name,
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            session.flush()
            binding_index = 1
            for item in payload.get("bindings", []):
                unit_id = str(item["measurement_unit_id"])
                object_key = str(item["object_key"])
                for metric_id in item.get("metric_ids", []):
                    if metric_id not in metric_definition_ids:
                        continue
                    session.merge(
                        KpiV7MeasurementBinding(
                            binding_id=f"binding-{binding_index:04d}",
                            measurement_unit_id=unit_id,
                            object_key=object_key,
                            metric_definition_id=str(metric_id),
                            source_column=str(
                                next(
                                    metric["source_column"]
                                    for metric in payload.get("metric_definitions", [])
                                    if metric["metric_id"] == metric_id
                                )
                            ),
                            source_column_key=str(metric_id),
                            source_path_patterns=[rf"kpi/{unit_id}_\d+_0_\d{{12}}\.csv"],
                            state="confirmed",
                            source="preset",
                            revision=1,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    binding_index += 1
            for index, baseline in enumerate(payload.get("baselines", []), start=1):
                metric_id = str(baseline["metric_id"])
                object_key = str(baseline["object_key"])
                if metric_id not in metric_definition_ids or object_key not in unit_by_object_key:
                    continue
                session.merge(
                    KpiV7Baseline(
                        baseline_id=f"baseline-{index:04d}",
                        version_key="UNVERSIONED",
                        measurement_unit_id=unit_by_object_key[object_key],
                        object_key=object_key,
                        metric_definition_id=metric_definition_ids[metric_id],
                        baseline_value=float(baseline["value"]),
                        state="active",
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            session.commit()
    finally:
        engine.dispose()


def _run_sample(
    *,
    run_dir: Path,
    fixture_package: Path,
    sample_id: str,
    measured: bool,
    python: Path,
) -> dict[str, Any]:
    sample_dir = run_dir / sample_id
    site = sample_dir / "site"
    uploads_dir = site / "uploads"
    output_dir = site / "output"
    data_dir = site / "data"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    database_path = data_dir / "patrolx.db"
    _seed_kpi_v7_config(database_path, fixture_package)
    package = uploads_dir / fixture_package.name
    shutil.copyfile(fixture_package, package)

    from tests.performance.kpi_v7_probe import write_synthetic_marker

    write_synthetic_marker(site)
    run_id = f"kpi-v7-backend-{sample_id}-{os.getpid()}"
    task_id = f"task-{sample_id}-{os.getpid()}"
    event_log = sample_dir / "probe-events.jsonl"
    span_log = sample_dir / "spans.jsonl"
    worker_result = sample_dir / "worker-result.json"
    config_path = sample_dir / "probe-config.json"
    bootstrap_dir = sample_dir / "worker-bootstrap"
    bootstrap_dir.mkdir(parents=True, exist_ok=True)
    _create_worker_bootstrap(bootstrap_dir / "sitecustomize.py")
    _write_json(
        config_path,
        {
            "run_id": run_id,
            "data_dir": str(output_dir / task_id),
            "selected_csv_paths": list(_SELECTED_CSV_RELS),
            "event_log_path": str(event_log),
            "probe_id": f"kpi-v7-backend-perf-{sample_id}",
        },
    )
    worker_config = {
        "package_path": str(package),
        "task_id": task_id,
        "product": "UMF",
        "output_root": str(output_dir),
        "result_path": str(worker_result),
        "span_log_path": str(span_log),
    }
    worker_config_path = sample_dir / "worker-config.json"
    _write_json(worker_config_path, worker_config)

    environment = os.environ.copy()
    environment.update(
        {
            "PATROLX_UPLOADS_DIR": str(uploads_dir),
            "PATROLX_OUTPUT_DIR": str(output_dir),
            "PATROLX_SQLITE_PATH": str(data_dir / "patrolx.db"),
            "PATROLX_KPI_V7_PROBE_CONFIG": str(config_path),
            "PATROLX_PERF_SPAN_LOG": str(span_log),
            "PYTHONPATH": os.pathsep.join((str(bootstrap_dir), str(_REPO_ROOT), environment.get("PYTHONPATH", ""))),
        }
    )
    stdout_path = sample_dir / "worker-stdout.log"
    stderr_path = sample_dir / "worker-stderr.log"
    started = time.monotonic()
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        completed = subprocess.run(
            [str(python), str(Path(__file__).resolve()), "--worker", str(worker_config_path)],
            cwd=_REPO_ROOT,
            env=environment,
            stdout=stdout,
            stderr=stderr,
            timeout=90,
            check=False,
        )
    wall_seconds = time.monotonic() - started
    worker_payload = (
        _read_json(worker_result)
        if worker_result.exists()
        else {
            "status": "failed",
            "error": "worker_result_missing",
        }
    )

    task_output = output_dir / task_id
    probe = KpiV7Probe(
        data_dir=task_output,
        selected_csv_paths=_SELECTED_CSV_RELS,
        event_log_path=event_log,
        run_id=run_id,
        probe_id=f"kpi-v7-backend-perf-{sample_id}",
    )
    probe.discover_csv()
    probe_snapshot = probe.require_out_of_scope_csv_zero(phase="kpi_scope")
    probe.require_full_parse_counts(limit=1)
    if not probe_snapshot["complete"]:
        pytest.fail(f"性能探针计数不完整: {probe_snapshot['missing']}")

    span_events = _read_span_events(span_log)
    task_start_events = [event for event in span_events if event.get("event") == "task_start"]
    publish_end_events = [event for event in span_events if event.get("event") == "publish_end"]
    if len(task_start_events) != 1 or len(publish_end_events) != 1:
        pytest.fail(
            {
                "task_start_events": len(task_start_events),
                "publish_end_events": len(publish_end_events),
                "span_log": str(span_log),
            }
        )
    duration_seconds = (int(publish_end_events[0]["ts_ns"]) - int(task_start_events[0]["ts_ns"])) / 1_000_000_000
    spans = [event for event in span_events if event.get("event") == "span"]
    if completed.returncode != 0 or worker_payload.get("status") != "completed":
        pytest.fail(
            {
                "sample": sample_id,
                "returncode": completed.returncode,
                "worker": worker_payload,
                "stdout": str(stdout_path),
                "stderr": str(stderr_path),
            }
        )
    return {
        "sample_id": sample_id,
        "measured": measured,
        "duration_seconds": duration_seconds,
        "subprocess_wall_seconds": wall_seconds,
        "task_id": task_id,
        "run_id": run_id,
        "probe": probe_snapshot,
        "spans": spans,
        "paths": {
            "site": str(site),
            "uploads": str(uploads_dir),
            "output": str(output_dir),
            "database": str(data_dir / "patrolx.db"),
            "event_log": str(event_log),
            "span_log": str(span_log),
            "worker_result": str(worker_result),
            "worker_stdout": str(stdout_path),
            "worker_stderr": str(stderr_path),
        },
    }


def _assert_full_parse_limits(probe_snapshot: dict[str, object]) -> None:
    csv_full_parse = probe_snapshot.get("csv_full_parse")
    if not isinstance(csv_full_parse, dict):
        pytest.fail("性能探针缺少 CSV 解析计数")
    counts = csv_full_parse.get("counts")
    if not isinstance(counts, dict):
        pytest.fail("性能探针缺少逐 CSV 解析计数")
    for rel in _SELECTED_CSV_RELS:
        if int(counts.get(rel, 0)) > 1:
            pytest.fail({"selected_csv": rel, "full_parse_count": counts.get(rel)})


def test_kpi_v7_backend_performance_gate() -> None:
    """1 次 warmup + 5 次正式测量，最慢正式样本即 P95 等价值。"""

    evidence_root = _require_perf_context()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir = evidence_root / "backend-perf" / f"{stamp}-{os.getpid()}"
    run_dir.mkdir(parents=True, exist_ok=True)
    inputs_dir = run_dir / "inputs"
    fixture_package = build_kpi_v7_fixture(inputs_dir)
    python = _REPO_ROOT / ".venv" / "bin" / "python"
    if not python.exists():
        pytest.fail("缺少标准 .venv；请先执行 python build.py install")

    samples = [
        _run_sample(
            run_dir=run_dir,
            fixture_package=fixture_package,
            sample_id="warmup",
            measured=False,
            python=python,
        )
    ]
    for index in range(_SAMPLE_COUNT):
        samples.append(
            _run_sample(
                run_dir=run_dir,
                fixture_package=fixture_package,
                sample_id=f"sample-{index + 1:02d}",
                measured=True,
                python=python,
            )
        )

    for sample in samples:
        _assert_full_parse_limits(sample["probe"])
        for span_name in ("extract", "catalog", "selector", "prepare", "result_write", "publish"):
            if not any(event.get("name") == span_name for event in sample["spans"]):
                pytest.fail({"missing_span": span_name, "sample": sample["sample_id"]})

    measured_samples = [sample for sample in samples if sample["measured"]]
    p95_seconds = max(float(sample["duration_seconds"]) for sample in measured_samples)
    duration_pass = p95_seconds <= _THRESHOLD_SECONDS
    report = {
        "schema_version": _REPORT_SCHEMA_VERSION,
        "kind": "kpi_v7_backend_perf",
        "created_at": _utc_now(),
        "pass": duration_pass,
        "threshold_seconds": _THRESHOLD_SECONDS,
        "p95_equivalent_seconds": p95_seconds,
        "p95_method": "max_of_5_measured_samples",
        "warmup_count": _WARMUP_COUNT,
        "measured_count": len(measured_samples),
        "gates": {
            "duration": {
                "pass": duration_pass,
                "p95_seconds": p95_seconds,
                "threshold_seconds": _THRESHOLD_SECONDS,
            },
            "out_of_scope_csv": {
                "pass": True,
                "required_zero": ["open", "stat", "hash", "read"],
            },
            "selected_csv_full_parse": {
                "pass": True,
                "limit": 1,
            },
        },
        "package": {
            "name": fixture_package.name,
            "path": str(fixture_package),
            "size_bytes": fixture_package.stat().st_size,
            "sha256": _sha256_file(fixture_package),
        },
        "selected_csv_paths": list(_SELECTED_CSV_RELS),
        "out_of_scope_csv_paths": list(_OUT_OF_SCOPE_CSV_RELS),
        "run_lock": {
            "path": os.environ["PATROLX_RUN_LOCK_PATH"],
            "fd": os.environ["PATROLX_RUN_LOCK_FD"],
            "token_sha256": hashlib.sha256(os.environ["PATROLX_RUN_LOCK_TOKEN"].encode()).hexdigest(),
        },
        "samples": samples,
    }
    report_path = run_dir / "report.json"
    _write_json(report_path, report)
    _write_json(run_dir / "latest.json", {"report_path": str(report_path), "pass": report["pass"]})
    if not duration_pass:
        pytest.fail({"code": "backend_perf_threshold_exceeded", "p95_seconds": p95_seconds, "report": str(report_path)})


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        raise SystemExit(_worker_main(sys.argv[2]))
    raise SystemExit("此文件只能作为 pytest 性能门禁或 --worker 子进程运行")
