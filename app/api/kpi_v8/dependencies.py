"""KPI v8 API 依赖。

v8 复用统一认证会话；写操作仍仅允许管理员，读操作要求已登录。
"""

from __future__ import annotations

from fastapi import Depends

from app.api.errors import AppError
from app.services.auth import AuthSession, get_current_user


def require_viewer(user: AuthSession = Depends(get_current_user)) -> AuthSession:
    """v8 只读访问要求已登录用户。"""
    return user


def require_admin(user: AuthSession = Depends(get_current_user)) -> AuthSession:
    """v8 写操作只允许 admin，统一返回禁止写入错误。"""
    if user.role != "admin":
        raise AppError("kpi_write_forbidden", "需要管理员权限", 403)
    return user
