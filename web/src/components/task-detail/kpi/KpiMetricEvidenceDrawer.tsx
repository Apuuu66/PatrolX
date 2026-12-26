import { Descriptions, Drawer, Tag, Typography } from "antd";
import type { KpiMetricResult } from "../../../api/kpi046";
import { formatKpiThreshold, formatKpiTime, formatKpiValue, kpiStatusMeta } from "./kpiDisplay";

export function KpiMetricEvidenceDrawer({
  metric,
  onClose,
}: {
  metric: KpiMetricResult | null;
  onClose: () => void;
}) {
  const meta = metric ? kpiStatusMeta(metric.status) : null;
  return (
    <Drawer
      open={!!metric}
      onClose={onClose}
      title={metric?.display_name}
      width={520}
      destroyOnClose
    >
      {metric && meta ? (
        <div data-testid="kpi-metric-evidence">
          <Tag color={meta.color}>{meta.label}</Tag>
          <Descriptions
            className="kpi046-evidence-facts"
            column={1}
            size="small"
            style={{ marginTop: 16 }}
          >
            <Descriptions.Item label="来源文件">{metric.worst_sample?.path ?? "—"}</Descriptions.Item>
            <Descriptions.Item label="最差采样时间">{formatKpiTime(metric.worst_sample?.start_time ?? metric.worst_time)}</Descriptions.Item>
            <Descriptions.Item label="数值">{formatKpiValue(metric.worst_sample?.value ?? metric.worst_value)}</Descriptions.Item>
            <Descriptions.Item label="阈值">{formatKpiThreshold(metric.threshold)}</Descriptions.Item>
            <Descriptions.Item label="不可靠 / 缺失">
              {metric.unreliable_rows} / {metric.missing_rows}
            </Descriptions.Item>
          </Descriptions>
          <Typography.Paragraph type="secondary" style={{ marginTop: 16 }}>
            证据来源于本次判定窗口内选中文件的原始采样；指标不再按对象维度拆分。
          </Typography.Paragraph>
        </div>
      ) : null}
    </Drawer>
  );
}
