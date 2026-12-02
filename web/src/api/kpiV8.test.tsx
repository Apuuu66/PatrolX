import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PUT: vi.fn(),
  PATCH: vi.fn(),
  DELETE: vi.fn(),
}));

vi.mock("./http", () => ({
  v8Client: {
    GET: mocks.GET,
    POST: mocks.POST,
    PUT: mocks.PUT,
    PATCH: mocks.PATCH,
    DELETE: mocks.DELETE,
  },
}));

import {
  compareKpiTaskResultsV8,
  createKpiBaselineV8,
  getKpiEvidenceV8,
  getKpiTaskResultV8,
  getKpiThresholdsV8,
  ignoreKpiUnitColumnV8,
  listKpiBaselineSuggestionsV8,
  listKpiBaselinesV8,
  listKpiMeasurementUnitsV8,
  listKpiPendingItemsV8,
  putKpiThresholdsV8,
  restoreKpiUnitColumnV8,
  resolveKpiPendingItemV8,
  updateKpiMeasurementUnitV8,
} from "./kpiV8";

beforeEach(() => {
  mocks.GET.mockReset();
  mocks.POST.mockReset();
  mocks.PUT.mockReset();
  mocks.PATCH.mockReset();
  mocks.DELETE.mockReset();
});

describe("KPI v8 API facade", () => {
  it("读取动态测量单元时使用 v8 生成客户端路径", async () => {
    mocks.GET.mockResolvedValue({ data: { items: [], page: 1, page_size: 200, total: 0 }, error: undefined });

    await listKpiMeasurementUnitsV8({ page: 1, page_size: 200, keyword: "pod", enabled: true });

    expect(mocks.GET).toHaveBeenCalledWith("/api/v8/kpi/measurement-units", {
      params: { query: { enabled: true, keyword: "pod", page: 1, page_size: 200 } },
    });
  });

  it("更新单元片段与启停时只允许显式 PATCH 字段", async () => {
    mocks.PATCH.mockResolvedValue({ data: { unit_id: "pod", enabled: false }, error: undefined });

    await updateKpiMeasurementUnitV8("pod", { enabled: false, fragment: "pod_metric" });

    expect(mocks.PATCH).toHaveBeenCalledWith("/api/v8/kpi/measurement-units/{unit_id}", {
      params: { path: { unit_id: "pod" } },
      body: { enabled: false, fragment: "pod_metric" },
    });
  });

  it("忽略与恢复观测列分别走 PUT 和 DELETE", async () => {
    mocks.PUT.mockResolvedValue({ data: { unit_id: "pod" }, error: undefined });
    mocks.DELETE.mockResolvedValue({ data: { unit_id: "pod" }, error: undefined });

    await ignoreKpiUnitColumnV8("pod", "cpu_util");
    await restoreKpiUnitColumnV8("pod", "cpu_util");

    expect(mocks.PUT).toHaveBeenCalledWith(
      "/api/v8/kpi/measurement-units/{unit_id}/columns/{column_key}/ignore",
      { params: { path: { unit_id: "pod", column_key: "cpu_util" } } },
    );
    expect(mocks.DELETE).toHaveBeenCalledWith(
      "/api/v8/kpi/measurement-units/{unit_id}/columns/{column_key}/ignore",
      { params: { path: { unit_id: "pod", column_key: "cpu_util" } } },
    );
  });

  it("读取任务 v8 结果与证据时不拼接旧版本路径", async () => {
    mocks.GET.mockResolvedValue({ data: { task_id: "task-1" }, error: undefined });

    await getKpiTaskResultV8("task-1");
    await getKpiEvidenceV8("task-1", "pod", "cpu_util", "cache-01");

    const calls = mocks.GET.mock.calls.map(([path]) => path);
    expect(calls).toEqual([
      "/api/v8/kpi/tasks/{task_id}/result",
      "/api/v8/kpi/tasks/{task_id}/result/evidence/{unit_id}/{column_key}/{object_key}",
    ]);
  });

  it("管理阈值、基线和建议时使用 v8 生成客户端路径", async () => {
    mocks.GET.mockResolvedValue({ data: { config_version: "cfg-1", items: [] }, error: undefined });
    mocks.PUT.mockResolvedValue({ data: { config_version: "cfg-2", items: [] }, error: undefined });
    mocks.POST.mockResolvedValue({ data: { baseline_id: "baseline-1" }, error: undefined });

    await getKpiThresholdsV8();
    await putKpiThresholdsV8({ config_version: "cfg-1", items: [] });
    await listKpiBaselinesV8({ page: 2, page_size: 20, version: "cfg-2", unit_id: "pod" });
    await createKpiBaselineV8({
      version: "cfg-2",
      unit_id: "pod",
      column_key: "success_rate",
      value: 99.5,
      source_task_id: "task-1",
    });
    await listKpiBaselineSuggestionsV8({ page: 1, page_size: 20, version: "cfg-2", unit_id: "pod" });

    expect(mocks.GET.mock.calls.map(([path]) => path)).toEqual([
      "/api/v8/kpi/thresholds",
      "/api/v8/kpi/baselines",
      "/api/v8/kpi/baselines/suggestions",
    ]);
    expect(mocks.PUT).toHaveBeenCalledWith("/api/v8/kpi/thresholds", {
      body: { config_version: "cfg-1", items: [] },
    });
    expect(mocks.GET).toHaveBeenNthCalledWith(2, "/api/v8/kpi/baselines", {
      params: { query: { page: 2, page_size: 20, version: "cfg-2", unit_id: "pod" } },
    });
    expect(mocks.POST).toHaveBeenCalledWith("/api/v8/kpi/baselines", {
      body: {
        version: "cfg-2",
        unit_id: "pod",
        column_key: "success_rate",
        value: 99.5,
        source_task_id: "task-1",
      },
    });
    expect(mocks.GET).toHaveBeenNthCalledWith(3, "/api/v8/kpi/baselines/suggestions", {
      params: { query: { page: 1, page_size: 20, version: "cfg-2", unit_id: "pod" } },
    });
  });

  it("跨任务对比按对象与指标请求 v8 快照", async () => {
    mocks.GET.mockResolvedValue({ data: { task_id: "task-1", items: [] }, error: undefined });

    await compareKpiTaskResultsV8("task-1", {
      unit_id: "pod",
      source_column_key: "success_rate",
      object_key: "namespace=default|pod_name=pod-a",
      limit: 5,
    });

    expect(mocks.GET).toHaveBeenCalledWith("/api/v8/kpi/tasks/{task_id}/comparison", {
      params: {
        path: { task_id: "task-1" },
        query: {
          unit_id: "pod",
          source_column_key: "success_rate",
          object_key: "namespace=default|pod_name=pod-a",
          limit: 5,
        },
      },
    });
  });

  it("读取和确认待处理项使用 v8 治理接口", async () => {
    mocks.GET.mockResolvedValue({ data: { items: [], total: 0 }, error: undefined });
    mocks.POST.mockResolvedValue({ data: { item_id: "item-1" }, error: undefined });

    await listKpiPendingItemsV8({ page: 1, page_size: 200, status: "open" });
    await resolveKpiPendingItemV8("item-1", { action: "ignore", note: "非本环境指标" });

    expect(mocks.GET).toHaveBeenCalledWith("/api/v8/kpi/pending", {
      params: { query: { page: 1, page_size: 200, status: "open" } },
    });
    expect(mocks.POST).toHaveBeenCalledWith("/api/v8/kpi/pending/{item_id}/resolve", {
      params: { path: { item_id: "item-1" } },
      body: { action: "ignore", note: "非本环境指标" },
    });
  });
});
