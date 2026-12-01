"""KPI v7 性能探针单元测试；全部使用临时目录中的合成数据。"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.performance.kpi_v7_probe import (
    COUNTER_NAMES,
    PROBE_ENV_VAR,
    KpiV7Probe,
    ProbeObservationError,
    ProbeViolation,
    SyntheticFixtureError,
    SyntheticKpiV7Site,
    install_from_environment,
    write_synthetic_marker,
)


def _counters(snapshot: dict[str, object]) -> dict[str, int]:
    counters = snapshot["counters"]
    assert isinstance(counters, dict)
    return {str(key): int(value) for key, value in counters.items()}


def test_snapshot_is_machine_readable_and_counts_each_access_kind(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        out_of_scope = synthetic_kpi_v7_site.out_of_scope_path
        with out_of_scope.open("rb"):
            pass
        os.stat(out_of_scope)
        with out_of_scope.open("rb") as handle:
            hashlib.file_digest(handle, "sha256")
    finally:
        probe.stop()

    snapshot = probe.snapshot()
    assert snapshot["schema_version"] == 1
    assert snapshot["synthetic"] is True
    counters = _counters(snapshot)
    for name in COUNTER_NAMES:
        assert isinstance(counters[name], int)
    assert counters["out_of_scope_csv_open"] >= 1
    assert counters["out_of_scope_csv_stat"] >= 1
    assert counters["out_of_scope_csv_hash"] >= 1
    assert counters["out_of_scope_csv_read"] >= 1
    json.dumps(snapshot, ensure_ascii=False, sort_keys=True)


def test_out_of_scope_open_stat_hash_and_read_are_counted_independently(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        path = synthetic_kpi_v7_site.out_of_scope_path
        with path.open("rb"):
            pass
        os.stat(path)
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            digest.update(handle.read())
        os.lstat(path)
    finally:
        probe.stop()

    counters = _counters(probe.snapshot())
    assert counters["out_of_scope_csv_open"] == 2
    assert counters["out_of_scope_csv_stat"] == 2
    assert counters["out_of_scope_csv_hash"] == 1
    assert counters["out_of_scope_csv_read"] == 1


def test_os_open_read_and_repeated_hash_are_counted(synthetic_kpi_v7_site: SyntheticKpiV7Site) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        path = synthetic_kpi_v7_site.out_of_scope_path
        fd = os.open(path, os.O_RDONLY)
        try:
            data = os.read(fd, 4096)
        finally:
            os.close(fd)
        hashlib.sha256(data).hexdigest()
        hashlib.sha256(data).hexdigest()
    finally:
        probe.stop()

    counters = _counters(probe.snapshot())
    assert counters["out_of_scope_csv_open"] == 1
    assert counters["out_of_scope_csv_read"] == 1
    assert counters["out_of_scope_csv_hash"] == 2


def test_selected_csv_access_is_not_counted_as_out_of_scope(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        synthetic_kpi_v7_site.selected_path.read_text(encoding="utf-8")
        synthetic_kpi_v7_site.selected_path.stat()
    finally:
        probe.stop()

    counters = _counters(probe.snapshot())
    assert counters["out_of_scope_csv_open"] == 0
    assert counters["out_of_scope_csv_stat"] == 0
    assert counters["out_of_scope_csv_hash"] == 0
    assert counters["out_of_scope_csv_read"] == 0
    assert counters["selected_csv_open"] >= 1
    assert counters["selected_csv_read"] >= 1


def test_non_csv_files_are_not_counted(synthetic_kpi_v7_site: SyntheticKpiV7Site) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        notes = synthetic_kpi_v7_site.data_dir / "kpi" / "notes.txt"
        notes.write_text("synthetic notes\n", encoding="utf-8")
        notes.read_text(encoding="utf-8")
        os.stat(notes)
    finally:
        probe.stop()

    counters = _counters(probe.snapshot())
    assert counters["out_of_scope_csv_open"] == 0
    assert counters["out_of_scope_csv_stat"] == 0
    assert counters["out_of_scope_csv_hash"] == 0
    assert counters["out_of_scope_csv_read"] == 0


def test_csv_reader_full_parse_is_counted_once_per_complete_iteration(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        with synthetic_kpi_v7_site.selected_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        assert rows
    finally:
        probe.stop()

    parse = probe.snapshot()["csv_full_parse"]
    assert isinstance(parse, dict)
    assert parse["counts"][synthetic_kpi_v7_site.selected_rel] == 1
    assert parse["max"] == 1
    assert parse["unparsed_selected_paths"] == []


def test_csv_dict_reader_full_parse_is_counted(synthetic_kpi_v7_site: SyntheticKpiV7Site) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        with synthetic_kpi_v7_site.selected_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert rows
    finally:
        probe.stop()

    parse = probe.snapshot()["csv_full_parse"]
    assert parse["counts"][synthetic_kpi_v7_site.selected_rel] == 1


def test_partial_csv_iteration_is_not_a_full_parse(synthetic_kpi_v7_site: SyntheticKpiV7Site) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        with synthetic_kpi_v7_site.selected_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            next(reader)
    finally:
        probe.stop()

    parse = probe.snapshot()["csv_full_parse"]
    assert isinstance(parse, dict)
    assert parse["counts"].get(synthetic_kpi_v7_site.selected_rel, 0) == 0
    assert parse["unparsed_selected_paths"] == [synthetic_kpi_v7_site.selected_rel]


def test_repeated_full_parse_is_counted_and_fails_limit(synthetic_kpi_v7_site: SyntheticKpiV7Site) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        for _ in range(2):
            with synthetic_kpi_v7_site.selected_path.open("r", encoding="utf-8", newline="") as handle:
                list(csv.reader(handle))
    finally:
        probe.stop()

    assert probe.snapshot()["csv_full_parse"]["counts"][synthetic_kpi_v7_site.selected_rel] == 2
    with pytest.raises(ProbeViolation) as exc_info:
        probe.require_full_parse_counts(limit=1)
    assert exc_info.value.code == "csv_full_parse_exceeded"


def test_explicit_full_parse_record_is_supported(synthetic_kpi_v7_site: SyntheticKpiV7Site) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        assert probe.record_full_parse(synthetic_kpi_v7_site.selected_path) is True
    finally:
        probe.stop()

    assert probe.snapshot()["csv_full_parse"]["counts"][synthetic_kpi_v7_site.selected_rel] == 1


def test_first_screen_evidence_reads_are_counted_only_inside_phase(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        synthetic_kpi_v7_site.evidence_path.read_text(encoding="utf-8")
        probe.begin_first_screen()
        synthetic_kpi_v7_site.evidence_path.read_text(encoding="utf-8")
        probe.end_first_screen()
        synthetic_kpi_v7_site.evidence_path.read_text(encoding="utf-8")
    finally:
        probe.stop()

    first_screen = probe.snapshot()["first_screen"]
    assert isinstance(first_screen, dict)
    assert first_screen["phase_started"] is True
    assert first_screen["phase_completed"] is True
    assert first_screen["evidence_reads"] == 1
    assert first_screen["evidence_read"] == 1
    assert first_screen["evidence_paths"] == [synthetic_kpi_v7_site.evidence_rel]


def test_first_screen_manifest_config_and_csv_reads_are_visible(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        probe.begin_first_screen()
        synthetic_kpi_v7_site.manifest_path.read_text(encoding="utf-8")
        synthetic_kpi_v7_site.config_path.read_text(encoding="utf-8")
        synthetic_kpi_v7_site.out_of_scope_path.read_text(encoding="utf-8")
        probe.end_first_screen()
    finally:
        probe.stop()

    first_screen = probe.snapshot()["first_screen"]
    assert first_screen["manifest_reads"] == 1
    assert first_screen["config_reads"] == 1
    assert first_screen["csv_reads"] == 1
    with pytest.raises(ProbeViolation) as exc_info:
        probe.require_first_screen_clean()
    assert exc_info.value.code == "first_screen_forbidden_read"


def test_require_first_screen_clean_fails_closed_without_phase(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    probe.stop()

    with pytest.raises(ProbeObservationError) as exc_info:
        probe.require_first_screen_clean()
    assert exc_info.value.code == "first_screen_phase_not_observed"


def test_require_first_screen_clean_fails_closed_when_counter_patch_is_missing(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        probe.begin_first_screen()
        probe.end_first_screen()
        monkeypatch.setattr(probe, "_patch_status", {group: False for group in ("open", "stat", "hash", "read", "csv")})
        with pytest.raises(ProbeObservationError) as exc_info:
            probe.require_first_screen_clean()
        assert exc_info.value.code == "first_screen_counter_missing"
    finally:
        probe.stop()


def test_require_full_parse_fails_closed_when_counter_patch_is_missing(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        assert probe.record_full_parse(synthetic_kpi_v7_site.selected_path) is True
        monkeypatch.setattr(
            probe,
            "_patch_status",
            {"open": True, "stat": True, "hash": True, "read": True, "csv": False},
        )
        with pytest.raises(ProbeObservationError) as exc_info:
            probe.require_full_parse_counts()
        assert exc_info.value.code == "csv_counter_missing"
    finally:
        probe.stop()


def test_require_out_of_scope_zero_fails_closed_when_probe_not_started(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()

    with pytest.raises(ProbeObservationError) as exc_info:
        probe.require_out_of_scope_csv_zero()
    assert exc_info.value.code == "probe_not_started"
    snapshot = probe.snapshot()
    assert snapshot["complete"] is False
    assert "probe_started" in snapshot["missing"]


def test_require_full_parse_fails_closed_when_selected_csv_was_never_parsed(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    probe.stop()

    with pytest.raises(ProbeObservationError) as exc_info:
        probe.require_full_parse_counts()
    assert exc_info.value.code == "csv_full_parse_count_missing"
    detail = exc_info.value.detail
    assert synthetic_kpi_v7_site.selected_rel in detail["csv_full_parse"]["unparsed_selected_paths"]


def test_require_out_of_scope_zero_fails_closed_when_no_csv_exists(tmp_path: Path) -> None:
    root = tmp_path / "empty-site"
    write_synthetic_marker(root)
    data_dir = root / "output" / "task"
    data_dir.mkdir(parents=True)
    probe = KpiV7Probe(data_dir=data_dir, selected_csv_paths=())
    probe.start()
    probe.stop()

    with pytest.raises(ProbeObservationError) as exc_info:
        probe.require_out_of_scope_csv_zero()
    assert exc_info.value.code == "csv_not_discovered"


def test_require_out_of_scope_zero_fails_closed_when_event_sequence_is_incomplete(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
    tmp_path: Path,
) -> None:
    event_log = tmp_path / "events.jsonl"
    probe = synthetic_kpi_v7_site.make_probe(event_log_path=event_log, run_id="run-gap")
    probe.start()
    synthetic_kpi_v7_site.out_of_scope_path.read_text(encoding="utf-8")
    probe.stop()

    lines = [line for line in event_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    kept = [line for line in lines if json.loads(line).get("counter") != "out_of_scope_csv_read"]
    event_log.write_text("\n".join(kept) + "\n", encoding="utf-8")

    with pytest.raises(ProbeObservationError) as exc_info:
        probe.require_out_of_scope_csv_zero()
    assert exc_info.value.code == "event_log_sequence_gap"


def test_event_log_reader_accepts_worker_patch_evidence(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
    tmp_path: Path,
) -> None:
    """父进程读取 worker 事件日志时，不得因自身未打补丁而误判计数不可观测。"""
    event_log = tmp_path / "worker-events.jsonl"
    worker_probe = synthetic_kpi_v7_site.make_probe(event_log_path=event_log, run_id="worker-run")
    worker_probe.start()
    synthetic_kpi_v7_site.out_of_scope_path.read_text(encoding="utf-8")
    worker_probe.stop()

    reader = synthetic_kpi_v7_site.make_probe(event_log_path=event_log, run_id="worker-run")
    snapshot = reader.snapshot()

    assert not [name for name in snapshot["missing"] if name.startswith("counter:")]
    assert snapshot["patch_status"] == {"open": True, "stat": True, "hash": True, "read": True, "csv": True}


def test_probe_rejects_real_data_without_synthetic_marker(tmp_path: Path) -> None:
    data_dir = tmp_path / "real" / "output" / "task"
    csv_path = data_dir / "kpi" / "real.csv"
    csv_path.parent.mkdir(parents=True)
    csv_path.write_text("StarTime,Metric,Value\n2026-09-18 00:00:00,CPU,1\n", encoding="utf-8")

    with pytest.raises(SyntheticFixtureError) as exc_info:
        KpiV7Probe(data_dir=data_dir, selected_csv_paths={"kpi/real.csv"})
    assert exc_info.value.code == "synthetic_marker_missing"


def test_probe_rejects_non_synthetic_marker(tmp_path: Path) -> None:
    root = tmp_path / "site"
    data_dir = root / "output" / "task"
    csv_path = data_dir / "kpi" / "x.csv"
    csv_path.parent.mkdir(parents=True)
    csv_path.write_text("a\n", encoding="utf-8")
    (root / ".patrolx-synthetic-fixture.json").write_text(
        json.dumps({"synthetic": False, "kind": "kpi_v7"}), encoding="utf-8"
    )

    with pytest.raises(SyntheticFixtureError) as exc_info:
        KpiV7Probe(data_dir=data_dir, selected_csv_paths={"kpi/x.csv"})
    assert exc_info.value.code == "synthetic_marker_invalid"


def test_probe_rejects_symlink_marker(tmp_path: Path) -> None:
    marker_target = tmp_path / "marker-target.json"
    marker_target.write_text(json.dumps({"synthetic": True, "kind": "kpi_v7"}), encoding="utf-8")
    root = tmp_path / "site"
    data_dir = root / "output" / "task"
    csv_path = data_dir / "kpi" / "x.csv"
    csv_path.parent.mkdir(parents=True)
    csv_path.write_text("a\n", encoding="utf-8")
    (root / ".patrolx-synthetic-fixture.json").symlink_to(marker_target)

    with pytest.raises(SyntheticFixtureError) as exc_info:
        KpiV7Probe(data_dir=data_dir, selected_csv_paths={"kpi/x.csv"})
    assert exc_info.value.code == "synthetic_marker_invalid"


def test_write_synthetic_marker_refuses_to_overwrite_non_synthetic_marker(tmp_path: Path) -> None:
    root = tmp_path / "site"
    root.mkdir()
    (root / ".patrolx-synthetic-fixture.json").write_text(
        json.dumps({"synthetic": False, "kind": "kpi_v7"}), encoding="utf-8"
    )

    with pytest.raises(SyntheticFixtureError) as exc_info:
        write_synthetic_marker(root)
    assert exc_info.value.code == "synthetic_marker_invalid"


def test_probe_rejects_wrong_marker_kind(tmp_path: Path) -> None:
    root = tmp_path / "site"
    data_dir = root / "output" / "task"
    csv_path = data_dir / "kpi" / "x.csv"
    csv_path.parent.mkdir(parents=True)
    csv_path.write_text("a\n", encoding="utf-8")
    (root / ".patrolx-synthetic-fixture.json").write_text(
        json.dumps({"synthetic": True, "kind": "other"}), encoding="utf-8"
    )

    with pytest.raises(SyntheticFixtureError) as exc_info:
        KpiV7Probe(data_dir=data_dir, selected_csv_paths={"kpi/x.csv"})
    assert exc_info.value.code == "synthetic_marker_kind_mismatch"


def test_install_from_environment_records_worker_style_events(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "site"
    data_dir = root / "output" / "task"
    out_of_scope = data_dir / "kpi" / "node.csv"
    out_of_scope.parent.mkdir(parents=True)
    out_of_scope.write_text("a\n", encoding="utf-8")
    write_synthetic_marker(root)
    event_log = tmp_path / "events.jsonl"
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "run_id": "run-test",
                "data_dir": str(data_dir),
                "selected_csv_paths": [],
                "event_log_path": str(event_log),
                "probe_id": "kpi_v7-worker-test",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(PROBE_ENV_VAR, str(config))

    probe = install_from_environment()
    assert probe is not None
    try:
        out_of_scope.read_text(encoding="utf-8")
    finally:
        probe.stop()

    events = [json.loads(line) for line in event_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(event["counter"] == "probe_started" for event in events)
    assert any(event["counter"] == "out_of_scope_csv_read" for event in events)


def test_worker_bootstrap_fails_closed_when_probe_config_is_invalid(kpi_v7_worker_probe_env: Any) -> None:
    config_path = kpi_v7_worker_probe_env.config_path
    assert isinstance(config_path, Path)
    config_path.write_text("{not-json", encoding="utf-8")

    result = subprocess.run([sys.executable, "-c", "print('worker started')"], check=False, timeout=30)

    assert result.returncode != 0


def test_subprocess_worker_events_are_aggregated(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
    kpi_v7_worker_probe_env: Any,
) -> None:
    env = kpi_v7_worker_probe_env
    run_id = env.run_id
    event_log_path = env.event_log_path
    assert isinstance(run_id, str)
    assert isinstance(event_log_path, Path)
    parent = synthetic_kpi_v7_site.make_probe(event_log_path=event_log_path, run_id=run_id)
    parent.start()
    try:
        script = (
            "from pathlib import Path\n"
            f"Path({str(synthetic_kpi_v7_site.out_of_scope_path)!r}).read_text(encoding='utf-8')\n"
        )
        subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
    finally:
        parent.stop()

    snapshot = parent.snapshot()
    counters = _counters(snapshot)
    assert counters["out_of_scope_csv_read"] >= 1
    assert snapshot["worker_pids"]


def test_require_out_of_scope_zero_supports_completed_scope_phase(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    """scope phase 外的访问不参与 KPI 范围外门禁，phase 内违规仍必须拒绝。"""
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        with synthetic_kpi_v7_site.out_of_scope_path.open("rb"):
            pass
        probe.begin_phase("kpi_scope")
        try:
            synthetic_kpi_v7_site.selected_path.read_text(encoding="utf-8")
        finally:
            probe.end_phase("kpi_scope")
        with synthetic_kpi_v7_site.out_of_scope_path.open("rb"):
            pass
    finally:
        probe.stop()

    snapshot = probe.require_out_of_scope_csv_zero(phase="kpi_scope")
    assert snapshot["scope_phase"] == {
        "name": "kpi_scope",
        "started": True,
        "completed": True,
    }


def test_require_out_of_scope_zero_fails_closed_without_completed_scope_phase(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        with pytest.raises(ProbeObservationError) as exc_info:
            probe.require_out_of_scope_csv_zero(phase="kpi_scope")
        assert exc_info.value.code == "scope_phase_not_observed"
    finally:
        probe.stop()


def test_require_out_of_scope_zero_detects_violation_inside_scope_phase(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        probe.begin_phase("kpi_scope")
        try:
            os.stat(synthetic_kpi_v7_site.out_of_scope_path)
        finally:
            probe.end_phase("kpi_scope")
        with pytest.raises(ProbeViolation) as exc_info:
            probe.require_out_of_scope_csv_zero(phase="kpi_scope")
        assert exc_info.value.code == "out_of_scope_csv_access"
        assert exc_info.value.detail["counters"] == {"out_of_scope_csv_stat": 1}
    finally:
        probe.stop()


def test_hash_of_buffer_read_before_scope_phase_is_not_attributed_to_phase(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    """缓冲内容在 phase 前读取、phase 内补算摘要时，不产生新的文件访问。"""
    probe = synthetic_kpi_v7_site.make_probe()
    probe.start()
    try:
        with synthetic_kpi_v7_site.out_of_scope_path.open("rb") as handle:
            payload = handle.read()
        probe.begin_phase("kpi_scope")
        try:
            hashlib.sha256(payload)
        finally:
            probe.end_phase("kpi_scope")
    finally:
        probe.stop()

    snapshot = probe.require_out_of_scope_csv_zero(phase="kpi_scope")
    assert snapshot["scope_phase"] == {
        "name": "kpi_scope",
        "started": True,
        "completed": True,
    }


def test_discovery_can_be_refreshed_after_files_are_created(
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
) -> None:
    """worker 在目录创建前启动时，门禁仍必须在文件落地后获得可验证 discovery。"""
    probe = synthetic_kpi_v7_site.make_probe()
    for path in synthetic_kpi_v7_site.data_dir.rglob("*.csv"):
        path.unlink()
    probe.start()
    try:
        assert probe.snapshot()["missing"]
    finally:
        probe.stop()

    synthetic_kpi_v7_site.selected_path.write_text("x\n", encoding="utf-8")
    probe.discover_csv()

    assert "csv_discovery" not in probe.snapshot()["missing"]
    assert synthetic_kpi_v7_site.selected_rel in probe.snapshot()["discovered_csv_paths"]
