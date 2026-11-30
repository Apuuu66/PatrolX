"""KPI v7 预置指标导入端点。

只负责 multipart 读取、鉴权、幂等指纹与事务提交；导入判定全部委托
``app.services.kpi_v7.imports``。
"""

from __future__ import annotations

import hashlib
from typing import Annotated

from fastapi import Depends, File, Header, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.kpi_v7.dependencies import (
    build_v7_router,
    csv_request_fingerprint,
    error_responses,
    get_db_session,
    new_request_id,
    normalize_filename,
    raise_config_error,
    require_admin,
)
from app.models.kpi_v7 import KpiImportResultV7
from app.services.auth import AuthSession
from app.services.kpi_v7.errors import KpiConfigError
from app.services.kpi_v7.imports import MAX_IMPORT_BYTES, import_preset_csv

router = build_v7_router()

_IDEMPOTENCY_KEY_PATTERN = r"^[!-~]{1,255}$"


@router.post(
    "/imports",
    response_model=KpiImportResultV7,
    operation_id="createKpiImportV7",
    responses=error_responses("400", "409", "413", "500"),
    status_code=201,
)
async def create_kpi_import(
    response: Response,
    file: Annotated[UploadFile, File(...)],
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", pattern=_IDEMPOTENCY_KEY_PATTERN),
    ] = None,
    _auth: AuthSession = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> KpiImportResultV7:
    content = await file.read(MAX_IMPORT_BYTES + 1)
    filename = normalize_filename(file.filename or "")
    request_fingerprint = csv_request_fingerprint(
        filename=filename,
        size_bytes=len(content),
        content_sha256=hashlib.sha256(content).hexdigest(),
    )
    try:
        result, replayed = import_preset_csv(
            session,
            filename=filename,
            content=content,
            actor=_auth.username,
            request_id=new_request_id(),
            request_fingerprint=request_fingerprint,
            idempotency_key=idempotency_key,
        )
        session.commit()
    except KpiConfigError as exc:
        session.rollback()
        raise_config_error(exc)
    response.headers["Idempotency-Replayed"] = "true" if replayed else "false"
    return result
