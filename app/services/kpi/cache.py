"""KPI prepare 缓存指纹；把长期资产和格式配置纳入失效契约。"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.checksum import sha256_file
from app.core.config import settings
from app.models.db import (
    KpiMetric,
    KpiMetricNameLookup,
    KpiUnit,
    KpiUnitCandidate,
    session_factory,
)


def kpi_asset_signature() -> str:
    """返回影响 KPI 快照冻结的稳定基础数据指纹。

    只纳入归属、候选决策、指标定义、阈值、标签和名称对照；不纳入
    ``last_seen_at`` 等任务运行态字段，避免同任务重跑永久失效。
    """
    with session_factory() as session:
        unit_rows = (
            session.scalars(
                select(KpiUnit).options(
                    selectinload(KpiUnit.aliases),
                    selectinload(KpiUnit.metrics).options(
                        selectinload(KpiMetric.threshold),
                        selectinload(KpiMetric.tags),
                    ),
                )
            )
            .unique()
            .all()
        )
        candidate_rows = session.scalars(select(KpiUnitCandidate)).all()
        lookup_rows = session.scalars(select(KpiMetricNameLookup)).all()

        payload = {
            "format_sha256": sha256_file(settings.config / "kpi_formats.yaml"),
            "units": sorted(
                (
                    unit.unit_id,
                    unit.unit_code,
                    unit.name_zh,
                    unit.name_en,
                    sorted(item.upper() for item in unit.network_element_types),
                    unit.enabled,
                    unit.revision,
                    sorted(alias.name_norm for alias in unit.aliases),
                    sorted(
                        (
                            metric.metric_id,
                            metric.unit_id,
                            metric.column_name,
                            metric.column_norm,
                            metric.display_name,
                            metric.lookup_metric_id,
                            metric.name_zh,
                            metric.unit_text,
                            metric.ignored,
                            metric.key_metric,
                            None
                            if metric.threshold is None
                            else (
                                metric.threshold.comparison,
                                metric.threshold.warn_value,
                                metric.threshold.fail_value,
                                metric.threshold.revision,
                            ),
                            sorted(tag.tag_id for tag in metric.tags),
                        )
                        for metric in unit.metrics
                    ),
                )
                for unit in unit_rows
            ),
            "candidates": sorted((row.name_norm, row.status, row.unit_id) for row in candidate_rows),
            "metric_name_lookup": sorted((row.metric_id, row.name_norm, row.name_zh) for row in lookup_rows),
        }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = ["kpi_asset_signature"]
