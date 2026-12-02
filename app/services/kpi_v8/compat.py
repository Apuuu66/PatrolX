"""KPI v8 兼容收尾服务：一次性升级提示与 v7 只读边界。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models.db import session_factory
from app.models.kpi_v8 import KpiUpgradeNoticeV8
from app.services.kpi_v8.repository import get_setting, record_audit, set_setting

_SETTING_KEY = "v8_upgrade_notice"
_AUDIT_SOURCE = "kpi_v8_compat"
UPGRADE_NOTICE_MESSAGE = "v8 不迁移、不导出 v7 配置，请重新导入资源目录"


def _iso_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _notice(value: dict[str, object]) -> KpiUpgradeNoticeV8:
    acknowledged_at = value.get("acknowledged_at")
    return KpiUpgradeNoticeV8(
        required=not bool(acknowledged_at),
        message=UPGRADE_NOTICE_MESSAGE,
        acknowledged_at=str(acknowledged_at) if isinstance(acknowledged_at, str) else None,
    )


def get_upgrade_notice() -> KpiUpgradeNoticeV8:
    """读取当前一次性升级提示状态。"""
    with session_factory() as session:
        return _notice(get_setting(session, _SETTING_KEY))


def acknowledge_upgrade_notice(
    *,
    actor: str,
    request_id: str | None = None,
) -> KpiUpgradeNoticeV8:
    """确认升级提示；重复确认保持幂等且不重复写审计。"""
    now = datetime.now(UTC).astimezone(UTC)
    with session_factory() as session:
        return _acknowledge(session, actor=actor, request_id=request_id, now=now)


def _acknowledge(
    session: Session,
    *,
    actor: str,
    request_id: str | None,
    now: datetime,
) -> KpiUpgradeNoticeV8:
    current = get_setting(session, _SETTING_KEY)
    if current.get("acknowledged_at"):
        return _notice(current)

    value = {
        "acknowledged_at": _iso_timestamp(now),
        "actor": actor,
        "request_id": request_id,
    }
    set_setting(session, _SETTING_KEY, value, updated_at=now)
    record_audit(
        session,
        audit_id=f"upgrade-notice:{uuid.uuid4().hex}",
        entity_type="kpi_v8_setting",
        entity_id=_SETTING_KEY,
        action="acknowledged",
        actor=actor,
        source=_AUDIT_SOURCE,
        before_snapshot={"required": True},
        after_snapshot=value,
        request_id=request_id,
        created_at=now,
    )
    session.commit()
    return _notice(value)
