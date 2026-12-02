"""KPI v8 资源导入服务测试。"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.db import KpiV8Resource, ensure_kpi_v8_schema
from app.services.kpi_v8 import resources


@pytest.fixture
def engine(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'resources.db'}")
    ensure_kpi_v8_schema(engine)
    return engine


def _csv(
    rows: list[dict[str, str]], headers: tuple[str, ...] = ("resource_id", "name_zh", "name_en", "uom_code")
) -> bytes:
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=headers, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def _resource_ids(engine) -> set[str]:
    with Session(bind=engine) as session:
        return set(session.scalars(select(KpiV8Resource.resource_id)).all())


def test_commit_imports_all_prefixes_and_derives_unit_fragment(engine) -> None:
    payload = _csv(
        [
            {"resource_id": "mu__pod_metric_unit", "name_zh": "Pod 指标单元", "name_en": "Pod Metric Unit"},
            {"resource_id": "me_211", "name_zh": "CPU 使用率", "name_en": "CPU Usage(%)", "uom_code": "percent"},
            {"resource_id": "UNIT_PERCENT", "name_zh": "百分比", "name_en": "Percent", "uom_code": "%"},
        ]
    )
    result = resources.import_resources(engine, payload, mode="commit", actor="tester")
    assert result.status == "committed"
    assert result.counts.created == 3
    assert {item.resource_id for item in result.resources} == {"MU_POD_METRIC_UNIT", "ME_211", "UNIT_PERCENT"}
    assert result.resources[0].semantic_key == "pod_metric_unit"
    assert result.resources[1].semantic_key == "cpu_usage"
    assert result.resources[1].code == "211"

    with Session(bind=engine) as session:
        unit = session.get(KpiV8Resource, "MU_POD_METRIC_UNIT")
        assert unit is not None
        assert list(unit.fragments)[0].fragment == "pod_metric_unit"


def test_preview_returns_projection_without_writing(engine) -> None:
    payload = _csv(
        [
            {"resource_id": "MU_POD_METRIC_UNIT", "name_zh": "Pod 指标单元", "name_en": "Pod Metric Unit"},
        ]
    )
    result = resources.import_resources(engine, payload, mode="preview", actor="tester")
    assert result.status == "preview"
    assert result.counts.created == 1
    assert _resource_ids(engine) == set()


def test_same_file_commit_is_idempotent_and_returns_last_snapshot(engine) -> None:
    rows = [
        {"resource_id": "ME_211", "name_zh": "CPU 使用率", "name_en": "CPU Usage(%)"},
    ]
    payload = _csv(rows)
    first = resources.import_resources(engine, payload, mode="commit", actor="tester")
    second = resources.import_resources(engine, payload, mode="commit", actor="tester")
    assert first.event_id == second.event_id
    assert second.counts.created == 1
    assert second.counts.skipped == 1


def test_import_does_not_delete_or_overwrite_preset_resources(engine) -> None:
    with Session(bind=engine) as session:
        session.add(
            KpiV8Resource(
                resource_id="MU_KEEP",
                resource_type="MU",
                resource_code="keep",
                name_zh="保留资源",
                name_en="Keep Resource",
                semantic_key="keep resource",
                source="preset",
                revision=2,
                created_at=resources._utc_now(),
                updated_at=resources._utc_now(),
            )
        )
        session.commit()
    payload = _csv(
        [
            {"resource_id": "ME_211", "name_zh": "CPU 使用率", "name_en": "CPU Usage(%)"},
        ]
    )
    result = resources.import_resources(engine, payload, mode="commit", actor="tester")
    assert result.counts.created == 1
    with Session(bind=engine) as session:
        keep = session.get(KpiV8Resource, "MU_KEEP")
        assert keep is not None
        assert keep.revision == 2


def test_invalid_or_conflicting_batch_is_atomic_and_returns_all_errors(engine) -> None:
    with Session(bind=engine) as session:
        session.add(
            KpiV8Resource(
                resource_id="UNIT_998",
                resource_type="UNIT",
                resource_code="998",
                name_zh="编码冲突资源",
                name_en="Code Conflict Resource",
                semantic_key="code_conflict_resource",
                source="preset",
                revision=0,
                created_at=resources._utc_now(),
                updated_at=resources._utc_now(),
            )
        )
        session.add(
            KpiV8Resource(
                resource_id="ME_999",
                resource_type="ME",
                resource_code="999",
                name_zh="既有指标",
                name_en="Existing Metric",
                semantic_key="existing_metric",
                source="preset",
                revision=0,
                created_at=resources._utc_now(),
                updated_at=resources._utc_now(),
            )
        )
        session.commit()
    payload = _csv(
        [
            {"resource_id": "XX_1", "name_zh": "未知", "name_en": "Unknown"},
            {"resource_id": "ME_ABC", "name_zh": "非数字", "name_en": "Not Number"},
            {"resource_id": "ME_1", "name_zh": "", "name_en": "Empty Name"},
            {"resource_id": "ME_1", "name_zh": "名称 A", "name_en": "Name A"},
            {"resource_id": "ME_1", "name_zh": "名称 B", "name_en": "Name B"},
            {"resource_id": "ME_998", "name_zh": "编码冲突", "name_en": "Code Conflict"},
            {"resource_id": "ME_997", "name_zh": "语义冲突", "name_en": "Existing Metric"},
        ]
    )
    result = resources.import_resources(engine, payload, mode="commit", actor="tester")
    assert result.status == "failed"
    assert result.counts.errors == 6
    assert [error.code for error in result.errors] == [
        "unknown_resource_prefix",
        "invalid_me_code",
        "missing_required_field",
        "duplicate_resource_conflict",
        "resource_code_conflict",
        "semantic_key_conflict",
    ]
    assert _resource_ids(engine) == {"ME_999", "UNIT_998"}


def test_normalize_resource_id_supports_case_and_extra_underscore(engine) -> None:
    assert resources.normalize_resource_id("me__211") == ("ME_211", "ME", "211")
    assert resources.normalize_resource_id("mu__pod_metric_unit") == ("MU_POD_METRIC_UNIT", "MU", "pod_metric_unit")
    assert resources.normalize_resource_id("unit___percent") == ("UNIT_PERCENT", "UNIT", "percent")
    with pytest.raises(ValueError):
        resources.normalize_resource_id("API_1")
    with pytest.raises(ValueError):
        resources.normalize_resource_id("ME_21A")
