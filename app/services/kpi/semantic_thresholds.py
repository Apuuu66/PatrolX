"""KPI 语义阈值配置加载与指标列语义匹配。

配置唯一来源为 ``deploy/config/kpi_semantic_thresholds.yaml``。第一版只对
语义明确的成功率、失败率和失败次数给出默认阈值；匹配基于归一化列名，
天然支持中英文别名。已有阈值永远不会被配置覆盖。
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.models.kpi import ThresholdComparison
from app.services.kpi.normalization import normalize_column_name


class KpiSemanticThresholdError(ValueError):
    """语义阈值配置加载失败；错误信息包含文件路径与字段路径。"""


class SemanticThresholdDefinition(BaseModel):
    """单条语义阈值定义。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    match: list[str] = Field(min_length=1)
    comparison: ThresholdComparison
    warn_value: float | None = Field(default=None, ge=0)
    fail_value: float | None = Field(default=None, ge=0)

    @property
    def actor(self) -> str:
        return f"semantic:{self.id}"

    def model_validate_or_error(self, where: str) -> None:
        if self.warn_value is None and self.fail_value is None:
            raise KpiSemanticThresholdError(f"{where}.id={self.id}: warn_value 与 fail_value 至少填写一项")
        if self.warn_value is not None and self.fail_value is not None:
            if self.comparison is ThresholdComparison.ABOVE and self.warn_value >= self.fail_value:
                raise KpiSemanticThresholdError(f"{where}.id={self.id}: 高于阈值要求 warn_value < fail_value")
            if self.comparison is ThresholdComparison.BELOW and self.warn_value <= self.fail_value:
                raise KpiSemanticThresholdError(f"{where}.id={self.id}: 低于阈值要求 warn_value > fail_value")


class SemanticThresholdConfig(BaseModel):
    """语义阈值配置根对象。"""

    model_config = ConfigDict(extra="forbid")

    version: int
    semantic_thresholds: list[SemanticThresholdDefinition] = Field(default_factory=list)


class SemanticThresholdBundle:
    """归一化后的语义匹配入口；别名越长优先级越高。"""

    def __init__(self, definitions: list[SemanticThresholdDefinition]) -> None:
        self._matches: list[tuple[str, SemanticThresholdDefinition]] = []
        seen_ids: set[str] = set()
        for definition in definitions:
            definition.model_validate_or_error("semantic_thresholds")
            if definition.id in seen_ids:
                raise KpiSemanticThresholdError(f"semantic_thresholds.id={definition.id}: 语义 ID 重复")
            seen_ids.add(definition.id)
            for alias in dict.fromkeys(definition.match):
                key = normalize_column_name(alias)
                if not key:
                    raise KpiSemanticThresholdError(
                        f"semantic_thresholds.id={definition.id}: match 不能只包含标点或空白"
                    )
                self._matches.append((key, definition))
        self._matches.sort(key=lambda item: len(item[0]), reverse=True)

    def match(self, column_name: str) -> SemanticThresholdDefinition | None:
        """按归一化列名匹配语义；别名作为语义短语参与包含匹配。"""
        column_key = normalize_column_name(column_name)
        if not column_key:
            return None
        return next((definition for key, definition in self._matches if key in column_key), None)


def _default_config_path() -> Path:
    return settings.config / "kpi_semantic_thresholds.yaml"


@lru_cache(maxsize=8)
def _cached_load(path: str, sha256: str) -> SemanticThresholdConfig:
    del sha256
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise KpiSemanticThresholdError(f"{path}: 配置根必须是 YAML 对象")
    try:
        config = SemanticThresholdConfig.model_validate(payload)
    except ValidationError as exc:
        error = exc.errors()[0]
        raise KpiSemanticThresholdError(f"{path}: 配置校验失败 {error['loc']} {error['msg']}") from exc
    if config.version != 1:
        raise KpiSemanticThresholdError(f"{path}: 仅支持 version=1")
    return config


def load_semantic_thresholds(path: Path | str | None = None) -> SemanticThresholdBundle:
    """加载语义阈值配置；``path`` 为 ``None`` 时使用默认部署配置。"""
    resolved_path = Path(path) if path is not None else _default_config_path()
    try:
        content = resolved_path.read_bytes()
    except OSError as exc:
        raise KpiSemanticThresholdError(f"无法读取 KPI 语义阈值配置 {resolved_path}: {exc}") from exc
    config = _cached_load(str(resolved_path), hashlib.sha256(content).hexdigest())
    return SemanticThresholdBundle(config.semantic_thresholds)


__all__ = [
    "KpiSemanticThresholdError",
    "SemanticThresholdBundle",
    "SemanticThresholdConfig",
    "SemanticThresholdDefinition",
    "load_semantic_thresholds",
]
