"""046 真实包 KPI 验收服务。

服务只在仓库外现场复制输入、建立独立输出与 SQLite，并在运行前后核对包
SHA-256。摘要只保留可重复事实，耗时单独字段不参与黄金期望比对。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core import run_lock
from app.core.config import settings

SUMMARY_SCHEMA_VERSION = "patrolx.kpi.verification.v1/1"


class KpiVerificationError(RuntimeError):
    """真实包验收输入、运行结果、SHA 或黄金期望校验失败。"""


@dataclass(frozen=True, slots=True)
class KpiVerificationResult:
    """一次验收运行的稳定结果定位信息。"""

    task_id: str
    input_package: Path
    output_root: Path
    summary_path: Path
    package_sha256: str
    summary: dict[str, Any]
    duration_ms: int


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _isolated_runtime_settings(runtime_root: Path):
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


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _assert_outside_repo(runtime_root: Path) -> Path:
    resolved = runtime_root.expanduser().resolve()
    repo = _repo_root()
    if resolved == repo or repo in resolved.parents:
        raise KpiVerificationError(f"验收现场必须位于仓库外: {resolved}")
    return resolved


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
        raise KpiVerificationError(f"JSON 文件不可读: {path}") from exc
    if not isinstance(payload, dict):
        raise KpiVerificationError(f"JSON 文件必须是对象: {path}")
    return payload


def _stable_summary(summary: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(summary)
    payload.pop("duration_ms", None)
    return payload


def _kpi_result(task: Any) -> Any:
    system = getattr(task, "system", None)
    for result in getattr(system, "rules", []) if system is not None else []:
        if getattr(result, "code", None) == "kpi.measurement_units":
            return result
    raise KpiVerificationError("任务缺少 kpi.measurement_units 结果")


def _configure_runtime(product: str) -> None:
    """初始化隔离库并显式归属业务规则，避免继承宿主机配置。"""
    from app.inspectors.registry import registry
    from app.models.db import init_db
    from app.models.rule_assignments import RuleAssignmentPatchRequest
    from app.services import rule_network_assignments
    from app.services.auth import AuthSession

    init_db()
    registry.load_all()
    actor = AuthSession(
        token="verification-runtime-admin",
        username="verification-runtime-admin",
        role="admin",
    )
    assignments = rule_network_assignments.list_rule_assignments(actor=actor, page=1, page_size=200).items
    current = {item.rule_code: item for item in assignments}
    for rule in registry.all():
        if rule.hidden:
            continue
        item = current[rule.code]
        rule_network_assignments.update_rule_assignment(
            rule.code,
            RuleAssignmentPatchRequest(
                expected_revision=item.revision,
                network_element_types=[product],
                confirm_unassign=False,
            ),
            actor=actor,
        )


def _candidate_count() -> int:
    from sqlalchemy import func, select

    from app.models.db import KpiUnitCandidate, session_factory

    with session_factory() as session:
        statement = select(func.count()).select_from(KpiUnitCandidate)
        statement = statement.where(KpiUnitCandidate.status == "pending")
        return int(session.scalar(statement) or 0)


def _snapshot(task_root: Path) -> dict[str, Any]:
    path = task_root / "prepared" / "kpi.measurement_units" / "snapshot.json"
    if not path.is_file():
        raise KpiVerificationError(f"KPI 快照不存在: {path}")
    return _read_json(path)


def _build_summary(
    *,
    task: Any,
    task_root: Path,
    package_name: str,
    package_sha256: str,
    product: str,
    duration_ms: int,
    candidates_total: int,
) -> dict[str, Any]:
    from app.models.kpi import KpiTaskSummary
    from app.services.kpi.snapshot import load_snapshot
    from app.services.kpi.task_summary import KpiSummaryError

    snapshot = _snapshot(task_root)
    result = _kpi_result(task)
    metadata = getattr(result, "metadata", {})
    kpi_summary_payload = metadata.get("kpi_summary", {}) if isinstance(metadata, dict) else {}
    try:
        kpi_summary = KpiTaskSummary.model_validate(kpi_summary_payload)
    except Exception as exc:
        raise KpiVerificationError("KPI 摘要结构非法") from exc

    counts = snapshot.get("counts", {})
    if not isinstance(counts, Mapping):
        raise KpiVerificationError("KPI 快照统计结构非法")
    units = snapshot.get("units", [])
    if not isinstance(units, list):
        raise KpiVerificationError("KPI 快照单元结构非法")

    unit_summaries: list[dict[str, Any]] = []
    for unit in units:
        if not isinstance(unit, Mapping):
            raise KpiVerificationError("KPI 快照单元结构非法")
        metrics = unit.get("metrics", [])
        unit_summaries.append(
            {
                "unit_id": str(unit.get("unit_id", "")),
                "unit_code": unit.get("unit_code"),
                "name_en": unit.get("name_en"),
                "period_minutes": unit.get("period_minutes"),
                "files_total": len(unit.get("files", [])),
                "metrics_total": len(metrics) if isinstance(metrics, list) else 0,
                "registered_new_metric_count": unit.get("registered_new_metric_count"),
            }
        )

    try:
        load_snapshot(task_root / "prepared")
    except Exception as exc:
        raise KpiVerificationError(f"KPI 快照不可读取: {exc}") from exc

    if kpi_summary.counts.model_dump(mode="json") != snapshot.get("counts"):
        raise KpiSummaryError("KPI 摘要与快照计数不一致")

    summary: dict[str, Any] = {
        "schema_version": SUMMARY_SCHEMA_VERSION,
        "package_name": package_name,
        "package_sha256": package_sha256,
        "product": product,
        "task_id": task.task_id,
        "task_status": task.status.value,
        "kpi_status": result.status.value,
        "kpi_skip_reason": result.skip_reason,
        "kpi_rule_version": kpi_summary.rule_version,
        "counts": {
            "candidates_total": candidates_total,
            "files_matched": counts.get("files_matched", 0),
            "files_pending_candidate": counts.get("files_pending_candidate", 0),
            "files_ignored_unit": counts.get("files_ignored_unit", 0),
            "files_unit_out_of_scope": counts.get("files_unit_out_of_scope", 0),
            "files_unit_disabled": counts.get("files_unit_disabled", 0),
            "files_ne_type_mismatch": counts.get("files_ne_type_mismatch", 0),
            "files_format_error": counts.get("files_format_error", 0),
            "files_unrecognized": counts.get("files_unrecognized", 0),
            "files_other_fragment": counts.get("files_other_fragment", 0),
            "files_other_period": counts.get("files_other_period", 0),
            "new_candidates": counts.get("new_candidates", 0),
            "new_metrics": counts.get("new_metrics", 0),
            "units_total": len(unit_summaries),
        },
        "units": unit_summaries,
        "judgment": {
            "status": kpi_summary.rule_status.value,
            "skip_reason": kpi_summary.skip_reason,
            "window_start": kpi_summary.window_start,
            "window_end": kpi_summary.window_end,
            "sample_rows": kpi_summary.sample_rows,
            "period_count": kpi_summary.period_count,
            "unreliable_rows": kpi_summary.unreliable_rows,
            "unreliable_periods": kpi_summary.unreliable_periods,
            "fail_metrics": sum(unit.fail_metrics for unit in kpi_summary.units),
            "warn_metrics": sum(unit.warn_metrics for unit in kpi_summary.units),
            "judged_metrics": sum(unit.judged_metrics for unit in kpi_summary.units),
            "display_only_metrics": sum(unit.display_only_metrics for unit in kpi_summary.units),
        },
        "duration_ms": int(duration_ms),
    }
    return summary


def _verify_package_sha(original: Path, copied: Path, expected_original: str, expected_copied: str) -> None:
    if sha256_file(original) != expected_original:
        raise KpiVerificationError(f"原始包运行后 SHA-256 不一致: {original}")
    if sha256_file(copied) != expected_copied:
        raise KpiVerificationError(f"复制包 SHA-256 不一致: {copied}")


def run_real_package(
    package: Path,
    runtime_root: Path,
    *,
    product: str = "UMF",
    golden: Mapping[str, Any] | Path | None = None,
) -> KpiVerificationResult:
    """在仓库外隔离运行真实包并导出可重复验收摘要。"""
    resolved_package = package.expanduser().resolve()
    if not resolved_package.is_file():
        raise KpiVerificationError(f"输入包不存在: {resolved_package}")
    resolved_runtime = _assert_outside_repo(runtime_root)
    repo_root = _repo_root()
    normalized_product = product.strip().upper()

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
            raise KpiVerificationError(f"复制包 SHA-256 不一致: {copied_package}")

        task_id = f"task-verify-{package_sha256[:16]}"
        started_ns = time.monotonic_ns()
        with _isolated_runtime_settings(resolved_runtime):
            _configure_runtime(normalized_product)
            from app.cli import run_task

            task = run_task(
                copied_package,
                task_id=task_id,
                customer={"product": normalized_product},
                output_root=output_root,
            )
            candidates_total = _candidate_count()
        duration_ms = (time.monotonic_ns() - started_ns) // 1_000_000
        _verify_package_sha(resolved_package, copied_package, package_sha256, copied_sha256)
        if task.status.value != "completed":
            raise KpiVerificationError(f"真实包巡检未完成: status={task.status.value}")

        task_root = output_root / task.task_id
        summary = _build_summary(
            task=task,
            task_root=task_root,
            package_name=resolved_package.name,
            package_sha256=package_sha256,
            product=normalized_product,
            duration_ms=duration_ms,
            candidates_total=candidates_total,
        )
        summary_path = verification_dir / "verification-summary.json"

        expected_golden = golden
        if isinstance(expected_golden, Path):
            expected_golden = _read_json(expected_golden)
        if expected_golden is not None and _stable_summary(summary) != _stable_summary(expected_golden):
            raise KpiVerificationError("黄金期望不一致")
        if summary_path.is_file():
            previous = _read_json(summary_path)
            if previous.get("package_sha256") == package_sha256 and _stable_summary(previous) != _stable_summary(
                summary
            ):
                raise KpiVerificationError("两次运行摘要不一致")

        _atomic_json(summary_path, summary)
        return KpiVerificationResult(
            task_id=task_id,
            input_package=copied_package,
            output_root=output_root,
            summary_path=summary_path,
            package_sha256=package_sha256,
            summary=summary,
            duration_ms=duration_ms,
        )


__all__ = [
    "SUMMARY_SCHEMA_VERSION",
    "KpiVerificationError",
    "KpiVerificationResult",
    "run_real_package",
    "sha256_file",
]
