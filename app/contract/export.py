"""python build.py contract：由 FastAPI 生成 OpenAPI，与 docs/api/openapi.yaml 双向校验/导出。

用法：
    python -m app.contract.export            # 校验模式：契约与实现完全一致则通过
    python -m app.contract.export --update   # 覆写 docs/api/openapi.yaml 为 FastAPI 生成结果
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

from app.main import create_app

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"


def generate_openapi() -> dict:
    return create_app().openapi()


def _dump_path(value: Any) -> str:
    if isinstance(value, str):
        return value.replace("~", "~0").replace("/", "~1")
    return str(value)


def _diff_value(expected: Any, actual: Any, path: str) -> list[str]:
    """按 JSON 深度比较契约与运行时，输出可定位的差异。"""
    if isinstance(expected, dict) and isinstance(actual, dict):
        issues: list[str] = []
        for key in sorted(set(expected) | set(actual), key=str):
            if key not in actual:
                issues.append(f"{path}/{_dump_path(key)}: 运行时缺少")
            elif key not in expected:
                issues.append(f"{path}/{_dump_path(key)}: 运行时多出")
            else:
                issues.extend(_diff_value(expected[key], actual[key], f"{path}/{_dump_path(key)}"))
        return issues
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return [f"{path}: 契约长度={len(expected)} 运行时长度={len(actual)}"]
        return [
            issue
            for index, (left, right) in enumerate(zip(expected, actual, strict=False))
            for issue in _diff_value(left, right, f"{path}/{index}")
        ]
    if expected == actual:
        return []
    return [f"{path}: 契约={expected!r} 运行时={actual!r}"]


def diff_contracts(generated: dict, contract: dict) -> list[str]:
    """比较完整 OpenAPI 对象；不保留任何命名空间豁免。"""
    return _diff_value(contract, generated, "")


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
