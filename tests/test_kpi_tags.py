"""046 指标标签字典、预置保护和指标打标行为。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.db import KpiMetricTag, KpiTag, ensure_kpi_tags, runtime_sqlite_engine, session_factory
from app.models.kpi import KpiError, KpiTagCreateRequest, KpiTagListRequest, KpiTagPatchRequest
from app.services.auth import get_current_user
from app.services.kpi.tags import (
    create_tag,
    delete_tag,
    list_tags,
    set_metric_tags,
    set_tag_enabled,
    tag_options,
    update_tag,
)

PRESET = [
    ("team_focus", "团队关注", "#1677FF", 10),
    ("media", "媒体", "#13C2C2", 20),
    ("core_metric", "核心指标", "#722ED1", 30),
    ("on_call", "值班关注", "#FA8C16", 40),
]


class AuthSessionStub:
    token = "test-token"
    username = "admin"
    role = "admin"


@pytest.fixture()
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSessionStub()
    return TestClient(app)


def _clean_tags() -> None:
    from app.models.db import (
        KpiMetric,
        KpiMetricTag,
        KpiMetricThreshold,
        KpiThresholdAudit,
        KpiUnit,
        KpiUnitAlias,
        KpiUnitAudit,
        KpiUnitCandidate,
    )

    with session_factory() as session:
        # 清理完整聚合根，避免跨测试留下指向 kpi_units 的孤儿外键。
        for model in (
            KpiMetricTag,
            KpiThresholdAudit,
            KpiMetricThreshold,
            KpiMetric,
            KpiUnitAudit,
            KpiUnitAlias,
            KpiUnitCandidate,
            KpiUnit,
            KpiTag,
        ):
            session.query(model).delete()
        session.commit()
    ensure_kpi_tags(runtime_sqlite_engine())


def _tags() -> list[KpiTag]:
    with session_factory() as session:
        rows = session.scalars(select(KpiTag)).all()
    order = {preset_key: index for index, (preset_key, *_rest) in enumerate(PRESET)}
    return sorted((item for item in rows if item.preset_key in order), key=lambda item: order[item.preset_key])


def test_preset_tags_have_fixed_manifest_and_do_not_overwrite_changes() -> None:
    _clean_tags()
    tags = _tags()
    assert [(item.preset_key, item.name, item.color, item.sort_order) for item in tags] == PRESET

    updated = update_tag(tags[0].tag_id, KpiTagPatchRequest(name="重点跟踪", color="#A8071A", sort_order=99, actor="u"))
    assert updated.color == "#A8071A"
    ensure_kpi_tags(runtime_sqlite_engine())
    assert [(item.preset_key, item.name, item.color, item.sort_order) for item in _tags()] == [
        ("team_focus", "重点跟踪", "#A8071A", 99),
        *PRESET[1:],
    ]


def test_tag_crud_disable_and_preset_delete_protection() -> None:
    _clean_tags()
    created = create_tag(KpiTagCreateRequest(name="容量", color="#13c2c2", sort_order=50))
    assert created.enabled is True

    with pytest.raises(KpiError) as conflict:
        create_tag(KpiTagCreateRequest(name="容量"))
    assert conflict.value.code == "KPI_TAG_NAME_CONFLICT"

    disabled = set_tag_enabled(created.tag_id, False)
    assert disabled.enabled is False
    assert created.tag_id not in [item.tag_id for item in list_tags(enabled=True).items]
    enabled = set_tag_enabled(created.tag_id, True)
    assert enabled.enabled is True

    with pytest.raises(KpiError) as protected:
        delete_tag(next(item for item in _tags() if item.preset_key == "team_focus").tag_id)
    assert protected.value.code == "KPI_TAG_PRESET_UNDELETABLE"

    delete_tag(created.tag_id)
    assert all(item.tag_id != created.tag_id for item in _tags())


def test_metric_tag_replacement_and_missing_tag() -> None:
    _clean_tags()
    from tests.test_kpi_assets_api import _seed_unit

    _seed_unit()
    first = tag_options()[0]
    second = create_tag(KpiTagCreateRequest(name="自定义", sort_order=90))
    tagged = set_metric_tags("metric-cpu", KpiTagListRequest(tag_ids=[first.tag_id, second.tag_id]))
    assert [(item.tag_id, item.name) for item in tagged.tags] == [
        (first.tag_id, first.name),
        (second.tag_id, second.name),
    ]

    replaced = set_metric_tags("metric-cpu", KpiTagListRequest(tag_ids=[second.tag_id]))
    assert [(item.tag_id, item.name) for item in replaced.tags] == [(second.tag_id, second.name)]
    with session_factory() as session:
        assert [row.tag_id for row in session.scalars(select(KpiMetricTag)).all()] == [second.tag_id]

    with pytest.raises(KpiError) as missing:
        set_metric_tags("metric-cpu", KpiTagListRequest(tag_ids=["tag_missing"]))
    assert missing.value.code == "KPI_TAG_NOT_FOUND"


def test_tag_api_error_contract(client) -> None:
    _clean_tags()
    assert client.get("/api/v1/kpi/tags/options").status_code == 200
    invalid = client.post("/api/v1/kpi/tags", json={"name": "非法", "color": "red"})
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "KPI_TAG_INVALID"
