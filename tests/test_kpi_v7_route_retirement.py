"""KPI 旧契约退役测试：冻结迁移与退役清单，并校验运行路由。"""

import importlib.util
from pathlib import Path
from typing import Any

import yaml

from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
OPENAPI_PATH = REPO_ROOT / "docs/api/openapi.yaml"

RETIRED_OPERATIONS: set[str] = {
    # 旧 v2 KPI 详情/趋势：5 operations
    "getMeasurementVersionCandidatesV2",
    "getMeasurementVersionCompareV2",
    "getMeasurementHistoryTrendV2",
    "getMeasurementMetricDetailV2",
    "getKpiDailyHealthMetricV2",
    # 旧 v5 测量与维护配置：17 operations
    "importKpiMeasurementUnitsV5",
    "listKpiMeasurementUnitsV5",
    "setKpiMeasurementUnitEnabledV5",
    "listKpiMeasurementBindingsV5",
    "batchConfirmKpiMeasurementBindingsV5",
    "setKpiMeasurementBindingStatusV5",
    "listKpiMeasurementResourcesV5",
    "listKpiMetricMaintenanceConfigsV5",
    "getKpiMetricMaintenanceConfigV5",
    "updateKpiMetricMaintenanceConfigV5",
    "listKpiMetricMaintenanceAuditsV5",
    "registerKpiMeasurementMetricV5",
    "updateKpiMeasurementResourceV5",
    "listKpiMeasurementDerivedV5",
    "getKpiMeasurementDerivedV5",
    "updateKpiMeasurementDerivedV5",
    "createKpiMeasurementDerivedV5",
    # 旧 v6 中已由 v7 替代或随迁移废弃的操作：16 operations
    "listKpiTeamFocusV6",
    "patchKpiTeamFocusV6",
    "listKpiMeasurementUnitsV6",
    "getKpiMeasurementUnitV6",
    "setKpiMeasurementInspectionEnabledV6",
    "listKpiMeasurementBindingsV6",
    "correctKpiMeasurementBindingV6",
    "listKpiLegacyRecoveryAuditsV6",
    "retryKpiLegacyRecoveryV6",
    "listKpiPendingAttributionsV6",
    "resolveKpiPendingAttributionV6",
    "getKpiMaintenanceOperationV6",
    "getKpiTaskSummaryV6",
    "listKpiTaskMetricsV6",
    "getKpiMetricEvidenceV6",
    "getKpiMetricTechnicalAnalysisV6",
}

MIGRATED_V6_OPERATIONS: set[str] = {
    "listKpiRuleNetworkAssignmentsV6",
    "batchUpdateKpiRuleNetworkAssignmentsV6",
    "listKpiRuleNetworkAssignmentAuditsV6",
    "updateKpiRuleNetworkAssignmentV6",
}

MIGRATED_V2_OPERATIONS: set[str] = {
    "listRuleNetworkAssignmentsV2",
    "batchUpdateRuleNetworkAssignmentsV2",
    "listRuleNetworkAssignmentAuditsV2",
    "updateRuleNetworkAssignmentV2",
}


def _load_openapi() -> dict[str, Any]:
    return yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))


def _operation_ids(document: dict[str, Any]) -> set[str]:
    methods = {"get", "post", "put", "delete", "patch"}
    return {
        operation["operationId"]
        for path in document["paths"].values()
        for method, operation in path.items()
        if method in methods and "operationId" in operation
    }


def test_retirement_manifest_counts_are_frozen() -> None:
    assert len(RETIRED_OPERATIONS) == 38
    assert len(MIGRATED_V6_OPERATIONS) == 4
    assert len(MIGRATED_V2_OPERATIONS) == 4
    assert RETIRED_OPERATIONS.isdisjoint(MIGRATED_V6_OPERATIONS)
    assert RETIRED_OPERATIONS.isdisjoint(MIGRATED_V2_OPERATIONS)


def test_openapi_retires_exact_old_kpi_operations_and_keeps_v2_migration() -> None:
    document = _load_openapi()
    current = _operation_ids(document)

    retired_present = RETIRED_OPERATIONS & current
    migrated_v6_present = MIGRATED_V6_OPERATIONS & current
    assert retired_present == set(), f"未退役旧 KPI operations: {sorted(retired_present)}"
    assert migrated_v6_present == set(), f"旧 v6 迁移操作未退役: {sorted(migrated_v6_present)}"
    assert MIGRATED_V2_OPERATIONS <= current

    assert not any(path.startswith("/api/v6/kpi") for path in document["paths"])
    assert sum(path.startswith("/api/v5/kpi") for path in document["paths"]) == 0
    assert (
        sum(
            path.startswith("/api/v2/tasks/{task_id}/rules/{rule_code}")
            and any(
                method in path_item and path_item[method].get("operationId") in RETIRED_OPERATIONS
                for method in ("get", "post", "put", "delete", "patch")
            )
            for path, path_item in document["paths"].items()
        )
        == 0
    )


def test_runtime_routes_retire_exact_old_kpi_operations() -> None:
    app = create_app()
    runtime = _operation_ids(app.openapi())
    current = runtime & (RETIRED_OPERATIONS | MIGRATED_V6_OPERATIONS | MIGRATED_V2_OPERATIONS)

    retired_present = RETIRED_OPERATIONS & current
    migrated_v6_present = MIGRATED_V6_OPERATIONS & current
    assert retired_present == set(), f"旧 KPI route 仍注册: {sorted(retired_present)}"
    assert migrated_v6_present == set(), f"旧 v6 迁移 route 仍注册: {sorted(migrated_v6_present)}"
    assert MIGRATED_V2_OPERATIONS <= runtime
    assert not any(path.startswith("/api/v6/kpi") for path in app.openapi()["paths"])
    assert not any(path.startswith("/api/v5/kpi") for path in app.openapi()["paths"])


def test_kpi_v6_route_module_is_removed() -> None:
    assert importlib.util.find_spec("app.api.kpi_v6") is None
