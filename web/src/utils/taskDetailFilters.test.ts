import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { applyTaskDetailFilters, parseTaskDetailFilters } from "./taskDetailFilters.ts";

describe("parseTaskDetailFilters", () => {
  it("解析默认的任务详情筛选状态", () => {
    assert.deepEqual(parseTaskDetailFilters(new URLSearchParams()), {
      tab: "rules",
      status: null,
      category: null,
      search: "",
      sort: "default",
      kpiView: "overview",
      kpiUnit: null,
      kpiMetric: null,
    });
  });

  it("解析合法的 URL 筛选参数", () => {
    const params = new URLSearchParams("view=logs&status=fail&category=log&search=dns&sort=severity");
    assert.deepEqual(parseTaskDetailFilters(params), {
      tab: "logs",
      status: "fail",
      category: "log",
      search: "dns",
      sort: "severity",
      kpiView: "overview",
      kpiUnit: null,
      kpiMetric: null,
    });
  });

  it("解析 KPI 页签、视图、单元与指标参数", () => {
    const params = new URLSearchParams("view=kpi&kpiView=trend&unit=call-session&metric=m-call");
    assert.deepEqual(parseTaskDetailFilters(params), {
      tab: "kpi",
      status: null,
      category: null,
      search: "",
      sort: "default",
      kpiView: "trend",
      kpiUnit: "call-session",
      kpiMetric: "m-call",
    });
  });

  it("忽略非法的 URL 筛选参数", () => {
    const params = new URLSearchParams("view=unknown&status=bad&sort=bad&kpiView=unknown");
    assert.deepEqual(parseTaskDetailFilters(params), {
      tab: "rules",
      status: null,
      category: null,
      search: "",
      sort: "default",
      kpiView: "overview",
      kpiUnit: null,
      kpiMetric: null,
    });
  });
});

describe("applyTaskDetailFilters", () => {
  it("更新筛选参数并清理空值", () => {
    const current = new URLSearchParams("keep=1&status=fail&category=log");
    const next = applyTaskDetailFilters(current, { status: null, category: "config", search: " dns " });

    assert.equal(next.get("keep"), "1");
    assert.equal(next.get("category"), "config");
    assert.equal(next.get("search"), "dns");
    assert.equal(next.has("status"), false);
  });

  it("更新 KPI 状态并在离开页签时清理 KPI 参数", () => {
    const current = new URLSearchParams("view=kpi&kpiView=trend&unit=u1&metric=m1");
    const next = applyTaskDetailFilters(current, { tab: "rules" });
    assert.equal(next.get("view"), null);
    assert.equal(next.has("kpiView"), false);
    assert.equal(next.has("unit"), false);
    assert.equal(next.has("metric"), false);

    const nextKpi = applyTaskDetailFilters(next, {
      tab: "kpi",
      kpiView: "trend",
      kpiUnit: "u1",
      kpiMetric: "m1",
    });
    assert.equal(nextKpi.get("view"), "kpi");
    assert.equal(nextKpi.get("kpiView"), "trend");
    assert.equal(nextKpi.get("unit"), "u1");
    assert.equal(nextKpi.get("metric"), "m1");
  });
});
