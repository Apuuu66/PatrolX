import { useEffect, useState } from "react";
import { Alert, Button, Drawer, Radio, Select, Space, Typography } from "antd";
import type {
  KpiMetricDefinitionPatchV7,
  KpiMetricDefinitionV7,
  KpiPrimaryBehaviorV7,
  KpiTagV7,
} from "../../../api/kpiV7";
import { KPI_V7_PRIMARY_BEHAVIOR_OPTIONS } from "../kpiV7Filters";

export interface MetricsLabelsEditorProps {
  open: boolean;
  metric: KpiMetricDefinitionV7 | null;
  tags: readonly KpiTagV7[];
  saving: boolean;
  onClose: () => void;
  onSave: (metric: KpiMetricDefinitionV7, patch: KpiMetricDefinitionPatchV7) => Promise<void> | void;
}

const LIFECYCLE_CONFIRM_OPTIONS = [
  { label: "保持待确认（不改变状态）", value: "keep" as const },
  { label: "确认绑定，进入后续巡检配置", value: "confirmed" as const },
  { label: "忽略该指标", value: "ignored" as const },
];

/** 指标标签编辑抽屉：主行为单选、附加标签多选和绑定确认。 */
export function MetricsLabelsEditor({
  open,
  metric,
  tags,
  saving,
  onClose,
  onSave,
}: MetricsLabelsEditorProps) {
  const [primaryBehavior, setPrimaryBehavior] = useState<KpiPrimaryBehaviorV7>("display_only");
  const [tagIds, setTagIds] = useState<string[]>([]);
  const [confirmState, setConfirmState] = useState<"keep" | "confirmed" | "ignored">("keep");
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !metric) return;
    setPrimaryBehavior(metric.primary_behavior);
    setTagIds(metric.additional_tags.map((tag) => tag.tag_id));
    setConfirmState(
      metric.lifecycle_state === "confirmed"
        ? "confirmed"
        : metric.lifecycle_state === "ignored"
          ? "ignored"
          : "keep",
    );
    setSubmitError(null);
  }, [open, metric]);

  const selectedTags = tags.filter((tag) => tagIds.includes(tag.tag_id));

  const handleSave = async () => {
    if (!metric) return;
    setSubmitError(null);
    try {
      await onSave(metric, {
        expected_revision: metric.revision,
        name_zh: null,
        name_en: null,
        unit_code: null,
        display_unit: null,
        primary_behavior: primaryBehavior,
        tag_ids: tagIds,
        lifecycle_state:
          confirmState === "keep"
            ? null
            : confirmState === "confirmed"
              ? "confirmed"
              : "ignored",
        change_reason: null,
      });
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : "指标标签保存失败");
    }
  };

  return (
    <Drawer
      open={open}
      width={520}
      title={metric ? `编辑指标标签：${metric.name_zh}` : "编辑指标标签"}
      onClose={onClose}
      destroyOnClose
      footer={
        <Space style={{ width: "100%", justifyContent: "flex-end" }}>
          <Button onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button type="primary" loading={saving} onClick={() => void handleSave()}>
            保存标签配置
          </Button>
        </Space>
      }
    >
      {metric ? (
        <div className="kpi-v7-editor">
          <div className="kpi-v7-editor-meta">
            <Typography.Text type="secondary" className="kpi-v7-mono">
              {metric.metric_id}
            </Typography.Text>
            <Typography.Text type="secondary">
              测量单元：
              {metric.measurement_units.length > 0
                ? metric.measurement_units.map((unit) => unit.name_zh).join("、")
                : "未绑定"}
            </Typography.Text>
          </div>

          <Alert
            type="info"
            showIcon
            message="保存只影响后续巡检"
            description="当前任务使用任务启动时冻结的配置快照，不会因本次编辑重算。"
          />

          <section className="kpi-v7-editor-section" aria-label="主行为标签">
            <h4>主行为标签</h4>
            <p className="kpi-v7-editor-hint">
              五个主行为定义由系统内置，只能为单个指标选择，不能新增、删除或修改判定语义。
            </p>
            <Radio.Group
              aria-label="主行为标签"
              value={primaryBehavior}
              onChange={(event) => setPrimaryBehavior(event.target.value as KpiPrimaryBehaviorV7)}
            >
              {KPI_V7_PRIMARY_BEHAVIOR_OPTIONS.map((option) => (
                <Radio key={option.value} value={option.value}>
                  {option.label}
                </Radio>
              ))}
            </Radio.Group>
          </section>

          <section className="kpi-v7-editor-section" aria-label="附加标签">
            <h4>附加标签</h4>
            <p className="kpi-v7-editor-hint">
              可多选；未识别指标默认没有附加标签，系统不会根据名称相似度自动猜测。
            </p>
            <Select
              mode="multiple"
              aria-label="附加标签"
              placeholder="选择附加标签"
              style={{ width: "100%" }}
              value={tagIds}
              onChange={setTagIds}
              optionFilterProp="label"
              options={tags.map((tag) => ({
                value: tag.tag_id,
                label: tag.name,
              }))}
              optionRender={(option) => {
                const tag = tags.find((item) => item.tag_id === option.value);
                return (
                  <span className="kpi-v7-tag-option">
                    <span
                      className="kpi-v7-color-dot"
                      style={{ background: tag?.color ?? "transparent" }}
                      aria-hidden
                    />
                    <span>{option.label}</span>
                    {tag?.description ? (
                      <Typography.Text type="secondary" className="kpi-v7-tag-option-desc">
                        {tag.description}
                      </Typography.Text>
                    ) : null}
                  </span>
                );
              }}
            />
            {selectedTags.length > 0 ? (
              <Space wrap size={4} className="kpi-v7-editor-selected-tags">
                {selectedTags.map((tag) => (
                  <span key={tag.tag_id} className="kpi-v7-tag-option">
                    <span
                      className="kpi-v7-color-dot"
                      style={{ background: tag.color ?? "transparent" }}
                      aria-hidden
                    />
                    <span>{tag.name}</span>
                  </span>
                ))}
              </Space>
            ) : null}
          </section>

          <section className="kpi-v7-editor-section" aria-label="绑定确认">
            <h4>绑定确认</h4>
            <p className="kpi-v7-editor-hint">
              未识别指标默认仅展示、无附加标签并保持待确认；确认后才进入后续巡检配置。
            </p>
            <Radio.Group
              aria-label="绑定确认"
              value={confirmState}
              onChange={(event) =>
                setConfirmState(event.target.value as "keep" | "confirmed" | "ignored")
              }
            >
              {LIFECYCLE_CONFIRM_OPTIONS.map((option) => (
                <Radio key={option.value} value={option.value}>
                  {option.label}
                </Radio>
              ))}
            </Radio.Group>
          </section>

          {submitError ? <Alert type="error" showIcon message={submitError} /> : null}

          <Typography.Text type="secondary" className="kpi-v7-editor-notice">
            变更会写入配置修订与审计记录，只影响后续任务。
          </Typography.Text>
        </div>
      ) : null}
    </Drawer>
  );
}
