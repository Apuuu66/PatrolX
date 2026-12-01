"""测量单元通用命名辅助。

KPI 检查、配置快照、结果发布与证据存储已迁移到 ``app.inspectors.kpi.measurement``
和 ``app.services.kpi_v7``；旧表和旧发布链路由 v7 清理迁移退役。
"""

from __future__ import annotations

import hashlib

_RESOURCE_PREFIXES = {"MU_": "mu", "ME_": "me", "UNIT_": "unit"}
MANUAL_METRIC_PREFIX = "ME__MANUAL_"


def is_manual_metric_id(resource_id: str | None) -> bool:
    """判断 ME 资源 ID 是否来自人工注册。"""
    return bool(resource_id and resource_id.upper().startswith(MANUAL_METRIC_PREFIX))


def resource_kind(resource_id: str) -> str | None:
    """根据资源 ID 前缀识别资源类型；前缀大小写不敏感。"""
    normalized_id = resource_id.upper()
    for prefix, kind in _RESOURCE_PREFIXES.items():
        if normalized_id.startswith(prefix):
            return kind
    return None


def filename_fragment(name_en: str) -> str:
    """测量单元英文名转大小写敏感文件名片段。"""
    return "_".join(name_en.strip().split())


def conflict_resource_id(resource_id: str, name_zh: str) -> str:
    """为同 ID 不同中文名的资源生成稳定冲突键 ID。"""
    digest = hashlib.sha256(f"{resource_id}\x00{name_zh}".encode()).hexdigest()[:8]
    conflict_id = f"{resource_id}__CONFLICT_{digest}"
    if len(conflict_id) <= 128:
        return conflict_id
    return f"{resource_id[:110]}__CONFLICT_{digest}"
