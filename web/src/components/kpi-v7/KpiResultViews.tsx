import type { components } from "../../api/client";
import type { KpiMetricResultV7, KpiResultMeasurementUnitV7 } from "../../api/kpiV7";
import { KpiMetricResultsTable } from "./KpiMetricResultsTable";
import { groupMetricResults } from "./kpiV7ResultDisplay";

export {
  attentionReason,
  describeBaseline,
  groupMetricResults,
  sortMetricResults,
  summarizeTrend,
} from "./kpiV7ResultDisplay";
export type {
  KpiBaselineSummary,
  KpiMetricResultGroup,
  KpiTrendKind,
  KpiTrendSummary,
} from "./kpiV7ResultDisplay";

type MeasurementUnitTypeV7 = components["schemas"]["MeasurementUnitTypeV7"];
type KpiMeasurementUnitRunStatusV7 = components["schemas"]["KpiMeasurementUnitRunStatusV7"];

interface KpiResultViewsProps {
  items: readonly KpiMetricResultV7[];
  measurementUnits?: readonly KpiResultMeasurementUnitV7[];
  onInspect?: (item: KpiMetricResultV7) => void;
}

const UNIT_TYPE_LABELS: Record<MeasurementUnitTypeV7, string> = {
  pod_metric_unit: "Pod",
  container_metric_unit: "Container",
  call_session_api_statistics: "Call",
};

const UNIT_RUN_STATUS_LABELS: Record<KpiMeasurementUnitRunStatusV7, string> = {
  ready: "就绪",
  empty: "无数据",
  skipped: "已跳过",
  unjudgeable: "无法判定",
  configuration_conflict: "配置冲突",
  data_error: "数据异常",
};

function datePart(value: string): string {
  return value.slice(0, 10);
}

function formatWindow(unit: KpiResultMeasurementUnitV7): string {
  const start = datePart(unit.window.start_at);
  const end = datePart(unit.window.end_at);
  if (!start || !end) return "";
  return `${start} 至 ${end}`;
}

/** 按测量单元分组展示 KPI 结果；组内由表格负责固定排序。 */
export function KpiResultViews({
  items,
  measurementUnits = [],
  onInspect,
}: KpiResultViewsProps) {
  const groups = groupMetricResults(items, measurementUnits);
  if (groups.length === 0) return null;

  return (
    <div className="kpi-v7-result-groups">
      {groups.map((group) => {
        const unit = group.measurementUnit;
        const name = unit?.measurement_unit_name ?? group.measurementUnitId;
        const typeLabel = unit ? UNIT_TYPE_LABELS[unit.measurement_unit_type] : "测量单元";
        const statusLabel = unit ? UNIT_RUN_STATUS_LABELS[unit.status] : "状态未知";
        const window = unit ? formatWindow(unit) : "";
        return (
          <section
            key={group.measurementUnitId}
            className="kpi-v7-result-group"
            aria-label={`${name} KPI 结果`}
          >
            <header className="kpi-v7-result-group-header">
              <div className="kpi-v7-result-group-title">
                <h3>{name}</h3>
                <span className="kpi-v7-result-group-meta">
                  {typeLabel} · {statusLabel}
                </span>
              </div>
              <div className="kpi-v7-result-group-side">
                <span>{group.items.length} 项</span>
                {window ? <span>{window}</span> : null}
              </div>
            </header>
            <KpiMetricResultsTable items={group.items} onInspect={onInspect} />
          </section>
        );
      })}
    </div>
  );
}
