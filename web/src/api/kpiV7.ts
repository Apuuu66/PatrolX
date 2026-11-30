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
