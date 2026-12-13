"""KPI 文件发现、状态机与单元归属（FR-006/007/016/023）。

该模块只负责把一个文件归入确定结果，不写数据库、不生成巡检结果。
长期资产通过 :class:`UnitMatcherProtocol` 注入，保持解析层与仓储层解耦。
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core.encoding import read_text_with_fallback
from app.models.kpi import FileOutcome
from app.services.kpi.formats import ResolvedFormatSpec
from app.services.kpi.normalization import normalize_name

_FILE_NAME_RE = re.compile(
    r"^(?P<name>.+)_(?P<period>\d+)_(?P<fragment>\d+)_(?P<ts>\d{8,14})\.csv$",
    re.IGNORECASE,
)
_FRAGMENT_RE = re.compile(r"^(?:\d+|0\d+)$")
_PERIOD_PRIORITY = (15, 5, 30, 1440)


@dataclass(frozen=True, slots=True)
class ParsedFileName:
    name: str
    period_minutes: int
    fragment: int
    timestamp: str

    @property
    def unit_hint(self) -> str:
        stem = _FILE_NAME_RE.match(self.name.lower())
        raw = stem.group("name") if stem else self.name
        raw = re.sub(r"^(?:ne|node)?\d+_", "", raw, flags=re.IGNORECASE)
        return raw.replace("_", " ").strip()


@dataclass(frozen=True, slots=True)
class UnitAsset:
    """文件发现阶段需要的最小单元资产。"""

    unit_id: str
    unit_code: str
    name_en: str
    enabled: bool
    network_element_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FileDiscovery:
    """单个文件的冻结发现结果。"""

    path: str
    outcome: FileOutcome
    unit_id: str | None = None
    unit_code: str | None = None
    unit_name: str | None = None
    candidate_name: str | None = None
    period_minutes: int | None = None
    fragment: int | None = None
    excluded_reason: str | None = None


@dataclass(slots=True)
class FileDiscoveryResult:
    """一次任务文件发现结果。"""

    files: list[FileDiscovery]
    selected_periods: dict[str, int]
    candidates: list[str]


class UnitMatcherProtocol(Protocol):
    """长期资产匹配协议；由仓储层实现。"""

    def resolve(self, name_norm: str, ne_type: str) -> tuple[str, UnitAsset | None]:
        """返回归属结果与资产；结果字符串必须与 FileOutcome 值一致。"""


def parse_file_name(path: str) -> ParsedFileName | None:
    """解析 ``xxx_15_0_202612140900.csv`` 形式的 KPI 文件名。"""
    normalized = Path(path).as_posix()
    match = _FILE_NAME_RE.fullmatch(Path(normalized).name)
    if not match:
        return None
    period = int(match.group("period"))
    fragment = int(match.group("fragment"))
    if period <= 0 or fragment < 0:
        return None
    return ParsedFileName(match.group("name"), period, fragment, match.group("ts"))


def _display_name(raw: str) -> str:
    current = raw.strip()
    quotes = {'"', "'", "“", "‘"}
    if len(current) >= 2 and current[0] in quotes and current[-1] in quotes:
        current = current[1:-1].strip()
    return current


def _meta_value(rows: list[list[str]], texts: tuple[str, ...]) -> str | None:
    """读取 ``KEY:VALUE`` / ``KEY,VALUE`` 单元格中的元数据值。"""
    normalized_texts = {text.strip().casefold(): text.strip() for text in texts}
    for row in rows:
        for cell in row:
            lowered = cell.strip().casefold()
            for key in normalized_texts:
                if lowered == key:
                    return None
                for separator in (":", "：", ",", "，"):
                    prefix = f"{key}{separator}"
                    if lowered.startswith(prefix):
                        return _display_name(cell.strip()[len(prefix) :])
    return None


def _unit_name_from_header(rows: list[list[str]], spec: ResolvedFormatSpec) -> str | None:
    """兼容首列声明单元名、数据行携带单元名的运行时导出。"""
    if not rows:
        return None
    header = rows[0]
    if len(header) >= 2 and any(spec.matches_unit_name_line(cell) for cell in header):
        for cell in header[1:]:
            if cell.strip():
                return _display_name(cell)
    for row in rows[1:]:
        if row and row[0].strip() and any(spec.matches_unit_name_line(cell) for cell in row[:1]):
            return _display_name(row[0])
    return None


def _read_rows(path: Path) -> tuple[list[list[str]], bool]:
    text, fallback = read_text_with_fallback(path)
    reader = csv.reader(io.StringIO(text, newline=""))
    rows = [row for row in reader if row]
    return rows, fallback


def _period(rows: list[list[str]], spec: ResolvedFormatSpec) -> int | None:
    for header_index, header in enumerate(rows):
        column = next(
            (index for index, cell in enumerate(header) if spec.matches_period_column(cell)),
            None,
        )
        if column is None:
            continue
        for row in rows[header_index + 1 :]:
            if column >= len(row):
                continue
            try:
                value = int(row[column])
            except ValueError:
                continue
            if value > 0:
                return value
    return None


def discover_files(
    *,
    data_dir: Path,
    paths: list[str],
    ne_type: str,
    formats: ResolvedFormatSpec,
    matcher: UnitMatcherProtocol,
) -> FileDiscoveryResult:
    """把任务相对路径下的所有候选文件归入固定状态，不中断任务。"""
    parsed_names: dict[str, ParsedFileName] = {}
    read_results: dict[str, tuple[list[list[str]], bool]] = {}
    pre_results: dict[str, FileDiscovery] = {}
    asset_names: dict[str, str] = {}

    for path in sorted({Path(item).as_posix() for item in paths}):
        parsed = parse_file_name(path)
        parsed_names[path] = parsed
        if parsed is None:
            pre_results[path] = FileDiscovery(path=path, outcome=FileOutcome.UNRECOGNIZED)
            continue
        try:
            rows, fallback = _read_rows(data_dir / path)
        except Exception:
            pre_results[path] = FileDiscovery(path=path, outcome=FileOutcome.FORMAT_ERROR)
            continue
        read_results[path] = (rows, fallback)

        ne = _meta_value(rows, formats.ne_type_texts)
        if ne is not None and ne.casefold() != ne_type.casefold():
            pre_results[path] = FileDiscovery(
                path=path,
                outcome=FileOutcome.NE_TYPE_MISMATCH,
                period_minutes=parsed.period_minutes if parsed else None,
                fragment=parsed.fragment if parsed else None,
            )
            continue

        period = _period(rows, formats)
        if period is None:
            pre_results[path] = FileDiscovery(
                path=path,
                outcome=FileOutcome.FORMAT_ERROR,
                period_minutes=parsed.period_minutes if parsed else None,
                fragment=parsed.fragment if parsed else None,
            )
            continue

        raw_name = _meta_value(rows, formats.unit_name_texts)
        if raw_name is None:
            raw_name = _unit_name_from_header(rows, formats)
        if raw_name is None and parsed is not None:
            raw_name = parsed.unit_hint
        if not raw_name:
            pre_results[path] = FileDiscovery(
                path=path,
                outcome=FileOutcome.UNRECOGNIZED,
                period_minutes=period,
                fragment=parsed.fragment if parsed else None,
            )
            continue

        asset_names[path] = raw_name

    by_norm: dict[str, list[str]] = defaultdict(list)
    display_names: dict[str, str] = {}
    original_norms: dict[str, str] = {}
    for path, raw_name in asset_names.items():
        norm = normalize_name(raw_name)
        original_norms[path] = norm
        display_names.setdefault(norm, _display_name(raw_name))
        by_norm[norm].append(path)

    unit_assets: dict[str, UnitAsset | None] = {}
    outcomes: dict[str, FileOutcome] = {}
    for norm, group in by_norm.items():
        outcome, asset = matcher.resolve(norm, ne_type)
        unit_assets[norm] = asset
        for path in group:
            outcomes[path] = FileOutcome(outcome)

    period_candidates: dict[str, set[int]] = defaultdict(set)
    for norm, group in by_norm.items():
        if outcomes[group[0]] != FileOutcome.MATCHED:
            continue
        for path in group:
            parsed = parsed_names[path]
            if parsed is not None and parsed.fragment == 0:
                period_candidates[norm].add(parsed.period_minutes)

    selected_periods: dict[str, int] = {}
    for norm, periods in period_candidates.items():
        for priority in _PERIOD_PRIORITY:
            if priority in periods:
                selected_periods[norm] = priority
                break

    results = list(pre_results.values())
    for path in sorted(asset_names):
        raw_name = asset_names[path]
        norm = normalize_name(raw_name)
        parsed = parsed_names[path]
        asset = unit_assets[norm]
        outcome = outcomes[path]
        excluded_reason: str | None = None
        if outcome is FileOutcome.MATCHED and parsed is not None:
            if parsed.fragment != 0:
                excluded_reason = "other_fragment"
            elif norm not in selected_periods or parsed.period_minutes != selected_periods[norm]:
                excluded_reason = "other_period"
        results.append(
            FileDiscovery(
                path=path,
                outcome=outcome,
                unit_id=asset.unit_id if asset is not None else None,
                unit_code=asset.unit_code if asset is not None else None,
                unit_name=raw_name if asset is not None else None,
                candidate_name=None if asset is not None else display_names[norm],
                period_minutes=parsed.period_minutes if parsed else None,
                fragment=parsed.fragment if parsed else None,
                excluded_reason=excluded_reason,
            )
        )

    return FileDiscoveryResult(
        files=sorted(results, key=lambda item: item.path),
        selected_periods=selected_periods,
        candidates=sorted(
            {display_names[norm] for norm in by_norm if outcomes[by_norm[norm][0]] is FileOutcome.PENDING_CANDIDATE}
        ),
    )


__all__ = [
    "FileDiscovery",
    "FileDiscoveryResult",
    "FileOutcome",
    "ParsedFileName",
    "UnitAsset",
    "UnitMatcherProtocol",
    "discover_files",
    "parse_file_name",
]
