"""KPI 任务快照服务：冻结文件发现、候选与长期指标定义。

服务只做四件事：按任务网元类型解析格式；把所有 KPI 文件归入稳定状态；
去重登记候选与指标；把本轮判定输入冻结为 ``snapshot.json``。
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.encoding import read_text_with_fallback
from app.models.db import (
    KpiMetric,
    KpiMetricNameLookup,
    KpiMetricThreshold,
    KpiThresholdAudit,
    KpiUnit,
    KpiUnitCandidate,
    session_factory,
)
from app.models.kpi import (
    FileOutcome,
    KpiSnapshotCounts,
    KpiTaskSnapshot,
    KpiTaskSummary,
    KpiTaskSummaryUnit,
    KpiThreshold,
    KpiUnitFile,
    KpiUnitResult,
    KpiUnitSnapshot,
    MetricStatus,
    TaskKpiStatus,
)
from app.models.kpi import (
    KpiMetric as KpiMetricModel,
)
from app.models.kpi import (
    KpiTag as KpiTagModel,
)
from app.services.kpi.candidates import CandidateOccurrence, upsert_candidates
from app.services.kpi.files import (
    FileDiscoveryResult,
    UnitAsset,
    discover_files,
)
from app.services.kpi.formats import load_formats
from app.services.kpi.normalization import normalize_column_name, normalize_name
from app.services.kpi.semantic_thresholds import (
    SemanticThresholdBundle,
    load_semantic_thresholds,
)

RULE_VERSION = "10.1.0"
SNAPSHOT_FILE_NAME = "snapshot.json"
_RESULTS_DIR_NAME = "kpi/results"
_SUMMARY_FILE_NAME = "kpi/summary.json"


class _DatabaseUnitMatcher:
    """从长期资产构造文件归属匹配器；一次加载本轮任务所需全集。"""

    def __init__(self, session) -> None:
        self._units_by_norm: dict[str, KpiUnit] = {}
        self._candidates: dict[str, KpiUnitCandidate] = {}
        units = session.scalars(select(KpiUnit).options(selectinload(KpiUnit.aliases))).unique().all()
        for unit in units:
            self._units_by_norm[normalize_name(unit.name_en)] = unit
            for alias in unit.aliases:
                self._units_by_norm[normalize_name(alias.name_norm)] = unit
        for candidate in session.scalars(select(KpiUnitCandidate)).all():
            self._candidates[candidate.name_norm] = candidate

    def resolve(self, name_norm: str, ne_type: str) -> tuple[str, UnitAsset | None]:
        unit = self._units_by_norm.get(name_norm)
        if unit is not None:
            asset = UnitAsset(
                unit_id=unit.unit_id,
                unit_code=unit.unit_code,
                name_en=unit.name_en,
                enabled=unit.enabled,
                network_element_types=tuple(unit.network_element_types),
            )
            if ne_type.upper() not in {item.upper() for item in asset.network_element_types}:
                return FileOutcome.UNIT_OUT_OF_SCOPE.value, asset
            if not asset.enabled:
                return FileOutcome.UNIT_DISABLED.value, asset
            return FileOutcome.MATCHED.value, asset
        candidate = self._candidates.get(name_norm)
        if candidate is not None:
            if candidate.status == "ignored":
                return FileOutcome.IGNORED_UNIT.value, None
            if candidate.unit_id is not None:
                merged = next(
                    (item for item in self._units_by_norm.values() if item.unit_id == candidate.unit_id), None
                )
                if merged is not None:
                    return self.resolve(normalize_name(merged.name_en), ne_type)
        return FileOutcome.PENDING_CANDIDATE.value, None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _unit_code(value: str) -> str:
    return value.replace("-", "_").replace(".", "_")


def _extract_unit_text(column_name: str) -> str | None:
    match = re.search(r"[（(]([^（）()]+)[）)]\s*$", column_name.strip())
    return match.group(1).strip() if match else None


def _read_rows(path: Path) -> list[list[str]]:
    text, _ = read_text_with_fallback(path)
    return [row for row in csv.reader(io.StringIO(text, newline="")) if row]


def _metric_column_indexes(rows: list[list[str]], resolved) -> tuple[int, list[int]]:
    header_index = next(
        (row_index for row_index, row in enumerate(rows) if any(resolved.matches_period_column(cell) for cell in row)),
        None,
    )
    if header_index is None:
        return -1, []
    header = rows[header_index]
    period_index = next((index for index, cell in enumerate(header) if resolved.matches_period_column(cell)), None)
    if period_index is None:
        return -1, []
    metric_indexes: list[int] = []
    seen: set[str] = set()
    for index in range(period_index + 1, len(header)):
        column_name = header[index].strip()
        norm = normalize_column_name(column_name)
        if not column_name or norm in seen or resolved.is_quality_column(column_name):
            continue
        seen.add(norm)
        metric_indexes.append(index)
    return header_index, metric_indexes


def _ensure_semantic_threshold(
    session: Session,
    row: KpiMetric,
    bundle: SemanticThresholdBundle,
    deleted_metric_ids: set[str],
) -> None:
    """给语义明确且未被人工意图占用的指标补默认阈值；已有阈值绝不覆盖。"""
    if row.threshold is not None or row.ignored or row.metric_id in deleted_metric_ids:
        return
    semantic = bundle.match(row.column_name)
    if semantic is None:
        return
    threshold = KpiMetricThreshold(
        metric_id=row.metric_id,
        comparison=semantic.comparison.value,
        warn_value=semantic.warn_value,
        fail_value=semantic.fail_value,
        revision=1,
        updated_by=semantic.actor,
        updated_at=_utc_now(),
        metric=row,
    )
    row.threshold = threshold
    session.add(threshold)
    session.add(
        KpiThresholdAudit(
            audit_id=f"audit_{uuid.uuid4().hex}",
            metric_id=row.metric_id,
            before=None,
            after=KpiThreshold(
                comparison=semantic.comparison.value,
                warn_value=semantic.warn_value,
                fail_value=semantic.fail_value,
                revision=1,
            ).model_dump(mode="json"),
            actor=semantic.actor,
            created_at=threshold.updated_at,
        )
    )


def _upsert_metrics(
    *,
    task_id: str,
    data_dir: Path,
    snapshot: FileDiscoveryResult,
    ne_type: str,
    resolved,
    units_by_code: dict[str, KpiUnit],
) -> tuple[int, dict[str, list[KpiMetricModel]]]:
    """登记选中文件中的指标列；返回新增数量与快照内指标列表。"""
    now = _utc_now()
    paths_by_unit: dict[str, list[str]] = defaultdict(list)
    for file in snapshot.files:
        if file.outcome is FileOutcome.MATCHED and file.unit_code and file.excluded_reason is None:
            paths_by_unit[file.unit_code].append(file.path)

    with session_factory() as session:
        lookup_rows = session.scalars(select(KpiMetricNameLookup)).all()
        lookup_by_norm = {normalize_column_name(row.name_en): row for row in lookup_rows}
        metric_rows = (
            session.scalars(select(KpiMetric).options(selectinload(KpiMetric.threshold), selectinload(KpiMetric.tags)))
            .unique()
            .all()
        )
        metrics_by_key = {(row.unit_id, row.column_norm): row for row in metric_rows}
        audit_rows = session.execute(select(KpiThresholdAudit.metric_id, KpiThresholdAudit.after)).all()
        deleted_metric_ids = {row.metric_id for row in audit_rows if row.after is None}
        semantic_thresholds = load_semantic_thresholds()
        tags_by_metric: dict[str, list[KpiTagModel]] = defaultdict(list)
        for row in metric_rows:
            tags_by_metric[row.metric_id] = [
                KpiTagModel(
                    tag_id=tag.tag_id,
                    preset_key=tag.preset_key,
                    name=tag.name,
                    color=tag.color,
                    sort_order=tag.sort_order,
                    enabled=tag.enabled,
                    created_at=tag.created_at,
                    updated_at=tag.updated_at,
                )
                for tag in row.tags
            ]

        created = 0
        result: dict[str, list[KpiMetricModel]] = {}
        for unit_code, paths in sorted(paths_by_unit.items()):
            unit = units_by_code[unit_code]
            if unit.unit_id not in result:
                result[unit.unit_id] = []
            for path in paths:
                try:
                    rows = _read_rows(data_dir / path)
                except Exception:
                    continue
                if not rows:
                    continue
                _header_index, metric_indexes = _metric_column_indexes(rows, resolved)
                if _header_index < 0:
                    continue
                result_header = rows[_header_index]
                for index in metric_indexes:
                    column_name = result_header[index].strip()
                    column_norm = normalize_column_name(column_name)
                    if not column_norm:
                        continue
                    row = metrics_by_key.get((unit.unit_id, column_norm))
                    if row is None:
                        lookup = lookup_by_norm.get(column_norm)
                        seed = f"{unit.unit_id}:{column_norm}".encode()
                        metric_id = f"ME_{hashlib.sha256(seed).hexdigest()[:24]}"
                        row = KpiMetric(
                            metric_id=metric_id,
                            unit_id=unit.unit_id,
                            column_name=column_name,
                            column_norm=column_norm,
                            display_name=column_name,
                            lookup_metric_id=lookup.metric_id if lookup else None,
                            name_zh=lookup.name_zh if lookup else None,
                            unit_text=_extract_unit_text(column_name),
                            ignored=False,
                            first_seen_at=now,
                            last_seen_at=now,
                            last_task_id=task_id,
                        )
                        session.add(row)
                        metrics_by_key[(unit.unit_id, column_norm)] = row
                        created += 1
                    else:
                        row.last_seen_at = now
                        row.last_task_id = task_id
                        lookup = lookup_by_norm.get(column_norm)
                        if lookup and row.lookup_metric_id is None and row.name_zh is None:
                            row.lookup_metric_id = lookup.metric_id
                            row.name_zh = lookup.name_zh
                        if row.unit_text is None:
                            row.unit_text = _extract_unit_text(column_name)

                    _ensure_semantic_threshold(session, row, semantic_thresholds, deleted_metric_ids)
                    tags = tags_by_metric.get(row.metric_id, [])
                    threshold = None
                    threshold_row = row.threshold
                    if threshold_row is not None:
                        threshold = KpiThreshold(
                            comparison=threshold_row.comparison,
                            warn_value=threshold_row.warn_value,
                            fail_value=threshold_row.fail_value,
                            revision=threshold_row.revision,
                        )
                    result[unit.unit_id].append(
                        KpiMetricModel(
                            metric_id=row.metric_id,
                            unit_id=row.unit_id,
                            column_name=row.column_name,
                            column_norm=row.column_norm,
                            display_name=row.display_name,
                            lookup_metric_id=row.lookup_metric_id,
                            name_zh=row.name_zh,
                            unit_text=row.unit_text,
                            ignored=row.ignored,
                            key=bool(row.key_metric),
                            first_seen_at=row.first_seen_at,
                            last_seen_at=row.last_seen_at,
                            last_task_id=row.last_task_id,
                            threshold=threshold,
                            tags=tags,
                        )
                    )
        session.commit()
    return created, result


def build_snapshot(
    *,
    task_id: str,
    data_dir: Path,
    prepared_dir: Path,
    paths: list[Path],
    ne_type: str,
    product: str | None = None,
) -> KpiTaskSnapshot:
    """生成并落盘任务快照；返回 Pydantic 契约对象。"""
    del product
    formats = load_formats(None)
    resolved = formats.resolve(ne_type)
    with session_factory() as session:
        matcher = _DatabaseUnitMatcher(session)
        discovery = discover_files(
            data_dir=data_dir,
            paths=[str(path) for path in paths],
            ne_type=ne_type,
            formats=resolved,
            matcher=matcher,
        )
        occurrences = [
            CandidateOccurrence(
                name_norm=normalize_name(file.candidate_name),
                display_name=file.candidate_name or "",
                path=file.path,
            )
            for file in discovery.files
            if file.outcome is FileOutcome.PENDING_CANDIDATE and file.candidate_name
        ]
        new_candidates = upsert_candidates(
            task_id=task_id,
            ne_type=ne_type,
            occurrences=occurrences,
            session=session,
        )
        unit_rows = {unit.unit_code: unit for unit in session.scalars(select(KpiUnit)).all()}
        new_metrics, metrics_by_unit = _upsert_metrics(
            task_id=task_id,
            data_dir=data_dir,
            snapshot=discovery,
            ne_type=ne_type,
            resolved=resolved,
            units_by_code=unit_rows,
        )

    units_by_id = {unit.unit_id: unit for unit in unit_rows.values()}
    unit_models: list[KpiUnitSnapshot] = []
    for unit_id, metric_models in sorted(metrics_by_unit.items()):
        unit = units_by_id[unit_id]
        matched_files = [
            file.path
            for file in discovery.files
            if file.outcome is FileOutcome.MATCHED and file.unit_id == unit_id and file.excluded_reason is None
        ]
        period = discovery.selected_periods.get(normalize_name(unit.name_en), 15)
        unit_models.append(
            KpiUnitSnapshot(
                unit_id=unit.unit_id,
                unit_code=unit.unit_code,
                revision=unit.revision,
                name_zh=unit.name_zh,
                name_en=unit.name_en,
                period_minutes=period,
                files=matched_files,
                metrics=metric_models,
                registered_new_metric_count=sum(
                    metric.first_seen_at == metric.last_seen_at for metric in metric_models
                ),
            )
        )

    counts = KpiSnapshotCounts(
        matched_units=len({file.unit_id for file in discovery.files if file.outcome is FileOutcome.MATCHED}),
        files_matched=sum(file.outcome is FileOutcome.MATCHED for file in discovery.files),
        files_pending_candidate=sum(file.outcome is FileOutcome.PENDING_CANDIDATE for file in discovery.files),
        files_ignored_unit=sum(file.outcome is FileOutcome.IGNORED_UNIT for file in discovery.files),
        files_unit_out_of_scope=sum(file.outcome is FileOutcome.UNIT_OUT_OF_SCOPE for file in discovery.files),
        files_unit_disabled=sum(file.outcome is FileOutcome.UNIT_DISABLED for file in discovery.files),
        files_ne_type_mismatch=sum(file.outcome is FileOutcome.NE_TYPE_MISMATCH for file in discovery.files),
        files_format_error=sum(file.outcome is FileOutcome.FORMAT_ERROR for file in discovery.files),
        files_unrecognized=sum(file.outcome is FileOutcome.UNRECOGNIZED for file in discovery.files),
        files_other_fragment=sum(
            file.outcome is FileOutcome.MATCHED and file.excluded_reason == "other_fragment" for file in discovery.files
        ),
        files_other_period=sum(
            file.outcome is FileOutcome.MATCHED and file.excluded_reason == "other_period" for file in discovery.files
        ),
        new_candidates=new_candidates,
        new_metrics=new_metrics,
    )

    format_sha256 = hashlib.sha256((settings.config / "kpi_formats.yaml").read_bytes()).hexdigest()
    snapshot = KpiTaskSnapshot(
        schema_version="1",
        rule_version=RULE_VERSION,
        task_id=task_id,
        network_element_type=ne_type.upper(),
        frozen_at=_utc_now(),
        format_config_sha256=format_sha256,
        units=unit_models,
        files=[
            KpiUnitFile(
                path=file.path,
                outcome=file.outcome,
                period_minutes=file.period_minutes,
                fragment=file.fragment,
                excluded_reason=file.excluded_reason,
            )
            for file in discovery.files
        ],
        counts=counts,
    )

    owner_dir = prepared_dir / "kpi.measurement_units"
    owner_dir.mkdir(parents=True, exist_ok=True)
    target = owner_dir / SNAPSHOT_FILE_NAME
    target.write_text(
        snapshot.model_dump_json(indent=2, by_alias=True),
        encoding="utf-8",
    )
    return snapshot


def load_snapshot(prepared_dir: Path) -> KpiTaskSnapshot:
    """读取 prepare 阶段冻结的快照；INSPECT 不重新解析文件清单。"""
    return KpiTaskSnapshot.model_validate_json(
        (prepared_dir / "kpi.measurement_units" / SNAPSHOT_FILE_NAME).read_text(encoding="utf-8")
    )


def _atomic_write_json(path: Path, payload: KpiUnitResult | KpiTaskSummary) -> None:
    """以临时文件加原子替换写入单个 JSON 产物。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(payload.model_dump_json(indent=2, by_alias=True), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_result_skeletons(snapshot: KpiTaskSnapshot, task_dir: Path) -> None:
    """写入当前阶段的未判定结果骨架与任务摘要。

    INSPECT 是 ``kpi/`` 产物的写入者；先写全部单元结果，最后写 summary，
    保证读取方看到 summary 时对应结果文件已经存在。
    """
    results_dir = task_dir / _RESULTS_DIR_NAME
    results_dir.mkdir(parents=True, exist_ok=True)

    current_unit_codes: set[str] = set()
    summary_units: list[KpiTaskSummaryUnit] = []
    for unit in snapshot.units:
        current_unit_codes.add(unit.unit_code)
        result = KpiUnitResult(
            unit_code=unit.unit_code,
            revision=unit.revision,
            period_minutes=unit.period_minutes,
            status=MetricStatus.NOT_JUDGED,
            window_start=None,
            window_end=None,
            sample_rows=0,
            period_count=0,
            unreliable_rows=0,
            unreliable_periods=0,
            unreliable_causes=[],
            invalid_time_rows=0,
            judged_metrics=0,
            display_only_metrics=len(unit.metrics),
            ignored_metrics=sum(metric.ignored for metric in unit.metrics),
            metrics=[],
        )
        summary_units.append(
            KpiTaskSummaryUnit(
                unit_code=unit.unit_code,
                name=unit.name_zh or unit.name_en,
                status=MetricStatus.NOT_JUDGED,
                period_minutes=unit.period_minutes,
                judged_metrics=0,
                display_only_metrics=len(unit.metrics),
                ignored_metrics=sum(metric.ignored for metric in unit.metrics),
                fail_metrics=0,
                warn_metrics=0,
                key_metrics=sum(metric.key and not metric.ignored for metric in unit.metrics),
                new_metrics=unit.registered_new_metric_count,
            )
        )
        _atomic_write_json(results_dir / f"{unit.unit_code}.json", result)

    for stale in results_dir.glob("*.json"):
        if stale.stem not in current_unit_codes:
            stale.unlink()

    summary = KpiTaskSummary(
        task_id=snapshot.task_id,
        rule_version=snapshot.rule_version,
        network_element_type=snapshot.network_element_type,
        generated_at=_utc_now(),
        rule_status=TaskKpiStatus.SKIP,
        skip_reason="threshold_judgment_not_ready",
        counts=snapshot.counts,
        units=summary_units,
    )
    _atomic_write_json(task_dir / _SUMMARY_FILE_NAME, summary)


__all__ = [
    "RULE_VERSION",
    "SNAPSHOT_FILE_NAME",
    "build_snapshot",
    "load_snapshot",
    "write_result_skeletons",
]
