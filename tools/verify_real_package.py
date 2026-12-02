"""真实包 KPI v8 隔离验收 CLI。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.core import run_lock
from app.services.kpi_v8.harness import HarnessError, run_real_package


def build_parser() -> argparse.ArgumentParser:
    """构建 CLI 参数。"""
    parser = argparse.ArgumentParser(description="在仓库外隔离运行真实包并导出 KPI v8 验收摘要")
    parser.add_argument("--package", required=True, type=Path, help="真实包路径")
    parser.add_argument("--runtime-root", required=True, type=Path, help="仓库外隔离运行根目录")
    parser.add_argument("--product", default="UMF", help="产品形态，默认 UMF")
    parser.add_argument("--golden", type=Path, default=None, help="黄金期望 JSON 路径")
    return parser


def main(argv: list[str] | None = None) -> int:
    """运行验收工具；返回 0 表示通过，1 表示验收失败。"""
    args = build_parser().parse_args(argv)
    try:
        result = run_real_package(
            args.package,
            args.runtime_root,
            product=args.product,
            golden=args.golden,
        )
    except (HarnessError, run_lock.RunLockBusyError, run_lock.RunLockError) as exc:
        print(f"真实包验收失败: {exc}", file=sys.stderr)
        return 1

    counts = result.summary["counts"]
    print(f"摘要: {result.summary_path}")
    print(
        "摘要结果: "
        f"units={counts['units_total']} "
        f"metrics={counts['metrics_total']} "
        f"objects={counts['objects_total']} "
        f"needs_attention={counts['needs_attention_total']} "
        f"duration_ms={result.duration_ms}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
