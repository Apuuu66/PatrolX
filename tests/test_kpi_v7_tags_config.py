"""T047：标签分配、组合筛选输入、使用中删除约束与审计。"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.models.db import (
    KpiV7ConfigAudit,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    session_factory,
)
from app.models.kpi_v7 import KpiMetricDefinitionPatchV7, KpiTagCreateV7, KpiTagPatchV7
from app.services.kpi_v7 import config, config_snapshot, evaluator, parser

NOW = datetime(2026, 9, 18, 9, 59, 58, tzinfo=UTC)
TASK_CONTEXT = {"province": "DEMO_PROVINCE", "operator": "DEMO_OPERATOR", "product": "UMF", "version": "R24.1"}
COLUMNS = (
    "Namespace",
    "Pod Name",
    "Container Name",
    "StarTime",
    "EndTime",
    "Period(Minute)",
    "Reliability",
    "Cause",
    "CPU Max Usage(%)",
)


def _seed() -> None:
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="ns/pod-a",
                display_name="Pod A",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-cpu",
                metric_id="CPU",
                name_zh="CPU 使用率",
                name_en="CPU Usage",
                unit_code="percent",
                display_unit="%",
                primary_behavior="cpu_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=0,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-cpu",
                measurement_unit_id="pod_metric_unit",
                object_key="ns/pod-a",
                metric_definition_id="metric-cpu",
                source_column="CPU Max Usage(%)",
                source_column_key="cpu_max_usage_percent",
                source_path_patterns=[r"kpi/pod_metric_unit_15_0_\d{12}\.csv"],
                state="confirmed",
                source="preset",
                revision=1,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.commit()


def _create_tag(name: str, color: str = "#ABCDEF") -> str:
    with session_factory() as session:
        dto, replay = config.create_tag(
            session,
            KpiTagCreateV7(name=name, color=color),
            actor="admin",
            request_id="req-tag-create",
            request_fingerprint=f"tag:{name}",
        )
        session.commit()
    assert replay is False
    return dto.tag_id


def _assign(metric_revision: int, tag_ids: list[str]) -> None:
    with session_factory() as session:
        config.update_metric_definition(
            session,
            "metric-cpu",
            KpiMetricDefinitionPatchV7(expected_revision=metric_revision, tag_ids=tag_ids),
            actor="admin",
            request_id="req-assign",
            request_fingerprint="assign",
        )
        session.commit()


def _snapshot() -> dict:
    with session_factory() as session:
        return config_snapshot.build_config_snapshot(
            session,
            task_id="task-tags",
            generation_id="g_20260918T100000Z_0000000000aa",
            task_context=TASK_CONTEXT,
            version_key="R24.1",
            frozen_at=NOW,
        )


def _parsed() -> parser.ParsedTask:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerow(["ns", "pod-a", "", "2026-09-18 09:00:00", "", 15, "Reliable", "", 70])
    file = parser.parse_csv_bytes(
        buffer.getvalue().encode(),
        relative_path="kpi/pod_metric_unit_15_0_202609180000.csv",
        measurement_unit_id="pod_metric_unit",
        period_minutes=15,
    )
    return parser.parse_task_files([file])


def _assignments() -> list[tuple[str, str]]:
    with session_factory() as session:
        return [
            (row.metric_definition_id, row.tag_id)
            for row in session.scalars(
                select(KpiV7MetricTag).order_by(KpiV7MetricTag.metric_definition_id, KpiV7MetricTag.tag_id)
            )
        ]


def _audit_count(entity_type: str, action: str | None = None) -> int:
    with session_factory() as session:
        query = select(func.count()).select_from(KpiV7ConfigAudit).where(KpiV7ConfigAudit.entity_type == entity_type)
        if action is not None:
            query = query.where(KpiV7ConfigAudit.action == action)
        return int(session.scalar(query) or 0)


def test_assign_replaces_tags_and_writes_audit(isolated_db: Path) -> None:
    _seed()
    tag_id = _create_tag("重点标签")

    _assign(0, ["tag_team_focus", tag_id])

    assert set(_assignments()) == {("metric-cpu", "tag_team_focus"), ("metric-cpu", tag_id)}
    assert _audit_count("metric_definition", "update") == 1
    with session_factory() as session:
        assignment = session.get(KpiV7MetricTag, {"metric_definition_id": "metric-cpu", "tag_id": tag_id})
        assert assignment is not None
        assert assignment.assigned_by == "admin"
        audit = session.scalars(
            select(KpiV7ConfigAudit).where(
                KpiV7ConfigAudit.entity_type == "metric_definition",
                KpiV7ConfigAudit.action == "update",
            )
        ).one()
        assert audit.response_snapshot is not None
        assert {tag["tag_id"] for tag in audit.response_snapshot["additional_tags"]} == {"tag_team_focus", tag_id}

    _assign(1, [tag_id])
    assert _assignments() == [("metric-cpu", tag_id)]


def test_rename_keeps_tag_identity_and_assignments(isolated_db: Path) -> None:
    _seed()
    _assign(0, ["tag_team_focus"])

    with session_factory() as session:
        dto = config.update_tag(
            session,
            "tag_team_focus",
            KpiTagPatchV7(expected_revision=0, name="团队重点", change_reason="改名"),
            actor="admin",
            request_id="req-rename",
            request_fingerprint="rename",
        )
        session.commit()
    assert dto.tag_id == "tag_team_focus"
    assert dto.code == "team_focus"
    assert dto.name == "团队重点"
    assert dto.revision == 1

    snapshot = _snapshot()
    metric = snapshot["measurement_units"][0]["metrics"][0]
    assert metric["additional_tags"] == [
        {"tag_id": "tag_team_focus", "code": "team_focus", "name": "团队重点", "color": "#1677FF"}
    ]
    result = evaluator.evaluate_snapshot(snapshot, _parsed()).results[0]
    assert result.is_team_focus is True
    assert _assignments() == [("metric-cpu", "tag_team_focus")]


def test_team_focus_is_derived_from_tag_code_without_legacy_table(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        legacy_items_before = session.execute(text("SELECT COUNT(*) FROM kpi_team_focus_items")).scalar_one()
        legacy_revisions_before = session.execute(text("SELECT COUNT(*) FROM kpi_team_focus_revisions")).scalar_one()
    _assign(0, ["tag_team_focus"])
    snapshot = _snapshot()
    result = evaluator.evaluate_snapshot(snapshot, _parsed()).results[0]
    assert result.is_team_focus is True

    _assign(1, [])
    snapshot = _snapshot()
    result = evaluator.evaluate_snapshot(snapshot, _parsed()).results[0]
    assert result.is_team_focus is False
    assert result.additional_tags == ()

    with session_factory() as session:
        legacy_items = session.execute(text("SELECT COUNT(*) FROM kpi_team_focus_items")).scalar_one()
        legacy_revisions = session.execute(text("SELECT COUNT(*) FROM kpi_team_focus_revisions")).scalar_one()
    assert int(legacy_items) == int(legacy_items_before)
    assert int(legacy_revisions) == int(legacy_revisions_before)


def test_combined_primary_behavior_and_tags_survive_snapshot(isolated_db: Path) -> None:
    _seed()
    tag_id = _create_tag("组合标签", "#112233")
    _assign(0, ["tag_team_focus", tag_id])

    snapshot = _snapshot()
    metric = snapshot["measurement_units"][0]["metrics"][0]
    assert metric["primary_behavior"] == "cpu_guard"
    assert {tag["name"] for tag in metric["additional_tags"]} == {"团队关注", "组合标签"}
    assert "team_focus" in {tag["code"] for tag in metric["additional_tags"]}

    result = evaluator.evaluate_snapshot(snapshot, _parsed()).results[0]
    assert result.primary_behavior == "cpu_guard"
    assert result.is_team_focus is True
    assert {tag.name for tag in result.additional_tags} == {"团队关注", "组合标签"}
    assert "team_focus" in {tag.code for tag in result.additional_tags}


def test_delete_in_use_tag_is_blocked_and_unused_delete_leaves_no_orphan(isolated_db: Path) -> None:
    _seed()
    tag_id = _create_tag("待删除标签")
    _assign(0, [tag_id])

    with session_factory() as session:
        with pytest.raises(config.KpiConfigError) as blocked:
            config.delete_tag(
                session,
                tag_id,
                actor="admin",
                request_id="req-delete-blocked",
                request_fingerprint="delete-blocked",
            )
        assert blocked.value.code == "kpi_tag_in_use"
        session.rollback()
    assert _assignments() == [("metric-cpu", tag_id)]

    _assign(1, [])
    with session_factory() as session:
        config.delete_tag(
            session,
            tag_id,
            actor="admin",
            request_id="req-delete",
            request_fingerprint="delete",
        )
        session.commit()

    assert _assignments() == []
    assert _audit_count("tag", "delete") == 1
    with session_factory() as session:
        assert session.get(KpiV7MetricTag, {"metric_definition_id": "metric-cpu", "tag_id": tag_id}) is None
