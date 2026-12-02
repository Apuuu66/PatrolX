"""KPI v8 阈值配置服务。"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

from app.api.errors import AppError
from app.models.db import KpiV8ThresholdConfig, session_factory
from app.models.kpi_v8 import (
    KpiSeverityV8,
    KpiThresholdSourceV8,
    KpiThresholdsPutV8,
    KpiThresholdsV8,
    KpiThresholdV8,
)
from app.services.kpi_v8.evaluator import EvaluationThreshold, MetricMatcher
from app.services.kpi_v8.presets import load_kpi_presets
from app.services.kpi_v8.repository import record_audit

_AUDIT_SOURCE = "kpi_v8_threshold"


class ConfigVersionConflictError(AppError):
    """阈值配置版本冲突。"""

    def __init__(self, config_version: str) -> None:
        super().__init__(
            "kpi_config_version_conflict",
            "阈值配置版本冲突",
            409,
            {"config_version": config_version},
        )


def _utc_now() -> datetime:
    return datetime.now(UTC).astimezone(UTC)


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _aware(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _preset_items() -> tuple[str, list[KpiThresholdV8], datetime]:
    presets, _ = load_kpi_presets()
    items: list[KpiThresholdV8] = []
    for preset in presets.thresholds:
        unit_id = preset.unit_resource_id if preset.unit_resource_id != "*" else "*"
        column_key = preset.metric_resource_id if preset.metric_resource_id != "*" else "*"
        if preset.matcher == "success_rate":
            warn = preset.warn_threshold if preset.comparison == "less_than" else None
            fail = preset.fail_threshold if preset.comparison == "less_than" else None
            warn_above = fail_above = None
        else:
            warn_above = preset.warn_threshold if preset.comparison == "greater_than" else None
            fail_above = preset.fail_threshold if preset.comparison == "greater_than" else None
            warn = fail = None
        items.append(
            KpiThresholdV8(
                unit_id=unit_id,
                column_key=column_key,
                success_rate_warn_below=warn,
                success_rate_fail_below=fail,
                failure_count_warn_above=warn_above,
                failure_count_fail_above=fail_above,
                sustained_points=preset.sustained_points,
                severity=KpiSeverityV8(preset.severity),
                enabled=True,
            )
        )
    return str(presets.version), items, _utc_now()


def _payload(config_version: str, items: list[KpiThresholdV8], updated_at: datetime) -> KpiThresholdsV8:
    return KpiThresholdsV8(
        config_version=config_version,
        updated_at=_iso_timestamp(updated_at),
        items=items,
    )


def get_thresholds() -> KpiThresholdsV8:
    """返回托管阈值；尚未托管时返回外置预置的运行时视图。"""
    with session_factory() as session:
        row = session.get(KpiV8ThresholdConfig, 1)
        if row is None:
            config_version, items, updated_at = _preset_items()
            return _payload(config_version, items, updated_at)
        items = [KpiThresholdV8.model_validate(item) for item in row.items]
        return _payload(row.config_version, items, _aware(row.updated_at))


def put_thresholds(
    request: KpiThresholdsPutV8,
    *,
    actor: str,
    request_id: str | None = None,
) -> KpiThresholdsV8:
    """整体替换托管阈值；请求版本必须与当前版本一致。"""
    now = _utc_now()
    with session_factory() as session:
        row = session.get(KpiV8ThresholdConfig, 1)
        if row is None:
            current_version, preset_items, _ = _preset_items()
            before_items: list[dict] = [item.model_dump(mode="json") for item in preset_items]
        else:
            current_version = row.config_version
            before_items = list(row.items)
        if request.config_version != current_version:
            raise ConfigVersionConflictError(request.config_version)
        items = [item.model_dump(mode="json") for item in request.items]
        next_version = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(
                    {"items": items, "at": now.isoformat(), "nonce": uuid.uuid4().hex},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
        )
        if row is None:
            row = KpiV8ThresholdConfig(config_id=1, config_version=next_version, items=items, updated_at=now)
            session.add(row)
        else:
            row.config_version = next_version
            row.items = items
            row.updated_at = now
        canonical = json.dumps(
            {"action": "replaced", "version": next_version, "at": now.isoformat(), "nonce": uuid.uuid4().hex},
            sort_keys=True,
            separators=(",", ":"),
        )
        record_audit(
            session,
            audit_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
            entity_type="kpi_v8_threshold_config",
            entity_id="1",
            action="replaced",
            actor=actor,
            source=_AUDIT_SOURCE,
            created_at=now,
            before_snapshot={"config_version": current_version, "items": before_items},
            after_snapshot={"config_version": next_version, "items": items},
            request_id=request_id,
        )
        session.commit()
        return _payload(next_version, request.items, now)


def get_evaluation_thresholds() -> tuple[EvaluationThreshold, ...] | None:
    """仅在存在托管配置时返回评估规则；否则沿用执行器预置。"""
    with session_factory() as session:
        row = session.get(KpiV8ThresholdConfig, 1)
        if row is None:
            return None
    rules: list[EvaluationThreshold] = []
    for item in get_thresholds().items:
        if not item.enabled:
            continue
        if item.success_rate_warn_below is not None or item.success_rate_fail_below is not None:
            matcher = MetricMatcher.SUCCESS_RATE
        elif item.failure_count_warn_above is not None or item.failure_count_fail_above is not None:
            matcher = MetricMatcher.FAILURE_COUNT
        else:
            continue
        rules.append(
            EvaluationThreshold(
                matcher=matcher,
                unit_id=item.unit_id,
                column_key=item.column_key,
                warn_below=item.success_rate_warn_below,
                fail_below=item.success_rate_fail_below,
                warn_above=item.failure_count_warn_above,
                fail_above=item.failure_count_fail_above,
                sustained_points=item.sustained_points,
                severity=item.severity,
                source=KpiThresholdSourceV8.MANAGED,
            )
        )
    return tuple(rules)
