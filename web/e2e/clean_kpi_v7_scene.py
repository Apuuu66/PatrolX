"""在 v7 E2E 中通过真实 retention 清理链路清理指定任务的 KPI 现场。

T004A2 只复用应用内 ``app.services.retention.cleanup``，不直接删除目录、不手写
fence。为了让目标任务落在“最近 50 个任务”保留集合之外，脚本基于真实任务记录构造
合成留存视图：目标任务保留真实时间，其它任务与合成记录使用更晚时间。清理完成后
真实链路会写入 completed fence，后续 v7 summary 才能稳定返回 ``410 scene_cleaned``。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

RETAIN_TIME = datetime(2031, 1, 1, tzinfo=UTC)
SYNTHETIC_TIME = datetime(2030, 1, 1, tzinfo=UTC)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="清理 v7 E2E 指定任务的 KPI 现场")
    parser.add_argument("--database", type=Path, required=True, help="E2E SQLite 数据库路径")
    parser.add_argument("--output", type=Path, required=True, help="E2E output 根目录")
    parser.add_argument("--uploads", type=Path, required=True, help="E2E uploads 根目录")
    parser.add_argument("--task-id", required=True, help="需要清理的任务 ID")
    parser.add_argument(
        "--retain-task-id",
        action="append",
        default=[],
        help="必须保留在最近 50 个任务集合内的任务 ID，可重复",
    )
    return parser.parse_args(argv)


def _synthetic_record(task_id: str) -> object:
    from app.services.task_db import TaskRecordView

    return TaskRecordView(
        task_id=task_id,
        name=f"{task_id}.zip",
        status="completed",
        created_at=SYNTHETIC_TIME,
        last_run_at=SYNTHETIC_TIME,
        completed_at=SYNTHETIC_TIME,
        version=None,
        device_id=None,
        product=None,
        rule_network_element_type=None,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    os.environ["PATROLX_SQLITE_PATH"] = str(args.database)

    from app.services import retention, task_db

    actual = {record.task_id: record for record in task_db.list_task_records()}
    if args.task_id not in actual:
        raise SystemExit(f"目标任务不存在：{args.task_id}")
    missing = [task_id for task_id in args.retain_task_id if task_id not in actual]
    if missing:
        raise SystemExit(f"保留任务不存在：{', '.join(missing)}")

    records: list[task_db.TaskRecordView] = []
    for record in actual.values():
        if record.task_id in set(args.retain_task_id):
            records.append(
                task_db.TaskRecordView(
                    task_id=record.task_id,
                    name=record.name,
                    status=record.status,
                    created_at=record.created_at,
                    last_run_at=RETAIN_TIME,
                    completed_at=record.completed_at,
                    version=record.version,
                    device_id=record.device_id,
                    product=record.product,
                    rule_network_element_type=record.rule_network_element_type,
                )
            )
        else:
            records.append(record)

    synthetic_count = max(0, retention.MAX_RETAINED_SCENES - len(args.retain_task_id))
    for index in range(synthetic_count):
        records.append(_synthetic_record(f"task-synthetic-retained-{index:03d}"))  # type: ignore[arg-type]

    retained = retention.retained_task_ids(records)
    if args.task_id in retained:
        raise SystemExit(f"目标任务仍落在保留集合内，拒绝清理：{args.task_id}")

    result = retention.cleanup(output=args.output, uploads=args.uploads, records=records)
    payload = {
        "cleaned_task_id": args.task_id,
        "purged_tasks": sorted(result.purged_tasks),
        "already_cleaned": sorted(result.already_cleaned),
        "blocked_tasks": sorted(result.blocked_tasks),
        "failed_tasks": sorted(result.failed_tasks),
        "skipped_unknown": sorted(result.skipped_unknown),
        "job_ids": result.job_ids,
        "retained_count": len(retained),
    }
    json.dump(payload, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")

    if args.task_id not in result.purged_tasks or result.failed_tasks or result.blocked_tasks:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
