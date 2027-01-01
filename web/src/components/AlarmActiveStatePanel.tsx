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
  durationTitle,
  formatCount,
  formatDurationSec,
} from "../utils/alarmDisplay";

export interface AlarmActiveSourceRef {
  source_file: string;
  line_no: number;
}

export interface AlarmActiveGroup {
  group_key: string;
  app_name: string;
  alarm_id: string;
  alarm_name: string;
  object: string;
  severity: string;
  first_raised_at: string | null;
  last_raised_at: string | null;
  duration_sec: number;
  lifecycle_count: number;
  raw_repeat_times_total: number;
  max_single_repeat_times: number;
  estimated_report_total: number;
  repeat_totals_complete: boolean;
  source_refs: AlarmActiveSourceRef[];
}

export interface AlarmActiveRecord {
  app_name: string;
  alarm_id: string;
  alarm_name: string;
  object: string;
  severity: string;
  state: string;
  raised_at: string | null;
  cleared_at: string | null;
  duration_sec: number;
  repeat_times: number | null;
  estimated_report_count: number | null;
  source_file: string;
  line_no: number;
}

export interface AlarmActiveMetadata {
  schema_version?: number;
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
    excluded_records?: number;
    duplicate_records?: number;
    active_records?: number;
    active_groups?: number;
    repeat_totals_complete?: boolean;
    estimated_report_totals_complete?: boolean;
    details_truncated?: boolean;
    findings_truncated?: boolean;
  };
  status_counts?: Record<string, number>;
  active_severity_counts?: Record<string, number>;
  active_summary?: {
    highest_severity?: string;
    raw_repeat_times_total?: number;
    max_single_repeat_times?: number;
    estimated_report_total?: number;
    estimated_total_is_estimate?: boolean;
  };
  groups?: AlarmActiveGroup[];
  records?: AlarmActiveRecord[];
  notes?: string[];
}

/** 分组键 = App Name + Alarm ID + 对象，与规则侧分组口径一致。 */
function groupRecords(group: AlarmActiveGroup, records: AlarmActiveRecord[]): AlarmActiveRecord[] {
  return records.filter(
    (record) =>
      record.app_name === group.app_name && record.alarm_id === group.alarm_id && record.object === group.object,
  );
}

function SeverityDot({ severity }: { severity: string }) {
  const meta = ALARM_SEVERITY_META[severity] ?? ALARM_SEVERITY_META.UNKNOWN;
  return (
    <span className="alarm-severity" style={{ color: meta.textColor }}>
      <span aria-hidden className="alarm-count-dot" style={{ background: meta.color }} />
      {meta.label}
    </span>
  );
}

function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = dayjs(value);
  return parsed.isValid() ? parsed.format("YYYY-MM-DD HH:mm:ss") : value;
}

function DurationCell({ value }: { value: number }) {
  return (
    <Typography.Text title={durationTitle(value)} style={{ fontVariantNumeric: "tabular-nums" }}>
      {formatDurationSec(value)}
    </Typography.Text>
  );
}

function SourceLocation({ sourceFile, lineNo }: { sourceFile: string; lineNo: number }) {
  return (
    <Typography.Text code style={{ fontSize: 12 }}>
      {sourceFile}:{lineNo}
    </Typography.Text>
  );
}

/** 原始重复 / 估算上报：两个独立口径上下排列，单条最大重复作次要信息。 */
function RepeatCell({
  rawTotal,
  estimatedTotal,
  maxSingle,
  complete,
  incompleteText,
}: {
  rawTotal: number;
  estimatedTotal: number;
  maxSingle: number;
  complete: boolean;
  incompleteText: string;
}) {
  return (
    <Space direction="vertical" size={0}>
      <span className="alarm-repeat-line">
        <span>
          原始重复 <Typography.Text strong>{formatCount(rawTotal)} 次</Typography.Text>
        </span>
        <Typography.Text type="secondary">估算上报 {formatCount(estimatedTotal)} 次</Typography.Text>
      </span>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        单条最大 {formatCount(maxSingle)} 次
      </Typography.Text>
      {!complete && (
        <Typography.Text type="warning" style={{ fontSize: 12 }}>
          {incompleteText}
        </Typography.Text>
      )}
    </Space>
  );
}

const GROUP_COLUMNS: ColumnsType<AlarmActiveGroup> = [
  {
    title: "告警分组",
    key: "alarm",
    width: 260,
    render: (_value, group) => (
      <Space direction="vertical" size={0}>
        <Typography.Text strong>{group.alarm_name || "未知告警"}</Typography.Text>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {group.app_name} / {group.alarm_id}
        </Typography.Text>
      </Space>
    ),
  },
  {
    title: "严重级",
    key: "severity",
    dataIndex: "severity",
    width: 84,
    render: (severity: string) => <SeverityDot severity={severity} />,
  },
  {
    title: "对象",
    key: "object",
    dataIndex: "object",
    width: 170,
    ellipsis: true,
    render: (object: string) => (object ? <Typography.Text>{object}</Typography.Text> : "对象未知"),
  },
  {
    title: "持续时长",
    key: "duration_sec",
    dataIndex: "duration_sec",
    width: 110,
    render: (value: number) => <DurationCell value={value} />,
  },
  {
    title: "生命周期",
    key: "lifecycle_count",
    dataIndex: "lifecycle_count",
    width: 88,
    render: (value: number) => `${formatCount(value)} 条`,
  },
  {
    title: "原始重复 / 估算上报",
    key: "repeat",
    width: 190,
    render: (_value, group) => (
      <RepeatCell
        rawTotal={group.raw_repeat_times_total}
        estimatedTotal={group.estimated_report_total}
        maxSingle={group.max_single_repeat_times}
        complete={group.repeat_totals_complete}
        incompleteText="汇总不完整"
      />
    ),
  },
  {
    title: "最近上报",
    key: "last_raised_at",
    dataIndex: "last_raised_at",
    width: 170,
    render: (value: string | null) => formatTime(value),
  },
  {
    title: "来源",
    key: "source",
    width: 240,
    render: (_value, group) => {
      const first = group.source_refs?.[0];
      if (!first) return "—";
      return (
        <Space direction="vertical" size={0}>
          <SourceLocation sourceFile={first.source_file} lineNo={first.line_no} />
          {group.source_refs.length > 1 && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              等 {group.source_refs.length} 处
            </Typography.Text>
          )}
        </Space>
      );
    },
  },
];

const RECORD_COLUMNS: ColumnsType<AlarmActiveRecord> = [
  {
    title: "上报时间",
    key: "raised_at",
    dataIndex: "raised_at",
    width: 170,
    render: (value: string | null) => formatTime(value),
  },
  {
    title: "持续时长",
    key: "duration_sec",
    dataIndex: "duration_sec",
    width: 110,
    render: (value: number) => <DurationCell value={value} />,
  },
  {
    title: "Repeat Times",
    key: "repeat_times",
    dataIndex: "repeat_times",
    width: 110,
    render: (value: number | null) => (value === null ? "数据缺失" : `${formatCount(value)} 次`),
  },
  {
    title: "估算上报",
    key: "estimated_report_count",
    dataIndex: "estimated_report_count",
    width: 100,
    render: (value: number | null) => (value === null ? "无法估算" : `${formatCount(value)} 次`),
  },
  {
    title: "来源",
    key: "source",
    width: 240,
    render: (_value, record) => <SourceLocation sourceFile={record.source_file} lineNo={record.line_no} />,
  },
];

const DETAIL_COLUMN_KEYS = new Set(["last_raised_at", "source"]);

function distributionEntries(
  keys: readonly string[],
  meta: Record<string, { label: string; color: string; textColor: string }>,
  counts: Record<string, number> | undefined,
  labelPrefix = "",
): AlarmDistributionEntry[] {
  return keys.map((key) => ({
    key,
    label: `${labelPrefix}${meta[key]?.label ?? key}`,
    color: meta[key]?.color ?? "#8c8c8c",
    textColor: meta[key]?.textColor ?? "#595959",
    count: counts?.[key] ?? 0,
  }));
}

/** 关键指标条：label 次要色 + value 主色，仅风险数值着色。 */
function SummaryItem({
  label,
  children,
  tone,
}: {
  label: string;
  children: ReactNode;
  tone?: "fail" | "warn";
}) {
  return (
    <span className="alarm-summary-item">
      <span className="alarm-summary-label">{label} </span>
      <span className="alarm-summary-value" data-tone={tone}>
        {children}
      </span>
    </span>
  );
}

export function AlarmActiveStatePanel({
  metadata,
  showAllColumns = false,
}: {
  metadata: AlarmActiveMetadata;
  showAllColumns?: boolean;
}) {
  const totals = metadata.totals ?? {};
  const summary = metadata.active_summary ?? {};
  const highest = summary.highest_severity ?? "NONE";
  const highestMeta = ALARM_SEVERITY_META[highest] ?? ALARM_SEVERITY_META.UNKNOWN;
  const groups = metadata.groups ?? [];
  const records = metadata.records ?? [];
  const observationNote =
    metadata.coverage?.observation_note ?? "覆盖末刻是告警数据末刻，不是任务执行时刻或真实恢复时刻";

  return (
    <div>
      <div className="alarm-summary-strip" data-testid="alarm-active-summary">
        <SummaryItem label="最高严重级">
          <span className="alarm-severity" style={{ color: highestMeta.textColor }}>
            <span aria-hidden className="alarm-count-dot" style={{ background: highestMeta.color }} />
            {highestMeta.label}
          </span>
        </SummaryItem>
        <SummaryItem label="活动记录">{formatCount(totals.active_records ?? records.length)}</SummaryItem>
        <SummaryItem label="活动分组">{formatCount(totals.active_groups ?? groups.length)}</SummaryItem>
        <SummaryItem label="原始 Repeat Times" tone="fail">
          {formatCount(summary.raw_repeat_times_total ?? 0)} 次
        </SummaryItem>
        <SummaryItem label="估算上报" tone="warn">
          {formatCount(summary.estimated_report_total ?? 0)} 次
        </SummaryItem>
        <SummaryItem label="单条最大重复">{formatCount(summary.max_single_repeat_times ?? 0)} 次</SummaryItem>

        <Typography.Paragraph type="secondary" className="alarm-summary-note">
          估算口径：Σ(1 + Repeat Times)，不是精确事件总数。观察末刻：{formatTime(metadata.coverage?.end_at)}；
          {observationNote}。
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
            key: "completeness",
            label: "计数完整性",
            children:
              totals.repeat_totals_complete === false || totals.estimated_report_totals_complete === false
                ? "存在缺失或无效 Repeat Times，重复汇总不完整"
                : "完整",
          },
        ]}
      />

      <div className="alarm-distribution-row" data-testid="alarm-active-status-counts">
        <span className="alarm-distribution-group">
          <span className="alarm-summary-label">状态分布</span>
          <AlarmDistribution
            entries={distributionEntries(ALARM_STATUS_ORDER, ALARM_STATUS_META, metadata.status_counts)}
          />
        </span>
        <span className="alarm-distribution-group">
          <span className="alarm-summary-label">活动严重级</span>
          <AlarmDistribution
            entries={distributionEntries(
              ALARM_SEVERITY_ORDER,
              ALARM_SEVERITY_META,
              metadata.active_severity_counts,
            )}
          />
        </span>
      </div>

      {(totals.details_truncated || totals.findings_truncated) && (
        <Alert
          data-testid="alarm-active-truncated"
          type="warning"
          showIcon
          className="alarm-alert"
          message="活动明细已截断"
          description="明细仅展示前 100 条；汇总仍基于全部有效活动记录。发现最多生成 100 条。"
        />
      )}

      <section data-testid="alarm-active-groups">
        <Typography.Text strong>活动告警分组</Typography.Text>
        <Typography.Text type="secondary" className="alarm-section-hint">
          展开分组查看各生命周期的上报记录
        </Typography.Text>
        {groups.length ? (
          <Table
            rowKey="group_key"
            size="small"
            columns={
              showAllColumns
                ? GROUP_COLUMNS
                : GROUP_COLUMNS.filter((column) => !DETAIL_COLUMN_KEYS.has(String(column.key)))
            }
            dataSource={groups}
            pagination={groups.length > 20 ? { pageSize: 20, showSizeChanger: false } : false}
            scroll={{ x: showAllColumns ? 1330 : 920 }}
            className="alarm-table"
            expandable={{
              expandedRowRender: (group) => {
                const groupRecordsList = groupRecords(group, records);
                return (
                  <div data-testid="alarm-active-records">
                    <Typography.Text type="secondary" className="alarm-section-hint">
                      活动告警记录 · {group.alarm_name || "未知告警"}（{group.lifecycle_count} 条）
                    </Typography.Text>
                    {groupRecordsList.length ? (
                      <Table
                        rowKey={(record) => `${record.source_file}:${record.line_no}:${record.raised_at}`}
                        size="small"
                        columns={
                          showAllColumns
                            ? RECORD_COLUMNS
                            : RECORD_COLUMNS.filter((column) => !DETAIL_COLUMN_KEYS.has(String(column.key)))
                        }
                        dataSource={groupRecordsList}
                        pagination={false}
                        scroll={{ x: showAllColumns ? 720 : 480 }}
                      />
                    ) : (
                      <Empty
                        description="该分组的记录明细未包含在结果中（明细已截断）"
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                      />
                    )}
                  </div>
                );
              },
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
          <Empty description="无未清除告警分组" image={Empty.PRESENTED_IMAGE_SIMPLE} />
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
