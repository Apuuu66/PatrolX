"""KPI v7 API 路由包。

本包在 T017 阶段只提供空路由壳与共享依赖；领域路由由各自模块显式挂载，
导入本包不得注册 results/evidence/config/imports/audits/baselines/tags 端点。
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/kpi", tags=["KpiV7"])

__all__ = ["router"]
