/** KPI 结果与资源 API；所有路径都来自 OpenAPI 生成客户端。 */
import type { components } from "./client";
import { v1Client } from "./http";

export type KpiTaskSummary = components["schemas"]["KpiTaskSummary"];
export type KpiUnitMetricPage = components["schemas"]["KpiUnitMetricPage"];
export type KpiAlertItem = components["schemas"]["KpiAlertItem"];
export type KpiTaskSummaryUnit = components["schemas"]["KpiTaskSummaryUnit"];
export type KpiTimelineResponse = components["schemas"]["KpiTimelineResponse"];
export type KpiTrendResponse = components["schemas"]["KpiTrendResponse"];
export type TrendGranularity = components["schemas"]["TrendGranularity"];
export type TrendAggregation = components["schemas"]["TrendAggregation"];
export type KpiMetricResult = components["schemas"]["KpiMetricResult"];
export type KpiUnitFilePage = components["schemas"]["KpiPage_KpiUnitFile_"];
export type MetricStatus = components["schemas"]["MetricStatus"];
export type KpiThresholdAudit = components["schemas"]["KpiThresholdAudit"];

function responseError(error: unknown, fallback: string): Error {
  if (error && typeof error === "object") {
    const body = error as { message?: unknown; detail?: unknown };
    if (typeof body.message === "string" && body.message) {
      return new Error(body.message);
    }
    if (typeof body.detail === "string" && body.detail) {
      return new Error(body.detail);
    }
  }
  return new Error(fallback);
}

export async function loadKpiTaskResult(taskId: string): Promise<KpiTaskSummary> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/tasks/{task_id}/result", {
    params: { path: { task_id: taskId } },
  });
  if (error) throw responseError(error, "KPI 结果加载失败");
  if (!data) throw new Error("未读取到 KPI 结果");
  return data;
}

export async function loadKpiUnitMetrics(
  taskId: string,
  unitCode: string,
  query: {
    judged?: boolean;
    status?: MetricStatus;
    tag_id?: string;
    keyword?: string;
    page?: number;
    page_size?: number;
  } = {},
): Promise<KpiUnitMetricPage> {
  const { data, error } = await v1Client.GET(
    "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/metrics",
    {
      params: {
        path: { task_id: taskId, unit_code: unitCode },
        query,
      },
    },
  );
  if (error) throw responseError(error, "KPI 指标结果加载失败");
  if (!data) throw new Error("未读取到 KPI 指标结果");
  return data;
}

export async function loadKpiTimeline(
  taskId: string,
  unitCode: string,
): Promise<KpiTimelineResponse> {
  const { data, error } = await v1Client.GET(
    "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/timeline",
    { params: { path: { task_id: taskId, unit_code: unitCode } } },
  );
  if (error) throw responseError(error, "KPI 采样时间线加载失败");
  if (!data) throw new Error("未读取到 KPI 采样时间线");
  return data;
}

export async function loadKpiTrend(
  taskId: string,
  unitCode: string,
  metricId: string,
  query: { granularity?: TrendGranularity; aggregation?: TrendAggregation } = {},
): Promise<KpiTrendResponse> {
  const { data, error } = await v1Client.GET(
    "/api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/trend",
    {
      params: {
        path: { task_id: taskId, unit_code: unitCode },
        query: { metric_id: metricId, ...query },
      },
    },
  );
  if (error) throw responseError(error, "KPI 指标趋势加载失败");
  if (!data) throw new Error("未读取到 KPI 指标趋势");
  return data;
}

export async function loadKpiFileResults(
  taskId: string,
  query: { outcome?: components["schemas"]["FileOutcome"]; page?: number; page_size?: number } = {},
): Promise<KpiUnitFilePage> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/tasks/{task_id}/result/files", {
    params: { path: { task_id: taskId }, query },
  });
  if (error) throw responseError(error, "KPI 文件结果加载失败");
  if (!data) throw new Error("未读取到 KPI 文件结果");
  return data;
}

export type KpiCandidate = components["schemas"]["KpiCandidate"];
export type KpiUnit = components["schemas"]["KpiUnit"];
export type KpiMetric = components["schemas"]["KpiMetric"];
export type KpiThreshold = components["schemas"]["KpiThreshold"];
export type KpiImportPreviewResult = components["schemas"]["KpiImportPreviewResult"];
type KpiCandidatePage = components["schemas"]["KpiPage_KpiCandidate_"];
type KpiUnitPage = components["schemas"]["KpiPage_KpiUnit_"];
type KpiMetricPage = components["schemas"]["KpiPage_KpiMetric_"];
type KpiThresholdAuditPage = components["schemas"]["KpiPage_KpiThresholdAudit_"];
type CandidateStatus = components["schemas"]["CandidateStatus"];
type ThresholdComparison = components["schemas"]["ThresholdComparison"];

export async function listKpiCandidates(
  query: {
    status?: CandidateStatus;
    network_element_type?: string;
    keyword?: string;
    page?: number;
    page_size?: number;
  } = {},
): Promise<KpiCandidatePage> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/candidates", { params: { query } });
  if (error) throw responseError(error, "KPI 候选列表加载失败");
  if (!data) throw new Error("未读取到 KPI 候选列表");
  return data;
}

export async function suggestKpiCandidateUnitCode(nameNorm: string): Promise<string> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/candidates/{name_norm}/suggested-code", {
    params: { path: { name_norm: nameNorm } },
  });
  if (error) throw responseError(error, "KPI 建议编码加载失败");
  if (!data) throw new Error("未读取到 KPI 建议编码");
  return data.unit_code;
}

export async function confirmKpiCandidate(
  nameNorm: string,
  body:
    | components["schemas"]["KpiCandidateConfirmCreate"]
    | components["schemas"]["KpiCandidateConfirmMerge"],
): Promise<components["schemas"]["KpiCandidateConfirmResponse"]> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/candidates/{name_norm}/confirm", {
    params: { path: { name_norm: nameNorm } },
    body,
  });
  if (error) throw responseError(error, "KPI 候选确认失败");
  if (!data) throw new Error("未读取到 KPI 候选确认结果");
  return data;
}

export async function ignoreKpiCandidate(
  nameNorm: string,
  actor: string,
): Promise<KpiCandidate> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/candidates/{name_norm}/ignore", {
    params: { path: { name_norm: nameNorm } },
    body: { actor },
  });
  if (error) throw responseError(error, "KPI 候选忽略失败");
  if (!data) throw new Error("未读取到 KPI 候选");
  return data;
}

export async function restoreKpiCandidate(
  nameNorm: string,
  actor: string,
): Promise<KpiCandidate> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/candidates/{name_norm}/restore", {
    params: { path: { name_norm: nameNorm } },
    body: { actor },
  });
  if (error) throw responseError(error, "KPI 候选恢复失败");
  if (!data) throw new Error("未读取到 KPI 候选");
  return data;
}

export async function listKpiUnits(
  query: {
    keyword?: string;
    network_element_type?: string;
    enabled?: boolean;
    page?: number;
    page_size?: number;
  } = {},
): Promise<KpiUnitPage> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/units", { params: { query } });
  if (error) throw responseError(error, "KPI 测量单元加载失败");
  if (!data) throw new Error("未读取到 KPI 测量单元");
  return data;
}

export async function patchKpiUnit(
  unitId: string,
  body: components["schemas"]["KpiUnitPatchRequest"],
): Promise<KpiUnit> {
  const { data, error } = await v1Client.PATCH("/api/v1/kpi/units/{unit_id}", {
    params: { path: { unit_id: unitId } },
    body,
  });
  if (error) throw responseError(error, "KPI 测量单元更新失败");
  if (!data) throw new Error("未读取到 KPI 测量单元");
  return data;
}

export async function enableKpiUnit(unitId: string, actor: string): Promise<KpiUnit> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/units/{unit_id}/enable", {
    params: { path: { unit_id: unitId } },
    body: { actor },
  });
  if (error) throw responseError(error, "KPI 测量单元启用失败");
  if (!data) throw new Error("未读取到 KPI 测量单元");
  return data;
}

export async function disableKpiUnit(unitId: string, actor: string): Promise<KpiUnit> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/units/{unit_id}/disable", {
    params: { path: { unit_id: unitId } },
    body: { actor },
  });
  if (error) throw responseError(error, "KPI 测量单元停用失败");
  if (!data) throw new Error("未读取到 KPI 测量单元");
  return data;
}

export async function listKpiUnitMetrics(
  unitId: string,
  query: { ignored?: boolean; page?: number; page_size?: number } = {},
): Promise<KpiMetricPage> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/units/{unit_id}/metrics", {
    params: { path: { unit_id: unitId }, query },
  });
  if (error) throw responseError(error, "KPI 指标加载失败");
  if (!data) throw new Error("未读取到 KPI 指标");
  return data;
}

export async function patchKpiMetric(
  metricId: string,
  body: components["schemas"]["KpiMetricPatchRequest"],
): Promise<KpiMetric> {
  const { data, error } = await v1Client.PATCH("/api/v1/kpi/metrics/{metric_id}", {
    params: { path: { metric_id: metricId } },
    body,
  });
  if (error) throw responseError(error, "KPI 指标更新失败");
  if (!data) throw new Error("未读取到 KPI 指标");
  return data;
}

export async function putKpiThreshold(
  metricId: string,
  body: {
    comparison: ThresholdComparison;
    warn_value?: number | null;
    fail_value?: number | null;
    actor: string;
  },
): Promise<KpiMetric> {
  const { data, error } = await v1Client.PUT("/api/v1/kpi/metrics/{metric_id}/threshold", {
    params: { path: { metric_id: metricId } },
    body,
  });
  if (error) throw responseError(error, "KPI 阈值保存失败");
  if (!data) throw new Error("未读取到 KPI 指标");
  return data;
}

export async function deleteKpiThreshold(metricId: string, actor = "local"): Promise<KpiMetric> {
  const { data, error } = await v1Client.DELETE("/api/v1/kpi/metrics/{metric_id}/threshold", {
    params: { path: { metric_id: metricId }, query: { actor } } as never,
  });
  if (error) throw responseError(error, "KPI 阈值清除失败");
  if (!data) throw new Error("未读取到 KPI 指标");
  return data;
}

export async function listKpiThresholdAudits(
  metricId: string,
  query: { page?: number; page_size?: number } = {},
): Promise<KpiThresholdAuditPage> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/metrics/{metric_id}/threshold-audits", {
    params: { path: { metric_id: metricId }, query },
  });
  if (error) throw responseError(error, "KPI 阈值审计加载失败");
  if (!data) throw new Error("未读取到 KPI 阈值审计");
  return data;
}

export async function importKpiUnitCatalog(
  file: File,
  mode: "preview" | "commit",
  actor: string,
): Promise<KpiImportPreviewResult> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/imports/units", {
    params: { query: { mode, actor } },
    body: { file: file as unknown as string },
  });
  if (error) throw responseError(error, "KPI 单元目录导入失败");
  if (!data) throw new Error("未读取到 KPI 导入结果");
  return data;
}

export async function importKpiNameLookup(
  file: File,
  mode: "preview" | "commit",
  actor: string,
): Promise<KpiImportPreviewResult> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/imports/name-lookup", {
    params: { query: { mode, actor } },
    body: { file: file as unknown as string },
  });
  if (error) throw responseError(error, "KPI 指标名称对照导入失败");
  if (!data) throw new Error("未读取到 KPI 导入结果");
  return data;
}

export type KpiTag = components["schemas"]["KpiTag"];
type KpiTagPage = components["schemas"]["KpiPage_KpiTag_"];

export async function listKpiTags(
  query: { enabled?: boolean; page?: number; page_size?: number } = {},
): Promise<KpiTagPage> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/tags", { params: { query } });
  if (error) throw responseError(error, "KPI 标签加载失败");
  if (!data) throw new Error("未读取到 KPI 标签");
  return data;
}

export async function listKpiTagOptions(): Promise<KpiTag[]> {
  const { data, error } = await v1Client.GET("/api/v1/kpi/tags/options");
  if (error) throw responseError(error, "KPI 标签选项加载失败");
  if (!data) throw new Error("未读取到 KPI 标签选项");
  return data;
}

export async function createKpiTag(body: {
  name: string;
  color?: string | null;
  sort_order: number;
  actor: string;
}): Promise<KpiTag> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/tags", { body });
  if (error) throw responseError(error, "KPI 标签创建失败");
  if (!data) throw new Error("未读取到 KPI 标签");
  return data;
}

export async function patchKpiTag(
  tagId: string,
  body: { name?: string | null; color?: string | null; sort_order?: number | null; actor: string },
): Promise<KpiTag> {
  const { data, error } = await v1Client.PATCH("/api/v1/kpi/tags/{tag_id}", {
    params: { path: { tag_id: tagId } },
    body,
  });
  if (error) throw responseError(error, "KPI 标签更新失败");
  if (!data) throw new Error("未读取到 KPI 标签");
  return data;
}

export async function enableKpiTag(tagId: string, actor: string): Promise<KpiTag> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/tags/{tag_id}/enable", {
    params: { path: { tag_id: tagId } },
    body: { actor },
  });
  if (error) throw responseError(error, "KPI 标签启用失败");
  if (!data) throw new Error("未读取到 KPI 标签");
  return data;
}

export async function disableKpiTag(tagId: string, actor: string): Promise<KpiTag> {
  const { data, error } = await v1Client.POST("/api/v1/kpi/tags/{tag_id}/disable", {
    params: { path: { tag_id: tagId } },
    body: { actor },
  });
  if (error) throw responseError(error, "KPI 标签停用失败");
  if (!data) throw new Error("未读取到 KPI 标签");
  return data;
}

export async function deleteKpiTag(tagId: string): Promise<void> {
  const { error } = await v1Client.DELETE("/api/v1/kpi/tags/{tag_id}", {
    params: { path: { tag_id: tagId } },
  });
  if (error) throw responseError(error, "KPI 标签删除失败");
}

export async function setKpiMetricTags(
  metricId: string,
  body: { tag_ids: string[]; actor: string },
): Promise<KpiMetric> {
  const { data, error } = await v1Client.PUT("/api/v1/kpi/metrics/{metric_id}/tags", {
    params: { path: { metric_id: metricId } },
    body,
  });
  if (error) throw responseError(error, "KPI 指标标签保存失败");
  if (!data) throw new Error("未读取到 KPI 指标");
  return data;
}
