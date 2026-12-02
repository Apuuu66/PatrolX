"""真实包 KPI v8 隔离验收 harness。

工具只在仓库外现场复制输入、建立独立输出与 SQLite，并在运行前后核对包
SHA-256。摘要只保留可重复事实；运行耗时单独作为易变字段参与导出但不参与
黄金期望比对。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections import Counter
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core import run_lock
from app.core.config import settings

SUMMARY_SCHEMA_VERSION = "patrolx.kpi.harness.v1/1"


class HarnessError(RuntimeError):
    """真实包验收输入、运行结果、SHA 或黄金期望校验失败。"""


@dataclass(frozen=True, slots=True)
class HarnessRunResult:
    """一次验收运行的稳定结果定位信息。"""

    task_id: str
    input_package: Path
    output_root: Path
    summary_path: Path
    package_sha256: str
    summary: dict[str, Any]
    duration_ms: int


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.tmp")
    try:
        with staging.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HarnessError(f"JSON 文件不可读: {path}") from exc
    if not isinstance(payload, dict):
        raise HarnessError(f"JSON 文件必须是对象: {path}")
    return payload


@contextmanager
def _isolated_runtime_settings(runtime_root: Path):
    """临时切换全局运行目录；退出时恢复调用方现场。"""
    fields = {
        "uploads_dir": runtime_root / "input",
        "output_dir": runtime_root / "output",
        "sqlite_path": runtime_root / "db" / "patrolx.db",
    }
    original = {key: getattr(settings, key) for key in fields}
    for key, value in fields.items():
        setattr(settings, key, value)
    try:
        yield
    finally:
        for key, value in original.items():
            setattr(settings, key, value)


def _assert_outside_repo(runtime_root: Path) -> Path:
    resolved = runtime_root.resolve()
    repo = _repo_root()
    if resolved == repo or repo in resolved.parents:
        raise HarnessError(f"验收现场必须位于仓库外: {resolved}")
    return resolved


def _stable_summary(summary: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(summary)
    payload.pop("duration_ms", None)
    return payload


def _result(task: Any) -> Any:
    system = getattr(task, "system", None)
    if system is None:
        raise HarnessError("任务缺少系统巡检结果")
    for result in system.rules:
        if result.code == "kpi.measurement_units":
            return result
    raise HarnessError("任务缺少 kpi.measurement_units 结果")


def _missed_columns(columns: list[Mapping[str, Any]]) -> list[dict[str, str]]:
    missed: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for column in columns:
        if column.get("matched_metric_resource_id"):
            continue
        key = (str(column.get("source_column_key", "")), str(column.get("raw_header", "")))
        if key in seen:
            continue
        seen.add(key)
        missed.append({"source_column_key": key[0], "raw_header": key[1]})
    missed.sort(key=lambda item: (item["source_column_key"], item["raw_header"]))
    return missed


def _unit_summary(snapshot: Mapping[str, Any], result_counts: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    payload: list[dict[str, Any]] = []
    for unit in snapshot.get("units", []):
        if not isinstance(unit, Mapping):
            raise HarnessError("KPI v8 快照单元结构非法")
        columns = unit.get("columns", [])
        if not isinstance(columns, list):
            raise HarnessError("KPI v8 快照指标列结构非法")
        matched = sum(
            1 for column in columns if isinstance(column, Mapping) and column.get("matched_metric_resource_id")
        )
        unit_id = str(unit.get("unit_id", ""))
        unit_result_counts = result_counts.get(unit_id, {})
        payload.append(
            {
                "unit_id": unit_id,
                "code": unit.get("code"),
                "columns_total": len(columns),
                "discovered_metric_columns": sum(
                    isinstance(column, Mapping) and column.get("match_state") == "discovered" for column in columns
                ),
                "resource_hits_total": matched,
                "resource_directory_hit_rate": round(matched / len(columns), 6) if columns else 0.0,
                "missed_columns": _missed_columns(columns),
                "candidate_files_total": len(unit.get("candidate_files", [])),
                "evaluated_files_total": len(unit.get("evaluated_files", [])),
                "objects_total": len(unit.get("objects", [])),
                "metrics_total": unit_result_counts.get("metrics_total", 0),
                "needs_attention_total": unit_result_counts.get("needs_attention_total", 0),
                "errors_total": len(unit.get("errors", [])),
            }
        )
    payload.sort(key=lambda item: item["unit_id"])
    return payload


def _result_counts(task_root: Path, snapshot: Mapping[str, Any]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {
        str(unit.get("unit_id")): {"metrics_total": 0, "needs_attention_total": 0}
        for unit in snapshot.get("units", [])
        if isinstance(unit, Mapping)
    }
    summary_path = task_root / "kpi_v8" / "summary.json"
    if not summary_path.is_file():
        return counts
    result_summary = _read_json(summary_path)
    for unit in result_summary.get("units", []):
        if not isinstance(unit, Mapping):
            raise HarnessError("KPI v8 摘要单元结构非法")
        unit_id = str(unit.get("unit_id"))
        counts[unit_id] = {
            "metrics_total": int(unit.get("metrics_total", 0)),
            "needs_attention_total": int(unit.get("needs_attention_total", 0)),
        }
    return counts


def _build_summary(
    task: Any,
    task_root: Path,
    *,
    package_name: str,
    package_sha256: str,
    product: str,
    duration_ms: int,
) -> dict[str, Any]:
    snapshot_path = task_root / "kpi_v8" / "snapshot.json"
    if not snapshot_path.is_file():
        raise HarnessError(f"KPI v8 快照不存在: {snapshot_path}")
    snapshot = _read_json(snapshot_path)
    result = _result(task)
    result_counts = _result_counts(task_root, snapshot)
    units = _unit_summary(snapshot, result_counts)
    stats = snapshot.get("stats", {})
    if not isinstance(stats, Mapping):
        raise HarnessError("KPI v8 快照统计结构非法")

    files = snapshot.get("files", [])
    if not isinstance(files, list):
        raise HarnessError("KPI v8 快照文件结构非法")
    skipped_files = [
        item for item in files if isinstance(item, Mapping) and item.get("status") not in {None, "matched"}
    ]
    skip_reasons = Counter(
        str(item.get("reason") or item.get("status"))
        for item in skipped_files
        if item.get("reason") or item.get("status")
    )

    metadata = getattr(result, "metadata", {})
    kpi_counts = metadata.get("kpi_v8_summary", {}).get("counts", {}) if isinstance(metadata, dict) else {}
    kpi_summary_path = task_root / "kpi_v8" / "summary.json"
    kpi_summary_counts: Mapping[str, Any] = {}
    if kpi_summary_path.is_file():
        kpi_summary = _read_json(kpi_summary_path)
        kpi_summary_counts = kpi_summary.get("counts", {})
        if not isinstance(kpi_summary_counts, Mapping):
            raise HarnessError("KPI v8 摘要统计结构非法")
    if "metric_results_total" in kpi_counts:
        metric_results_total = kpi_counts["metric_results_total"]
    else:
        metric_results_total = kpi_summary_counts.get(
            "metric_results_total",
            getattr(result, "metadata", {}).get("metric_result_count", 0),
        )
    needs_attention_total = kpi_counts.get(
        "needs_attention_total",
        sum(int(item["needs_attention_total"]) for item in units),
    )
    summary: dict[str, Any] = {
        "schema_version": SUMMARY_SCHEMA_VERSION,
        "package_name": package_name,
        "package_sha256": package_sha256,
        "product": product,
        "task_id": task.task_id,
        "task_status": task.status.value,
        "kpi_status": result.status.value,
        "kpi_skip_reason": result.skip_reason,
        "kpi_rule_version": _rule_version(result),
        "snapshot_sha256": snapshot.get("snapshot_sha256"),
        "config_version": snapshot.get("config_version"),
        "counts": {
            "units_total": len(units),
            "metrics_total": stats.get("columns_total", sum(item["columns_total"] for item in units)),
            "metric_results_total": int(metric_results_total or 0),
            "objects_total": stats.get("objects_total", sum(item["objects_total"] for item in units)),
            "needs_attention_total": int(needs_attention_total or 0),
            "skipped_files_total": len(skipped_files),
        },
        "skip_reasons": dict(sorted(skip_reasons.items())),
        "units": units,
        "duration_ms": int(duration_ms),
    }
    return summary


def _rule_version(result: Any) -> str:
    """从冻结规则实现读取版本，RuleResult 契约本身不含版本。"""
    from app.inspectors.registry import registry

    return registry.get(result.code).rule_version


def _verify_package_sha(original: Path, copied: Path, expected_original: str, expected_copied: str) -> None:
    actual_original = sha256_file(original)
    actual_copied = sha256_file(copied)
    if actual_original != expected_original:
        raise HarnessError(f"原始包运行后 SHA-256 不一致: {original}")
    if actual_copied != expected_copied:
        raise HarnessError(f"复制包运行后 SHA-256 不一致: {copied}")


def run_real_package(
    package: Path,
    runtime_root: Path,
    *,
    product: str = "UMF",
    golden: Mapping[str, Any] | Path | None = None,
) -> HarnessRunResult:
    """在仓库外隔离运行真实包并导出可重复验收摘要。"""
    resolved_package = package.expanduser().resolve()
    if not resolved_package.is_file():
        raise HarnessError(f"输入包不存在: {resolved_package}")
    resolved_runtime = _assert_outside_repo(runtime_root)
    repo_root = _repo_root()

    with run_lock.run_lock(repo_root):
        input_dir = resolved_runtime / "input"
        output_root = resolved_runtime / "output"
        verification_dir = resolved_runtime / "verification"
        for directory in (input_dir, output_root, resolved_runtime / "db", verification_dir):
            directory.mkdir(parents=True, exist_ok=True)

        package_sha256 = sha256_file(resolved_package)
        copied_package = input_dir / resolved_package.name
        shutil.copyfile(resolved_package, copied_package)
        copied_sha256 = sha256_file(copied_package)
        if copied_sha256 != package_sha256:
            raise HarnessError(f"复制包 SHA-256 不一致: {copied_package}")

        task_id = f"task-verify-{package_sha256[:16]}"
        started_ns = time.monotonic_ns()
        with _isolated_runtime_settings(resolved_runtime):
            _configure_runtime(product)
            task = _run_task(
                copied_package,
                task_id=task_id,
                customer={"product": product},
                output_root=output_root,
            )
        duration_ms = (time.monotonic_ns() - started_ns) // 1_000_000
        _verify_package_sha(resolved_package, copied_package, package_sha256, copied_sha256)

        if task.status.value != "completed":
            raise HarnessError(f"真实包巡检未完成: status={task.status.value}")
        task_root = output_root / task.task_id
        summary = _build_summary(
            task,
            task_root,
            package_name=resolved_package.name,
            package_sha256=package_sha256,
            product=product.strip().upper(),
            duration_ms=duration_ms,
        )
        summary_path = verification_dir / "harness-summary.json"

        expected_golden = golden
        if isinstance(expected_golden, Path):
            expected_golden = _read_json(expected_golden)
        if expected_golden is not None and _stable_summary(summary) != _stable_summary(expected_golden):
            raise HarnessError("黄金期望不一致")
        if summary_path.is_file():
            previous = _read_json(summary_path)
            if previous.get("package_sha256") == package_sha256:
                previous_stable = _stable_summary(previous)
                current_stable = _stable_summary(summary)
                if previous_stable != current_stable:
                    raise HarnessError("两次运行摘要不一致")

        _atomic_json(summary_path, summary)
        return HarnessRunResult(
            task_id=task_id,
            input_package=copied_package,
            output_root=output_root,
            summary_path=summary_path,
            package_sha256=package_sha256,
            summary=summary,
            duration_ms=duration_ms,
        )


def _configure_runtime(product: str) -> None:
    """初始化隔离库并显式归属业务规则，避免继承宿主机配置。"""
    from app.models.db import init_db
    from app.services import rule_network_assignments
    from app.services.auth import AuthSession

    init_db()
    from app.inspectors.registry import registry
    from app.models import kpi_v6 as kpi_schemas

    registry.load_all()
    actor = AuthSession(token="harness-runtime-admin", username="harness-runtime-admin", role="admin")
    assignments = rule_network_assignments.list_rule_assignments(actor=actor, page=1, page_size=200).items
    current = {item.rule_code: item for item in assignments}
    for rule in (item for item in registry.all() if not item.hidden):
        item = current[rule.code]
        rule_network_assignments.update_rule_assignment(
            rule.code,
            kpi_schemas.KpiRuleAssignmentPatchRequestV6(
                expected_revision=item.revision,
                network_element_types=[product],
                confirm_unassign=False,
            ),
            actor=actor,
        )


def _run_task(package: Path, **kwargs: Any) -> Any:
    """隔离 wrapper 便于测试注入 SHA 破坏与运行失败。"""
    from app.cli import run_task

    return run_task(package, **kwargs)


__all__ = [
    "SUMMARY_SCHEMA_VERSION",
    "HarnessError",
    "HarnessRunResult",
    "run_real_package",
    "sha256_file",
]
