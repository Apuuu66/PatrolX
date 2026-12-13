import { Alert, Button, Card, Empty, Input, InputNumber, Modal, Space, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import type { HTMLAttributes } from "react";
import { useCallback, useEffect, useState } from "react";

import type { KpiTag } from "../api/kpi046";
import {
  createKpiTag,
  deleteKpiTag,
  disableKpiTag,
  enableKpiTag,
  listKpiTags,
  patchKpiTag,
} from "../api/kpi046";
import { useAuth } from "../auth/AuthContext";

type TagFormState = {
  tag: KpiTag | null;
  name: string;
  color: string;
  sortOrder: number;
};

const TAG_STATUS_COLORS: Record<"true" | "false", string> = {
  true: "green",
  false: "default",
};

function actionError(cause: unknown, fallback: string): string {
  return cause instanceof Error ? cause.message : fallback;
}

export function TagDictionaryPage() {
  const { user, canWrite } = useAuth();
  const [tags, setTags] = useState<KpiTag[] | null>(null);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [formState, setFormState] = useState<TagFormState | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await listKpiTags({ page: 1, page_size: 200 });
      setTags(data.items);
      setTotal(data.total);
    } catch (cause) {
      setError(actionError(cause, "KPI 标签加载失败"));
      setTags([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const runAction = async (work: () => Promise<unknown>, fallback: string) => {
    setSaving(true);
    setError(null);
    try {
      await work();
      await load();
    } catch (cause) {
      setError(actionError(cause, fallback));
    } finally {
      setSaving(false);
    }
  };

  const saveTag = async () => {
    if (!formState) return;
    const name = formState.name.trim();
    if (!name) {
      setError("标签名称不能为空");
      return;
    }
    await runAction(
      () =>
        formState.tag
          ? patchKpiTag(formState.tag.tag_id, {
              name,
              color: formState.color || null,
              sort_order: formState.sortOrder,
              actor: user?.username || "local",
            })
          : createKpiTag({
              name,
              color: formState.color || null,
              sort_order: formState.sortOrder,
              actor: user?.username || "local",
            }),
      "标签保存失败",
    );
    setFormState(null);
  };

  const columns: ColumnsType<KpiTag> = [
    {
      title: "标签",
      dataIndex: "name",
      key: "name",
      render: (value: string, row) => (
        <Space size={6}>
          <Tag color={row.color ?? "default"}>{value}</Tag>
          {row.preset_key ? <Tag>预置</Tag> : null}
        </Space>
      ),
    },
    { title: "颜色", dataIndex: "color", key: "color", render: (value: string | null) => value ?? "—" },
    { title: "排序", dataIndex: "sort_order", key: "sort_order" },
    {
      title: "状态",
      dataIndex: "enabled",
      key: "enabled",
      render: (value: boolean) => <Tag color={TAG_STATUS_COLORS[value ? "true" : "false"] as "green" | "default"}>{value ? "启用" : "停用"}</Tag>,
    },
    { title: "更新时间", dataIndex: "updated_at", key: "updated_at" },
    {
      title: "操作",
      key: "actions",
      render: (_: unknown, row: KpiTag) => {
        if (!canWrite) return <span className="muted">只读</span>;
        return (
          <Space size={4} wrap>
            <Button
              size="small"
              onClick={() => setFormState({ tag: row, name: row.name, color: row.color || "#1677FF", sortOrder: row.sort_order })}
            >
              编辑
            </Button>
            <Button
              size="small"
              disabled={saving}
              onClick={() =>
                void runAction(
                  () => (row.enabled ? disableKpiTag(row.tag_id, user?.username || "local") : enableKpiTag(row.tag_id, user?.username || "local")),
                  row.enabled ? "标签停用失败" : "标签启用失败",
                )
              }
            >
              {row.enabled ? "停用" : "启用"}
            </Button>
            {row.preset_key ? null : (
              <Button size="small" danger disabled={saving} onClick={() => void runAction(() => deleteKpiTag(row.tag_id), "标签删除失败")}>
                删除
              </Button>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <main className="page kpi046-page">
      <div className="page-header">
        <div>
          <Typography.Title level={3} style={{ marginBottom: 4 }}>
            标签字典
          </Typography.Title>
          <Typography.Text type="secondary">标签用于结果关注分组，不参与 KPI 判定。</Typography.Text>
        </div>
        <Space>
          {canWrite ? (
            <Button type="primary" data-testid="kpi046-tag-create-button" onClick={() => setFormState({ tag: null, name: "", color: "#1677FF", sortOrder: total + 10 })}>
              新建标签
            </Button>
          ) : null}
          <Button onClick={() => void load()}>刷新</Button>
          <Tag color={canWrite ? "blue" : "default"}>{canWrite ? "管理员" : "只读"}</Tag>
        </Space>
      </div>

      {error ? <Alert type="error" showIcon message="操作失败" description={error} className="kpi046-alert" /> : null}

      <Card className="kpi046-card" title={`标签 ${total} 个`}>
        {loading ? <Alert type="info" showIcon message="正在读取标签" /> : null}
        {!loading && !tags?.length ? <Empty description="暂无标签" /> : null}
        {!loading && tags?.length ? (
          <Table
            size="small"
            rowKey="tag_id"
            columns={columns}
            dataSource={tags}
            pagination={false}
            onRow={(row) => ({ "data-testid": `kpi046-tag-row-${row.tag_id}` }) as HTMLAttributes<HTMLTableRowElement>}
          />
        ) : null}
      </Card>

      <Modal
        open={formState !== null}
        title={formState?.tag ? "编辑标签" : "新建标签"}
        okText="保存标签"
        cancelText="取消"
        confirmLoading={saving}
        onOk={() => void saveTag()}
        onCancel={() => setFormState(null)}
      >
        {formState ? (
          <div className="kpi046-form">
            <label className="kpi046-label">
              <span>标签名称</span>
              <Input
                aria-label="标签名称"
                value={formState.name}
                onChange={(event) => setFormState({ ...formState, name: event.target.value })}
              />
            </label>
            <label className="kpi046-label">
              <span>颜色</span>
              <input
                aria-label="标签颜色"
                type="color"
                className="kpi046-color"
                value={formState.color}
                onChange={(event) => setFormState({ ...formState, color: event.target.value })}
              />
            </label>
            <label className="kpi046-label">
              <span>排序</span>
              <InputNumber
                aria-label="标签排序"
                min={0}
                value={formState.sortOrder}
                onChange={(value) => setFormState({ ...formState, sortOrder: Number(value ?? 0) })}
              />
            </label>
          </div>
        ) : null}
      </Modal>
    </main>
  );
}
