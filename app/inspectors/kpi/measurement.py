"""kpi.measurement_units（P1）：KPI v8 发现与判定编排。

PREPARE 负责任务发现并发布任务快照；INSPECT 只读快照，按冻结文件执行逐列
×逐对象判定，并发布结果、摘要和证据。原始包保持只读。
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.inspectors.base import Inspector, PrepareSpec
from app.inspectors.registry import registry
from app.models.db import session_factory
from app.models.kpi_v8 import KpiDataStatusV8, KpiJudgmentStatusV8
from app.models.schemas import Priority, RuleCategory, RuleStatus, Severity
from app.services.executor import RuleContext, make_result
from app.services.kpi_v8 import baseline_service, threshold_service
from app.services.kpi_v8.column_ignore import ignored_columns
from app.services.kpi_v8.discovered import sync_discovered_metrics_from_snapshot
from app.services.kpi_v8.discovery import (
    AliasInput,
    DiscoveryColumn,
    DiscoveryColumnConflict,
    DiscoveryError,
    DiscoveryFileRecord,
    DiscoveryFileStatus,
    DiscoveryMetricResourceInput,
    DiscoveryObject,
    DiscoveryPending,
    DiscoveryPendingKind,
    DiscoveryQuality,
    DiscoveryResult,
    DiscoveryUnitInput,
    DiscoveryUnitResult,
    DiscoveryUnitStatus,
    _parse_file,
    discover_task,
)
from app.services.kpi_v8.evaluator import (
    EvaluationConfig,
    EvaluationThreshold,
    MetricEvaluation,
    MetricMatcher,
    _parse_number,
    _row_quality,
    evaluate_task,
)
from app.services.kpi_v8.presets import ensure_kpi_v8_presets, get_preset_setting
from app.services.kpi_v8.repository import list_unit_fragments
from app.services.kpi_v8.resources import normalize_text_key
from app.services.kpi_v8.snapshot import SNAPSHOT_DIR_NAME, SNAPSHOT_FILE_NAME, publish_snapshot

inspector = Inspector(
    code="kpi.measurement_units",
    name="KPI 测量单元检查",
    category=RuleCategory.KPI,
    severity=Severity.MEDIUM,
    priority=Priority.P1,
    rule_version="8.0.1",
    description="按测量单元发现 KPI CSV 并执行可配置阈值判定",
    recommendation="处理源文件格式错误、配置冲突、数据缺失与需处理的指标结果",
    source_refs=["kpi_all"],
    run_on_no_match=True,
    outputs_metrics=[
        {"key": "source_files", "label": "来源文件数", "unit": "个"},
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

_RESULT_SCHEMA_VERSION = "patrolx.kpi.result.v8/1"
_EVIDENCE_SCHEMA_VERSION = "patrolx.kpi.evidence.v8/1"
_TIME_KEYS = {"star_time", "startime", "start_time", "starttime", "测量开始时间"}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _config_version(
    units: list[DiscoveryUnitInput],
    metric_resources: list[DiscoveryMetricResourceInput],
    aliases: list[AliasInput],
    thresholds: dict[str, Any],
) -> str:
    """对发现与判定输入配置生成内容指纹；任务快照据此冻结来源配置。"""
    import dataclasses

    payload = {
        "rule_code": inspector.code,
        "units": [dataclasses.asdict(item) for item in units],
        "metric_resources": [dataclasses.asdict(item) for item in metric_resources],
        "aliases": [dataclasses.asdict(item) for item in aliases],
        "thresholds": thresholds,
    }
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"sha256:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"


def _discovery_inputs() -> tuple[
    list[DiscoveryUnitInput],
    tuple[list[DiscoveryMetricResourceInput], list[AliasInput]],
    str,
]:
    """从长期资源目录读取发现输入；不读取任何单元—指标关系。"""
    units: list[DiscoveryUnitInput] = []
    metric_resources: list[DiscoveryMetricResourceInput] = []
    aliases: list[AliasInput] = []
    from app.models.db import KpiV8MetricAlias, KpiV8Resource

    with session_factory() as session:
        resources = session.query(KpiV8Resource).order_by(KpiV8Resource.resource_id).all()
        for resource in resources:
            if not resource.enabled:
                continue
            if resource.resource_type == "MU":
                fragments = tuple(
                    item.fragment for item in list_unit_fragments(session, resource.resource_id) if item.enabled
                )
                units.append(
                    DiscoveryUnitInput(
                        unit_id=resource.resource_id,
                        code=resource.resource_code,
                        name_zh=resource.name_zh,
                        name_en=resource.name_en,
                        fragments=fragments or (resource.resource_code,),
                        enabled=resource.enabled,
                    )
                )
            elif resource.resource_type == "ME":
                metric_resources.append(
                    DiscoveryMetricResourceInput(
                        resource_id=resource.resource_id,
                        name_zh=resource.name_zh,
                        name_en=resource.name_en,
                        semantic_key=resource.semantic_key,
                        uom_code=resource.uom_code,
                        enabled=resource.enabled,
                    )
                )
        thresholds = get_preset_setting(session, "thresholds")
        alias_rows = session.query(KpiV8MetricAlias).order_by(KpiV8MetricAlias.alias_id).all()
        for alias in alias_rows:
            if alias.enabled:
                aliases.append(
                    AliasInput(
                        metric_resource_id=alias.metric_resource_id,
                        normalized_alias=alias.normalized_alias,
                        origin=alias.origin,
                    )
                )
    config_version = _config_version(units, metric_resources, aliases, thresholds)
    return units, (metric_resources, aliases), config_version


def _prepare(ctx: RuleContext) -> str:
    """执行任务发现并发布任务快照。"""
    ensure_kpi_v8_presets(session_factory().bind)
    units, (metric_resources, aliases), config_version = _discovery_inputs()
    discovery = discover_task(
        root=ctx.data_dir,
        task_id=ctx.task_id,
        units=units,
        metric_resources=metric_resources,
        aliases=aliases,
        config_version=config_version,
    )
    snapshot = publish_snapshot(ctx.data_dir, discovery, ignored_columns=ignored_columns())
    sync_discovered_metrics_from_snapshot(json.loads(snapshot.path.read_text(encoding="utf-8")))
    return "REBUILT"


def _snapshot_discovery(payload: dict[str, Any]) -> DiscoveryResult:
    """把快照 JSON 还原成评估所需的发现对象；不重新解析 CSV。"""
    units: dict[str, DiscoveryUnitResult] = {}
    for unit in payload["units"]:
        columns = tuple(
            DiscoveryColumn(
                source_column_key=item["source_column_key"],
                raw_header=item["raw_header"],
                semantic_key=item["semantic_key"],
                display_unit=item.get("display_unit"),
                matched_metric_resource_id=item.get("matched_metric_resource_id"),
                match_state=item["match_state"],
                candidate_metric_resource_ids=tuple(item.get("candidate_metric_resource_ids", ())),
                display_only=item.get("display_only", False),
                source_files=tuple(item.get("source_files", ())),
                data_status=item["data_status"],
            )
            for item in unit["columns"]
        )
        objects = tuple(
            DiscoveryObject(
                object_key=item["object_key"],
                object_name=item["object_name"],
                dimension_values=dict(item.get("dimension_values", {})),
                missing_dimensions=tuple(item.get("missing_dimensions", ())),
                source_files=tuple(item.get("source_files", ())),
            )
            for item in unit.get("objects", ())
        )
        errors = tuple(DiscoveryError(code=item["code"], message=item["message"]) for item in unit.get("errors", ()))
        units[unit["unit_id"]] = DiscoveryUnitResult(
            unit_id=unit["unit_id"],
            code=unit["code"],
            name_zh=unit["name_zh"],
            name_en=unit["name_en"],
            status=DiscoveryUnitStatus(unit["status"]),
            candidate_files=tuple(unit.get("candidate_files", ())),
            evaluated_files=tuple(unit.get("evaluated_files", ())),
            evaluated_period=unit.get("evaluated_period"),
            evaluated_period_degraded=unit.get("evaluated_period_degraded", False),
            dimensions=tuple(unit.get("dimensions", ())),
            columns=columns,
            column_conflicts=tuple(
                DiscoveryColumnConflict(
                    source_column_key=item["source_column_key"],
                    code=item["code"],
                    raw_headers=tuple(item["raw_headers"]),
                    message=item["message"],
                )
                for item in unit.get("column_conflicts", ())
            ),
            errors=errors,
            objects=objects,
            quality=DiscoveryQuality(**unit.get("quality", {})),
        )
    files = tuple(
        DiscoveryFileRecord(
            path=item["path"],
            status=DiscoveryFileStatus(item["status"]),
            encoding=item["encoding"],
            encoding_fallback=item.get("encoding_fallback", False),
            unit_ids=tuple(item.get("unit_ids", ())),
            unit_id=item.get("unit_id"),
            csv_unit_name=item.get("csv_unit_name"),
            csv_unit_name_present=item.get("csv_unit_name_present", False),
            period=item.get("period"),
            volume=item.get("volume"),
            reason=item.get("reason"),
        )
        for item in payload.get("files", ())
    )
    pending = tuple(
        DiscoveryPending(
            kind=DiscoveryPendingKind(item["kind"]),
            path=item["path"],
            unit_ids=tuple(item.get("unit_ids", ())),
            detail=item.get("detail", ""),
        )
        for item in payload.get("pending", ())
    )
    return DiscoveryResult(
        task_id=payload["task_id"],
        config_version=payload["config_version"],
        files=files,
        units=units,
        pending=pending,
        ignored_files=tuple(payload.get("ignored_files", ())),
    )


def _thresholds(payload: dict[str, Any]) -> tuple[EvaluationThreshold, ...] | None:
    """把外置阈值声明转换为评估器规则；无声明时使用内置默认预置。"""
    managed = threshold_service.get_evaluation_thresholds()
    if managed is not None:
        return managed
    with session_factory() as session:
        setting = get_preset_setting(session, "thresholds")
    items = setting.get("items")
    if not isinstance(items, list) or not items:
        return None

    thresholds: list[EvaluationThreshold] = []
    metric_ids = {item["matched_metric_resource_id"] for item in payload["units"][0]["columns"]}
    for item in items:
        try:
            matcher = MetricMatcher(item["matcher"])
        except ValueError:
            continue
        comparison = item["comparison"]
        kwargs: dict[str, Any] = {
            "matcher": matcher,
            "unit_id": item.get("unit_resource_id", "*"),
            "column_key": item.get("metric_resource_id", "*"),
            "sustained_points": item["sustained_points"],
            "severity": item["severity"],
            "source": "preset",
        }
        if comparison == "less_than":
            kwargs["warn_below"] = item["warn_threshold"]
            kwargs["fail_below"] = item["fail_threshold"]
        elif comparison == "greater_than":
            kwargs["warn_above"] = item["warn_threshold"]
            kwargs["fail_above"] = item["fail_threshold"]
        else:
            continue
        if kwargs["column_key"] not in {"*", *metric_ids}:
            continue
        thresholds.append(EvaluationThreshold(**kwargs))
    return tuple(thresholds) or None


def _ignored_columns(payload: dict[str, Any]) -> dict[str, set[str]]:
    return {
        unit["unit_id"]: {item["source_column_key"] for item in unit["columns"] if item.get("ignored")}
        for unit in payload["units"]
    }


def _metric_payload(item: MetricEvaluation) -> dict[str, Any]:
    return {
        "unit_id": item.unit_id,
        "source_column_key": item.source_column_key,
        "metric_resource_id": item.metric_resource_id,
        "object_key": item.object_key,
        "object_name": item.object_name,
        "value": item.value,
        "unit": item.unit,
        "evaluated_period": item.evaluated_period,
        "data_status": item.data_status.value,
        "judgment": {
            "status": item.judgment_status.value,
            "need_action": item.need_action,
            "threshold_source": item.threshold_source.value,
            "baseline_source": item.baseline_source.value,
            "sustained_points": item.sustained_points,
            "sustained_required": item.sustained_required,
        },
        "quality": item.quality.model_dump(mode="json"),
        "severity": item.severity.value if item.severity is not None else None,
    }


def _evidence_path(task_root: Path, item: MetricEvaluation) -> Path:
    from urllib.parse import quote

    unit = quote(item.unit_id, safe="")
    object_key = quote(item.object_key, safe="")
    column = quote(item.source_column_key, safe="")
    return task_root / SNAPSHOT_DIR_NAME / "evidence" / unit / column / f"{object_key}.json"


def _utc_timestamp(value: str) -> str | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """写入单文件 JSON；发布使用同目录临时文件和 rename，避免半成品。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    content = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        with staging.open("wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staging, path)
    except BaseException:
        staging.unlink(missing_ok=True)
        raise


def _build_evidence(
    root: Path,
    payload: dict[str, Any],
    discovery: DiscoveryResult,
    item: MetricEvaluation,
) -> dict[str, Any]:
    unit = discovery.units[item.unit_id]
    rows_by_object: dict[str, list[tuple[Path, list[str], list[str]]]] = {}
    for relative in unit.evaluated_files:
        path = root / relative
        try:
            parsed = _parse_file(root, path)
        except (OSError, ValueError):
            continue
        if parsed.header is None:
            continue
        rows_by_object.setdefault(item.object_key, []).extend((path, parsed.header, row) for row in parsed.rows)

    points: list[dict[str, Any]] = []
    source_files: set[str] = set()
    for _path, header, row in rows_by_object.get(item.object_key, []):
        normalized = [normalize_text_key(value) for value in header]
        if item.source_column_key not in normalized:
            continue
        value_index = normalized.index(item.source_column_key)
        reliability_index = normalized.index("reliability") if "reliability" in normalized else None
        cause_index = normalized.index("cause") if "cause" in normalized else None
        timestamp_index = next((index for index, key in enumerate(normalized) if key in _TIME_KEYS), None)
        reliability = (
            row[reliability_index].strip() if reliability_index is not None and reliability_index < len(row) else ""
        )
        cause = row[cause_index].strip() if cause_index is not None and cause_index < len(row) else ""
        raw_value = row[value_index].strip() if value_index < len(row) else ""
        effective = (
            reliability.lower() == "reliable"
            and not cause
            and _row_quality(row, reliability_index) == "reliable"
            and _parse_number(raw_value) is not None
        )
        timestamp = (
            _utc_timestamp(row[timestamp_index].strip())
            if timestamp_index is not None and timestamp_index < len(row)
            else None
        )
        if timestamp is not None:
            points.append(
                {
                    "timestamp": timestamp,
                    "value": _parse_number(raw_value),
                    "reliability": reliability,
                    "cause": cause,
                    "included_in_calculation": effective,
                }
            )
        source_files.add(_path.relative_to(root).as_posix())
    return {
        "schema_version": _EVIDENCE_SCHEMA_VERSION,
        "task_id": payload["task_id"],
        "unit_id": item.unit_id,
        "object_key": item.object_key,
        "source_column_key": item.source_column_key,
        "file_path": f"kpi_v8/evidence/{item.unit_id}/{item.source_column_key}/{item.object_key}.json",
        "evaluated_period": item.evaluated_period,
        "points": points,
    }


def _result_summary(
    payload: dict[str, Any],
    discovery: DiscoveryResult,
    evaluation: Any,
    *,
    generated_at: str,
) -> tuple[dict[str, Any], list[MetricEvaluation]]:
    """构建任务级 v8 摘要；返回摘要与扁平结果列表。"""
    unit_payloads: list[dict[str, Any]] = []
    flat: list[MetricEvaluation] = []
    for unit_id, unit in discovery.units.items():
        unit_metrics = [item for item in evaluation.metrics if item.unit_id == unit_id]
        flat.extend(unit_metrics)
        unit_payloads.append(
            {
                "unit_id": unit_id,
                "code": unit.code,
                "name_zh": unit.name_zh,
                "object_count": len(unit.objects) or len({item.object_key for item in unit_metrics}),
                "metrics_total": len(unit_metrics),
                "needs_attention_total": sum(item.need_action for item in unit_metrics),
                "metrics": [_metric_payload(item) for item in unit_metrics],
            }
        )

    needs_attention = sum(item.need_action for item in flat)
    format_errors = len(
        {item.path for item in discovery.pending if item.kind == DiscoveryPendingKind.FORMAT_ERROR and item.path}
    )
    if format_errors:
        result_status = "partial"
        state_reason = "source_errors"
    elif any(item.data_status == KpiDataStatusV8.CONFIG_CONFLICT for item in flat):
        result_status = "partial"
        state_reason = "config_conflicts"
    elif any(item.data_status == KpiDataStatusV8.UNDECIDABLE for item in flat):
        result_status = "partial"
        state_reason = "undecidable"
    else:
        result_status = "ready"
        state_reason = None

    ignored_total = sum(
        1 for unit_payload in payload["units"] for column in unit_payload["columns"] if column.get("ignored")
    )
    summary = {
        "schema_version": _RESULT_SCHEMA_VERSION,
        "task_id": payload["task_id"],
        "generated_at": generated_at,
        "config_version": payload["config_version"],
        "rule_version": inspector.rule_version,
        "status": result_status,
        "state_reason": state_reason,
        "counts": {
            "units_total": len(discovery.units),
            "metrics_total": sum(len(unit.columns) for unit in discovery.units.values()),
            "metric_results_total": len(flat),
            "needs_attention_total": needs_attention,
            "no_data_total": sum(item.data_status == KpiDataStatusV8.NO_DATA for item in flat),
            "conflict_total": sum(item.kind == DiscoveryPendingKind.METRIC_CONFLICT for item in discovery.pending),
            "ignored_columns_total": ignored_total,
        },
        "pending_total": len(discovery.pending),
        "units": unit_payloads,
    }
    return summary, flat


def _run(ctx: RuleContext) -> Any:
    """读取任务快照并发布 v8 判定产物。"""
    snapshot_path = ctx.data_dir / SNAPSHOT_DIR_NAME / SNAPSHOT_FILE_NAME
    if not snapshot_path.is_file():
        return make_result(
            inspector,
            status=RuleStatus.SKIP,
            summary="KPI v8 任务快照不存在",
            skip_reason="snapshot_missing",
            metrics=[],
        )
    try:
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return make_result(
            inspector,
            status=RuleStatus.ERROR,
            summary="KPI v8 任务快照不可读",
            metrics=[],
            metadata={"error": str(exc)},
        )

    discovery = _snapshot_discovery(payload)
    if not any(unit.candidate_files for unit in discovery.units.values()):
        return make_result(
            inspector,
            status=RuleStatus.SKIP,
            summary="未发现可识别测量单元的 KPI 文件",
            skip_reason="no_recognized_unit",
            metrics=[],
        )

    evaluation = evaluate_task(
        ctx.data_dir,
        discovery,
        thresholds=_thresholds(payload),
        baselines=baseline_service.get_evaluation_baselines(str(payload["config_version"])),
        ignored_columns=_ignored_columns(payload),
        evaluation_config=EvaluationConfig(
            volume_merge_strategy=payload.get("evaluation_config", {}).get("volume_merge_strategy", "volume_0")
        ),
    )

    generated_at = _utc_now()
    summary, flat = _result_summary(payload, discovery, evaluation, generated_at=generated_at)
    result_rows_by_unit: dict[str, list[dict[str, Any]]] = {unit_id: [] for unit_id in discovery.units}
    for item in flat:
        row = _metric_payload(item)
        result_rows_by_unit[item.unit_id].append(row)
        evidence = _build_evidence(ctx.data_dir, payload, discovery, item)
        _write_json(_evidence_path(ctx.data_dir, item), evidence)

    for unit_id, unit in discovery.units.items():
        unit_metrics = [item for item in flat if item.unit_id == unit_id]
        _write_json(
            ctx.data_dir / SNAPSHOT_DIR_NAME / "results" / f"{unit_id}.json",
            {
                "schema_version": _RESULT_SCHEMA_VERSION,
                "task_id": payload["task_id"],
                "generated_at": generated_at,
                "config_version": payload["config_version"],
                "unit_id": unit_id,
                "code": unit.code,
                "object_count": len(unit.objects) or len({item.object_key for item in unit_metrics}),
                "metrics": result_rows_by_unit[unit_id],
                "counts": {
                    "metrics_total": len(unit_metrics),
                    "needs_attention_total": sum(item.need_action for item in unit_metrics),
                },
            },
        )
    _write_json(ctx.data_dir / SNAPSHOT_DIR_NAME / "summary.json", summary)

    needs_attention = [item for item in flat if item.need_action]
    format_errors = len(
        {item.path for item in discovery.pending if item.kind == DiscoveryPendingKind.FORMAT_ERROR and item.path}
    )
    if format_errors:
        status = RuleStatus.ERROR
        total_results = sum(len(unit.columns) for unit in discovery.units.values())
        summary_text = f"KPI v8 检查存在源文件错误：{len(flat)}/{total_results} 个结果"
    elif any(item.judgment_status == KpiJudgmentStatusV8.FAIL for item in needs_attention):
        status = RuleStatus.FAIL
        summary_text = f"KPI v8 检查发现失败指标：{len(needs_attention)} 个结果"
    elif needs_attention:
        status = RuleStatus.WARN
        summary_text = f"KPI v8 检查发现需处理指标：{len(needs_attention)} 个结果"
    else:
        status = RuleStatus.PASS
        summary_text = f"KPI v8 检查通过：{len(flat)} 个结果"

    metrics = [
        {"key": "source_files", "label": "来源文件数", "value": len(discovery.files), "unit": "个"},
        {"key": "measurement_units", "label": "测量单元数", "value": len(discovery.units), "unit": "个"},
        {"key": "metric_results", "label": "指标结果数", "value": len(flat), "unit": "个"},
        {"key": "needs_attention", "label": "需处理结果数", "value": len(needs_attention), "unit": "个"},
    ]
    metadata = {
        "snapshot_sha256": payload.get("snapshot_sha256"),
        "source_error_count": format_errors,
        "metric_result_count": len(flat),
        "needs_attention_count": len(needs_attention),
        "measurement_unit_count": len(discovery.units),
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
