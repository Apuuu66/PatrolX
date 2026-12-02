"""KPI v8 预置外置加载测试。"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.db import KpiV8Resource, ensure_kpi_v8_schema
from app.services.kpi_v8 import presets


@pytest.fixture
def engine(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'presets.db'}")
    ensure_kpi_v8_schema(engine)
    return engine


def _resource_count(path: str) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("SELECT COUNT(*) FROM kpi_v8_resources").fetchone()[0])


def test_bundled_config_has_no_unit_metric_relation() -> None:
    raw = yaml.safe_load(Path("deploy/config/kpi_presets.yaml").read_text())
    assert set(raw["resource_prefixes"]) == {"MU", "ME", "UNIT"}
    assert {"MU_POD_METRIC_UNIT", "MU_CONTAINER_METRIC_UNIT", "MU_CALL_SESSION_API_STATISTICS"}.issubset(
        {item["resource_id"] for item in raw["resources"]}
    )
    forbidden_keys = {"bindings", "binding", "unit_metrics", "metrics_by_unit", "measurement_bindings"}
    assert not forbidden_keys.intersection(raw)


def test_ensure_presets_is_idempotent_and_preserves_admin_changes(engine) -> None:
    presets.ensure_kpi_v8_presets(engine)
    first_count = _resource_count(engine.url.database)
    presets.ensure_kpi_v8_presets(engine)
    assert _resource_count(engine.url.database) == first_count

    with Session(bind=engine) as session:
        rows = session.scalars(select(KpiV8Resource).order_by(KpiV8Resource.resource_id)).all()
        assert {row.resource_id for row in rows} >= {
            "MU_POD_METRIC_UNIT",
            "MU_CONTAINER_METRIC_UNIT",
            "MU_CALL_SESSION_API_STATISTICS",
        }
        changed_id = rows[0].resource_id
        rows[0].name_zh = "管理员修改"
        session.commit()

    presets.ensure_kpi_v8_presets(engine)
    with Session(bind=engine) as session:
        row = session.get(KpiV8Resource, changed_id)
        assert row is not None
        assert row.name_zh == "管理员修改"
    assert _resource_count(engine.url.database) == first_count


def test_threshold_and_baseline_declarations_can_change_without_code(engine, tmp_path: Path) -> None:
    config_path = tmp_path / "custom-presets.yaml"
    raw = yaml.safe_load(Path("deploy/config/kpi_presets.yaml").read_text())
    raw["resources"].append(
        {
            "resource_id": "ME_1001",
            "type": "ME",
            "code": "1001",
            "name_zh": "导入指标示例",
            "name_en": "Imported Metric Example",
            "semantic_key": "imported_metric_example",
            "uom_code": "percent",
        }
    )
    raw["thresholds"].append(
        {
            "threshold_id": "preset_imported_metric",
            "unit_resource_id": "*",
            "metric_resource_id": "ME_1001",
            "matcher": "imported_metric_example",
            "comparison": "less_than",
            "warn_threshold": 98.0,
            "fail_threshold": 95.0,
            "sustained_points": 3,
            "severity": "warn",
        }
    )
    raw["baselines"].append(
        {
            "baseline_id": "preset_imported_metric_baseline",
            "version": "*",
            "unit_resource_id": "*",
            "metric_resource_id": "ME_1001",
            "object_selector": None,
            "value": None,
        }
    )
    config_path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")

    presets.ensure_kpi_v8_presets(engine, config_path=config_path)
    with Session(bind=engine) as session:
        assert session.get(KpiV8Resource, "ME_1001") is not None
        thresholds = presets.get_preset_setting(session, "thresholds")
        baselines = presets.get_preset_setting(session, "baselines")
        assert thresholds["items"][-1]["threshold_id"] == "preset_imported_metric"
        assert baselines["items"][-1]["baseline_id"] == "preset_imported_metric_baseline"


def test_managed_preset_setting_is_not_overwritten_by_reload(engine) -> None:
    presets.ensure_kpi_v8_presets(engine)
    with Session(bind=engine) as session:
        current = presets.get_preset_setting(session, "thresholds")
        current["managed"] = True
        current["items"] = [{"threshold_id": "admin_threshold"}]
        presets.set_preset_setting(session, "thresholds", current, updated_at=datetime.now(UTC))
        session.commit()

    presets.ensure_kpi_v8_presets(engine)
    with Session(bind=engine) as session:
        assert presets.get_preset_setting(session, "thresholds")["items"] == [{"threshold_id": "admin_threshold"}]


def test_loader_rejects_unknown_prefix_and_unit_metric_relation(tmp_path: Path) -> None:
    raw = yaml.safe_load(Path("deploy/config/kpi_presets.yaml").read_text())
    raw["resource_prefixes"]["API"] = "api"
    path = tmp_path / "bad-prefix.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="resource_prefixes"):
        presets.load_kpi_presets(path)

    raw = yaml.safe_load(Path("deploy/config/kpi_presets.yaml").read_text())
    raw["unit_metrics"] = {"MU_POD_METRIC_UNIT": ["ME_211"]}
    path = tmp_path / "bad-relation.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="unit_metrics"):
        presets.load_kpi_presets(path)


def test_app_runtime_startup_loads_presets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import create_app

    path = tmp_path / "startup.db"
    monkeypatch.setattr(settings, "sqlite_path", path)
    app = create_app()
    with TestClient(app):
        pass
    with sqlite3.connect(path) as connection:
        codes = {row[0] for row in connection.execute("SELECT resource_id FROM kpi_v8_resources")}
    assert "MU_POD_METRIC_UNIT" in codes
