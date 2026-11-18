"""把任务终态现场投影为可查询的 v6 KPI 结果与历史点。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.models.schemas import InspectionTask, Product
from app.services import store, task_db
from app.services.kpi_history import KPI_RULE_CODE
from app.services.kpi_point_daily_aggregate import build_kpi_daily_aggregates
from app.services.kpi_point_store import (
    PointFile,
    PointGeneration,
    iter_generation_points,
    load_point_generation,
)

logger = get_logger("patrolx.kpi_v6_terminal_publish")

_NO_ATTENTION_SPECIAL_STATES = {
    "not_applicable",
    "no_action",
    "no_baseline",
    "all_zero",
    "zero_denominator",
}
_SPECIAL_STATE_BY_REASON = {
    "no_current_data": "no_data",
    "dependency_missing": "no_data",
    "all_zero": "all_zero",
    "zero_denominator": "zero_denominator",
    "no_baseline": "no_baseline",
    "no_action": "no_action",
    "not_applicable": "not_applicable",
}


def _task_network_element_type(task: InspectionTask) -> str | None:
    """只从任务元数据 product 解析网元类型，未知值不猜测作用域。"""
    customer = task.system.customer if task.system is not None else {}
    value = customer.get("product")
    if not isinstance(value, str):
        return None
    try:
        return Product(value).value
    except ValueError:
        return None


def _daily_health_metrics(rule_result: object) -> list[dict[str, Any]]:
    metadata = getattr(rule_result, "metadata", None)
    if not isinstance(metadata, dict):
        return []
    daily_health = metadata.get("daily_health")
    if not isinstance(daily_health, dict):
        return []
    metrics = daily_health.get("metrics")
    if not isinstance(metrics, list):
        return []
    return [metric for metric in metrics if isinstance(metric, dict)]


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = item.strip() if isinstance(item, str) else ""
        if text and text not in result:
            result.append(text)
    return result


def _source_files(metric: dict[str, Any]) -> list[str]:
    files: list[str] = []
    objects = metric.get("objects")
    if not isinstance(objects, list):
        return files
    for item in objects:
        if not isinstance(item, dict):
            continue
        for source_file in _string_list(item.get("source_files")):
            if source_file not in files:
                files.append(source_file)
    return files


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _integer(value: object) -> int:
    return int(value) if isinstance(value, int) and value >= 0 else 0


def _special_state(current_status: str, current_reason: str) -> str | None:
    explicit = _SPECIAL_STATE_BY_REASON.get(current_reason)
    if explicit is not None:
        return explicit
    if current_status == "not_applicable":
        return "not_applicable"
    return None


def _decision(current_status: str) -> str:
    return {
        "normal": "pass",
        "warn": "warn",
        "fail": "fail",
        "unable_to_judge": "unjudgeable",
        "pending_config": "needs_config",
        "not_applicable": "not_applicable",
    }.get(current_status, "unjudgeable")


def _attention_group(
    *,
    current_status: str,
    trend_status: str,
    special_state: str | None,
) -> str | None:
    if special_state in _NO_ATTENTION_SPECIAL_STATES:
        return None
    if current_status == "fail":
        return "failure"
    if current_status == "warn":
        return "warning"
    if current_status == "normal" and trend_status == "worsened":
        return "trend_degraded"
    if current_status == "unable_to_judge":
        return "unjudgeable"
    if current_status == "pending_config":
        return "needs_config"
    return None


def _formula(role: str, config: dict[str, Any], metric: dict[str, Any]) -> str | None:
    if role != "derived":
        return None
    explicit = metric.get("formula") or config.get("formula")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    numerator = config.get("numerator_metric_id")
    denominator = config.get("denominator_metric_id")
    if isinstance(numerator, str) and isinstance(denominator, str):
        return f"{numerator} / {denominator} * 100"
    return None


def _fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _metric_result(
    *,
    task: InspectionTask,
    network_element_type: str,
    scope_item: task_db.KpiScopeItemData,
    metric: dict[str, Any],
    evidence_available: bool,
    published_at: datetime,
) -> task_db.KpiMetricResultData:
    config = scope_item.config_snapshot
    role = str(metric.get("role") or scope_item.metric_kind or "base")
    current_status = str(metric.get("current_status") or "unable_to_judge")
    current_reason = str(metric.get("current_reason") or "no_data")
    current_reason_text = str(metric.get("current_reason_text") or "缺少可判定数据")
    trend_status = str(metric.get("trend_status") or "no_baseline")
    special_state = _special_state(current_status, current_reason)
    decision = _decision(current_status)
    needs_attention_group = _attention_group(
        current_status=current_status,
        trend_status=trend_status,
        special_state=special_state,
    )
    today_value = _number(metric.get("today_value"))
    yesterday_value = _number(metric.get("yesterday_value"))
    change = _number(metric.get("delta"))
    unit_value = metric.get("display_unit") or config.get("display_unit")
    unit = str(unit_value) if isinstance(unit_value, str) and unit_value else None
    importance_value = metric.get("importance") or config.get("importance") or "normal"
    importance = str(importance_value)
    source_files = _source_files(metric)
    raw_source_names = _string_list(metric.get("raw_source_names")) or _string_list(config.get("raw_source_names"))
    objects = metric.get("objects")
    effective_point_count = sum(_integer(item.get("valid_count")) for item in objects or [] if isinstance(item, dict))
    result_payload = {
        "metric_role": role,
        "current_status": current_status,
        "current_reason": current_reason,
        "current_reason_text": current_reason_text,
        "trend_status": trend_status,
        "trend_reason": metric.get("trend_reason"),
        "evidence_available": evidence_available,
        "raw_source_names": raw_source_names,
        "source_files": source_files,
        "formula": _formula(role, config, metric),
    }
    identity_payload = {
        "task_id": task.task_id,
        "network_element_type": network_element_type,
        "measurement_unit_id": scope_item.measurement_unit_id,
        "metric_resource_id": scope_item.metric_resource_id,
        "decision": decision,
        "special_state": special_state,
        "yesterday_trend": trend_status,
        "needs_attention_group": needs_attention_group,
        "today_value": today_value,
        "yesterday_value": yesterday_value,
        "change": change,
        "unit": unit,
        "importance": importance,
        "reason": current_reason_text,
        "effective_point_count": effective_point_count,
        "result_payload": result_payload,
    }
    return task_db.KpiMetricResultData(
        task_id=task.task_id,
        network_element_type=network_element_type,
        measurement_unit_id=scope_item.measurement_unit_id,
        metric_resource_id=scope_item.metric_resource_id,
        source_rule_code=KPI_RULE_CODE,
        decision=decision,
        special_state=special_state,
        yesterday_trend=trend_status,
        needs_attention_group=needs_attention_group,
        today_value=today_value,
        yesterday_value=yesterday_value,
        change=change,
        unit=unit,
        importance=importance,
        reason=current_reason_text,
        effective_point_count=effective_point_count,
        result_payload=result_payload,
        result_fingerprint=_fingerprint(identity_payload),
        published_at=published_at,
    )


def _missing_metric_result(
    *,
    task: InspectionTask,
    network_element_type: str,
    scope_item: task_db.KpiScopeItemData,
    evidence_available: bool,
    published_at: datetime,
) -> task_db.KpiMetricResultData:
    config = scope_item.config_snapshot
    return _metric_result(
        task=task,
        network_element_type=network_element_type,
        scope_item=scope_item,
        metric={
            "role": scope_item.metric_kind,
            "current_status": "unable_to_judge",
            "current_reason": "no_current_data",
            "current_reason_text": "缺少可用的 KPI 现场数据",
            "trend_status": "no_baseline",
            "today_value": None,
            "yesterday_value": None,
            "delta": None,
            "display_unit": config.get("display_unit"),
            "importance": config.get("importance"),
            "objects": [],
        },
        evidence_available=evidence_available,
        published_at=published_at,
    )


def _parse_utc_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _point_file_data(
    generation: PointGeneration,
    point_file: PointFile,
    *,
    created_at: datetime,
) -> task_db.KpiPointFileData:
    measurement_unit_id = point_file.partition["measurement_unit_id"]
    metric_resource_id = point_file.partition["metric_resource_id"]
    data_date = date.fromisoformat(point_file.partition["data_date"])
    return task_db.KpiPointFileData(
        file_id=point_file.file_id,
        generation_id=generation.generation_id,
        task_id=generation.task_id,
        network_element_type=generation.network_element_type,
        source_rule_code=generation.source_rule_code,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
        partition_key=(
            f"{generation.network_element_type}/{generation.source_rule_code}/"
            f"{measurement_unit_id}/{metric_resource_id}/{data_date.isoformat()}"
        ),
        data_date=data_date,
        relative_path=point_file.relative_path,
        sha256=point_file.sha256,
        byte_count=point_file.byte_count,
        row_count=point_file.row_count,
        row_group_count=point_file.row_group_count,
        min_measured_at=_parse_utc_datetime(point_file.min_measured_at),
        max_measured_at=_parse_utc_datetime(point_file.max_measured_at),
        min_object_key=point_file.min_object_key,
        max_object_key=point_file.max_object_key,
        created_at=created_at,
        purged_at=None,
    )


def _point_generation_data(
    generation: PointGeneration,
    *,
    generation_seq: int,
) -> task_db.KpiPointGenerationData:
    created_at = _parse_utc_datetime(generation.created_at) or datetime.now(UTC)
    files = tuple(_point_file_data(generation, point_file, created_at=created_at) for point_file in generation.files)
    return task_db.KpiPointGenerationData(
        generation_id=generation.generation_id,
        task_id=generation.task_id,
        network_element_type=generation.network_element_type,
        source_rule_code=generation.source_rule_code,
        owner_key=f"rule:{generation.source_rule_code}",
        rule_version=generation.rule_version,
        generation_seq=generation_seq,
        status="active",
        manifest_path=generation.manifest_path,
        manifest_digest=generation.manifest_digest,
        schema_version=generation.schema_version,
        file_count=generation.file_count,
        point_count=generation.point_count,
        byte_count=generation.byte_count,
        min_measured_at=_parse_utc_datetime(generation.min_measured_at),
        max_measured_at=_parse_utc_datetime(generation.max_measured_at),
        failure_reason=None,
        files_purged_at=None,
        created_at=created_at,
        validated_at=datetime.now(UTC),
        activated_at=None,
        superseded_at=None,
        cleaned_at=None,
        files=files,
    )


def publish_kpi_v6_from_scene(task: InspectionTask, *, output: Path | None = None) -> int:
    """读取当前现场并全量发布 v6 结果；KPI 规则未冻结时安全 no-op。"""
    network_element_type = _task_network_element_type(task)
    if network_element_type is None:
        return 0
    rule_snapshot = task_db.get_rule_scope_snapshot(
        task.task_id,
        network_element_type=network_element_type,
    )
    frozen_rule_codes = {item.rule_code for item in rule_snapshot.items} if rule_snapshot is not None else set()
    if KPI_RULE_CODE not in frozen_rule_codes:
        logger.info(
            "task_kpi_v6_publish_skipped",
            task_id=task.task_id,
            network_element_type=network_element_type,
            reason="kpi_rule_not_in_frozen_scope",
        )
        return 0
    snapshot = task_db.get_kpi_scope_snapshot(
        task.task_id,
        network_element_type=network_element_type,
    )
    if snapshot is None:
        return 0

    base = output or settings.output
    rule_result = store.load_rule_result(base, task.task_id, KPI_RULE_CODE)
    metadata = getattr(rule_result, "metadata", None)
    point_generation_metadata = metadata.get("point_generation") if isinstance(metadata, dict) else None
    generation_id = (
        point_generation_metadata.get("generation_id") if isinstance(point_generation_metadata, dict) else None
    )
    if not isinstance(generation_id, str) or not generation_id.strip():
        raise ValueError("KPI 规则结果缺少 point_generation.generation_id")

    task_root = base / task.task_id
    generation = load_point_generation(task_root, generation_id)
    if generation.task_id != task.task_id:
        raise ValueError("KPI point generation 不属于当前任务")
    if generation.network_element_type != network_element_type:
        raise ValueError("KPI point generation 网元类型不一致")
    if generation.source_rule_code != KPI_RULE_CODE:
        raise ValueError("KPI point generation 来源规则不一致")

    metrics_by_identity = {
        (str(metric.get("measurement_unit_id")), str(metric.get("metric_resource_id"))): metric
        for metric in _daily_health_metrics(rule_result)
    }
    published_at = datetime.now(UTC)
    results: list[task_db.KpiMetricResultData] = []
    for scope_item in snapshot.items:
        identity = (scope_item.measurement_unit_id, scope_item.metric_resource_id)
        metric = metrics_by_identity.get(identity)
        if metric is None:
            results.append(
                _missing_metric_result(
                    task=task,
                    network_element_type=network_element_type,
                    scope_item=scope_item,
                    evidence_available=True,
                    published_at=published_at,
                )
            )
        else:
            results.append(
                _metric_result(
                    task=task,
                    network_element_type=network_element_type,
                    scope_item=scope_item,
                    metric=metric,
                    evidence_available=True,
                    published_at=published_at,
                )
            )
    active_generation = task_db.get_active_kpi_point_generation_v6(
        task.task_id,
        network_element_type=network_element_type,
        source_rule_code=KPI_RULE_CODE,
    )
    generation_seq = (active_generation.generation_seq + 1) if active_generation is not None else 1
    if active_generation is not None and active_generation.manifest_digest == generation.manifest_digest:
        generation_seq = active_generation.generation_seq
    generation_data = _point_generation_data(generation, generation_seq=generation_seq)
    daily_aggregates = build_kpi_daily_aggregates(
        iter_generation_points(task_root, generation.generation_id),
        task_id=task.task_id,
        network_element_type=network_element_type,
        source_rule_code=KPI_RULE_CODE,
        scope_items=snapshot.items,
        created_at=published_at,
    )
    task_db.publish_kpi_v6_snapshot(
        task,
        metric_results=results,
        daily_aggregates=daily_aggregates,
        point_generations=[generation_data],
    )
    logger.info(
        "task_kpi_v6_published",
        task_id=task.task_id,
        network_element_type=network_element_type,
        metric_result_count=len(results),
        kpi_daily_aggregate_count=len(daily_aggregates),
        kpi_point_count=generation.point_count,
    )
    return len(results)
