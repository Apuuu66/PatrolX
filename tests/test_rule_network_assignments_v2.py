"""规则网元归属 v2 服务、API 与迁移契约测试（T019A）。"""

from __future__ import annotations

import ast
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import rule_network_assignments_v2
from app.api.errors import AppError
from app.core.config import settings
from app.inspectors.base import Inspector
from app.models import kpi_v6 as schemas
from app.models.db import (
    KpiRuleAssignmentAudit,
    KpiRuleAssignmentGlobalState,
    KpiRuleAssignmentState,
    KpiRuleNetworkAssignment,
    RuleState,
    session_factory,
)
from app.models.schemas import Error, Priority, RuleCategory, Severity
from app.services.auth import AuthSession, get_current_user

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "docs" / "api" / "openapi.yaml"
_V2_PREFIX = "/api/v2/rule-network-assignments"
_V2_OPERATIONS = {
    ("GET", _V2_PREFIX),
    ("POST", f"{_V2_PREFIX}/batch"),
    ("GET", f"{_V2_PREFIX}/audits"),
    ("PATCH", f"{_V2_PREFIX}/{{rule_code}}"),
}
_V2_OPERATION_IDS = {
    "listRuleNetworkAssignmentsV2",
    "batchUpdateRuleNetworkAssignmentsV2",
    "listRuleNetworkAssignmentAuditsV2",
    "updateRuleNetworkAssignmentV2",
}
_ASSET_TABLES = {
    "kpi_rule_assignment_states",
    "kpi_rule_network_assignments",
    "kpi_rule_assignment_global_state",
    "kpi_rule_assignment_audits",
}
_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "trace"})


_ADMIN = AuthSession(
    token="rule-assignment-admin-token",
    username="rule-admin",
    role="admin",
)


def _rule(
    code: str,
    *,
    name: str,
    priority: Priority = Priority.P1,
    hidden: bool = False,
) -> Inspector:
    return Inspector(
        code=code,
        name=name,
        category=RuleCategory.KPI,
        severity=Severity.MEDIUM,
        priority=priority,
        rule_version="1.0.0",
        description=f"{name}说明",
        recommendation=f"{name}建议",
        hidden=hidden,
        source_patterns=[r"kpi/.+\.csv"],
        run=lambda _context: None,
    )


@dataclass
class _FakeRegistry:
    rules: list[Inspector]

    def load_all(self) -> None:
        return None

    def all(self, include_hidden: bool = False) -> list[Inspector]:
        ordered = sorted(self.rules, key=lambda rule: (rule.priority, rule.code))
        return ordered if include_hidden else [rule for rule in ordered if not rule.hidden]

    def get(self, code: str) -> Inspector:
        for rule in self.rules:
            if rule.code == code:
                return rule
        raise KeyError(code)


@pytest.fixture
def assignment_registry() -> _FakeRegistry:
    return _FakeRegistry(
        rules=[
            _rule("kpi.measurement_units", name="测量单元巡检"),
            _rule(
                "kpi.media.unassigned",
                name="媒体资源未归属规则",
                priority=Priority.P2,
            ),
            _rule(
                "pkg.extract",
                name="内部解压",
                hidden=True,
            ),
        ]
    )


def _patch_request(
    network_element_types: list[str],
    *,
    expected_revision: int = 0,
    confirm_unassign: bool = False,
) -> schemas.KpiRuleAssignmentPatchRequestV6:
    return schemas.KpiRuleAssignmentPatchRequestV6(
        expected_revision=expected_revision,
        network_element_types=network_element_types,
        confirm_unassign=confirm_unassign,
    )


def _batch_item(
    rule_code: str,
    network_element_types: list[str],
    *,
    expected_revision: int,
    confirm_unassign: bool = False,
) -> schemas.KpiRuleAssignmentBatchItemV6:
    return schemas.KpiRuleAssignmentBatchItemV6(
        rule_code=rule_code,
        expected_revision=expected_revision,
        network_element_types=network_element_types,
        confirm_unassign=confirm_unassign,
    )


def test_initial_catalog_is_unassigned_and_ignores_legacy_rule_state(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    with session_factory() as session:
        session.add(
            RuleState(
                rule_code="kpi.measurement_units",
                enabled=True,
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()

    page = rule_network_assignments.list_rule_assignments(
        page=1,
        page_size=20,
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    assert page.global_revision == 0
    assert page.total == 2
    assert page.can_write is True
    assert [item.rule_code for item in page.items] == [
        "kpi.measurement_units",
        "kpi.media.unassigned",
    ]
    assert {item.assignment_state for item in page.items} == {schemas.KpiRuleAssignmentState.UNASSIGNED}
    assert all(item.network_element_types == [] for item in page.items)
    assert all(item.revision == 0 for item in page.items)

    with session_factory() as session:
        assert session.query(KpiRuleNetworkAssignment).count() == 0
        assert session.query(KpiRuleAssignmentState).count() == 0


def test_single_patch_replaces_multiple_types_and_appends_audit(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    assigned = rule_network_assignments.update_rule_assignment(
        "kpi.measurement_units",
        _patch_request(["CSP", "UMF"]),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    assert assigned.assignment_state == schemas.KpiRuleAssignmentState.ASSIGNED
    assert assigned.network_element_types == ["UMF", "CSP"]
    assert assigned.revision == 1
    assert assigned.global_revision == 1
    assert assigned.audit_id
    assert "后续" in (assigned.snapshot_notice or "")

    assigned_csp_only = rule_network_assignments.update_rule_assignment(
        "kpi.measurement_units",
        _patch_request(["CSP"], expected_revision=1),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    assert assigned_csp_only.network_element_types == ["CSP"]
    assert assigned_csp_only.revision == 2
    assert assigned_csp_only.global_revision == 2

    with session_factory() as session:
        audit = session.get(KpiRuleAssignmentAudit, assigned.audit_id)
        assert audit is not None
        assert audit.rule_code == "kpi.measurement_units"
        assert audit.before_network_element_types == []
        assert audit.after_network_element_types == ["UMF", "CSP"]
        assert audit.rule_revision == 1
        assert audit.global_revision == 1
        assert audit.actor == _ADMIN.username
        assert audit.source == "api"
        assert audit.result == "success"


def test_stale_revision_is_rejected_without_writing(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    first = rule_network_assignments.update_rule_assignment(
        "kpi.measurement_units",
        _patch_request(["UMF"]),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    with pytest.raises(rule_network_assignments.RuleAssignmentError) as exc_info:
        rule_network_assignments.update_rule_assignment(
            "kpi.measurement_units",
            _patch_request(["CSP"], expected_revision=first.revision - 1),
            actor=_ADMIN,
            registry_override=assignment_registry,
        )

    assert exc_info.value.code == "rule_assignment_revision_conflict"
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == {
        "rule_code": "kpi.measurement_units",
        "expected_revision": 0,
        "current_revision": 1,
    }

    with session_factory() as session:
        state = session.get(KpiRuleAssignmentState, "kpi.measurement_units")
        assert state is not None
        assert state.revision == 1
        assert [
            row.network_element_type
            for row in session.query(KpiRuleNetworkAssignment)
            .filter(KpiRuleNetworkAssignment.rule_code == "kpi.measurement_units")
            .all()
        ] == ["UMF"]


def test_batch_is_atomic_and_increments_global_revision_once(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    response = rule_network_assignments.batch_update_rule_assignments(
        schemas.KpiRuleAssignmentBatchRequestV6(
            items=[
                _batch_item(
                    "kpi.measurement_units",
                    ["UMF", "CSP"],
                    expected_revision=0,
                ),
                _batch_item(
                    "kpi.media.unassigned",
                    [],
                    expected_revision=0,
                    confirm_unassign=True,
                ),
            ]
        ),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    assert response.global_revision == 1
    assert len(response.audit_ids) == 2
    assert [item.revision for item in response.items] == [1, 1]
    assert response.items[1].assignment_state == schemas.KpiRuleAssignmentState.UNASSIGNED


def test_batch_conflict_applies_nothing(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    rule_network_assignments.update_rule_assignment(
        "kpi.measurement_units",
        _patch_request(["UMF"]),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    with pytest.raises(rule_network_assignments.RuleAssignmentError) as exc_info:
        rule_network_assignments.batch_update_rule_assignments(
            schemas.KpiRuleAssignmentBatchRequestV6(
                items=[
                    _batch_item(
                        "kpi.measurement_units",
                        ["CSP"],
                        expected_revision=0,
                    ),
                    _batch_item(
                        "kpi.media.unassigned",
                        ["UMF"],
                        expected_revision=0,
                    ),
                ]
            ),
            actor=_ADMIN,
            registry_override=assignment_registry,
        )

    assert exc_info.value.code == "rule_assignment_revision_conflict"
    assert exc_info.value.detail["applied"] is False
    assert exc_info.value.detail["conflicts"] == [
        {
            "rule_code": "kpi.measurement_units",
            "expected_revision": 0,
            "current_revision": 1,
        }
    ]

    with session_factory() as session:
        rows = session.query(KpiRuleNetworkAssignment).all()
        assert [(row.rule_code, row.network_element_type) for row in rows] == [("kpi.measurement_units", "UMF")]
        global_state = session.get(KpiRuleAssignmentGlobalState, 1)
        assert global_state is not None
        assert global_state.revision == 1


def test_duplicate_rule_batch_is_rejected_before_writes(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    with pytest.raises(rule_network_assignments.RuleAssignmentError) as exc_info:
        rule_network_assignments.batch_update_rule_assignments(
            schemas.KpiRuleAssignmentBatchRequestV6(
                items=[
                    _batch_item(
                        "kpi.measurement_units",
                        ["UMF"],
                        expected_revision=0,
                    ),
                    _batch_item(
                        "kpi.measurement_units",
                        ["CSP"],
                        expected_revision=0,
                    ),
                ]
            ),
            actor=_ADMIN,
            registry_override=assignment_registry,
        )

    assert exc_info.value.code == "duplicate_rule_in_batch"
    assert exc_info.value.status_code == 400


def test_empty_assignment_requires_explicit_confirmation(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    with pytest.raises(ValidationError, match="清空最后归属必须显式确认"):
        _patch_request([])

    unconfirmed = schemas.KpiRuleAssignmentPatchRequestV6.model_construct(
        expected_revision=0,
        network_element_types=[],
        confirm_unassign=False,
    )
    with pytest.raises(rule_network_assignments.RuleAssignmentError) as exc_info:
        rule_network_assignments.update_rule_assignment(
            "kpi.measurement_units",
            unconfirmed,
            actor=_ADMIN,
            registry_override=assignment_registry,
        )

    assert exc_info.value.code == "rule_unassign_confirmation_required"
    assert exc_info.value.status_code == 400


def test_public_scope_values_are_rejected(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    for invalid in ("COMMON", "*", "PUBLIC", "A" * 33, ""):
        with pytest.raises(ValidationError):
            _patch_request([invalid])

    forged = schemas.KpiRuleAssignmentPatchRequestV6.model_construct(
        expected_revision=0,
        network_element_types=["GENERIC"],
        confirm_unassign=False,
    )
    with pytest.raises(rule_network_assignments.RuleAssignmentError) as exc_info:
        rule_network_assignments.update_rule_assignment(
            "kpi.measurement_units",
            forged,
            actor=_ADMIN,
            registry_override=assignment_registry,
        )

    assert exc_info.value.code == "invalid_network_element_type"
    assert exc_info.value.status_code == 400


def test_only_normal_business_rules_are_mutable(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    with pytest.raises(rule_network_assignments.RuleAssignmentError) as hidden:
        rule_network_assignments.update_rule_assignment(
            "pkg.extract",
            _patch_request(["UMF"]),
            actor=_ADMIN,
            registry_override=assignment_registry,
        )
    assert hidden.value.code == "business_rule_not_found"
    assert hidden.value.status_code == 404

    with pytest.raises(rule_network_assignments.RuleAssignmentError) as unknown:
        rule_network_assignments.update_rule_assignment(
            "kpi.unknown",
            _patch_request(["UMF"]),
            actor=_ADMIN,
            registry_override=assignment_registry,
        )
    assert unknown.value.code == "business_rule_not_found"


def test_catalog_filters_search_and_audits(
    isolated_db,
    assignment_registry: _FakeRegistry,
) -> None:
    from app.services import rule_network_assignments

    first = rule_network_assignments.update_rule_assignment(
        "kpi.measurement_units",
        _patch_request(["UMF"]),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )
    rule_network_assignments.update_rule_assignment(
        "kpi.media.unassigned",
        _patch_request(["CSP"]),
        actor=_ADMIN,
        registry_override=assignment_registry,
    )

    umf = rule_network_assignments.list_rule_assignments(
        network_element_type="UMF",
        actor=_ADMIN,
        registry_override=assignment_registry,
    )
    assert [item.rule_code for item in umf.items] == ["kpi.measurement_units"]

    unassigned = rule_network_assignments.list_rule_assignments(
        assignment_state=schemas.KpiRuleAssignmentState.UNASSIGNED,
        actor=_ADMIN,
        registry_override=assignment_registry,
    )
    assert unassigned.total == 0

    searched = rule_network_assignments.list_rule_assignments(
        search="媒体资源",
        actor=_ADMIN,
        registry_override=assignment_registry,
    )
    assert [item.rule_code for item in searched.items] == ["kpi.media.unassigned"]

    audit_page = rule_network_assignments.list_rule_assignment_audits(
        network_element_type="UMF",
        page=1,
        page_size=20,
    )
    assert audit_page.total == 1
    assert audit_page.items[0].audit_id == first.audit_id
    assert audit_page.items[0].after_network_element_types == ["UMF"]


def _build_v2_app() -> FastAPI:
    """只挂载 v2 规则归属路由，避免依赖 T019B 的运行时挂载。"""
    app = FastAPI()
    app.include_router(rule_network_assignments_v2.router, prefix="/api/v2")

    @app.exception_handler(AppError)
    async def _app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=Error(code=exc.code, message=exc.message, detail=exc.detail).model_dump(),
        )

    return app


def _v2_client(role: str = "admin") -> TestClient:
    app = _build_v2_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"rule-assignment-v2-{role}-token",
        username=f"rule-v2-{role}",
        role=role,
    )
    return TestClient(app)


@cache
def _load_contract() -> dict:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def _v2_operations(contract: dict) -> dict[tuple[str, str], dict]:
    operations: dict[tuple[str, str], dict] = {}
    for path, item in contract.get("paths", {}).items():
        if path != _V2_PREFIX and not path.startswith(_V2_PREFIX + "/"):
            continue
        for method, operation in item.items():
            if method.lower() in _HTTP_METHODS and isinstance(operation, dict):
                operations[(method.upper(), path)] = operation
    return operations


def _collect_refs(value: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str):
            refs.add(ref)
        for child in value.values():
            refs |= _collect_refs(child)
    elif isinstance(value, list):
        for child in value:
            refs |= _collect_refs(child)
    return refs


def test_v2_contract_has_exactly_four_migrated_operations() -> None:
    contract = _load_contract()
    operations = _v2_operations(contract)

    assert set(operations) == _V2_OPERATIONS
    assert len(operations) == 4
    assert {operation["operationId"] for operation in operations.values()} == _V2_OPERATION_IDS


def test_v2_router_declares_exactly_four_rule_assignment_operations() -> None:
    methods = {
        (method, route.path)
        for route in rule_network_assignments_v2.router.routes
        for method in getattr(route, "methods", set())
    }
    assert methods == {
        ("GET", "/rule-network-assignments"),
        ("POST", "/rule-network-assignments/batch"),
        ("GET", "/rule-network-assignments/audits"),
        ("PATCH", "/rule-network-assignments/{rule_code}"),
    }


def test_v2_migration_preserves_four_rule_assignment_asset_tables(isolated_db) -> None:
    assert {
        KpiRuleAssignmentState.__tablename__,
        KpiRuleNetworkAssignment.__tablename__,
        KpiRuleAssignmentGlobalState.__tablename__,
        KpiRuleAssignmentAudit.__tablename__,
    } == _ASSET_TABLES

    with sqlite3.connect(settings.sqlite_path) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    assert _ASSET_TABLES <= {row[0] for row in rows}


def test_v2_rule_assignment_contract_is_not_polluted_by_v7_kpi_dtos() -> None:
    contract = _load_contract()
    operations = _v2_operations(contract)

    refs: set[str] = set()
    for operation in operations.values():
        refs |= _collect_refs(operation)
    assert refs
    assert not [ref for ref in refs if "V7" in ref]
    ref_names = {ref.rsplit("/", 1)[-1] for ref in refs}
    assert {
        "KpiRuleNetworkAssignmentPageV6",
        "KpiRuleAssignmentBatchRequestV6",
        "KpiRuleAssignmentBatchResponseV6",
        "KpiRuleAssignmentAuditPageV6",
        "KpiRuleAssignmentPatchRequestV6",
        "KpiRuleAssignmentWriteResultV6",
    } <= ref_names

    v7_text = json.dumps(
        {path: item for path, item in contract["paths"].items() if path.startswith("/api/v7/")},
        ensure_ascii=False,
    )
    for schema_name, schema in contract["components"]["schemas"].items():
        if schema_name.endswith("V7"):
            v7_text += json.dumps(schema, ensure_ascii=False)
    for token in (
        *_ASSET_TABLES,
        "KpiRuleAssignment",
        "KpiRuleNetworkAssignment",
    ):
        assert token not in v7_text


def test_v2_router_source_does_not_import_v7_kpi_dtos() -> None:
    source = Path(rule_network_assignments_v2.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)
        elif isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
    assert not [module for module in imported_modules if "kpi_v7" in module]
    assert "V7" not in source


def test_v2_api_exposes_catalog_patch_batch_audit_and_conflicts(
    isolated_db,
    assignment_registry: _FakeRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import rule_network_assignments

    monkeypatch.setattr(rule_network_assignments, "registry", assignment_registry)
    client = _v2_client()

    listed = client.get(_V2_PREFIX, params={"page_size": 20})
    assert listed.status_code == 200
    assert listed.json()["global_revision"] == 0
    assert listed.json()["total"] == 2
    assert {item["assignment_state"] for item in listed.json()["items"]} == {"unassigned"}

    patched = client.patch(
        f"{_V2_PREFIX}/kpi.measurement_units",
        json={
            "expected_revision": 0,
            "network_element_types": ["UMF", "CSP"],
            "confirm_unassign": False,
        },
    )
    assert patched.status_code == 200
    assert patched.json()["network_element_types"] == ["UMF", "CSP"]
    assert patched.json()["revision"] == 1

    filtered = client.get(
        _V2_PREFIX,
        params={"network_element_type": "UMF"},
    )
    assert filtered.status_code == 200
    assert [item["rule_code"] for item in filtered.json()["items"]] == ["kpi.measurement_units"]

    batch = client.post(
        f"{_V2_PREFIX}/batch",
        json={
            "items": [
                {
                    "rule_code": "kpi.measurement_units",
                    "expected_revision": 1,
                    "network_element_types": ["CSP"],
                },
                {
                    "rule_code": "kpi.media.unassigned",
                    "expected_revision": 0,
                    "network_element_types": [],
                    "confirm_unassign": True,
                },
            ]
        },
    )
    assert batch.status_code == 200
    assert batch.json()["global_revision"] == 2
    assert len(batch.json()["audit_ids"]) == 2

    stale = client.patch(
        f"{_V2_PREFIX}/kpi.measurement_units",
        json={
            "expected_revision": 1,
            "network_element_types": ["UMF"],
        },
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "rule_assignment_revision_conflict"

    audits = client.get(
        f"{_V2_PREFIX}/audits",
        params={"network_element_type": "UMF", "page_size": 20},
    )
    assert audits.status_code == 200
    assert audits.json()["total"] == 2
    assert {item["result"] for item in audits.json()["items"]} == {"success"}


def test_v2_api_validates_filter_and_empty_unassign(
    isolated_db,
    assignment_registry: _FakeRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import rule_network_assignments

    monkeypatch.setattr(rule_network_assignments, "registry", assignment_registry)
    client = _v2_client()

    conflicting = client.get(
        _V2_PREFIX,
        params={
            "network_element_type": "UMF",
            "assignment_state": "unassigned",
        },
    )
    assert conflicting.status_code == 400
    assert conflicting.json()["code"] == "invalid_rule_assignment_filter"

    invalid_type = client.get(
        _V2_PREFIX,
        params={"network_element_type": "GENERIC"},
    )
    assert invalid_type.status_code == 400
    assert invalid_type.json()["code"] == "invalid_network_element_type"

    unconfirmed = client.patch(
        f"{_V2_PREFIX}/kpi.measurement_units",
        json={
            "expected_revision": 0,
            "network_element_types": [],
            "confirm_unassign": False,
        },
    )
    assert unconfirmed.status_code == 422


def test_v2_api_maps_viewer_to_domain_forbidden(
    isolated_db,
    assignment_registry: _FakeRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import rule_network_assignments

    monkeypatch.setattr(rule_network_assignments, "registry", assignment_registry)
    client = _v2_client(role="viewer")

    denied = client.patch(
        f"{_V2_PREFIX}/kpi.measurement_units",
        json={
            "expected_revision": 0,
            "network_element_types": ["UMF"],
        },
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "rule_assignment_write_forbidden"
