"""047 真实包验收工具的隔离运行与只读边界。"""

from __future__ import annotations

import hashlib

from app.services.kpi.verification import run_real_package
from tests.fixtures.make_real_package import build_kpi_046_unit_base_fixture


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_real_package_verification_uses_isolated_runtime(tmp_path) -> None:
    package = build_kpi_046_unit_base_fixture(tmp_path / "source")
    original_sha = _sha256(package)
    runtime_root = tmp_path / "runtime"

    result = run_real_package(package, runtime_root, product="UMF")
    summary = result.summary

    assert runtime_root.is_dir()
    assert package.is_file()
    assert _sha256(package) == original_sha
    assert result.package_sha256 == original_sha
    assert summary["task_status"] == "completed"
    assert summary["kpi_status"] == "skip"
    assert summary["counts"]["candidates_total"] == 4
    assert summary["counts"]["files_matched"] == 0
    assert summary["counts"]["files_pending_candidate"] == 7
    assert summary["counts"]["files_format_error"] == 1
    assert summary["counts"]["files_ne_type_mismatch"] == 1
    assert summary["counts"]["units_total"] == 0
    assert summary["judgment"]["fail_metrics"] == 0
    assert summary["judgment"]["warn_metrics"] == 0
    assert summary["judgment"]["window_start"] is None
    assert summary["judgment"]["window_end"] is None
    assert summary["judgment"]["sample_rows"] == 0
    assert summary["judgment"]["period_count"] == 0
    assert summary["judgment"]["unreliable_rows"] == 0
    assert summary["judgment"]["unreliable_periods"] == 0
    assert "fail_objects" not in summary["judgment"]
    assert "warn_objects" not in summary["judgment"]
    assert result.summary_path.is_file()
