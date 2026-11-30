import type { components } from "./client";
import { v7Client } from "./http";

/**
 * KPI v7 生成式客户端的页面门面。
 *
 * 页面与组件不得直接拼接 `/api/v7/` 路径；路径与参数序列化只在本文件和
 * `client.ts` 生成的 operation 中出现，确保 OpenAPI 变更时由类型检查暴露。
 */

export type KpiTaskSummaryV7 = components["schemas"]["KpiTaskSummaryV7"];
export type KpiMetricResultPageV7 = components["schemas"]["KpiMetricResultPageV7"];
export type KpiMetricResultV7 = components["schemas"]["KpiMetricResultV7"];
export type KpiResultViewV7 = components["schemas"]["KpiResultViewV7Enum"];
export type KpiResultStateV7 = components["schemas"]["KpiResultStateV7"];
export type KpiStateReasonV7 = components["schemas"]["KpiStateReasonV7"];
export type KpiResultStatusV7 = components["schemas"]["KpiResultStatusV7"];
export type KpiResultMeasurementUnitV7 = components["schemas"]["KpiResultMeasurementUnitV7"];

export interface KpiMetricResultQueryV7 {
  view: KpiResultViewV7;
  page?: number;
  page_size?: number;
}

function requireData<T>(data: T | undefined, message: string): T {
  if (data === undefined) {
    throw new Error(message);
  }
  return data;
}

/** 读取任务 KPI 摘要。 */
export async function getKpiTaskSummaryV7(taskId: string): Promise<KpiTaskSummaryV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/tasks/{task_id}/summary", {
    params: { path: { task_id: taskId } },
  });
  return requireData(data, "未读取到 KPI 汇总");
}

/** 按冻结 view 分页读取任务 KPI 指标结果。 */
export async function listKpiTaskMetricsV7(
  taskId: string,
  query: KpiMetricResultQueryV7,
): Promise<KpiMetricResultPageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/tasks/{task_id}/metrics", {
    params: {
      path: { task_id: taskId },
      query: {
        view: query.view,
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到 KPI 结果");
}

export type KpiMetricEvidenceV7 = components["schemas"]["KpiMetricEvidenceV7"];
export type KpiEvidenceUnavailableReasonV7 = components["schemas"]["KpiEvidenceUnavailableReasonV7"];

/** 按需读取单条指标证据；页面未打开证据时不得调用。 */
export async function getKpiMetricEvidenceV7(
  taskId: string,
  metricResultId: string,
  generationId?: string | null,
): Promise<KpiMetricEvidenceV7> {
  const { data } = await v7Client.GET(
    "/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence",
    {
      params: {
        path: { task_id: taskId, metric_result_id: metricResultId },
        ...(generationId ? { query: { generation_id: generationId } } : {}),
      },
    },
  );
  return requireData(data, "未读取到指标证据");
}

export type KpiMeasurementUnitV7 = components["schemas"]["KpiMeasurementUnitV7"];
export type KpiMeasurementUnitPageV7 = components["schemas"]["KpiMeasurementUnitPageV7"];
export type KpiMeasurementUnitPatchV7 = components["schemas"]["KpiMeasurementUnitPatchV7"];
export type MeasurementUnitTypeV7 = components["schemas"]["MeasurementUnitTypeV7"];
export type KpiMeasurementObjectV7 = components["schemas"]["KpiMeasurementObjectV7"];
export type KpiMeasurementObjectPageV7 = components["schemas"]["KpiMeasurementObjectPageV7"];
export type KpiLifecycleStateV7 = components["schemas"]["KpiLifecycleStateV7"];
export type KpiBindingStateV7 = components["schemas"]["KpiBindingStateV7"];
export type KpiMeasurementBindingV7 = components["schemas"]["KpiMeasurementBindingV7"];
export type KpiMeasurementBindingPageV7 = components["schemas"]["KpiMeasurementBindingPageV7"];

export interface KpiMeasurementUnitListQueryV7 {
  search?: string;
  measurement_unit_type?: MeasurementUnitTypeV7;
  inspection_enabled?: boolean;
  page?: number;
  page_size?: number;
}

/** 查询固定测量单元列表。 */
export async function listKpiMeasurementUnitsV7(
  query: KpiMeasurementUnitListQueryV7 = {},
): Promise<KpiMeasurementUnitPageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/measurement-units", {
    params: {
      query: {
        ...(query.search ? { search: query.search } : {}),
        ...(query.measurement_unit_type
          ? { measurement_unit_type: query.measurement_unit_type }
          : {}),
        ...(query.inspection_enabled === undefined ? {} : { inspection_enabled: query.inspection_enabled }),
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到测量单元");
}

/** 查询单个测量单元详情。 */
export async function getKpiMeasurementUnitV7(
  measurementUnitId: string,
): Promise<KpiMeasurementUnitV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/measurement-units/{measurement_unit_id}", {
    params: { path: { measurement_unit_id: measurementUnitId } },
  });
  return requireData(data, "未读取到测量单元详情");
}

/** 更新测量单元名称或巡检开关。 */
export async function updateKpiMeasurementUnitV7(
  measurementUnitId: string,
  patch: KpiMeasurementUnitPatchV7,
): Promise<KpiMeasurementUnitV7> {
  const { data } = await v7Client.PATCH("/api/v7/kpi/measurement-units/{measurement_unit_id}", {
    params: { path: { measurement_unit_id: measurementUnitId } },
    body: patch,
  });
  return requireData(data, "未读取到更新后的测量单元");
}

export interface KpiMeasurementObjectListQueryV7 {
  search?: string;
  lifecycle_state?: KpiLifecycleStateV7;
  tag_id?: string;
  page?: number;
  page_size?: number;
}

/** 查询测量单元对象。 */
export async function listKpiMeasurementObjectsV7(
  measurementUnitId: string,
  query: KpiMeasurementObjectListQueryV7 = {},
): Promise<KpiMeasurementObjectPageV7> {
  const { data } = await v7Client.GET(
    "/api/v7/kpi/measurement-units/{measurement_unit_id}/objects",
    {
      params: {
        path: { measurement_unit_id: measurementUnitId },
        query: {
          ...(query.search ? { search: query.search } : {}),
          ...(query.lifecycle_state ? { lifecycle_state: query.lifecycle_state } : {}),
          ...(query.tag_id ? { tag_id: query.tag_id } : {}),
          page: query.page ?? 1,
          page_size: query.page_size ?? 50,
        },
      },
    },
  );
  return requireData(data, "未读取到测量单元对象");
}

export interface KpiMeasurementBindingListQueryV7 {
  measurement_unit_id?: string;
  object_key?: string;
  metric_definition_id?: string;
  state?: KpiBindingStateV7;
  search?: string;
  page?: number;
  page_size?: number;
}

/** 查询测量绑定；候选与冲突视图复用同一只读端点。 */
export async function listKpiMeasurementBindingsV7(
  query: KpiMeasurementBindingListQueryV7 = {},
): Promise<KpiMeasurementBindingPageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/measurement-bindings", {
    params: {
      query: {
        ...(query.measurement_unit_id
          ? { measurement_unit_id: query.measurement_unit_id }
          : {}),
        ...(query.object_key ? { object_key: query.object_key } : {}),
        ...(query.metric_definition_id
          ? { metric_definition_id: query.metric_definition_id }
          : {}),
        ...(query.state ? { state: query.state } : {}),
        ...(query.search ? { search: query.search } : {}),
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到测量绑定");
}

export type KpiPrimaryBehaviorV7 = components["schemas"]["KpiPrimaryBehaviorV7"];
export type KpiSourceV7 = components["schemas"]["KpiSourceV7"];
export type KpiMetricMeasurementUnitUsageV7 = components["schemas"]["KpiMetricMeasurementUnitUsageV7"];
export type KpiMetricDefinitionV7 = components["schemas"]["KpiMetricDefinitionV7"];
export type KpiMetricDefinitionPageV7 = components["schemas"]["KpiMetricDefinitionPageV7"];
export type KpiMetricDefinitionPatchV7 = components["schemas"]["KpiMetricDefinitionPatchV7"];
export type KpiTagRefV7 = components["schemas"]["KpiTagRefV7"];
export type KpiTagStateV7 = components["schemas"]["KpiTagStateV7"];
export type KpiTagV7 = components["schemas"]["KpiTagV7"];
export type KpiTagPageV7 = components["schemas"]["KpiTagPageV7"];

export interface KpiMetricDefinitionListQueryV7 {
  search?: string;
  measurement_unit_id?: string;
  primary_behavior?: KpiPrimaryBehaviorV7;
  tag_ids?: string[];
  lifecycle_state?: KpiLifecycleStateV7;
  page?: number;
  page_size?: number;
}

/** 分页查询指标定义；未识别指标由服务端安全标记为仅展示。 */
export async function listKpiMetricDefinitionsV7(
  query: KpiMetricDefinitionListQueryV7 = {},
): Promise<KpiMetricDefinitionPageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/metrics", {
    params: {
      query: {
        ...(query.search ? { search: query.search } : {}),
        ...(query.measurement_unit_id
          ? { measurement_unit_id: query.measurement_unit_id }
          : {}),
        ...(query.primary_behavior ? { primary_behavior: query.primary_behavior } : {}),
        ...(query.tag_ids && query.tag_ids.length > 0 ? { tag_ids: query.tag_ids } : {}),
        ...(query.lifecycle_state ? { lifecycle_state: query.lifecycle_state } : {}),
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到指标定义");
}

/** 更新单个指标的主行为、附加标签或确认状态。 */
export async function updateKpiMetricDefinitionV7(
  metricDefinitionId: string,
  patch: KpiMetricDefinitionPatchV7,
): Promise<KpiMetricDefinitionV7> {
  const { data } = await v7Client.PATCH("/api/v7/kpi/metrics/{metric_definition_id}", {
    params: { path: { metric_definition_id: metricDefinitionId } },
    body: patch,
  });
  return requireData(data, "未读取到更新后的指标定义");
}

export interface KpiTagListQueryV7 {
  state?: KpiTagStateV7;
  search?: string;
  page?: number;
  page_size?: number;
}

/** 查询附加标签字典；指标标签编辑抽屉复用该端点展示颜色。 */
export async function listKpiTagsV7(query: KpiTagListQueryV7 = {}): Promise<KpiTagPageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/tags", {
    params: {
      query: {
        ...(query.state ? { state: query.state } : {}),
        ...(query.search ? { search: query.search } : {}),
        page: query.page ?? 1,
        page_size: query.page_size ?? 200,
      },
    },
  });
  return requireData(data, "未读取到标签字典");
}

export type KpiBaselineStateV7 = components["schemas"]["KpiBaselineStateV7"];
export type KpiBaselineV7 = components["schemas"]["KpiBaselineV7"];
export type KpiBaselinePageV7 = components["schemas"]["KpiBaselinePageV7"];
export type KpiBaselinePatchV7 = components["schemas"]["KpiBaselinePatchV7"];
export type KpiBaselineVersionV7 = components["schemas"]["KpiBaselineVersionV7"];
export type KpiBaselineVersionPageV7 = components["schemas"]["KpiBaselineVersionPageV7"];

export interface KpiBaselineListQueryV7 {
  version?: string;
  measurement_unit_id?: string;
  metric_definition_id?: string;
  state?: KpiBaselineStateV7;
  search?: string;
  page?: number;
  page_size?: number;
}

/** 分页查询基线；身份由系统预置，页面只允许编辑值。 */
export async function listKpiBaselinesV7(
  query: KpiBaselineListQueryV7 = {},
): Promise<KpiBaselinePageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/baselines", {
    params: {
      query: {
        ...(query.version ? { version: query.version } : {}),
        ...(query.measurement_unit_id
          ? { measurement_unit_id: query.measurement_unit_id }
          : {}),
        ...(query.metric_definition_id
          ? { metric_definition_id: query.metric_definition_id }
          : {}),
        ...(query.state ? { state: query.state } : {}),
        ...(query.search ? { search: query.search } : {}),
        page: query.page ?? 1,
        page_size: query.page_size ?? 50,
      },
    },
  });
  return requireData(data, "未读取到基线");
}

/** 查询基线版本聚合，用于版本筛选。 */
export async function listKpiBaselineVersionsV7(query: {
  page?: number;
  page_size?: number;
} = {}): Promise<KpiBaselineVersionPageV7> {
  const { data } = await v7Client.GET("/api/v7/kpi/baselines/versions", {
    params: {
      query: {
        page: query.page ?? 1,
        page_size: query.page_size ?? 200,
      },
    },
  });
  return requireData(data, "未读取到基线版本");
}

/** 编辑基线值；baseline_value 传 null 原子进入 no_baseline。 */
export async function updateKpiBaselineV7(
  baselineId: string,
  patch: KpiBaselinePatchV7,
): Promise<KpiBaselineV7> {
  const { data } = await v7Client.PATCH("/api/v7/kpi/baselines/{baseline_id}", {
    params: { path: { baseline_id: baselineId } },
    body: patch,
  });
  return requireData(data, "未读取到更新后的基线");
}

export type KpiTagCreateV7 = components["schemas"]["KpiTagCreateV7"];
export type KpiTagPatchV7 = components["schemas"]["KpiTagPatchV7"];

function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `tag-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

/** 创建附加标签；主行为定义不可通过该端点创建。 */
export async function createKpiTagV7(payload: KpiTagCreateV7): Promise<KpiTagV7> {
  const { data } = await v7Client.POST("/api/v7/kpi/tags", {
    headers: { "Idempotency-Key": newIdempotencyKey() },
    body: payload,
  });
  return requireData(data, "未读取到新建标签");
}

/** 更新附加标签名称、说明、颜色、状态或排序。 */
export async function updateKpiTagV7(
  tagId: string,
  patch: KpiTagPatchV7,
): Promise<KpiTagV7> {
  const { data } = await v7Client.PATCH("/api/v7/kpi/tags/{tag_id}", {
    params: { path: { tag_id: tagId } },
    body: patch,
  });
  return requireData(data, "未读取到更新后的标签");
}

/** 删除未被使用的附加标签；使用中删除由服务端返回冲突。 */
export async function deleteKpiTagV7(tagId: string): Promise<void> {
  const { error } = await v7Client.DELETE("/api/v7/kpi/tags/{tag_id}", {
    params: { path: { tag_id: tagId } },
  });
  if (error) {
    const message =
      typeof error === "object" && error !== null && "message" in error
        ? String((error as { message?: unknown }).message)
        : "标签删除失败";
    throw new Error(message);
  }
}
