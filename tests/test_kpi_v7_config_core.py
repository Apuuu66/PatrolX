"""KPI v7 配置写服务、导入、审计与幂等测试。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.models.db import (
    KpiV7ConfigAudit,
    KpiV7IdempotencyRecord,
    KpiV7MeasurementUnit,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    session_factory,
)
from app.models.kpi_v7 import (
    KpiImportResultV7,
    KpiMeasurementUnitPatchV7,
    KpiTagCreateV7,
    KpiTagPatchV7,
)
from app.services.kpi_v7 import config, imports
from app.services.kpi_v7.errors import KpiConfigError


def _fp(value: str = "x") -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _commit(fn):
    with session_factory() as session:
        result = fn(session)
        session.commit()
        return result


def test_update_measurement_unit_increments_revision_and_writes_audit(isolated_db: Path) -> None:
    dto = _commit(
        lambda session: config.update_measurement_unit(
            session,
            "pod_metric_unit",
            KpiMeasurementUnitPatchV7(
                expected_revision=0, name_zh="Pod 单元", inspection_enabled=False, change_reason="调整"
            ),
            actor="admin",
            request_id="req-1",
            request_fingerprint=_fp(),
        )
    )
    assert dto.revision == 1
    assert dto.name_zh == "Pod 单元"
    assert dto.inspection_enabled is False
    with session_factory() as session:
        row = session.get(KpiV7MeasurementUnit, "pod_metric_unit")
        assert row is not None and row.revision == 1
        audit = session.scalars(
            select(KpiV7ConfigAudit).where(KpiV7ConfigAudit.entity_type == "measurement_unit")
        ).one()
        assert audit.actor == "admin"
        assert audit.action == "update"
        assert audit.response_status == 200
        assert audit.after_snapshot["name_zh"] == "Pod 单元"


def test_revision_conflict_rolls_back_without_partial_write(isolated_db: Path) -> None:
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            config.update_measurement_unit(
                session,
                "pod_metric_unit",
                KpiMeasurementUnitPatchV7(expected_revision=9, name_zh="不应写入"),
                actor="admin",
                request_id="req-2",
                request_fingerprint=_fp(),
            )
        assert exc.value.code == "kpi_measurement_unit_revision_conflict"
        session.rollback()
    with session_factory() as session:
        row = session.get(KpiV7MeasurementUnit, "pod_metric_unit")
        assert row is not None and row.revision == 0 and row.name_zh != "不应写入"
        assert session.scalar(select(func.count()).select_from(KpiV7ConfigAudit)) == 0


def test_tag_create_reuses_same_fingerprint_and_conflicts_on_different(isolated_db: Path) -> None:
    created, replay = _commit(
        lambda session: config.create_tag(
            session,
            KpiTagCreateV7(name="重点标签", color="#ABCDEF"),
            actor="admin",
            request_id="req-tag",
            request_fingerprint=_fp("a"),
            idempotency_key="key-1",
        )
    )
    assert replay is False
    assert created.code.startswith("tag_")
    replayed, is_replay = _commit(
        lambda session: config.create_tag(
            session,
            KpiTagCreateV7(name="重点标签", color="#ABCDEF"),
            actor="admin",
            request_id="req-tag-2",
            request_fingerprint=_fp("a"),
            idempotency_key="key-1",
        )
    )
    assert is_replay is True
    assert replayed.tag_id == created.tag_id
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KpiV7IdempotencyRecord)) == 1
        assert (
            session.scalar(
                select(func.count()).select_from(KpiV7ConfigAudit).where(KpiV7ConfigAudit.entity_type == "tag")
            )
            == 1
        )
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            config.create_tag(
                session,
                KpiTagCreateV7(name="重点标签", color="#ABCDEF"),
                actor="admin",
                request_id="req-tag-3",
                request_fingerprint=_fp("b"),
                idempotency_key="key-1",
            )
        assert exc.value.code == "kpi_idempotency_conflict"


def test_failed_tag_create_does_not_consume_key(isolated_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("模拟写入失败")

    monkeypatch.setattr(config, "_generate_tag_code", boom)
    with session_factory() as session:
        with pytest.raises(RuntimeError):
            config.create_tag(
                session,
                KpiTagCreateV7(name="失败标签"),
                actor="admin",
                request_id="req-fail",
                request_fingerprint=_fp("c"),
                idempotency_key="key-fail",
            )
        session.rollback()
    with session_factory() as session:
        assert session.get(KpiV7IdempotencyRecord, ("admin", "createKpiTagV7", "key-fail")) is None
        assert session.scalar(select(func.count()).select_from(KpiV7ConfigAudit)) == 0


def test_tag_patch_requires_revision_and_audits(isolated_db: Path) -> None:
    created, _ = _commit(
        lambda session: config.create_tag(
            session,
            KpiTagCreateV7(name="待更新"),
            actor="admin",
            request_id="req-tag-up",
            request_fingerprint=_fp(),
        )
    )
    updated = _commit(
        lambda session: config.update_tag(
            session,
            created.tag_id,
            KpiTagPatchV7(expected_revision=0, name="已更新", color="#123456"),
            actor="admin",
            request_id="req-tag-up-2",
            request_fingerprint=_fp(),
        )
    )
    assert updated.revision == 1
    assert updated.name == "已更新"
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            config.update_tag(
                session,
                created.tag_id,
                KpiTagPatchV7(expected_revision=0, name="过期写入"),
                actor="admin",
                request_id="req-tag-up-3",
                request_fingerprint=_fp(),
            )
        assert exc.value.code == "kpi_tag_revision_conflict"


CSV = (
    "资源id,中文描述,英文描述,主行为标签,附加标签\n"
    "CPU,CPU 使用率,CPU Usage,cpu_guard,team_focus|core_metric\n"
    "MEM,内存使用率,Memory Usage,memory_guard,\n"
)


def test_import_creates_definitions_tags_audit_and_idempotency(isolated_db: Path) -> None:
    dto, replay = _commit(
        lambda session: imports.import_preset_csv(
            session,
            filename="preset.csv",
            content=CSV.encode(),
            actor="admin",
            request_id="req-import",
            request_fingerprint=_fp("import-a"),
            idempotency_key="import-key",
        )
    )
    assert replay is False
    assert isinstance(dto, KpiImportResultV7)
    assert dto.status == "succeeded"
    assert dto.counts.total_rows == 2
    assert dto.counts.created_definitions == 2
    assert dto.counts.created_tag_assignments == 2
    with session_factory() as session:
        cpu = session.scalar(select(KpiV7MetricDefinition).where(KpiV7MetricDefinition.metric_id == "CPU"))
        assert cpu is not None and cpu.primary_behavior == "cpu_guard" and cpu.lifecycle_state == "confirmed"
        tag_ids = set(
            session.scalars(
                select(KpiV7MetricTag.tag_id).where(KpiV7MetricTag.metric_definition_id == cpu.metric_definition_id)
            ).all()
        )
        assert tag_ids == {"tag_team_focus", "tag_core_metric"}
        audit = session.scalars(select(KpiV7ConfigAudit).where(KpiV7ConfigAudit.entity_type == "import")).one()
        assert audit.response_status == 201
        assert audit.idempotency_key == "import-key"
        assert session.get(KpiV7IdempotencyRecord, ("admin", "createKpiImportV7", "import-key")) is not None
    replayed, is_replay = _commit(
        lambda session: imports.import_preset_csv(
            session,
            filename="preset.csv",
            content=CSV.encode(),
            actor="admin",
            request_id="req-import-2",
            request_fingerprint=_fp("import-a"),
            idempotency_key="import-key",
        )
    )
    assert is_replay is True
    assert replayed.import_id == dto.import_id
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KpiV7MetricDefinition)) == 34


def test_import_same_key_different_fingerprint_conflicts(isolated_db: Path) -> None:
    _commit(
        lambda session: imports.import_preset_csv(
            session,
            filename="preset.csv",
            content=CSV.encode(),
            actor="admin",
            request_id="req-import",
            request_fingerprint=_fp("import-a"),
            idempotency_key="import-key",
        )
    )
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            imports.import_preset_csv(
                session,
                filename="preset.csv",
                content=CSV.encode(),
                actor="admin",
                request_id="req-import-2",
                request_fingerprint=_fp("import-b"),
                idempotency_key="import-key",
            )
        assert exc.value.code == "kpi_import_conflict"
        session.rollback()


def test_import_invalid_header_leaves_no_assets_or_key(isolated_db: Path) -> None:
    bad = "资源id,中文描述,英文描述,network_element_type\nCPU,CPU,CPU,CSP\n".encode()
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            imports.import_preset_csv(
                session,
                filename="bad.csv",
                content=bad,
                actor="admin",
                request_id="req-bad",
                request_fingerprint=_fp("bad"),
                idempotency_key="bad-key",
            )
        assert exc.value.status_code == 400
        assert exc.value.code == "kpi_import_invalid"
        session.rollback()
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KpiV7MetricDefinition)) == 32
        assert session.get(KpiV7IdempotencyRecord, ("admin", "createKpiImportV7", "bad-key")) is None
        assert session.scalar(select(func.count()).select_from(KpiV7ConfigAudit)) == 0


def test_import_rejects_conflicting_duplicate_resource(isolated_db: Path) -> None:
    content = ("资源id,中文描述,英文描述\nCPU,CPU 使用率,CPU Usage\nCPU,CPU 冲突,CPU Conflict\n").encode()
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            imports.import_preset_csv(
                session,
                filename="dup.csv",
                content=content,
                actor="admin",
                request_id="req-dup",
                request_fingerprint=_fp(),
            )
        assert exc.value.status_code == 409
        assert exc.value.code == "kpi_import_conflict"
        session.rollback()
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KpiV7MetricDefinition)) == 32


def test_import_rejects_unknown_tag_without_partial_write(isolated_db: Path) -> None:
    content = "资源id,中文描述,英文描述,附加标签\nCPU,CPU 使用率,CPU Usage,not_exists\n".encode()
    with session_factory() as session:
        with pytest.raises(KpiConfigError) as exc:
            imports.import_preset_csv(
                session,
                filename="unknown-tag.csv",
                content=content,
                actor="admin",
                request_id="req-unknown-tag",
                request_fingerprint=_fp(),
            )
        assert exc.value.status_code == 409
        session.rollback()
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(KpiV7MetricDefinition)) == 32
