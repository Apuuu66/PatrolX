import { Typography } from "antd";

import { formatCount } from "../utils/alarmDisplay";

/**
 * 告警状态 / 严重级分布：色点 + 文字 + 非零计数。
 *
 * 与任务状态分布一致（FR-003 的 0 值规则）：0 值不渲染，避免一排彩色 Tag 噪音；
 * 文字使用文本安全色，颜色只是冗余标识。
 */
export interface AlarmDistributionEntry {
  key: string;
  label: string;
  color: string;
  textColor: string;
  count: number;
}

export function AlarmDistribution({
  entries,
  emptyText = "无",
}: {
  entries: AlarmDistributionEntry[];
  emptyText?: string;
}) {
  const visible = entries.filter((entry) => entry.count > 0);
  if (visible.length === 0) {
    return <Typography.Text type="secondary">{emptyText}</Typography.Text>;
  }
  return (
    <span className="alarm-count-distribution">
      {visible.map((entry) => (
        <span
          key={entry.key}
          className="alarm-count"
          data-count-key={entry.key}
          style={{ color: entry.textColor }}
        >
          <span aria-hidden className="alarm-count-dot" style={{ background: entry.color }} />
          {entry.label}{" "}
          <span className="alarm-count-value">{formatCount(entry.count)}</span>
        </span>
      ))}
    </span>
  );
}
