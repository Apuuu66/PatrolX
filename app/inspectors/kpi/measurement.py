"""kpi.measurement_units（P1）：基于测量单元的 KPI v7 可读性检查。"""

from __future__ import annotations

import hashlib
import math
import sys
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.inspectors.base import Inspector, PrepareSpec
from app.inspectors.registry import registry
from app.models.db import session_factory
from app.models.schemas import Priority, RuleCategory, RuleStatus, Severity
from app.services import task_db
from app.services.executor import RuleContext, make_result
from app.services.kpi_v7 import config_snapshot, evaluator, parser, selector, snapshot

inspector = Inspector(
    code="kpi.measurement_units",
    name="KPI 测量单元检查",
    category=RuleCategory.KPI,
    severity=Severity.MEDIUM,
    priority=Priority.P1,
    rule_version="7.0.1",
    description="按冻结配置选择 KPI CSV，解析三天窗口并发布指标结果与证据",
    recommendation="处理源文件解析失败、未匹配绑定、数据异常与需处理的指标结果",
    source_refs=["kpi_all"],
    run_on_no_match=True,
    outputs_metrics=[
        {"key": "matched_files", "label": "匹配文件数", "unit": "个"},
        {"key": "measurement_units", "label": "测量单元数", "unit": "个"},
        {"key": "metric_results", "label": "指标结果数", "unit": "个"},
        {"key": "needs_attention", "label": "需处理结果数", "unit": "个"},
    ],
    prepare=PrepareSpec(
        code="prepare.kpi.measurement_units",
        owner_code="kpi.measurement_units",
        run=None,
    ),
)

_CONFIG_SNAPSHOT_FILE = "config-snapshot.json"


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = getattr(value, "value", value)
    if not isinstance(text, str):
        text = str(text)
    text = text.strip()
    return text or None


def _task_context(ctx: RuleContext) -> dict[str, Any]:
    """读取任务元数据；CLI 或测试直跑时允许缺省。"""

    task = task_db.get_task_summary(ctx.task_id)
    province = task.customer_province if task is not None else None
    operator = task.customer_operator if task is not None else None
    product = task.customer_product if task is not None else ctx.product
    version = task.customer_version if task is not None else None
    return {
        "province": _optional_text(province),
        "operator": _optional_text(operator),
        "product": _optional_text(product),
        "version": _optional_text(version) or config_snapshot.DEFAULT_VERSION_KEY,
    }


def _new_generation_id() -> str:
    """生成可读且唯一的 v7 generation id。"""

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"g_{stamp}_{uuid.uuid4().hex[:12]}"


def _with_metric_source_columns(frozen_config: dict[str, Any]) -> dict[str, Any]:
    """将绑定使用的源列固化到 metric 描述，保持 result 契约一致。"""

    for unit in frozen_config["measurement_units"]:
        source_columns: dict[str, str | None] = {}
        for binding in unit.get("bindings", []):
            metric_id = str(binding.get("metric_definition_id"))
            source_columns.setdefault(metric_id, binding.get("source_column"))
        for metric in unit.get("metrics", []):
            metric["source_column"] = source_columns.get(str(metric["metric_definition_id"]))
    return frozen_config


def _prepare(ctx: RuleContext) -> str:
    """固化本次任务使用的 v7 配置快照。"""

    generation_id = _new_generation_id()
    task_context = _task_context(ctx)
    with session_factory() as session:
        frozen_config = config_snapshot.build_config_snapshot(
            session,
            task_id=ctx.task_id,
            generation_id=generation_id,
            task_context=task_context,
            version_key=task_context["version"],
        )
    frozen_config = _with_metric_source_columns(frozen_config)
    config_snapshot.write_config_snapshot(ctx.prepared_dir / inspector.code / _CONFIG_SNAPSHOT_FILE, frozen_config)
    return "REBUILT"


def _utc_millis(value: datetime | None) -> str:
    return snapshot.utc_millis(value)


def _stable_id(prefix: str, identity: Iterable[object]) -> str:
    joined = "\0".join(str(item) for item in identity)
    return f"{prefix}_{hashlib.sha256(joined.encode()).hexdigest()[:32]}"


def _metric_value(point: parser.ParsedPoint, source_column: str) -> tuple[float | None, str | None]:
    raw = point.value(source_column)
    if raw is None:
        return None, None
    try:
        value = float(raw)
    except ValueError:
        return None, "invalid_metric_value"
    if not math.isfinite(value):
        return None, "invalid_metric_value"
    return value, None


def _effective_point(point: parser.ParsedPoint, parsed: parser.ParsedTask) -> bool:
    if point.start_at is None or point.volume != 0:
        return False
    if point.reliability != parser.EFFECTIVE_RELIABILITY or point.cause.strip():
        return False
    if point.period_minutes is not None and point.period_minutes != point.file_period_minutes:
        return False
    return parsed.window is None or parsed.window.contains(point.start_at)


def _result_and_evidence(
    result: evaluator.MetricEvaluation,
    parsed: parser.ParsedTask,
    *,
    task_id: str,
    generation_id: str,
    frozen_config: dict[str, Any],
    selection_by_unit: dict[str, selector.MeasurementUnitSelection],
    file_by_unit_path: dict[tuple[str, str], parser.ParsedCsvFile],
) -> tuple[dict[str, Any], dict[str, Any]]:
    unit = next(
        item for item in frozen_config["measurement_units"] if item["measurement_unit_id"] == result.measurement_unit_id
    )
    identity = (
        task_id,
        generation_id,
        result.measurement_unit_id,
        result.object_key,
        result.metric_definition_id,
    )
    result_id = _stable_id("kr", identity)
    evidence_id = _stable_id("ev", identity)
    today = result.today.model_dump(mode="json")
    today["unit"] = today.pop("daily_unit_code")
    baseline = result.baseline.model_dump(mode="json")
    baseline["value_percent"] = baseline.pop("value")

    row: dict[str, Any] = {
        "result_id": result_id,
        "measurement_unit_id": result.measurement_unit_id,
        "object": result.object_key,
        "metric": {
            "metric_definition_id": result.metric_definition_id,
            "metric_id": result.metric_id,
            "name_zh": result.metric_name_zh,
            "name_en": result.metric_name_en,
            "unit_code": result.unit_code.value,
            "display_unit": result.display_unit,
            "source_column": result.source_column,
        },
        "primary_behavior": result.primary_behavior.value,
        "primary_behavior_label": result.primary_behavior_label,
        "additional_tags": [tag.model_dump(mode="json") for tag in result.additional_tags],
        "is_team_focus": result.is_team_focus,
        "status": result.status.value,
        "status_reason": result.status_reason,
        "status_detail": result.status_detail,
        "today": today,
        "trend": [point.model_dump(mode="json") for point in result.trend],
        "baseline": baseline,
        "data_quality": result.data_quality.model_dump(mode="json"),
        "evidence": {"available": True, "evidence_id": evidence_id, "unavailable_reason": None},
    }
    row["object"] = {"object_key": result.object_key, "display_name": result.object_display_name}

    points: list[dict[str, Any]] = []
    data_errors: list[dict[str, Any]] = []
    unit_selection = selection_by_unit[result.measurement_unit_id].selection
    source_file_ids = {source.relative_path: source.source_file_id for source in unit_selection.source_files}
    rows = parsed.rows_for(result.measurement_unit_id, result.object_key)
    for point in rows:
        source_file = file_by_unit_path[(result.measurement_unit_id, point.relative_path)]
        source_file_id = source_file_ids[point.relative_path]
        if point.start_at is None:
            data_errors.append(
                {
                    "source_file_id": source_file_id,
                    "source_line": point.source_row,
                    "code": "invalid_start_time",
                    "message": "StarTime 非法，未生成证据点。",
                }
            )
            continue
        value, error = _metric_value(point, result.source_column)
        if value is None:
            data_errors.append(
                {
                    "source_file_id": source_file_id,
                    "source_line": point.source_row,
                    "code": error or "invalid_metric_value",
                    "message": "指标值非法，未生成证据点。",
                }
            )
            continue
        included = _effective_point(point, parsed)
        if point.period_minutes is not None and point.period_minutes != point.file_period_minutes:
            data_errors.append(
                {
                    "source_file_id": source_file_id,
                    "source_line": point.source_row,
                    "code": "period_mismatch",
                    "message": "行周期与选中文件周期不一致，未生成证据点。",
                }
            )
            continue
        exclusion = None
        if not included:
            exclusion = "not_reliable" if point.reliability != parser.EFFECTIVE_RELIABILITY else "nonempty_cause"
        star_at = _utc_millis(point.start_at)
        points.append(
            {
                "object_key": result.object_key,
                "measured_at": star_at,
                "star_at": star_at,
                "end_at": _utc_millis(point.end_at) if point.end_at is not None else star_at,
                "value": value,
                "reliability": point.reliability,
                "cause": point.cause,
                "included_in_calculation": included,
                "exclusion_reason": exclusion,
                "source_file_id": source_file_id,
                "source_line": point.source_row,
            }
        )

    selection = selection_by_unit[result.measurement_unit_id].selection.model_dump(mode="json")
    sources: list[dict[str, Any]] = []
    for source in selection_by_unit[result.measurement_unit_id].selection.source_files:
        source_file = file_by_unit_path[(result.measurement_unit_id, source.relative_path)]
        sources.append(
            {
                "source_file_id": source.source_file_id,
                "relative_path": source.relative_path,
                "period_minutes": source_file.period_minutes or selection["period_minutes"],
                "volume": source_file.volume,
                "row_count": source_file.input_point_count,
            }
        )

    evidence: dict[str, Any] = {
        "schema_version": snapshot.EVIDENCE_SCHEMA_VERSION,
        "task_id": task_id,
        "generation_id": generation_id,
        "evidence_id": evidence_id,
        "result_id": result_id,
        "measurement_unit": {
            "measurement_unit_id": unit["measurement_unit_id"],
            "name_zh": unit["name_zh"],
            "measurement_unit_type": unit["measurement_unit_type"],
        },
        "object": row["object"],
        "metric": {
            **row["metric"],
            "primary_behavior": row["primary_behavior"],
            "additional_tags": row["additional_tags"],
        },
        "window": {
            "start_at": _utc_millis(parsed.window.start_at_utc),
            "end_at": _utc_millis(parsed.window.end_at_utc),
            "timezone": parser.WINDOW_TIMEZONE_NAME,
        },
        "selection": selection,
        "baseline": baseline,
        "summary": {
            "input_point_count": result.data_quality.input_point_count,
            "point_count": len(points),
            "effective_point_count": sum(point["included_in_calculation"] for point in points),
            "invalid_time_count": result.data_quality.invalid_time_count,
            "not_reliable_count": result.data_quality.not_reliable_count,
            "nonempty_cause_count": result.data_quality.nonempty_cause_count,
            "invalid_value_count": result.data_quality.invalid_value_count,
        },
        "daily_summary": [point.model_dump(mode="json") for point in result.trend],
        "points": points,
        "empty_state": "no_points" if not points else None,
        "sources": sources,
        "data_errors": data_errors,
    }
    return row, evidence


def _window_payload(parsed: parser.ParsedTask) -> dict[str, Any]:
    window = parsed.window
    if window is None:
        raise ValueError("KPI 三天窗口未确定")
    return {
        "anchor_date": window.anchor_date.isoformat(),
        "start_at": _utc_millis(window.start_at_utc),
        "end_at": _utc_millis(window.end_at_utc),
        "timezone": parser.WINDOW_TIMEZONE_NAME,
    }


def _selected_files(
    frozen_config: dict[str, Any],
    selection_by_unit: dict[str, selector.MeasurementUnitSelection],
) -> list[dict[str, Any]]:
    unit_ids = {str(unit["measurement_unit_id"]) for unit in frozen_config["measurement_units"]}
    selected: dict[str, dict[str, Any]] = {}
    for unit_id, selection in selection_by_unit.items():
        if unit_id not in unit_ids:
            continue
        for source in selection.selection.source_files:
            item = selected.setdefault(
                source.relative_path,
                {
                    "relative_path": source.relative_path,
                    "measurement_unit_ids": [],
                    "period_minutes": selection.selection.period_minutes,
                    "volume": selection.selection.volume,
                    "size_bytes": source.size_bytes,
                    "sha256": source.sha256,
                },
            )
            if unit_id not in item["measurement_unit_ids"]:
                item["measurement_unit_ids"].append(unit_id)
    return list(selected.values())


def _excluded_counts(
    ctx: RuleContext,
    frozen_config: dict[str, Any],
    selection_by_unit: dict[str, selector.MeasurementUnitSelection],
    selected_paths: set[str],
) -> dict[str, int]:
    counts = {key: 0 for key in snapshot.EXCLUDED_COUNT_KEYS}
    for unit in frozen_config["measurement_units"]:
        if not unit.get("inspection_enabled", True):
            counts["unit_disabled"] += 1
    for selection in selection_by_unit.values():
        if selection.skip_reason == "no_confirmed_bindings":
            counts["unconfirmed_binding"] += 1
    catalog = ctx.ensure_catalog()
    for relative in catalog.paths():
        candidate = selector.parse_csv_relative_path(relative)
        if candidate is None:
            continue
        if candidate.volume != 0:
            counts["volume_not_zero"] += 1
        elif candidate.period_minutes not in config_snapshot.PERIOD_PRIORITY_MINUTES:
            counts["period_not_selected"] += 1
        elif relative.as_posix() not in selected_paths:
            counts["unmapped_file"] += 1
    return counts


def _result_metrics(
    selected_count: int,
    measurement_unit_count: int,
    metric_result_count: int,
    needs_attention_count: int,
) -> list[dict[str, Any]]:
    return [
        {"key": "matched_files", "label": "匹配文件数", "value": selected_count, "unit": "个"},
        {"key": "measurement_units", "label": "测量单元数", "value": measurement_unit_count, "unit": "个"},
        {"key": "metric_results", "label": "指标结果数", "value": metric_result_count, "unit": "个"},
        {"key": "needs_attention", "label": "需处理结果数", "value": needs_attention_count, "unit": "个"},
    ]


def _base_metadata(generation_id: str, source_error_count: int) -> dict[str, Any]:
    return {
        "generation_id": generation_id,
        "result_state": "empty",
        "state_reason": "no_matching_files",
        "source_error_count": source_error_count,
        "metric_result_count": 0,
        "needs_attention_count": 0,
    }


def _run(ctx: RuleContext) -> object:
    config_path = ctx.prepared_dir / inspector.code / _CONFIG_SNAPSHOT_FILE
    if not config_path.is_file():
        return make_result(
            inspector,
            status=RuleStatus.SKIP,
            summary="KPI 配置快照不可用",
            skip_reason="kpi_config_snapshot_missing",
            metadata={"result_state": "empty", "state_reason": "configuration_conflict"},
        )

    frozen_config = config_snapshot.load_config_snapshot(config_path)
    catalog = ctx.ensure_catalog()
    selection_by_unit = selector.select_measurement_units(frozen_config, catalog, task_id=ctx.task_id)
    source_errors: dict[str, selector.SourceFileError] = {}
    for selection in selection_by_unit.values():
        source_errors.update({error.relative_path: error for error in selection.source_errors})

    selected_paths: set[str] = set()
    selected_files = _selected_files(frozen_config, selection_by_unit)
    selected_paths.update(item["relative_path"] for item in selected_files)
    file_by_unit_path: dict[tuple[str, str], parser.ParsedCsvFile] = {}
    parsed_files: list[parser.ParsedCsvFile] = []
    for unit_id, selection in selection_by_unit.items():
        for source in selection.selection.source_files:
            relative = Path(source.relative_path)
            path = catalog.resolve_verified(relative)
            try:
                file = parser.parse_csv_path(
                    path,
                    relative_path=source.relative_path,
                    measurement_unit_id=unit_id,
                    period_minutes=selection.selection.period_minutes,
                    volume=selection.selection.volume,
                )
            except OSError:
                file = parser.ParsedCsvFile(
                    relative_path=source.relative_path,
                    measurement_unit_id=unit_id,
                    period_minutes=selection.selection.period_minutes,
                    volume=selection.selection.volume,
                    columns=(),
                    error=selector.SourceFileError(relative_path=source.relative_path, reason="file_read_failed"),
                )
            parsed_files.append(file)
            file_by_unit_path[(unit_id, source.relative_path)] = file
            if file.error is not None:
                source_errors[file.error.relative_path] = file.error
    source_error_count = len(source_errors)

    if not selected_files:
        status = RuleStatus.ERROR if source_errors else RuleStatus.SKIP
        reason = "source_files_unavailable" if source_errors else "no_matching_files"
        metadata = _base_metadata(frozen_config["generation_id"], source_error_count)
        metadata["state_reason"] = reason
        return make_result(
            inspector,
            status=status,
            summary="未选择可巡检的 KPI CSV" if not source_errors else "KPI 源文件选择失败",
            skip_reason=None if source_errors else reason,
            metadata=metadata,
        )

    parsed = parser.parse_task_files(parsed_files)
    if parsed.window is None:
        metadata = _base_metadata(frozen_config["generation_id"], source_error_count)
        metadata["state_reason"] = "no_valid_start_time"
        return make_result(
            inspector,
            status=RuleStatus.SKIP,
            summary="KPI 数据缺少有效 StarTime",
            skip_reason="no_valid_start_time",
            metadata=metadata,
        )

    evaluation = evaluator.evaluate_snapshot(frozen_config, parsed)
    evaluated_results = tuple(
        result for result in evaluation.results if selection_by_unit[result.measurement_unit_id].selection.source_files
    )
    if not evaluated_results:
        metadata = _base_metadata(frozen_config["generation_id"], source_error_count)
        metadata["state_reason"] = "no_effective_points"
        return make_result(
            inspector,
            status=RuleStatus.SKIP,
            summary="未产生可判定的 KPI 指标结果",
            skip_reason="no_effective_points",
            metadata=metadata,
        )

    task_id = str(frozen_config["task_id"])
    generation_id = str(frozen_config["generation_id"])
    rows: list[dict[str, Any]] = []
    evidences: dict[str, dict[str, Any]] = {}
    for result in evaluated_results:
        row, evidence = _result_and_evidence(
            result,
            parsed,
            task_id=task_id,
            generation_id=generation_id,
            frozen_config=frozen_config,
            selection_by_unit=selection_by_unit,
            file_by_unit_path=file_by_unit_path,
        )
        rows.append(row)
        evidences[row["evidence"]["evidence_id"]] = evidence

    needs_attention_count = sum(row["status"] in snapshot.NEEDS_ATTENTION_STATUSES for row in rows)
    result_state = "partial" if source_errors else "ready"
    state_reason = "partial_source_errors" if source_errors else None
    window = _window_payload(parsed)
    config_sha256 = snapshot.sha256_bytes(snapshot.canonical_json_bytes(frozen_config))
    unit_results: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        unit_results.setdefault(row["measurement_unit_id"], []).append(row)

    unit_summaries: list[dict[str, Any]] = []
    for unit in frozen_config["measurement_units"]:
        unit_id = str(unit["measurement_unit_id"])
        selection = selection_by_unit[unit_id]
        unit_rows = unit_results.get(unit_id, [])
        unit_attention = sum(row["status"] in snapshot.NEEDS_ATTENTION_STATUSES for row in unit_rows)
        if unit_rows:
            unit_status = "ready"
            unit_reason = selection.skip_reason
        elif selection.selection.source_files:
            unit_status = "empty"
            unit_reason = "no_effective_points"
        else:
            unit_status = "skipped"
            unit_reason = selection.skip_reason
        unit_summaries.append(
            {
                "measurement_unit_id": unit_id,
                "measurement_unit_name": unit["name_zh"],
                "measurement_unit_name_en": unit["name_en"],
                "measurement_unit_type": unit["measurement_unit_type"],
                "status": unit_status,
                "status_reason": unit_reason,
                "window": window,
                "selection": selection.selection.model_dump(mode="json"),
                "metric_results_total": len(unit_rows),
                "needs_attention_total": unit_attention,
            }
        )

    status_counts = {status: 0 for status in snapshot.UNIT_STATUSES}
    for item in unit_summaries:
        status_counts[item["status"]] += 1
    primary_counts = {key: 0 for key in snapshot.PRIMARY_BEHAVIOR_COUNT_KEYS}
    status_totals = {"data_error": 0, "unjudgeable": 0, "no_baseline": 0}
    for row in rows:
        primary_counts[row["primary_behavior"]] += 1
        if row["status"] in status_totals:
            status_totals[row["status"]] += 1

    summary = {
        "schema_version": snapshot.SUMMARY_SCHEMA_VERSION,
        "task_id": task_id,
        "generation_id": generation_id,
        "rule_version": inspector.rule_version,
        "config_snapshot_sha256": config_sha256,
        "generated_at": snapshot.utc_millis(),
        "result_state": result_state,
        "state_reason": state_reason,
        "task_context": frozen_config["task_context"],
        "counts": {
            "measurement_units_total": len(unit_summaries),
            "measurement_units_ready": status_counts["ready"],
            "measurement_units_empty": status_counts["empty"],
            "measurement_units_skipped": status_counts["skipped"],
            "measurement_units_unjudgeable": status_counts["unjudgeable"],
            "measurement_units_configuration_conflict": status_counts["configuration_conflict"],
            "measurement_units_data_error": status_counts["data_error"],
            "metric_results_total": len(rows),
            "needs_attention_total": needs_attention_count,
            "team_focus_total": sum(row["is_team_focus"] for row in rows),
            "all_metrics_total": len(rows),
            "data_error_total": status_totals["data_error"],
            "unjudgeable_total": status_totals["unjudgeable"],
            "no_baseline_total": status_totals["no_baseline"],
            "evidence_available_total": len(evidences),
        },
        "primary_behavior_counts": primary_counts,
        "units": unit_summaries,
    }
    draft = snapshot.SnapshotDraft(
        task_id=task_id,
        generation_id=generation_id,
        generated_at=summary["generated_at"],
        task_context=frozen_config["task_context"],
        config_snapshot=frozen_config,
        summary=summary,
        rows=rows,
        evidences=evidences,
        selected_files=selected_files,
        excluded_counts=_excluded_counts(ctx, frozen_config, selection_by_unit, selected_paths),
    )
    snapshot.publish_snapshot(ctx.data_dir, draft)

    if source_errors:
        status = RuleStatus.ERROR
        summary_text = f"KPI v7 检查完成，存在源文件错误：{len(rows)} 个指标结果"
    elif needs_attention_count:
        status = RuleStatus.FAIL
        summary_text = f"KPI v7 检查发现需处理指标：{needs_attention_count}/{len(rows)} 个结果"
    else:
        status = RuleStatus.PASS
        summary_text = f"KPI v7 检查通过：{len(rows)} 个指标结果"
    metrics = _result_metrics(
        len(selected_files),
        len(frozen_config["measurement_units"]),
        len(rows),
        needs_attention_count,
    )
    metadata = {
        "generation_id": generation_id,
        "result_state": result_state,
        "state_reason": state_reason,
        "source_error_count": source_error_count,
        "metric_result_count": len(rows),
        "needs_attention_count": needs_attention_count,
        "measurement_unit_count": len(frozen_config["measurement_units"]),
    }
    return make_result(
        inspector,
        status=status,
        summary=summary_text,
        metrics=metrics,
        metadata=metadata,
    )


inspector.prepare.run = _prepare
inspector.run = _run
registry.register(inspector)


if __name__ == "__main__":
    from app.cli import run_single_rule

    run_single_rule(inspector.code)
