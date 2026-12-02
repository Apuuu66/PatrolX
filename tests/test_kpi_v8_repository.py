"""KPI v8 仓储行为测试。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.db import KpiV8ImportEvent, KpiV8Resource, ensure_kpi_v8_schema
from app.services.kpi_v8 import repository


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'kpi-v8.db'}")
    ensure_kpi_v8_schema(engine)
    return engine


def _now() -> datetime:
    return datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def test_upsert_resource_is_idempotent_and_preserves_managed_changes(engine) -> None:
    with Session(bind=engine) as session:
        first, state = repository.upsert_resource(
            session,
            resource_id="MU_POD_METRIC_UNIT",
            resource_type="MU",
            resource_code="MU_POD_METRIC_UNIT",
            name_zh="Pod 指标单元",
            name_en="Pod Metric Unit",
            semantic_key="pod metric unit",
            source="preset",
            created_at=_now(),
            updated_at=_now(),
        )
        session.commit()
        assert state == "created"

        first.name_zh = "管理员修改"
        first.revision = 3
        session.commit()

        second, state = repository.upsert_resource(
            session,
            resource_id="MU_POD_METRIC_UNIT",
            resource_type="MU",
            resource_code="MU_POD_METRIC_UNIT",
            name_zh="预置旧名",
            name_en="Pod Metric Unit",
            semantic_key="pod metric unit",
            source="preset",
            created_at=_now(),
            updated_at=_now(),
        )
        session.commit()
        assert state == "skipped"
        assert second.resource_id == first.resource_id
        assert second.name_zh == "管理员修改"
        assert second.revision == 3


def test_resource_code_is_unique_even_with_different_resource_id(engine) -> None:
    with Session(bind=engine) as session:
        repository.upsert_resource(
            session,
            resource_id="ME_211",
            resource_type="ME",
            resource_code="ME_211",
            name_zh="CPU 使用率",
            name_en="CPU Usage",
            semantic_key="cpu usage",
            source="preset",
            created_at=_now(),
            updated_at=_now(),
        )
        session.commit()
        with pytest.raises(Exception, match="UNIQUE constraint failed: kpi_v8_resources.resource_code"):
            repository.upsert_resource(
                session,
                resource_id="ME_999",
                resource_type="ME",
                resource_code="ME_211",
                name_zh="重复编码",
                name_en="CPU Usage",
                semantic_key="cpu usage",
                source="preset",
                created_at=_now(),
                updated_at=_now(),
            )


def test_import_event_resource_fragment_alias_audit_and_setting(engine) -> None:
    with Session(bind=engine) as session:
        repository.upsert_resource(
            session,
            resource_id="ME_211",
            resource_type="ME",
            resource_code="ME_211",
            name_zh="CPU 使用率",
            name_en="CPU Usage",
            semantic_key="cpu usage",
            source="preset",
            created_at=_now(),
            updated_at=_now(),
        )
        repository.record_import_event(
            session,
            event_id="import-1",
            mode="commit",
            status="committed",
            file_sha256="a" * 64,
            counts={"total": 1, "created": 1, "updated": 0, "skipped": 0, "errors": 0},
            actor="tester",
            request_id="req-1",
            completed_at=_now(),
        )
        resource, state = repository.upsert_resource(
            session,
            resource_id="MU_CALL_UNIT",
            resource_type="MU",
            resource_code="MU_CALL_UNIT",
            name_zh="呼叫单元",
            name_en="Call Unit",
            semantic_key="call unit",
            source="import",
            source_import_event_id="import-1",
            created_at=_now(),
            updated_at=_now(),
        )
        session.commit()
        assert state == "created"

        fragment, fragment_state = repository.upsert_unit_fragment(
            session,
            unit_resource_id="MU_CALL_UNIT",
            fragment="call_session",
            origin="derived",
            created_at=_now(),
            updated_at=_now(),
        )
        alias, alias_state = repository.upsert_metric_alias(
            session,
            metric_resource_id="ME_211",
            alias_key="CPU Usage(%)",
            normalized_alias="cpu usage percent",
            origin="manual",
            created_at=_now(),
            updated_at=_now(),
        )
        session.commit()
        assert fragment_state == alias_state == "created"
        repository.upsert_unit_fragment(
            session,
            unit_resource_id="MU_CALL_UNIT",
            fragment="call_session",
            origin="derived",
            created_at=_now(),
            updated_at=_now(),
        )
        repository.upsert_metric_alias(
            session,
            metric_resource_id="ME_211",
            alias_key="CPU Usage(%)",
            normalized_alias="cpu usage percent",
            origin="manual",
            created_at=_now(),
            updated_at=_now(),
        )
        repository.record_audit(
            session,
            audit_id="audit-1",
            entity_type="resource",
            entity_id="MU_CALL_UNIT",
            action="import",
            after_snapshot={"resource_id": resource.resource_id},
            actor="tester",
            source="import",
            request_id="req-1",
            created_at=_now(),
        )
        repository.set_setting(session, "upgrade_notice", {"v8": True}, updated_at=_now())
        session.commit()

        assert session.get(KpiV8ImportEvent, "import-1") is not None
        assert len(repository.list_resources(session)) == 2
        assert repository.list_unit_fragments(session, "MU_CALL_UNIT")[0] is fragment
        assert repository.list_metric_aliases(session, "ME_211")[0] is alias
        assert repository.get_setting(session, "upgrade_notice") == {"v8": True}
        assert session.scalars(select(KpiV8Resource.resource_id).order_by(KpiV8Resource.resource_id)).all() == [
            "ME_211",
            "MU_CALL_UNIT",
        ]
