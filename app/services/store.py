"""契约化结果落盘与执行日志。"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from app.models.schemas import InspectionTask, RuleResult, RuleStatus, Summary, SystemInspection
from app.services.kpi.task_summary import KPI_RULE_CODE, SUMMARY_METADATA_KEY, attach_task_summary


def now_utc() -> str:
    return datetime.now(UTC).isoformat()


def task_dir(output: Path, task_id: str) -> Path:
    return output / task_id


def rule_path(output: Path, task_id: str, code: str) -> Path:
    return task_dir(output, task_id) / "rules" / f"{code}.json"


def append_log(output: Path, task_id: str, level: str, message: str, **detail) -> None:
    path = task_dir(output, task_id) / "execution.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": now_utc(), "level": level, "message": message, **detail}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def write_json_atomic(path: Path, data: object) -> None:
    """流式原子写 JSON，避免大结果序列化整串造成的内存放大。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    # 临时名必须同时区分进程与同进程内的并发写者，否则两者会互相搬走/删除临时文件。
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def save_rule_result(output: Path, task_id: str, result: RuleResult) -> RuleResult:
    """保存并返回契约化结果，保证本地/在线内存视图一致。"""
    saved = attach_task_summary(result, task_dir(output, task_id))
    write_json_atomic(
        rule_path(output, task_id, saved.code),
        saved.model_dump(by_alias=True, mode="json"),
    )
    return saved


def compute_summary(results: list[RuleResult]) -> Summary:
    counts = {s.value: 0 for s in RuleStatus}
    for r in results:
        counts[r.status.value] += 1
    return Summary(
        total=len(results),
        pass_=counts["pass"],
        warn=counts["warn"],
        fail=counts["fail"],
        error=counts["error"],
        skip=counts["skip"],
    )


def summary_result(result: RuleResult) -> RuleResult:
    """生成任务/系统索引用的规则摘要；大明细只保留在 rules/<code>.json。"""
    if result.code == KPI_RULE_CODE and isinstance(result.metadata.get(SUMMARY_METADATA_KEY), dict):
        metadata = {SUMMARY_METADATA_KEY: result.metadata[SUMMARY_METADATA_KEY]}
        return result.model_copy(update={"metadata": metadata})
    return result.model_copy(update={"metadata": {}})


def summary_system(system: SystemInspection) -> SystemInspection:
    """生成不含规则大明细的系统摘要。"""
    return system.model_copy(update={"rules": [summary_result(result) for result in system.rules]})


def summary_task(task: InspectionTask) -> InspectionTask:
    """生成不含规则大明细的任务摘要。"""
    return task.model_copy(update={"system": summary_system(task.system) if task.system is not None else None})


def save_system(output: Path, task_id: str, system: SystemInspection) -> None:
    rules = [attach_task_summary(result, task_dir(output, task_id)) for result in system.rules]
    write_json_atomic(
        task_dir(output, task_id) / "system.json",
        summary_system(system.model_copy(update={"rules": rules})).model_dump(by_alias=True, mode="json"),
    )


def save_task_meta(output: Path, task: InspectionTask, *, sync_db: bool = True) -> None:
    if task.system is not None:
        rules = [attach_task_summary(result, task_dir(output, task.task_id)) for result in task.system.rules]
        task = task.model_copy(update={"system": task.system.model_copy(update={"rules": rules})})
    payload = summary_task(task)
    write_json_atomic(task_dir(output, task.task_id) / "task.json", payload.model_dump(by_alias=True, mode="json"))
    if sync_db:
        _sync_task_row(payload)


def _sync_task_row(task: InspectionTask) -> None:
    """父进程写 task.json 时同步 SQLite 任务行，保证展示读取不依赖现场文件。"""
    from app.services import task_db

    task_db.sync_task_row(task)


def load_task_meta(output: Path, task_id: str) -> InspectionTask | None:
    path = task_dir(output, task_id) / "task.json"
    if not path.exists():
        return None
    return InspectionTask.model_validate(json.loads(path.read_text(encoding="utf-8")))


def load_rule_result(output: Path, task_id: str, code: str) -> RuleResult | None:
    path = rule_path(output, task_id, code)
    if not path.exists():
        return None
    return RuleResult.model_validate(json.loads(path.read_text(encoding="utf-8")))


def load_system(output: Path, task_id: str) -> SystemInspection | None:
    path = task_dir(output, task_id) / "system.json"
    if not path.exists():
        return None
    return SystemInspection.model_validate(json.loads(path.read_text(encoding="utf-8")))
