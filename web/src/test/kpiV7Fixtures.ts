import type { components } from "../api/client";

export type KpiMetricResultV7 = components["schemas"]["KpiMetricResultV7"];
export type KpiMetricResultPageV7 = components["schemas"]["KpiMetricResultPageV7"];
export type KpiResultMeasurementUnitV7 = components["schemas"]["KpiResultMeasurementUnitV7"];
export type KpiMetricResultTrendPointV7 = components["schemas"]["KpiMetricResultTrendPointV7"];
export type KpiMetricResultTodayV7 = components["schemas"]["KpiMetricResultTodayV7"];
export type KpiPrimaryBehaviorV7 = components["schemas"]["KpiPrimaryBehaviorV7"];
export type KpiAggregationV7 = components["schemas"]["KpiAggregationV7"];
export type KpiUnitCodeV7 = components["schemas"]["KpiUnitCodeV7"];

export const KPI_V7_TREND_DATES = ["2026-11-28", "2026-11-29", "2026-11-30"] as const;

export interface KpiV7BehaviorMeta {
  label: string;
  metricId: string;
  nameZh: string;
  nameEn: string;
  unitCode: KpiUnitCodeV7;
  displayUnit: string;
  aggregation: KpiAggregationV7;
}

export const KPI_V7_BEHAVIOR_META: Record<KpiPrimaryBehaviorV7, KpiV7BehaviorMeta> = {
  cpu_guard: {
    label: "CPU 看护",
    metricId: "cpu_max_usage",
    nameZh: "CPU Max Usage(%)",
    nameEn: "CPU Max Usage",
    unitCode: "percent",
    displayUnit: "%",
    aggregation: "max",
  },
  success_rate: {
    label: "成功率关注",
    metricId: "success_rate",
    nameZh: "成功率(%)",
    nameEn: "Success Rate",
    unitCode: "percent",
    displayUnit: "%",
    aggregation: "min",
  },
  failure_count: {
    label: "失败数关注",
    metricId: "failure_count",
    nameZh: "失败数",
    nameEn: "Failure Count",
    unitCode: "count",
    displayUnit: "",
    aggregation: "sum",
  },
  memory_guard: {
    label: "内存看护",
    metricId: "physical_memory_usage",
    nameZh: "Physical Memory Usage(%)",
    nameEn: "Physical Memory Usage",
    unitCode: "percent",
    displayUnit: "%",
    aggregation: "latest",
  },
  display_only: {
    label: "仅展示",
    metricId: "display_only_metric",
    nameZh: "展示指标",
    nameEn: "Display Only Metric",
    unitCode: "count",
    displayUnit: "",
    aggregation: "latest",
  },
};

export function makeToday(
  value: number | null,
  aggregation: KpiAggregationV7 = "max",
  unitCode: KpiUnitCodeV7 = "percent",
  date = "2026-11-30",
): KpiMetricResultTodayV7 {
  return {
    date,
    value,
    aggregation,
    daily_unit_code: unitCode,
    point_count: 96,
  };
}

export function makeTrend(
  values: readonly [number | null, number | null, number | null],
  aggregation: KpiAggregationV7 = "max",
): KpiMetricResultTrendPointV7[] {
  return values.map((value, index) => ({
    date: KPI_V7_TREND_DATES[index],
    value,
    aggregation,
    point_count: 96,
  }));
}

export function makeMetricResult(
  overrides: Partial<KpiMetricResultV7> = {},
): KpiMetricResultV7 {
  return {
    metric_result_id: "result-cpu",
    measurement_unit_id: "pod_metric_unit",
    object: { object_key: "pod-a", display_name: "pod-a" },
    metric: {
      metric_definition_id: "md-cpu",
      metric_id: "cpu_max_usage",
      name_zh: "CPU Max Usage(%)",
      name_en: "CPU Max Usage",
      unit_code: "percent",
      display_unit: "%",
      source_column: "CPU Max Usage(%)",
    },
    primary_behavior: "cpu_guard",
    primary_behavior_label: "CPU 看护",
    additional_tags: [],
    is_team_focus: false,
    status: "attention",
    status_reason: "cpu_above_baseline",
    status_detail: "当天最大 CPU 78.200%，高于冻结基线 58.000%。",
    today: makeToday(78.2, "max", "percent"),
    trend: makeTrend([60.4, 75.8, 78.2], "max"),
    baseline: { status: "configured", value: 58, frozen_at: "2026-11-30T09:00:00.000Z" },
    data_quality: {
      input_point_count: 96,
      effective_point_count: 96,
      invalid_time_count: 0,
      not_reliable_count: 0,
      nonempty_cause_count: 0,
      invalid_value_count: 0,
    },
    evidence: { available: true, evidence_id: "ev-cpu", unavailable_reason: null },
    ...overrides,
  };
}

export function makeBehaviorMetric(
  behavior: KpiPrimaryBehaviorV7,
  overrides: Partial<KpiMetricResultV7> = {},
): KpiMetricResultV7 {
  const meta = KPI_V7_BEHAVIOR_META[behavior];
  return makeMetricResult({
    metric_result_id: `result-${behavior}`,
    metric: {
      metric_definition_id: `md-${behavior}`,
      metric_id: meta.metricId,
      name_zh: meta.nameZh,
      name_en: meta.nameEn,
      unit_code: meta.unitCode,
      display_unit: meta.displayUnit,
      source_column: meta.nameZh,
    },
    primary_behavior: behavior,
    primary_behavior_label: meta.label,
    status: "normal",
    status_reason: behavior === "display_only" ? "display_only" : null,
    status_detail: behavior === "display_only" ? "仅展示指标不参与需处理判定。" : null,
    today: makeToday(0, meta.aggregation, meta.unitCode),
    trend: makeTrend([0, 0, 0], meta.aggregation),
    baseline: { status: "not_applicable" },
    ...overrides,
  });
}

export function makeMeasurementUnit(
  overrides: Partial<KpiResultMeasurementUnitV7> = {},
): KpiResultMeasurementUnitV7 {
  return {
    measurement_unit_id: "pod_metric_unit",
    measurement_unit_name: "Pod Metric Unit",
    measurement_unit_name_en: "Pod Metric Unit",
    measurement_unit_type: "pod_metric_unit",
    status: "ready",
    status_reason: null,
    window: {
      anchor_date: "2026-11-30",
      start_at: "2026-11-28T00:00:00.000Z",
      end_at: "2026-11-30T23:59:59.000Z",
      timezone: "Asia/Shanghai",
    },
    selection: { volume: 0, period_minutes: 15, source_files: [] },
    ...overrides,
  };
}

export type KpiMetricEvidenceV7 = components["schemas"]["KpiMetricEvidenceV7"];

export function makeKpiEvidenceV7(
  overrides: Partial<KpiMetricEvidenceV7> = {},
): KpiMetricEvidenceV7 {
  return {
    schema_version: "7.0.0",
    task_id: "task-1",
    generation_id: "g-1",
    evidence_id: "ev-cpu",
    result_id: "result-cpu",
    measurement_unit: {
      measurement_unit_id: "pod_metric_unit",
      name_zh: "Pod 指标单元",
      measurement_unit_type: "pod_metric_unit",
    },
    object: { object_key: "pod-a", display_name: "pod-a" },
    metric: {
      metric_definition_id: "md-cpu",
      metric_id: "cpu_max_usage",
      name_zh: "CPU Max Usage(%)",
      name_en: "CPU Max Usage",
      unit_code: "percent",
      display_unit: "%",
      primary_behavior: "cpu_guard",
      source_column: "CPU Max Usage(%)",
      additional_tags: [],
    },
    window: {
      start_at: "2026-11-28T00:00:00+08:00",
      end_at: "2026-11-30T23:59:59+08:00",
      timezone: "Asia/Shanghai",
    },
    selection: {
      volume: 0,
      period_minutes: 15,
      source_files: [
        {
          source_file_id: "sf-1",
          relative_path: "kpi/cpu.csv",
          size_bytes: 1024,
          sha256: "a".repeat(64),
        },
      ],
    },
    baseline: {
      status: "configured",
      value_percent: 58,
      frozen_at: "2026-11-30T09:00:00.000Z",
    },
    summary: {
      input_point_count: 96,
      point_count: 96,
      effective_point_count: 96,
      invalid_time_count: 0,
      not_reliable_count: 0,
      nonempty_cause_count: 0,
      invalid_value_count: 0,
    },
    daily_summary: [
      { date: "2026-11-28", value: 60.4, aggregation: "max", point_count: 96 },
      { date: "2026-11-29", value: 75.8, aggregation: "max", point_count: 96 },
      { date: "2026-11-30", value: 78.2, aggregation: "max", point_count: 96 },
    ],
    points: [
      {
        object_key: "pod-a",
        measured_at: "2026-11-30T10:00:00+08:00",
        star_at: "2026-11-30T10:00:00+08:00",
        end_at: "2026-11-30T10:15:00+08:00",
        value: 78.2,
        reliability: "reliable",
        cause: "",
        included_in_calculation: true,
        exclusion_reason: null,
        source_file_id: "sf-1",
        source_line: 2,
      },
      {
        object_key: "pod-a",
        measured_at: "2026-11-30T10:15:00+08:00",
        star_at: "2026-11-30T10:15:00+08:00",
        end_at: "2026-11-30T10:30:00+08:00",
        value: 79.1,
        reliability: "reliable",
        cause: "",
        included_in_calculation: true,
        exclusion_reason: null,
        source_file_id: "sf-1",
        source_line: 3,
      },
    ],
    empty_state: null,
    sources: [
      {
        source_file_id: "sf-1",
        relative_path: "kpi/cpu.csv",
        period_minutes: 15,
        volume: 0,
        row_count: 96,
      },
    ],
    data_errors: [],
    ...overrides,
  };
}
