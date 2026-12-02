"""呼叫会话 API 指标的系统预置配置。"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.db import (
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    KpiV7TagDefinition,
)

CALL_UNIT_ID = "call_session_api_statistics"
CALL_OBJECT_KEY = "UMF_Basic_KPI(Basic service indicators for new calling)"
CALL_SOURCE_PATH_PATTERN = r"kpi/(?:[^/]+_)?Call_Session_API_Statistics_\d+_0_\d{12}\.csv"
CALL_METRIC_COLUMNS: tuple[str, ...] = (
    "Number of Media Resource Creation Requests(times)",
    "Number of Success Responses to Media Resource Creation Requests(times)",
    "Number of Failure Responses to Media Resource Creation Requests(times)",
    "Number of Media Resource Modification Requests(times)",
    "Number of Success Responses to Media Resource Modification Requests(times)",
    "Number of Failure Responses to Media Resource Modification Requests(times)",
    "Number of Media Resource Deletion Requests(times)",
    "Number of Success Responses to Media Resource Deletion Requests(times)",
    "Number of Failure Responses to Media Resource Deletion Requests(times)",
    "Number of Audio/Video Termination Resource Update Requests(times)",
    "Number of Success Responses to Audio/Video Termination Resource Update Requests(times)",
    "Number of Failure Responses to Audio/Video Termination Resource Update Requests(times)",
    "Number of Requests for Setting Associations Between Audio and Video Stream Resources(times)",
    "Number of Success Responses to Requests for Setting Associations Between Audio and Video Stream Resources(times)",
    "Number of Failure Responses to Requests for Setting Associations Between Audio and Video Stream Resources(times)",
    "Number of Data Channel Resource Update Requests(times)",
    "Number of Success Responses to Data Channel Resource Update Requests(times)",
    "Number of Failure Responses to Data Channel Resource Update Requests(times)",
    "Number of Requests for Querying Media Resource Status(times)",
    "Number of Success Responses to Requests for Querying Media Resource Status(times)",
    "Number of Failure Responses to Requests for Querying Media Resource Status(times)",
    "Number of DC Channel Creation Requests(times)",
    "Number of Success Responses to DC Channel Creation Requests(times)",
    "Number of Failure Responses to DC Channel Creation Requests(times)",
    "Number of BDC Stream Creation Requests(times)",
    "Number of Success Responses to BDC Stream Creation Requests(times)",
    "Number of Failure Responses to BDC Stream Creation Requests(times)",
    "Number of ADC Stream Creation Requests(times)",
    "Number of Success Responses to ADC Stream Creation Requests(times)",
    "Number of Failure Responses to ADC Stream Creation Requests(times)",
    "Media Resource Creation Success Rate(%)",
    "DC Resource Update Success Rate(%)",
)


def _stable_id(prefix: str, identity: str) -> str:
    digest = hashlib.sha256(identity.encode()).hexdigest()
    return f"{prefix}_{digest[:32]}"


def _metric_behavior(source_column: str) -> str:
    if "(%)" in source_column:
        return "success_rate"
    if "Failure Responses" in source_column:
        return "failure_count"
    return "display_only"


def _unit_code(source_column: str) -> str:
    return "percent" if "(%)" in source_column else "count"


def _display_unit(source_column: str) -> str:
    return "%" if "(%)" in source_column else "次"


def ensure_call_session_metrics(engine: Engine) -> None:
    """幂等写入呼叫单元、指标定义、对象、绑定与团队关注标签。"""
    with Session(bind=engine) as session:
        _ensure_call_session_metrics(session)
        session.commit()


def _ensure_call_session_metrics(session: Session) -> None:
    now = datetime.now(UTC)
    if session.get(KpiV7MeasurementUnit, CALL_UNIT_ID) is None:
        session.add(
            KpiV7MeasurementUnit(
                measurement_unit_id=CALL_UNIT_ID,
                unit_type="CALL",
                name_zh="呼叫会话 API 测量单元",
                name_en="Call Session API Metric Unit",
                inspection_enabled=True,
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
    if session.get(KpiV7MeasurementObject, (CALL_UNIT_ID, CALL_OBJECT_KEY)) is None:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id=CALL_UNIT_ID,
                object_key=CALL_OBJECT_KEY,
                display_name="呼叫基础 KPI",
                source="system",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
    tag = session.get(KpiV7TagDefinition, "tag_team_focus")
    if tag is None:
        raise RuntimeError("团队关注标签未初始化")

    for source_column in CALL_METRIC_COLUMNS:
        metric_definition_id = _stable_id("metric", source_column)
        metric = session.scalars(
            select(KpiV7MetricDefinition).where(KpiV7MetricDefinition.metric_id == source_column)
        ).first()
        if metric is None:
            metric = KpiV7MetricDefinition(
                metric_definition_id=metric_definition_id,
                metric_id=source_column,
                name_zh=source_column,
                name_en=source_column,
                unit_code=_unit_code(source_column),
                display_unit=_display_unit(source_column),
                primary_behavior=_metric_behavior(source_column),
                lifecycle_state="confirmed",
                source="system",
                revision=0,
                created_at=now,
                updated_at=now,
            )
            session.add(metric)
        else:
            metric_definition_id = metric.metric_definition_id

        binding_id = _stable_id("bind", f"{CALL_UNIT_ID}\0{CALL_OBJECT_KEY}\0{metric_definition_id}")
        binding = session.get(KpiV7MeasurementBinding, binding_id)
        if binding is None:
            session.add(
                KpiV7MeasurementBinding(
                    binding_id=binding_id,
                    measurement_unit_id=CALL_UNIT_ID,
                    object_key=CALL_OBJECT_KEY,
                    metric_definition_id=metric_definition_id,
                    source_column=source_column,
                    source_path_patterns=[CALL_SOURCE_PATH_PATTERN],
                    source_column_key=source_column[:128],
                    state="confirmed",
                    source="system",
                    origin_task_id=None,
                    origin_file=None,
                    revision=0,
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            # 兼容旧版本系统预置数据；不要覆盖用户导入或发现的模式。
            binding.source_path_patterns = [CALL_SOURCE_PATH_PATTERN]
            binding.updated_at = now
        if session.get(KpiV7MetricTag, (metric_definition_id, "tag_team_focus")) is None:
            session.add(
                KpiV7MetricTag(
                    metric_definition_id=metric_definition_id,
                    tag_id="tag_team_focus",
                    source="system",
                    assigned_by="system",
                    assigned_at=now,
                )
            )


__all__ = [
    "CALL_OBJECT_KEY",
    "CALL_METRIC_COLUMNS",
    "CALL_SOURCE_PATH_PATTERN",
    "CALL_UNIT_ID",
    "ensure_call_session_metrics",
]
