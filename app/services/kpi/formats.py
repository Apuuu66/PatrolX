"""KPI 表头与元数据对照配置的加载、校验与解析（FR-020~022）。

配置唯一来源为 ``deploy/config/kpi_formats.yaml``（单一权威来源）。加载规则：

- Pydantic 严格模型（``extra="forbid"``），未知字段/未知网元类型直接报错并带字段路径。
- 第一阶段只允许 ``wide`` 格式；``long`` 在加载时拒绝（spec 不在第一阶段范围）。
- 生效集合 = ``en ∪ zh(非空)``；匹配时忽略大小写、空白与标点。
- 按文件内容 SHA-256 缓存解析结果，内容变化后自动重新加载。
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings
from app.services.extraction.config import load_classification_config
from app.services.kpi.normalization import normalize_column_name


class KpiFormatError(ValueError):
    """格式配置加载失败；错误信息包含字段路径，阻止服务启动。"""


class LanguageTexts(BaseModel):
    """同一语义列的中英文对照；zh 为预留占位，允许为空列表。"""

    model_config = ConfigDict(extra="forbid")

    en: list[str] = Field(default_factory=list)
    zh: list[str] = Field(default_factory=list)

    def texts(self) -> tuple[str, ...]:
        """返回生效文本集合（en ∪ zh 非空）。"""
        return tuple(dict.fromkeys([*self.en, *self.zh]))


class FileSpec(BaseModel):
    """单个网元类型的文件格式声明。"""

    model_config = ConfigDict(extra="forbid")

    file_format: Literal["wide"]
    measurement_unit_name_lines: LanguageTexts
    ne_type_lines: LanguageTexts
    period_columns: LanguageTexts
    time_columns: LanguageTexts
    quality_columns: LanguageTexts


class KpiFormatsConfig(BaseModel):
    """配置文件根对象。"""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    defaults: FileSpec
    profiles: dict[str, FileSpec] = Field(default_factory=dict)


class ResolvedFormatSpec:
    """解析后的单网元类型格式；提供归一化键的快速匹配。"""

    __slots__ = (
        "ne_type",
        "file_format",
        "unit_name_texts",
        "ne_type_texts",
        "period_keys",
        "time_keys",
        "quality_keys",
    )

    def __init__(self, ne_type: str, spec: FileSpec) -> None:
        self.ne_type = ne_type
        self.file_format = spec.file_format
        self.unit_name_texts = spec.measurement_unit_name_lines.texts()
        self.ne_type_texts = spec.ne_type_lines.texts()
        self.period_keys = frozenset(normalize_column_name(item) for item in spec.period_columns.texts())
        self.time_keys = frozenset(normalize_column_name(item) for item in spec.time_columns.texts())
        self.quality_keys = frozenset(normalize_column_name(item) for item in spec.quality_columns.texts())

    def matches_period_column(self, header: str) -> bool:
        return normalize_column_name(header) in self.period_keys

    def is_time_column(self, header: str) -> bool:
        return normalize_column_name(header) in self.time_keys

    def is_quality_column(self, header: str) -> bool:
        return normalize_column_name(header) in self.quality_keys

    def matches_unit_name_line(self, cell: str) -> bool:
        return _match_meta_line(self.unit_name_texts, cell)

    def matches_ne_type_line(self, cell: str) -> bool:
        return _match_meta_line(self.ne_type_texts, cell)


def _match_meta_line(texts: tuple[str, ...], cell: str) -> bool:
    lowered = cell.strip().casefold()
    for text in texts:
        key = text.strip().casefold()
        if lowered == key or lowered.startswith(f"{key}:") or lowered.startswith(f"{key}："):
            return True
        # 元数据行可能是 ``KEY,VALUE``（CSV 读取后为同格分隔）或 ``KEY:VALUE``。
        if lowered.startswith(f"{key},") or lowered.startswith(f"{key}，"):
            return True
    return False


def _default_config_path() -> Path:
    return settings.config / "kpi_formats.yaml"


def _known_ne_types() -> frozenset[str]:
    config = load_classification_config(settings.config / "classify_rules.yaml")
    return frozenset(config.profiles.keys())


def _validate_profiles(config: KpiFormatsConfig, ne_types: frozenset[str], where: str) -> None:
    for profile in config.profiles:
        if profile not in ne_types:
            raise KpiFormatError(f"{where}: profiles.{profile} 不是已定义的网元类型")


def _validate_spec(spec: FileSpec, where: str) -> None:
    if not spec.period_columns.en:
        raise KpiFormatError(f"{where}: period_columns.en 不能为空（英文对照必须正确）")


@lru_cache(maxsize=8)
def _cached_load(path: str, sha256: str, ne_types_key: str) -> KpiFormatsConfig:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise KpiFormatError(f"{path}: 配置根必须是 YAML 对象")
    try:
        config = KpiFormatsConfig.model_validate(payload)
    except ValidationError as exc:
        raise KpiFormatError(f"{path}: 配置校验失败 {exc.errors()[0]['loc']} {exc.errors()[0]['msg']}") from exc
    _validate_spec(config.defaults, path)
    for profile, spec in config.profiles.items():
        _validate_spec(spec, f"{path}.profiles.{profile}")
    _validate_profiles(config, frozenset(ne_types_key.split("|")), path)
    return config


class KpiFormatsBundle:
    """配置包解析结果；调用方按任务网元类型取得生效格式。"""

    __slots__ = ("_config", "_ne_types")

    def __init__(self, config: KpiFormatsConfig, ne_types: frozenset[str]) -> None:
        self._config = config
        self._ne_types = ne_types

    def resolve(self, ne_type: str) -> ResolvedFormatSpec:
        """返回指定网元类型的生效格式；未配置 profile 时回退 defaults。"""
        if ne_type not in self._ne_types:
            raise KpiFormatError(f"未知网元类型 {ne_type}")
        spec = self._config.profiles.get(ne_type, self._config.defaults)
        return ResolvedFormatSpec(ne_type, spec)


def load_formats(path: Path | str | None, ne_types: set[str] | frozenset[str] | None = None) -> KpiFormatsBundle:
    """加载格式配置并返回按网元类型的解析入口。

    ``path`` 为 ``None`` 时使用 ``deploy/config/kpi_formats.yaml``。
    ``ne_types`` 缺省时从分类配置读取合法网元类型集合。
    """
    resolved_path = Path(path) if path is not None else _default_config_path()
    try:
        content = resolved_path.read_bytes()
    except OSError as exc:
        raise KpiFormatError(f"无法读取 KPI 格式配置 {resolved_path}: {exc}") from exc
    sha256 = hashlib.sha256(content).hexdigest()
    known = frozenset(ne_types) if ne_types is not None else _known_ne_types()
    if not known:
        raise KpiFormatError("分类配置未定义任何网元类型，无法校验 KPI 格式配置")
    config = _cached_load(str(resolved_path), sha256, "|".join(sorted(known)))
    return KpiFormatsBundle(config, known)
