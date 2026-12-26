import type { RuleStatus } from "../api/http";
import { STATUS_KEYS, type StatusFilter } from "./taskFilter.ts";
import type { RuleSortMode } from "./ruleResults.ts";

export type TaskDetailTab = "rules" | "kpi" | "inventory" | "logs" | "report";
export type TaskKpiView = "overview" | "trend";

export interface TaskDetailFilterState {
  tab: TaskDetailTab;
  status: StatusFilter;
  category: string | null;
  search: string;
  sort: RuleSortMode;
  kpiView: TaskKpiView;
  kpiUnit: string | null;
  kpiMetric: string | null;
}

export interface TaskDetailFilterChanges {
  tab?: TaskDetailTab;
  status?: StatusFilter;
  category?: string | null;
  search?: string;
  sort?: RuleSortMode;
  kpiView?: TaskKpiView;
  kpiUnit?: string | null;
  kpiMetric?: string | null;
}

const TABS: TaskDetailTab[] = ["rules", "kpi", "inventory", "logs", "report"];
const KPI_VIEWS: TaskKpiView[] = ["overview", "trend"];

export function parseTaskDetailFilters(
  searchParams: URLSearchParams,
): TaskDetailFilterState {
  const view = searchParams.get("view") as TaskDetailTab | null;
  const status = searchParams.get("status") as RuleStatus | null;
  const sort = searchParams.get("sort") as RuleSortMode | null;
  const kpiView = searchParams.get("kpiView") as TaskKpiView | null;

  return {
    tab: view && TABS.includes(view) ? view : "rules",
    status: status && STATUS_KEYS.includes(status) ? status : null,
    category: searchParams.get("category") || null,
    search: searchParams.get("search") ?? "",
    sort: sort === "severity" ? "severity" : "default",
    kpiView: kpiView && KPI_VIEWS.includes(kpiView) ? kpiView : "overview",
    kpiUnit: searchParams.get("unit") || null,
    kpiMetric: searchParams.get("metric") || null,
  };
}

export function applyTaskDetailFilters(
  current: URLSearchParams,
  changes: TaskDetailFilterChanges,
): URLSearchParams {
  const next = new URLSearchParams(current);
  const setValue = (key: string, value?: string | null) => {
    if (value == null || value === "") next.delete(key);
    else next.set(key, value);
  };

  const willLeaveKpi = changes.tab === "rules" || changes.tab === "inventory" || changes.tab === "logs" || changes.tab === "report";
  if (changes.tab !== undefined) setValue("view", changes.tab === "rules" ? null : changes.tab);
  if (changes.status !== undefined) setValue("status", changes.status);
  if (changes.category !== undefined) setValue("category", changes.category);
  if (changes.search !== undefined) setValue("search", changes.search.trim());
  if (changes.sort !== undefined) setValue("sort", changes.sort === "severity" ? "severity" : null);

  if (willLeaveKpi) {
    next.delete("kpiView");
    next.delete("unit");
    next.delete("metric");
  } else {
    if (changes.kpiView !== undefined) setValue("kpiView", changes.kpiView === "overview" ? null : changes.kpiView);
    if (changes.kpiUnit !== undefined) setValue("unit", changes.kpiUnit);
    if (changes.kpiMetric !== undefined) setValue("metric", changes.kpiMetric);
  }

  return next;
}
