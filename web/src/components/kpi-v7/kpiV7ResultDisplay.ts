import type { components } from "../../api/client";

type KpiMetricResultV7 = components["schemas"]["KpiMetricResultV7"];
type KpiMetricResultTrendPointV7 = components["schemas"]["KpiMetricResultTrendPointV7"];
type KpiResultMeasurementUnitV7 = components["schemas"]["KpiResultMeasurementUnitV7"];
type KpiResultStatusV7 = components["schemas"]["KpiResultStatusV7"];
type KpiPrimaryBehaviorV7 = components["schemas"]["KpiPrimaryBehaviorV7"];
type KpiEvidenceUnavailableReasonV7 = components["schemas"]["KpiEvidenceUnavailableReasonV7"];

export type {
  KpiMetricResultTrendPointV7,
  KpiResultMeasurementUnitV7,
  KpiResultStatusV7,
};

export type KpiTrendKind = "worsened" | "stable" | "improved" | "no_baseline";

export interface KpiTrendSummary {
  kind: KpiTrendKind;
  label: string;
  todayValue: number | null;
  yesterdayValue: number | null;
  delta: number | null;
  points: KpiMetricResultTrendPointV7[];
}

export interface KpiBaselineSummary {
  label: string;
  detail: string;
  difference: number | null;
}

export interface KpiMetricResultGroup {
  measurementUnitId: string;
  measurementUnit: KpiResultMeasurementUnitV7 | null;
  items: KpiMetricResultV7[];
}

export const KPI_V7_STATUS_LABELS: Record<KpiResultStatusV7, string> = {
  attention: "需处理",
  normal: "正常",
  observe: "观察",
  no_baseline: "暂无基线",
  unjudgeable: "无法判定",
  data_error: "数据异常",
};

const STATUS_RANK: Record<KpiResultStatusV7, number> = {
  attention: 0,
  data_error: 1,
  unjudgeable: 2,
  observe: 3,
  no_baseline: 4,
  normal: 5,
};

const TREND_RANK: Record<KpiTrendKind, number> = {
  worsened: 0,
  stable: 1,
  improved: 2,
  no_baseline: 3,
};

const BEHAVIOR_RANK: Record<KpiPrimaryBehaviorV7, number> = {
  cpu_guard: 0,
  success_rate: 1,
  failure_count: 2,
  memory_guard: 3,
  display_only: 4,
};

const TREND_LABELS: Record<KpiTrendKind, string> = {
  worsened: "恶化",
  stable: "稳定",
  improved: "改善",
  no_baseline: "无对比",
};

const STATUS_REASON_LABELS: Record<string, string> = {
  cpu_above_baseline: "CPU 高于冻结基线",
  success_rate_below_100: "成功率低于 100%",
  failure_count_positive: "失败数大于 0",
  memory_trend_display_only: "内存仅展示最近 3 天趋势",
  display_only: "仅展示指标不参与需处理判定。",
  no_baseline: "未配置冻结基线，暂不判定",
  config_required: "KPI 配置缺失，无法判定",
};

const EVIDENCE_UNAVAILABLE_LABELS: Record<KpiEvidenceUnavailableReasonV7, string> = {
  file_missing: "证据文件缺失",
  file_corrupt: "证据文件损坏",
  schema_invalid: "证据结构异常",
  read_failed: "证据读取失败",
};

const NUMBER_FORMATTER = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const EPSILON = 1e-9;

function compareText(left: string, right: string): number {
  if (left < right) return -1;
  if (left > right) return 1;
  return 0;
}

function previousDate(date: string | null): string {
  if (!date) return "";
  const parsed = new Date(`${date}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return "";
  parsed.setUTCDate(parsed.getUTCDate() - 1);
  return parsed.toISOString().slice(0, 10);
}

function findYesterdayValue(item: KpiMetricResultV7): number | null {
  const yesterday = previousDate(item.today.date);
  if (!yesterday) return null;
  const point = item.trend.find((candidate) => candidate.date === yesterday);
  return point ? point.value : null;
}

export function differenceSuffix(item: KpiMetricResultV7): string {
  return item.metric.unit_code === "percent" ? "pp" : (item.metric.display_unit ?? "");
}

export function formatMetricValue(value: number | null, displayUnit?: string | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  return `${NUMBER_FORMATTER.format(value)}${displayUnit ?? ""}`;
}

export function formatSigned(value: number, suffix: string): string {
  const sign = value > 0 ? "+" : value < 0 ? "-" : "";
  return `${sign}${NUMBER_FORMATTER.format(Math.abs(value))}${suffix}`;
}

/** 昨日趋势摘要：成功率下降为恶化，其余主行为上升为恶化。 */
export function summarizeTrend(item: KpiMetricResultV7): KpiTrendSummary {
  const todayValue = item.today.value;
  const yesterdayValue = findYesterdayValue(item);
  const delta =
    todayValue !== null && yesterdayValue !== null ? todayValue - yesterdayValue : null;
  const points = item.trend;

  if (item.primary_behavior === "display_only") {
    return {
      kind: "stable",
      label: "仅展示",
      todayValue,
      yesterdayValue,
      delta,
      points,
    };
  }

  if (todayValue === null || yesterdayValue === null || delta === null) {
    return {
      kind: "no_baseline",
      label: TREND_LABELS.no_baseline,
      todayValue,
      yesterdayValue,
      delta: null,
      points,
    };
  }

  let kind: KpiTrendKind = "stable";
  if (Math.abs(delta) > EPSILON) {
    if (item.primary_behavior === "success_rate") {
      kind = delta < 0 ? "worsened" : "improved";
    } else {
      kind = delta > 0 ? "worsened" : "improved";
    }
  }

  return {
    kind,
    label: TREND_LABELS[kind],
    todayValue,
    yesterdayValue,
    delta,
    points,
  };
}

/** 固定排序：当前判定 → 昨日趋势 → 重要级别 → 稳定标识。 */
export function sortMetricResults(items: readonly KpiMetricResultV7[]): KpiMetricResultV7[] {
  return [...items].sort((left, right) => {
    const statusDiff = STATUS_RANK[left.status] - STATUS_RANK[right.status];
    if (statusDiff !== 0) return statusDiff;
    const trendDiff =
      TREND_RANK[summarizeTrend(left).kind] - TREND_RANK[summarizeTrend(right).kind];
    if (trendDiff !== 0) return trendDiff;
    const behaviorDiff = BEHAVIOR_RANK[left.primary_behavior] - BEHAVIOR_RANK[right.primary_behavior];
    if (behaviorDiff !== 0) return behaviorDiff;
    return compareText(left.metric_result_id, right.metric_result_id);
  });
}

/** 按测量单元顺序分组；未知单元按首次出现顺序排在已知单元之后。 */
export function groupMetricResults(
  items: readonly KpiMetricResultV7[],
  measurementUnits: readonly KpiResultMeasurementUnitV7[] = [],
): KpiMetricResultGroup[] {
  const itemsByUnit = new Map<string, KpiMetricResultV7[]>();
  for (const item of items) {
    const existing = itemsByUnit.get(item.measurement_unit_id);
    if (existing) {
      existing.push(item);
    } else {
      itemsByUnit.set(item.measurement_unit_id, [item]);
    }
  }

  const knownIds = new Set(measurementUnits.map((unit) => unit.measurement_unit_id));
  const knownGroups = measurementUnits
    .filter((unit) => itemsByUnit.has(unit.measurement_unit_id))
    .map((unit) => ({
      measurementUnitId: unit.measurement_unit_id,
      measurementUnit: unit,
      items: sortMetricResults(itemsByUnit.get(unit.measurement_unit_id) ?? []),
    }));
  const unknownGroups = [...itemsByUnit.keys()]
    .filter((unitId) => !knownIds.has(unitId))
    .map((unitId) => ({
      measurementUnitId: unitId,
      measurementUnit: null,
      items: sortMetricResults(itemsByUnit.get(unitId) ?? []),
    }));

  return [...knownGroups, ...unknownGroups];
}

/** 基线差异摘要；缺失基线必须显式说明，不得按 0 基线误报。 */
export function describeBaseline(item: KpiMetricResultV7): KpiBaselineSummary {
  const baseline = item.baseline;
  const unit = item.metric.display_unit;

  if (baseline.status === "not_applicable") {
    return { label: "不建基线", detail: "该主行为不使用基线", difference: null };
  }
  if (baseline.status === "missing" || baseline.value === null) {
    return { label: "暂无基线", detail: "未配置冻结基线", difference: null };
  }
  if (item.today.value === null) {
    return { label: "暂无当天值", detail: "当天无有效数据，无法与基线比较", difference: null };
  }

  const difference = item.today.value - baseline.value;
  const magnitude = Math.abs(difference);
  const label =
    magnitude <= EPSILON ? "与基线持平" : difference > 0 ? "高于基线" : "低于基线";
  const detail = `${formatMetricValue(item.today.value, unit)} / 基线 ${formatMetricValue(
    baseline.value,
    unit,
  )}（${formatSigned(difference, differenceSuffix(item))}）`;
  return { label, detail, difference };
}

/** 关注原因：优先服务端判定说明；缺失基线使用固定文案，避免误报需处理。 */
export function attentionReason(item: KpiMetricResultV7): string {
  if (item.status === "no_baseline") {
    return STATUS_REASON_LABELS.no_baseline;
  }
  if (item.status_detail?.trim()) return item.status_detail;
  if (item.status_reason?.trim()) {
    return STATUS_REASON_LABELS[item.status_reason] ?? item.status_reason;
  }
  return "暂无关注原因";
}

/** 证据可用性文案。 */
export function evidenceStateLabel(item: KpiMetricResultV7): string {
  if (item.evidence.available) return "证据可用";
  if (item.evidence.unavailable_reason) {
    return EVIDENCE_UNAVAILABLE_LABELS[item.evidence.unavailable_reason];
  }
  return "证据不可用";
}
