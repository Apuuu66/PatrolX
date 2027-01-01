import type { ReactNode } from "react";
import { Typography } from "antd";

import type { AlarmActiveMetadata } from "./AlarmActiveStatePanel";
import type { AlarmRecurrenceMetadata } from "./AlarmRecurrencePanel";
import {
  ALARM_SEVERITY_META,
  ALARM_SEVERITY_ORDER,
  ALARM_STATUS_META,
  ALARM_STATUS_ORDER,
  formatCount,
  formatDurationSec,
} from "../utils/alarmDisplay";

/** KPI 卡片：只放一眼能看懂的结论数字，避免摘要行挤成一段小字。 */
interface OverviewKpi {
  label: string;
  value: ReactNode;
  tone?: "fail" | "warn" | "neutral";
  hint?: string;
}

function severityEntries(counts: Record<string, number> | undefined) {
  return ALARM_SEVERITY_ORDER.map((key) => ({
    key,
    label: ALARM_SEVERITY_META[key]?.label ?? key,
    color: ALARM_SEVERITY_META[key]?.color ?? "#8c8c8c",
    textColor: ALARM_SEVERITY_META[key]?.textColor ?? "#595959",
    count: counts?.[key] ?? 0,
  })).filter((entry) => entry.count > 0);
}

function statusEntries(counts: Record<string, number> | undefined) {
  return ALARM_STATUS_ORDER.map((key) => ({
    key,
    label: ALARM_STATUS_META[key]?.label ?? key,
    color: ALARM_STATUS_META[key]?.color ?? "#8c8c8c",
    textColor: ALARM_STATUS_META[key]?.textColor ?? "#595959",
    count: counts?.[key] ?? 0,
  })).filter((entry) => entry.count > 0);
}

interface OverviewDistributionEntry {
  key: string;
  label: string;
  color: string;
  textColor: string;
  count: number;
}

function Distribution({ entries }: { entries: OverviewDistributionEntry[] }) {
  if (!entries.length)
    return <span className="alarm-overview-meta-value">无</span>;
  return (
    <span className="alarm-overview-distribution">
      {entries.map((entry) => (
        <span
          key={entry.key}
          className="alarm-overview-count"
          style={{ color: entry.textColor }}
        >
          <span
            aria-hidden="true"
            className="alarm-count-dot"
            style={{ background: entry.color }}
          />
          {entry.label}
          <span className="alarm-overview-count-value">
            {formatCount(entry.count)}
          </span>
        </span>
      ))}
    </span>
  );
}

function KpiCard({ kpi }: { kpi: OverviewKpi }) {
  return (
    <div className="alarm-overview-kpi" data-tone={kpi.tone ?? "neutral"}>
      <span className="alarm-overview-kpi-label">{kpi.label}</span>
      <span className="alarm-overview-kpi-value">{kpi.value}</span>
      {kpi.hint ? (
        <span className="alarm-overview-kpi-hint">{kpi.hint}</span>
      ) : null}
    </div>
  );
}

function MetaItem({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="alarm-overview-meta-item">
      <span className="alarm-overview-meta-label">{label}</span>
      <span className="alarm-overview-meta-value">{children}</span>
    </div>
  );
}

function KpiGrid({ items }: { items: OverviewKpi[] }) {
  return (
    <div className="alarm-overview-kpis" data-testid="alarm-overview-kpis">
      {items.map((item) => (
        <KpiCard key={item.label} kpi={item} />
      ))}
    </div>
  );
}

function MetaGrid({ children }: { children: ReactNode }) {
  return (
    <div className="alarm-overview-meta" data-testid="alarm-overview-meta">
      {children}
    </div>
  );
}

/**
 * 告警规则专用首屏：把“结论 → 关键数字 → 口径”压成一个可直接读的横幅。
 *
 * 数据全部来自规则 metadata；缺字段时降级为通用摘要，不伪造 0 或风险结论。
 */
export function AlarmRuleOverview({
  alarmActive,
  alarmRecurrence,
  fallbackConclusion,
}: {
  alarmActive?: AlarmActiveMetadata;
  alarmRecurrence?: AlarmRecurrenceMetadata;
  fallbackConclusion: string;
}) {
  if (alarmRecurrence) {
    const totals = alarmRecurrence.totals ?? {};
    const types = alarmRecurrence.types ?? [];
    const fallbackEstimated = types.reduce(
      (sum, type) => sum + (type.estimated_report_total ?? 0),
      0,
    );
    const estimatedTotal =
      totals.estimated_report_totals_complete === false
        ? fallbackEstimated
        : fallbackEstimated;
    const topType = [...types].sort(
      (left, right) =>
        (right.estimated_report_total ?? 0) -
        (left.estimated_report_total ?? 0),
    )[0];
    const notCleared = alarmRecurrence.status_counts?.["Not Cleared"] ?? 0;
    const share =
      estimatedTotal > 0 && topType && topType.estimated_report_total > 0
        ? Math.round(
            ((topType.estimated_report_total / estimatedTotal) * 100 +
              Number.EPSILON) *
              10,
          ) / 10
        : 0;
    const conclusion = topType
      ? `发现未清除反复上报风险：${
          topType.alarm_name || topType.alarm_id || "未知告警"
        } 一条生命周期内反复上报 ${formatCount(topType.estimated_report_total)} 次${
          share > 0
            ? `（占估算上报 ${share < 1 ? "<1" : formatCount(share)}%）`
            : ""
        }${notCleared > 0 ? `，另有 ${formatCount(notCleared)} 条告警至今未清除` : ""}${
          topType.max_duration_sec
            ? `，其中 ${topType.alarm_name || topType.alarm_id || "未知告警"} 已持续 ${formatDurationSec(topType.max_duration_sec)}`
            : ""
        }。`
      : fallbackConclusion;

    const window = alarmRecurrence.window;
    const windowExcluded =
      totals.window_excluded_records ?? window?.excluded_records ?? 0;
    const kpis: OverviewKpi[] = [
      {
        label: "估算上报总数",
        value: formatCount(estimatedTotal),
        tone: "fail",
        hint: "次",
      },
      {
        label: "反复上报类型",
        value: formatCount(totals.repeat_reporting_types ?? 0),
        tone: "fail",
        hint: "种",
      },
      {
        label: "快速复发类型",
        value: formatCount(totals.rapid_recurrence_types ?? 0),
        tone: "fail",
        hint: "种",
      },
      {
        label: "未清除告警",
        value: formatCount(notCleared),
        tone: "fail",
        hint: "条",
      },
      {
        label: "有效生命周期",
        value: formatCount(totals.valid_records ?? 0),
        tone: "neutral",
        hint: "条",
      },
    ];

    return (
      <div className="alarm-overview" data-testid="alarm-rule-overview">
        <Typography.Text strong className="alarm-overview-conclusion">
          {conclusion}
        </Typography.Text>
        <KpiGrid items={kpis} />
        <MetaGrid>
          {window ? (
            <MetaItem label="统计窗口">
              近{" "}
              {formatCount(
                window.lookback_days ??
                  alarmRecurrence.parameters?.lookback_days,
              )}{" "}
              天 （{window.start_at?.slice(0, 16).replace("T", " ")} ~{" "}
              {window.end_at?.slice(0, 16).replace("T", " ")}
              ，以数据末刻为基准）；窗口外 {formatCount(windowExcluded)} 条
            </MetaItem>
          ) : null}
          <MetaItem label="告警覆盖">
            {alarmRecurrence.coverage?.start_at?.slice(0, 16).replace("T", " ")}{" "}
            ~ {alarmRecurrence.coverage?.end_at?.slice(0, 16).replace("T", " ")}
          </MetaItem>
          <MetaItem label="状态">
            <Distribution
              entries={statusEntries(alarmRecurrence.status_counts)}
            />
          </MetaItem>
          <MetaItem label="严重级">
            <Distribution
              entries={severityEntries(alarmRecurrence.severity_counts)}
            />
          </MetaItem>
        </MetaGrid>
      </div>
    );
  }

  if (alarmActive) {
    const totals = alarmActive.totals ?? {};
    const groups = alarmActive.groups ?? [];
    const sortedGroups = [...groups].sort(
      (left, right) => right.duration_sec - left.duration_sec,
    );
    const worstGroup = sortedGroups[0];
    const overDayCount = groups.filter(
      (group) => group.duration_sec > 86_400,
    ).length;
    const activeRecords = totals.active_records ?? groups.length;
    const conclusion = worstGroup
      ? `发现高风险未清除告警：数据末刻仍有 ${formatCount(activeRecords)} 条活动告警（${
          groups.length
        } 组），最长一条 ${worstGroup.alarm_name || "未知告警"} 已持续 ${formatDurationSec(worstGroup.duration_sec)}${
          overDayCount > 0
            ? `，其中 ${formatCount(overDayCount)} 组超过 1 天`
            : ""
        }。`
      : activeRecords > 0
        ? `数据末刻仍有 ${formatCount(activeRecords)} 条活动告警，但分组明细缺失或已截断。`
        : "数据末刻未发现活动告警。";

    const kpis: OverviewKpi[] = [
      {
        label: "活动告警",
        value: formatCount(totals.active_records ?? groups.length),
        tone: "fail",
        hint: "条",
      },
      {
        label: "活动分组",
        value: formatCount(totals.active_groups ?? groups.length),
        tone: "fail",
        hint: "组",
      },
      {
        label: "最长持续",
        value: formatDurationSec(worstGroup?.duration_sec),
        tone: "fail",
        hint: "",
      },
      {
        label: "超 1 天分组",
        value: formatCount(overDayCount),
        tone: "fail",
        hint: "组",
      },
      {
        label: "有效记录",
        value: formatCount(totals.valid_records ?? 0),
        tone: "neutral",
        hint: "条",
      },
    ];

    return (
      <div className="alarm-overview" data-testid="alarm-rule-overview">
        <Typography.Text strong className="alarm-overview-conclusion">
          {conclusion}
        </Typography.Text>
        <KpiGrid items={kpis} />
        <MetaGrid>
          <MetaItem label="观察末刻">
            {alarmActive.coverage?.end_at?.slice(0, 16).replace("T", " ")}
            （告警数据末刻，非任务执行时刻）
          </MetaItem>
          <MetaItem label="告警覆盖">
            {alarmActive.coverage?.start_at?.slice(0, 16).replace("T", " ")} ~{" "}
            {alarmActive.coverage?.end_at?.slice(0, 16).replace("T", " ")}
          </MetaItem>
          <MetaItem label="活动严重级">
            <Distribution
              entries={severityEntries(alarmActive.active_severity_counts)}
            />
          </MetaItem>
          <MetaItem label="判定口径">
            不受统计窗口约束 · 按数据末刻实时判定
          </MetaItem>
        </MetaGrid>
      </div>
    );
  }

  return null;
}
