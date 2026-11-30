import { useEffect, useState } from "react";
import { Alert, Button, Drawer, Input, InputNumber, Radio, Space } from "antd";
import type {
  KpiTagCreateV7,
  KpiTagPatchV7,
  KpiTagStateV7,
  KpiTagV7,
} from "../../../api/kpiV7";

export interface TagDictionaryEditorProps {
  open: boolean;
  tag: KpiTagV7 | null;
  saving: boolean;
  onClose: () => void;
  onCreate: (payload: KpiTagCreateV7) => Promise<void> | void;
  onUpdate: (tag: KpiTagV7, patch: KpiTagPatchV7) => Promise<void> | void;
}

const COLOR_PATTERN = /^#[0-9A-Fa-f]{6}$/;

/** 附加标签创建/编辑抽屉；主行为定义不在此维护。 */
export function TagDictionaryEditor({
  open,
  tag,
  saving,
  onClose,
  onCreate,
  onUpdate,
}: TagDictionaryEditorProps) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [color, setColor] = useState("");
  const [state, setState] = useState<KpiTagStateV7>("active");
  const [sortOrder, setSortOrder] = useState(0);
  const [changeReason, setChangeReason] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setName(tag?.name ?? "");
    setDescription(tag?.description ?? "");
    setColor(tag?.color ?? "");
    setState(tag?.state ?? "active");
    setSortOrder(tag?.sort_order ?? 0);
    setChangeReason("");
    setSubmitError(null);
  }, [open, tag]);

  const trimmedColor = color.trim();
  const colorValid = trimmedColor === "" || COLOR_PATTERN.test(trimmedColor);

  const handleSave = async () => {
    if (!name.trim()) {
      setSubmitError("请填写标签名称");
      return;
    }
    if (!colorValid) {
      setSubmitError("颜色只能留空或使用 #RRGGBB 格式");
      return;
    }
    if (tag && !changeReason.trim()) {
      setSubmitError("请填写变更原因");
      return;
    }
    setSubmitError(null);
    try {
      if (tag) {
        await onUpdate(tag, {
          expected_revision: tag.revision,
          name: name.trim(),
          description: description.trim() || null,
          color: trimmedColor || null,
          state,
          sort_order: sortOrder,
          change_reason: changeReason.trim(),
        });
      } else {
        await onCreate({
          name: name.trim(),
          description: description.trim() || null,
          color: trimmedColor || null,
          state,
          sort_order: sortOrder,
        });
      }
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : "标签保存失败");
    }
  };

  return (
    <Drawer
      open={open}
      width={520}
      title={tag ? `编辑附加标签：${tag.name}` : "新建附加标签"}
      onClose={onClose}
      destroyOnClose
      footer={
        <Space style={{ width: "100%", justifyContent: "flex-end" }}>
          <Button onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button type="primary" loading={saving} onClick={() => void handleSave()}>
            {tag ? "保存标签" : "创建标签"}
          </Button>
        </Space>
      }
    >
      <div className="kpi-v7-editor">
        <Alert
          type="info"
          showIcon
          message="只维护附加标签"
          description="主行为定义由系统内置，只读且不可新增；本页只维护附加标签的名称、说明、颜色、状态和使用关系。"
        />

        <section className="kpi-v7-editor-section" aria-label="标签名称">
          <h4>标签名称</h4>
          <Input
            aria-label="标签名称"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="例如：团队关注"
            maxLength={50}
          />
        </section>

        <section className="kpi-v7-editor-section" aria-label="标签说明">
          <h4>说明</h4>
          <Input.TextArea
            aria-label="标签说明"
            rows={2}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="说明该标签的用途"
            maxLength={200}
          />
        </section>

        <section className="kpi-v7-editor-section" aria-label="标签颜色">
          <h4>颜色</h4>
          <p className="kpi-v7-editor-hint">可留空；非空时只允许 #RRGGBB。</p>
          <Space>
            <span
              className="kpi-v7-color-preview"
              style={{ background: colorValid && trimmedColor ? trimmedColor : "transparent" }}
              aria-hidden
            />
            <Input
              aria-label="标签颜色"
              value={color}
              onChange={(event) => setColor(event.target.value)}
              placeholder="#1677ff 或留空"
              style={{ width: 200 }}
              status={colorValid ? undefined : "error"}
            />
          </Space>
        </section>

        <section className="kpi-v7-editor-section" aria-label="标签状态">
          <h4>状态</h4>
          <Radio.Group
            aria-label="标签状态"
            value={state}
            onChange={(event) => setState(event.target.value as KpiTagStateV7)}
          >
            <Radio value="active">启用</Radio>
            <Radio value="disabled">停用</Radio>
          </Radio.Group>
        </section>

        <section className="kpi-v7-editor-section" aria-label="排序">
          <h4>排序</h4>
          <InputNumber
            aria-label="排序"
            min={0}
            value={sortOrder}
            onChange={(next) => setSortOrder(typeof next === "number" ? next : 0)}
          />
        </section>

        {tag ? (
          <section className="kpi-v7-editor-section" aria-label="变更原因">
            <h4>变更原因</h4>
            <Input.TextArea
              aria-label="变更原因"
              rows={2}
              value={changeReason}
              onChange={(event) => setChangeReason(event.target.value)}
              placeholder="说明本次标签调整原因，写入审计记录"
              maxLength={200}
            />
          </section>
        ) : null}

        {submitError ? <Alert type="error" showIcon message={submitError} /> : null}
      </div>
    </Drawer>
  );
}
