import type { KpiMetricResultV7, KpiResultMeasurementUnitV7 } from "../../api/kpiV7";
import {
  EMPTY_KPI_RESULT_FILTER,
  KPI_V7_PRIMARY_BEHAVIOR_OPTIONS,
  collectMeasurementUnitOptions,
  collectTagOptions,
  filterMetricResults,
  isKpiResultFilterActive,
  type KpiResultFilterState,
} from "./kpiV7Filters";

interface KpiResultFiltersProps {
  items: readonly KpiMetricResultV7[];
  measurementUnits?: readonly KpiResultMeasurementUnitV7[];
  value: KpiResultFilterState;
  onChange: (next: KpiResultFilterState) => void;
}

/** 结果筛选条：主行为单选、测量单元单选、附加标签多选（AND）和关键字搜索。 */
export function KpiResultFilters({
  items,
  measurementUnits = [],
  value,
  onChange,
}: KpiResultFiltersProps) {
  const filteredCount = filterMetricResults(items, value).length;
  const tagOptions = collectTagOptions(items);
  const unitOptions = collectMeasurementUnitOptions(items, measurementUnits);

  const update = (patch: Partial<KpiResultFilterState>) => {
    onChange({ ...value, ...patch });
  };

  return (
    <div className="kpi-v7-filters" role="search" aria-label="KPI 结果筛选">
      <div className="kpi-v7-filter-field">
        <label htmlFor="kpi-v7-filter-behavior">主行为</label>
        <select
          id="kpi-v7-filter-behavior"
          value={value.primaryBehavior ?? ""}
          onChange={(event) =>
            update({
              primaryBehavior: (event.target.value || null) as KpiResultFilterState["primaryBehavior"],
            })
          }
        >
          <option value="">全部主行为</option>
          {KPI_V7_PRIMARY_BEHAVIOR_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      <div className="kpi-v7-filter-field">
        <label htmlFor="kpi-v7-filter-unit">测量单元</label>
        <select
          id="kpi-v7-filter-unit"
          value={value.measurementUnitId ?? ""}
          onChange={(event) =>
            update({ measurementUnitId: event.target.value || null })
          }
        >
          <option value="">全部测量单元</option>
          {unitOptions.map((option) => (
            <option key={option.measurementUnitId} value={option.measurementUnitId}>
              {option.name}
            </option>
          ))}
        </select>
      </div>

      <fieldset className="kpi-v7-filter-field kpi-v7-filter-tags">
        <legend>附加标签</legend>
        <div className="kpi-v7-filter-tag-list">
          {tagOptions.length === 0 ? (
            <span className="kpi-v7-filter-empty">当前结果没有附加标签</span>
          ) : (
            tagOptions.map((tag) => (
              <label key={tag.tagId} className="kpi-v7-check">
                <input
                  type="checkbox"
                  checked={value.tagIds.includes(tag.tagId)}
                  onChange={(event) =>
                    update({
                      tagIds: event.target.checked
                        ? [...value.tagIds, tag.tagId]
                        : value.tagIds.filter((tagId) => tagId !== tag.tagId),
                    })
                  }
                />
                <span>{tag.name}</span>
              </label>
            ))
          )}
        </div>
      </fieldset>

      <div className="kpi-v7-filter-field kpi-v7-filter-keyword">
        <label htmlFor="kpi-v7-filter-keyword">关键字</label>
        <input
          id="kpi-v7-filter-keyword"
          type="search"
          value={value.keyword}
          onChange={(event) => update({ keyword: event.target.value })}
          placeholder="指标、对象或标签"
        />
      </div>

      <button
        type="button"
        className="kpi-v7-button"
        disabled={!isKpiResultFilterActive(value)}
        onClick={() => onChange(EMPTY_KPI_RESULT_FILTER)}
      >
        重置筛选
      </button>
      <span className="kpi-v7-filter-count" data-testid="kpi-v7-filter-count" role="status">
        筛选后 {filteredCount} 项
      </span>
    </div>
  );
}
