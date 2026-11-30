"""KPI v7 预置 CSV 导入：原子提交、审计与幂等。"""

from __future__ import annotations

import csv
import hashlib
import io
import unicodedata
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db import KpiV7ConfigAudit, KpiV7MetricDefinition, KpiV7MetricTag, KpiV7TagDefinition
from app.models.kpi_v7 import (
    KpiAuditActionV7,
    KpiAuditSourceV7,
    KpiImportAuditSnapshotV7,
    KpiImportErrorV7,
    KpiImportResultV7,
    KpiPrimaryBehaviorV7,
    KpiUnitCodeV7,
)
from app.services.kpi_v7 import config as config_service
from app.services.kpi_v7.errors import KpiConfigError

PRESET_SCHEMA_VERSION = "kpi-v7-preset-v1"
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 5000
IMPORT_ERROR_LIMIT = 20
_REQUIRED_COLUMNS = ("资源id", "中文描述", "英文描述")
_OPTIONAL_COLUMNS = ("主行为标签", "附加标签")
_TAG_SEPARATORS = ("|", ";", "，", ",")

_PRIMARY_BEHAVIOR_LABELS = {
    "display_only": KpiPrimaryBehaviorV7.DISPLAY_ONLY,
    "仅展示": KpiPrimaryBehaviorV7.DISPLAY_ONLY,
    "success_rate": KpiPrimaryBehaviorV7.SUCCESS_RATE,
    "成功率关注": KpiPrimaryBehaviorV7.SUCCESS_RATE,
    "failure_count": KpiPrimaryBehaviorV7.FAILURE_COUNT,
    "失败数关注": KpiPrimaryBehaviorV7.FAILURE_COUNT,
    "cpu_guard": KpiPrimaryBehaviorV7.CPU_GUARD,
    "CPU 看护": KpiPrimaryBehaviorV7.CPU_GUARD,
    "CPU看护": KpiPrimaryBehaviorV7.CPU_GUARD,
    "memory_guard": KpiPrimaryBehaviorV7.MEMORY_GUARD,
    "内存看护": KpiPrimaryBehaviorV7.MEMORY_GUARD,
}


def _now() -> datetime:
    return datetime.now(UTC)


def _norm_filename(filename: str) -> str:
    return unicodedata.normalize("NFC", filename.replace("\\", "/").rsplit("/", 1)[-1])


def _metric_definition_id(resource_id: str) -> str:
    return "metric_" + hashlib.sha256(f"kpi-v7:{resource_id}".encode()).hexdigest()[:24]


def _split_tags(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    value = raw.strip()
    for separator in _TAG_SEPARATORS:
        if separator in value:
            parts = value.split(separator)
            break
    else:
        parts = [value]
    return [part.strip() for part in parts if part.strip()]


def _error(row_number: int | None, column: str | None, code: str, message: str) -> KpiImportErrorV7:
    return KpiImportErrorV7(row_number=row_number, column=column, code=code, message=message)  # type: ignore[arg-type]


def _fail(
    *,
    status_code: int,
    code: str,
    message: str,
    failure_kind: str,
    filename: str,
    errors: list[KpiImportErrorV7],
) -> KpiConfigError:
    truncated = len(errors) > IMPORT_ERROR_LIMIT
    return config_service.import_failure(
        status_code=status_code,
        code=code,
        message=message,
        failure_kind=failure_kind,
        filename=filename,
        error_limit=IMPORT_ERROR_LIMIT,
        truncated=truncated,
        errors=[error.model_dump(mode="json") for error in errors[:IMPORT_ERROR_LIMIT]],
    )


def import_preset_csv(
    session: Session,
    *,
    filename: str,
    content: bytes,
    actor: str,
    request_id: str,
    request_fingerprint: str,
    idempotency_key: str | None = None,
) -> tuple[KpiImportResultV7, bool]:
    """同步导入预置指标定义；返回 DTO 与是否为幂等重放。"""
    replay = config_service.get_idempotent_response(
        session,
        actor=actor,
        idempotency_operation="createKpiImportV7",
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        conflict_code="kpi_import_conflict",
    )
    if replay is not None:
        return KpiImportResultV7.model_validate(replay[1]), True

    filename = _norm_filename(filename)
    if len(content) > MAX_IMPORT_BYTES:
        raise _fail(
            status_code=413,
            code="kpi_import_too_large",
            message="导入文件超过大小上限",
            failure_kind="too_large",
            filename=filename,
            errors=[_error(None, None, "resource_budget_exceeded", "文件超过 5 MiB")],
        )
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _fail(
            status_code=400,
            code="kpi_import_invalid",
            message="导入文件不是合法 UTF-8",
            failure_kind="invalid",
            filename=filename,
            errors=[_error(None, None, "invalid_utf8", str(exc))],
        ) from exc

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration as exc:
        raise _fail(
            status_code=400,
            code="kpi_import_invalid",
            message="导入文件为空",
            failure_kind="invalid",
            filename=filename,
            errors=[_error(None, None, "invalid_csv", "CSV 没有表头")],
        ) from exc
    header = [column.strip() for column in header]
    if len(header) != len(set(header)):
        raise _fail(
            status_code=400,
            code="kpi_import_invalid",
            message="导入表头包含重复列",
            failure_kind="invalid",
            filename=filename,
            errors=[_error(1, None, "invalid_header", "表头列重复")],
        )
    missing = [column for column in _REQUIRED_COLUMNS if column not in header]
    unknown = [column for column in header if column not in _REQUIRED_COLUMNS + _OPTIONAL_COLUMNS]
    if missing or unknown:
        details = []
        if missing:
            details.append(_error(1, None, "invalid_header", f"缺少必需列: {', '.join(missing)}"))
        for column in unknown:
            details.append(_error(1, column, "invalid_header", f"不允许的列: {column}"))
        raise _fail(
            status_code=400,
            code="kpi_import_invalid",
            message="导入表头不合法",
            failure_kind="invalid",
            filename=filename,
            errors=details,
        )

    rows: list[dict[str, str]] = []
    errors: list[KpiImportErrorV7] = []
    for row_number, raw_row in enumerate(reader, start=2):
        if len(rows) >= MAX_IMPORT_ROWS:
            raise _fail(
                status_code=413,
                code="kpi_import_too_large",
                message="导入行数超过上限",
                failure_kind="too_large",
                filename=filename,
                errors=[_error(row_number, None, "resource_budget_exceeded", f"行数超过 {MAX_IMPORT_ROWS}")],
            )
        if not raw_row or all(not cell.strip() for cell in raw_row):
            continue
        if len(raw_row) != len(header):
            errors.append(_error(row_number, None, "row_invalid", "列数与表头不一致"))
            continue
        record = dict(zip(header, [cell.strip() for cell in raw_row], strict=True))
        resource_id = record.get("资源id", "")
        name_zh = record.get("中文描述", "")
        name_en = record.get("英文描述", "")
        if not resource_id or not name_zh or not name_en:
            errors.append(_error(row_number, None, "row_invalid", "资源id、中文描述、英文描述均不能为空"))
            continue
        behavior_raw = record.get("主行为标签", "")
        behavior = _PRIMARY_BEHAVIOR_LABELS.get(behavior_raw) if behavior_raw else KpiPrimaryBehaviorV7.DISPLAY_ONLY
        if behavior is None:
            errors.append(_error(row_number, "主行为标签", "unknown_primary_behavior", f"未知主行为: {behavior_raw}"))
            continue
        tag_codes = _split_tags(record.get("附加标签"))
        rows.append(
            {
                "row_number": str(row_number),
                "resource_id": resource_id,
                "name_zh": name_zh,
                "name_en": name_en,
                "primary_behavior": behavior.value,
                "tag_codes": "|".join(tag_codes),
            }
        )

    if errors:
        raise _fail(
            status_code=400,
            code="kpi_import_invalid",
            message="导入包含非法行",
            failure_kind="invalid",
            filename=filename,
            errors=errors,
        )

    # 同一文件内同资源键必须载荷一致。
    by_resource: dict[str, dict[str, str]] = {}
    conflict_rows: list[KpiImportErrorV7] = []
    for row in rows:
        previous = by_resource.get(row["resource_id"])
        if previous is None:
            by_resource[row["resource_id"]] = row
        elif previous != row:
            conflict_rows.append(
                _error(int(row["row_number"]), "资源id", "resource_conflict", "同一资源键出现不同载荷")
            )
    if conflict_rows:
        raise _fail(
            status_code=409,
            code="kpi_import_conflict",
            message="导入包含资源冲突",
            failure_kind="conflict",
            filename=filename,
            errors=conflict_rows,
        )

    # 校验附加标签存在。
    unknown_tags: list[KpiImportErrorV7] = []
    resolved_tags: dict[str, list[KpiV7TagDefinition]] = {}
    for row in rows:
        codes = _split_tags(row["tag_codes"])
        tags: list[KpiV7TagDefinition] = []
        for code in codes:
            tag = session.scalars(select(KpiV7TagDefinition).where(KpiV7TagDefinition.tag_code == code)).first()
            if tag is None:
                unknown_tags.append(_error(int(row["row_number"]), "附加标签", "unknown_tag", f"未知标签: {code}"))
            else:
                tags.append(tag)
        resolved_tags[row["resource_id"]] = tags
    if unknown_tags:
        raise _fail(
            status_code=409,
            code="kpi_import_conflict",
            message="导入引用未知标签",
            failure_kind="conflict",
            filename=filename,
            errors=unknown_tags,
        )

    created_definitions = 0
    unchanged_definitions = 0
    created_tag_assignments = 0
    now = _now()
    for row in rows:
        definition_id = _metric_definition_id(row["resource_id"])
        existing = session.get(KpiV7MetricDefinition, definition_id)
        tags = resolved_tags[row["resource_id"]]
        if existing is None:
            session.add(
                KpiV7MetricDefinition(
                    metric_definition_id=definition_id,
                    metric_id=row["resource_id"],
                    name_zh=row["name_zh"],
                    name_en=row["name_en"],
                    unit_code=KpiUnitCodeV7.UNKNOWN.value,
                    primary_behavior=row["primary_behavior"],
                    lifecycle_state="confirmed",
                    source="import",
                    revision=0,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
            created_definitions += 1
        else:
            payload = {
                "name_zh": existing.name_zh,
                "name_en": existing.name_en,
                "primary_behavior": existing.primary_behavior,
            }
            incoming = {
                "name_zh": row["name_zh"],
                "name_en": row["name_en"],
                "primary_behavior": row["primary_behavior"],
            }
            if existing.lifecycle_state == "confirmed" and payload != incoming:
                raise _fail(
                    status_code=409,
                    code="kpi_import_conflict",
                    message="已确认指标不可被导入覆盖",
                    failure_kind="conflict",
                    filename=filename,
                    errors=[
                        _error(
                            int(row["row_number"]),
                            "资源id",
                            "resource_conflict",
                            "已确认指标定义与导入载荷不一致",
                        )
                    ],
                )
            if existing.lifecycle_state != "confirmed":
                existing.name_zh = row["name_zh"]
                existing.name_en = row["name_en"]
                existing.primary_behavior = row["primary_behavior"]
                existing.updated_at = now
                existing.revision = int(existing.revision) + 1
                session.flush()
            unchanged_definitions += 1
        existing_tag_ids = {
            tag_id
            for (tag_id,) in session.execute(
                select(KpiV7MetricTag.tag_id).where(KpiV7MetricTag.metric_definition_id == definition_id)
            ).all()
        }
        for tag in tags:
            if tag.tag_id in existing_tag_ids:
                continue
            session.add(
                KpiV7MetricTag(
                    metric_definition_id=definition_id,
                    tag_id=tag.tag_id,
                    source="import",
                    assigned_by=actor,
                    assigned_at=now,
                )
            )
            created_tag_assignments += 1
    session.flush()

    import_id = f"import_{uuid.uuid4().hex}"
    completed_at = _now()
    dto = KpiImportResultV7(
        import_id=import_id,
        filename=filename,
        sha256=hashlib.sha256(content).hexdigest(),
        schema_version=PRESET_SCHEMA_VERSION,
        status="succeeded",
        counts={
            "total_rows": len(rows),
            "created_definitions": created_definitions,
            "unchanged_definitions": unchanged_definitions,
            "created_tag_assignments": created_tag_assignments,
            "conflicts": 0,
            "ignored": 0,
        },
        errors=[],
        created_at=now.isoformat(),
        completed_at=completed_at.isoformat(),
    )
    snapshot = KpiImportAuditSnapshotV7(
        import_id=import_id,
        filename=filename,
        sha256=dto.sha256,
        schema_version=PRESET_SCHEMA_VERSION,
        status="succeeded",
        counts=dto.counts,
        completed_at=completed_at.isoformat(),
    )
    session.add(
        KpiV7ConfigAudit(
            audit_id=f"audit_{uuid.uuid4().hex}",
            entity_type="import",
            entity_id=import_id,
            action=KpiAuditActionV7.CREATE,
            before_snapshot=None,
            after_snapshot=snapshot.model_dump(mode="json"),
            actor=actor,
            source=KpiAuditSourceV7.IMPORT,
            request_id=request_id,
            idempotency_operation="createKpiImportV7",
            idempotency_key=idempotency_key,
            request_fingerprint=request_fingerprint,
            response_status=201,
            response_snapshot=dto.model_dump(mode="json"),
            change_reason=None,
            created_at=completed_at,
        )
    )
    config_service.put_idempotent_response(
        session,
        actor=actor,
        idempotency_operation="createKpiImportV7",
        idempotency_key=idempotency_key,
        request_fingerprint=request_fingerprint,
        response_status=201,
        response_snapshot=dto.model_dump(mode="json"),
        conflict_code="kpi_import_conflict",
    )
    return dto, False
