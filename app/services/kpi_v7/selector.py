"""KPI v7 冻结配置驱动的目标 CSV 选择器。

selector 只读取任务 manifest 路径索引和冻结配置，不解析 CSV、不访问可变
配置数据库，也不决定 3 天窗口。选中的文件才交给两阶段 Catalog 执行
``stat``/SHA-256 校验；范围外路径不会触碰文件系统。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.models.kpi_v7 import KpiTaskMeasurementUnitSelectionV7, KpiTaskMeasurementUnitSourceFileV7
from app.services.extraction.manifest import ManifestV5Error
from app.services.kpi_v7.config_snapshot import (
    FIXED_UNIT_IDS,
    PERIOD_PRIORITY_MINUTES,
    VOLUME,
    validate_config_snapshot,
)
from app.services.scanning.catalog import TaskFileCatalog

_CSV_NAME = re.compile(
    r"^(?:[^_/]+_)?(?P<unit>pod_metric_unit|container_metric_unit|call_session_api_statistics)_(?P<period>\d+)_(?P<volume>\d+)_(?P<stamp>\d{12})\.csv$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ParsedCsvPath:
    """从任务相对路径解析出的测量单元、周期与分卷。"""

    relative: Path
    measurement_unit_id: str
    period_minutes: int
    volume: int


@dataclass(frozen=True, slots=True)
class SourceFileError:
    """单个候选文件校验失败；不影响其他文件。"""

    relative_path: str
    reason: str


@dataclass(frozen=True, slots=True)
class MeasurementUnitSelection:
    """单个测量单元的选择结果与跳过原因。"""

    measurement_unit_id: str
    selection: KpiTaskMeasurementUnitSelectionV7
    skip_reason: str | None = None
    source_errors: tuple[SourceFileError, ...] = field(default=())

    @property
    def skipped(self) -> bool:
        return self.skip_reason is not None


def parse_csv_relative_path(relative: Path) -> ParsedCsvPath | None:
    """解析目标 CSV 文件名；不符合命名约定时返回 ``None``。"""

    matched = _CSV_NAME.fullmatch(relative.name)
    if matched is None:
        return None
    return ParsedCsvPath(
        relative=relative,
        measurement_unit_id=matched.group("unit").lower(),
        period_minutes=int(matched.group("period")),
        volume=int(matched.group("volume")),
    )


def source_file_id(task_id: str, relative: Path) -> str:
    """生成稳定 source_file_id；只依赖任务与相对路径。"""

    digest = hashlib.sha256(f"{task_id}\0{relative.as_posix()}".encode()).hexdigest()
    return f"sf_{digest[:24]}"


def _unit_patterns(unit: dict[str, Any]) -> list[str]:
    patterns: set[str] = set()
    for binding in unit.get("bindings", []):
        for pattern in binding.get("source_path_patterns", []):
            if isinstance(pattern, str) and pattern:
                patterns.add(pattern)
    return sorted(patterns)


def _select_unit(
    unit: dict[str, Any],
    catalog: TaskFileCatalog,
    task_id: str,
) -> MeasurementUnitSelection:
    unit_id = str(unit["measurement_unit_id"])
    empty = KpiTaskMeasurementUnitSelectionV7(volume=VOLUME, period_minutes=None, source_files=[])

    bindings = unit.get("bindings", [])
    if not bindings:
        return MeasurementUnitSelection(unit_id, empty, skip_reason="no_confirmed_bindings")
    patterns = _unit_patterns(unit)
    if not patterns:
        return MeasurementUnitSelection(unit_id, empty, skip_reason="no_source_patterns")

    matched = catalog.match(patterns)
    parsed: list[ParsedCsvPath] = []
    errors: list[SourceFileError] = []
    for relative in matched:
        candidate = parse_csv_relative_path(relative)
        if candidate is not None and candidate.measurement_unit_id == unit_id:
            parsed.append(candidate)
        elif relative.name.startswith(f"{unit_id}_"):
            # 命中声明前缀但不符合命名约定的文件（例如缺失或命名损坏）只
            # 记录为单文件错误，不得中断该测量单元的其他候选。
            errors.append(SourceFileError(relative_path=relative.as_posix(), reason="invalid_csv_filename"))
    if not parsed:
        return MeasurementUnitSelection(
            unit_id,
            empty,
            skip_reason="source_files_unavailable" if errors else "no_matching_files",
            source_errors=tuple(errors),
        )

    volume_zero = [item for item in parsed if item.volume == VOLUME]
    if not volume_zero:
        return MeasurementUnitSelection(unit_id, empty, skip_reason="no_volume_0_files", source_errors=tuple(errors))

    selected_period: int | None = None
    selected: list[ParsedCsvPath] = []
    for period in PERIOD_PRIORITY_MINUTES:
        candidates = [item for item in volume_zero if item.period_minutes == period]
        if candidates:
            selected_period = period
            selected = candidates
            break
    if selected_period is None:
        return MeasurementUnitSelection(unit_id, empty, skip_reason="no_supported_period", source_errors=tuple(errors))

    source_files: list[KpiTaskMeasurementUnitSourceFileV7] = []
    for item in sorted(selected, key=lambda value: value.relative.as_posix()):
        try:
            catalog.resolve_verified(item.relative)
        except (ManifestV5Error, ValueError) as exc:
            errors.append(SourceFileError(relative_path=item.relative.as_posix(), reason=str(exc)))
            continue
        entry = catalog.entry(item.relative)
        if entry is None:  # pragma: no cover - resolve_verified 已保证索引存在
            raise ManifestV5Error(f"catalog 条目缺失: {item.relative.as_posix()}")
        source_files.append(
            KpiTaskMeasurementUnitSourceFileV7(
                source_file_id=source_file_id(task_id, item.relative),
                relative_path=item.relative.as_posix(),
                size_bytes=entry.size,
                sha256=entry.sha256,
            )
        )
    if not source_files:
        return MeasurementUnitSelection(
            unit_id,
            empty,
            skip_reason="source_files_unavailable",
            source_errors=tuple(errors),
        )
    selection = KpiTaskMeasurementUnitSelectionV7(
        volume=VOLUME,
        period_minutes=selected_period,
        source_files=source_files,
    )
    return MeasurementUnitSelection(unit_id, selection, source_errors=tuple(errors))


def select_measurement_units(
    snapshot: dict[str, Any],
    catalog: TaskFileCatalog,
    *,
    task_id: str,
) -> dict[str, MeasurementUnitSelection]:
    """按冻结配置为固定测量单元选择目标 CSV。

    返回的字典按 ``pod_metric_unit``、``container_metric_unit`` 和呼叫单元固定顺序；
    未选中的单元带稳定 ``skip_reason``。
    """

    validate_config_snapshot(snapshot)
    units = {str(unit["measurement_unit_id"]): unit for unit in snapshot["measurement_units"]}
    return {unit_id: _select_unit(units[unit_id], catalog, task_id) for unit_id in FIXED_UNIT_IDS if unit_id in units}


__all__ = [
    "MeasurementUnitSelection",
    "ParsedCsvPath",
    "SourceFileError",
    "parse_csv_relative_path",
    "select_measurement_units",
    "source_file_id",
]
