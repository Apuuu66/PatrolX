"""契约文件与 FastAPI 实现的一致性测试。

含版本入口治理守卫 G-01/G-02/G-03（contracts/api-surface-delta.md）；
G-04（生成客户端零漂移）由 CI 门禁以 git diff 校验，不在 pytest 内。
"""

import copy
import hashlib
import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter

from app.api import router as router_module
from app.contract.export import CONTRACT_PATH, diff_contracts, generate_openapi, validate_pending_manifest
from app.models.schemas import PackageKind, Product, TaskConflictCode, TaskCreateErrorCode
from app.services.inventory import parser as inventory_parser


@cache
def _load_contract() -> dict:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


def test_contract_is_valid_openapi() -> None:
    contract = _load_contract()
    assert contract["openapi"].startswith("3.")
    assert contract["info"]["title"] == "PatrolX API"
    assert "paths" in contract and contract["paths"]


def test_contract_matches_fastapi_impl() -> None:
    contract = _load_contract()
    generated = generate_openapi()
    issues = diff_contracts(generated, contract)
    assert issues == []


def test_core_schemas_present() -> None:
    schemas = _load_contract()["components"]["schemas"]
    for name in (
        "InspectionTask",
        "SystemInspection",
        "RuleResult",
        "Metric",
        "Finding",
        "Summary",
        "InspectorInfo",
        "DictsResponse",
    ):
        assert name in schemas, f"缺少 schema: {name}"


def _parameter_name(spec: dict, parameter: dict) -> str:
    if "$ref" in parameter:
        return spec["components"]["parameters"][parameter["$ref"].split("/")[-1]]["name"]
    return parameter.get("name")


_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "trace"})
_VERSION_PATH = re.compile(r"^/api/v(?P<version>\d+)/(?P<rest>.*)$")


def _iter_operations(contract: dict) -> list[tuple[str, str, dict]]:
    """遍历 路径 × 方法，产出 (路径, 方法, 操作对象)。"""
    operations: list[tuple[str, str, dict]] = []
    for path, item in contract.get("paths", {}).items():
        for method, operation in item.items():
            if method.lower() not in _HTTP_METHODS or not isinstance(operation, dict):
                continue
            operations.append((path, method.upper(), operation))
    return operations


def _version_bucket(path: str) -> tuple[int, str] | None:
    """把 /api/v{N}/... 拆成 (版本号, 去版本前缀路径)；非版本路径返回 None。"""
    match = _VERSION_PATH.match(path)
    if match is None:
        return None
    return int(match.group("version")), match.group("rest")


def _operation_id_violations(contract: dict) -> list[str]:
    """G-01：operationId 必须唯一且非空，返回带方法/路径的违规说明。"""
    violations: list[str] = []
    sites: dict[str, list[str]] = {}
    for path, method, operation in _iter_operations(contract):
        operation_id = operation.get("operationId")
        if not isinstance(operation_id, str) or not operation_id.strip():
            violations.append(f"{method} {path} 缺少 operationId")
            continue
        sites.setdefault(operation_id, []).append(f"{method} {path}")
    for operation_id, locations in sites.items():
        if len(locations) > 1:
            violations.append(f"operationId 重复：{operation_id} 出现在 {'、'.join(locations)}")
    return violations


def _contract_version_prefixes(contract: dict) -> dict[str, list[str]]:
    """契约中 /api/v{N} 前缀 → 该前缀下的操作；空列表即空壳前缀。"""
    prefixes: dict[str, list[str]] = {}
    for path, item in contract.get("paths", {}).items():
        bucket = _version_bucket(path)
        if bucket is None:
            continue
        prefix = f"/api/v{bucket[0]}"
        operations = prefixes.setdefault(prefix, [])
        for method, operation in item.items():
            if method.lower() in _HTTP_METHODS and isinstance(operation, dict):
                operations.append(f"{method.upper()} {path}")
    return prefixes


def _registered_version_prefixes() -> set[str]:
    """从 app.api.router 枚举 APIRouter 实例的版本前缀（含 ``router`` 与 ``*_router``）。"""
    prefixes: set[str] = set()
    for value in vars(router_module).values():
        if isinstance(value, APIRouter) and _VERSION_PATH.match(f"{value.prefix}/"):
            prefixes.add(value.prefix)
    return prefixes


def _version_prefix_violations(contract: dict, registered_prefixes: set[str]) -> list[str]:
    """G-02：契约与代码注册的版本前缀必须一致，且每个前缀至少一个真实操作。"""
    contract_prefixes = _contract_version_prefixes(contract)
    violations: list[str] = []
    for prefix in sorted(set(contract_prefixes) | set(registered_prefixes)):
        operations = contract_prefixes.get(prefix)
        if operations is None:
            violations.append(f"代码注册但契约无操作：{prefix} 是空版本前缀，契约中没有任何对应操作")
        elif not operations:
            violations.append(f"契约空版本前缀：{prefix} 下没有任何操作")
        elif prefix not in registered_prefixes:
            violations.append(f"契约出现但代码未注册：{prefix} 出现在契约，但 app.api.router 未注册该版本前缀")
    return violations


def _capability_violations(contract: dict) -> list[str]:
    """G-03：同一能力（方法 + 去版本前缀路径）的旧入口须废弃并注明替代路径。"""
    groups: dict[tuple[str, str], list[tuple[int, str, dict]]] = {}
    for path, method, operation in _iter_operations(contract):
        bucket = _version_bucket(path)
        if bucket is None:
            continue
        groups.setdefault((method, bucket[1]), []).append((bucket[0], path, operation))

    violations: list[str] = []
    for (method, _rest), entries in groups.items():
        entries.sort(key=lambda item: item[0])
        if len(entries) == 1:
            _version, path, operation = entries[0]
            description = str(operation.get("description") or "")
            if operation.get("deprecated") and "不适用" not in description:
                violations.append(f"{method} {path} 已废弃但未注明替代入口：无更新版本入口时需说明替代入口或不适用")
            continue

        _current_version, current_path, current_operation = entries[-1]
        if current_operation.get("deprecated"):
            violations.append(f"{method} {current_path} 是最高版本入口却标记 deprecated，同一能力只允许一个当前入口")
        for _version, path, operation in entries[:-1]:
            if not operation.get("deprecated"):
                violations.append(f"{method} {path} 为旧入口但未标记 deprecated: true（当前入口 {current_path}）")
                continue
            description = str(operation.get("description") or "")
            if current_path not in description:
                violations.append(f"{method} {path} 标记 deprecated 但描述未注明替代入口 {current_path}")
    return violations


def _synthetic_contract(operations: list[tuple[str, str, dict[str, object]]]) -> dict:
    """按 (path, method, operation) 构造最小契约，供守卫合成用例使用。"""
    paths: dict[str, dict[str, object]] = {}
    for path, method, operation in operations:
        paths.setdefault(path, {})[method.lower()] = operation
    return {"openapi": "3.1.0", "info": {"title": "synthetic", "version": "0"}, "paths": paths}


_CONTRACT_DOCUMENTATION_FIELDS = frozenset(
    {"description", "summary", "title", "examples", "example", "deprecated", "tags"}
)


def _strip_contract_documentation(value: Any) -> Any:
    """移除只影响文档展示、不承载字段语义的契约内容。"""
    if isinstance(value, dict):
        return {
            key: _strip_contract_documentation(item)
            for key, item in value.items()
            if key not in _CONTRACT_DOCUMENTATION_FIELDS
        }
    if isinstance(value, list):
        return [_strip_contract_documentation(item) for item in value]
    return value


def _contract_refs(value: Any) -> list[str]:
    """递归收集契约对象中的本地引用。"""
    refs: list[str] = []
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str):
            refs.append(ref)
        for item in value.values():
            refs.extend(_contract_refs(item))
    elif isinstance(value, list):
        for item in value:
            refs.extend(_contract_refs(item))
    return refs


def _resolve_contract_ref(contract: dict[str, Any], ref: str) -> dict[str, Any]:
    """解析本地 JSON Pointer 引用。"""
    current: Any = contract
    for part in ref.removeprefix("#/").split("/"):
        current = current[part.replace("~1", "/").replace("~0", "~")]
    assert isinstance(current, dict), ref
    return current


def _v5_kpi_semantic_surface(contract: dict[str, Any]) -> dict[str, Any]:
    """生成 v5 KPI 契约的语义表面，忽略可原地更新的文档字段。"""
    operations = _strip_contract_documentation(
        {path: item for path, item in contract["paths"].items() if path.startswith("/api/v5/kpi/")}
    )
    pending = _contract_refs(operations)
    seen: set[str] = set()
    components: dict[str, Any] = {}
    while pending:
        ref = pending.pop()
        if ref in seen or not ref.startswith("#/components/"):
            continue
        seen.add(ref)
        component = _strip_contract_documentation(_resolve_contract_ref(contract, ref))
        components[ref.removeprefix("#/")] = component
        pending.extend(_contract_refs(component))
    return {
        "operations": operations,
        "components": dict(sorted(components.items())),
    }


def _canonical_contract_json(value: Any) -> str:
    """返回规范化 JSON 的 SHA-256，供冻结契约语义使用。"""
    serialized = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def test_operation_ids_unique_and_non_empty() -> None:
    """G-01：operationId 必须唯一且非空，失败信息需指出重复项与涉及路径。"""
    duplicated = _synthetic_contract(
        [
            ("/api/v1/alpha", "GET", {"operationId": "getAlpha"}),
            ("/api/v2/alpha", "GET", {"operationId": "getAlpha"}),
        ]
    )
    violations = _operation_id_violations(duplicated)
    assert any("getAlpha" in item for item in violations), violations
    assert any("/api/v1/alpha" in item and "/api/v2/alpha" in item for item in violations), violations

    missing = _synthetic_contract([("/api/v1/beta", "POST", {})])
    violations = _operation_id_violations(missing)
    assert any("POST /api/v1/beta" in item for item in violations), violations

    assert _operation_id_violations(_load_contract()) == []


def test_no_empty_version_prefix() -> None:
    """G-02：代码注册的版本前缀与契约版本前缀必须一致，且每个前缀至少一个操作。"""
    contract = _synthetic_contract(
        [
            ("/api/v1/alpha", "GET", {"operationId": "getAlpha"}),
            ("/api/v2/alpha", "GET", {"operationId": "getAlphaV2"}),
        ]
    )
    hollow_router = _version_prefix_violations(contract, {"/api/v1", "/api/v2", "/api/v4"})
    assert any("/api/v4" in item and "空" in item for item in hollow_router), hollow_router

    orphan_contract = _version_prefix_violations(contract, {"/api/v1"})
    assert any("/api/v2" in item for item in orphan_contract), orphan_contract

    hollow_path = {
        "openapi": "3.1.0",
        "info": {"title": "synthetic", "version": "0"},
        "paths": {"/api/v4/alpha": {"parameters": []}},
    }
    hollow_path_violations = _version_prefix_violations(hollow_path, {"/api/v4"})
    assert any("/api/v4" in item and "空" in item for item in hollow_path_violations), hollow_path_violations

    assert _version_prefix_violations(_load_contract(), _registered_version_prefixes()) == []


def test_single_current_entry_per_capability() -> None:
    """G-03：同一能力的最高版本入口必须未废弃，其余入口须废弃并注明替代路径。"""
    stale = _synthetic_contract(
        [
            ("/api/v1/tasks", "POST", {"operationId": "createTaskV1", "description": "旧入口"}),
            (
                "/api/v2/tasks",
                "POST",
                {
                    "operationId": "createTaskV2",
                    "deprecated": True,
                    "description": "已被 /api/v3/tasks 取代",
                },
            ),
            ("/api/v3/tasks", "POST", {"operationId": "createTaskV3", "description": "当前入口"}),
        ]
    )
    violations = _capability_violations(stale)
    assert any("POST /api/v1/tasks" in item and "deprecated" in item for item in violations), violations
    assert len(violations) == 1, violations

    current_deprecated = _synthetic_contract(
        [
            (
                "/api/v1/tasks",
                "POST",
                {
                    "operationId": "createTaskV1",
                    "deprecated": True,
                    "description": "已被 /api/v2/tasks 取代",
                },
            ),
            ("/api/v2/tasks", "POST", {"operationId": "createTaskV2", "deprecated": True}),
        ]
    )
    violations = _capability_violations(current_deprecated)
    assert any("POST /api/v2/tasks" in item for item in violations), violations

    missing_replacement = _synthetic_contract(
        [
            ("/api/v1/tasks", "POST", {"operationId": "createTaskV1", "deprecated": True}),
            ("/api/v2/tasks", "POST", {"operationId": "createTaskV2", "description": "当前入口"}),
        ]
    )
    violations = _capability_violations(missing_replacement)
    assert any("/api/v1/tasks" in item and "/api/v2/tasks" in item for item in violations), violations

    no_successor = _synthetic_contract(
        [
            (
                "/api/v1/legacy",
                "GET",
                {"operationId": "getLegacy", "deprecated": True, "description": "无替代入口，不适用"},
            )
        ]
    )
    assert _capability_violations(no_successor) == []

    undocumented = _synthetic_contract(
        [("/api/v1/legacy", "GET", {"operationId": "getLegacy", "deprecated": True, "description": "旧接口"})]
    )
    assert any("/api/v1/legacy" in item for item in _capability_violations(undocumented))

    assert _capability_violations(_load_contract()) == []


def _is_nullable(prop: dict) -> bool:
    """判断属性 schema 是否允许 null（anyOf 含 null 分支）。"""
    return any(item.get("type") == "null" for item in prop.get("anyOf", []))


def _non_null_branch(prop: dict) -> dict:
    """取 anyOf 中的非 null 分支；无 anyOf 时返回原 schema。"""
    branches = prop.get("anyOf")
    if branches is None:
        return prop
    return next(item for item in branches if item.get("type") != "null")


def _schema_enum(prop: dict, schemas: dict) -> list[str]:
    """读取属性枚举；属性通过 $ref 引用枚举 schema 时继续解析。"""
    if "$ref" in prop:
        prop = schemas[prop["$ref"].split("/")[-1]]
    if "enum" in prop:
        return list(prop["enum"])
    return []


def test_inventory_execution_time_contract_delta() -> None:
    """FR-004/FR-010：观测与版本历史暴露时间来源，任务证据暴露文件级执行时间。"""
    assert inventory_parser.PARSER_VERSION == "5"
    assert inventory_parser.SCHEMA_VERSION == 3

    schemas = _load_contract()["components"]["schemas"]
    time_sources = {"lst_me", "task"}
    reasons = {"header_time_missing", "header_time_invalid", "time_in_future"}

    observation = schemas["InventoryObservation"]
    observation_props = observation["properties"]
    assert "time_source" in observation.get("required", [])
    assert set(_schema_enum(observation_props["time_source"], schemas)) == time_sources
    assert _is_nullable(observation_props["time_source_reason"])
    assert set(_schema_enum(_non_null_branch(observation_props["time_source_reason"]), schemas)) == reasons
    assert "执行时间" in observation_props["observed_at"]["description"]

    version_point = schemas["InventoryVersionPoint"]
    assert "time_source" in version_point.get("required", [])
    assert set(_schema_enum(version_point["properties"]["time_source"], schemas)) == time_sources

    task_inventory = schemas["TaskInventory"]
    execution_time = task_inventory["properties"]["execution_time"]
    assert _is_nullable(execution_time)
    assert _non_null_branch(execution_time)["$ref"].endswith("/TaskInventoryExecutionTime")
    assert "execution_time" not in task_inventory.get("required", [])

    execution_schema = schemas["TaskInventoryExecutionTime"]
    assert set(execution_schema.get("required", [])) >= {"status", "source", "per_file"}
    assert set(execution_schema["properties"]["status"]["enum"]) == {"ok", "partial", "missing"}
    assert set(_schema_enum(execution_schema["properties"]["source"], schemas)) == time_sources
    assert execution_schema["properties"]["per_file"]["items"]["$ref"].endswith("/TaskInventoryExecutionTimeEntry")

    entry_schema = schemas["TaskInventoryExecutionTimeEntry"]
    assert set(entry_schema.get("required", [])) >= {"source_file", "line", "status"}
    assert set(entry_schema["properties"]["status"]["enum"]) == {"ok", "missing", "invalid", "time_in_future"}
    assert _is_nullable(entry_schema["properties"]["reason"])
    assert set(_schema_enum(_non_null_branch(entry_schema["properties"]["reason"]), schemas)) == reasons

    device_props = schemas["InventoryDevice"]["properties"]
    for name in ("current_version_observed_at", "first_seen_at", "last_seen_at"):
        assert "执行时间" in device_props[name]["description"], name
    assert "执行时间" in schemas["InventoryQualityIssue"]["properties"]["detected_at"]["description"]


def test_task_run_fields_nullable_in_contract() -> None:
    """FR-008/FR-009：last_run_at 与 duration_ms 可空，duration_ms >= 0，均非必填。"""
    schemas = _load_contract()["components"]["schemas"]
    for name in ("InspectionTask", "TaskSummary"):
        schema = schemas[name]
        properties = schema["properties"]
        last_run_at = properties["last_run_at"]
        assert _is_nullable(last_run_at), f"{name}.last_run_at 必须可空"
        branch = _non_null_branch(last_run_at)
        assert branch.get("type") == "string" and branch.get("format") == "date-time", name

        duration_ms = properties["duration_ms"]
        assert _is_nullable(duration_ms), f"{name}.duration_ms 必须可空"
        branch = _non_null_branch(duration_ms)
        assert branch.get("type") == "integer" and branch.get("minimum") == 0, name

        required = schema.get("required", [])
        assert "last_run_at" not in required, name
        assert "duration_ms" not in required, name


def test_task_summary_exposes_optional_rule_network_element_type() -> None:
    """日志补充包的规则适用网元类型必须随任务列表摘要返回。"""
    schemas = _load_contract()["components"]["schemas"]
    schema = schemas["TaskSummary"]
    rule_type = schema["properties"]["rule_network_element_type"]

    assert _is_nullable(rule_type)
    assert _non_null_branch(rule_type).get("type") == "string"
    assert "rule_network_element_type" not in schema.get("required", [])


def test_scene_cleaned_returns_410_in_contract() -> None:
    """FR-011：报告、日志、重跑、重建在现场清理后返回 410 并说明留存语义。"""
    paths = _load_contract()["paths"]
    for path, method in (
        ("/api/v2/tasks/{task_id}/report", "get"),
        ("/api/v2/tasks/{task_id}/logs", "get"),
        ("/api/v2/tasks/{task_id}/rerun", "post"),
        ("/api/v2/tasks/{task_id}/rebuild", "post"),
    ):
        responses = paths[path][method]["responses"]
        assert "410" in responses, f"{method.upper()} {path} 缺少 410 响应"
        description = responses["410"]["description"]
        assert "留存策略" in description, f"{method.upper()} {path} 的 410 描述未说明留存语义"


def test_device_id_update_documents_device_not_found() -> None:
    """FR-013：手动指定设备 ID 必须已存在于设备台账，否则 400 device_not_found。"""
    responses = _load_contract()["paths"]["/api/v2/tasks/{task_id}/device-id"]["patch"]["responses"]
    assert "400" in responses, "PATCH /api/v2/tasks/{task_id}/device-id 缺少 400 响应"
    assert "device_not_found" in responses["400"]["description"]


def test_task_create_v3_documents_checksum_conflict() -> None:
    """FR-008：同名任务数据包校验和不一致时返回 409 package_checksum_conflict。"""
    responses = _load_contract()["paths"]["/api/v3/tasks"]["post"]["responses"]
    assert "409" in responses, "POST /api/v3/tasks 缺少 409 响应"
    assert "package_checksum_conflict" in responses["409"]["description"]


def _client_enum_values(source: str, name: str) -> set[str]:
    """读取 openapi-typescript 生成客户端中的字符串枚举。"""
    match = re.search(rf"{re.escape(name)}:\s*((?:\"[^\"]+\"\s*\|\s*)*\"[^\"]+\");", source)
    assert match is not None, f"生成客户端缺少枚举 {name}"
    return set(re.findall(r'"([^"]+)"', match.group(1)))


def test_task_product_package_kind_contract_matches_schema_and_client() -> None:
    """FR-001/002/051：冻结 product、package kind 与稳定错误码的跨层契约。"""
    contract = _load_contract()
    schemas = contract["components"]["schemas"]
    expected_products = {"UMF", "CSP"}
    expected_create_errors = {
        "missing_province",
        "missing_operator",
        "missing_product",
        "invalid_product",
        "invalid_rule_network_element_type",
        "metadata_not_applicable",
    }
    expected_conflicts = {
        "package_checksum_conflict",
        "package_kind_conflict",
        "package_product_conflict",
        "package_rule_network_element_type_conflict",
    }

    assert set(_schema_enum({"$ref": "#/components/schemas/Product"}, schemas)) == expected_products
    assert {item.value for item in Product} == expected_products
    assert set(_schema_enum({"$ref": "#/components/schemas/PackageKind"}, schemas)) == {
        item.value for item in PackageKind
    }
    assert set(_schema_enum({"$ref": "#/components/schemas/TaskCreateErrorCode"}, schemas)) == expected_create_errors
    assert {item.value for item in TaskCreateErrorCode} == expected_create_errors
    assert set(_schema_enum({"$ref": "#/components/schemas/TaskConflictCode"}, schemas)) == expected_conflicts
    assert {item.value for item in TaskConflictCode} == expected_conflicts

    body = schemas["Body_createTaskV3"]
    product = body["properties"]["product"]
    assert _is_nullable(product)
    assert _non_null_branch(product).get("type") == "string"
    assert "trim().upper()" in product["description"]
    assert "inspection" in product["description"] and "log_supplement" in product["description"]
    assert "product" not in body.get("required", [])
    assert body["properties"]["package_kind"]["$ref"].endswith("/PackageKind")
    assert "package_kind" in body.get("required", [])

    responses = contract["paths"]["/api/v3/tasks"]["post"]["responses"]
    assert set(responses["400"]["x-error-codes"]) == expected_create_errors
    assert responses["400"]["content"]["application/json"]["schema"]["$ref"].endswith("/Error")
    assert set(responses["409"]["x-error-codes"]) == expected_conflicts
    assert responses["409"]["content"]["application/json"]["schema"]["$ref"].endswith("/Error")
    assert "checksum → package_kind → product → rule_network_element_type" in responses["409"]["description"]

    client_path = Path(__file__).resolve().parents[1] / "web" / "src" / "api" / "client.ts"
    client = client_path.read_text(encoding="utf-8")
    assert _client_enum_values(client, "Product") == expected_products
    assert _client_enum_values(client, "TaskCreateErrorCode") == expected_create_errors
    assert _client_enum_values(client, "TaskConflictCode") == expected_conflicts
    assert re.search(r"product\?: string \| null;", client)


def test_v5_kpi_contract_semantics_are_frozen() -> None:
    """FR-034：v5 KPI 请求/响应字段语义不得原地变化。"""
    semantic_surface = _v5_kpi_semantic_surface(_load_contract())

    assert _canonical_contract_json(semantic_surface) == (
        "04c99b623ebe1ef4f7d8b3b862ad67db196ed6f9bf4c55a79edd6951b173fdde"
    )
    assert set(semantic_surface["operations"]) == {
        "/api/v5/kpi/measurement-units/import",
        "/api/v5/kpi/measurement-units",
        "/api/v5/kpi/measurement-units/{resource_id}",
        "/api/v5/kpi/measurement-bindings",
        "/api/v5/kpi/measurement-bindings/batch-confirm",
        "/api/v5/kpi/measurement-bindings/{binding_id}",
        "/api/v5/kpi/measurement-resources",
        "/api/v5/kpi/metric-maintenance-configs",
        "/api/v5/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}",
        "/api/v5/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}/audits",
        "/api/v5/kpi/measurement-bindings/{binding_id}/register-metric",
        "/api/v5/kpi/measurement-resources/{resource_id}",
        "/api/v5/kpi/measurement-derived",
        "/api/v5/kpi/measurement-derived/{derived_id}",
    }


def test_v6_frontend_requests_use_generated_client_paths() -> None:
    """FR-034：v6 页面不得直连 URL，适配层路径必须来自生成契约。"""
    root = Path(__file__).resolve().parents[1] / "web" / "src"
    generated = (root / "api" / "client.ts").read_text(encoding="utf-8")
    adapter_path = root / "api" / "http.ts"
    adapter = adapter_path.read_text(encoding="utf-8")

    generated_v6_paths = set(re.findall(r'^    "(/api/v6/[^"]+)": \{', generated, re.MULTILINE))
    adapter_v6_paths = set(re.findall(r'"(/api/v6/[^"]+)"', adapter))
    assert generated_v6_paths
    assert adapter_v6_paths == generated_v6_paths
    assert 'import type { components, operations, paths } from "./client";' in adapter
    assert "satisfies Record<string, V6PathKey>" in adapter

    direct_violations: list[str] = []
    for path in sorted((root / "pages").rglob("*.ts*")) + sorted((root / "components").rglob("*.ts*")):
        source = path.read_text(encoding="utf-8")
        if "/api/v6" in source:
            direct_violations.append(str(path.relative_to(root)))
    assert direct_violations == []


def _empty_pending_manifest() -> dict[str, object]:
    return {"operation_ids": [], "component_schemas": [], "reason": "测试：无豁免", "cleared_by": "T019C"}


def _synthetic_v7_spec(
    *,
    response_schema: dict[str, Any] | None = None,
    security: list[dict[str, list[str]]] | None = None,
    extra_responses: dict[str, Any] | None = None,
    schemas: dict[str, Any] | None = None,
    operation_id: str = "listKpiSyntheticV7",
) -> dict[str, Any]:
    schema = response_schema or {
        "type": "object",
        "properties": {"value": {"type": "string"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    responses: dict[str, Any] = {
        "200": {"description": "OK", "content": {"application/json": {"schema": schema}}},
    }
    if extra_responses:
        responses.update(extra_responses)
    operation: dict[str, Any] = {"operationId": operation_id, "responses": responses}
    if security is not None:
        operation["security"] = security
    return {
        "openapi": "3.1.0",
        "info": {"title": "synthetic", "version": "1.0.0"},
        "paths": {"/api/v7/kpi/synthetic": {"get": operation}},
        "components": {
            "schemas": schemas or {},
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}},
        },
    }


def _response_schema(spec: dict[str, Any]) -> dict[str, Any]:
    return spec["paths"]["/api/v7/kpi/synthetic"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]


def test_contract_deep_diff_detects_response_schema_change() -> None:
    contract = _synthetic_v7_spec()
    generated = copy.deepcopy(contract)
    _response_schema(generated)["properties"]["value"]["type"] = "integer"

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest())


def test_contract_deep_diff_detects_nullable_change() -> None:
    contract = _synthetic_v7_spec(
        response_schema={
            "type": "object",
            "properties": {"value": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
            "required": ["value"],
            "additionalProperties": False,
        }
    )
    generated = copy.deepcopy(contract)
    _response_schema(generated)["properties"]["value"] = {"type": "string"}

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest())


def test_contract_deep_diff_detects_enum_change() -> None:
    contract = _synthetic_v7_spec(
        response_schema={
            "type": "object",
            "properties": {"value": {"type": "string", "enum": ["a", "b"]}},
            "required": ["value"],
            "additionalProperties": False,
        }
    )
    generated = copy.deepcopy(contract)
    _response_schema(generated)["properties"]["value"]["enum"] = ["a", "c"]

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest())


def test_contract_deep_diff_detects_ref_change() -> None:
    contract = _synthetic_v7_spec(
        response_schema={"$ref": "#/components/schemas/SyntheticAV7"},
        schemas={
            "SyntheticAV7": {
                "type": "object",
                "properties": {"a": {"type": "string"}},
                "required": ["a"],
                "additionalProperties": False,
            }
        },
    )
    generated = copy.deepcopy(contract)
    _response_schema(generated)["$ref"] = "#/components/schemas/SyntheticBV7"
    generated["components"]["schemas"]["SyntheticBV7"] = {
        "type": "object",
        "properties": {"b": {"type": "integer"}},
        "required": ["b"],
        "additionalProperties": False,
    }

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest())


def test_contract_deep_diff_detects_error_response_change() -> None:
    contract = _synthetic_v7_spec(
        extra_responses={
            "409": {"description": "冲突", "content": {"application/json": {"schema": {"type": "object"}}}},
        }
    )
    generated = copy.deepcopy(contract)
    del generated["paths"]["/api/v7/kpi/synthetic"]["get"]["responses"]["409"]

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest())


def test_contract_deep_diff_detects_security_change() -> None:
    contract = _synthetic_v7_spec(security=[{"bearerAuth": []}])
    generated = _synthetic_v7_spec(security=[])

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest())


def test_contract_deep_diff_detects_missing_operation() -> None:
    contract = _synthetic_v7_spec()
    generated = {
        "openapi": "3.1.0",
        "info": {"title": "synthetic", "version": "1.0.0"},
        "paths": {},
        "components": {"schemas": {}, "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
    }

    issues = diff_contracts(generated, contract, pending=_empty_pending_manifest())

    assert any("缺少运行时 operation" in issue for issue in issues)


def test_contract_deep_diff_allows_exact_pending_operation() -> None:
    contract = _synthetic_v7_spec()
    generated = {
        "openapi": "3.1.0",
        "info": {"title": "synthetic", "version": "1.0.0"},
        "paths": {},
        "components": {"schemas": {}, "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
    }
    pending = {
        "operation_ids": ["listKpiSyntheticV7"],
        "component_schemas": [],
        "reason": "测试：尚未挂载",
        "cleared_by": "T019C",
    }

    assert diff_contracts(generated, contract, pending=pending) == []


def test_contract_deep_diff_treats_multipart_binary_as_equivalent() -> None:
    contract = _synthetic_v7_spec(
        response_schema={
            "type": "object",
            "properties": {"file": {"type": "string", "format": "binary"}},
            "required": ["file"],
            "additionalProperties": False,
        }
    )
    generated = _synthetic_v7_spec(
        response_schema={
            "type": "object",
            "properties": {"file": {"type": "string", "contentMediaType": "application/octet-stream"}},
            "required": ["file"],
            "additionalProperties": False,
        }
    )

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest()) == []


def test_contract_deep_diff_normalizes_integral_floats_and_null_defaults() -> None:
    contract = _synthetic_v7_spec(
        response_schema={
            "type": "object",
            "properties": {
                "count": {"type": "integer", "minimum": 1, "default": None},
                "label": {"type": "string", "default": None},
            },
            "required": ["count"],
            "additionalProperties": False,
        }
    )
    generated = _synthetic_v7_spec(
        response_schema={
            "type": "object",
            "properties": {
                "count": {"type": "integer", "minimum": 1.0},
                "label": {"type": "string"},
            },
            "required": ["count"],
            "additionalProperties": False,
        }
    )

    assert diff_contracts(generated, contract, pending=_empty_pending_manifest()) == []


def test_pending_manifest_rejects_unknown_duplicate_wildcard_and_non_v7_entries() -> None:
    contract = _synthetic_v7_spec(
        schemas={
            "KpiMeasurementUnitV6": {"type": "object"},
            "KpiSyntheticV7": {"type": "object"},
        }
    )
    duplicate = {
        "operation_ids": ["listKpiSyntheticV7", "listKpiSyntheticV7"],
        "component_schemas": [],
        "reason": "测试",
        "cleared_by": "T019C",
    }
    wildcard = {
        "operation_ids": ["*"],
        "component_schemas": ["Kpi*"],
        "reason": "测试",
        "cleared_by": "T019C",
    }
    unknown = {
        "operation_ids": ["notARealV7Operation"],
        "component_schemas": ["DoesNotExistV7"],
        "reason": "测试",
        "cleared_by": "T019C",
    }
    non_v7 = {
        "operation_ids": [],
        "component_schemas": ["KpiMeasurementUnitV6"],
        "reason": "测试",
        "cleared_by": "T019C",
    }

    duplicate_issues = validate_pending_manifest(duplicate, contract)
    wildcard_issues = validate_pending_manifest(wildcard, contract)
    unknown_issues = validate_pending_manifest(unknown, contract)
    non_v7_issues = validate_pending_manifest(non_v7, contract)

    assert any("重复" in issue for issue in duplicate_issues)
    assert any("通配" in issue for issue in wildcard_issues)
    assert any("未知" in issue for issue in unknown_issues)
    assert any("越权" in issue for issue in non_v7_issues)


def test_pending_manifest_allows_empty_manifest() -> None:
    contract = _synthetic_v7_spec()

    assert validate_pending_manifest(_empty_pending_manifest(), contract) == []


def test_pending_manifest_rejects_stale_entries_when_runtime_already_exists() -> None:
    contract = _synthetic_v7_spec()
    pending = {
        "operation_ids": ["listKpiSyntheticV7"],
        "component_schemas": [],
        "reason": "测试",
        "cleared_by": "T019C",
    }

    issues = diff_contracts(copy.deepcopy(contract), contract, pending=pending)

    assert any("过期" in issue for issue in issues)
