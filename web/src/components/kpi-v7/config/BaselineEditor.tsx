import { useEffect, useState } from "react";
import { Alert, Button, Checkbox, Drawer, Input, InputNumber, Space, Tag, Typography } from "antd";
import type { KpiBaselinePatchV7, KpiBaselineV7 } from "../../../api/kpiV7";

export interface BaselineEditorProps {
  open: boolean;
  baseline: KpiBaselineV7 | null;
  saving: boolean;
  onClose: () => void;
  onSave: (baseline: KpiBaselineV7, patch: KpiBaselinePatchV7) => Promise<void> | void;
}

/** 基线值编辑抽屉：身份字段只读，只允许修改值或清空为 no_baseline。 */
export function BaselineEditor({
  open,
  baseline,
  saving,
  onClose,
  onSave,
}: BaselineEditorProps) {
  const [value, setValue] = useState<number | null>(null);
  const [clearValue, setClearValue] = useState(false);
  const [changeReason, setChangeReason] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !baseline) return;
    setValue(baseline.baseline_value);
    setClearValue(baseline.baseline_value === null);
    setChangeReason("");
    setSubmitError(null);
  }, [open, baseline]);

  const isCpuBaseline = baseline ? String(baseline.primary_behavior) === "cpu_guard" : true;

  const handleSave = async () => {
    if (!baseline) return;
    if (!changeReason.trim()) {
      setSubmitError("请填写变更原因");
      return;
    }
    setSubmitError(null);
    try {
      await onSave(baseline, {
        expected_revision: baseline.revision,
        baseline_value: clearValue ? null : value,
        change_reason: changeReason.trim(),
      });
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : "基线保存失败");
    }
  };

  return (
    <Drawer
      open={open}
      width={520}
      title={baseline ? `编辑基线：${baseline.metric_name_zh}` : "编辑基线"}
      onClose={onClose}
      destroyOnClose
      footer={
        isCpuBaseline ? (
          <Space style={{ width: "100%", justifyContent: "flex-end" }}>
            <Button onClick={onClose} disabled={saving}>
              取消
            </Button>
            <Button type="primary" loading={saving} onClick={() => void handleSave()}>
              保存基线值
            </Button>
          </Space>
        ) : null
      }
    >
      {baseline ? (
        <div className="kpi-v7-editor">
          {!isCpuBaseline ? (
            <Alert
              type="warning"
              showIcon
              message="内存看护指标不设基线"
              description="内存指标只看趋势，不配置基线值，也不允许在这里创建基线身份。"
            />
          ) : null}

          <section className="kpi-v7-editor-section" aria-label="基线身份（只读）">
            <h4>基线身份（只读）</h4>
            <p className="kpi-v7-editor-hint">
              版本、测量单元、对象和指标组成基线唯一键，由系统预置，页面不允许新增或修改。
            </p>
            <div className="kpi-v7-editor-meta">
              <Typography.Text>
                版本：<strong>{baseline.version}</strong>
              </Typography.Text>
              <Typography.Text>
                测量单元：<strong>{baseline.measurement_unit_name}</strong>
              </Typography.Text>
              <Typography.Text>
                对象：<strong className="kpi-v7-mono">{baseline.object_key}</strong>
              </Typography.Text>
              <Typography.Text>
                指标：<strong>{baseline.metric_name_zh}</strong>
                <Typography.Text type="secondary" className="kpi-v7-mono">
                  {" "}
                  {baseline.metric_id}
                </Typography.Text>
              </Typography.Text>
              <div>
                <Tag color="blue">{String(baseline.primary_behavior) === "cpu_guard" ? "CPU 看护" : "内存看护"}</Tag>
                <Typography.Text type="secondary">
                  {baseline.unit_code === "percent" ? "百分比基线" : "基线"}
                </Typography.Text>
              </div>
            </div>
          </section>

          {isCpuBaseline ? (
            <>
              <Alert
                type="info"
                showIcon
                message="只影响后续巡检"
                description="当前任务使用启动时冻结的基线；清空后该指标原子进入 no_baseline。"
              />

              <section className="kpi-v7-editor-section" aria-label="基线值">
                <h4>基线值</h4>
                <Space direction="vertical" size={8} style={{ width: "100%" }}>
                  <InputNumber
                    aria-label="基线值"
                    min={0}
                    max={100}
                    step={0.1}
                    value={clearValue ? null : value}
                    disabled={clearValue}
                    onChange={(next) => setValue(typeof next === "number" ? next : null)}
                    addonAfter="%"
                    style={{ width: 200 }}
                  />
                  <Checkbox
                    checked={clearValue}
                    onChange={(event) => setClearValue(event.target.checked)}
                  >
                    清空基线值（进入 no_baseline）
                  </Checkbox>
                </Space>
              </section>

              <section className="kpi-v7-editor-section" aria-label="变更原因">
                <h4>变更原因</h4>
                <Input.TextArea
                  aria-label="变更原因"
                  rows={3}
                  value={changeReason}
                  onChange={(event) => setChangeReason(event.target.value)}
                  placeholder="说明本次基线调整原因，写入审计记录"
                  maxLength={200}
                  showCount
                />
              </section>
            </>
          ) : null}

          {submitError ? <Alert type="error" showIcon message={submitError} /> : null}
        </div>
      ) : null}
    </Drawer>
  );
}
