"""KPI v7 CSV 单次解析与三天窗口计算。

parser 只负责把 selector 选中的 CSV 完整解析一次，并在全部文件解析完成后，
以最新有效 ``StarTime`` 的 ``Asia/Shanghai`` 自然日为锚点确定三天窗口。
窗口外的数据不会进入后续 evaluator、snapshot 或 evidence；但非法时间、
非 ``Reliable`` 和非空 ``Cause`` 的行会保留在窗口结果中，供数据质量计数。
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services.kpi_v7.selector import SourceFileError

RULE_VERSION = "7.0.1"
WINDOW_DAYS = 3
WINDOW_TIMEZONE_NAME = "Asia/Shanghai"
WINDOW_TIMEZONE = ZoneInfo(WINDOW_TIMEZONE_NAME)
EFFECTIVE_RELIABILITY = "Reliable"

CSV_COLUMNS: tuple[str, ...] = (
    "Namespace",
    "Pod Name",
    "Container Name",
    "StarTime",
    "EndTime",
    "Period(Minute)",
    "Reliability",
    "Cause",
    "CPU Max Usage(%)",
    "Physical Memory Usage(%)",
    "Success Rate(%)",
    "Failure Count",
    "Session Count",
)

REQUIRED_COLUMNS: frozenset[str] = frozenset(
    {
        "Namespace",
        "Pod Name",
        "StarTime",
        "Period(Minute)",
        "Reliability",
        "Cause",
    }
)


@dataclass(frozen=True, slots=True)
class ParsedPoint:
    """单行规范化结果；``values`` 只保留非空原始列值。"""

    relative_path: str
    source_row: int
    measurement_unit_id: str
    object_key: str
    namespace: str
    pod_name: str
    container_name: str
    start_at: datetime | None
    end_at: datetime | None
    period_minutes: int | None
    file_period_minutes: int | None
    volume: int
    reliability: str
    cause: str
    values: dict[str, str]

    def value(self, column: str) -> str | None:
        """返回原始列值；缺失或空值统一返回 ``None``。"""

        value = self.values.get(column)
        if value is None or not value.strip():
            return None
        return value


@dataclass(frozen=True, slots=True)
class ParsedCsvFile:
    """单个选中 CSV 的完整解析结果或稳定错误。"""

    relative_path: str
    measurement_unit_id: str
    period_minutes: int | None
    volume: int
    columns: tuple[str, ...]
    rows: tuple[ParsedPoint, ...] = ()
    error: SourceFileError | None = None

    @property
    def input_point_count(self) -> int:
        return len(self.rows)


@dataclass(frozen=True, slots=True)
class TaskWindow:
    """任务级三天窗口；``anchor_at`` 为最新有效 ``StarTime``。"""

    anchor_at: datetime
    anchor_date: date
    start_date: date
    end_date: date
    start_at_utc: datetime
    end_at_utc: datetime
    timezone: str = WINDOW_TIMEZONE_NAME

    def contains(self, moment: datetime) -> bool:
        local_date = moment.astimezone(WINDOW_TIMEZONE).date()
        return self.start_date <= local_date <= self.end_date


@dataclass(frozen=True, slots=True)
class ParsedTask:
    """全部选中文件解析完成后的任务级结果。"""

    files: tuple[ParsedCsvFile, ...]
    rows: tuple[ParsedPoint, ...]
    window: TaskWindow | None
    source_errors: tuple[SourceFileError, ...]
    rule_version: str = RULE_VERSION

    @property
    def has_valid_start_time(self) -> bool:
        return self.window is not None

    def rows_for(self, measurement_unit_id: str, object_key: str) -> tuple[ParsedPoint, ...]:
        return tuple(
            row for row in self.rows if row.measurement_unit_id == measurement_unit_id and row.object_key == object_key
        )

    def file_errors(self, measurement_unit_id: str) -> tuple[SourceFileError, ...]:
        return tuple(
            error for error in self.source_errors if error.relative_path in self._paths_for(measurement_unit_id)
        )

    def _paths_for(self, measurement_unit_id: str) -> frozenset[str]:
        return frozenset(file.relative_path for file in self.files if file.measurement_unit_id == measurement_unit_id)


def build_window(anchor_at: datetime) -> TaskWindow:
    """以锚点所在 ``Asia/Shanghai`` 自然日及前两日构建窗口。"""

    if anchor_at.tzinfo is None:
        anchor_at = anchor_at.replace(tzinfo=WINDOW_TIMEZONE)
    local_anchor = anchor_at.astimezone(WINDOW_TIMEZONE)
    anchor_date = local_anchor.date()
    start_date = anchor_date - timedelta(days=WINDOW_DAYS - 1)
    end_date = anchor_date
    start_at_utc = datetime.combine(start_date, time.min, tzinfo=WINDOW_TIMEZONE).astimezone(UTC)
    end_at_utc = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=WINDOW_TIMEZONE).astimezone(UTC)
    return TaskWindow(
        anchor_at=anchor_at,
        anchor_date=anchor_date,
        start_date=start_date,
        end_date=end_date,
        start_at_utc=start_at_utc,
        end_at_utc=end_at_utc,
    )


def parse_star_time(value: str | None) -> datetime | None:
    """解析 CSV 的 ``StarTime``；无时区时间按 ``Asia/Shanghai`` 处理。"""

    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=WINDOW_TIMEZONE)
    return parsed.astimezone(WINDOW_TIMEZONE)


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def object_key_for(measurement_unit_id: str, namespace: str, pod_name: str, container_name: str) -> str:
    """按测量单元类型构造单元内规范化对象身份。"""

    namespace = namespace.strip() or "default"
    pod_name = pod_name.strip()
    container_name = container_name.strip()
    if measurement_unit_id == "call_session_api_statistics":
        return pod_name
    if measurement_unit_id == "container_metric_unit" and container_name:
        return f"{namespace}/{pod_name}/{container_name}"
    return f"{namespace}/{pod_name}"


def _object_key(measurement_unit_id: str, values: dict[str, str]) -> str:
    column = "Service Name" if measurement_unit_id == "call_session_api_statistics" else "Pod Name"
    pod_name = values.get(column, "")
    return object_key_for(
        measurement_unit_id,
        values.get("Namespace", ""),
        pod_name,
        values.get("Container Name", ""),
    )


def _row_values(columns: tuple[str, ...], raw: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for column, value in zip(columns, raw, strict=False):
        if value.strip():
            values[column] = value
    return values


def parse_csv_bytes(
    data: bytes,
    *,
    relative_path: str,
    measurement_unit_id: str,
    period_minutes: int | None,
    volume: int = 0,
) -> ParsedCsvFile:
    """完整解析单个 CSV 字节串一次；失败返回带稳定原因的 ``error``。"""

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ParsedCsvFile(
            relative_path=relative_path,
            measurement_unit_id=measurement_unit_id,
            period_minutes=period_minutes,
            volume=volume,
            columns=(),
            error=SourceFileError(relative_path=relative_path, reason="invalid_encoding"),
        )

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader, None)
        header_line = 1
        while header is not None and len(header) == 1 and ":" in header[0]:
            header = next(reader, None)
            header_line += 1
        if header is None:
            raise ValueError("CSV 缺少表头")
        raw_columns = tuple(column.strip() for column in header)
        if not raw_columns or any(not column for column in raw_columns):
            raise ValueError("CSV 表头包含空列名")
        columns = tuple({"POD": "Pod Name"}.get(column, column) for column in raw_columns)
        if not columns or any(not column for column in columns):
            raise ValueError("CSV 表头包含空列名")
        if len(set(columns)) != len(columns):
            raise ValueError("CSV 表头包含重复列")
        missing = set(REQUIRED_COLUMNS.difference(columns))
        missing.discard("Namespace")
        if measurement_unit_id == "container_metric_unit" and "Container Name" in columns:
            missing.discard("Pod Name")
        if measurement_unit_id == "call_session_api_statistics":
            missing.discard("Pod Name")
            if "Service Name" not in columns:
                raise ValueError("CSV 缺少必需列: Service Name")
        if missing:
            raise ValueError(f"CSV 缺少必需列: {','.join(sorted(missing))}")

        rows: list[ParsedPoint] = []
        for row_number, raw in enumerate(reader, start=header_line + 1):
            if not raw or all(not cell.strip() for cell in raw):
                continue
            values = _row_values(columns, raw)
            if measurement_unit_id == "container_metric_unit" and values.get("Container Name"):
                container_name = values["Container Name"].strip()
                if "Pod Name" not in values and "_" in container_name:
                    pod_name, _, container_name = container_name.rpartition("_")
                    if pod_name and container_name:
                        values["Pod Name"] = pod_name
                        values["Container Name"] = container_name
            start_at = parse_star_time(values.get("StarTime"))
            end_at = parse_star_time(values.get("EndTime"))
            rows.append(
                ParsedPoint(
                    relative_path=relative_path,
                    source_row=row_number,
                    measurement_unit_id=measurement_unit_id,
                    object_key=_object_key(measurement_unit_id, values),
                    namespace=values.get("Namespace", "").strip() or "default",
                    pod_name=(
                        values.get("Service Name", "").strip()
                        if measurement_unit_id == "call_session_api_statistics"
                        else values.get("Pod Name", "").strip()
                    ),
                    container_name=values.get("Container Name", "").strip(),
                    start_at=start_at,
                    end_at=end_at,
                    period_minutes=_parse_int(values.get("Period(Minute)")),
                    file_period_minutes=period_minutes,
                    volume=volume,
                    reliability=values.get("Reliability", "").strip(),
                    cause=values.get("Cause", "").strip(),
                    values=values,
                )
            )
    except (csv.Error, ValueError):
        return ParsedCsvFile(
            relative_path=relative_path,
            measurement_unit_id=measurement_unit_id,
            period_minutes=period_minutes,
            volume=volume,
            columns=(),
            error=SourceFileError(relative_path=relative_path, reason="file_parse_error"),
        )

    return ParsedCsvFile(
        relative_path=relative_path,
        measurement_unit_id=measurement_unit_id,
        period_minutes=period_minutes,
        volume=volume,
        columns=columns,
        rows=tuple(rows),
    )


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


def parse_csv_path(
    path: Path,
    *,
    relative_path: str,
    measurement_unit_id: str,
    period_minutes: int | None,
    volume: int = 0,
) -> ParsedCsvFile:
    """读取并完整解析单个文件一次；供执行器在受控路径上调用。"""

    return parse_csv_bytes(
        _read_bytes(path),
        relative_path=relative_path,
        measurement_unit_id=measurement_unit_id,
        period_minutes=period_minutes,
        volume=volume,
    )


def _is_anchor_candidate(point: ParsedPoint, file: ParsedCsvFile) -> bool:
    if file.volume != 0 or point.volume != 0:
        return False
    if point.start_at is None:
        return False
    if point.reliability != EFFECTIVE_RELIABILITY or point.cause.strip():
        return False
    if point.period_minutes is not None and point.period_minutes != file.period_minutes:
        return False
    return True


def _in_window(point: ParsedPoint, window: TaskWindow | None) -> bool:
    if point.start_at is None:
        return True
    return window is None or window.contains(point.start_at)


def parse_task_files(files: Iterable[ParsedCsvFile]) -> ParsedTask:
    """在全部文件解析完成后确定窗口，并保留窗口内及非法时间行。"""

    parsed_files = tuple(files)
    anchor_candidates = [
        point.start_at
        for file in parsed_files
        for point in file.rows
        if _is_anchor_candidate(point, file) and point.start_at is not None
    ]
    window = build_window(max(anchor_candidates)) if anchor_candidates else None

    retained: list[ParsedPoint] = []
    for file in parsed_files:
        if file.volume != 0:
            continue
        for point in file.rows:
            if _in_window(point, window):
                retained.append(point)
    retained.sort(key=lambda point: (point.relative_path, point.source_row))

    errors = tuple(file.error for file in parsed_files if file.error is not None)
    return ParsedTask(
        files=parsed_files,
        rows=tuple(retained),
        window=window,
        source_errors=errors,
    )


__all__ = [
    "CSV_COLUMNS",
    "EFFECTIVE_RELIABILITY",
    "ParsedCsvFile",
    "ParsedPoint",
    "ParsedTask",
    "REQUIRED_COLUMNS",
    "RULE_VERSION",
    "TaskWindow",
    "WINDOW_DAYS",
    "WINDOW_TIMEZONE",
    "WINDOW_TIMEZONE_NAME",
    "build_window",
    "object_key_for",
    "parse_csv_bytes",
    "parse_csv_path",
    "parse_star_time",
    "parse_task_files",
]
