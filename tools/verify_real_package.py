"""046 KPI 真实包隔离验收 CLI。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.core import run_lock
from app.services.kpi.verification import KpiVerificationError, run_real_package


def build_parser() -> argparse.ArgumentParser:
    """构建 CLI 参数。"""
    parser = argparse.ArgumentParser(description="在仓库外隔离运行真实包并导出 KPI 046 验收摘要")
    parser.add_argument("--package", required=True, type=Path, help="真实包路径")
    parser.add_argument("--runtime-root", required=True, type=Path, help="仓库外隔离运行根目录")
    parser.add_argument("--network-element-type", default="UMF", help="任务网元类型，默认 UMF")
    parser.add_argument("--golden", type=Path, default=None, help="黄金期望 JSON 路径")
    return parser


def main(argv: list[str] | None = None) -> int:
    """运行验收工具；返回 0 表示通过，1 表示验收失败。"""
    args = build_parser().parse_args(argv)
    try:
        result = run_real_package(
            args.package,
            args.runtime_root,
            product=args.network_element_type,
            golden=args.golden,
        )
    except (KpiVerificationError, run_lock.RunLockBusyError, run_lock.RunLockError) as exc:
        print(f"真实包验收失败: {exc}", file=sys.stderr)
        return 1

    counts = result.summary["counts"]
    judgment = result.summary["judgment"]
    print(f"摘要: {result.summary_path}")
    print(
        "发现: "
        f"candidates={counts['candidates_total']} "
        f"matched_files={counts['files_matched']} "
        f"pending_files={counts['files_pending_candidate']} "
        f"format_errors={counts['files_format_error']} "
        f"unrecognized={counts['files_unrecognized']}"
    )
    print(
        "单元: "
        f"units={counts['units_total']} "
        f"metrics={counts['new_metrics']} "
        f"window={judgment['window_start']}..{judgment['window_end']} "
        f"sample_rows={judgment['sample_rows']} "
        f"period_count={judgment['period_count']} "
        f"unreliable_rows={judgment['unreliable_rows']} "
        f"unreliable_periods={judgment['unreliable_periods']} "
        f"judged_metrics={judgment['judged_metrics']} "
        f"warn_metrics={judgment['warn_metrics']} "
        f"fail_metrics={judgment['fail_metrics']} "
        f"duration_ms={result.duration_ms}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
