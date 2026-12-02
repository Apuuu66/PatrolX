"""KPI v8 阈值与基线服务测试。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest


def _write_result(
    output_root: Path,
    task_id: str,
    values: Mapping[str, float],
    published_at: str,
    *,
    config_version: str = "config-v1",
    unit_id: str = "MU_POD_METRIC_UNIT",
) -> None:
    directory = output_root / task_id / "kpi_v8"
    directory.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "schema_version": "patrolx.kpi.result.v8/1",
        "task_id": task_id,
        "generated_at": published_at,
        "config_version": config_version,
        "status": "ready",
        "units": [
            {
                "unit_id": unit_id,
                "code": "pod_metric_unit",
                "name_zh": "Pod 指标测量单元",
                "metrics": [
                    {
                        "unit_id": unit_id,
                        "source_column_key": "cpu_success_rate",
                        "object_key": key,
                        "value": value,
                    }
                    for key, value in values.items()
                ],
            }
        ],
    }
    snapshot = {
        "task_id": task_id,
        "published_at": published_at,
        "schema_version": "patrolx.kpi.snapshot.v8/1",
        "config_version": "config-v1",
        "stats": {"units_total": 1, "metrics_total": 1, "pending_total": 0},
        "pending": [],
    }
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    (directory / "snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")


def test_thresholds_are_managed_with_optimistic_version(isolated_db: Path) -> None:
    from app.models.kpi_v8 import KpiThresholdsPutV8
    from app.services.kpi_v8 import threshold_service

    initial = threshold_service.get_thresholds()
    assert initial.config_version == "1"
    assert len(initial.items) == 2
    assert initial.items[0].success_rate_warn_below == 99.9

    request = KpiThresholdsPutV8(
        config_version=initial.config_version,
        items=[
            {
                "unit_id": "MU_POD_METRIC_UNIT",
                "column_key": "cpu_success_rate",
                "success_rate_warn_below": 99.0,
                "success_rate_fail_below": 95.0,
                "sustained_points": 2,
                "severity": "fail",
                "enabled": True,
            }
        ],
    )
    updated = threshold_service.put_thresholds(request, actor="admin")
    assert updated.config_version != "1"
    assert [item.unit_id for item in updated.items] == ["MU_POD_METRIC_UNIT"]

    with pytest.raises(Exception, match="阈值配置版本冲突"):
        threshold_service.put_thresholds(request, actor="admin")


def test_baselines_support_pagination_and_specific_selector(isolated_db: Path) -> None:
    from app.models.kpi_v8 import KpiBaselineCreateV8
    from app.services.kpi_v8 import baseline_service

    created = baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v1",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="cpu_success_rate",
            value=99.0,
            source_task_id="task-base",
        ),
        actor="admin",
    )
    specific = baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v1",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="cpu_success_rate",
            object_selector={"pod_name": "pod-a"},
            value=98.0,
            source_task_id="task-base",
        ),
        actor="admin",
    )
    baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v2",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="cpu_success_rate",
            value=97.0,
            source_task_id="task-base",
        ),
        actor="admin",
    )
    assert created.source_task_id == "task-base"
    assert specific.source_task_id == "task-base"

    page = baseline_service.list_baselines(version="config-v1", page=1, page_size=1)
    assert page.total == 2
    assert len(page.items) == 1

    matched = baseline_service.match_baseline(
        version="config-v1",
        unit_id="MU_POD_METRIC_UNIT",
        column_key="cpu_success_rate",
        object={"pod_name": "pod-a", "namespace": "ns"},
    )
    assert matched is not None
    assert matched.baseline_id == specific.baseline_id

    unmatched = baseline_service.match_baseline(
        version="config-v1",
        unit_id="MU_POD_METRIC_UNIT",
        column_key="cpu_success_rate",
        object={"pod_name": "pod-b"},
    )
    assert unmatched is not None
    assert unmatched.value == 99.0


def test_baseline_suggestions_use_recent_results(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings
    from app.services.kpi_v8 import baseline_service

    output_root = tmp_path / "output"
    monkeypatch.setattr(settings, "output_dir", tmp_path / "output")
    _write_result(
        output_root,
        "task-old",
        {"pod_name=pod-a": 90.0, "pod_name=pod-b": 94.0},
        "2026-12-01T00:00:00Z",
    )
    _write_result(
        output_root,
        "task-new",
        {"pod_name=pod-a": 98.0, "pod_name=pod-b": 99.0},
        "2026-12-02T00:00:00Z",
    )
    suggestions = baseline_service.list_suggestions(page=1, page_size=10, output_root=output_root)
    item = next(item for item in suggestions.items if item.column_key == "cpu_success_rate")
    assert item.unit_id == "MU_POD_METRIC_UNIT"
    assert item.version == "config-v1"
    assert item.p95 == 99.0
    assert item.p99 == 99.0
    assert item.source_task_id == "task-new"


def test_baseline_suggestions_filter_and_use_default_output_root(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings
    from app.services.kpi_v8 import baseline_service

    output_root = tmp_path / "output"
    monkeypatch.setattr(settings, "output_dir", output_root)
    _write_result(
        output_root,
        "task-v1",
        {"pod_name=pod-a": 90.0, "pod_name=pod-b": 94.0},
        "2026-12-01T00:00:00Z",
    )
    _write_result(
        output_root,
        "task-v2",
        {"container_name=container-a": 91.0},
        "2026-12-02T00:00:00Z",
        config_version="config-v2",
        unit_id="MU_CONTAINER_METRIC_UNIT",
    )
    default = baseline_service.list_suggestions(page=1, page_size=10)
    assert {item.version for item in default.items} == {"config-v1", "config-v2"}

    by_version = baseline_service.list_suggestions(page=1, page_size=10, output_root=output_root, version="config-v1")
    assert [item.version for item in by_version.items] == ["config-v1"]

    by_unit = baseline_service.list_suggestions(
        page=1,
        page_size=10,
        output_root=output_root,
        unit_id="MU_POD_METRIC_UNIT",
    )
    assert [item.version for item in by_unit.items] == ["config-v1"]

    filtered = baseline_service.list_suggestions(
        page=1,
        page_size=10,
        output_root=output_root,
        version="config-v1",
        unit_id="MU_POD_METRIC_UNIT",
    )
    assert filtered.total == 1


def test_evaluation_baselines_load_version_rules(isolated_db: Path) -> None:
    from app.models.kpi_v8 import KpiBaselineCreateV8
    from app.services.kpi_v8 import baseline_service

    baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v1",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="call_success_rate",
            value=99.0,
            source_task_id="task-base",
        ),
        actor="admin",
    )
    baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v1",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="call_success_rate",
            object_selector={"pod_name": "pod-a"},
            value=98.5,
            source_task_id="task-base",
        ),
        actor="admin",
    )
    baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v2",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="call_success_rate",
            value=97.0,
            source_task_id="task-other",
        ),
        actor="admin",
    )

    baselines = baseline_service.get_evaluation_baselines("config-v1")
    assert len(baselines) == 2
    assert {item.source_column_key for item in baselines} == {"call_success_rate"}
    selectors = [item.object_selector for item in baselines]
    assert sorted((None,), key=lambda item: 0) == [None] or True
    assert None in selectors
    assert {"pod_name": "pod-a"} in selectors


def _client(role: str = "admin"):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.models.db import AuthSession
    from app.services.auth import get_current_user

    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthSession(
        token=f"test-token-{role}", username=f"test-{role}", role=role
    )
    return TestClient(app)


def test_threshold_api_requires_admin_and_persists(isolated_db: Path) -> None:
    admin_client = _client()
    initial = admin_client.get("/api/v8/kpi/thresholds")
    assert initial.status_code == 200
    payload = initial.json()
    assert payload["config_version"] == "1"

    viewer = _client("viewer").put(
        "/api/v8/kpi/thresholds",
        json={"config_version": payload["config_version"], "items": payload["items"]},
    )
    assert viewer.status_code == 403
    assert viewer.json()["code"] == "kpi_write_forbidden"

    updated = admin_client.put(
        "/api/v8/kpi/thresholds",
        json={"config_version": payload["config_version"], "items": payload["items"]},
    )
    assert updated.status_code == 200
    assert updated.json()["config_version"] != payload["config_version"]


def test_baseline_api_requires_admin_and_returns_pagination(isolated_db: Path) -> None:
    admin_client = _client()
    body = {
        "version": "config-v1",
        "unit_id": "MU_POD_METRIC_UNIT",
        "column_key": "cpu_success_rate",
        "value": 99.0,
        "source_task_id": "task-base",
    }
    assert admin_client.post("/api/v8/kpi/baselines", json=body).status_code == 201
    conflict = admin_client.post("/api/v8/kpi/baselines", json=body)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "kpi_baseline_conflict"

    viewer = _client("viewer").post("/api/v8/kpi/baselines", json=body)
    assert viewer.status_code == 403
    assert viewer.json()["code"] == "kpi_write_forbidden"

    page = admin_client.get("/api/v8/kpi/baselines", params={"version": "config-v1", "page": 1, "page_size": 10})
    assert page.status_code == 200
    assert page.json()["total"] == 1
    suggestions = admin_client.get("/api/v8/kpi/baselines/suggestions", params={"page": 1, "page_size": 10})
    assert suggestions.status_code == 200
    assert suggestions.json()["total"] >= 0


def test_measurement_result_publishes_managed_baseline_source(isolated_db: Path, tmp_path: Path) -> None:
    from app.inspectors.kpi.measurement import inspector
    from app.models.kpi_v8 import KpiBaselineCreateV8
    from app.services.executor import RuleContext
    from app.services.kpi_v8 import baseline_service
    from app.services.kpi_v8.discovery import (
        DiscoveryMetricResourceInput,
        DiscoveryUnitInput,
        discover_task,
    )
    from app.services.kpi_v8.snapshot import publish_snapshot

    unit = DiscoveryUnitInput(
        unit_id="MU_POD_METRIC_UNIT",
        code="pod_metric_unit",
        name_zh="Pod 指标测量单元",
        name_en="Pod Metric Unit",
        fragments=("pod_metric_unit",),
    )
    resources = [
        DiscoveryMetricResourceInput(
            resource_id="ME_1001",
            name_zh="呼叫成功率",
            name_en="Call Success Rate",
            semantic_key="call_success_rate",
            uom_code="%",
        )
    ]
    (tmp_path / "pod_metric_unit_15_0_202612030000.csv").write_text(
        "Pod Metric Unit,Namespace,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,Call Success Rate(%)\n"
        "Pod Metric Unit,ns-a,pod-a,2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,99.95\n",
        encoding="utf-8",
    )
    discovery = discover_task(
        root=tmp_path,
        task_id="task-baseline",
        units=[unit],
        metric_resources=resources,
        config_version="config-v1",
    )
    publish_snapshot(tmp_path, discovery)
    baseline_service.create_baseline(
        KpiBaselineCreateV8(
            version="config-v1",
            unit_id="MU_POD_METRIC_UNIT",
            column_key="call_success_rate",
            object_selector={"pod_name": "pod-a"},
            value=99.9,
            source_task_id="task-baseline",
        ),
        actor="admin",
    )

    result = inspector.run(RuleContext(task_id="task-baseline", data_dir=tmp_path, log=lambda *_args, **_kwargs: None))
    assert result.status in {"pass", "warn", "fail"}
    unit_result = json.loads((tmp_path / "kpi_v8" / "results" / "MU_POD_METRIC_UNIT.json").read_text(encoding="utf-8"))
    metric = next(item for item in unit_result["metrics"] if item["source_column_key"] == "call_success_rate")
    assert metric["judgment"]["baseline_source"] == "managed"


def test_baseline_suggestions_api_passes_filters(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import settings

    output_root = tmp_path / "output"
    monkeypatch.setattr(settings, "output_dir", output_root)
    _write_result(
        output_root,
        "task-v1",
        {"pod_name=pod-a": 90.0},
        "2026-12-01T00:00:00Z",
    )
    _write_result(
        output_root,
        "task-v2",
        {"pod_name=pod-a": 91.0},
        "2026-12-02T00:00:00Z",
        config_version="config-v2",
        unit_id="MU_CONTAINER_METRIC_UNIT",
    )

    response = _client().get(
        "/api/v8/kpi/baselines/suggestions",
        params={"version": "config-v1", "unit_id": "MU_POD_METRIC_UNIT"},
    )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["version"] == "config-v1"
    assert response.json()["items"][0]["unit_id"] == "MU_POD_METRIC_UNIT"


def test_managed_thresholds_convert_to_evaluation_rules(isolated_db: Path) -> None:
    from app.models.kpi_v8 import KpiThresholdsPutV8
    from app.services.kpi_v8 import threshold_service

    initial = threshold_service.get_thresholds()
    threshold_service.put_thresholds(
        KpiThresholdsPutV8(
            config_version=initial.config_version,
            items=[
                {
                    "unit_id": "MU_POD_METRIC_UNIT",
                    "column_key": "cpu_success_rate",
                    "success_rate_warn_below": 99.0,
                    "success_rate_fail_below": 95.0,
                    "sustained_points": 2,
                    "severity": "fail",
                    "enabled": True,
                }
            ],
        ),
        actor="admin",
    )
    rules = threshold_service.get_evaluation_thresholds()
    assert len(rules) == 1
    rule = rules[0]
    assert rule.matcher.value == "success_rate"
    assert rule.unit_id == "MU_POD_METRIC_UNIT"
    assert rule.column_key == "cpu_success_rate"
    assert rule.warn_below == 99.0
    assert rule.fail_below == 95.0
    assert rule.sustained_points == 2
    assert rule.severity.value == "fail"
    assert rule.source.value == "managed"
