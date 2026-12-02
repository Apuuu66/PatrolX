"""KPI v8 任务结果读取、导出与跨任务对比。"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from pydantic import ValidationError

from app.api.errors import AppError
from app.core.config import settings
from app.models.kpi_v8 import (
    KpiComparisonItemV8,
    KpiComparisonStateV8,
    KpiEvidencePointV8,
    KpiEvidenceV8,
    KpiExportFormatV8,
    KpiMetricResultV8,
    KpiTaskComparisonV8,
    KpiTaskResultV8,
    KpiUnitResultV8,
)

RESULT_DIR_NAME = "kpi_v8"
SUMMARY_FILE_NAME = "summary.json"
SNAPSHOT_FILE_NAME = "snapshot.json"
_EVIDENCE_DIR_NAME = "evidence"
_UNIT_RESULT_FIELDS = frozenset(KpiUnitResultV8.model_fields)
_METRIC_RESULT_FIELDS = frozenset(KpiMetricResultV8.model_fields)
_EVIDENCE_POINT_FIELDS = frozenset(KpiEvidencePointV8.model_fields)
_EXPORT_HEADERS = (
    "task_id",
    "unit_id",
    "unit_code",
    "source_column_key",
    "metric_resource_id",
    "object_key",
    "object_name",
    "value",
    "unit",
    "evaluated_period",
    "data_status",
    "judgment_status",
    "need_action",
    "threshold_source",
    "baseline_source",
    "sustained_points",
    "sustained_required",
    "total_rows",
    "reliable_rows",
    "invalid_rows",
    "missing_rows",
)


class KpiResultService:
    """只读取已发布任务派生数据，不重建评估结果。"""

    def task_root(self, task_id: str, output_root: Path | str | None = None) -> Path:
        base = Path(output_root) if output_root is not None else settings.output
        return base / task_id / RESULT_DIR_NAME

    def _load(self, task_id: str, output_root: Path | str | None = None) -> dict[str, Any]:
        root = self.task_root(task_id, output_root)
        summary_path = root / SUMMARY_FILE_NAME
        snapshot_path = root / SNAPSHOT_FILE_NAME
        if not summary_path.is_file() or not snapshot_path.is_file():
            raise AppError("kpi_result_gone", "任务 KPI 结果已清理", 410)
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AppError("kpi_result_unsupported", "任务 KPI 结果结构不兼容", 422) from exc
        if not isinstance(summary, dict):
            raise AppError("kpi_result_unsupported", "任务 KPI 结果结构不兼容", 422)
        return summary

    @staticmethod
    def _normalise_result_payload(payload: dict[str, Any]) -> dict[str, Any]:
        """剔除历史运行期写入的额外字段，只保留冻结结果契约字段。"""
        generated_at = payload.get("generated_at")
        if isinstance(generated_at, str) and generated_at.endswith("+00:00"):
            payload["generated_at"] = generated_at[:-6] + "Z"
        units = payload.get("units")
        if isinstance(units, list):
            normalised_units: list[Any] = []
            for unit in units:
                if isinstance(unit, dict):
                    unit = {key: value for key, value in unit.items() if key in _UNIT_RESULT_FIELDS}
                    metrics = unit.get("metrics")
                    if isinstance(metrics, list):
                        unit["metrics"] = [
                            {key: value for key, value in metric.items() if key in _METRIC_RESULT_FIELDS}
                            if isinstance(metric, dict)
                            else metric
                            for metric in metrics
                        ]
                normalised_units.append(unit)
            payload["units"] = normalised_units
        return payload

    def get_result(self, task_id: str, output_root: Path | str | None = None) -> KpiTaskResultV8:
        payload = {key: value for key, value in self._load(task_id, output_root).items() if key != "rule_version"}
        try:
            return KpiTaskResultV8.model_validate(self._normalise_result_payload(payload))
        except ValidationError as exc:
            raise AppError("kpi_result_unsupported", "任务 KPI 结果结构不兼容", 422) from exc

    @staticmethod
    def _normalise_evidence_payload(payload: dict[str, Any]) -> dict[str, Any]:
        """剔除证据中历史运行写入的额外字段，保持 v8 契约稳定。"""
        payload.pop("schema_version", None)
        points = payload.get("points")
        if isinstance(points, list):
            payload["points"] = [
                {key: value for key, value in point.items() if key in _EVIDENCE_POINT_FIELDS}
                if isinstance(point, dict)
                else point
                for point in points
            ]
        return payload

    def get_evidence(
        self,
        task_id: str,
        unit_id: str,
        source_column_key: str,
        object_key: str,
        output_root: Path | str | None = None,
    ) -> KpiEvidenceV8:
        root = self.task_root(task_id, output_root)
        path = (
            root
            / _EVIDENCE_DIR_NAME
            / quote(unit_id, safe="")
            / quote(source_column_key, safe="")
            / f"{quote(object_key, safe='')}.json"
        )
        if not path.is_file():
            raise AppError("kpi_evidence_not_found", "任务 KPI 证据不存在", 404)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("evidence payload must be an object")
            return KpiEvidenceV8.model_validate(self._normalise_evidence_payload(payload))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise AppError("kpi_result_unsupported", "任务 KPI 证据结构不兼容", 409) from exc

    def _rows(self, task_id: str, output_root: Path | str | None = None) -> Iterable[dict[str, Any]]:
        result = self.get_result(task_id, output_root)
        for unit in result.units:
            for metric in unit.metrics:
                yield {
                    "task_id": result.task_id,
                    "unit_id": unit.unit_id,
                    "unit_code": unit.code,
                    "source_column_key": metric.source_column_key,
                    "metric_resource_id": metric.metric_resource_id,
                    "object_key": metric.object_key,
                    "object_name": metric.object_name,
                    "value": metric.value,
                    "unit": metric.unit,
                    "evaluated_period": metric.evaluated_period,
                    "data_status": metric.data_status.value,
                    "judgment_status": metric.judgment.status.value,
                    "need_action": metric.judgment.need_action,
                    "threshold_source": metric.judgment.threshold_source.value,
                    "baseline_source": metric.judgment.baseline_source.value,
                    "sustained_points": metric.judgment.sustained_points,
                    "sustained_required": metric.judgment.sustained_required,
                    "total_rows": metric.quality.total_rows,
                    "reliable_rows": metric.quality.reliable_rows,
                    "invalid_rows": metric.quality.invalid_rows,
                    "missing_rows": metric.quality.missing_rows,
                }

    def export(self, task_id: str, format_name: str, output_root: Path | str | None = None) -> tuple[str, bytes]:
        fmt = KpiExportFormatV8(format_name)
        rows = list(self._rows(task_id, output_root))
        if fmt is KpiExportFormatV8.CSV:
            stream = io.StringIO(newline="")
            writer = csv.DictWriter(stream, fieldnames=_EXPORT_HEADERS)
            writer.writeheader()
            writer.writerows(rows)
            content = stream.getvalue().encode("utf-8-sig")
            return "text/csv; charset=utf-8", content

        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = "KPI Results"
        sheet.append(list(_EXPORT_HEADERS))
        for row in rows:
            sheet.append([row.get(header) for header in _EXPORT_HEADERS])
        for index, header in enumerate(_EXPORT_HEADERS, start=1):
            column = get_column_letter(index)
            sheet.column_dimensions[column].width = min(max(len(header) + 2, 12), 32)
        buffer = io.BytesIO()
        workbook.save(buffer)
        return (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            buffer.getvalue(),
        )

    def compare(
        self,
        task_id: str,
        *,
        unit_id: str,
        source_column_key: str,
        object_key: str,
        limit: int = 5,
        output_root: Path | str | None = None,
    ) -> KpiTaskComparisonV8:
        base = Path(output_root) if output_root is not None else settings.output
        self.get_result(task_id, base)
        candidates: list[tuple[str, str | None]] = []
        for directory in sorted(base.iterdir(), key=lambda item: item.name, reverse=True):
            summary_path = directory / RESULT_DIR_NAME / SUMMARY_FILE_NAME
            if not summary_path.is_file():
                continue
            try:
                generated_at = json.loads(summary_path.read_text(encoding="utf-8")).get("generated_at")
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                generated_at = None
            candidates.append((directory.name, generated_at if isinstance(generated_at, str) else None))
        candidates.sort(key=lambda item: item[1] or "", reverse=True)
        if not any(candidate[0] == task_id for candidate in candidates[:limit]):
            candidates.append((task_id, None))
            candidates.sort(key=lambda item: item[1] or "", reverse=True)

        items: list[KpiComparisonItemV8] = []
        for candidate_task_id, _generated_at in candidates[:limit]:
            try:
                result = self.get_result(candidate_task_id, base)
            except AppError as exc:
                if exc.code == "kpi_result_gone":
                    state = KpiComparisonStateV8.CLEANED
                else:
                    state = KpiComparisonStateV8.NOT_FOUND
                items.append(
                    KpiComparisonItemV8(
                        task_id=candidate_task_id,
                        state=state,
                    )
                )
                continue
            metric = self._find_metric(result, unit_id, source_column_key, object_key)
            items.append(
                KpiComparisonItemV8(
                    task_id=candidate_task_id,
                    state=KpiComparisonStateV8.AVAILABLE,
                    generated_at=result.generated_at,
                    value=metric.value if metric is not None else None,
                    evaluated_period=metric.evaluated_period if metric is not None else None,
                    data_status=metric.data_status.value if metric is not None else None,
                    judgment_status=metric.judgment.status.value if metric is not None else None,
                    need_action=metric.judgment.need_action if metric is not None else None,
                )
            )
        return KpiTaskComparisonV8(
            task_id=task_id,
            unit_id=unit_id,
            source_column_key=source_column_key,
            object_key=object_key,
            items=items,
        )

    @staticmethod
    def _find_metric(
        result: KpiTaskResultV8,
        unit_id: str,
        source_column_key: str,
        object_key: str,
    ):
        for unit in result.units:
            if unit.unit_id != unit_id:
                continue
            for metric in unit.metrics:
                if metric.source_column_key == source_column_key and metric.object_key == object_key:
                    return metric
        return None


result_service = KpiResultService()
