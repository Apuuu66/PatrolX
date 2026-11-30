"""在线模式 API 路由。"""

import hashlib
import io
import json
import os
import shutil
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Annotated

import yaml
from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import HTMLResponse, Response
from pydantic import BeforeValidator, ValidationError

from app.api import kpi_v6, kpi_v7, rule_network_assignments_v2
from app.api.errors import AppError
from app.api.kpi_v7 import audits, baselines, config, evidence, imports, results, tags
from app.cli import generate_task_id
from app.core.checksum import sha256_file
from app.core.config import settings
from app.core.dicts import load_dicts
from app.inspectors.registry import registry
from app.models.schemas import (
    DictItem,
    DictsResponse,
    DictUpdateRequest,
    InspectionTask,
    InspectorInfo,
    InspectorState,
    InspectorStateListResponse,
    InventoryDevice,
    InventoryDeviceList,
    InventoryObservationList,
    InventoryQualityIssueList,
    InventoryQualityIssueType,
    InventoryVersionHistory,
    KpiDailyHealthMetricDetail,
    KpiMeasurementBinding,
    KpiMeasurementBindingBatchConfirmRequest,
    KpiMeasurementBindingBatchConfirmResponse,
    KpiMeasurementBindingList,
    KpiMeasurementBindingStatusRequest,
    KpiMeasurementDerived,
    KpiMeasurementDerivedCreateRequest,
    KpiMeasurementDerivedList,
    KpiMeasurementDerivedUpdateRequest,
    KpiMeasurementEnabledRequest,
    KpiMeasurementImportResult,
    KpiMeasurementMetricRegisterRequest,
    KpiMeasurementMetricRegisterResponse,
    KpiMeasurementResource,
    KpiMeasurementResourceList,
    KpiMeasurementResourceUpdateRequest,
    KpiMeasurementUnitList,
    KpiMetricMaintenanceAuditList,
    KpiMetricMaintenanceConfig,
    KpiMetricMaintenanceConfigList,
    KpiMetricMaintenanceConfigUpdateRequest,
    LogEntry,
    LoginRequestV1,
    LoginResponseV1,
    MeasurementHistoryTrend,
    MeasurementMetricDetail,
    MeasurementVersionCandidateList,
    MeasurementVersionComparison,
    OverviewSummary,
    PackageKind,
    RebuildRequest,
    RerunRequest,
    RuleResult,
    RuleStateUpdateRequest,
    SystemInspection,
    TaskCreated,
    TaskDeviceIdUpdateRequest,
    TaskListResponse,
    TaskLogs,
    TaskSummary,
    UserCreateRequestV1,
    UserInfoV1,
    UserListResponseV1,
    UserPasswordRequestV1,
    UserRoleRequestV1,
    UserV1,
)
from app.services import task_db
from app.services.auth import (
    AuthError,
    AuthSession,
    create_user,
    delete_user,
    get_current_user,
    list_users,
    login,
    logout,
    require_role,
    reset_user_password,
    update_user_role,
)
from app.services.inventory import maintenance as inventory_maintenance
from app.services.inventory import queries as inventory_queries
from app.services.inventory.maintenance import InventoryMaintenanceError
from app.services.kpi_daily_health_query import get_kpi_daily_health_metric
from app.services.kpi_history import get_history_trend, get_version_candidates, get_version_compare
from app.services.kpi_measurement_units import (
    KpiMeasurementError,
    batch_confirm_measurement_bindings,
    create_measurement_derived,
    import_resource_csv,
    list_measurement_bindings,
    list_measurement_resources,
    list_measurement_units,
    register_metric_for_binding,
    set_measurement_binding_status,
    set_measurement_unit_enabled,
    update_manual_metric,
)
from app.services.kpi_metric_maintenance import (
    get_measurement_derived,
    get_metric_maintenance_config,
    list_measurement_derived,
    list_metric_maintenance_audits,
    list_metric_maintenance_configs,
    update_measurement_derived,
    update_metric_maintenance_config,
)
from app.services.overview import build_overview
from app.services.results import find_kpi_metric_detail, summarize_kpi_result
from app.services.rule_states import RuleStateError, list_rule_states, update_rule_state
from app.services.store import load_rule_result, summary_system
from app.services.task_db import get_rule_result as load_rule_result_from_db
from app.services.tasks import (
    DeleteResult,
    TaskDeleteError,
    TaskDeviceIdError,
    TaskRebuildError,
    task_service,
)


def _parse_optional_int_query(value: object) -> object:
    """兼容 query 中的空值/none，FastAPI 仍按 integer|null 生成契约。"""
    if value in ("", "none", "None", None):
        return None
    return value


OptionalIntQuery = Annotated[int | None, BeforeValidator(_parse_optional_int_query)]


v1_router = APIRouter(prefix="/api/v1")
router = APIRouter(prefix="/api/v2")
router.include_router(rule_network_assignments_v2.router)
v3_router = APIRouter(prefix="/api/v3")
v5_router = APIRouter(prefix="/api/v5")
v6_router = APIRouter(prefix="/api/v6")
v6_router.include_router(kpi_v6.router)
v7_router = APIRouter(prefix="/api/v7")
v7_router.include_router(kpi_v7.router)
v7_router.include_router(imports.router)
v7_router.include_router(results.router)
v7_router.include_router(evidence.router)
v7_router.include_router(config.router)
v7_router.include_router(audits.router)
v7_router.include_router(baselines.router)
v7_router.include_router(tags.router)
DICT_NAMES = ("province", "operator", "product")
SCENE_CLEANED_REPORT_MESSAGE = "报告已随磁盘现场清理，不可查看；任务详情、规则结果与 KPI 等核心数据仍可在界面查询"
SCENE_CLEANED_LOG_MESSAGE = "执行日志不入库，已随磁盘现场清理，不可查看"


async def _receive_upload(package_file: UploadFile) -> tuple[str, int, Path]:
    """流式落盘上传包并计算 checksum，避免为比对而修改既有任务现场。"""
    settings.uploads.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    limit = settings.max_upload_mb * 1024 * 1024
    fd, raw_name = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=settings.uploads)
    temp_path = Path(raw_name)
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := await package_file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise AppError("package_too_large", f"数据包超过 {settings.max_upload_mb}MB 限制", 413)
                digest.update(chunk)
                out.write(chunk)
        return digest.hexdigest(), size, temp_path
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


# ---- /api/v2 契约路由 ----


def _hash_existing_package(path: Path) -> str:
    """读取既有包 checksum；不可读时转换为可恢复判定的稳定冲突。"""
    try:
        return sha256_file(path)
    except OSError as exc:
        raise AppError(
            "package_checksum_conflict",
            "同名任务已存在，但历史数据包不可读，无法校验原始包，拒绝恢复现场",
            409,
        ) from exc


_PUBLIC_RULE_NETWORK_ELEMENT_TYPES = frozenset({"*", "COMMON", "PUBLIC", "GENERIC"})


def _normalize_rule_network_element_type(value: str | None) -> str | None:
    """规范化日志补充包的规则适用网元类型，并校验运行时字典。"""
    normalized = value.strip().upper() if value else ""
    if not normalized:
        return None
    allowed = tuple(item.code.strip().upper() for item in load_dicts().product)
    if normalized in _PUBLIC_RULE_NETWORK_ELEMENT_TYPES or normalized not in allowed:
        raise AppError(
            "invalid_rule_network_element_type",
            "规则适用网元类型不在运行时字典中，且不能使用公共值",
            400,
            detail={"value": value, "allowed": list(allowed)},
        )
    return normalized


def _validate_task_upload_metadata(
    *,
    package_kind: PackageKind,
    province: str | None,
    operator: str | None,
    product: str | None,
    rule_network_element_type: str | None,
) -> tuple[str | None, str | None]:
    """按包类型校验上传元数据，返回规范化的 product 与规则网元类型。"""
    province_value = province.strip() if province else ""
    operator_value = operator.strip() if operator else ""
    product_value = product.strip().upper() if product else ""
    rule_type_value = rule_network_element_type.strip().upper() if rule_network_element_type else ""

    if package_kind == PackageKind.INSPECTION:
        if not province_value:
            raise AppError("missing_province", "巡检包必须选择省份", 400)
        if not operator_value:
            raise AppError("missing_operator", "巡检包必须选择运营商", 400)
        if not product_value:
            raise AppError(
                "missing_product",
                "巡检包必须选择网元类型",
                400,
                detail={"package_kind": PackageKind.INSPECTION.value, "field": "product"},
            )
        allowed = tuple(item.code.strip().upper() for item in load_dicts().product)
        if product_value not in allowed:
            raise AppError(
                "invalid_product",
                "巡检包网元类型不在运行时字典中",
                400,
                detail={"value": product, "allowed": list(allowed)},
            )
        if rule_type_value:
            raise AppError(
                "metadata_not_applicable",
                "巡检包不允许携带规则适用网元类型",
                400,
                detail={
                    "package_kind": PackageKind.INSPECTION.value,
                    "fields": ["rule_network_element_type"],
                },
            )
        return product_value, None

    forbidden_fields = [
        field
        for field, value in (
            ("province", province_value),
            ("operator", operator_value),
            ("product", product_value),
        )
        if value
    ]
    if forbidden_fields:
        raise AppError(
            "metadata_not_applicable",
            "日志补充包不允许携带省份、运营商或网元类型",
            400,
            detail={"package_kind": PackageKind.LOG_SUPPLEMENT.value, "fields": forbidden_fields},
        )
    return None, _normalize_rule_network_element_type(rule_network_element_type)


def _resolve_existing_task(
    *,
    task_id: str,
    filename: str,
    checksum: str,
    package_kind: PackageKind,
    product: str | None,
    rule_network_element_type: str | None,
    province: str | None,
    operator: str | None,
    temp_path: Path,
    response: Response,
) -> TaskCreated:
    """同名任务已存在：按 checksum、包类型、网元类型顺序校验并恢复现场。

    恢复只重建磁盘现场，不重跑、不改任务历史数据、不触发留存清理；内容不一致仍按冲突拒绝。
    """
    stored_name = task_db.get_package_file(task_id) or filename
    scene_package = settings.uploads / task_id / stored_name
    stored_checksum = task_db.get_run_fields(task_id)[2]
    scene_checksum = _hash_existing_package(scene_package) if scene_package.is_file() else None
    legacy_checksum: str | None = None
    if stored_checksum is None and scene_checksum is None:
        legacy_package = settings.uploads / stored_name
        if legacy_package.is_file():
            legacy_checksum = _hash_existing_package(legacy_package)
    if stored_checksum is None:
        observed_checksum = scene_checksum if scene_checksum is not None else legacy_checksum
        if observed_checksum is None:
            raise AppError(
                "package_checksum_conflict",
                "同名任务已存在，但系统未记录首次接收的 checksum 且无可读历史包，无法校验原始包，拒绝恢复现场",
                409,
            )
        if observed_checksum != checksum:
            raise AppError(
                "package_checksum_conflict",
                "同名任务已存在，但数据包 checksum 不同，内容不一致，拒绝恢复现场",
                409,
            )
        # 只有历史现场与本次上传完全一致时才回填，冲突现场不得污染首次接收 checksum。
        task_db.set_package_checksum(task_id, checksum)
        stored_checksum = checksum
    if scene_checksum is not None and scene_checksum != stored_checksum:
        raise AppError("package_checksum_conflict", "同名任务已存在，但数据包 checksum 不同", 409)
    if stored_checksum != checksum:
        raise AppError(
            "package_checksum_conflict",
            "同名任务已存在，但数据包 checksum 不同，内容不一致，拒绝恢复现场",
            409,
        )

    identity = task_db.get_task_identity(task_id)
    existing_kind = identity.package_kind if identity is not None else PackageKind.INSPECTION
    existing_product = identity.product if identity is not None else None
    existing_rule_type = identity.rule_network_element_type if identity is not None else None

    if package_kind != existing_kind:
        raise AppError(
            "package_kind_conflict",
            "同名任务已存在，但包类型与首次创建时不同",
            409,
            detail={
                "task_id": task_id,
                "existing": existing_kind.value,
                "requested": package_kind.value,
            },
        )
    if package_kind == PackageKind.INSPECTION and product != existing_product:
        raise AppError(
            "package_product_conflict",
            "同名巡检包已存在，但网元类型不同或历史任务缺少网元类型",
            409,
            detail={
                "task_id": task_id,
                "existing": existing_product,
                "requested": product,
            },
        )
    if package_kind == PackageKind.LOG_SUPPLEMENT and rule_network_element_type != existing_rule_type:
        raise AppError(
            "package_rule_network_element_type_conflict",
            "同名日志补充包已存在，但规则适用网元类型不同",
            409,
            detail={
                "task_id": task_id,
                "existing": existing_rule_type,
                "requested": rule_network_element_type,
            },
        )

    _validate_task_upload_metadata(
        package_kind=package_kind,
        province=province,
        operator=operator,
        product=product,
        rule_network_element_type=rule_network_element_type,
    )

    if not scene_package.is_file():
        scene_package.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(temp_path, scene_package)
    response.headers["Location"] = f"/api/v3/tasks/{task_id}"
    return TaskCreated(task_id=task_id)


@v3_router.post("/tasks", response_model=TaskCreated, status_code=202, operation_id="createTaskV3")
async def create_task_v3(
    response: Response,
    package_file: UploadFile = File(...),
    package_kind: PackageKind = Form(...),
    name: str | None = Form(None),
    province: str | None = Form(None),
    operator: str | None = Form(None),
    product: str | None = Form(None),
    rule_network_element_type: str | None = Form(None),
) -> TaskCreated:
    """创建 v3 任务；版本和设备身份不允许人工输入。"""
    filename = PureWindowsPath(package_file.filename or "package.zip").name or "package.zip"
    if len(filename.encode("utf-8")) > 255:
        raise AppError("invalid_filename", "数据包文件名过长，请限制在 255 字节内", 400)
    if not filename.lower().endswith((".zip", ".tar", ".gz", ".tgz")):
        raise AppError("invalid_package", "仅支持 zip/tar.gz 数据包", 400)
    task_id = generate_task_id(filename)
    temp_path: Path | None = None
    created: TaskCreated | None = None
    try:
        checksum, size, temp_path = await _receive_upload(package_file)
        if size == 0:
            raise AppError("invalid_package", "数据包不能为空", 400)
        if size > settings.max_upload_mb * 1024 * 1024:
            raise AppError("package_too_large", f"数据包超过 {settings.max_upload_mb}MB 限制", 413)
        requested_product = product.strip().upper() if product else None
        requested_rule_type = rule_network_element_type.strip().upper() if rule_network_element_type else None
        if task_service.exists(task_id):
            return _resolve_existing_task(
                task_id=task_id,
                filename=filename,
                checksum=checksum,
                package_kind=package_kind,
                product=requested_product,
                rule_network_element_type=requested_rule_type,
                province=province,
                operator=operator,
                temp_path=temp_path,
                response=response,
            )
        normalized_product, normalized_rule_type = _validate_task_upload_metadata(
            package_kind=package_kind,
            province=province,
            operator=operator,
            product=product,
            rule_network_element_type=rule_network_element_type,
        )
        created = task_service.reserve(
            filename,
            name,
            province.strip() if province and province.strip() else None,
            operator.strip() if operator and operator.strip() else None,
            None,
            product=normalized_product,
            package_kind=package_kind,
            rule_network_element_type=normalized_rule_type,
        )
        task_dir = settings.uploads / created.task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        # 首次接收的 checksum 是恢复现场与冲突判定的唯一依据，创建即落库。
        task_db.set_package_checksum(created.task_id, checksum)
        shutil.copyfile(temp_path, task_dir / filename)
        response.headers["Location"] = f"/api/v3/tasks/{created.task_id}"
        task_service.submit(created.task_id)
        return created
    except Exception:
        if created is not None:
            task_service.discard(created.task_id)
            shutil.rmtree(settings.uploads / created.task_id, ignore_errors=True)
            shutil.rmtree(settings.output / created.task_id, ignore_errors=True)
        raise
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


@router.get("/inventory/devices", response_model=InventoryDeviceList, operation_id="listInventoryDevices")
def list_inventory_devices(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    province: str | None = None,
    operator: str | None = None,
    quality_status: str = Query("all", pattern="^(all|issue)$"),
) -> InventoryDeviceList:
    items, total = inventory_queries.list_devices(
        page=page,
        page_size=page_size,
        province=province,
        operator=operator,
        quality_status=quality_status,
    )
    return InventoryDeviceList(items=items, total=total, page=page, page_size=page_size)


@router.get("/inventory/devices/{device_id}", response_model=InventoryDevice, operation_id="getInventoryDevice")
def get_inventory_device(device_id: str = PathParam()) -> InventoryDevice:
    device = inventory_queries.get_device(device_id)
    if device is None:
        raise AppError("not_found", "设备不存在", 404)
    return device


@router.delete(
    "/inventory/devices/{device_id}",
    status_code=204,
    operation_id="deleteInventoryDevice",
)
def delete_inventory_device(
    device_id: str = PathParam(),
    auth: AuthSession = Depends(require_role("admin")),
) -> Response:
    try:
        inventory_maintenance.delete_device(device_id, operator_name=auth.username)
    except InventoryMaintenanceError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return Response(status_code=204)


@router.get(
    "/inventory/devices/{device_id}/observations",
    response_model=InventoryObservationList,
    operation_id="listInventoryObservations",
)
def list_inventory_observations(
    device_id: str = PathParam(),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    site_key: str | None = None,
) -> InventoryObservationList:
    items, total = inventory_queries.list_observations(
        device_id,
        page=page,
        page_size=page_size,
        order=order,
        site_key=site_key,
    )
    return InventoryObservationList(items=items, total=total, page=page, page_size=page_size)


@router.get(
    "/inventory/devices/{device_id}/version-history",
    response_model=InventoryVersionHistory,
    operation_id="getInventoryVersionHistory",
)
def get_inventory_version_history(
    device_id: str = PathParam(),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
) -> InventoryVersionHistory:
    items, total = inventory_queries.get_version_history(device_id, page=page, page_size=page_size)
    return InventoryVersionHistory(items=items, total=total, page=page, page_size=page_size)


@router.get(
    "/inventory/quality-issues",
    response_model=InventoryQualityIssueList,
    operation_id="listInventoryQualityIssues",
)
def list_inventory_quality_issues(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    issue_type: InventoryQualityIssueType | None = None,
    province: str | None = None,
    operator: str | None = None,
    task_id: str | None = None,
    device_id: str | None = None,
) -> InventoryQualityIssueList:
    items, total = inventory_queries.list_quality_issues(
        page=page,
        page_size=page_size,
        issue_type=issue_type,
        province=province,
        operator=operator,
        task_id=task_id,
        device_id=device_id,
    )
    return InventoryQualityIssueList(items=items, total=total, page=page, page_size=page_size)


@router.get("/overview", response_model=OverviewSummary, operation_id="getOverviewV2")
def get_overview_v2() -> OverviewSummary:
    return build_overview()


@router.get("/tasks", response_model=TaskListResponse, operation_id="listTasksV2")
def list_tasks_v2(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    status: str | None = None,
) -> TaskListResponse:
    items, total = task_service.list_tasks(page, page_size, status)
    return TaskListResponse(items=items, total=total, page=page, page_size=page_size)


@router.patch("/tasks/{task_id}/device-id", response_model=TaskSummary, operation_id="updateTaskDeviceIdV2")
def update_task_device_id_v2(
    task_id: str = PathParam(),
    body: TaskDeviceIdUpdateRequest = ...,
    _auth: AuthSession = Depends(require_role("admin")),
) -> TaskSummary:
    try:
        return task_service.update_device_id(task_id, body.device_id)
    except TaskDeviceIdError as exc:
        raise AppError(exc.code, exc.message, exc.status_code) from exc


@router.get(
    "/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}/version-candidates",
    response_model=MeasurementVersionCandidateList,
    operation_id="getMeasurementVersionCandidatesV2",
)
def get_measurement_version_candidates_v2(
    period_minutes: OptionalIntQuery,
    task_id: str = PathParam(),
    rule_code: str = PathParam(),
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
    object_key: str = Query(...),
) -> MeasurementVersionCandidateList:
    """按设备返回系统版本候选；不读取历史点位。"""
    if task_service.get(task_id) is None:
        raise AppError("not_found", "任务不存在", 404)
    if not _rule_exists(task_id, rule_code):
        raise AppError("not_found", "规则不存在", 404)
    try:
        return get_version_candidates(
            task_id,
            rule_code=rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            object_key=object_key,
            period_minutes=period_minutes,
        )
    except FileNotFoundError as exc:
        raise AppError("not_found", "任务不存在", 404) from exc


@router.get(
    "/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}/version-compare",
    response_model=MeasurementVersionComparison,
    operation_id="getMeasurementVersionCompareV2",
)
def get_measurement_version_compare_v2(
    period_minutes: OptionalIntQuery,
    baseline_task_id: str = Query(...),
    task_id: str = PathParam(),
    rule_code: str = PathParam(),
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
    object_key: str = Query(...),
) -> MeasurementVersionComparison:
    """按需返回同设备不同版本的单指标任务对比。"""
    if task_service.get(task_id) is None:
        raise AppError("not_found", "任务不存在", 404)
    if not _rule_exists(task_id, rule_code):
        raise AppError("not_found", "规则不存在", 404)
    try:
        return get_version_compare(
            task_id,
            rule_code=rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            object_key=object_key,
            period_minutes=period_minutes,
            baseline_task_id=baseline_task_id,
        )
    except FileNotFoundError as exc:
        raise AppError("not_found", "任务不存在", 404) from exc


@router.get(
    "/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}/history-trend",
    response_model=MeasurementHistoryTrend,
    operation_id="getMeasurementHistoryTrendV2",
)
def get_measurement_history_trend_v2(
    period_minutes: OptionalIntQuery,
    task_id: str = PathParam(),
    rule_code: str = PathParam(),
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
    object_key: str = Query(...),
) -> MeasurementHistoryTrend:
    """按需返回单指标跨任务历史趋势；历史索引缺失时明确降级。"""
    if task_service.get(task_id) is None:
        raise AppError("not_found", "任务不存在", 404)
    if not _rule_exists(task_id, rule_code):
        raise AppError("not_found", "规则不存在", 404)
    try:
        return get_history_trend(
            task_id,
            rule_code=rule_code,
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            object_key=object_key,
            period_minutes=period_minutes,
        )
    except FileNotFoundError as exc:
        raise AppError("not_found", "任务不存在", 404) from exc


@router.get("/tasks/{task_id}", response_model=InspectionTask, operation_id="getTaskV2")
def get_task_v2(task_id: str = PathParam()) -> InspectionTask:
    task = task_service.get(task_id)
    if task is None:
        raise AppError("not_found", "任务不存在", 404)
    system = task.system
    if system is None:
        return task
    return task.model_copy(
        update={
            "system": system.model_copy(
                update={
                    "rules": [
                        rule.model_copy(update={"metadata": {}, "metrics": [], "findings": []}) for rule in system.rules
                    ]
                }
            )
        }
    )


@router.delete("/tasks/{task_id}", status_code=204, operation_id="deleteTaskV2")
def delete_task_v2(task_id: str = PathParam()) -> Response:
    try:
        result = task_service.delete(task_id)
    except TaskDeleteError as exc:
        raise AppError(
            "task_delete_failed",
            f"任务删除失败: {exc.reason}",
            500,
            detail={
                "task_id": exc.task_id,
                "locations": exc.locations,
                "failed_path": exc.failed_path,
                "path_length": exc.path_length,
                "path_limit": exc.path_limit,
            },
        ) from exc
    if result == DeleteResult.BUSY:
        raise AppError("task_busy", "任务正在排队或执行，不能删除", 409)
    if result == DeleteResult.NOT_FOUND:
        raise AppError("not_found", "任务不存在", 404)
    return Response(status_code=204)


@router.post("/tasks/{task_id}/rerun", response_model=TaskCreated, status_code=202, operation_id="rerunTaskV2")
def rerun_task_v2(
    task_id: str = PathParam(),
    body: RerunRequest | None = None,
) -> TaskCreated:
    codes = body.rule_codes if body else None
    if codes:
        registry.load_all()
        registered = set(registry.codes())
        unknown = [code for code in codes if code not in registered]
        if unknown:
            raise AppError("unknown_rule", f"规则不存在: {', '.join(unknown)}", 400)
    try:
        accepted = task_service.rerun(task_id, codes)
    except TaskRebuildError as exc:
        raise AppError(exc.code, exc.message, exc.status_code) from exc
    if not accepted:
        raise AppError("not_found", "任务不存在或数据包缺失", 404)
    return TaskCreated(task_id=task_id)


@router.post(
    "/tasks/{task_id}/rebuild",
    response_model=TaskCreated,
    status_code=202,
    operation_id="rebuildTaskV2",
)
def rebuild_task_v2(
    response: Response,
    body: RebuildRequest,
    task_id: str = PathParam(),
) -> TaskCreated:
    try:
        accepted = task_service.rebuild(task_id, body)
    except TaskRebuildError as exc:
        raise AppError(exc.code, exc.message, exc.status_code) from exc
    if not accepted:
        raise AppError("not_found", "任务不存在", 404)
    response.headers["Location"] = f"/api/v2/tasks/{task_id}"
    return TaskCreated(task_id=task_id)


@router.get("/tasks/{task_id}/report", response_class=HTMLResponse, operation_id="getReportV2")
def get_report_v2(task_id: str = PathParam()) -> HTMLResponse:
    report = settings.output / task_id / "report.html"
    if not report.exists():
        if task_db.task_exists(task_id) and not (settings.output / task_id).is_dir():
            raise AppError("scene_cleaned", SCENE_CLEANED_REPORT_MESSAGE, 410)
        raise AppError("not_found", "报告未生成", 404)
    return HTMLResponse(report.read_text(encoding="utf-8"))


@router.get("/tasks/{task_id}/logs", response_model=TaskLogs, operation_id="getTaskLogsV2")
def get_task_logs_v2(task_id: str = PathParam()) -> TaskLogs:
    log_file = settings.output / task_id / "execution.log"
    if not log_file.exists():
        if task_db.task_exists(task_id) and not (settings.output / task_id).is_dir():
            raise AppError("scene_cleaned", SCENE_CLEANED_LOG_MESSAGE, 410)
        raise AppError("not_found", "执行日志未生成", 404)
    entries: list[LogEntry] = []
    for line in log_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
            entries.append(
                LogEntry(
                    ts=raw["ts"],
                    level=raw["level"],
                    message=raw["message"],
                    rule_code=raw.get("rule_code"),
                    detail={k: v for k, v in raw.items() if k not in ("ts", "level", "message", "rule_code")},
                )
            )
        except (json.JSONDecodeError, KeyError, TypeError):
            # 损坏的历史日志行不阻断任务诊断，API 返回仍可读取的日志前缀。
            continue
    return TaskLogs(task_id=task_id, entries=entries)


KPI_SERIES_MAX_POINTS = 200


def _load_system_json(task_id: str) -> SystemInspection:
    """系统结果：SQLite 快照优先；历史现场兜底时保留损坏文件的明确提示。

    对外语义与 ``system.json`` 一致：rules 为摘要（metadata 已清空），
    完整规则明细由单规则结果接口提供。
    """
    task = task_service.get(task_id)
    if task is not None and task.system is not None:
        return summary_system(task.system)
    path = settings.output / task_id / "system.json"
    if path.exists():
        try:
            return SystemInspection.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError, ValidationError) as exc:
            raise AppError("corrupt_data", "系统结果文件损坏或不可读，请重跑该任务", 503) from exc
    raise AppError("not_found", "系统结果未生成", 404)


def _rule_exists(task_id: str, rule_code: str) -> bool:
    """规则结果存在性：库内规则行优先；历史现场按文件是否存在兜底。

    只做存在性判断，不解析现场占位/损坏文件，保持既有"文件存在即 404 之外"语义。
    """
    if load_rule_result_from_db(task_id, rule_code) is not None:
        return True
    return (settings.output / task_id / "rules" / f"{rule_code}.json").is_file()


def _load_rule(task_id: str, rule_code: str) -> RuleResult | None:
    """规则结果：库优先，历史现场（尚未回填）兜底。"""
    rule = load_rule_result_from_db(task_id, rule_code)
    if rule is not None:
        return rule
    rule = load_rule_result(settings.output, task_id, rule_code)
    if rule is not None:
        return rule
    try:
        system = _load_system_json(task_id)
    except AppError:
        return None
    return next((item for item in system.rules if item.code == rule_code), None)


@router.get("/tasks/{task_id}/system", response_model=SystemInspection, operation_id="getSystemV2")
def get_system_v2(
    task_id: str = PathParam(),
    exclude_details: bool = False,
) -> SystemInspection:
    system = _load_system_json(task_id)
    if not exclude_details:
        return system
    return system.model_copy(
        update={
            "rules": [rule.model_copy(update={"metadata": {}, "metrics": [], "findings": []}) for rule in system.rules]
        }
    )


@router.get("/tasks/{task_id}/rules/{rule_code}", response_model=RuleResult, operation_id="getRuleResultV2")
def get_rule_result_v2(
    task_id: str = PathParam(),
    rule_code: str = PathParam(),
    exclude_records: bool = Query(default=False, description="是否移除 KPI 明细记录，只保留首屏摘要。"),
) -> RuleResult:
    registry.load_all()
    registered = {rule.code: rule for rule in registry.all(include_hidden=True)}
    if registered.get(rule_code) is not None and registered[rule_code].hidden:
        raise AppError("not_found", "规则结果不存在", 404)
    rule = _load_rule(task_id, rule_code)
    if rule is None:
        raise AppError("not_found", "规则结果不存在", 404)
    return summarize_kpi_result(rule) if exclude_records else rule


@router.get(
    "/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}",
    response_model=MeasurementMetricDetail,
    operation_id="getMeasurementMetricDetailV2",
)
def get_measurement_metric_detail_v2(
    task_id: str = PathParam(),
    rule_code: str = PathParam(),
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
) -> MeasurementMetricDetail:
    """按需返回单个 KPI 指标的完整明细。"""
    registry.load_all()
    if rule_code != "kpi.measurement_units" or rule_code not in {rule.code for rule in registry.all()}:
        raise AppError("not_found", "规则结果不存在", 404)
    rule = _load_rule(task_id, rule_code)
    if rule is None:
        raise AppError("not_found", "规则结果不存在", 404)
    metric = find_kpi_metric_detail(
        rule,
        measurement_unit_id=measurement_unit_id,
        metric_resource_id=metric_resource_id,
    )
    if metric is None:
        raise AppError("not_found", "指标明细不存在", 404)
    return MeasurementMetricDetail(
        task_id=task_id,
        rule_code=rule_code,
        measurement_unit_id=measurement_unit_id,
        metric=metric,
    )


@router.get(
    "/tasks/{task_id}/rules/{rule_code}/daily-health/{measurement_unit_id}/{metric_resource_id}",
    response_model=KpiDailyHealthMetricDetail,
    operation_id="getKpiDailyHealthMetricV2",
)
def get_kpi_daily_health_metric_v2(
    task_id: str = PathParam(),
    rule_code: str = PathParam(),
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
) -> KpiDailyHealthMetricDetail:
    """返回单指标当前判定、昨日趋势和 7 日证据。"""
    try:
        result = get_kpi_daily_health_metric(
            task_id,
            rule_code,
            measurement_unit_id,
            metric_resource_id,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiDailyHealthMetricDetail.model_validate(result)


@router.get("/inspectors", response_model=list[InspectorInfo], operation_id="listInspectorsV2")
def list_inspectors_v2(category: str | None = None, include_hidden: bool = False) -> list[InspectorInfo]:
    registry.load_all()
    rules = registry.all(include_hidden=include_hidden)
    if category:
        rules = [r for r in rules if r.category.value == category]
    return [
        InspectorInfo(
            code=r.code,
            name=r.name,
            category=r.category,
            severity=r.severity,
            priority=r.priority,
            rule_version=r.rule_version,
            hidden=r.hidden,
            description=r.description,
            recommendation=r.recommendation,
            source_patterns=list(r.source_patterns or []),
            outputs={
                "metrics": [m.__dict__ if hasattr(m, "__dict__") else m for m in r.outputs_metrics],
            },
            params=r.params,
        )
        for r in rules
    ]


@router.get(
    "/inspector-states",
    response_model=InspectorStateListResponse,
    operation_id="listInspectorStatesV2",
)
def list_inspector_states_v2(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    category: str | None = None,
    enabled: bool | None = None,
    search: str | None = None,
) -> InspectorStateListResponse:
    """返回普通规则启停状态分页列表。"""
    try:
        return list_rule_states(
            page,
            page_size,
            category=category,
            enabled=enabled,
            search=search,
        )
    except ValueError as exc:
        raise AppError("invalid_scan_config", str(exc), 400) from exc


@router.put(
    "/inspector-states/{rule_code}/enabled",
    response_model=InspectorState,
    operation_id="updateInspectorStateV2",
)
def update_inspector_state_v2(
    body: RuleStateUpdateRequest,
    rule_code: str = PathParam(),
    _auth: AuthSession = Depends(require_role("admin")),
) -> InspectorState:
    """更新一条普通规则的启停状态。"""
    try:
        return update_rule_state(rule_code, body.enabled)
    except RuleStateError as exc:
        raise AppError(exc.code, exc.message, exc.status_code) from exc
    except ValueError as exc:
        raise AppError("invalid_scan_config", str(exc), 400) from exc


@router.get("/dicts", response_model=DictsResponse, operation_id="listDictsV2")
def list_dicts_v2() -> DictsResponse:
    return load_dicts()


@router.put("/dicts/{dict_name}", response_model=list[DictItem], operation_id="updateDictV2")
def update_dict_v2(
    dict_name: str = PathParam(),
    body: DictUpdateRequest | None = None,
    _auth: AuthSession = Depends(require_role("admin")),
) -> list[DictItem]:
    if dict_name not in DICT_NAMES:
        raise AppError("invalid_dict", f"字典不存在: {dict_name}", 400)
    if body is None:
        raise AppError("bad_request", "缺少字典项", 400)
    path = settings.config / "dicts.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    items = raw.get(dict_name, [])
    replaced = False
    for item in items:
        if item["code"] == body.code:
            item["name"] = body.name
            replaced = True
            break
    if not replaced:
        items.append({"code": body.code, "name": body.name})
    raw[dict_name] = items
    path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return [DictItem(code=i["code"], name=i["name"]) for i in items]


# --- Measurement units (v5) ---


@v5_router.post(
    "/kpi/measurement-units/import",
    response_model=KpiMeasurementImportResult,
    operation_id="importKpiMeasurementUnitsV5",
)
async def import_kpi_measurement_units_v5(
    file: UploadFile = File(), _auth: AuthSession = Depends(require_role("admin"))
) -> KpiMeasurementImportResult:
    content = await file.read()
    try:
        result = import_resource_csv(io.BytesIO(content))
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementImportResult.model_validate(result)


@v5_router.get(
    "/kpi/measurement-units",
    response_model=KpiMeasurementUnitList,
    operation_id="listKpiMeasurementUnitsV5",
)
def list_kpi_measurement_units_v5(
    search: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
) -> KpiMeasurementUnitList:
    result = list_measurement_units(search=search, enabled=enabled)
    start = (page - 1) * page_size
    items = result["items"][start : start + page_size]
    return KpiMeasurementUnitList(total=result["total"], items=items)


@v5_router.patch(
    "/kpi/measurement-units/{resource_id}",
    response_model=dict,
    operation_id="setKpiMeasurementUnitEnabledV5",
)
def set_kpi_measurement_unit_enabled_v5(
    resource_id: str = PathParam(),
    body: KpiMeasurementEnabledRequest | None = None,
    _auth: AuthSession = Depends(require_role("admin")),
) -> dict:
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        return set_measurement_unit_enabled(resource_id, body.enabled)
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc


@v5_router.get(
    "/kpi/measurement-bindings",
    response_model=KpiMeasurementBindingList,
    operation_id="listKpiMeasurementBindingsV5",
)
def list_kpi_measurement_bindings_v5(
    measurement_unit_id: str | None = Query(default=None),
    unit_search: str | None = Query(default=None, description="按测量单元资源 ID、中文名或英文名模糊过滤绑定关系。"),
    status: str | None = Query(default=None),
    search: str | None = Query(
        default=None,
        description="按指标 ID、基础列名、测量单元 ID/名称、任务 ID 或来源文件模糊过滤。",
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
) -> KpiMeasurementBindingList:
    result = list_measurement_bindings(measurement_unit_id, status, search, unit_search=unit_search)
    start = (page - 1) * page_size
    items = result["items"][start : start + page_size]
    return KpiMeasurementBindingList(total=result["total"], items=items)


@v5_router.post(
    "/kpi/measurement-bindings/batch-confirm",
    response_model=KpiMeasurementBindingBatchConfirmResponse,
    operation_id="batchConfirmKpiMeasurementBindingsV5",
)
def batch_confirm_kpi_measurement_bindings_v5(
    body: KpiMeasurementBindingBatchConfirmRequest,
    _auth: AuthSession = Depends(require_role("admin")),
) -> KpiMeasurementBindingBatchConfirmResponse:
    try:
        result = batch_confirm_measurement_bindings(body.binding_ids)
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementBindingBatchConfirmResponse.model_validate(result)


@v5_router.patch(
    "/kpi/measurement-bindings/{binding_id}",
    response_model=dict,
    operation_id="setKpiMeasurementBindingStatusV5",
)
def set_kpi_measurement_binding_status_v5(
    binding_id: int = PathParam(),
    body: KpiMeasurementBindingStatusRequest | None = None,
    _auth: AuthSession = Depends(require_role("admin")),
) -> dict:
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        return set_measurement_binding_status(binding_id, body.status, body.enabled)
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc


@v5_router.get(
    "/kpi/measurement-resources",
    response_model=KpiMeasurementResourceList,
    operation_id="listKpiMeasurementResourcesV5",
)
def list_kpi_measurement_resources_v5(
    kind: str | None = Query(default=None),
    search: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    _auth: AuthSession = Depends(require_role("admin")),
) -> KpiMeasurementResourceList:
    try:
        result = list_measurement_resources(kind, search, enabled, page, page_size)
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementResourceList.model_validate(result)


@v5_router.post(
    "/kpi/measurement-bindings/{binding_id}/register-metric",
    response_model=KpiMeasurementMetricRegisterResponse,
    operation_id="registerKpiMeasurementMetricV5",
)
def register_kpi_measurement_metric_v5(
    binding_id: int = PathParam(),
    body: KpiMeasurementMetricRegisterRequest | None = None,
    _auth: AuthSession = Depends(require_role("admin")),
) -> KpiMeasurementMetricRegisterResponse:
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        binding, metric = register_metric_for_binding(
            binding_id,
            name_zh=body.name_zh,
            name_en=body.name_en,
            bind_existing_resource_id=body.bind_existing_resource_id,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementMetricRegisterResponse(
        binding=KpiMeasurementBinding.model_validate(binding),
        metric=KpiMeasurementResource.model_validate(metric),
    )


@v5_router.patch(
    "/kpi/measurement-resources/{resource_id}",
    response_model=KpiMeasurementResource,
    operation_id="updateKpiMeasurementResourceV5",
)
def update_kpi_measurement_resource_v5(
    resource_id: str = PathParam(),
    body: KpiMeasurementResourceUpdateRequest | None = None,
    _auth: AuthSession = Depends(require_role("admin")),
) -> KpiMeasurementResource:
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        metric = update_manual_metric(
            resource_id,
            name_zh=body.name_zh,
            name_en=body.name_en,
            enabled=body.enabled,
            display_order=body.display_order,
            metric_group=body.metric_group,
            direction=body.direction,
            importance=body.importance,
            warning_threshold=body.warning_threshold,
            critical_threshold=body.critical_threshold,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementResource.model_validate(metric)


@v5_router.get(
    "/kpi/metric-maintenance-configs",
    response_model=KpiMetricMaintenanceConfigList,
    operation_id="listKpiMetricMaintenanceConfigsV5",
)
def list_kpi_metric_maintenance_configs_v5(
    measurement_unit_id: str | None = Query(default=None),
    metric_resource_id: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> KpiMetricMaintenanceConfigList:
    """分页读取指标维护配置，供维护人员核对口径。"""
    try:
        result = list_metric_maintenance_configs(
            measurement_unit_id=measurement_unit_id,
            metric_resource_id=metric_resource_id,
            enabled=enabled,
            page=page,
            page_size=page_size,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMetricMaintenanceConfigList.model_validate(result)


@v5_router.get(
    "/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}",
    response_model=KpiMetricMaintenanceConfig,
    operation_id="getKpiMetricMaintenanceConfigV5",
)
def get_kpi_metric_maintenance_config_v5(
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
) -> KpiMetricMaintenanceConfig:
    """读取单个已绑定指标的有效维护配置。"""
    try:
        result = get_metric_maintenance_config(measurement_unit_id, metric_resource_id)
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMetricMaintenanceConfig.model_validate(result)


@v5_router.patch(
    "/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}",
    response_model=KpiMetricMaintenanceConfig,
    operation_id="updateKpiMetricMaintenanceConfigV5",
)
def update_kpi_metric_maintenance_config_v5(
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
    body: KpiMetricMaintenanceConfigUpdateRequest | None = None,
    auth: AuthSession = Depends(require_role("admin")),
) -> KpiMetricMaintenanceConfig:
    """更新维护口径并记录操作审计。"""
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        result = update_metric_maintenance_config(
            measurement_unit_id,
            metric_resource_id,
            body.model_dump(exclude_unset=True),
            actor=auth.username,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMetricMaintenanceConfig.model_validate(result)


@v5_router.get(
    "/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}/audits",
    response_model=KpiMetricMaintenanceAuditList,
    operation_id="listKpiMetricMaintenanceAuditsV5",
)
def list_kpi_metric_maintenance_audits_v5(
    measurement_unit_id: str = PathParam(),
    metric_resource_id: str = PathParam(),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> KpiMetricMaintenanceAuditList:
    """分页读取单个指标的维护配置审计。"""
    try:
        result = list_metric_maintenance_audits(
            measurement_unit_id,
            metric_resource_id,
            page=page,
            page_size=page_size,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMetricMaintenanceAuditList.model_validate(result)


@v5_router.get(
    "/kpi/measurement-derived",
    response_model=KpiMeasurementDerivedList,
    operation_id="listKpiMeasurementDerivedV5",
)
def list_kpi_measurement_derived_v5(
    measurement_unit_id: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
) -> KpiMeasurementDerivedList:
    """分页读取成功率等派生指标定义。"""
    try:
        result = list_measurement_derived(
            measurement_unit_id=measurement_unit_id,
            enabled=enabled,
            page=page,
            page_size=page_size,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementDerivedList.model_validate(result)


@v5_router.get(
    "/kpi/measurement-derived/{derived_id}",
    response_model=KpiMeasurementDerived,
    operation_id="getKpiMeasurementDerivedV5",
)
def get_kpi_measurement_derived_v5(derived_id: int = PathParam()) -> KpiMeasurementDerived:
    """读取单条派生指标定义。"""
    try:
        result = get_measurement_derived(derived_id)
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementDerived.model_validate(result)


@v5_router.patch(
    "/kpi/measurement-derived/{derived_id}",
    response_model=KpiMeasurementDerived,
    operation_id="updateKpiMeasurementDerivedV5",
)
def update_kpi_measurement_derived_v5(
    derived_id: int = PathParam(),
    body: KpiMeasurementDerivedUpdateRequest | None = None,
    auth: AuthSession = Depends(require_role("admin")),
) -> KpiMeasurementDerived:
    """更新派生指标依赖或启用状态。"""
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        result = update_measurement_derived(
            derived_id,
            body.model_dump(exclude_unset=True),
            actor=auth.username,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementDerived.model_validate(result)


@v5_router.post(
    "/kpi/measurement-derived",
    response_model=KpiMeasurementDerived,
    status_code=201,
    operation_id="createKpiMeasurementDerivedV5",
)
def create_kpi_measurement_derived_v5(
    body: KpiMeasurementDerivedCreateRequest | None = None,
    _auth: AuthSession = Depends(require_role("admin")),
) -> KpiMeasurementDerived:
    if body is None:
        raise AppError("invalid_request", "请求体不能为空", 400)
    try:
        result = create_measurement_derived(
            body.measurement_unit_id,
            body.metric_resource_id,
            body.numerator_metric_id,
            body.denominator_metric_id,
            template=body.template,
        )
    except KpiMeasurementError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return KpiMeasurementDerived.model_validate(result)


# --- Auth (v1) ---


@v1_router.post("/auth/login", response_model=LoginResponseV1, operation_id="loginV1")
def auth_login(body: LoginRequestV1) -> LoginResponseV1:
    try:
        result = login(body.username, body.password)
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return LoginResponseV1(**result)


@v1_router.post("/auth/logout", operation_id="logoutV1")
def auth_logout(authorization: str | None = Header(None)) -> dict:
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    try:
        logout(token)
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return {"ok": True}


@v1_router.get("/auth/me", response_model=UserInfoV1, operation_id="getMeV1")
def auth_me(user=Depends(get_current_user)) -> UserInfoV1:
    return UserInfoV1(username=user.username, role=user.role)


@v1_router.get("/users", response_model=UserListResponseV1, operation_id="listUsersV1")
def list_users_v1(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    _auth: AuthSession = Depends(require_role("admin")),
) -> UserListResponseV1:
    try:
        return UserListResponseV1(**list_users(page, page_size))
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc


@v1_router.post("/users", response_model=UserV1, status_code=201, operation_id="createUserV1")
def create_user_v1(
    body: UserCreateRequestV1,
    _auth: AuthSession = Depends(require_role("admin")),
) -> UserV1:
    try:
        user = create_user(body.username, body.password, body.role)
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return UserV1(**user)


@v1_router.patch("/users/{username}", response_model=UserV1, operation_id="updateUserV1")
def update_user_v1(
    body: UserRoleRequestV1,
    username: str = PathParam(),
    auth: AuthSession = Depends(require_role("admin")),
) -> UserV1:
    try:
        user = update_user_role(username, body.role, auth.username)
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return UserV1(**user)


@v1_router.put("/users/{username}/password", response_model=UserV1, operation_id="resetUserPasswordV1")
def reset_user_password_v1(
    body: UserPasswordRequestV1,
    username: str = PathParam(),
    _auth: AuthSession = Depends(require_role("admin")),
) -> UserV1:
    try:
        user = reset_user_password(username, body.new_password)
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return UserV1(**user)


@v1_router.delete("/users/{username}", status_code=204, operation_id="deleteUserV1")
def delete_user_v1(
    username: str = PathParam(),
    auth: AuthSession = Depends(require_role("admin")),
) -> Response:
    try:
        delete_user(username, auth.username)
    except AuthError as exc:
        raise AppError(exc.code, exc.message, exc.status_code, exc.detail) from exc
    return Response(status_code=204)
