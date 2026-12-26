import { Tooltip, Typography } from "antd";
import type { KpiTimelineResponse } from "../../../api/kpi046";
import { formatKpiTime } from "./kpiDisplay";

export function KpiSamplingTimeline({ timeline }: { timeline: KpiTimelineResponse | null }) {
  if (!timeline) return <Typography.Text type="secondary">采样时间线不可用</Typography.Text>;

  return (
    <div data-testid="kpi-sampling-timeline">
      <div className="kpi-sampling-summary">
        数据时间 {formatKpiTime(timeline.window_start)} – {formatKpiTime(timeline.window_end)} · 周期 {timeline.period_count} 分钟{" "}
        {timeline.period_minutes} · 采样 {timeline.sample_rows} · 不可靠 {timeline.unreliable_rows}
        {timeline.hourly ? "（时间线按小时聚合）" : ""}
      </div>
      {timeline.unreliable_metrics?.length ? (
        <div className="kpi-unreliable-metrics" data-testid="kpi-unreliable-metrics">
          {timeline.unreliable_metrics.map((metric) => (
            <Typography.Text key={metric.metric_id} type="secondary">
              {metric.display_name}：{metric.unreliable_rows} 行
              {(metric.causes ?? []).map((cause) => ` · ${cause.cause} ${cause.rows}`).join("")}
            </Typography.Text>
          ))}
        </div>
      ) : null}
      <div className="kpi-sampling-grid" role="list">
        {(timeline.buckets ?? []).map((bucket) => (
          <Tooltip
            key={bucket.start_time}
            title={`${formatKpiTime(bucket.start_time)} · ${bucket.rows} 采样 · 不可靠 ${bucket.unreliable_rows}`}
          >
            <span
              role="listitem"
              className={`kpi-sampling-cell ${bucket.status}`}
              data-status={bucket.status}
            />
          </Tooltip>
        ))}
      </div>
    </div>
  );
}
