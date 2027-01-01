import { useState, type ReactNode } from "react";
import { Button, Space, Typography } from "antd";

import type { RuleFinding } from "../api/http";
import { CopyTextButton } from "./CopyTextButton";
import { SeverityTag } from "./StatusBadge";
import {
  parseFindingEvidence,
  sliceEvidenceParts,
  type EvidencePart,
} from "../utils/findingEvidence";

/** 折叠摘要优先展示对象 / 规模 / 时间类字段；标题、定位信息和布尔标记留给展开区。 */
const SUMMARY_LABEL_PRIORITY = [
  "object",
  "app_name",
  "lifecycle_count",
  "duration_sec",
  "estimated_report_total",
  "raw_repeat_times_total",
  "repeat_times",
  "estimated_report_count",
] as const;

const SUMMARY_LABEL_EXCLUDED = new Set([
  "line_no",
  "alarm_name",
  "alarm_id",
  "severity",
  "multi_lifecycle",
  "repeat_reporting",
  "short_alarm",
  "rapid_recurrence",
  "reset_cleared",
]);

/** 把解析出的关键数值包成高亮 span，其余文本保持原样（FR-013）。 */
function renderHighlights(
  value: string,
  highlights: readonly string[],
): ReactNode {
  if (highlights.length === 0) return value;

  const nodes: ReactNode[] = [];
  let cursor = 0;
  let key = 0;
  for (const raw of highlights) {
    if (!raw) continue;
    const index = value.indexOf(raw, cursor);
    if (index < 0) continue;
    if (index > cursor) nodes.push(value.slice(cursor, index));
    nodes.push(
      <span key={`highlight-${key}`} className="rule-finding-highlight">
        {raw}
      </span>,
    );
    key += 1;
    cursor = index + raw.length;
  }
  if (cursor === 0) return value;
  if (cursor < value.length) nodes.push(value.slice(cursor));
  return nodes;
}

function EvidenceParts({ parts }: { parts: readonly EvidencePart[] }) {
  return (
    <span
      className="rule-finding-evidence"
      data-testid="finding-evidence-parts"
    >
      {parts.map((part, index) => (
        <span
          key={`${part.label ?? "text"}-${index}`}
          className="rule-finding-evidence-part"
          data-evidence-part=""
        >
          {part.label ? (
            <span className="rule-finding-evidence-label">{part.label}</span>
          ) : null}
          <span className="rule-finding-evidence-value">
            {renderHighlights(part.value, part.highlights)}
          </span>
        </span>
      ))}
    </span>
  );
}

function FindingField({
  label,
  testId,
  children,
}: {
  label: string;
  testId: string;
  children: ReactNode;
}) {
  return (
    <div className="rule-finding-field" data-testid={testId}>
      <span className="rule-finding-field-label">{label}</span>
      <div className="rule-finding-field-value">{children}</div>
    </div>
  );
}

export interface FindingItemProps {
  finding: RuleFinding;
}

/**
 * 单条发现：默认折叠为一行（严重度 + 标题 + 关键摘要），点击展开完整字段。
 *
 * - 折叠摘要取证据第一段；无法解析证据时降级为详情或建议文本；
 * - 展开后按 来源 / 证据 / 详情 / 建议分行渲染，证据超 4 行仍可二次折叠；
 * - 解析失败（自由文本）时按原文降级，不丢信息。
 */
export function FindingItem({ finding }: FindingItemProps) {
  const [expanded, setExpanded] = useState(false);
  const [evidenceExpanded, setEvidenceExpanded] = useState(false);
  const evidence = parseFindingEvidence(finding.evidence);
  const parts = evidence
    ? evidence.collapsed && !evidenceExpanded
      ? sliceEvidenceParts(evidence.parts)
      : evidence.parts
    : [];

  // 行内摘要优先取有信息量的证据段；告警类证据最多取 3 段，其余字段进入展开区。
  const summaryParts = evidence
    ? evidence.parts
        .filter(
          (part) =>
            !part.label ||
            (!SUMMARY_LABEL_EXCLUDED.has(part.label) &&
              part.label !== "source_file"),
        )
        .sort((left, right) => {
          const leftIndex = left.label
            ? SUMMARY_LABEL_PRIORITY.indexOf(
                left.label as (typeof SUMMARY_LABEL_PRIORITY)[number],
              )
            : -1;
          const rightIndex = right.label
            ? SUMMARY_LABEL_PRIORITY.indexOf(
                right.label as (typeof SUMMARY_LABEL_PRIORITY)[number],
              )
            : -1;
          if (leftIndex !== rightIndex) {
            if (leftIndex === -1) return 1;
            if (rightIndex === -1) return -1;
            return leftIndex - rightIndex;
          }
          return 0;
        })
        .slice(0, 3)
    : [];
  const summaryFallback = finding.details ?? finding.recommendation ?? "";
  const summary = summaryParts.length ? (
    <>
      {summaryParts.map((part, index) => (
        <span
          key={`${part.label ?? "text"}-${index}`}
          className="rule-finding-summary-part"
        >
          {part.label ? (
            <span className="rule-finding-summary-label">{part.label}</span>
          ) : null}
          <span className="rule-finding-summary-value">
            {renderHighlights(part.value, part.highlights)}
          </span>
        </span>
      ))}
    </>
  ) : (
    summaryFallback
  );

  return (
    <div
      className="rule-finding"
      data-testid="finding-item"
      data-finding-id={finding.finding_id}
    >
      <button
        type="button"
        className="rule-finding-header"
        data-testid="finding-item-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
      >
        <Space size={8} wrap className="rule-finding-heading">
          <SeverityTag severity={finding.severity} variant="plain" />
          <Typography.Text strong className="rule-finding-title">
            {finding.title}
          </Typography.Text>
        </Space>
        {summary ? (
          <span className="rule-finding-summary">{summary}</span>
        ) : null}
        <span className="rule-finding-chevron" aria-hidden="true">
          {expanded ? "收起" : "展开"}
        </span>
      </button>
      {expanded ? (
        <div className="rule-finding-body">
          {finding.source_file ? (
            <FindingField label="来源" testId="finding-field-source">
              <span className="rule-finding-source">
                <code title={finding.source_file}>{finding.source_file}</code>
                <CopyTextButton text={finding.source_file} label="来源路径" />
              </span>
            </FindingField>
          ) : null}
          {evidence ? (
            <FindingField label="证据" testId="finding-field-evidence">
              <EvidenceParts parts={parts} />
              {evidence.collapsed ? (
                <Button
                  type="link"
                  size="small"
                  className="rule-finding-toggle"
                  aria-expanded={evidenceExpanded}
                  onClick={(event) => {
                    event.stopPropagation();
                    setEvidenceExpanded((value) => !value);
                  }}
                >
                  {evidenceExpanded ? "收起证据" : "展开其余证据"}
                </Button>
              ) : null}
            </FindingField>
          ) : null}
          {finding.details ? (
            <FindingField label="详情" testId="finding-field-details">
              {finding.details}
            </FindingField>
          ) : null}
          {finding.recommendation ? (
            <FindingField label="建议" testId="finding-field-recommendation">
              {finding.recommendation}
            </FindingField>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
