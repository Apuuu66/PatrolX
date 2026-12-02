"""KPI v8 外置预置加载器。

预置文件只描述资源、标签、阈值和基线声明；严禁声明测量单元与指标的关系。
资源使用 upsert-if-new，避免启动时覆盖管理员或资源导入后的修改。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.services.kpi_v8 import repository

PRESET_FILE = "kpi_presets.yaml"
_ALLOWED_PREFIXES = {"MU", "ME", "UNIT"}
_FORBIDDEN_KEYS = {"bindings", "binding", "unit_metrics", "metrics_by_unit", "measurement_bindings"}
_SETTING_KEYS = {
    "tags": "preset_tags",
    "thresholds": "preset_thresholds",
    "baselines": "preset_baselines",
}


class PresetResource(BaseModel):
    """预置资源定义。"""

    model_config = ConfigDict(extra="forbid")

    resource_id: str = Field(min_length=1)
    type: str
    code: str = Field(min_length=1)
    name_zh: str = Field(min_length=1)
    name_en: str = Field(min_length=1)
    semantic_key: str = Field(min_length=1)
    uom_code: str | None = None
    enabled: bool = True


class PresetTag(BaseModel):
    """预置展示标签。"""

    model_config = ConfigDict(extra="forbid")

    tag_id: str = Field(min_length=1)
    code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    color: str = Field(min_length=1)
    sort_order: int = Field(ge=0)


class PresetThreshold(BaseModel):
    """默认判定声明；评估器后续按 matcher 与资源选择最具体规则。"""

    model_config = ConfigDict(extra="forbid")

    threshold_id: str = Field(min_length=1)
    unit_resource_id: str = Field(min_length=1)
    metric_resource_id: str = Field(min_length=1)
    matcher: str = Field(min_length=1)
    comparison: str
    warn_threshold: float
    fail_threshold: float
    sustained_points: int = Field(ge=1)
    severity: str


class PresetBaseline(BaseModel):
    """默认基线声明；value 为空表示等待管理员采纳建议。"""

    model_config = ConfigDict(extra="forbid")

    baseline_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    unit_resource_id: str = Field(min_length=1)
    metric_resource_id: str = Field(min_length=1)
    object_selector: str | None = None
    value: float | None = None


class KpiPresets(BaseModel):
    """预置文件强类型视图。"""

    model_config = ConfigDict(extra="forbid")

    version: int
    resource_prefixes: dict[str, str]
    resources: list[PresetResource]
    tags: list[PresetTag]
    thresholds: list[PresetThreshold]
    baselines: list[PresetBaseline]

    @field_validator("resource_prefixes")
    @classmethod
    def validate_prefixes(cls, value: dict[str, str]) -> dict[str, str]:
        if set(value) != _ALLOWED_PREFIXES:
            raise ValueError(f"resource_prefixes 必须且只允许 {_ALLOWED_PREFIXES}")
        if any(not label.strip() for label in value.values()):
            raise ValueError("resource_prefixes 标签不能为空")
        return value


def load_kpi_presets(path: Path | None = None) -> tuple[KpiPresets, str]:
    """加载并校验预置文件，返回配置与内容 SHA-256。"""
    config_path = path or settings.resolved(settings.config_dir) / PRESET_FILE
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("kpi_presets.yaml 必须是对象")
    conflict = _FORBIDDEN_KEYS.intersection(raw)
    if conflict:
        raise ValueError(f"预置配置禁止声明单元—指标关系: {sorted(conflict)[0]}")
    presets = KpiPresets.model_validate(raw)
    _validate_resources(presets.resources)
    return presets, hashlib.sha256(config_path.read_bytes()).hexdigest()


def _validate_resources(resources: list[PresetResource]) -> None:
    resource_ids: set[str] = set()
    codes: set[str] = set()
    for item in resources:
        if item.resource_id in resource_ids:
            raise ValueError(f"resource_id 重复: {item.resource_id}")
        if item.code in codes:
            raise ValueError(f"resource_code 重复: {item.code}")
        expected_prefix = f"{item.type}_"
        if item.type not in _ALLOWED_PREFIXES or not item.resource_id.startswith(expected_prefix):
            raise ValueError(f"resource_id 与类型前缀不一致: {item.resource_id}")
        if item.type == "ME" and not item.code.isdigit():
            raise ValueError(f"ME 资源编码必须是纯数字: {item.resource_id}")
        resource_ids.add(item.resource_id)
        codes.add(item.code)


def _setting_name(key: str) -> str:
    if key not in _SETTING_KEYS:
        raise ValueError(f"不支持的预置设置: {key}")
    return _SETTING_KEYS[key]


def get_preset_setting(session: Session, key: str) -> dict[str, Any]:
    """读取预置声明设置。"""
    return repository.get_setting(session, _setting_name(key))


def set_preset_setting(session: Session, key: str, value: dict[str, Any], *, updated_at: datetime) -> None:
    """写入预置声明设置。"""
    repository.set_setting(session, _setting_name(key), value, updated_at=updated_at)


def ensure_kpi_v8_presets(engine: Engine, *, config_path: Path | None = None) -> None:
    """启动加载资源并同步声明设置；同 hash 或管理员托管设置不覆盖。"""
    presets, config_sha256 = load_kpi_presets(config_path)
    now = datetime.now(UTC)
    with Session(bind=engine) as session:
        for item in presets.resources:
            repository.upsert_resource(
                session,
                resource_id=item.resource_id,
                resource_type=item.type,
                resource_code=item.code,
                name_zh=item.name_zh,
                name_en=item.name_en,
                semantic_key=item.semantic_key,
                source="preset",
                created_at=now,
                updated_at=now,
                uom_code=item.uom_code,
                enabled=item.enabled,
            )
        for key, items in (
            ("tags", presets.tags),
            ("thresholds", presets.thresholds),
            ("baselines", presets.baselines),
        ):
            serialized = [item.model_dump(mode="json") for item in items]
            existing = get_preset_setting(session, key)
            if existing.get("managed") is True:
                continue
            if existing.get("config_sha256") == config_sha256:
                continue
            set_preset_setting(
                session,
                key,
                {
                    "config_sha256": config_sha256,
                    "managed": False,
                    "items": serialized,
                },
                updated_at=now,
            )
        session.commit()
