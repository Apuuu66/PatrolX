"""KPI v7 仓储查询与 revision 读取测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.models.db import (
    KpiV7Baseline,
    KpiV7MeasurementBinding,
    KpiV7MeasurementObject,
    KpiV7MetricDefinition,
    KpiV7MetricTag,
    KpiV7TagDefinition,
    session_factory,
)
from app.services.kpi_v7 import repository


def _now() -> datetime:
    return datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _seed() -> None:
    now = _now()
    with session_factory() as session:
        session.add(
            KpiV7MeasurementObject(
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                display_name="Pod A",
                source="discovered",
                revision=2,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-cpu",
                metric_id="CPU",
                name_zh="CPU 使用率",
                name_en="CPU Usage",
                unit_code="percent",
                primary_behavior="cpu_guard",
                lifecycle_state="confirmed",
                source="preset",
                revision=3,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiV7MetricDefinition(
                metric_definition_id="metric-unknown",
                metric_id="UNKNOWN",
                name_zh="未知指标",
                name_en="Unknown",
                unit_code="unknown",
                primary_behavior="display_only",
                lifecycle_state="pending",
                source="discovered",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-confirmed",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                source_column="CPU",
                source_column_key="cpu",
                source_path_patterns=["**/*.csv"],
                state="confirmed",
                source="preset",
                revision=1,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            KpiV7MeasurementBinding(
                binding_id="binding-candidate",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-unknown",
                source_column="UNKNOWN",
                source_column_key="unknown",
                source_path_patterns=["**/*.csv"],
                state="candidate",
                source="discovered",
                revision=0,
                created_at=now,
                updated_at=now,
            )
        )
        tag = session.get(KpiV7TagDefinition, "tag_team_focus")
        assert tag is not None
        session.add(
            KpiV7MetricTag(
                metric_definition_id="metric-cpu",
                tag_id="tag_team_focus",
                source="preset",
                assigned_by="tester",
                assigned_at=now,
            )
        )
        session.add(
            KpiV7Baseline(
                baseline_id="baseline-cpu",
                version_key="V1",
                measurement_unit_id="pod_metric_unit",
                object_key="pod-a",
                metric_definition_id="metric-cpu",
                baseline_value=80.0,
                state="active",
                source="preset",
                revision=4,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()


def test_unit_projection_counts_bindings_and_revision(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        units, total = repository.list_units(session)
        assert total == 3
        pod = next(item for item in units if item.measurement_unit_id == "pod_metric_unit")
        assert pod.measurement_unit_type.value == "pod_metric_unit"
        assert pod.metric_binding_count == 2
        assert pod.pending_binding_count == 1
        assert pod.conflict_binding_count == 0
        assert pod.revision == 0
        assert repository.get_revision(session, "measurement_unit", "pod_metric_unit") == 0


def test_metric_projection_aggregates_units_and_tags(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        metric = repository.get_metric(session, "metric-cpu")
        assert metric is not None
        assert metric.binding_count == 1
        assert [usage.measurement_unit_id for usage in metric.measurement_units] == ["pod_metric_unit"]
        assert [tag.code for tag in metric.additional_tags] == ["team_focus"]
        assert metric.primary_behavior.value == "cpu_guard"
        assert repository.get_revision(session, "metric_definition", "metric-cpu") == 3


def test_binding_list_separates_states_and_projects_metric(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        confirmed, total = repository.list_bindings(session, state="confirmed", page_size=100)
        assert total == 33
        confirmed_cpu = next(item for item in confirmed if item.metric_id == "CPU")
        assert confirmed_cpu.measurement_unit_name == "Pod 指标测量单元"
        candidates, candidate_total = repository.list_bindings(session, state="candidate")
        assert candidate_total == 1
        assert candidates[0].metric_definition_id == "metric-unknown"
        assert repository.get_revision(session, "binding", "binding-confirmed") == 1


def test_object_projection_aggregates_tags_and_lifecycle(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        objects, total = repository.list_objects(session, "pod_metric_unit")
        assert total == 1
        assert objects[0].binding_count == 2
        assert objects[0].metric_count == 2
        assert objects[0].lifecycle_state.value == "confirmed"
        assert [tag.code for tag in objects[0].additional_tags] == ["team_focus"]


def test_baseline_projection_and_versions(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        baseline = repository.get_baseline(session, "baseline-cpu")
        assert baseline is not None
        assert baseline.version == "V1"
        assert baseline.baseline_value == 80.0
        assert baseline.metric_id == "CPU"
        versions, total = repository.list_baseline_versions(session)
        assert total == 1
        assert versions[0]["version"] == "V1"
        assert versions[0]["baseline_count"] == 1


def test_baseline_search_matches_metric_identity(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        items, total = repository.list_baselines(session, search="CPU")
        assert total == 1
        assert [item.metric_id for item in items] == ["CPU"]


def test_repository_reads_fresh_revision_across_transactions(isolated_db: Path) -> None:
    _seed()
    with session_factory() as session:
        assert repository.get_revision(session, "metric_definition", "metric-cpu") == 3
        row = session.get(KpiV7MetricDefinition, "metric-cpu")
        assert row is not None
        row.revision = 7
        session.commit()
    with session_factory() as session:
        assert repository.get_revision(session, "metric_definition", "metric-cpu") == 7


def test_list_audits_filters_and_order(isolated_db: Path) -> None:
    from app.models.db import KpiV7ConfigAudit

    now = _now()
    with session_factory() as session:
        session.add(
            KpiV7ConfigAudit(
                audit_id="audit-old",
                entity_type="tag",
                entity_id="tag_team_focus",
                action="update",
                actor="admin",
                source="api",
                request_id="req-old",
                idempotency_operation="kpi_tags",
                request_fingerprint="a" * 64,
                created_at=now - timedelta(minutes=1),
            )
        )
        session.add(
            KpiV7ConfigAudit(
                audit_id="audit-new",
                entity_type="tag",
                entity_id="tag_team_focus",
                action="update",
                actor="admin",
                source="api",
                request_id="req-new",
                idempotency_operation="kpi_tags",
                request_fingerprint="b" * 64,
                created_at=now,
            )
        )
        session.commit()
    with session_factory() as session:
        audits, total = repository.list_audits(session, entity_type="tag")
        assert total == 2
        assert [audit.audit_id for audit in audits] == ["audit-new", "audit-old"]
