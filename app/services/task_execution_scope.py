"""任务真正开始执行时的规则范围冻结。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.services import task_db
from app.services.rule_scope import RuleScopeResolver


@dataclass(frozen=True, slots=True)
class TaskExecutionScope:
    """一次任务执行只读取的规则冻结快照。"""

    rule_snapshot: task_db.RuleScopeSnapshotData

    @property
    def rule_codes(self) -> frozenset[str]:
        return frozenset(item.rule_code for item in self.rule_snapshot.items)


def resolve_task_execution_scope(
    *,
    task_id: str,
    rule_network_element_type: str | None,
    trigger: str,
    source: str,
    now: datetime | None = None,
    registry_override: Any | None = None,
) -> TaskExecutionScope:
    """解析任务启动时的规则范围，但不持久化。"""
    frozen_at = now or datetime.now(UTC)
    rule_snapshot = RuleScopeResolver(registry_override).resolve(
        task_id=task_id,
        network_element_type=rule_network_element_type,
        trigger=trigger,
        source=source,
        now=frozen_at,
    )
    return TaskExecutionScope(rule_snapshot=rule_snapshot)


def publish_task_execution_scope(scope: TaskExecutionScope) -> None:
    """原子发布已冻结范围；调用方决定成功提交时点。"""
    task_db.save_task_scope_snapshots(rule_snapshot=scope.rule_snapshot)


def freeze_task_execution_scope(
    *,
    task_id: str,
    rule_network_element_type: str | None,
    trigger: str,
    source: str,
    now: datetime | None = None,
    registry_override: Any | None = None,
) -> TaskExecutionScope:
    """解析并原子持久化任务启动时范围；任何后续配置修改不得影响本次执行。"""
    scope = resolve_task_execution_scope(
        task_id=task_id,
        rule_network_element_type=rule_network_element_type,
        trigger=trigger,
        source=source,
        now=now,
        registry_override=registry_override,
    )
    publish_task_execution_scope(scope)
    return scope
