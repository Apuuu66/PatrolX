"""KPI v7 集成测试共享助手。"""

from __future__ import annotations

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.inspectors.registry import registry
from app.models.db import (
    Base,
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    ensure_kpi_v7_schema,
)
from tests.fixtures.make_real_package import KPI_V7_FIXTURE_MANIFEST_PATH


def seed_kpi_v7_fixture_config(database_path: Path, fixture_package: Path) -> None:
    """把代表性 fixture manifest 固化为可执行的确认 v7 配置。"""
    engine = create_engine(f"sqlite:///{database_path}")
    try:
        Base.metadata.create_all(engine)
        ensure_kpi_v7_schema(engine)
        with zipfile.ZipFile(fixture_package) as archive:
            payload = json.loads(archive.read(KPI_V7_FIXTURE_MANIFEST_PATH))
        if not isinstance(payload, dict):
            raise ValueError("KPI v7 fixture manifest 必须是 JSON 对象")

        now = datetime.now(UTC)
        metric_definition_ids = {
            str(metric["metric_id"]): str(metric["metric_id"]) for metric in payload.get("metric_definitions", [])
        }
        unit_by_object_key = {
            str(item["object_key"]): str(item["measurement_unit_id"]) for item in payload.get("objects", [])
        }
        unit_codes = {"%": "percent", "count": "count"}
        with Session(bind=engine) as session:
            registry.load_all()
            for metric in payload.get("metric_definitions", []):
                metric_id = str(metric["metric_id"])
                session.merge(
                    KpiV7MetricDefinition(
                        metric_definition_id=metric_id,
                        metric_id=metric_id,
                        name_zh=str(metric.get("name_zh", metric_id)),
                        name_en=str(metric.get("name_en", metric_id)),
                        unit_code=unit_codes.get(str(metric.get("unit", "")), "unknown"),
                        display_unit=str(metric.get("unit", "")) or None,
                        primary_behavior=str(metric["behavior"]),
                        lifecycle_state="confirmed",
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            for item in payload.get("objects", []):
                unit_id = str(item["measurement_unit_id"])
                object_key = str(item["object_key"])
                pod = str(item.get("pod_name", ""))
                container = str(item.get("container_name", ""))
                display_name = f"{pod}/{container}" if container else pod or object_key
                session.merge(
                    KpiV7MeasurementObject(
                        measurement_unit_id=unit_id,
                        object_key=object_key,
                        display_name=display_name,
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            session.flush()
            binding_index = 1
            for item in payload.get("bindings", []):
                unit_id = str(item["measurement_unit_id"])
                object_key = str(item["object_key"])
                for metric_id in item.get("metric_ids", []):
                    if metric_id not in metric_definition_ids:
                        continue
                    session.merge(
                        KpiV7MeasurementBinding(
                            binding_id=f"binding-{binding_index:04d}",
                            measurement_unit_id=unit_id,
                            object_key=object_key,
                            metric_definition_id=metric_id,
                            source_column=str(
                                next(
                                    metric["source_column"]
                                    for metric in payload.get("metric_definitions", [])
                                    if metric["metric_id"] == metric_id
                                )
                            ),
                            source_column_key=metric_id,
                            source_path_patterns=[rf"kpi/{unit_id}_\d+_0_\d{{12}}\.csv"],
                            state="confirmed",
                            source="preset",
                            revision=1,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    binding_index += 1
            for index, baseline in enumerate(payload.get("baselines", []), start=1):
                metric_id = str(baseline["metric_id"])
                object_key = str(baseline["object_key"])
                if metric_id not in metric_definition_ids or object_key not in unit_by_object_key:
                    continue
                session.merge(
                    KpiV7Baseline(
                        baseline_id=f"baseline-{index:04d}",
                        version_key="UNVERSIONED",
                        measurement_unit_id=unit_by_object_key[object_key],
                        object_key=object_key,
                        metric_definition_id=metric_definition_ids[metric_id],
                        baseline_value=float(baseline["value"]),
                        state="active",
                        source="preset",
                        revision=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            session.commit()
    finally:
        engine.dispose()
