import type { ReactNode } from "react";
import { Typography } from "antd";
import dayjs from "dayjs";

import type { AlarmActiveGroup, AlarmActiveMetadata } from "./AlarmActiveStatePanel";
import type {
  AlarmRecurrenceMetadata,
  AlarmRecurrenceObject,
  AlarmRecurrenceType,
} from "./AlarmRecurrencePanel";
import {
  ALARM_SEVERITY_META,
  ALARM_SEVERITY_ORDER,
  ALARM_STATUS_META,
  ALARM_STATUS_ORDER,
  formatCount,
  formatDurationSec,
} from "../utils/alarmDisplay";

interface OverviewKpi {
  label: string;
  value: ReactNode;
  tone?: "fail" | "warn" | "neutral";
  hint?: ReactNode;
}

interface OverviewDistributionEntry {
  key: string;
  label: string;
  color: string;
  textColor: string;
  count: number;
}

interface RecurrencePriority {
  type: AlarmRecurrenceType;
  rank: number;
  share: number;
  objectLabel: string;
  metricValue: ReactNode;
  metricLabel: string;
}

interface RecurrenceConcentration {
  type: AlarmRecurrenceType;
  share: number;
  width: number;
  color: string;
}

interface ActiveCluster {
  key: string;
  title: string;
  description: string;
  priorityLabel: string;
  priorityOrder: number;
  groups: AlarmActiveGroup[];
  groupCount: number;
  objects: string[];
  estimatedTotal: number;
  maxDurationSec: number;
  severity: string;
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

function KpiGrid({ items }: { items: OverviewKpi[] }) {
  return (
    <div className="alarm-overview-kpis" data-testid="alarm-overview-kpis">
      {items.map((item) => <KpiCard key={item.label} kpi={item} />)}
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

function MetaGrid({ children }: { children: ReactNode }) {
  return (
    <div className="alarm-overview-meta" data-testid="alarm-overview-meta">
      {children}
    </div>
  );
}

function formatMoment(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = dayjs(value);
  return parsed.isValid()
    ? parsed.format("YYYY-MM-DD HH:mm (UTCZ)")
    : value;
}

function percent(value: number): string {
  const rounded = Math.round(value * 10 + Number.EPSILON) / 10;
  return rounded > 0 && rounded < 1 ? "<1" : formatCount(rounded);
}

function sortRecurrenceTypes(types: AlarmRecurrenceType[]) {
  return [...types].sort(
    (left, right) =>
      (right.estimated_report_total ?? 0) -
      (left.estimated_report_total ?? 0),
  );
}

function pickRecurrenceObject(
  type: AlarmRecurrenceType,
): AlarmRecurrenceObject | undefined {
  const objects = type.objects ?? [];
  return [...objects].sort(
    (left, right) =>
      (right.not_cleared_count ?? 0) - (left.not_cleared_count ?? 0) ||
      (right.estimated_report_total ?? 0) -
        (left.estimated_report_total ?? 0) ||
      (right.max_duration_sec ?? 0) - (left.max_duration_sec ?? 0),
  )[0];
}

function recurrenceObjectLabel(type: AlarmRecurrenceType): string {
  const objectCount = type.object_count ?? type.objects?.length ?? 0;
  const primary = pickRecurrenceObject(type);
  const primaryObject = primary?.object ?? type.object;
  if (!primaryObject) return "对象未识别";
  if (objectCount > 1) return `${formatCount(objectCount)} 个对象 · ${primaryObject}`;
  return primaryObject;
}

/**
 * 用可解释的排序生成优先处置队列：
 * 未清除与长挂状态优先放大，估算上报量作为集中度权重参与排序。
 */
function recurrencePriorityScore(
  type: AlarmRecurrenceType,
  estimatedTotal: number,
): number {
  const estimated = type.estimated_report_total ?? 0;
  return (
    Math.log10(estimated + 1) * 1_000_000_000 +
    (estimatedTotal > 0 ? (estimated / estimatedTotal) * 4_000_000_000 : 0) +
    (Math.min(type.not_cleared_count ?? 0, 10) / 10) * 3_000_000_000 +
    (Math.min(type.max_duration_sec ?? 0, 2_592_000) / 2_592_000) *
      2_000_000_000
  );
}

function buildRecurrencePriorities(
  types: AlarmRecurrenceType[],
  estimatedTotal: number,
): RecurrencePriority[] {
  return [...types]
    .filter(
      (type) =>
        (type.estimated_report_total ?? 0) > 0 ||
        (type.not_cleared_count ?? 0) > 0,
    )
    .sort(
      (left, right) =>
        recurrencePriorityScore(right, estimatedTotal) -
        recurrencePriorityScore(left, estimatedTotal),
    )
    .slice(0, 4)
    .map((type, index) => {
      const share =
        estimatedTotal > 0 && type.estimated_report_total > 0
          ? (type.estimated_report_total / estimatedTotal) * 100
          : 0;
      const longUncleared =
        (type.not_cleared_count ?? 0) > 0 &&
        (type.max_duration_sec ?? 0) >= 86_400;
      const useDuration = index > 0 && longUncleared;
      return {
        type,
        rank: index,
        share,
        objectLabel: recurrenceObjectLabel(type),
        metricValue: useDuration
          ? formatDurationSec(type.max_duration_sec)
          : formatCount(type.estimated_report_total),
        metricLabel: useDuration ? "最长未恢复" : "估算上报次数",
      };
    });
}

function buildConcentration(
  types: AlarmRecurrenceType[],
  estimatedTotal: number,
): RecurrenceConcentration[] {
  const palette = ["#d32029", "#f5700f", "#2563eb", "#2563eb", "#2563eb", "#2563eb"];
  const max = Math.max(...types.map((type) => type.estimated_report_total ?? 0), 0);
  return types.slice(0, 6).map((type, index) => {
    const estimated = type.estimated_report_total ?? 0;
    return {
      type,
      share: estimatedTotal > 0 ? (estimated / estimatedTotal) * 100 : 0,
      width: max > 0 ? Math.max((estimated / max) * 100, 1.5) : 0,
      color: palette[index] ?? "#2563eb",
    };
  });
}

function recurrenceTags(type: AlarmRecurrenceType, notCleared: number) {
  const tags = [];
  if (notCleared > 0) tags.push({ label: `未清除 ${formatCount(notCleared)} 条`, tone: "fail" });
  if (type.flags?.repeat_reporting) tags.push({ label: "重复上报", tone: "fail" });
  if (type.flags?.rapid_recurrence) tags.push({ label: "快速复发", tone: "warn" });
  if (type.flags?.short_alarm) tags.push({ label: "短告警", tone: "warn" });
  if (!type.objects?.length) tags.push({ label: "对象缺失", tone: "warn" });
  return tags;
}

function isSecurityGroup(group: AlarmActiveGroup): boolean {
  return /certificate|insecure configuration/i.test(group.alarm_name);
}

function aggregateActiveCluster(
  key: string,
  title: string,
  description: string,
  groups: AlarmActiveGroup[],
): ActiveCluster {
  const objects = Array.from(new Set(groups.map((group) => group.object).filter(Boolean)));
  const severityRank = { CRITICAL: 3, HIGH: 2, MEDIUM: 1, LOW: 0, UNKNOWN: -1 } as Record<string, number>;
  return {
    key,
    title,
    description,
    priorityLabel: "",
    priorityOrder: 0,
    groups,
    groupCount: groups.length,
    objects,
    estimatedTotal: groups.reduce(
      (sum, group) => sum + (group.estimated_report_total ?? 0),
      0,
    ),
    maxDurationSec: Math.max(...groups.map((group) => group.duration_sec ?? 0), 0),
    severity: [...groups].sort(
      (left, right) =>
        (severityRank[right.severity] ?? -1) - (severityRank[left.severity] ?? -1),
    )[0]?.severity ?? "UNKNOWN",
  };
}

function activePriority(cluster: ActiveCluster): ActiveCluster {
  const isCritical = cluster.severity === "CRITICAL";
  if (
    cluster.estimatedTotal >= 1_000 ||
    (cluster.groupCount >= 3 && cluster.maxDurationSec >= 86_400)
  ) {
    return {
      ...cluster,
      priorityOrder: 0,
      priorityLabel: cluster.groupCount >= 3 ? "P0 · 集中爆发" : "P0 · 最大上报",
    };
  }
  if (isCritical) {
    return { ...cluster, priorityOrder: 1, priorityLabel: "P1 · 紧急" };
  }
  if (cluster.maxDurationSec >= 86_400) {
    return {
      ...cluster,
      priorityOrder: 2,
      priorityLabel:
        cluster.severity === "LOW" ? "P2 · 低级长挂" : "P2 · 长挂",
    };
  }
  return { ...cluster, priorityOrder: 3, priorityLabel: "P3 · 新发生" };
}

/** 相同问题语义聚合；证书 / 安全配置是一类处置动作，不拆成多行低优先级噪声。 */
function buildActiveClusters(groups: AlarmActiveGroup[]): ActiveCluster[] {
  const securityGroups = groups.filter(isSecurityGroup);
  const remaining = groups.filter((group) => !isSecurityGroup(group));
  const clusters: ActiveCluster[] = [];

  if (securityGroups.length) {
    const objectText = Array.from(
      new Set(securityGroups.map((group) => group.object).filter(Boolean)),
    ).join(" / ");
    clusters.push(
      aggregateActiveCluster(
        "security-configuration",
        "证书 / 安全配置未恢复",
        `No Client/Server Certificate 与 Insecure Configuration 集中在 ${objectText}，属于同一条修复链路。`,
        securityGroups,
      ),
    );
  }

  const nameGroups = new Map<string, AlarmActiveGroup[]>();
  for (const group of remaining) {
    const key = `${group.app_name}\0${group.alarm_name}`;
    nameGroups.set(key, [...(nameGroups.get(key) ?? []), group]);
  }

  for (const [key, sameName] of nameGroups) {
    const first = sameName[0];
    const primaryObject = sameName.find((group) => group.duration_sec === Math.max(...sameName.map((item) => item.duration_sec)))?.object ?? first.object;
    const title =
      sameName.length > 1
        ? `${first.alarm_name} · ${formatCount(sameName.length)} 组`
        : first.alarm_name;
    const description =
      sameName.length > 1
        ? `跨 ${formatCount(new Set(sameName.map((group) => group.object).filter(Boolean)).size)} 个对象未恢复。`
        : `对象 ${primaryObject || "未识别"} 在数据末刻仍未清除。`;
    clusters.push(aggregateActiveCluster(key, title, description, sameName));
  }

  return clusters
    .map(activePriority)
    .sort(
      (left, right) =>
        left.priorityOrder - right.priorityOrder ||
        right.estimatedTotal - left.estimatedTotal ||
        right.maxDurationSec - left.maxDurationSec,
    );
}

function activeTags(cluster: ActiveCluster) {
  const meta = ALARM_SEVERITY_META[cluster.severity] ?? ALARM_SEVERITY_META.UNKNOWN;
  return [
    { label: "未清除", tone: "fail" },
    { label: meta.label, tone: cluster.severity === "LOW" ? "neutral" : "fail" },
    { label: `${formatCount(cluster.groupCount)} 组`, tone: "neutral" },
    { label: `${formatCount(cluster.objects.length)} 个对象`, tone: "neutral" },
  ];
}

function ClusterMetrics({ cluster, maxDuration }: {
  cluster: ActiveCluster;
  maxDuration: number;
}) {
  const meta = ALARM_SEVERITY_META[cluster.severity] ?? ALARM_SEVERITY_META.UNKNOWN;
  return (
    <>
      <div className="alarm-cluster-metrics">
        <span>状态<strong className="alarm-cluster-strong fail">未清除</strong></span>
        <span>持续<strong>{formatDurationSec(cluster.maxDurationSec)}</strong></span>
        <span>估算上报<strong>{formatCount(cluster.estimatedTotal)}</strong></span>
        <span>严重级<strong style={{ color: meta.textColor }}>{meta.label}</strong></span>
      </div>
      <div className="alarm-cluster-track">
        <span
          style={{
            width: maxDuration > 0
              ? `${Math.max((cluster.maxDurationSec / maxDuration) * 100, 1)}%`
              : "0%",
            background: cluster.priorityOrder === 0
              ? "#d32029"
              : cluster.priorityOrder === 1
                ? "#f5700f"
                : "#2563eb",
          }}
        />
      </div>
    </>
  );
}

/**
 * 告警规则专用首屏：主结论、优先处置队列/问题簇、集中度或严重级分布。
 * 所有结论都由 metadata 派生；字段缺失时降级展示，不把缺失伪装成 0。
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
    const sortedByVolume = sortRecurrenceTypes(types.filter(
      (type) => (type.estimated_report_total ?? 0) > 0,
    ));
    const estimatedTotal = sortedByVolume.reduce(
      (sum, type) => sum + (type.estimated_report_total ?? 0),
      0,
    );
    const topType = sortedByVolume[0];
    const topObject = topType ? pickRecurrenceObject(topType) : undefined;
    const topShare =
      topType && estimatedTotal > 0
        ? (topType.estimated_report_total / estimatedTotal) * 100
        : 0;
    const priorities = buildRecurrencePriorities(types, estimatedTotal);
    const concentration = buildConcentration(sortedByVolume, estimatedTotal);
    const notCleared = alarmRecurrence.status_counts?.["Not Cleared"] ?? 0;
    const largestUncleared = [...types].sort(
      (left, right) =>
        (right.not_cleared_count ?? 0) - (left.not_cleared_count ?? 0) ||
        (right.estimated_report_total ?? 0) - (left.estimated_report_total ?? 0),
    )[0];
    const conclusion = topType
      ? `反复上报高度集中：${topType.alarm_name || topType.alarm_id || "未知告警"} 重复 ${formatCount(topType.estimated_report_total)} 次，占全部估算上报的 ${percent(topShare)}%。`
      : fallbackConclusion;
    const subtitle = topType
      ? `对象 ${topObject?.object || "未识别"} 已持续 ${formatDurationSec(topType.max_duration_sec)}${topObject?.not_cleared_count ? "且至今未清除" : ""}；${formatCount(totals.alarm_types ?? types.length)} 类告警中有 ${formatCount(totals.repeat_reporting_types ?? 0)} 类反复上报、${formatCount(totals.rapid_recurrence_types ?? 0)} 类快速复发。`
      : fallbackConclusion;
    const window = alarmRecurrence.window;
    const windowExcluded =
      totals.window_excluded_records ?? window?.excluded_records ?? 0;
    const kpis: OverviewKpi[] = [
      {
        label: "最大问题源 · 估算上报",
        value: formatCount(topType?.estimated_report_total ?? 0),
        tone: "fail",
        hint: topType
          ? `单对象连续 ${formatDurationSec(topType.max_duration_sec)}，占全部估算上报 ${percent(topShare)}%`
          : undefined,
      },
      {
        label: "反复上报类型",
        value: `${formatCount(totals.repeat_reporting_types ?? 0)} / ${formatCount(totals.alarm_types ?? types.length)} 类`,
        tone: "fail",
        hint: `风险覆盖率 ${percent(((totals.repeat_reporting_types ?? 0) / Math.max(totals.alarm_types ?? types.length, 1)) * 100)}%`,
      },
      {
        label: "数据末刻未清除",
        value: formatCount(notCleared),
        tone: "fail",
        hint: largestUncleared?.not_cleared_count
          ? `其中 ${formatCount(largestUncleared.not_cleared_count)} 条来自 ${largestUncleared.alarm_name}`
          : undefined,
      },
      {
        label: "有效生命周期",
        value: formatCount(totals.valid_records ?? 0),
        hint: "条",
      },
    ];

    return (
      <div className={`alarm-overview${topType ? " is-alert" : ""}`} data-testid="alarm-rule-overview">
        <div className="alarm-overview-badges">
          <span className="alarm-overview-pill is-danger">反复上报风险</span>
          {window ? (
            <span className="alarm-overview-pill">
              统计窗口 近 {formatCount(window.lookback_days ?? alarmRecurrence.parameters?.lookback_days)} 天 · 以数据末刻为基
            </span>
          ) : null}
          <span className="alarm-overview-pill">
            截止 {formatMoment(alarmRecurrence.coverage?.end_at)}
          </span>
        </div>
        <Typography.Title level={2} className="alarm-overview-title">
          {conclusion}
        </Typography.Title>
        <Typography.Text className="alarm-overview-subtitle">{subtitle}</Typography.Text>
        <KpiGrid items={kpis} />

        <div className="alarm-overview-main">
          <section className="alarm-overview-card" data-testid="alarm-recurrence-priority">
            <div className="alarm-overview-card-head">
              <Typography.Text strong>优先处置队列</Typography.Text>
              <Typography.Text type="secondary">按未清除 × 持续时间 × 估算上报排序</Typography.Text>
            </div>
            <div className="alarm-priority-stack">
              {priorities.map((priority) => {
                const tags = recurrenceTags(priority.type, priority.type.not_cleared_count ?? 0);
                return (
                  <article
                    key={priority.type.type_key}
                    className="alarm-priority"
                    data-rank={priority.rank}
                  >
                    <span className="alarm-priority-rank">P{priority.rank}</span>
                    <div>
                      <h3>
                        {priority.type.alarm_name || "未知告警"} · {priority.objectLabel}
                      </h3>
                      <p>
                        原始重复 {formatCount(priority.type.raw_repeat_times_total)} 次 / 估算上报{" "}
                        <strong>{formatCount(priority.type.estimated_report_total)}</strong> 次；最长持续{" "}
                        <strong>{formatDurationSec(priority.type.max_duration_sec)}</strong>
                        {priority.type.not_cleared_count ? `；未清除 ${formatCount(priority.type.not_cleared_count)} 条` : ""}。
                      </p>
                      <div className="alarm-priority-tags">
                        {tags.map((tag) => (
                          <span key={tag.label} data-tone={tag.tone}>{tag.label}</span>
                        ))}
                      </div>
                    </div>
                    <div className="alarm-priority-metric">
                      <strong>{priority.metricValue}</strong>
                      <span>{priority.metricLabel}</span>
                    </div>
                  </article>
                );
              })}
            </div>
          </section>

          <aside className="alarm-overview-card" data-testid="alarm-recurrence-concentration">
            <div className="alarm-overview-card-head">
              <Typography.Text strong>上报量集中度</Typography.Text>
              <Typography.Text type="secondary">
                Top {formatCount(concentration.length)} / {formatCount(totals.alarm_types ?? types.length)} 类
              </Typography.Text>
            </div>
            <div className="alarm-bar-stack">
              {concentration.map((item) => (
                <div key={item.type.type_key} className="alarm-bar">
                  <div className="alarm-bar-head">
                    <span>{item.type.alarm_name || "未知告警"}</span>
                    <span>
                      {formatCount(item.type.estimated_report_total)}
                      {item.share >= 0.1 ? ` · ${percent(item.share)}%` : ""}
                    </span>
                  </div>
                  <div className="alarm-bar-track">
                    <span style={{ width: `${item.width}%`, background: item.color }} />
                  </div>
                </div>
              ))}
            </div>
            {topShare >= 50 ? (
              <div className="alarm-overview-note">
                Top 1 已经吸收 {percent(topShare)}% 上报量。不先处理{" "}
                {topType?.alarm_name}，其余治理对总噪声影响很小。
              </div>
            ) : null}
          </aside>
        </div>

        <MetaGrid>
          {window ? (
            <MetaItem label="窗口外">
              {formatCount(windowExcluded)} 条；估算总数仅用于排序
            </MetaItem>
          ) : null}
          <MetaItem label="状态">
            <Distribution entries={statusEntries(alarmRecurrence.status_counts)} />
          </MetaItem>
          <MetaItem label="严重级">
            <Distribution entries={severityEntries(alarmRecurrence.severity_counts)} />
          </MetaItem>
          <MetaItem label="未清除判据">Whether Cleared = Not Cleared</MetaItem>
          <MetaItem label="口径">
            原始 Repeat Times 与估算上报是两个独立口径，不做精确事件总数
          </MetaItem>
        </MetaGrid>
      </div>
    );
  }

  if (alarmActive) {
    const totals = alarmActive.totals ?? {};
    const groups = alarmActive.groups ?? [];
    const sortedGroups = [...groups].sort((left, right) => right.duration_sec - left.duration_sec);
    const worstGroup = sortedGroups[0];
    const severity = severityEntries(alarmActive.active_severity_counts);
    const clusters = buildActiveClusters(groups);
    const maxClusterDuration = Math.max(...clusters.map((cluster) => cluster.maxDurationSec), 0);
    const estimatedTotal =
      alarmActive.active_summary?.estimated_report_total ??
      groups.reduce((sum, group) => sum + (group.estimated_report_total ?? 0), 0);
    const topEstimated = [...groups].sort(
      (left, right) => right.estimated_report_total - left.estimated_report_total,
    )[0];
    const securityCluster = clusters.find((cluster) => cluster.key === "security-configuration");
    const severitySentence = severity
      .map((entry) => `${entry.label} ${formatCount(entry.count)}`)
      .join("、");
    const conclusion = worstGroup
      ? `仍有 ${formatCount(totals.active_records ?? groups.length)} 条告警未清除（${formatCount(totals.active_groups ?? groups.length)} 组）；最久一条已持续 ${formatDurationSec(worstGroup.duration_sec)}，估算上报 ${formatCount(topEstimated?.estimated_report_total ?? 0)} 次。`
      : totals.active_records
        ? `数据末刻仍有 ${formatCount(totals.active_records)} 条活动告警，但分组明细缺失或已截断。`
        : "数据末刻未发现活动告警。";
    const subtitle = [
      severitySentence,
      securityCluster
        ? `证书/安全配置问题跨 ${formatCount(securityCluster.objects.length)} 个对象集中爆发`
        : "",
    ].filter(Boolean).join("；");
    const kpis: OverviewKpi[] = [
      {
        label: "未清除告警",
        value: formatCount(totals.active_records ?? groups.length),
        tone: "fail",
        hint: `${formatCount(totals.active_groups ?? groups.length)} 个分组 · ${formatCount(new Set(groups.map((group) => group.alarm_name)).size)} 类问题`,
      },
      {
        label: "紧急 / 严重",
        value: `${formatCount(alarmActive.active_severity_counts?.CRITICAL ?? 0)} + ${formatCount(alarmActive.active_severity_counts?.HIGH ?? 0)}`,
        tone: "fail",
        hint: `紧急：${sortedGroups.find((group) => group.severity === "CRITICAL")?.alarm_name ?? "无"}`,
      },
      {
        label: "最长持续",
        value: formatDurationSec(worstGroup?.duration_sec),
        tone: "fail",
        hint: worstGroup
          ? `${worstGroup.alarm_name} · ${worstGroup.object || "对象未识别"}`
          : undefined,
      },
      {
        label: "未清除累计上报",
        value: formatCount(estimatedTotal),
        tone: "fail",
        hint: `估算口径${topEstimated && estimatedTotal > 0 ? `，${topEstimated.alarm_name} 占 ${percent((topEstimated.estimated_report_total / estimatedTotal) * 100)}%` : ""}`,
      },
    ];

    return (
      <div className={`alarm-overview${groups.length ? " is-alert" : ""}`} data-testid="alarm-rule-overview">
        <div className="alarm-overview-badges">
          <span className="alarm-overview-pill is-danger">数据末刻仍未恢复</span>
          <span className="alarm-overview-pill">
            观察末刻 {formatMoment(alarmActive.coverage?.end_at)}
          </span>
          <span className="alarm-overview-pill">不受统计窗口约束</span>
        </div>
        <Typography.Title level={2} className="alarm-overview-title">
          {conclusion}
        </Typography.Title>
        {subtitle ? (
          <Typography.Text className="alarm-overview-subtitle">{subtitle}</Typography.Text>
        ) : null}
        <KpiGrid items={kpis} />

        <div className="alarm-overview-main">
          <section className="alarm-overview-card" data-testid="alarm-active-clusters">
            <div className="alarm-overview-card-head">
              <Typography.Text strong>当前未恢复问题簇</Typography.Text>
              <Typography.Text type="secondary">按持续时间 × 影响对象数排序</Typography.Text>
            </div>
            <div className="alarm-cluster-stack">
              {clusters.map((cluster) => (
                <article key={cluster.key} className="alarm-cluster" data-priority={cluster.priorityOrder}>
                  <div className="alarm-cluster-head">
                    <h3>{cluster.title}</h3>
                    <span className="alarm-cluster-badge">{cluster.priorityLabel}</span>
                  </div>
                  <p>{cluster.description}</p>
                  <ClusterMetrics cluster={cluster} maxDuration={maxClusterDuration} />
                  <div className="alarm-priority-tags">
                    {activeTags(cluster).map((tag) => (
                      <span key={tag.label} data-tone={tag.tone}>{tag.label}</span>
                    ))}
                  </div>
                </article>
              ))}
            </div>
          </section>

          <aside className="alarm-overview-side">
            <section className="alarm-overview-card" data-testid="alarm-active-severity">
              <div className="alarm-overview-card-head">
                <Typography.Text strong>未清除严重级</Typography.Text>
                <Typography.Text type="secondary">
                  {formatCount(totals.active_records ?? groups.length)} 条
                </Typography.Text>
              </div>
              <div className="alarm-bar-stack">
                {severity.map((entry) => (
                  <div key={entry.key} className="alarm-bar">
                    <div className="alarm-bar-head">
                      <span>{entry.label} {entry.key}</span>
                      <span>{formatCount(entry.count)}</span>
                    </div>
                    <div className="alarm-bar-track">
                      <span
                        style={{
                          width: `${Math.max((entry.count / Math.max(totals.active_records ?? groups.length, 1)) * 100, 2)}%`,
                          background: entry.color,
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </section>
            <section className="alarm-overview-card alarm-overview-criteria">
              <Typography.Text strong>判定口径</Typography.Text>
              <ul>
                <li>
                  <Typography.Text code>Whether Cleared = Not Cleared</Typography.Text>{" "}
                  是唯一判据，不做恢复推断。
                </li>
                <li>
                  观察末刻取告警数据末刻 {formatMoment(alarmActive.coverage?.end_at)}，
                  不是任务执行时刻。
                </li>
                <li>本规则不使用近 90 天窗口；所有未清除状态都在数据末刻判定。</li>
              </ul>
            </section>
          </aside>
        </div>

        <MetaGrid>
          <MetaItem label="告警覆盖">
            {formatMoment(alarmActive.coverage?.start_at)} ~ {formatMoment(alarmActive.coverage?.end_at)}
          </MetaItem>
          <MetaItem label="活动严重级">
            <Distribution entries={severity} />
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
