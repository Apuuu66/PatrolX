"""KPI v8 任务发现服务。

发现阶段按启用测量单元片段匹配候选 CSV，解析真实表头并构建任务指标范围；
只有评估选中的文件才读取数据行，用于对象冻结和数据质量统计。本模块只返回
结构化发现结果，不负责快照发布。
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from app.services.kpi_v8.resources import normalize_text_key

_PERIOD_VOLUME = re.compile(r"(?:^|_)(\d+)_(\d+)_[0-9]{12}\.csv$", re.IGNORECASE)
_META_UNIT_TEXT = re.compile(
    r"^\s*(?:测量单元名称|测量单元|measurement\s+unit\s+name|unit\s+name)\s*[:：]\s*(.+?)\s*$",
    re.IGNORECASE,
)
_RELIABLE_VALUES = {"reliable", "true", "1", "yes"}
_EVALUATION_PERIODS = ("15", "30", "60", "5")
_DAILY_PERIOD = "1440"
_META_KEYS = {
    "reliability",
    "cause",
    "measurement_unit_name",
    "star_time",
    "startime",
    "start_time",
    "starttime",
    "end_time",
    "endtime",
    "period",
    "period_minute",
    "period_minutes",
    "测量单元名称",
    "测量单元",
    "测量开始时间",
    "测量结束时间",
    "周期",
    "周期_分钟",
    "周期分钟",
    "可靠性",
    "原因",
}
_RELIABILITY_KEYS = {"reliability", "可靠性"}
_TIME_KEYS = {"star_time", "startime", "start_time", "starttime", "end_time", "endtime", "测量开始时间", "测量结束时间"}
_PERIOD_KEYS = {"period", "period_minute", "period_minutes", "周期", "周期_分钟", "周期分钟"}


class DiscoveryFileStatus(StrEnum):
    MATCHED = "matched"
    UNIT_NAME_CONFLICT = "unit_name_conflict"
    FRAGMENT_AMBIGUITY = "fragment_ambiguity"
    UNRECOGNIZED_UNIT = "unrecognized_unit"
    IGNORED_NON_KPI = "ignored_non_kpi"
    SKIPPED_DISABLED_UNIT = "skipped_disabled_unit"
    FORMAT_ERROR = "format_error"


class DiscoveryUnitStatus(StrEnum):
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    UNIT_NAME_CONFLICT = "unit_name_conflict"
    FORMAT_ERROR = "format_error"
    NO_CANDIDATE = "no_candidate"


class DiscoveryPendingKind(StrEnum):
    UNRECOGNIZED_UNIT = "unrecognized_unit"
    UNIT_NAME_CONFLICT = "unit_name_conflict"
    FRAGMENT_AMBIGUITY = "fragment_ambiguity"
    FORMAT_ERROR = "format_error"
    METRIC_CONFLICT = "metric_conflict"
    DISCOVERED_METRIC = "discovered_metric"


@dataclass(frozen=True)
class DiscoveryUnitInput:
    """发现输入中的长期测量单元；不携带任何单元—指标关系。"""

    unit_id: str
    code: str
    name_zh: str
    name_en: str
    fragments: tuple[str, ...]
    enabled: bool = True


@dataclass(frozen=True)
class DiscoveryMetricResourceInput:
    """发现输入中的指标资源。"""

    resource_id: str
    name_zh: str
    name_en: str
    semantic_key: str
    uom_code: str | None = None
    enabled: bool = True


@dataclass(frozen=True)
class AliasInput:
    """指标资源别名；manual 别名可裁决同键资源冲突。"""

    metric_resource_id: str
    normalized_alias: str
    enabled: bool = True
    origin: str = "preset"


@dataclass(frozen=True)
class DiscoveryQuality:
    """评估选中文件的数据质量计数。"""

    total_rows: int = 0
    reliable_rows: int = 0
    invalid_rows: int = 0
    missing_rows: int = 0


@dataclass(frozen=True)
class DiscoveryError:
    code: str
    message: str


@dataclass(frozen=True)
class DiscoveryColumnConflict:
    source_column_key: str
    code: str
    raw_headers: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class DiscoveryObject:
    object_key: str
    object_name: str
    dimension_values: dict[str, str | None]
    missing_dimensions: tuple[str, ...] = ()
    source_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class DiscoveryColumn:
    source_column_key: str
    raw_header: str
    semantic_key: str
    display_unit: str | None
    matched_metric_resource_id: str | None
    match_state: str
    candidate_metric_resource_ids: tuple[str, ...] = ()
    display_only: bool = False
    source_files: tuple[str, ...] = ()
    data_status: str = "undecidable"


@dataclass(frozen=True)
class DiscoveryUnitResult:
    unit_id: str
    code: str
    name_zh: str
    name_en: str
    status: DiscoveryUnitStatus
    candidate_files: tuple[str, ...] = ()
    evaluated_files: tuple[str, ...] = ()
    evaluated_period: str | None = None
    evaluated_period_degraded: bool = False
    dimensions: tuple[str, ...] = ()
    columns: tuple[DiscoveryColumn, ...] = ()
    column_conflicts: tuple[DiscoveryColumnConflict, ...] = ()
    errors: tuple[DiscoveryError, ...] = ()
    objects: tuple[DiscoveryObject, ...] = ()
    quality: DiscoveryQuality = field(default_factory=DiscoveryQuality)


@dataclass(frozen=True)
class DiscoveryFileRecord:
    path: str
    status: DiscoveryFileStatus
    encoding: str
    encoding_fallback: bool
    unit_ids: tuple[str, ...] = ()
    unit_id: str | None = None
    csv_unit_name: str | None = None
    csv_unit_name_present: bool = False
    period: str | None = None
    volume: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class DiscoveryPending:
    kind: DiscoveryPendingKind
    path: str
    unit_ids: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class DiscoveryResult:
    task_id: str
    config_version: str
    files: tuple[DiscoveryFileRecord, ...]
    units: dict[str, DiscoveryUnitResult]
    pending: tuple[DiscoveryPending, ...]
    ignored_files: tuple[str, ...]


@dataclass(frozen=True)
class _ParsedFile:
    path: str
    text: str
    encoding: str
    encoding_fallback: bool
    header: list[str] | None
    rows: list[list[str]]
    csv_unit_name: str | None
    csv_unit_name_present: bool
    period: str | None
    volume: int | None


def _decode_text(payload: bytes) -> tuple[str, str, bool]:
    try:
        return payload.decode("utf-8-sig"), "utf-8", False
    except UnicodeDecodeError:
        try:
            return payload.decode("gb18030"), "gb18030", True
        except UnicodeDecodeError as exc:
            raise ValueError("invalid_csv_encoding") from exc


def _csv_rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text, newline="")))


def _extract_metadata_unit(
    rows: list[list[str]], header: list[str] | None, rows_after_header: list[list[str]]
) -> tuple[str | None, bool]:
    for row in rows:
        for cell in row:
            match = _META_UNIT_TEXT.fullmatch(cell)
            if match:
                value = match.group(1).strip()
                return (value, True) if value else (None, False)
    if header:
        normalized = [normalize_text_key(item) for item in header]
        metadata_names = {"measurement_unit_name", "测量单元名称", "测量单元"}
        if metadata_names.intersection(normalized):
            index = next(index for name in metadata_names if name in normalized for index in [normalized.index(name)])
            for row in rows_after_header:
                if index < len(row) and row[index].strip():
                    return row[index].strip(), True
    return None, False


def _parse_file(root: Path, path: Path) -> _ParsedFile:
    relative = path.relative_to(root).as_posix()
    match = _PERIOD_VOLUME.search(relative.lower())
    period = match.group(1) if match else None
    volume = int(match.group(2)) if match else None
    try:
        text, encoding, fallback = _decode_text(path.read_bytes())
    except ValueError as exc:
        raise ValueError(exc.args[0]) from exc
    rows = _csv_rows(text)
    header_index: int | None = None
    header: list[str] | None = None
    for index, row in enumerate(rows):
        normalized = {normalize_text_key(cell) for cell in row if cell.strip()}
        if _PERIOD_KEYS.intersection(normalized) and _TIME_KEYS.intersection(normalized):
            header_index = index
            header = row
            break
    rows_after_header = rows[header_index + 1 :] if header_index is not None else []
    unit_name, present = _extract_metadata_unit(rows, header, rows_after_header)
    return _ParsedFile(
        path=relative,
        text=text,
        encoding=encoding,
        encoding_fallback=fallback,
        header=header,
        rows=rows_after_header,
        csv_unit_name=unit_name,
        csv_unit_name_present=present,
        period=period,
        volume=volume,
    )


def _header_features(header: list[str]) -> tuple[bool, bool, int | None]:
    normalized = [normalize_text_key(item) for item in header]
    has_period = bool(_PERIOD_KEYS.intersection(normalized))
    has_time = bool(_TIME_KEYS.intersection(normalized))
    reliability_index = next((index for index, key in enumerate(normalized) if key in _RELIABILITY_KEYS), None)
    return has_period, has_time, reliability_index


def _header_conflicts(header: list[str]) -> tuple[list[DiscoveryColumnConflict], bool]:
    conflicts: list[DiscoveryColumnConflict] = []
    raw_counts: dict[str, list[str]] = {}
    normalized_groups: dict[str, set[str]] = {}
    for raw in header:
        raw_counts.setdefault(raw, []).append(raw)
        normalized_groups.setdefault(normalize_text_key(raw), set()).add(raw)

    for raw, values in raw_counts.items():
        if len(values) > 1:
            conflicts.append(
                DiscoveryColumnConflict(
                    source_column_key=normalize_text_key(raw),
                    code="duplicate_column",
                    raw_headers=tuple(values),
                    message="表头存在重复列名",
                )
            )
    for key, values in normalized_groups.items():
        if len(values) > 1:
            conflicts.append(
                DiscoveryColumnConflict(
                    source_column_key=key,
                    code="semantic_key_collision",
                    raw_headers=tuple(sorted(values)),
                    message="不同表头规范化后发生碰撞",
                )
            )
    return conflicts, bool(conflicts)


def _build_columns(header: list[str]) -> tuple[list[str], list[str]]:
    normalized = [normalize_text_key(item) for item in header]
    conflicts, _ = _header_conflicts(header)
    conflict_keys = {item.source_column_key for item in conflicts}
    period_index = next((index for index, key in enumerate(normalized) if key in _PERIOD_KEYS), None)
    metric_start = period_index + 1 if period_index is not None else len(header)
    metric_keys: list[str] = []
    seen: set[str] = set()
    for index, (_raw, key) in enumerate(zip(header, normalized, strict=True)):
        if index < metric_start or key in _META_KEYS or key in conflict_keys or key in seen:
            continue
        metric_keys.append(key)
        seen.add(key)
    reliability_index = next((index for index, key in enumerate(normalized) if key in _RELIABILITY_KEYS), None)
    dimensions: list[str] = []
    if reliability_index is not None:
        seen_dimensions: set[str] = set()
        for index, key in enumerate(normalized[:reliability_index]):
            if index > 0 and key not in _META_KEYS and key not in seen_dimensions:
                dimensions.append(key)
                seen_dimensions.add(key)
    return dimensions, metric_keys


def _object_identity(
    dimensions: list[str], row: list[str], header: list[str]
) -> tuple[str, dict[str, str | None], tuple[str, ...]]:
    normalized = [normalize_text_key(item) for item in header]
    values: dict[str, str | None] = {}
    missing: list[str] = []
    for dimension in dimensions:
        index = normalized.index(dimension)
        value = row[index].strip() if index < len(row) else ""
        if not value:
            values[dimension] = None
            missing.append(dimension)
        else:
            values[dimension] = value
    key = "|".join(
        f"{name}={normalize_text_key(value) if value else '__missing__'}" for name, value in sorted(values.items())
    )
    return key, values, tuple(missing)


def _row_quality(row: list[str], reliability_index: int | None) -> str:
    if reliability_index is None or reliability_index >= len(row):
        return "invalid"
    value = normalize_text_key(row[reliability_index])
    if not value:
        return "missing"
    return "reliable" if value in _RELIABLE_VALUES else "invalid"


def _has_numeric_value(row: list[str], header: list[str], source_column_key: str) -> bool | None:
    normalized = [normalize_text_key(item) for item in header]
    if source_column_key not in normalized:
        return None
    index = normalized.index(source_column_key)
    if index >= len(row):
        return None
    raw = row[index].strip()
    if not raw:
        return False
    try:
        float(raw.replace(",", ""))
    except ValueError:
        return False
    return True


def _match_resources(
    semantic_key: str,
    metric_resources: tuple[DiscoveryMetricResourceInput, ...],
    aliases: tuple[AliasInput, ...],
) -> tuple[str | None, tuple[str, ...], str]:
    enabled = [item for item in metric_resources if item.enabled]
    english: dict[str, set[str]] = {}
    chinese: dict[str, set[str]] = {}
    alias_map: dict[str, set[str]] = {}
    manual_alias_map: dict[str, set[str]] = {}
    for item in enabled:
        english.setdefault(normalize_text_key(item.name_en), set()).add(item.resource_id)
        if item.name_zh:
            chinese.setdefault(normalize_text_key(item.name_zh), set()).add(item.resource_id)
    for item in aliases:
        if not item.enabled:
            continue
        normalized = normalize_text_key(item.normalized_alias)
        if item.origin == "manual":
            manual_alias_map.setdefault(normalized, set()).add(item.metric_resource_id)
        else:
            alias_map.setdefault(normalized, set()).add(item.metric_resource_id)

    manual_ids = tuple(sorted(manual_alias_map.get(semantic_key, set())))
    if manual_ids:
        return (manual_ids[0], manual_ids, "matched") if len(manual_ids) == 1 else (None, manual_ids, "conflict")

    ordered_ids: list[str] = []
    for mapping in (english, chinese, alias_map):
        for resource_id in sorted(mapping.get(semantic_key, set())):
            if resource_id not in ordered_ids:
                ordered_ids.append(resource_id)
    ids = tuple(ordered_ids)
    if not ids:
        return None, (), "discovered"
    return (ids[0], ids, "matched") if len(ids) == 1 else (None, ids, "conflict")


def _select_files(files: list[_ParsedFile]) -> tuple[list[_ParsedFile], str | None, bool]:
    by_period: dict[str, list[_ParsedFile]] = {}
    for item in files:
        if item.volume != 0 or item.period is None:
            continue
        by_period.setdefault(item.period, []).append(item)
    for period in _EVALUATION_PERIODS:
        selected = by_period.get(period, [])
        if selected:
            return sorted(selected, key=lambda item: item.path), f"{period}m", False
    if set(by_period) == {_DAILY_PERIOD}:
        return sorted(by_period[_DAILY_PERIOD], key=lambda item: item.path), f"{_DAILY_PERIOD}m", True
    fallback = [item for item in files if item.volume == 0]
    return sorted(fallback, key=lambda item: item.path), None, False


def _unit_column_result(
    columns: list[tuple[str, str]],
    candidate_files: list[_ParsedFile],
    selected_files: list[_ParsedFile],
    *,
    reliability_error: bool,
    metric_resources: tuple[DiscoveryMetricResourceInput, ...],
    aliases: tuple[AliasInput, ...],
) -> list[DiscoveryColumn]:
    selected_headers = [item.header for item in selected_files if item.header is not None]
    results: list[DiscoveryColumn] = []
    for raw_header, key in columns:
        resource_id, candidates, state = _match_resources(key, metric_resources, aliases)
        resource = next((item for item in metric_resources if item.resource_id == resource_id), None)
        all_sources = tuple(
            item.path
            for item in candidate_files
            if item.header is not None and key in {normalize_text_key(name) for name in item.header}
        )
        if reliability_error:
            status = "undecidable"
        elif not selected_headers or all(
            key not in {normalize_text_key(name) for name in header} for header in selected_headers
        ):
            status = "out_of_evaluated_period"
        else:
            values: list[bool] = []
            for item in selected_files:
                if item.header is None or key not in {normalize_text_key(name) for name in item.header}:
                    continue
                for row in item.rows:
                    value = _has_numeric_value(row, item.header, key)
                    if value is not None:
                        values.append(value)
            if values and all(values):
                status = "with_data"
            elif values and any(values):
                status = "partial_data"
            elif values:
                status = "no_data"
            else:
                status = "no_data"
        results.append(
            DiscoveryColumn(
                source_column_key=key,
                raw_header=raw_header,
                semantic_key=key,
                display_unit=resource.uom_code if resource else None,
                matched_metric_resource_id=resource_id,
                match_state=state,
                candidate_metric_resource_ids=candidates,
                display_only=state == "discovered",
                source_files=all_sources,
                data_status=status,
            )
        )
    return results


def discover_task(
    root: Path,
    *,
    task_id: str,
    units: list[DiscoveryUnitInput],
    metric_resources: list[DiscoveryMetricResourceInput] | None = None,
    aliases: list[AliasInput] | None = None,
    config_version: str = "",
) -> DiscoveryResult:
    """执行任务发现；输入只读，输出结构可被快照序列化。"""
    root = root.resolve()
    metric_resources_tuple = tuple(metric_resources or ())
    aliases_tuple = tuple(aliases or ())
    file_records: list[DiscoveryFileRecord] = []
    parsed_by_path: dict[str, _ParsedFile] = {}
    pending: list[DiscoveryPending] = []
    candidates: dict[str, list[_ParsedFile]] = {unit.unit_id: [] for unit in units if unit.enabled}

    csv_paths = sorted(path for path in root.rglob("*.csv") if path.is_file())
    for path in csv_paths:
        try:
            parsed = _parse_file(root, path)
        except ValueError as exc:
            relative = path.relative_to(root).as_posix()
            record = DiscoveryFileRecord(
                path=relative,
                status=DiscoveryFileStatus.FORMAT_ERROR,
                encoding="unknown",
                encoding_fallback=False,
                reason=exc.args[0],
            )
            file_records.append(record)
            pending.append(
                DiscoveryPending(
                    kind=DiscoveryPendingKind.FORMAT_ERROR,
                    path=relative,
                    detail=exc.args[0],
                )
            )
            continue

        parsed_by_path[parsed.path] = parsed
        has_period, has_time, _ = _header_features(parsed.header) if parsed.header is not None else (False, False, None)
        enabled_matches = [
            unit
            for unit in units
            if unit.enabled and any(_matches_fragment(parsed.path, fragment) for fragment in unit.fragments)
        ]
        disabled_matches = [
            unit
            for unit in units
            if not unit.enabled and any(_matches_fragment(parsed.path, fragment) for fragment in unit.fragments)
        ]
        if disabled_matches and not enabled_matches:
            unit = sorted(disabled_matches, key=lambda item: item.unit_id)[0]
            file_records.append(
                DiscoveryFileRecord(
                    path=parsed.path,
                    status=DiscoveryFileStatus.SKIPPED_DISABLED_UNIT,
                    encoding=parsed.encoding,
                    encoding_fallback=parsed.encoding_fallback,
                    unit_ids=(unit.unit_id,),
                    unit_id=unit.unit_id,
                    csv_unit_name=parsed.csv_unit_name,
                    csv_unit_name_present=parsed.csv_unit_name_present,
                    period=parsed.period,
                    volume=parsed.volume,
                    reason="unit_disabled",
                )
            )
            continue
        if len(enabled_matches) > 1:
            unit_ids = tuple(sorted(unit.unit_id for unit in enabled_matches))
            file_records.append(
                DiscoveryFileRecord(
                    path=parsed.path,
                    status=DiscoveryFileStatus.FRAGMENT_AMBIGUITY,
                    encoding=parsed.encoding,
                    encoding_fallback=parsed.encoding_fallback,
                    unit_ids=unit_ids,
                    csv_unit_name=parsed.csv_unit_name,
                    csv_unit_name_present=parsed.csv_unit_name_present,
                    period=parsed.period,
                    volume=parsed.volume,
                    reason="fragment_ambiguity",
                )
            )
            pending.append(
                DiscoveryPending(
                    kind=DiscoveryPendingKind.FRAGMENT_AMBIGUITY,
                    path=parsed.path,
                    unit_ids=unit_ids,
                    detail="文件片段命中多个启用测量单元",
                )
            )
            continue
        if not enabled_matches:
            if has_period and has_time:
                status = DiscoveryFileStatus.UNRECOGNIZED_UNIT
                reason = "no_matching_enabled_unit"
                pending.append(
                    DiscoveryPending(
                        kind=DiscoveryPendingKind.UNRECOGNIZED_UNIT,
                        path=parsed.path,
                        detail="具备 KPI 结构但未命中启用测量单元",
                    )
                )
            else:
                status = DiscoveryFileStatus.IGNORED_NON_KPI
                reason = "non_kpi_structure"
            file_records.append(
                DiscoveryFileRecord(
                    path=parsed.path,
                    status=status,
                    encoding=parsed.encoding,
                    encoding_fallback=parsed.encoding_fallback,
                    csv_unit_name=parsed.csv_unit_name,
                    csv_unit_name_present=parsed.csv_unit_name_present,
                    period=parsed.period,
                    volume=parsed.volume,
                    reason=reason,
                )
            )
            if status == DiscoveryFileStatus.IGNORED_NON_KPI:
                pass
            continue

        unit = enabled_matches[0]
        unit_name_conflict = (
            parsed.csv_unit_name_present
            and parsed.csv_unit_name is not None
            and normalize_text_key(parsed.csv_unit_name) != normalize_text_key(unit.name_en)
        )
        if unit_name_conflict:
            status = DiscoveryFileStatus.UNIT_NAME_CONFLICT
            reason = "csv_unit_name_mismatch"
            pending.append(
                DiscoveryPending(
                    kind=DiscoveryPendingKind.UNIT_NAME_CONFLICT,
                    path=parsed.path,
                    unit_ids=(unit.unit_id,),
                    detail=f"CSV 内单元名 {parsed.csv_unit_name} 与片段命中单元不一致",
                )
            )
        else:
            candidates[unit.unit_id].append(parsed)
            status = DiscoveryFileStatus.MATCHED
            reason = None
        file_records.append(
            DiscoveryFileRecord(
                path=parsed.path,
                status=status,
                encoding=parsed.encoding,
                encoding_fallback=parsed.encoding_fallback,
                unit_ids=(unit.unit_id,),
                unit_id=unit.unit_id,
                csv_unit_name=parsed.csv_unit_name,
                csv_unit_name_present=parsed.csv_unit_name_present,
                period=parsed.period,
                volume=parsed.volume,
                reason=reason,
            )
        )

    unit_results: dict[str, DiscoveryUnitResult] = {}
    ambiguous_unit_ids = {item.unit_ids for item in pending if item.kind == DiscoveryPendingKind.FRAGMENT_AMBIGUITY}
    for unit in units:
        if not unit.enabled:
            continue
        if any(unit.unit_id in item for item in ambiguous_unit_ids):
            unit_results[unit.unit_id] = DiscoveryUnitResult(
                unit_id=unit.unit_id,
                code=unit.code,
                name_zh=unit.name_zh,
                name_en=unit.name_en,
                status=DiscoveryUnitStatus.AMBIGUOUS,
            )
            continue
        unit_files = candidates.get(unit.unit_id, [])
        conflict_files = [
            record
            for record in file_records
            if record.unit_id == unit.unit_id and record.status == DiscoveryFileStatus.UNIT_NAME_CONFLICT
        ]
        if conflict_files:
            unit_results[unit.unit_id] = DiscoveryUnitResult(
                unit_id=unit.unit_id,
                code=unit.code,
                name_zh=unit.name_zh,
                name_en=unit.name_en,
                status=DiscoveryUnitStatus.UNIT_NAME_CONFLICT,
                candidate_files=tuple(sorted(record.path for record in conflict_files)),
            )
            continue

        valid_files: list[_ParsedFile] = []
        errors: list[DiscoveryError] = []
        conflicts: list[DiscoveryColumnConflict] = []
        conflict_keys: set[str] = set()
        raw_metric_columns: list[tuple[str, str]] = []
        seen_metrics: set[str] = set()
        dimension_sets: list[list[str]] = []
        reliability_error = False

        for parsed in unit_files:
            if parsed.header is None:
                errors.append(DiscoveryError(code="invalid_csv_header", message="CSV 缺少 KPI 表头"))
                continue
            has_period, has_time, reliability_index = _header_features(parsed.header)
            if not (has_period and has_time):
                errors.append(DiscoveryError(code="non_kpi_structure", message="CSV 缺少周期列或时间列"))
                continue
            file_conflicts, has_conflict = _header_conflicts(parsed.header)
            conflicts.extend(file_conflicts)
            conflict_keys.update(item.source_column_key for item in file_conflicts)
            if has_conflict:
                errors.append(DiscoveryError(code="header_column_conflict", message="表头存在重复列或规范化碰撞"))
            if reliability_index is None:
                reliability_error = True
                errors.append(
                    DiscoveryError(code="reliability_column_missing", message="表头缺少 Reliability 维度结束标记")
                )
            dimensions, metric_keys = _build_columns(parsed.header)
            dimension_sets.append(dimensions)
            normalized = [normalize_text_key(item) for item in parsed.header]
            for key in metric_keys:
                raw = next(parsed.header[index] for index, item in enumerate(normalized) if item == key)
                if key not in seen_metrics:
                    raw_metric_columns.append((raw, key))
                    seen_metrics.add(key)
            valid_files.append(parsed)

        selected, evaluated_period, degraded = _select_files(unit_files)
        source_files = [parsed.path for parsed in selected]
        objects_by_key: dict[str, dict[str, Any]] = {}
        quality = DiscoveryQuality()
        for parsed in selected:
            if parsed.header is None:
                continue
            _, _, reliability_index = _header_features(parsed.header)
            dimensions = next((item for item in dimension_sets if item), [])
            if reliability_index is None:
                for _ in parsed.rows:
                    quality = DiscoveryQuality(total_rows=quality.total_rows + 1)
                continue
            for row in parsed.rows:
                if len(row) != len(parsed.header):
                    quality = DiscoveryQuality(
                        total_rows=quality.total_rows + 1,
                        reliable_rows=quality.reliable_rows,
                        invalid_rows=quality.invalid_rows + 1,
                        missing_rows=quality.missing_rows,
                    )
                    continue
                quality_type = _row_quality(row, reliability_index)
                quality = DiscoveryQuality(
                    total_rows=quality.total_rows + 1,
                    reliable_rows=quality.reliable_rows + (quality_type == "reliable"),
                    invalid_rows=quality.invalid_rows + (quality_type == "invalid"),
                    missing_rows=quality.missing_rows + (quality_type == "missing"),
                )
                key, values, missing = _object_identity(dimensions, row, parsed.header)
                current = objects_by_key.setdefault(
                    key,
                    {
                        "object_key": key,
                        "object_name": ",".join(value or "缺失" for _, value in sorted(values.items()))
                        or "全部维度缺失",
                        "dimension_values": values,
                        "missing_dimensions": set(missing),
                        "source_files": set(),
                    },
                )
                current["missing_dimensions"].update(missing)
                current["source_files"].add(parsed.path)

        merged_dimensions = list(dict.fromkeys(key for item in dimension_sets for key in item))
        columns = _unit_column_result(
            raw_metric_columns,
            valid_files,
            selected,
            reliability_error=reliability_error,
            metric_resources=metric_resources_tuple,
            aliases=aliases_tuple,
        )
        for column in columns:
            if column.match_state == "conflict":
                pending.append(
                    DiscoveryPending(
                        kind=DiscoveryPendingKind.METRIC_CONFLICT,
                        path=unit_files[0].path if unit_files else "",
                        unit_ids=(unit.unit_id,),
                        detail=column.source_column_key,
                    )
                )
            elif column.match_state == "discovered":
                pending.append(
                    DiscoveryPending(
                        kind=DiscoveryPendingKind.DISCOVERED_METRIC,
                        path=unit_files[0].path if unit_files else "",
                        unit_ids=(unit.unit_id,),
                        detail=column.source_column_key,
                    )
                )
        status = DiscoveryUnitStatus.MATCHED
        if conflicts or errors:
            status = DiscoveryUnitStatus.FORMAT_ERROR
        unit_results[unit.unit_id] = DiscoveryUnitResult(
            unit_id=unit.unit_id,
            code=unit.code,
            name_zh=unit.name_zh,
            name_en=unit.name_en,
            status=status,
            candidate_files=tuple(sorted(parsed.path for parsed in unit_files)),
            evaluated_files=tuple(source_files),
            evaluated_period=evaluated_period,
            evaluated_period_degraded=degraded,
            dimensions=tuple(merged_dimensions),
            columns=tuple(columns),
            column_conflicts=tuple(sorted(conflicts, key=lambda item: (item.source_column_key, item.code))),
            errors=tuple(errors),
            objects=tuple(
                DiscoveryObject(
                    object_key=item["object_key"],
                    object_name=item["object_name"],
                    dimension_values=dict(sorted(item["dimension_values"].items())),
                    missing_dimensions=tuple(sorted(item["missing_dimensions"])),
                    source_files=tuple(sorted(item["source_files"])),
                )
                for item in sorted(objects_by_key.values(), key=lambda item: item["object_key"])
            ),
            quality=quality,
        )

    for result in unit_results.values():
        if result.status == DiscoveryUnitStatus.FORMAT_ERROR:
            pending.append(
                DiscoveryPending(
                    kind=DiscoveryPendingKind.FORMAT_ERROR,
                    path=result.candidate_files[0] if result.candidate_files else "",
                    unit_ids=(result.unit_id,),
                    detail="；".join(item.message for item in result.errors) or "单元文件格式错误",
                )
            )
    ignored_files = tuple(
        record.path for record in file_records if record.status == DiscoveryFileStatus.IGNORED_NON_KPI
    )
    return DiscoveryResult(
        task_id=task_id,
        config_version=config_version,
        files=tuple(file_records),
        units=unit_results,
        pending=tuple(pending),
        ignored_files=ignored_files,
    )


def _matches_fragment(path: str, fragment: str) -> bool:
    """按下划线分词匹配，允许数字设备前缀并要求片段后是周期/文件边界。"""
    filename = path.rsplit("/", 1)[-1]
    fragment_tokens = tuple(normalize_text_key(fragment).split("_"))
    if not fragment_tokens:
        return False
    path_tokens = tuple(normalize_text_key(filename).split("_"))
    window = len(fragment_tokens)
    for index in range(len(path_tokens) - window + 1):
        if path_tokens[index : index + window] != fragment_tokens:
            continue
        if index > 0 and not any(char.isdigit() for char in path_tokens[index - 1]):
            continue
        end = index + window
        if end < len(path_tokens) and not path_tokens[end].isdigit():
            continue
        return True
    return False
