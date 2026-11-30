import type { components } from "../../api/client";
import type { KpiMetricResultV7, KpiResultMeasurementUnitV7 } from "../../api/kpiV7";

type KpiPrimaryBehaviorV7 = components["schemas"]["KpiPrimaryBehaviorV7"];

export interface KpiResultFilterState {
  primaryBehavior: KpiPrimaryBehaviorV7 | null;
  measurementUnitId: string | null;
  tagIds: readonly string[];
  keyword: string;
}

export const EMPTY_KPI_RESULT_FILTER: KpiResultFilterState = {
  primaryBehavior: null,
  measurementUnitId: null,
  tagIds: [],
  keyword: "",
};

export const KPI_V7_PRIMARY_BEHAVIOR_OPTIONS: ReadonlyArray<{
  value: KpiPrimaryBehaviorV7;
  label: string;
}> = [
  { value: "cpu_guard", label: "CPU 看护" },
  { value: "success_rate", label: "成功率关注" },
  { value: "failure_count", label: "失败数关注" },
  { value: "memory_guard", label: "内存看护" },
  { value: "display_only", label: "仅展示" },
];

export interface KpiResultTagOption {
  tagId: string;
  code: string;
  name: string;
}

export interface KpiResultMeasurementUnitOption {
  measurementUnitId: string;
  name: string;
}

export function isKpiResultFilterActive(filters: KpiResultFilterState): boolean {
  return (
    filters.primaryBehavior !== null ||
    filters.measurementUnitId !== null ||
    filters.tagIds.length > 0 ||
    filters.keyword.trim() !== ""
  );
}

function matchesKeyword(item: KpiMetricResultV7, keyword: string): boolean {
  const fields = [
    item.metric.name_zh,
    item.metric.name_en,
    item.object.display_name,
    item.primary_behavior_label,
    ...item.additional_tags.map((tag) => tag.name),
  ];
  return fields.some((field) => field.toLowerCase().includes(keyword));
}

/**
 * 在当前已加载页上做客户端筛选。
 *
 * 服务端 metrics 接口当前拒绝任何查询过滤条件；筛选只影响本页展示，
 * 不得改变 summary 的全局计数，也不得额外请求 metrics。
 */
export function filterMetricResults(
  items: readonly KpiMetricResultV7[],
  filters: KpiResultFilterState,
): KpiMetricResultV7[] {
  const keyword = filters.keyword.trim().toLowerCase();
  return items.filter((item) => {
    if (filters.primaryBehavior && item.primary_behavior !== filters.primaryBehavior) {
      return false;
    }
    if (filters.measurementUnitId && item.measurement_unit_id !== filters.measurementUnitId) {
      return false;
    }
    if (filters.tagIds.length > 0) {
      const tagIds = new Set(item.additional_tags.map((tag) => tag.tag_id));
      if (!filters.tagIds.every((tagId) => tagIds.has(tagId))) {
        return false;
      }
    }
    if (keyword && !matchesKeyword(item, keyword)) {
      return false;
    }
    return true;
  });
}

export function collectTagOptions(
  items: readonly KpiMetricResultV7[],
): KpiResultTagOption[] {
  const options: KpiResultTagOption[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    for (const tag of item.additional_tags) {
      if (seen.has(tag.tag_id)) continue;
      seen.add(tag.tag_id);
      options.push({ tagId: tag.tag_id, code: tag.code, name: tag.name });
    }
  }
  return options;
}

export function collectMeasurementUnitOptions(
  items: readonly KpiMetricResultV7[],
  measurementUnits: readonly KpiResultMeasurementUnitV7[] = [],
): KpiResultMeasurementUnitOption[] {
  const options = measurementUnits.map((unit) => ({
    measurementUnitId: unit.measurement_unit_id,
    name: unit.measurement_unit_name,
  }));
  const seen = new Set(options.map((option) => option.measurementUnitId));
  for (const item of items) {
    if (seen.has(item.measurement_unit_id)) continue;
    seen.add(item.measurement_unit_id);
    options.push({ measurementUnitId: item.measurement_unit_id, name: item.measurement_unit_id });
  }
  return options;
}
