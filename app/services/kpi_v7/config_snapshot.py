"""KPI v7 任务冻结配置快照。

任务进入 KPI 计算前调用一次 :func:`build_config_snapshot`，把固定测量单元、
已确认绑定、指标定义、附加标签颜色和基线值固化为普通字典。之后的执行、
重试与发布只读取该字典或其落盘文件，不再访问可变配置数据库。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import (
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    KpiV7TagDefinition,
)
from app.services.kpi_v7.errors import KpiConfigError

SCHEMA_VERSION = "patrolx.kpi.config-snapshot/1"
RULE_VERSION = "7.0.1"
TIMEZONE = "Asia/Shanghai"
WINDOW_DAYS = 3
WINDOW_ANCHOR = "latest_valid_star_at"
PERIOD_PRIORITY_MINUTES: tuple[int, ...] = (15, 30, 60, 5)
EXCLUDED_PERIOD_MINUTES: tuple[int, ...] = (1440,)
VOLUME = 0
FIXED_UNIT_IDS: tuple[str, ...] = (
    "pod_metric_unit",
    "container_metric_unit",
    "call_session_api_statistics",
)
DEFAULT_VERSION_KEY = "UNVERSIONED"
VALID_UNIT_CODES: tuple[str, ...] = ("percent", "count", "bytes", "millicores", "unknown")
_TAG_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def normalize_version_key(value: str | None) -> str:
    """规范化版本键；空值统一为 ``UNVERSIONED``。"""

    normalized = (value or "").strip()
    return normalized or DEFAULT_VERSION_KEY


def utc_iso(value: datetime | None = None) -> str:
    """返回带毫秒的 UTC ISO-8601 字符串（``Z`` 结尾）。"""

    moment = value or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _require_text(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise KpiConfigError(400, "kpi_config_invalid", f"配置快照字段 {field} 不能为空")
    return value


def _unit_payload(
    session: Session,
    unit: KpiV7MeasurementUnit,
    bindings: list[KpiV7MeasurementBinding],
) -> dict[str, Any]:
    binding_by_metric: dict[str, KpiV7MeasurementBinding] = {}
    object_keys: set[str] = set()
    for binding in bindings:
        object_keys.add(binding.object_key)
        binding_by_metric.setdefault(binding.metric_definition_id, binding)

    objects = list(
        session.scalars(
            select(KpiV7MeasurementObject)
            .where(
                KpiV7MeasurementObject.measurement_unit_id == unit.measurement_unit_id,
                KpiV7MeasurementObject.object_key.in_(object_keys),
            )
            .order_by(KpiV7MeasurementObject.object_key)
        )
        if object_keys
        else []
    )
    metrics = list(
        session.scalars(
            select(KpiV7MetricDefinition)
            .where(KpiV7MetricDefinition.metric_definition_id.in_(list(binding_by_metric)))
            .order_by(KpiV7MetricDefinition.metric_definition_id)
        )
        if binding_by_metric
        else []
    )

    metric_ids = [metric.metric_definition_id for metric in metrics]
    tag_rows: list[tuple[KpiV7MetricTag, KpiV7TagDefinition]] = []
    if metric_ids:
        tag_rows = list(
            session.execute(
                select(KpiV7MetricTag, KpiV7TagDefinition)
                .join(KpiV7TagDefinition, KpiV7TagDefinition.tag_id == KpiV7MetricTag.tag_id)
                .where(KpiV7MetricTag.metric_definition_id.in_(metric_ids))
                .order_by(
                    KpiV7MetricTag.metric_definition_id,
                    KpiV7TagDefinition.sort_order,
                    KpiV7TagDefinition.tag_id,
                )
            )
        )

    tags_by_metric: dict[str, list[dict[str, Any]]] = {metric_id: [] for metric_id in metric_ids}
    for assignment, tag in tag_rows:
        tags_by_metric.setdefault(assignment.metric_definition_id, []).append(
            {
                "tag_id": tag.tag_id,
                "code": tag.tag_code,
                "name": tag.name,
                "color": tag.color,
            }
        )

    identities = {(unit.measurement_unit_id, binding.object_key, binding.metric_definition_id) for binding in bindings}
    baselines = list(
        session.scalars(
            select(KpiV7Baseline)
            .where(
                KpiV7Baseline.measurement_unit_id == unit.measurement_unit_id,
                KpiV7Baseline.object_key.in_({key[1] for key in identities}),
                KpiV7Baseline.metric_definition_id.in_({key[2] for key in identities}),
            )
            .order_by(
                KpiV7Baseline.version_key,
                KpiV7Baseline.object_key,
                KpiV7Baseline.metric_definition_id,
            )
        )
        if identities
        else []
    )

    return {
        "measurement_unit_id": unit.measurement_unit_id,
        "measurement_unit_type": unit.measurement_unit_id,
        "name_zh": unit.name_zh,
        "name_en": unit.name_en,
        "inspection_enabled": bool(unit.inspection_enabled),
        "revision": int(unit.revision),
        "objects": [
            {
                "object_key": row.object_key,
                "display_name": row.display_name,
                "revision": int(row.revision),
            }
            for row in objects
        ],
        "metrics": [
            {
                "metric_definition_id": metric.metric_definition_id,
                "metric_id": metric.metric_id,
                "name_zh": metric.name_zh,
                "name_en": metric.name_en,
                "unit_code": metric.unit_code,
                "display_unit": metric.display_unit,
                "primary_behavior": metric.primary_behavior,
                "revision": int(metric.revision),
                "additional_tags": tags_by_metric.get(metric.metric_definition_id, []),
            }
            for metric in metrics
        ],
        "bindings": [
            {
                "binding_id": binding.binding_id,
                "object_key": binding.object_key,
                "metric_definition_id": binding.metric_definition_id,
                "source_column": binding.source_column,
                "source_path_patterns": list(binding.source_path_patterns or []),
                "revision": int(binding.revision),
            }
            for binding in sorted(bindings, key=lambda item: item.binding_id)
        ],
        "baselines": [
            {
                "baseline_id": row.baseline_id,
                "version": row.version_key,
                "measurement_unit_id": row.measurement_unit_id,
                "object_key": row.object_key,
                "metric_definition_id": row.metric_definition_id,
                "state": row.state,
                "value": row.baseline_value,
                "unit": next(
                    (metric.unit_code for metric in metrics if metric.metric_definition_id == row.metric_definition_id),
                    "unknown",
                ),
                "revision": int(row.revision),
                "frozen_at": None,
            }
            for row in baselines
            if (row.measurement_unit_id, row.object_key, row.metric_definition_id) in identities
        ],
    }


def build_config_snapshot(
    session: Session,
    *,
    task_id: str,
    generation_id: str,
    task_context: dict[str, Any],
    version_key: str | None = None,
    frozen_at: datetime | None = None,
) -> dict[str, Any]:
    """构建并返回任务级冻结配置快照。

    该函数是唯一接受数据库会话的入口；返回值是脱离 ORM 的普通字典，
    调用方后续不得再用可变配置替换它。
    """

    _require_text(task_id, "task_id")
    _require_text(generation_id, "generation_id")
    version = _require_text(task_context.get("version"), "task_context.version")
    frozen_at_text = utc_iso(frozen_at)

    units = list(
        session.scalars(
            select(KpiV7MeasurementUnit)
            .where(KpiV7MeasurementUnit.measurement_unit_id.in_(FIXED_UNIT_IDS))
            .order_by(KpiV7MeasurementUnit.measurement_unit_id)
        )
    )
    found_ids = {unit.measurement_unit_id for unit in units}
    missing = [unit_id for unit_id in FIXED_UNIT_IDS if unit_id not in found_ids]
    if missing:
        raise KpiConfigError(409, "kpi_config_incomplete", f"固定测量单元缺失: {', '.join(missing)}")

    unit_payloads: list[dict[str, Any]] = []
    for unit_id in FIXED_UNIT_IDS:
        unit = next(item for item in units if item.measurement_unit_id == unit_id)
        bindings = list(
            session.scalars(
                select(KpiV7MeasurementBinding)
                .where(
                    KpiV7MeasurementBinding.measurement_unit_id == unit_id,
                    KpiV7MeasurementBinding.state == "confirmed",
                )
                .order_by(KpiV7MeasurementBinding.binding_id)
            )
        )
        unit_payloads.append(_unit_payload(session, unit, bindings))

    snapshot: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "task_id": task_id,
        "generation_id": generation_id,
        "frozen_at": frozen_at_text,
        "rule_version": RULE_VERSION,
        "timezone": TIMEZONE,
        "version_key": normalize_version_key(version_key),
        "task_context": {
            "province": task_context.get("province"),
            "operator": task_context.get("operator"),
            "product": task_context.get("product"),
            "version": version,
        },
        "selection_policy": {
            "window_days": WINDOW_DAYS,
            "window_anchor": WINDOW_ANCHOR,
            "period_priority_minutes": list(PERIOD_PRIORITY_MINUTES),
            "excluded_period_minutes": list(EXCLUDED_PERIOD_MINUTES),
            "volume": VOLUME,
        },
        "measurement_units": unit_payloads,
    }
    for unit_payload in unit_payloads:
        for baseline in unit_payload["baselines"]:
            baseline["frozen_at"] = frozen_at_text
    validate_config_snapshot(snapshot)
    return copy.deepcopy(snapshot)


def validate_config_snapshot(snapshot: dict[str, Any]) -> None:
    """校验冻结快照结构；发现越界配置立即 fail-closed。"""

    if snapshot.get("schema_version") != SCHEMA_VERSION:
        raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照 schema_version 非法")
    if snapshot.get("rule_version") != RULE_VERSION:
        raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照 rule_version 非法")
    units = snapshot.get("measurement_units")
    if not isinstance(units, list):
        raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照缺少 measurement_units")
    unit_ids = [unit.get("measurement_unit_id") for unit in units if isinstance(unit, dict)]
    if sorted(unit_ids) != sorted(FIXED_UNIT_IDS):
        raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照测量单元超出固定范围")
    for unit in units:
        if not isinstance(unit, dict):
            raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照测量单元条目非法")
        unit_id = unit.get("measurement_unit_id")
        object_keys = {item.get("object_key") for item in unit.get("objects", []) if isinstance(item, dict)}
        metric_map = {
            item.get("metric_definition_id"): item for item in unit.get("metrics", []) if isinstance(item, dict)
        }
        for metric in metric_map.values():
            if metric.get("unit_code") not in VALID_UNIT_CODES:
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照 unit_code 非法")
            for tag in metric.get("additional_tags", []):
                if not isinstance(tag, dict):
                    raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照附加标签非法")
                color = tag.get("color")
                if color is not None and (not isinstance(color, str) or not _TAG_COLOR.fullmatch(color)):
                    raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照标签颜色非法")
        for binding in unit.get("bindings", []):
            if not isinstance(binding, dict):
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照绑定非法")
            if binding.get("object_key") not in object_keys:
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "绑定引用了未冻结对象")
            if binding.get("metric_definition_id") not in metric_map:
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "绑定引用了未冻结指标")
        for baseline in unit.get("baselines", []):
            if not isinstance(baseline, dict):
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照基线非法")
            if baseline.get("measurement_unit_id") != unit_id:
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "基线测量单元不一致")
            if baseline.get("object_key") not in object_keys or baseline.get("metric_definition_id") not in metric_map:
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "基线引用了未冻结身份")
            if baseline.get("state") not in {"active", "no_baseline"}:
                raise KpiConfigError(500, "kpi_config_snapshot_invalid", "基线状态非法")


def serialize_config_snapshot(snapshot: dict[str, Any]) -> bytes:
    """序列化为稳定字节；排序键确保同一配置得到同一摘要。"""

    validate_config_snapshot(snapshot)
    return (json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def config_snapshot_sha256(payload: bytes | dict[str, Any]) -> str:
    """计算冻结快照 SHA-256。"""

    raw = payload if isinstance(payload, bytes) else serialize_config_snapshot(payload)
    return hashlib.sha256(raw).hexdigest()


def write_config_snapshot(path: Path, snapshot: dict[str, Any]) -> tuple[int, str]:
    """写入冻结快照并返回 ``(size_bytes, sha256)``；不访问数据库。"""

    raw = serialize_config_snapshot(snapshot)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return len(raw), hashlib.sha256(raw).hexdigest()


def load_config_snapshot(path: Path) -> dict[str, Any]:
    """从文件加载冻结快照；只读文件，不访问数据库。"""

    raw = path.read_bytes()
    snapshot = json.loads(raw)
    if not isinstance(snapshot, dict):
        raise KpiConfigError(500, "kpi_config_snapshot_invalid", "配置快照根节点必须是对象")
    validate_config_snapshot(snapshot)
    return snapshot


__all__ = [
    "DEFAULT_VERSION_KEY",
    "EXCLUDED_PERIOD_MINUTES",
    "FIXED_UNIT_IDS",
    "PERIOD_PRIORITY_MINUTES",
    "RULE_VERSION",
    "SCHEMA_VERSION",
    "TIMEZONE",
    "VALID_UNIT_CODES",
    "WINDOW_DAYS",
    "build_config_snapshot",
    "config_snapshot_sha256",
    "load_config_snapshot",
    "normalize_version_key",
    "serialize_config_snapshot",
    "utc_iso",
    "validate_config_snapshot",
    "write_config_snapshot",
]
