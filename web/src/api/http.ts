import createClient from "openapi-fetch";
import type { components, paths } from "./client";
import { clearSession, getToken } from "./auth.ts";
import { createLogger } from "../utils/logger.ts";

const logger = createLogger("api");

export type TaskStatus = components["schemas"]["TaskStatus"];
export type TaskSummary = components["schemas"]["TaskSummary"];
export type TaskStats = components["schemas"]["TaskStats"];
export type SystemInspection = components["schemas"]["SystemInspection"];
export type RuleResult = components["schemas"]["RuleResult"];
export type RuleFinding = components["schemas"]["Finding"];
export type RuleStatus = components["schemas"]["RuleStatus"];
export type Severity = components["schemas"]["Severity"];
export type InspectorInfo = components["schemas"]["InspectorInfo"];
export type InspectorState = components["schemas"]["InspectorState"];
export type InspectorStateList = components["schemas"]["InspectorStateListResponse"];
export type DataPreparation = components["schemas"]["DataPreparation"];
export type PreparationItem = components["schemas"]["PreparationItem"];
export type PreparationIssue = components["schemas"]["PreparationIssue"];
export type DictsResponse = components["schemas"]["DictsResponse"];
export type OverviewSummary = components["schemas"]["OverviewSummary"];
export type DictItem = components["schemas"]["DictItem"];
export type LogEntry = components["schemas"]["LogEntry"];
export type User = components["schemas"]["UserV1"];
export type UserPage = components["schemas"]["UserListResponseV1"];
export type UserCreatePayload = components["schemas"]["UserCreateRequestV1"];
export type UserRolePayload = components["schemas"]["UserRoleRequestV1"];
export type UserPasswordPayload = components["schemas"]["UserPasswordRequestV1"];
export type TaskDeleteError = TaskDeleteErrorDetail;
export type RebuildMode = components["schemas"]["RebuildMode"];
export type RebuildTriggerSource = components["schemas"]["RebuildRequest"]["trigger_source"];
export type PackageKind = components["schemas"]["PackageKind"];
export type InventoryDevice = components["schemas"]["InventoryDevice"];
export type InventoryDeviceList = components["schemas"]["InventoryDeviceList"];
export type InventoryObservation = components["schemas"]["InventoryObservation"];
export type InventoryObservationList = components["schemas"]["InventoryObservationList"];
export type InventoryVersionPoint = components["schemas"]["InventoryVersionPoint"];
export type InventoryVersionHistory = components["schemas"]["InventoryVersionHistory"];
export type InventoryQualityIssue = components["schemas"]["InventoryQualityIssue"];
export type InventoryQualityIssueList = components["schemas"]["InventoryQualityIssueList"];
export type InventoryQualityIssueType = components["schemas"]["InventoryQualityIssueType"];
export type RebuildRequestPayload = Omit<components["schemas"]["RebuildRequest"], "confirmed"> & {
  confirmed: true;
};

const BASE = "/api/v2";
const AUTH_BASE = "/api/v1";

export interface TaskDeleteErrorDetail { task_id: string; locations: string[]; failed_path: string; reason: string; path_length?: number; path_limit?: number; }

export class ApiError extends Error {
  code: string;
  status: number;
  detail?: unknown;

  constructor(code: string, message: string, status: number, detail?: unknown) {
    super(message);
    this.code = code;
    this.status = status;
    this.detail = detail;
  }
}

/** 统一附加会话头并映射错误响应；调用方只关心成功后的响应体。 */
async function apiFetch(url: string, init?: RequestInit): Promise<Response>;
async function apiFetch(request: Request): Promise<Response>;
async function apiFetch(input: string | Request, init?: RequestInit): Promise<Response> {
  const url = typeof input === "string" ? input : input.url;
  const headers = new Headers(typeof input === "string" ? init?.headers : input.headers);
  const token = getToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const method = typeof input === "string" ? (init?.method ?? "GET") : input.method;
  const startedAt = performance.now();
  try {
    const resp = typeof input === "string"
      ? await fetch(input, { ...init, headers })
      : await fetch(new Request(input, { headers }));
    const durationMs = Math.round(performance.now() - startedAt);
    if (!resp.ok) {
      let message = `请求失败（HTTP ${resp.status}）`;
      let code = "http_error";
      let detail: unknown;
      try {
        const body = (await resp.json()) as { code?: string; message?: string; detail?: unknown };
        if (body.code) {
          code = body.code;
          message = body.message ?? body.code;
        } else if (typeof body.detail === "string") {
          message = body.detail;
        }
        if (body.detail !== undefined) {
          detail = body.detail;
        }
      } catch {
        /* 非 JSON 响应 */
      }
      logger.error("API request failed", {
        method,
        url,
        status: resp.status,
        duration_ms: durationMs,
        code,
      });
      if (resp.status === 401) {
        // 未登录（本地无会话）时不能再触发整页重载，否则受保护接口会形成
        // 401 -> reload -> 再次 401 的无限刷新循环；仅会话失效时才强制回登录态。
        const hadSession = token !== null;
        if (hadSession) {
          clearSession();
          if (typeof window !== "undefined") {
            window.location.reload();
          }
        }
      }
      throw new ApiError(code, message, resp.status, detail);
    }
    logger.info("API request succeeded", {
      method,
      url,
      status: resp.status,
      duration_ms: durationMs,
    });
    return resp;
  } catch (error) {
    if (!(error instanceof ApiError)) {
      logger.error("API request network error", {
        method,
        url,
        duration_ms: Math.round(performance.now() - startedAt),
        error: error instanceof Error ? error.message : String(error),
      });
    }
    throw error;
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await apiFetch(url, init);
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

/** 报告以 HTML 原文返回，需要保留原始标记而不是解析为 JSON。 */
async function requestText(url: string, init?: RequestInit): Promise<string> {
  const resp = await apiFetch(url, init);
  return resp.text();
}

export interface TaskListQuery {
  page?: number;
  page_size?: number;
  status?: TaskStatus;
}

/**
 * KPI v7 生成式客户端。
 *
 * 只复用现有会话、日志与错误映射，不在页面中手写 v7 路径；
 * openapi-fetch 负责按 OpenAPI 生成类型完成参数序列化。
 */
export const v1Client = createClient<paths>({
  baseUrl: typeof window === "undefined" ? "http://localhost" : window.location.origin,
  fetch: (request) => apiFetch(request),
});

export const v2Client = createClient<paths>({
  baseUrl: typeof window === "undefined" ? "http://localhost" : window.location.origin,
  fetch: (request) => apiFetch(request),
});

export const api = {
  listRuleNetworkAssignmentsV2: async (
    query: NonNullable<
      import("./client").operations["listRuleNetworkAssignmentsV2"]["parameters"]
    >["query"] = {},
  ) => {
    const { data, error } = await v2Client.GET("/api/v2/rule-network-assignments", {
      params: { query },
    });
    if (error) {
      const message = "message" in error && typeof error.message === "string" ? error.message : "规则归属加载失败";
      throw new Error(message);
    }
    if (!data) throw new Error("未读取到规则归属");
    return data;
  },

  updateRuleNetworkAssignmentV2: async (
    ruleCode: string,
    payload: import("./client").components["schemas"]["RuleAssignmentPatchRequest"],
  ) => {
    const { data, error } = await v2Client.PATCH(
      "/api/v2/rule-network-assignments/{rule_code}",
      { params: { path: { rule_code: ruleCode } }, body: payload },
    );
    if (error) {
      const message = "message" in error && typeof error.message === "string" ? error.message : "规则归属保存失败";
      throw new Error(message);
    }
    if (!data) throw new Error("未读取到规则归属更新结果");
    return data;
  },

  batchUpdateRuleNetworkAssignmentsV2: async (
    payload: import("./client").components["schemas"]["RuleAssignmentBatchRequest"],
  ) => {
    const { data, error } = await v2Client.POST("/api/v2/rule-network-assignments/batch", {
      body: payload,
    });
    if (error) {
      const message = "message" in error && typeof error.message === "string" ? error.message : "批量保存规则归属失败";
      throw new Error(message);
    }
    if (!data) throw new Error("未读取到规则归属批量更新结果");
    return data;
  },

  listTasks: (q: TaskListQuery = {}) => {
    const params = new URLSearchParams();
    if (q.page) params.set("page", String(q.page));
    if (q.page_size) params.set("page_size", String(q.page_size));
    if (q.status) params.set("status", q.status);
    const qs = params.toString();
    return request<components["schemas"]["TaskListResponse"]>(
      `${BASE}/tasks${qs ? `?${qs}` : ""}`,
    );
  },

  getTask: (taskId: string) => request<TaskSummary>(`${BASE}/tasks/${encodeURIComponent(taskId)}`),

  getOverview: () => request<OverviewSummary>(`${BASE}/overview`),

  createTask: (form: FormData) =>
    request<{ task_id: string }>(`${BASE}/tasks`, {
      method: "POST",
      body: form,
    }),

  deleteTask: (taskId: string) => request<void>(`${BASE}/tasks/${encodeURIComponent(taskId)}`, { method: "DELETE" }),

  rerunTask: (taskId: string, ruleCodes?: string[]) =>
    request<{ task_id: string }>(`${BASE}/tasks/${encodeURIComponent(taskId)}/rerun`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rule_codes: ruleCodes }),
    }),

  rebuildTask: (taskId: string, payload: RebuildRequestPayload) =>
    request<{ task_id: string }>(`${BASE}/tasks/${encodeURIComponent(taskId)}/rebuild`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getTaskLogs: (taskId: string) =>
    request<{ task_id: string; entries: LogEntry[] }>(`${BASE}/tasks/${encodeURIComponent(taskId)}/logs`),

  getSystem: (taskId: string, excludeDetails = false) =>
    request<SystemInspection>(
      `${BASE}/tasks/${encodeURIComponent(taskId)}/system${excludeDetails ? "?exclude_details=true" : ""}`,
    ),

  getRuleResult: (taskId: string, ruleCode: string, excludeRecords = false) => {
    const query = excludeRecords ? "?exclude_records=true" : "";
    return request<RuleResult>(
      `${BASE}/tasks/${encodeURIComponent(taskId)}/rules/${encodeURIComponent(ruleCode)}${query}`,
    );
  },

  createTaskV3: (form: FormData) =>
    request<{ task_id: string }>("/api/v3/tasks", {
      method: "POST",
      body: form,
    }),

  listInventoryDevices: (query: { page?: number; page_size?: number; province?: string; operator?: string; quality_status?: string } = {}) => {
    const params = new URLSearchParams();
    if (query.page) params.set("page", String(query.page));
    if (query.page_size) params.set("page_size", String(query.page_size));
    if (query.province) params.set("province", query.province);
    if (query.operator) params.set("operator", query.operator);
    if (query.quality_status && query.quality_status !== "all") params.set("quality_status", query.quality_status);
    const qs = params.toString();
    return request<InventoryDeviceList>(`/api/v2/inventory/devices${qs ? `?${qs}` : ""}`);
  },

  getInventoryDevice: (deviceId: string) =>
    request<InventoryDevice>(`/api/v2/inventory/devices/${encodeURIComponent(deviceId)}`),

  deleteInventoryDevice: (deviceId: string) =>
    request<void>(`/api/v2/inventory/devices/${encodeURIComponent(deviceId)}`, {
      method: "DELETE",
    }),

  listInventoryObservations: (deviceId: string, query: { page?: number; page_size?: number; order?: "asc" | "desc"; site_key?: string } = {}) => {
    const params = new URLSearchParams();
    if (query.page) params.set("page", String(query.page));
    if (query.page_size) params.set("page_size", String(query.page_size));
    if (query.order) params.set("order", query.order);
    if (query.site_key) params.set("site_key", query.site_key);
    const qs = params.toString();
    return request<InventoryObservationList>(
      `/api/v2/inventory/devices/${encodeURIComponent(deviceId)}/observations${qs ? `?${qs}` : ""}`,
    );
  },

  getInventoryVersionHistory: (deviceId: string, query: { page?: number; page_size?: number } = {}) => {
    const params = new URLSearchParams();
    if (query.page) params.set("page", String(query.page));
    if (query.page_size) params.set("page_size", String(query.page_size));
    const qs = params.toString();
    return request<InventoryVersionHistory>(
      `/api/v2/inventory/devices/${encodeURIComponent(deviceId)}/version-history${qs ? `?${qs}` : ""}`,
    );
  },

  listInventoryQualityIssues: (query: { page?: number; page_size?: number; issue_type?: InventoryQualityIssueType; province?: string; operator?: string; task_id?: string; device_id?: string } = {}) => {
    const params = new URLSearchParams();
    if (query.page) params.set("page", String(query.page));
    if (query.page_size) params.set("page_size", String(query.page_size));
    if (query.issue_type) params.set("issue_type", query.issue_type);
    if (query.province) params.set("province", query.province);
    if (query.operator) params.set("operator", query.operator);
    if (query.task_id) params.set("task_id", query.task_id);
    if (query.device_id) params.set("device_id", query.device_id);
    const qs = params.toString();
    return request<InventoryQualityIssueList>(`/api/v2/inventory/quality-issues${qs ? `?${qs}` : ""}`);
  },

  updateTaskDeviceId: (taskId: string, deviceId: string) =>
    request<TaskSummary>(`${BASE}/tasks/${encodeURIComponent(taskId)}/device-id`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ device_id: deviceId }),
    }),

  listInspectors: (category?: string, includeHidden = false) => {
    const params = new URLSearchParams();
    if (category) params.set("category", category);
    if (includeHidden) params.set("include_hidden", "true");
    const qs = params.toString();
    return request<InspectorInfo[]>(`${BASE}/inspectors${qs ? `?${qs}` : ""}`);
  },

  listInspectorStates: (query: { page?: number; page_size?: number; category?: string; enabled?: boolean; search?: string } = {}) => {
    const params = new URLSearchParams();
    Object.entries(query).forEach(([key, value]) => {
      if (value !== undefined) params.set(key, String(value));
    });
    const qs = params.toString();
    return request<InspectorStateList>(`${BASE}/inspector-states${qs ? `?${qs}` : ""}`);
  },

  setInspectorStateEnabled: (ruleCode: string, enabled: boolean) =>
    request<InspectorState>(`${BASE}/inspector-states/${encodeURIComponent(ruleCode)}/enabled`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    }),

  listDicts: () => request<DictsResponse>(`${BASE}/dicts`),
  listUsers: async (query: { page?: number; page_size?: number } = {}) => {
    const params = new URLSearchParams();
    Object.entries(query).forEach(([key, value]) => {
      if (value !== undefined) params.set(key, String(value));
    });
    const qs = params.toString();
    const data = await request<UserPage>(`${AUTH_BASE}/users${qs ? `?${qs}` : ""}`);
    return { ...data, items: data.items ?? [] };
  },

  createUser: (payload: UserCreatePayload) =>
    request<User>(`${AUTH_BASE}/users`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateUserRole: (username: string, payload: UserRolePayload) =>
    request<User>(`${AUTH_BASE}/users/${encodeURIComponent(username)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  resetUserPassword: (username: string, payload: UserPasswordPayload) =>
    request<User>(`${AUTH_BASE}/users/${encodeURIComponent(username)}/password`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteUser: (username: string) =>
    request<void>(`${AUTH_BASE}/users/${encodeURIComponent(username)}`, { method: "DELETE" }),

  /** 读取巡检报告 HTML；现场已清理时抛出 410 scene_cleaned（FR-011）。 */
  getTaskReportHtml: (taskId: string) => requestText(reportUrl(taskId)),
};

export const reportUrl = (taskId: string) => `${BASE}/tasks/${encodeURIComponent(taskId)}/report`;
