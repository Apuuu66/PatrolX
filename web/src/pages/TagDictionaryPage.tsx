import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, App, Button, Input, Popconfirm, Select, Space, Tag, Tooltip, Typography } from "antd";
import { Table } from "../components/ResizableTable";
import type { ColumnsType } from "antd/es/table";
import { useAuth } from "../auth/AuthContext";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadErrorState, PageSkeleton } from "../components/PageState";
import { TagDictionaryEditor } from "../components/kpi-v7/config/TagDictionaryEditor";
import {
  createKpiTagV7,
  deleteKpiTagV7,
  listKpiTagsV7,
  updateKpiTagV7,
  type KpiTagPatchV7,
  type KpiTagStateV7,
  type KpiTagV7,
} from "../api/kpiV7";

const STATE_META: Record<KpiTagStateV7, { label: string; color: string }> = {
  active: { label: "启用", color: "green" },
  disabled: { label: "停用", color: "default" },
};

const STATE_OPTIONS: Array<{ label: string; value: KpiTagStateV7 }> = [
  { label: "启用", value: "active" },
  { label: "停用", value: "disabled" },
];

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function normalizeColor(color: string | null): string | null {
  return color && color.trim() ? color.trim() : null;
}

export function TagDictionaryPage() {
  const { message } = App.useApp();
  const { canWrite } = useAuth();

  const [tags, setTags] = useState<KpiTagV7[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [stateFilter, setStateFilter] = useState<KpiTagStateV7 | undefined>();
  const [search, setSearch] = useState("");

  const [editorOpen, setEditorOpen] = useState(false);
  const [editingTag, setEditingTag] = useState<KpiTagV7 | null>(null);
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const requestRef = useRef(0);

  const loadTags = useCallback(async () => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const result = await listKpiTagsV7({
        page,
        page_size: 20,
        ...(stateFilter ? { state: stateFilter } : {}),
        ...(search ? { search } : {}),
      });
      if (requestRef.current !== requestId) return;
      setTags(result.items);
      setTotal(result.total);
    } catch (err) {
      if (requestRef.current !== requestId) return;
      setError(errorMessage(err, "标签字典加载失败"));
    } finally {
      if (requestRef.current === requestId) setLoading(false);
    }
  }, [page, stateFilter, search]);

  useEffect(() => {
    void loadTags();
  }, [loadTags]);

  const openCreate = () => {
    setEditingTag(null);
    setEditorOpen(true);
  };

  const openEdit = (tag: KpiTagV7) => {
    setEditingTag(tag);
    setEditorOpen(true);
  };

  const handleCreate = async (payload: Parameters<typeof createKpiTagV7>[0]) => {
    setSaving(true);
    try {
      const created = await createKpiTagV7(payload);
      setTags((current) => [created, ...current]);
      setTotal((current) => current + 1);
      setEditorOpen(false);
      message.success("附加标签已创建");
    } finally {
      setSaving(false);
    }
  };

  const handleUpdate = async (tag: KpiTagV7, patch: KpiTagPatchV7) => {
    setSaving(true);
    try {
      const updated = await updateKpiTagV7(tag.tag_id, patch);
      setTags((current) =>
        current.map((item) => (item.tag_id === updated.tag_id ? updated : item)),
      );
      setEditingTag(updated);
      setEditorOpen(false);
      message.success("附加标签已保存，绑定关系保留");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (tag: KpiTagV7) => {
    setDeletingId(tag.tag_id);
    try {
      await deleteKpiTagV7(tag.tag_id);
      setTags((current) => current.filter((item) => item.tag_id !== tag.tag_id));
      setTotal((current) => Math.max(0, current - 1));
      message.success("附加标签已删除");
    } catch (err) {
      message.error(errorMessage(err, "标签删除失败"));
    } finally {
      setDeletingId(null);
    }
  };

  const activeCount = tags.filter((tag) => tag.state === "active").length;
  const usedCount = tags.filter((tag) => tag.usage_count > 0).length;

  const columns: ColumnsType<KpiTagV7> = [
    {
      title: "附加标签",
      key: "tag",
      width: 260,
      render: (_, record) => {
        const color = normalizeColor(record.color);
        return (
          <div className="kpi-v7-object-cell">
            <span className="kpi-v7-tag-option">
              <span
                className="kpi-v7-color-dot"
                style={{ background: color ?? "transparent" }}
                aria-hidden
              />
              <Typography.Text strong>{record.name}</Typography.Text>
            </span>
            <Typography.Text type="secondary" className="kpi-v7-mono">
              {record.code}
            </Typography.Text>
          </div>
        );
      },
    },
    {
      title: "说明",
      dataIndex: "description",
      key: "description",
      width: 260,
      render: (value: string | null) => value || "—",
    },
    {
      title: "颜色",
      dataIndex: "color",
      key: "color",
      width: 160,
      render: (value: string | null) => {
        const color = normalizeColor(value);
        return color ? (
          <span className="kpi-v7-tag-option">
            <span className="kpi-v7-color-dot" style={{ background: color }} aria-hidden />
            <Typography.Text className="kpi-v7-mono">{color}</Typography.Text>
          </span>
        ) : (
          <Typography.Text type="secondary">未设置</Typography.Text>
        );
      },
    },
    {
      title: "状态",
      dataIndex: "state",
      key: "state",
      width: 90,
      render: (state: KpiTagStateV7) => {
        const meta = STATE_META[state];
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "使用数量",
      dataIndex: "usage_count",
      key: "usage",
      width: 100,
      render: (value: number) => `${value} 个指标`,
    },
    {
      title: "排序",
      dataIndex: "sort_order",
      key: "sort_order",
      width: 80,
    },
    {
      title: "操作",
      key: "actions",
      width: 180,
      render: (_, record) => {
        if (!canWrite) return <Tag>只读</Tag>;
        const inUse = record.usage_count > 0;
        const deleteButton = (
          <Button
            size="small"
            danger
            disabled={inUse}
            loading={deletingId === record.tag_id}
          >
            删除
          </Button>
        );
        return (
          <Space size={4}>
            <Button size="small" onClick={() => openEdit(record)}>
              编辑
            </Button>
            {inUse ? (
              <Tooltip title="标签使用中，请先移除所有指标使用关系后再删除">
                {deleteButton}
              </Tooltip>
            ) : (
              <Popconfirm
                title="删除附加标签"
                description="仅未被使用的标签可以删除，删除后不可恢复。"
                okText="删除"
                cancelText="取消"
                onConfirm={() => void handleDelete(record)}
              >
                {deleteButton}
              </Popconfirm>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <div className="kpi-v7-page tag-dictionary-page">
      <PageHeader
        breadcrumb={<span>基础指标 / 标签字典</span>}
        title="标签字典"
        description="维护附加标签的名称、说明、颜色、状态和使用关系；主行为定义由系统内置，只读且不可新增。"
        status={
          total > 0 ? <span className="kpi-v7-state is-ready">{total} 个附加标签</span> : undefined
        }
        actions={
          canWrite ? (
            <Button type="primary" onClick={openCreate}>
              新建附加标签
            </Button>
          ) : undefined
        }
      />

      <Alert
        type="info"
        showIcon
        message="团队关注只是普通附加标签，不建立独立关注表；使用中的标签不能直接删除。"
        description="颜色可留空，非空时只允许 #RRGGBB；修改标签不会丢失既有身份和历史分配。"
      />

      <div className="kpi-v7-summary">
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">附加标签</span>
          <span className="kpi-v7-summary-value">
            <strong>{total}</strong>
            <span>个</span>
          </span>
          <span className="kpi-v7-summary-hint">全部状态</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">启用</span>
          <span className="kpi-v7-summary-value">
            <strong>{activeCount}</strong>
            <span>个</span>
          </span>
          <span className="kpi-v7-summary-hint">当前页内</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">使用中</span>
          <span className="kpi-v7-summary-value">
            <strong>{usedCount}</strong>
            <span>个</span>
          </span>
          <span className="kpi-v7-summary-hint">当前页内</span>
        </div>
      </div>

      <section className="kpi-v7-panel" aria-label="标签列表">
        <div className="kpi-v7-panel-head">
          <div>
            <h3 className="kpi-v7-panel-title">附加标签</h3>
            <p className="kpi-v7-panel-desc">主行为定义不可在此新增、删除或修改。</p>
          </div>
          <span className="kpi-v7-panel-count">共 {total} 个标签</span>
        </div>

        <div className="kpi-v7-panel-filters">
          <Input.Search
            allowClear
            aria-label="搜索标签"
            placeholder="搜索标签名称或业务码"
            style={{ width: 260 }}
            onSearch={(value) => {
              setSearch(value.trim());
              setPage(1);
            }}
          />
          <Select
            allowClear
            aria-label="按标签状态筛选"
            placeholder="状态：全部"
            style={{ width: 140 }}
            value={stateFilter}
            options={STATE_OPTIONS}
            onChange={(value) => {
              setStateFilter(value);
              setPage(1);
            }}
          />
        </div>

        {error ? (
          <LoadErrorState
            title="标签字典加载失败"
            description={error}
            onRetry={() => void loadTags()}
            retrying={loading}
          />
        ) : loading && tags.length === 0 ? (
          <PageSkeleton rows={4} />
        ) : (
          <Table
            rowKey="tag_id"
            loading={loading}
            columns={columns}
            dataSource={tags}
            pagination={{
              current: page,
              pageSize: 20,
              total,
              showSizeChanger: false,
              onChange: (nextPage) => setPage(nextPage),
            }}
            locale={{
              emptyText: (
                <EmptyState
                  description="未找到符合条件的附加标签"
                  action={
                    <Button
                      onClick={() => {
                        setStateFilter(undefined);
                        setSearch("");
                        setPage(1);
                      }}
                    >
                      清空筛选
                    </Button>
                  }
                />
              ),
            }}
          />
        )}
      </section>

      <TagDictionaryEditor
        open={editorOpen}
        tag={editingTag}
        saving={saving}
        onClose={() => setEditorOpen(false)}
        onCreate={handleCreate}
        onUpdate={handleUpdate}
      />
    </div>
  );
}
