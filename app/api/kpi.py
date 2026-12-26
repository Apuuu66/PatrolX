"""KPI 046 API 层；只做协议转换，不访问数据库。"""

from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response, UploadFile

from app.api.errors import AppError
from app.models.kpi import (
    CandidateStatus,
    FileOutcome,
    KpiCandidate,
    KpiCandidateActionRequest,
    KpiCandidateConfirmRequest,
    KpiCandidateConfirmResponse,
    KpiError,
    KpiImportPreviewResult,
    KpiMetric,
    KpiMetricPatchRequest,
    KpiNameLookup,
    KpiPage,
    KpiSuggestedUnitCode,
    KpiTag,
    KpiTagCreateRequest,
    KpiTagListRequest,
    KpiTagPatchRequest,
    KpiTaskSummary,
    KpiThresholdAudit,
    KpiThresholdPutRequest,
    KpiTimelineResponse,
    KpiTrendResponse,
    KpiUnit,
    KpiUnitActionRequest,
    KpiUnitFile,
    KpiUnitMetricPage,
    KpiUnitPatchRequest,
    MetricStatus,
    TrendAggregation,
    TrendGranularity,
)
from app.services.auth import require_role
from app.services.kpi.imports import (
    get_import_event,
    import_name_lookup,
    import_units,
    list_import_events,
    list_name_lookup,
)
from app.services.kpi.metrics import list_metrics, list_unit_metrics, update_metric
from app.services.kpi.results import (
    load_file_results,
    load_task_result,
    load_timeline,
    load_trend,
    load_unit_metrics,
)
from app.services.kpi.tags import (
    create_tag,
    delete_tag,
    list_tags,
    set_metric_tags,
    set_tag_enabled,
    tag_options,
    update_tag,
)
from app.services.kpi.thresholds import delete_threshold, list_threshold_audits, put_threshold
from app.services.kpi.units import (
    confirm_create,
    confirm_merge,
    get_unit,
    ignore_candidate,
    list_candidates,
    list_units,
    restore_candidate,
    set_unit_enabled,
    suggested_code,
    update_unit,
)

router = APIRouter(prefix="/kpi", tags=["Kpi"])

_LOCATION_RESPONSE = {
    "headers": {
        "Location": {
            "description": "创建或变更后的资源位置",
            "schema": {"type": "string"},
        }
    }
}


def _candidate_location(name_norm: str) -> str:
    """生成 URL 编码后的候选资源位置。"""
    return f"/api/v1/kpi/candidates/{quote(name_norm, safe='')}"


def to_app_error(exc: KpiError) -> AppError:
    """把领域错误转换为全局统一错误响应。"""
    return AppError(exc.code, exc.message, exc.status_code, exc.detail)


@router.get("/tasks/{task_id}/result", response_model=KpiTaskSummary)
def get_kpi_task_result(
    task_id: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
) -> KpiTaskSummary:
    """返回任务 KPI 结果首屏。"""
    try:
        return load_task_result(task_id)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get(
    "/tasks/{task_id}/result/units/{unit_code}/metrics",
    response_model=KpiUnitMetricPage,
)
def get_kpi_task_unit_metrics(
    task_id: str,
    unit_code: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
    keyword: str | None = Query(default=None),
    tag_id: str | None = Query(default=None),
    status: MetricStatus | None = Query(default=None),
    judged: bool | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> KpiUnitMetricPage:
    """返回单元内指标结果分页。"""
    try:
        return load_unit_metrics(
            task_id,
            unit_code,
            keyword=keyword,
            tag_id=tag_id,
            status=status,
            judged=judged,
            page=page,
            page_size=page_size,
        )
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get(
    "/tasks/{task_id}/result/units/{unit_code}/timeline",
    response_model=KpiTimelineResponse,
)
def get_kpi_task_unit_timeline(
    task_id: str,
    unit_code: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
) -> KpiTimelineResponse:
    """返回单元采样时间线。"""
    try:
        return load_timeline(task_id, unit_code)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get(
    "/tasks/{task_id}/result/units/{unit_code}/trend",
    response_model=KpiTrendResponse,
)
def get_kpi_task_unit_trend(
    task_id: str,
    unit_code: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
    metric_id: str = Query(),
    aggregation: TrendAggregation | None = Query(default=None),
    granularity: TrendGranularity = Query(default=TrendGranularity.HOUR),
) -> KpiTrendResponse:
    """返回指标趋势与按日健康度。"""
    try:
        return load_trend(
            task_id,
            unit_code,
            metric_id,
            aggregation=aggregation,
            granularity=granularity,
        )
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/tasks/{task_id}/result/files", response_model=KpiPage[KpiUnitFile])
def get_kpi_task_file_results(
    task_id: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
    outcome: FileOutcome | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiUnitFile]:
    """返回文件归属结果分页。"""
    try:
        return load_file_results(task_id, outcome=outcome, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/candidates", response_model=KpiPage[KpiCandidate])
def list_kpi_candidates(
    _user: Annotated[object, Depends(require_role("viewer"))],
    status: CandidateStatus = Query(default=CandidateStatus.PENDING),
    network_element_type: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiCandidate]:
    """返回去重后的候选测量单元列表。"""
    try:
        return list_candidates(
            status=status.value,
            network_element_type=network_element_type,
            keyword=keyword,
            page=page,
            page_size=page_size,
        )
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/candidates/{name_norm}/suggested-code", response_model=KpiSuggestedUnitCode)
def suggest_kpi_candidate_unit_code(
    name_norm: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
) -> KpiSuggestedUnitCode:
    """根据候选名称返回不冲突的测量单元编码建议。"""
    try:
        return KpiSuggestedUnitCode(unit_code=suggested_code(name_norm))
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.post(
    "/candidates/{name_norm}/confirm",
    status_code=202,
    response_model=KpiCandidateConfirmResponse,
    responses={202: _LOCATION_RESPONSE},
)
def confirm_kpi_candidate(
    name_norm: str,
    request: KpiCandidateConfirmRequest,
    route_response: Response,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiCandidateConfirmResponse:
    """创建或合并候选测量单元。"""
    try:
        if request.mode == "merge":
            result = confirm_merge(name_norm, request)
        else:
            result = confirm_create(name_norm, request)
        route_response.headers["Location"] = _candidate_location(name_norm)
        return KpiCandidateConfirmResponse(unit=result[0], candidate=result[1])
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.post(
    "/candidates/{name_norm}/ignore",
    status_code=202,
    response_model=KpiCandidate,
    responses={202: _LOCATION_RESPONSE},
)
def ignore_kpi_candidate(
    name_norm: str,
    request: KpiCandidateActionRequest,
    route_response: Response,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiCandidate:
    """忽略候选；只有 pending 状态允许。"""
    try:
        candidate = ignore_candidate(name_norm, actor=request.actor)
        route_response.headers["Location"] = _candidate_location(name_norm)
        return candidate
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.post(
    "/candidates/{name_norm}/restore",
    status_code=202,
    response_model=KpiCandidate,
    responses={202: _LOCATION_RESPONSE},
)
def restore_kpi_candidate(
    name_norm: str,
    request: KpiCandidateActionRequest,
    route_response: Response,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiCandidate:
    """恢复候选为待确认；只有 ignored 状态允许。"""
    try:
        candidate = restore_candidate(name_norm, actor=request.actor)
        route_response.headers["Location"] = _candidate_location(name_norm)
        return candidate
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/units", response_model=KpiPage[KpiUnit])
def list_kpi_units(
    _user: Annotated[object, Depends(require_role("viewer"))],
    keyword: str | None = Query(default=None),
    network_element_type: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiUnit]:
    """返回长期测量单元资产列表。"""
    try:
        return list_units(
            keyword=keyword,
            network_element_type=network_element_type,
            enabled=enabled,
            page=page,
            page_size=page_size,
        )
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/units/{unit_id}", response_model=KpiUnit)
def get_kpi_unit(
    unit_id: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
) -> KpiUnit:
    """返回测量单元详情与指标计数。"""
    try:
        return get_unit(unit_id)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.patch("/units/{unit_id}", response_model=KpiUnit)
def patch_kpi_unit(
    unit_id: str,
    request: KpiUnitPatchRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiUnit:
    """维护测量单元基础信息与别名。"""
    try:
        return update_unit(unit_id, request)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.post("/units/{unit_id}/enable", response_model=KpiUnit)
def enable_kpi_unit(
    unit_id: str,
    request: KpiUnitActionRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiUnit:
    try:
        return set_unit_enabled(unit_id, True, request.actor)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.post("/units/{unit_id}/disable", response_model=KpiUnit)
def disable_kpi_unit(
    unit_id: str,
    request: KpiUnitActionRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiUnit:
    try:
        return set_unit_enabled(unit_id, False, request.actor)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/units/{unit_id}/metrics", response_model=KpiPage[KpiMetric])
def list_kpi_unit_metrics(
    unit_id: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
    ignored: bool | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiMetric]:
    try:
        return list_unit_metrics(unit_id, ignored=ignored, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/metrics", response_model=KpiPage[KpiMetric])
def list_kpi_metrics(
    _user: Annotated[object, Depends(require_role("viewer"))],
    keyword: str | None = Query(default=None),
    ignored: bool | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiMetric]:
    try:
        return list_metrics(keyword=keyword, ignored=ignored, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.patch("/metrics/{metric_id}", response_model=KpiMetric)
def patch_kpi_metric(
    metric_id: str,
    request: KpiMetricPatchRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiMetric:
    try:
        return update_metric(metric_id, request)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.put("/metrics/{metric_id}/threshold", response_model=KpiMetric)
def put_kpi_threshold(
    metric_id: str,
    request: KpiThresholdPutRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiMetric:
    try:
        return put_threshold(metric_id, request)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.delete("/metrics/{metric_id}/threshold", response_model=KpiMetric)
def delete_kpi_threshold(
    metric_id: str,
    _user: Annotated[object, Depends(require_role("admin"))],
    actor: Annotated[str, Query()] = "local",
) -> KpiMetric:
    try:
        return delete_threshold(metric_id, actor)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/metrics/{metric_id}/threshold-audits", response_model=KpiPage[KpiThresholdAudit])
def list_kpi_threshold_audits(
    metric_id: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiThresholdAudit]:
    try:
        return list_threshold_audits(metric_id, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.put("/metrics/{metric_id}/tags", response_model=KpiMetric)
def put_kpi_metric_tags(
    metric_id: str,
    request: KpiTagListRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiMetric:
    try:
        return set_metric_tags(metric_id, request)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/tags", response_model=KpiPage[KpiTag])
def list_kpi_tags(
    _user: Annotated[object, Depends(require_role("viewer"))],
    enabled: bool | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiTag]:
    try:
        return list_tags(enabled=enabled, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/tags/options", response_model=list[KpiTag])
def list_kpi_tag_options(
    _user: Annotated[object, Depends(require_role("viewer"))],
) -> list[KpiTag]:
    return tag_options()


@router.post("/tags", status_code=202, response_model=KpiTag, responses={202: _LOCATION_RESPONSE})
def create_kpi_tag(
    request: KpiTagCreateRequest,
    route_response: Response,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiTag:
    try:
        result = create_tag(request)
        route_response.headers["Location"] = f"/api/v1/kpi/tags/{result.tag_id}"
        return result
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.patch("/tags/{tag_id}", response_model=KpiTag)
def patch_kpi_tag(
    tag_id: str,
    request: KpiTagPatchRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiTag:
    try:
        return update_tag(tag_id, request)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.post("/tags/{tag_id}/enable", response_model=KpiTag)
def enable_kpi_tag(
    tag_id: str,
    request: KpiUnitActionRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiTag:
    return set_tag_enabled(tag_id, True)


@router.post("/tags/{tag_id}/disable", response_model=KpiTag)
def disable_kpi_tag(
    tag_id: str,
    request: KpiUnitActionRequest,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> KpiTag:
    return set_tag_enabled(tag_id, False)


@router.delete("/tags/{tag_id}", status_code=204)
def delete_kpi_tag(
    tag_id: str,
    _user: Annotated[object, Depends(require_role("admin"))],
) -> Response:
    try:
        delete_tag(tag_id)
    except KpiError as exc:
        raise to_app_error(exc) from exc
    return Response(status_code=204)


@router.post(
    "/imports/units",
    status_code=202,
    response_model=KpiImportPreviewResult,
    responses={202: _LOCATION_RESPONSE},
)
def import_kpi_units(
    file: UploadFile,
    route_response: Response,
    _user: Annotated[object, Depends(require_role("admin"))],
    mode: Literal["preview", "commit"] = Query(default="preview"),
    actor: str = Query(default="local"),
) -> KpiImportPreviewResult:
    try:
        result = import_units(file.file, mode=mode, actor=actor)
    except KpiError as exc:
        raise to_app_error(exc) from exc
    route_response.status_code = 200 if mode == "preview" else 202
    if result.status == "ok":
        route_response.headers["Location"] = f"/api/v1/kpi/import-events/{result.event_id}"
    return result


@router.post(
    "/imports/name-lookup",
    status_code=202,
    response_model=KpiImportPreviewResult,
    responses={202: _LOCATION_RESPONSE},
)
def import_kpi_name_lookup(
    file: UploadFile,
    route_response: Response,
    _user: Annotated[object, Depends(require_role("admin"))],
    mode: Literal["preview", "commit"] = Query(default="preview"),
    actor: str = Query(default="local"),
) -> KpiImportPreviewResult:
    try:
        result = import_name_lookup(file.file, mode=mode, actor=actor)
    except KpiError as exc:
        raise to_app_error(exc) from exc
    if result.status == "ok":
        route_response.headers["Location"] = f"/api/v1/kpi/import-events/{result.event_id}"
    return result


@router.get("/import-events/{event_id}", response_model=KpiImportPreviewResult)
def get_kpi_import_event(
    event_id: str,
    _user: Annotated[object, Depends(require_role("viewer"))],
) -> KpiImportPreviewResult:
    try:
        return get_import_event(event_id)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/import-events", response_model=KpiPage[KpiImportPreviewResult])
def list_kpi_import_events(
    _user: Annotated[object, Depends(require_role("viewer"))],
    kind: Literal["unit_catalog", "name_lookup"] | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiImportPreviewResult]:
    try:
        return list_import_events(kind=kind, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc


@router.get("/name-lookup", response_model=KpiPage[KpiNameLookup])
def list_kpi_name_lookup(
    _user: Annotated[object, Depends(require_role("viewer"))],
    keyword: str | None = Query(default=None),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 10,
) -> KpiPage[KpiNameLookup]:
    try:
        return list_name_lookup(keyword=keyword, page=page, page_size=page_size)
    except KpiError as exc:
        raise to_app_error(exc) from exc
