import type { KpiMetricResult, MetricStatus } from "../../../api/kpi046";

type KpiMetricLike = Pick<KpiMetricResult, "display_name" | "key" | "status">;

export const KPI_STATUS_META: Record<string, { label: string; color: string }> = {
  pass: { label: "通过", color: "green" },
  warn: { label: "告警", color: "gold" },
  fail: { label: "失败", color: "red" },
  error: { label: "异常", color: "default" },
  skip: { label: "跳过", color: "blue" },
  unreliable: { label: "不可靠", color: "volcano" },
  not_judged: { label: "未判定", color: "purple" },
  pending_config: { label: "未配置", color: "purple" },
  unable_to_judge: { label: "无法判定", color: "default" },
  no_data: { label: "无数据", color: "default" },
};

export function kpiStatusMeta(status: MetricStatus | "no_data") {
  return KPI_STATUS_META[status] ?? { label: status, color: "default" };
}

export const KPI_STATUS_ORDER: Record<string, number> = {
  fail: 0,
  warn: 1,
  unreliable: 2,
  error: 3,
  pending_config: 4,
  unable_to_judge: 5,
  not_judged: 6,
  pass: 7,
  skip: 8,
};

export function formatKpiTime(value?: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate(),
  ).padStart(2, "0")} ${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

export function formatKpiValue(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 1000) / 1000);
}

export function formatKpiThreshold(
  threshold?: {
    comparison: string;
    warn_value?: number | null;
    fail_value?: number | null;
  } | null,
): string {
  if (!threshold) return "未配置";
  const direction = threshold.comparison === "below" ? "低于" : "高于";
  const warn = threshold.warn_value === null || threshold.warn_value === undefined ? "—" : String(threshold.warn_value);
  const fail = threshold.fail_value === null || threshold.fail_value === undefined ? "—" : String(threshold.fail_value);
  return `${direction} 告警 ${warn} / 失败 ${fail}`;
}

export function sortUnitsByWorst<T extends { status: string }>(units: T[]): T[] {
  return [...units].sort(
    (left, right) => (KPI_STATUS_ORDER[left.status] ?? 9) - (KPI_STATUS_ORDER[right.status] ?? 9) || left.status.localeCompare(right.status),
  );
}

export function selectPreferredKpiMetric<T extends KpiMetricLike>(metrics: T[]): T | null {
  const namePriority = (metric: T): number => {
    const name = metric.display_name.toLowerCase();
    if (metric.status === "fail") return 0;
    if (metric.status === "warn") return 1;
    if (name.includes("success rate")) return 2;
    if (name.includes("failure")) return 3;
    if (metric.key) return 4;
    if (metric.status === "pass") return 5;
    return 6;
  };
  return [...metrics]
    .filter((metric) => metric.status !== "unreliable" && metric.status !== "not_judged")
    .sort((left, right) => namePriority(left) - namePriority(right)
      || left.display_name.localeCompare(right.display_name))[0] ?? null;
}
