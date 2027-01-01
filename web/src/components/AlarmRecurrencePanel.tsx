import type { ReactNode } from "react";
import { Alert, Descriptions, Empty, Space, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import dayjs from "dayjs";

import { Table } from "./ResizableTable";
import { AlarmDistribution, type AlarmDistributionEntry } from "./AlarmDistribution";
import {
  ALARM_SEVERITY_META,
  ALARM_SEVERITY_ORDER,
  ALARM_STATUS_META,
  ALARM_STATUS_ORDER,
  formatCount,
  formatDurationSec,
} from "../utils/alarmDisplay";

interface CountMap {
  [key: string]: number;
}

export interface AlarmRecurrenceFlags {
  multi_lifecycle: boolean;
  repeat_reporting: boolean;
  short_alarm: boolean;
  rapid_recurrence: boolean;
  reset_cleared: boolean;
}

export interface AlarmRecurrenceObject {
  object: string;
  lifecycle_count: number;
  not_cleared_count: number;
  raw_repeat_times_total: number;
  max_single_repeat_times: number;
  estimated_report_total: number;
  repeat_totals_complete: boolean;
  first_raised_at: string | null;
  last_raised_at: string | null;
  max_duration_sec: number | null;
  min_adjacent_gap_sec: number | null;
  status_counts: CountMap;
  severity_counts: CountMap;
  flags: AlarmRecurrenceFlags;
}

export interface AlarmRecurrenceType extends AlarmRecurrenceObject {
  type_key: string;
  app_name: string;
  alarm_id: string;
  alarm_name: string;
  object_count?: number;
  objects?: AlarmRecurrenceObject[];
  objects_truncated?: boolean;
  source_refs: Array<{ source_file: string; line_no: number }>;
}

export interface AlarmRecurrenceMetadata {
  schema_version?: number;
  parameters?: {
    short_alarm_sec?: number;
    rapid_recurrence_window_sec?: number;
    rapid_recurrence_min_count?: number;
    lookback_days?: number;
    parameter_source?: string;
  };
  /** 统计窗口：以数据末刻为基准回看，仅约束本规则。 */
  window?: {
    lookback_days?: number;
    basis?: string;
    start_at?: string | null;
    end_at?: string | null;
    included_records?: number;
    excluded_records?: number;
  };
  coverage?: {
    start_at?: string | null;
    end_at?: string | null;
    span_sec?: number;
    end_basis?: string;
    timezone_policy?: string;
    observation_note?: string;
  };
  totals?: {
    source_files?: number;
    failed_files?: number;
    raw_rows?: number;
    valid_records?: number;
    window_excluded_records?: number;
    excluded_records?: number;
    duplicate_records?: number;
    alarm_types?: number;
    multi_lifecycle_types?: number;
    repeat_reporting_types?: number;
    short_alarm_types?: number;
    rapid_recurrence_types?: number;
    reset_cleared_records?: number;
    repeat_positive_records?: number;
    repeat_totals_complete?: boolean;
    estimated_report_totals_complete?: boolean;
    types_truncated?: boolean;
    details_truncated?: boolean;
    findings_truncated?: boolean;
  };
  status_counts?: CountMap;
  severity_counts?: CountMap;
  types?: AlarmRecurrenceType[];
  notes?: string[];
}

export interface AlarmRecurrenceMetric {
  key: string;
  value: unknown;
}

const FLAG_META: Array<{ key: keyof AlarmRecurrenceFlags; label: string; tone: "fail" | "warn" | "neutral" }> = [
  { key: "repeat_reporting", label: "重复上报", tone: "fail" },
  { key: "rapid_recurrence", label: "快速复发", tone: "fail" },
  { key: "short_alarm", label: "短告警", tone: "warn" },
  { key: "reset_cleared", label: "Reset Cleared", tone: "warn" },
  { key: "multi_lifecycle", label: "多次发生", tone: "neutral" },
];

function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = dayjs(value);
  return parsed.isValid() ? parsed.format("YYYY-MM-DD HH:mm:ss") : value;
}

function metricNumber(metrics: AlarmRecurrenceMetric[] | undefined, key: string, fallback: number): number {
  const value = metrics?.find((metric) => metric.key === key)?.value;
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function distributionEntries(
  keys: readonly string[],
  meta: Record<string, { label: string; color: string; textColor: string }>,
  counts: CountMap | undefined,
): AlarmDistributionEntry[] {
  return keys.map((key) => ({
    key,
    label: meta[key]?.label ?? key,
    color: meta[key]?.color ?? "#8c8c8c",
    textColor: meta[key]?.textColor ?? "#595959",
    count: counts?.[key] ?? 0,
  }));
}

/** 证据标记：轻量文字标签，仅风险标记着色，不再堆叠彩色 Tag。 */
function FlagTags({ flags }: { flags: Partial<AlarmRecurrenceFlags> | undefined }) {
  const active = FLAG_META.filter((flag) => flags?.[flag.key]);
  if (!active.length) return <Typography.Text type="secondary">无</Typography.Text>;
  return (
    <span className="alarm-flags">
      {active.map((flag) => (
        <span key={flag.key} className="alarm-flag" data-tone={flag.tone}>
          {flag.label}
        </span>
      ))}
    </span>
  );
}

function DurationRangeCell({
  maxDuration,
  minGap,
  maxLabel,
  minLabel,
}: {
  maxDuration: number | null;
  minGap: number | null;
  maxLabel: string;
  minLabel: string;
}) {
  return (
    <Space direction="vertical" size={0}>
      <Typography.Text style={{ fontSize: 12 }}>
        {maxLabel} {formatDurationSec(maxDuration)}
      </Typography.Text>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {minLabel} {formatDurationSec(minGap)}
      </Typography.Text>
    </Space>
  );
}

function SourceRefCell({ type }: { type: AlarmRecurrenceType }) {
  const first = type.source_refs?.[0];
  if (!first) return "—";
  return (
    <Space direction="vertical" size={0}>
      <Typography.Text code style={{ fontSize: 12 }}>
        {first.source_file}:{first.line_no}
      </Typography.Text>
      {(type.source_refs?.length ?? 0) > 1 && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          等 {type.source_refs.length} 处
        </Typography.Text>
      )}
    </Space>
  );
}

function RepeatCell({
  type,
  maxLabel,
}: {
  type: Pick<
    AlarmRecurrenceType,
    "raw_repeat_times_total" | "estimated_report_total" | "max_single_repeat_times" | "repeat_totals_complete"
  >;
  maxLabel: string;
}) {
  return (
    <Space direction="vertical" size={0}>
      <span className="alarm-repeat-line">
        <span>
          原始重复 <Typography.Text strong>{formatCount(type.raw_repeat_times_total)} 次</Typography.Text>
        </span>
        <Typography.Text type="secondary">估算上报 {formatCount(type.estimated_report_total)} 次</Typography.Text>
      </span>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {maxLabel} {formatCount(type.max_single_repeat_times)} 次
      </Typography.Text>
      {!type.repeat_totals_complete && (
        <Typography.Text type="warning" style={{ fontSize: 12 }}>
          汇总不完整
        </Typography.Text>
      )}
    </Space>
  );
}

const TYPE_COLUMNS: ColumnsType<AlarmRecurrenceType> = [
  {
    title: "告警类型",
    key: "type",
    width: 250,
    render: (_value, type) => (
      <Space direction="vertical" size={0}>
        <Typography.Text strong>{type.alarm_name || "未知告警"}</Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {type.app_name} / {type.alarm_id} · {formatCount(type.object_count ?? type.objects?.length ?? 0)} 个对象
        </Typography.Text>
      </Space>
    ),
  },
  {
    title: "标记",
    key: "flags",
    width: 180,
    render: (_value, type) => <FlagTags flags={type.flags} />,
  },
  {
    title: "生命周期",
    key: "lifecycle",
    width: 96,
    render: (_value, type) => (
      <Space direction="vertical" size={0}>
        <Typography.Text>{formatCount(type.lifecycle_count)} 条</Typography.Text>
        {type.not_cleared_count > 0 && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            未清除 {formatCount(type.not_cleared_count)}
          </Typography.Text>
        )}
      </Space>
    ),
  },
  {
    title: "原始重复 / 估算上报",
    key: "repeat",
    width: 190,
    render: (_value, type) => <RepeatCell type={type} maxLabel="最大单条重复" />,
  },
  {
    title: "最长持续 / 最短间隔",
    key: "duration",
    width: 160,
    render: (_value, type) => (
      <DurationRangeCell
        maxDuration={type.max_duration_sec}
        minGap={type.min_adjacent_gap_sec}
        maxLabel="最长"
        minLabel="间隔"
      />
    ),
  },
  {
    title: "首次 / 最近上报",
    key: "timestamps",
    width: 170,
    render: (_value, type) => (
      <Space direction="vertical" size={0}>
        <Typography.Text style={{ fontSize: 12 }}>{formatTime(type.first_raised_at)}</Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          最近 {formatTime(type.last_raised_at)}
        </Typography.Text>
      </Space>
    ),
  },
  {
    title: "来源",
    key: "source",
    width: 240,
    render: (_value, type) => <SourceRefCell type={type} />,
  },
];

const OBJECT_COLUMNS: ColumnsType<AlarmRecurrenceObject> = [
  {
    title: "对象",
    key: "object",
    dataIndex: "object",
    width: 150,
    ellipsis: true,
    render: (value: string) => <Typography.Text>{value || "对象未知"}</Typography.Text>,
  },
  {
    title: "生命周期",
    key: "lifecycle",
    width: 80,
    render: (_value, object) => `${formatCount(object.lifecycle_count)} 条`,
  },
  {
    title: "原始重复 / 估算上报",
    key: "repeat",
    width: 170,
    render: (_value, object) => <RepeatCell type={object} maxLabel="最大单条重复" />,
  },
  {
    title: "最长持续 / 最短间隔",
    key: "duration",
    width: 150,
    render: (_value, object) => (
      <DurationRangeCell
        maxDuration={object.max_duration_sec}
        minGap={object.min_adjacent_gap_sec}
        maxLabel="最长"
        minLabel="间隔"
      />
    ),
  },
  {
    title: "标记",
    key: "flags",
    width: 150,
    render: (_value, object) => <FlagTags flags={object.flags} />,
  },
  {
    title: "状态 / 严重级",
    key: "distribution",
    width: 240,
    render: (_value, object) => (
      <Space direction="vertical" size={2}>
        <AlarmDistribution entries={distributionEntries(ALARM_STATUS_ORDER, ALARM_STATUS_META, object.status_counts)} />
        <AlarmDistribution
          entries={distributionEntries(ALARM_SEVERITY_ORDER, ALARM_SEVERITY_META, object.severity_counts)}
        />
      </Space>
    ),
  },
  {
    title: "首次 / 最近上报",
    key: "timestamps",
    width: 170,
    render: (_value, object) => (
      <Space direction="vertical" size={0}>
        <Typography.Text style={{ fontSize: 12 }}>{formatTime(object.first_raised_at)}</Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          最近 {formatTime(object.last_raised_at)}
        </Typography.Text>
      </Space>
    ),
  },
];

const DETAIL_COLUMN_KEYS = new Set(["timestamps", "source"]);

/** 关键指标条：label 次要色 + value 主色，仅风险数值着色。 */
function SummaryItem({ label, children, tone }: { label: string; children: ReactNode; tone?: "fail" | "warn" }) {
  return (
    <span className="alarm-summary-item">
      <span className="alarm-summary-label">{label} </span>
      <span className="alarm-summary-value" data-tone={tone}>
        {children}
      </span>
    </span>
  );
}

export function AlarmRecurrencePanel({
  metadata,
  metrics,
  showAllColumns = false,
}: {
  metadata: AlarmRecurrenceMetadata;
  metrics?: AlarmRecurrenceMetric[];
  showAllColumns?: boolean;
}) {
  const totals = metadata.totals ?? {};
  const types = metadata.types ?? [];
  const fallbackRaw = types.reduce((sum, type) => sum + (type.raw_repeat_times_total ?? 0), 0);
  const fallbackEstimated = types.reduce((sum, type) => sum + (type.estimated_report_total ?? 0), 0);
  const rawTotal = metricNumber(metrics, "raw_repeat_times_total", fallbackRaw);
  const estimatedTotal = metricNumber(metrics, "estimated_reports_total", fallbackEstimated);
  const validLifecycles = metricNumber(metrics, "valid_lifecycles", totals.valid_records ?? 0);
  const alarmTypes = metricNumber(metrics, "alarm_types", totals.alarm_types ?? types.length);
  const parameters = metadata.parameters ?? {};
  const observationNote =
    metadata.coverage?.observation_note ?? "覆盖末刻是告警数据末刻，不是任务执行时刻或真实恢复时刻";
  const window = metadata.window;
  const windowExcluded = totals.window_excluded_records ?? window?.excluded_records ?? 0;
  const windowLine = window
    ? `统计窗口：近 ${window.lookback_days ?? parameters.lookback_days ?? "—"} 天（${formatTime(window.start_at)} ~ ${formatTime(
        window.end_at ?? metadata.coverage?.end_at,
      )}，以数据末刻为基准）；窗口外 ${formatCount(windowExcluded)} 条不参与统计。`
    : null;

  const expandedRowRender = (type: AlarmRecurrenceType) => (
    <div data-testid="alarm-recurrence-objects">
      <Typography.Text type="secondary" className="alarm-section-hint">
        对象明细（{formatCount(type.object_count ?? type.objects?.length ?? 0)} 个）
      </Typography.Text>
      {type.objects?.length ? (
        <Table
          rowKey={(object) => `${type.type_key}:${object.object}`}
          size="small"
          columns={
            showAllColumns
              ? OBJECT_COLUMNS
              : OBJECT_COLUMNS.filter((column) => !DETAIL_COLUMN_KEYS.has(String(column.key)))
          }
          dataSource={type.objects}
          pagination={false}
          scroll={{ x: showAllColumns ? 1110 : 940 }}
        />
      ) : (
        <Empty description="无对象明细" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      )}
      {type.objects_truncated && (
        <Alert
          type="warning"
          showIcon
          className="alarm-alert"
          message={`对象明细仅展示前 100 条，共 ${type.object_count ?? type.objects?.length ?? 0} 个对象`}
        />
      )}
    </div>
  );

  return (
    <div>
      <div className="alarm-summary-strip" data-testid="alarm-recurrence-summary">
        <SummaryItem label="有效生命周期">{formatCount(validLifecycles)}</SummaryItem>
        <SummaryItem label="告警类型">{formatCount(alarmTypes)}</SummaryItem>
        <SummaryItem label="原始 Repeat Times" tone="fail">
          {formatCount(rawTotal)} 次
        </SummaryItem>
        <SummaryItem label="估算上报" tone="warn">
          {formatCount(estimatedTotal)} 次
        </SummaryItem>
        <SummaryItem label="重复上报类型">{formatCount(totals.repeat_reporting_types ?? 0)}</SummaryItem>
        <SummaryItem label="快速复发类型">{formatCount(totals.rapid_recurrence_types ?? 0)}</SummaryItem>
        <SummaryItem label="Reset Cleared">{formatCount(totals.reset_cleared_records ?? 0)}</SummaryItem>

        {windowLine && (
          <Typography.Paragraph type="secondary" className="alarm-summary-note" data-testid="alarm-recurrence-window">
            {windowLine}
          </Typography.Paragraph>
        )}
        <Typography.Paragraph type="secondary" className="alarm-summary-note">
          双计数口径：原始 Repeat Times 为 Σ Repeat Times；估算上报为 Σ(1 + Repeat Times)，不是精确事件总数。
          观察末刻：{formatTime(metadata.coverage?.end_at)}；{observationNote}。
        </Typography.Paragraph>
      </div>

      <Descriptions
        size="small"
        column={{ xs: 1, sm: 2, lg: 4 }}
        className="alarm-meta"
        items={[
          {
            key: "coverage",
            label: "告警覆盖区间",
            children: `${formatTime(metadata.coverage?.start_at)} ~ ${formatTime(metadata.coverage?.end_at)}`,
          },
          {
            key: "records",
            label: "有效记录",
            children: `${formatCount(totals.valid_records ?? 0)} / ${formatCount(totals.raw_rows ?? 0)}`,
          },
          {
            key: "quality",
            label: "质量计数",
            children: `排除 ${formatCount(totals.excluded_records ?? 0)}；去重 ${formatCount(
              totals.duplicate_records ?? 0,
            )}；失败文件 ${formatCount(totals.failed_files ?? 0)}`,
          },
          {
            key: "parameters",
            label: "风险阈值",
            children: `短告警 ≤ ${parameters.short_alarm_sec ?? "—"}s；${parameters.rapid_recurrence_window_sec ?? "—"}s 内 ≥ ${
              parameters.rapid_recurrence_min_count ?? "—"
            } 次`,
          },
        ]}
      />

      <div className="alarm-distribution-row">
        <span className="alarm-distribution-group">
          <span className="alarm-summary-label">状态分布</span>
          <AlarmDistribution
            entries={distributionEntries(ALARM_STATUS_ORDER, ALARM_STATUS_META, metadata.status_counts)}
          />
        </span>
        <span className="alarm-distribution-group">
          <span className="alarm-summary-label">严重级分布</span>
          <AlarmDistribution
            entries={distributionEntries(ALARM_SEVERITY_ORDER, ALARM_SEVERITY_META, metadata.severity_counts)}
          />
        </span>
      </div>

      {(totals.types_truncated || totals.details_truncated || totals.findings_truncated) && (
        <Alert
          data-testid="alarm-recurrence-truncated"
          type="warning"
          showIcon
          className="alarm-alert"
          message="告警反复明细已截断"
          description="类型或对象明细仅展示前 100 条；汇总与指标仍基于全部有效数据。发现最多生成 100 条。"
        />
      )}

      <section data-testid="alarm-recurrence-types">
        <Typography.Text strong>告警类型聚合</Typography.Text>
        <Typography.Text type="secondary" className="alarm-section-hint">
          展开类型查看对象明细
        </Typography.Text>
        {types.length ? (
          <Table
            rowKey="type_key"
            size="small"
            columns={
              showAllColumns
                ? TYPE_COLUMNS
                : TYPE_COLUMNS.filter((column) => !DETAIL_COLUMN_KEYS.has(String(column.key)))
            }
            dataSource={types}
            pagination={types.length > 20 ? { pageSize: 20, showSizeChanger: false } : false}
            scroll={{ x: showAllColumns ? 1310 : 900 }}
            className="alarm-table"
            expandable={{
              expandedRowRender,
              expandRowByClick: false,
              expandIcon: ({ expanded, onExpand, record }) => (
                <button
                  type="button"
                  aria-label={expanded ? "收起行" : "展开行"}
                  className="alarm-expand-button"
                  onClick={(event) => onExpand(record, event)}
                >
                  {expanded ? "收起" : "展开"}
                </button>
              ),
            }}
          />
        ) : (
          <Empty description="无告警类型汇总" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </section>

      {(metadata.notes ?? []).map((note) => (
        <Typography.Paragraph key={note} type="secondary" className="alarm-note">
          {note}
        </Typography.Paragraph>
      ))}
    </div>
  );
}
