"""python build.py contract：由 FastAPI 生成 OpenAPI，与 docs/api/openapi.yaml 双向校验/导出。

用法：
    python -m app.contract.export            # 校验模式：结构与契约一致则通过
    python -m app.contract.export --update   # 覆写 docs/api/openapi.yaml 为 FastAPI 生成结果
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

from app.main import create_app

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"
PENDING_V7_PATH = Path(__file__).resolve().parents[2] / "tests" / "contract" / "pending_kpi_v7_runtime.json"
PENDING_V8_PATH = Path(__file__).resolve().parents[2] / "tests" / "contract" / "pending_kpi_v8_runtime.json"

_V7_PREFIX = "/api/v7/"
_V8_PREFIX = "/api/v8/"
_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "trace"})
_DOCUMENTATION_KEYS = frozenset({"description", "summary", "title", "examples", "example", "deprecated", "tags"})
_SCHEMA_MAPPING_KEYS = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})
_SCHEMA_SINGLE_KEYS = frozenset(
    {"items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames"}
)
_SCHEMA_LIST_KEYS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_PENDING_KEYS = {"operation_ids", "component_schemas", "reason", "cleared_by"}
_V7_SCHEMA_EXCEPTIONS = frozenset({"KpiResultViewV7Enum", "KpiUnitBundleRef"})


def generate_openapi() -> dict:
    return create_app().openapi()


def load_pending_manifest(path: Path | None = None) -> dict[str, Any]:
    """读取运行时豁免清单；默认读取 v7 清单，文件缺失时按空清单处理。"""
    pending_path = path or PENDING_V7_PATH
    if not pending_path.exists():
        return {"operation_ids": [], "component_schemas": [], "reason": "清单不存在", "cleared_by": "T019C"}
    payload = json.loads(pending_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("pending 清单必须是 JSON 对象")
    return payload


def empty_pending_manifest() -> dict[str, Any]:
    """返回结构合法的空豁免清单，供测试或已挂载完成后的全量比较使用。"""
    return {"operation_ids": [], "component_schemas": [], "reason": "无豁免", "cleared_by": "T019C"}


def _path_method_sets(spec: dict) -> dict[str, set[str]]:
    return {path: set(methods) for path, methods in spec.get("paths", {}).items()}


def _is_namespace_path(path: str, namespace: str) -> bool:
    prefix = _V7_PREFIX if namespace == "v7" else _V8_PREFIX
    return path.startswith(prefix)


def _is_v7_path(path: str) -> bool:
    return path.startswith(_V7_PREFIX)


def _namespace_operations(
    spec: dict[str, Any], namespace: str
) -> dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]]:
    """枚举指定命名空间路径下的 operation，键为 (大写方法, 路径)。"""
    operations: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    for path, path_item in spec.get("paths", {}).items():
        if not _is_namespace_path(path, namespace) or not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            if method.lower() in _HTTP_METHODS and isinstance(operation, dict):
                operations[(method.upper(), path)] = (path_item, operation)
    return operations


def _v7_operations(spec: dict[str, Any]) -> dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]]:
    """向后兼容封装：枚举 v7 命名空间 operation。"""
    return _namespace_operations(spec, "v7")


def _v7_operation_ids(spec: dict[str, Any]) -> set[str]:
    return {
        operation_id
        for _, operation in _v7_operations(spec).values()
        if isinstance(operation_id := operation.get("operationId"), str)
    }


def _is_namespace_component_schema(name: str, namespace: str) -> bool:
    """判断 component schema 是否属于指定命名空间。"""
    if namespace == "v7":
        return name.endswith("V7") or name in _V7_SCHEMA_EXCEPTIONS
    return name.endswith("V8")


def _contains_wildcard(value: str) -> bool:
    return "*" in value or "?" in value or "..." in value or value.endswith("/")


def validate_pending_manifest(pending: dict[str, Any], contract: dict[str, Any], *, namespace: str = "v7") -> list[str]:
    """校验指定命名空间 pending 清单的精确性；返回所有违规说明。"""
    issues: list[str] = []
    if namespace not in {"v7", "v8"}:
        issues.append(f"未知命名空间: {namespace}")
    if set(pending) != _PENDING_KEYS:
        issues.append(f"pending 清单字段必须精确为 {sorted(_PENDING_KEYS)}，实际为 {sorted(pending)}")
    operation_ids = pending.get("operation_ids")
    component_schemas = pending.get("component_schemas")
    if not isinstance(operation_ids, list) or not all(isinstance(item, str) for item in operation_ids):
        issues.append("pending operation_ids 必须是字符串数组")
        operation_ids = []
    if not isinstance(component_schemas, list) or not all(isinstance(item, str) for item in component_schemas):
        issues.append("pending component_schemas 必须是字符串数组")
        component_schemas = []

    if len(operation_ids) != len(set(operation_ids)):
        issues.append("pending operation_ids 存在重复项")
    if len(component_schemas) != len(set(component_schemas)):
        issues.append("pending component_schemas 存在重复项")

    known_operation_ids = {
        operation_id
        for _, operation in _namespace_operations(contract, namespace).values()
        if isinstance(operation_id := operation.get("operationId"), str)
    }
    known_schemas = set(contract.get("components", {}).get("schemas", {}))
    for operation_id in operation_ids:
        if _contains_wildcard(operation_id):
            issues.append(f"pending operation 禁止通配符或前缀: {operation_id}")
        elif operation_id not in known_operation_ids:
            issues.append(f"pending operation 未知或不属于 {namespace}: {operation_id}")
    for schema_name in component_schemas:
        if _contains_wildcard(schema_name):
            issues.append(f"pending component schema 禁止通配符或前缀: {schema_name}")
        elif schema_name not in known_schemas:
            issues.append(f"pending component schema 未知: {schema_name}")
        elif not _is_namespace_component_schema(schema_name, namespace):
            issues.append(f"pending component schema 越权（非 {namespace}）: {schema_name}")

    if not pending.get("reason"):
        issues.append("pending 清单必须说明 reason")
    if not isinstance(pending.get("cleared_by"), str) or not pending.get("cleared_by"):
        issues.append("pending 清单 cleared_by 必须为非空任务 ID")
    return issues


def _normalize_number(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _normalize_plain(value: Any) -> Any:
    """归一化非 schema 结构：只处理数字，不丢弃字段。"""
    if isinstance(value, dict):
        return {key: _normalize_plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_plain(item) for item in value]
    return _normalize_number(value)


def _resolve_ref(spec: dict[str, Any], ref: str) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    node: Any = spec
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def _normalize_schema(
    schema: Any,
    spec: dict[str, Any],
    *,
    resolve_refs: bool = True,
    seen: frozenset[str] = frozenset(),
) -> Any:
    if not isinstance(schema, dict):
        return _normalize_plain(schema)
    ref = schema.get("$ref")
    if isinstance(ref, str):
        if not resolve_refs:
            return {"$ref": ref}
        if ref in seen:
            return {"$ref": ref}
        target = _resolve_ref(spec, ref)
        if target is None:
            return {"$ref": ref}
        return _normalize_schema(target, spec, resolve_refs=True, seen=seen | {ref})

    normalized: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _DOCUMENTATION_KEYS:
            continue
        if key == "default" and value is None:
            continue
        if key in _SCHEMA_MAPPING_KEYS and isinstance(value, dict):
            normalized[key] = {
                name: _normalize_schema(item, spec, resolve_refs=resolve_refs, seen=seen)
                for name, item in value.items()
            }
        elif key in _SCHEMA_SINGLE_KEYS:
            if isinstance(value, (dict, list)):
                normalized[key] = _normalize_schema(value, spec, resolve_refs=resolve_refs, seen=seen)
            else:
                normalized[key] = _normalize_plain(value)
        elif key in _SCHEMA_LIST_KEYS and isinstance(value, list):
            normalized[key] = [
                _normalize_schema(item, spec, resolve_refs=resolve_refs, seen=seen)
                if isinstance(item, dict)
                else _normalize_plain(item)
                for item in value
            ]
        else:
            normalized[key] = _normalize_plain(value)

    if normalized.get("contentMediaType") == "application/octet-stream":
        normalized.pop("contentMediaType")
        normalized.setdefault("format", "binary")
    return normalized


def _normalize_content(content: Any, spec: dict[str, Any]) -> Any:
    if not isinstance(content, dict):
        return _normalize_plain(content)
    normalized: dict[str, Any] = {}
    for media_type, media in content.items():
        if not isinstance(media, dict):
            normalized[media_type] = _normalize_plain(media)
            continue
        item = {key: _normalize_plain(value) for key, value in media.items() if key not in _DOCUMENTATION_KEYS}
        if "schema" in item:
            item["schema"] = _normalize_schema(item["schema"], spec)
        normalized[media_type] = item
    return normalized


def _normalize_parameter(parameter: Any, spec: dict[str, Any]) -> Any:
    if not isinstance(parameter, dict):
        return _normalize_plain(parameter)
    if isinstance(parameter.get("$ref"), str):
        target = _resolve_ref(spec, parameter["$ref"])
        if target is not None:
            parameter = target
    normalized = {key: _normalize_plain(value) for key, value in parameter.items() if key not in _DOCUMENTATION_KEYS}
    if "schema" in normalized:
        normalized["schema"] = _normalize_schema(normalized["schema"], spec)
    if "content" in normalized:
        normalized["content"] = _normalize_content(normalized["content"], spec)
    return normalized


def _normalize_header(header: Any, spec: dict[str, Any]) -> Any:
    if not isinstance(header, dict):
        return _normalize_plain(header)
    if isinstance(header.get("$ref"), str):
        target = _resolve_ref(spec, header["$ref"])
        if target is not None:
            header = target
    normalized = {key: _normalize_plain(value) for key, value in header.items() if key not in _DOCUMENTATION_KEYS}
    if "schema" in normalized:
        normalized["schema"] = _normalize_schema(normalized["schema"], spec)
    if "content" in normalized:
        normalized["content"] = _normalize_content(normalized["content"], spec)
    return normalized


def _normalize_request_body(request_body: Any, spec: dict[str, Any]) -> Any:
    if not isinstance(request_body, dict):
        return _normalize_plain(request_body)
    if isinstance(request_body.get("$ref"), str):
        target = _resolve_ref(spec, request_body["$ref"])
        if target is not None:
            request_body = target
    normalized = {key: _normalize_plain(value) for key, value in request_body.items() if key not in _DOCUMENTATION_KEYS}
    if "content" in normalized:
        normalized["content"] = _normalize_content(normalized["content"], spec)
    return normalized


def _normalize_response(response: Any, spec: dict[str, Any]) -> Any:
    if not isinstance(response, dict):
        return _normalize_plain(response)
    if isinstance(response.get("$ref"), str):
        target = _resolve_ref(spec, response["$ref"])
        if target is not None:
            response = target
    normalized = {key: _normalize_plain(value) for key, value in response.items() if key not in _DOCUMENTATION_KEYS}
    if "headers" in normalized and isinstance(normalized["headers"], dict):
        normalized["headers"] = {
            name: _normalize_header(header, spec) for name, header in normalized["headers"].items()
        }
    if "content" in normalized:
        normalized["content"] = _normalize_content(normalized["content"], spec)
    return normalized


def _merged_parameters(
    path_item: dict[str, Any], operation: dict[str, Any], spec: dict[str, Any]
) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for parameter in [*path_item.get("parameters", []), *operation.get("parameters", [])]:
        normalized = _normalize_parameter(parameter, spec)
        if isinstance(normalized, dict):
            merged[(str(normalized.get("in")), str(normalized.get("name")))] = normalized
    return [merged[key] for key in sorted(merged)]


def _normalize_operation(
    operation: dict[str, Any],
    path_item: dict[str, Any],
    spec: dict[str, Any],
) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, value in operation.items():
        if key in _DOCUMENTATION_KEYS:
            continue
        if key == "parameters":
            normalized[key] = _merged_parameters(path_item, operation, spec)
        elif key == "requestBody":
            normalized[key] = _normalize_request_body(value, spec)
        elif key == "responses" and isinstance(value, dict):
            normalized[key] = {status: _normalize_response(response, spec) for status, response in value.items()}
        else:
            normalized[key] = _normalize_plain(value)
    if "parameters" not in normalized:
        normalized["parameters"] = _merged_parameters(path_item, operation, spec)
    return normalized


def _collect_refs(value: Any) -> set[str]:
    refs: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str):
                refs.add(ref)
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(value)
    return refs


def _component_closure(spec: dict[str, Any], roots: list[Any]) -> set[str]:
    """从给定 operation/parameter 根节点出发，收集完整 component schema 引用闭包。"""
    queue = list(_collect_refs(roots))
    seen_refs: set[str] = set()
    schema_names: set[str] = set()
    while queue:
        ref = queue.pop()
        if ref in seen_refs:
            continue
        seen_refs.add(ref)
        target = _resolve_ref(spec, ref)
        if target is None:
            continue
        parts = ref[2:].split("/")
        if len(parts) == 3 and parts[0] == "components" and parts[1] == "schemas":
            schema_names.add(parts[2])
        queue.extend(_collect_refs(target) - seen_refs)
    return schema_names


def _security_scheme_names(operation: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for requirement in operation.get("security", []) or []:
        if isinstance(requirement, dict):
            names.update(str(name) for name in requirement)
    return names


def _diff_summary(expected: Any, actual: Any, *, limit: int = 3) -> str:
    diffs: list[str] = []

    def walk(left: Any, right: Any, path: str) -> None:
        if len(diffs) >= limit:
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right)):
                if len(diffs) >= limit:
                    return
                child = f"{path}/{key}"
                if key not in right:
                    diffs.append(f"{child}: 运行时缺少")
                elif key not in left:
                    diffs.append(f"{child}: 运行时多出")
                else:
                    walk(left[key], right[key], child)
            return
        if isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                diffs.append(f"{path}: 契约长度={len(left)} 运行时长度={len(right)}")
                return
            for index, (left_item, right_item) in enumerate(zip(left, right, strict=False)):
                walk(left_item, right_item, f"{path}/{index}")
            return
        if left != right:
            diffs.append(f"{path or '<root>'}: 契约={left!r} 运行时={right!r}")

    walk(expected, actual, "")
    return "; ".join(diffs)


def _diff_namespace(
    generated: dict[str, Any],
    contract: dict[str, Any],
    pending: dict[str, Any],
    *,
    namespace: str = "v7",
) -> list[str]:
    issues = validate_pending_manifest(pending, contract, namespace=namespace)
    pending_operation_ids = set(pending.get("operation_ids", []))
    pending_schema_names = set(pending.get("component_schemas", []))
    consumed_operation_ids: set[str] = set()
    consumed_schema_names: set[str] = set()

    generated_operations = _namespace_operations(generated, namespace)
    contract_operations = _namespace_operations(contract, namespace)

    for (method, path), (path_item, operation) in sorted(contract_operations.items()):
        operation_id = operation.get("operationId")
        generated_operation = generated_operations.get((method, path))
        if generated_operation is None:
            if operation_id in pending_operation_ids:
                consumed_operation_ids.add(str(operation_id))
            else:
                issues.append(f"{namespace} 缺少运行时 operation: {method} {path} ({operation_id})")
            continue

        if operation_id in pending_operation_ids:
            issues.append(f"pending operation 已过期（运行时已存在）: {operation_id}")
        generated_path_item, generated_op = generated_operation
        if generated_op.get("operationId") != operation_id:
            issues.append(f"{method} {path}: operationId FastAPI={generated_op.get('operationId')} 契约={operation_id}")
            continue
        expected = _normalize_operation(operation, path_item, contract)
        actual = _normalize_operation(generated_op, generated_path_item, generated)
        if expected != actual:
            issues.append(f"{method} {path}: v7 operation 深度契约不一致: {_diff_summary(expected, actual)}")

    for (method, path), (_, operation) in sorted(generated_operations.items()):
        if (method, path) not in contract_operations:
            issues.append(f"运行时多出 {namespace} operation: {method} {path} ({operation.get('operationId')})")

    common_keys = sorted(set(generated_operations) & set(contract_operations))
    closure_roots: list[Any] = []
    security_scheme_names: set[str] = set()
    for key in common_keys:
        contract_path_item, contract_operation = contract_operations[key]
        generated_path_item, generated_operation = generated_operations[key]
        closure_roots.extend([contract_path_item, contract_operation])
        security_scheme_names.update(_security_scheme_names(contract_operation))
        security_scheme_names.update(_security_scheme_names(generated_operation))

    static_closure = _component_closure(contract, closure_roots)
    generated_schemas = generated.get("components", {}).get("schemas", {})
    contract_schemas = contract.get("components", {}).get("schemas", {})
    for schema_name in sorted(static_closure):
        generated_schema = generated_schemas.get(schema_name)
        if generated_schema is None:
            issues.append(f"{namespace} 运行时缺少 component schema: {schema_name}")
            continue
        if schema_name in pending_schema_names:
            issues.append(f"pending component schema 已过期（运行时已存在）: {schema_name}")
        expected_schema = _normalize_schema(contract_schemas.get(schema_name), contract, resolve_refs=False)
        actual_schema = _normalize_schema(generated_schema, generated, resolve_refs=False)
        if expected_schema != actual_schema:
            issues.append(
                f"component schema {schema_name}: 深度契约不一致: {_diff_summary(expected_schema, actual_schema)}"
            )

    for schema_name in sorted(pending_schema_names - set(static_closure)):
        if schema_name in generated_schemas:
            issues.append(f"pending component schema 已过期（运行时已存在）: {schema_name}")
        else:
            consumed_schema_names.add(schema_name)

    generated_security_schemes = generated.get("components", {}).get("securitySchemes", {})
    contract_security_schemes = contract.get("components", {}).get("securitySchemes", {})
    for scheme_name in sorted(security_scheme_names):
        generated_scheme = generated_security_schemes.get(scheme_name)
        contract_scheme = contract_security_schemes.get(scheme_name)
        if generated_scheme is None:
            issues.append(f"{namespace} 运行时缺少 security scheme: {scheme_name}")
            continue
        if contract_scheme is None:
            issues.append(f"{namespace} 运行时多出 security scheme: {scheme_name}")
            continue
        if _normalize_plain(contract_scheme) != _normalize_plain(generated_scheme):
            issues.append(f"security scheme {scheme_name}: 深度契约不一致")

    for operation_id in sorted(pending_operation_ids - consumed_operation_ids):
        if operation_id not in {operation.get("operationId") for _, operation in generated_operations.values()}:
            issues.append(f"pending operation 未消费: {operation_id}")
    for schema_name in sorted(pending_schema_names - consumed_schema_names):
        if schema_name not in generated_schemas and schema_name not in static_closure:
            issues.append(f"pending component schema 未消费: {schema_name}")

    return issues


def _diff_v7(generated: dict[str, Any], contract: dict[str, Any], pending: dict[str, Any]) -> list[str]:
    """向后兼容封装：执行 v7 命名空间深度比较。"""
    return _diff_namespace(generated, contract, pending, namespace="v7")


def diff_contracts(
    generated: dict,
    contract: dict,
    *,
    pending: dict[str, Any] | dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    issues: list[str] = []
    if pending is None:
        pending_manifests: dict[str, dict[str, Any]] = {
            "v7": load_pending_manifest(),
            "v8": load_pending_manifest(PENDING_V8_PATH),
        }
    elif (
        isinstance(pending, dict)
        and pending.keys() <= {"v7", "v8"}
        and all(isinstance(value, dict) for value in pending.values())
    ):
        # 显式传入按命名空间组织的清单。
        pending_manifests = pending  # type: ignore[assignment]
    else:
        # 兼容既有调用：单个清单只作用于 v7，避免老测试被未来命名空间影响。
        pending_manifests = {"v7": pending}

    gen_paths = _path_method_sets(generated)
    con_paths = _path_method_sets(contract)
    for path in sorted(set(gen_paths) | set(con_paths)):
        if _is_v7_path(path) or _is_namespace_path(path, "v8"):
            continue
        gm, cm = gen_paths.get(path, set()), con_paths.get(path, set())
        if gm != cm:
            issues.append(f"path {path}: FastAPI={sorted(gm)} 契约={sorted(cm)}")
    for path in sorted(gen_paths):
        if _is_v7_path(path) or _is_namespace_path(path, "v8"):
            continue
        for method in gen_paths[path]:
            gen_op = generated["paths"][path][method]
            con_op = contract["paths"][path].get(method)
            if con_op and gen_op.get("operationId") != con_op.get("operationId"):
                issues.append(
                    f"{method.upper()} {path}: operationId "
                    f"FastAPI={gen_op.get('operationId')} 契约={con_op.get('operationId')}"
                )
    for namespace in ("v7", "v8"):
        pending_manifest = pending_manifests.get(namespace)
        if pending_manifest is not None:
            issues.extend(_diff_namespace(generated, contract, pending_manifest, namespace=namespace))
    return issues


def main() -> int:
    generated = generate_openapi()
    update = "--update" in sys.argv
    if not CONTRACT_PATH.exists() or update:
        CONTRACT_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONTRACT_PATH.write_text(yaml.safe_dump(generated, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"已导出契约: {CONTRACT_PATH}")
        return 0

    contract = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
    issues = diff_contracts(generated, contract)
    if issues:
        print("契约与实现不一致：")
        for issue in issues:
            print(f"  - {issue}")
        print("提示：先更新 docs/api/openapi.yaml（契约审查），或执行 --update 以实现为准覆写。")
        return 1
    print("契约与实现一致: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
