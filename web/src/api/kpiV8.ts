import type { components } from "./client";
import { v8Client } from "./http";

/**
 * KPI v8 生成式客户端的页面门面。
 * 页面不得直接拼接 v8 路径；OpenAPI 路径与参数序列化只允许在此处发生。
 */

export type KpiMeasurementUnitV8 = components["schemas"]["KpiMeasurementUnitV8"];
export type KpiMeasurementUnitPageV8 = components["schemas"]["KpiMeasurementUnitPageV8"];
export type KpiMeasurementUnitPatchV8 = components["schemas"]["KpiMeasurementUnitPatchV8"];
export type KpiMeasurementUnitCreateV8 = components["schemas"]["KpiMeasurementUnitCreateV8"];
export type KpiObservedColumnV8 = components["schemas"]["KpiObservedColumnV8"];
export type KpiPendingItemV8 = components["schemas"]["KpiPendingItemV8"];
export type KpiPendingPageV8 = components["schemas"]["KpiPendingPageV8"];
export type KpiPendingResolveV8 = components["schemas"]["KpiPendingResolveV8"];
export type KpiPendingKindV8 = components["schemas"]["KpiPendingKindV8"];
export type KpiTaskResultV8 = components["schemas"]["KpiTaskResultV8"];
export type KpiUnitResultV8 = components["schemas"]["KpiUnitResultV8"];
export type KpiMetricResultV8 = components["schemas"]["KpiMetricResultV8"];
export type KpiEvidenceV8 = components["schemas"]["KpiEvidenceV8"];
export type KpiThresholdV8 = components["schemas"]["KpiThresholdV8"];
export type KpiThresholdsV8 = components["schemas"]["KpiThresholdsV8"];
export type KpiThresholdsPutV8 = components["schemas"]["KpiThresholdsPutV8"];
export type KpiBaselineV8 = components["schemas"]["KpiBaselineV8"];
export type KpiBaselinePageV8 = components["schemas"]["KpiBaselinePageV8"];
export type KpiBaselineCreateV8 = components["schemas"]["KpiBaselineCreateV8"];
export type KpiBaselineSuggestionV8 = components["schemas"]["KpiBaselineSuggestionV8"];
export type KpiBaselineSuggestionPageV8 = components["schemas"]["KpiBaselineSuggestionPageV8"];
export type KpiComparisonItemV8 = components["schemas"]["KpiComparisonItemV8"];
export type KpiTaskComparisonV8 = components["schemas"]["KpiTaskComparisonV8"];

export interface KpiMeasurementUnitListQueryV8 {
  keyword?: string;
  enabled?: boolean;
  page?: number;
  page_size?: number;
}

function requireData<T>(data: T | undefined, message: string): T {
  if (data === undefined) {
    throw new Error(message);
  }
  return data;
}

function requireNoError(error: unknown, message: string): void {
  if (error) {
    if (typeof error === "object" && error !== null && "message" in error) {
      const nested = (error as { message?: unknown }).message;
      if (typeof nested === "string" && nested) throw new Error(nested);
    }
    throw new Error(message);
  }
}

/** 读取动态测量单元列表。 */
export async function listKpiMeasurementUnitsV8(
  query: KpiMeasurementUnitListQueryV8 = {},
): Promise<KpiMeasurementUnitPageV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/measurement-units", {
    params: {
      query: {
        ...(query.keyword ? { keyword: query.keyword } : {}),
        ...(query.enabled === undefined ? {} : { enabled: query.enabled }),
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到 v8 测量单元");
}

/** 管理员创建动态测量单元。 */
export async function createKpiMeasurementUnitV8(
  body: KpiMeasurementUnitCreateV8,
): Promise<KpiMeasurementUnitV8> {
  const { data, error } = await v8Client.POST("/api/v8/kpi/measurement-units", { body });
  requireNoError(error, "测量单元创建失败");
  return requireData(data, "未返回新建的测量单元");
}

/** 更新测量单元识别片段或启停状态。 */
export async function updateKpiMeasurementUnitV8(
  unitId: string,
  patch: KpiMeasurementUnitPatchV8,
): Promise<KpiMeasurementUnitV8> {
  const { data, error } = await v8Client.PATCH("/api/v8/kpi/measurement-units/{unit_id}", {
    params: { path: { unit_id: unitId } },
    body: patch,
  });
  requireNoError(error, "测量单元更新失败");
  return requireData(data, "未返回更新后的测量单元");
}

/** 忽略一个观测指标列。 */
export async function ignoreKpiUnitColumnV8(unitId: string, columnKey: string): Promise<KpiMeasurementUnitV8> {
  const { data, error } = await v8Client.PUT(
    "/api/v8/kpi/measurement-units/{unit_id}/columns/{column_key}/ignore",
    { params: { path: { unit_id: unitId, column_key: columnKey } } },
  );
  requireNoError(error, "指标列忽略失败");
  return requireData(data, "未返回更新后的测量单元");
}

/** 恢复一个观测指标列。 */
export async function restoreKpiUnitColumnV8(unitId: string, columnKey: string): Promise<KpiMeasurementUnitV8> {
  const { data, error } = await v8Client.DELETE(
    "/api/v8/kpi/measurement-units/{unit_id}/columns/{column_key}/ignore",
    { params: { path: { unit_id: unitId, column_key: columnKey } } },
  );
  requireNoError(error, "指标列恢复失败");
  return requireData(data, "未返回更新后的测量单元");
}

/** 读取任务 v8 冻结结果。 */
export async function getKpiTaskResultV8(taskId: string): Promise<KpiTaskResultV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/tasks/{task_id}/result", {
    params: { path: { task_id: taskId } },
  });
  return requireData(data, "未读取到 v8 KPI 结果");
}

/** 按需读取单条指标证据；未打开证据时不得调用。 */
export async function getKpiEvidenceV8(
  taskId: string,
  unitId: string,
  columnKey: string,
  objectKey: string,
): Promise<KpiEvidenceV8> {
  const { data } = await v8Client.GET(
    "/api/v8/kpi/tasks/{task_id}/result/evidence/{unit_id}/{column_key}/{object_key}",
    {
      params: {
        path: { task_id: taskId, unit_id: unitId, column_key: columnKey, object_key: objectKey },
      },
    },
  );
  return requireData(data, "未读取到指标证据");
}

/** 读取跨任务去重后的待处理项。 */
export async function listKpiPendingItemsV8(query: {
  kind?: KpiPendingKindV8;
  status?: components["schemas"]["KpiPendingStatusV8"];
  page?: number;
  page_size?: number;
} = {}): Promise<KpiPendingPageV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/pending", {
    params: {
      query: {
        ...(query.kind ? { kind: query.kind } : {}),
        ...(query.status ? { status: query.status } : {}),
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到待处理项");
}

/** 读取当前生效阈值配置。 */
export async function getKpiThresholdsV8(): Promise<KpiThresholdsV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/thresholds");
  return requireData(data, "未读取到 v8 阈值配置");
}

/** 管理员整体保存阈值配置。 */
export async function putKpiThresholdsV8(body: KpiThresholdsPutV8): Promise<KpiThresholdsV8> {
  const { data, error } = await v8Client.PUT("/api/v8/kpi/thresholds", { body });
  requireNoError(error, "阈值配置保存失败");
  return requireData(data, "未返回保存后的阈值配置");
}

/** 分页读取长期基线。 */
export async function listKpiBaselinesV8(
  query: { page?: number; page_size?: number; version?: string; unit_id?: string } = {},
): Promise<KpiBaselinePageV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/baselines", {
    params: {
      query: {
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
        ...(query.version ? { version: query.version } : {}),
        ...(query.unit_id ? { unit_id: query.unit_id } : {}),
      },
    },
  });
  return requireData(data, "未读取到 v8 基线");
}

/** 从任务建议创建长期基线。 */
export async function createKpiBaselineV8(body: KpiBaselineCreateV8): Promise<KpiBaselineV8> {
  const { data, error } = await v8Client.POST("/api/v8/kpi/baselines", { body });
  requireNoError(error, "基线创建失败");
  return requireData(data, "未返回新建的 v8 基线");
}

/** 读取最近任务基线建议。 */
export async function listKpiBaselineSuggestionsV8(
  query: { page?: number; page_size?: number; version?: string; unit_id?: string } = {},
): Promise<KpiBaselineSuggestionPageV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/baselines/suggestions", {
    params: {
      query: {
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
        ...(query.version ? { version: query.version } : {}),
        ...(query.unit_id ? { unit_id: query.unit_id } : {}),
      },
    },
  });
  return requireData(data, "未读取到 v8 基线建议");
}

/** 按对象和指标读取跨任务对比。 */
export async function compareKpiTaskResultsV8(
  taskId: string,
  query: {
    unit_id: string;
    source_column_key: string;
    object_key: string;
    limit?: number;
  },
): Promise<KpiTaskComparisonV8> {
  const { data } = await v8Client.GET("/api/v8/kpi/tasks/{task_id}/comparison", {
    params: {
      path: { task_id: taskId },
      query: {
        unit_id: query.unit_id,
        source_column_key: query.source_column_key,
        object_key: query.object_key,
        ...(query.limit === undefined ? {} : { limit: query.limit }),
      },
    },
  });
  return requireData(data, "未读取到 v8 跨任务对比");
}

/** 确认或忽略待处理项。 */
export async function resolveKpiPendingItemV8(
  itemId: string,
  body: KpiPendingResolveV8,
): Promise<KpiPendingItemV8> {
  const { data, error } = await v8Client.POST("/api/v8/kpi/pending/{item_id}/resolve", {
    params: { path: { item_id: itemId } },
    body,
  });
  requireNoError(error, "待处理项处理失败");
  return requireData(data, "未返回处理后的待处理项");
}
