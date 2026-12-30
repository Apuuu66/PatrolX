import { Button, Card, Tag, Typography } from "antd";
import { CheckCircleFilled } from "@ant-design/icons";
import type { KpiTaskSummary, KpiTaskSummaryUnit } from "../../../api/kpi046";
import { formatKpiTime } from "./kpiDisplay";

type Props = {
  summary: KpiTaskSummary;
  units: KpiTaskSummaryUnit[];
  selectedUnit: KpiTaskSummaryUnit;
  onSelectUnit: (unitCode: string) => void;
};

function buildAdvice(unit: KpiTaskSummaryUnit): { title: string; body: string } {
  if ((unit.fail_metrics ?? 0) > 0) {
    return {
      title: "优先处理失败指标",
      body: "先确认失败周期与最差时间，再核对失败响应是否伴随业务异常。",
    };
  }
  if ((unit.warn_metrics ?? 0) > 0) {
    return {
      title: "关注告警趋势",
      body: "告警项尚未失败，建议按小时趋势确认是否持续恶化。",
    };
  }
  if ((unit.unreliable_rows ?? 0) > 0) {
    return {
      title: "本次无需立即处理",
      body: "业务失败保持为 0；不可靠周期已单独记录，建议保留证据便于追溯。",
    };
  }
  return {
    title: "本次无需立即处理",
    body: "业务失败保持为 0，建议继续保持周期巡检。",
  };
}

export function KpiSummarySidebar({ summary, units, selectedUnit, onSelectUnit }: Props) {
  const advice = buildAdvice(selectedUnit);
  const counts = summary.counts;
  const fileRows = [
    { label: "已匹配文件", value: counts?.files_matched ?? 0 },
    { label: "待确认候选", value: counts?.files_pending_candidate ?? 0 },
    { label: "其他分片", value: counts?.files_other_fragment ?? 0 },
    { label: "其他周期", value: counts?.files_other_period ?? 0 },
    { label: "新识别单元", value: counts?.new_candidates ?? 0 },
    { label: "新登记指标", value: counts?.new_metrics ?? 0 },
  ];

  return (
    <aside className="kpi-summary-sidebar" data-testid="kpi-summary-sidebar">
      <Card title="当前测量单元" className="kpi-sidebar-card" data-testid="kpi-current-unit-card">
        <div className="kpi-unit-list-vertical" data-testid="kpi-unit-switch">
          {units.map((unit) => {
            const active = unit.unit_code === selectedUnit.unit_code;
            return (
              <Button
                key={unit.unit_code}
                block
                className={`kpi-unit-option ${active ? "active" : ""}`}
                onClick={() => onSelectUnit(unit.unit_code)}
              >
                <span className="kpi-unit-option-name">{unit.name}</span>
                <Tag color={unit.fail_metrics > 0 ? "red" : unit.warn_metrics > 0 ? "gold" : "green"}>
                  {unit.fail_metrics > 0 ? `${unit.fail_metrics} 失败` : unit.warn_metrics > 0 ? `${unit.warn_metrics} 告警` : "通过"}
                </Tag>
              </Button>
            );
          })}
        </div>
        <div className="kpi-sidebar-facts">
          <div><span>周期粒度</span><strong>{selectedUnit.period_minutes} 分钟</strong></div>
          <div><span>判定指标</span><strong>{selectedUnit.judged_metrics}</strong></div>
          <div><span>展示指标</span><strong>{selectedUnit.display_only_metrics}</strong></div>
          <div><span>不可靠周期</span><strong className={selectedUnit.unreliable_periods > 0 ? "is-unreliable" : ""}>{selectedUnit.unreliable_periods}</strong></div>
        </div>
      </Card>

      <Card title="文件识别摘要" className="kpi-sidebar-card" data-testid="kpi-file-summary-card">
        <div className="kpi-sidebar-facts">
          {fileRows.map((row) => (
            <div key={row.label}><span>{row.label}</span><strong>{row.value}</strong></div>
          ))}
        </div>
        <Typography.Text type="secondary" className="kpi-sidebar-note">
          仅当前网元类型 {summary.network_element_type || "—"} 的 5.0 周期参与判定；同名 5.1 周期自动忽略。
        </Typography.Text>
      </Card>

      <Card className="kpi-sidebar-card kpi-advice-card" data-testid="kpi-advice-card">
        <div className="kpi-advice-head">
          <CheckCircleFilled />
          <Typography.Text strong>巡检建议</Typography.Text>
        </div>
        <Typography.Text strong className="kpi-advice-title">{advice.title}</Typography.Text>
        <Typography.Text type="secondary">{advice.body}</Typography.Text>
        <div className="kpi-sidebar-facts">
          <div><span>采样窗口</span><strong>{formatKpiTime(selectedUnit.window_start)}</strong></div>
          <div><span>截至</span><strong>{formatKpiTime(selectedUnit.window_end)}</strong></div>
        </div>
      </Card>
    </aside>
  );
}
