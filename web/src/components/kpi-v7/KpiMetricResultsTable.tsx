import type { KpiMetricResultV7 } from "../../api/kpiV7";
import {
  KPI_V7_STATUS_LABELS,
  attentionReason,
  describeBaseline,
  differenceSuffix,
  evidenceStateLabel,
  formatMetricValue,
  formatSigned,
  sortMetricResults,
  summarizeTrend,
} from "./kpiV7ResultDisplay";

interface KpiMetricResultsTableProps {
  items: readonly KpiMetricResultV7[];
  onInspect?: (item: KpiMetricResultV7) => void;
}

/** KPI 指标结果表：只负责展示，不改变任何判定。 */
export function KpiMetricResultsTable({
  items,
  onInspect,
}: KpiMetricResultsTableProps) {
  const sorted = sortMetricResults(items);
  if (sorted.length === 0) return null;

  return (
    <div className="kpi-v7-table-wrap">
      <table className="kpi-v7-table kpi-v7-results-table">
        <caption>KPI 指标结果，按当前判定、昨日趋势、重要级别和稳定标识排序</caption>
        <thead>
          <tr>
            <th scope="col">当前判定</th>
            <th scope="col">指标 · 对象</th>
            <th scope="col">主行为 · 标签</th>
            <th scope="col">当天值</th>
            <th scope="col">较昨日趋势</th>
            <th scope="col">3 天趋势</th>
            <th scope="col">基线 · 阈值</th>
            <th scope="col">关注原因</th>
            <th scope="col">证据</th>
            {onInspect ? <th scope="col">操作</th> : null}
          </tr>
        </thead>
        <tbody>
          {sorted.map((item) => {
            const trend = summarizeTrend(item);
            const baseline = describeBaseline(item);
            const showDelta =
              item.primary_behavior !== "display_only" &&
              trend.kind !== "no_baseline" &&
              trend.delta !== null;
            return (
              <tr
                key={item.metric_result_id}
                data-testid="kpi-v7-result-row"
                data-metric-result-id={item.metric_result_id}
              >
                <td>
                  <span
                    className={`kpi-v7-status is-${item.status}`}
                    data-testid="kpi-v7-result-status"
                  >
                    {KPI_V7_STATUS_LABELS[item.status]}
                  </span>
                </td>
                <td>
                  <div className="kpi-v7-metric-cell">
                    <span className="kpi-v7-metric-name">{item.metric.name_zh}</span>
                    <span className="kpi-v7-metric-object">
                      {item.object.display_name}
                      {item.metric.name_en ? ` · ${item.metric.name_en}` : ""}
                    </span>
                  </div>
                </td>
                <td>
                  <div className="kpi-v7-tag-list">
                    <span className="kpi-v7-tag is-behavior">{item.primary_behavior_label}</span>
                    {item.additional_tags.map((tag) => (
                      <span key={tag.tag_id} className="kpi-v7-tag">
                        {tag.name}
                      </span>
                    ))}
                  </div>
                </td>
                <td className="kpi-v7-number" data-testid="kpi-v7-result-today">
                  {formatMetricValue(item.today.value, item.metric.display_unit)}
                </td>
                <td>
                  <span
                    className={`kpi-v7-trend is-${trend.kind}`}
                    data-testid="kpi-v7-result-trend"
                  >
                    <span>{trend.label}</span>
                    {showDelta ? (
                      <span className="kpi-v7-trend-delta">
                        {formatSigned(trend.delta as number, differenceSuffix(item))}
                      </span>
                    ) : null}
                  </span>
                </td>
                <td>
                  <span className="kpi-v7-trend-values" data-testid="kpi-v7-result-trend-values">
                    {item.trend
                      .map((point) => formatMetricValue(point.value, item.metric.display_unit))
                      .join(" → ")}
                  </span>
                </td>
                <td>
                  <div className="kpi-v7-baseline" data-testid="kpi-v7-result-baseline">
                    <span className="kpi-v7-baseline-label">{baseline.label}</span>
                    <span className="kpi-v7-baseline-detail">{baseline.detail}</span>
                  </div>
                </td>
                <td className="kpi-v7-reason" data-testid="kpi-v7-result-reason">
                  {attentionReason(item)}
                </td>
                <td>
                  <span
                    className={`kpi-v7-evidence-state${item.evidence.available ? " is-available" : ""}`}
                    data-testid="kpi-v7-result-evidence"
                  >
                    {evidenceStateLabel(item)}
                  </span>
                </td>
                {onInspect ? (
                  <td>
                    <button
                      type="button"
                      className="kpi-v7-button"
                      onClick={() => onInspect(item)}
                    >
                      查看
                    </button>
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

