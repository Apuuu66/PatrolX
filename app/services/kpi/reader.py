"""KPI 源文件行读取；为判定、时间线和趋势提供统一输入。"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import structlog

from app.services.kpi.formats import ResolvedFormatSpec
from app.services.kpi.normalization import normalize_column_name
from app.services.kpi.snapshot import KpiUnitSnapshot

logger = structlog.get_logger(__name__)

_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S%z",
    "%Y/%m/%d %H:%M:%S%z",
    "%Y-%m-%d %H:%M%z",
)


@dataclass(frozen=True, slots=True)
class UnitRow:
    """窗口判定使用的最小行模型；时间为站点墙上时间。"""

    path: str
    start_time: str
    start_at: datetime | None
    end_time: str
    period_minutes: int
    unreliable: bool
    cause: str
    values: dict[str, float | None]


def _decode(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError as gb_exc:
            raise ValueError(f"无法解码：{exc}; {gb_exc}") from gb_exc


def _column_index(header: list[str], predicate: Any) -> int | None:
    return next((index for index, name in enumerate(header) if predicate(name)), None)


def _metric_index(header: list[str], column_name: str) -> int | None:
    exact = header.index(column_name) if column_name in header else None
    if exact is not None:
        return exact
    lowered = column_name.strip().casefold()
    match = next((index for index, name in enumerate(header) if name.strip().casefold() == lowered), None)
    if match is not None:
        return match
    norm_target = normalize_column_name(column_name)
    return next(
        (index for index, name in enumerate(header) if normalize_column_name(name) == norm_target),
        None,
    )


def _numeric(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        number = float(Decimal(value.strip()))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_time(value: str) -> datetime | None:
    for fmt in _TIME_FORMATS:
        try:
            parsed = datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC).replace(tzinfo=None)
        return parsed
    return None


def _parse_file(
    path: str,
    data_dir: Path,
    formats: ResolvedFormatSpec,
    metrics: list[Any],
    period_minutes: int,
) -> list[UnitRow]:
    """解析单个匹配文件；无有效表头或时间列时抛错。"""
    rows = list(csv.reader(_decode(data_dir / path).splitlines()))
    header_index = next(
        (index for index, row in enumerate(rows) if any(formats.matches_period_column(cell) for cell in row)),
        None,
    )
    if header_index is None:
        raise ValueError("找不到周期表头")
    header = rows[header_index]
    period_index = _column_index(header, formats.matches_period_column)
    reliability_index = _column_index(header, lambda name: normalize_column_name(name) == "reliability")
    cause_index = _column_index(header, lambda name: normalize_column_name(name) == "cause")
    start_time_index = _column_index(header, formats.is_time_column)
    end_time_index = next(
        (index for index, name in enumerate(header) if name.strip().casefold() in {"endtime", "end_time", "结束时间"}),
        None,
    )
    if period_index is None:
        raise ValueError("周期列索引缺失")
    if start_time_index is None:
        raise ValueError("开始时间列索引缺失")

    metric_indexes = [(metric, _metric_index(header, metric.column_name)) for metric in metrics]
    parsed: list[UnitRow] = []
    for raw_row in rows[header_index + 1 :]:
        if not raw_row:
            continue
        start_time = raw_row[start_time_index].strip() if start_time_index < len(raw_row) else ""
        end_time = (
            raw_row[end_time_index].strip() if end_time_index is not None and end_time_index < len(raw_row) else ""
        )
        reliability = (
            raw_row[reliability_index].strip()
            if reliability_index is not None and reliability_index < len(raw_row)
            else ""
        )
        cause = raw_row[cause_index].strip() if cause_index is not None and cause_index < len(raw_row) else ""
        unreliable = reliability.casefold() in {"unreliable", "不可靠"} or (
            not reliability and cause.casefold() in {"unreliable", "不可靠"}
        )
        values: dict[str, float | None] = {}
        for metric, metric_index in metric_indexes:
            values[metric.metric_id] = _numeric(
                raw_row[metric_index] if metric_index is not None and metric_index < len(raw_row) else None
            )
        parsed.append(
            UnitRow(
                path=path,
                start_time=start_time,
                start_at=_parse_time(start_time),
                end_time=end_time,
                period_minutes=period_minutes,
                unreliable=unreliable,
                cause=cause,
                values=values,
            )
        )
    return parsed


def read_unit_rows(
    task_dir: Path,
    unit: KpiUnitSnapshot,
    *,
    period_minutes: int | None = None,
    formats: ResolvedFormatSpec,
) -> tuple[list[UnitRow], int]:
    """读取一个单元的全部选中文件；单文件失败不中断任务。

    返回窗口无关的完整行列表与无效时间行数。时间无法解析的行不进入
    时间窗口，但仍保留行数统计。
    """
    del period_minutes
    all_rows: list[UnitRow] = []
    invalid_time_rows = 0
    for path in unit.files:
        try:
            rows = _parse_file(path, task_dir, formats, unit.metrics, unit.period_minutes)
        except Exception as exc:
            logger.warning(
                "kpi_source_file_parse_failed",
                unit_code=unit.unit_code,
                path=path,
                error=str(exc),
            )
            continue
        for row in rows:
            if row.start_at is None:
                invalid_time_rows += 1
                continue
            all_rows.append(row)
    all_rows.sort(key=lambda row: (row.start_at, row.start_time))
    return all_rows, invalid_time_rows


__all__ = ["UnitRow", "read_unit_rows"]
