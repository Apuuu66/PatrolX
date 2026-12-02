import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, App, Button, Input, Select, Space, Tag, Typography } from "antd";
import { Table } from "../components/ResizableTable";
import type { ColumnsType } from "antd/es/table";
import { useAuth } from "../auth/AuthContext";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadErrorState, PageSkeleton } from "../components/PageState";
import { MetricsLabelsEditor } from "../components/kpi-v7/config/MetricsLabelsEditor";
import {
  listKpiMeasurementUnitsV7,
  listKpiMetricDefinitionsV7,
  listKpiTagsV7,
  updateKpiMetricDefinitionV7,
  type KpiLifecycleStateV7,
  type KpiMeasurementUnitV7,
  type KpiMetricDefinitionV7,
  type KpiPrimaryBehaviorV7,
  type KpiTagV7,
} from "../api/kpiV7";
import { KPI_V7_PRIMARY_BEHAVIOR_OPTIONS } from "../components/kpi-v7/kpiV7Filters";

const BEHAVIOR_COLOR: Record<KpiPrimaryBehaviorV7, string> = {
  display_only: "default",
  success_rate: "green",
  failure_count: "red",
  cpu_guard: "blue",
  memory_guard: "purple",
};

const LIFECYCLE_META: Record<KpiLifecycleStateV7, { label: string; color: string }> = {
  pending: { label: "待确认", color: "gold" },
  confirmed: { label: "已确认", color: "green" },
  conflict: { label: "冲突", color: "red" },
  ignored: { label: "已忽略", color: "default" },
};

const LIFECYCLE_OPTIONS: Array<{ label: string; value: KpiLifecycleStateV7 }> = [
  { label: "待确认", value: "pending" },
  { label: "已确认", value: "confirmed" },
  { label: "冲突", value: "conflict" },
  { label: "已忽略", value: "ignored" },
];

const SOURCE_LABEL: Record<KpiMetricDefinitionV7["source"], string> = {
  system: "系统",
  preset: "预置",
  import: "导入",
  discovered: "发现",
  manual: "手工",
};

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function TagWithColor({ tag }: { tag: { name: string; color: string | null } }) {
  return (
    <span className="kpi-v7-tag-option">
      <span className="kpi-v7-color-dot" style={{ background: tag.color ?? "transparent" }} aria-hidden />
      <Tag color={tag.color ?? "default"} style={{ marginInlineEnd: 0 }}>
        {tag.name}
      </Tag>
    </span>
  );
}

export function MetricsLabelsPage() {
  const { message } = App.useApp();
  const { canWrite } = useAuth();

  const [metrics, setMetrics] = useState<KpiMetricDefinitionV7[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const [search, setSearch] = useState("");
  const [unitFilter, setUnitFilter] = useState<string | undefined>();
  const [behaviorFilter, setBehaviorFilter] = useState<KpiPrimaryBehaviorV7 | undefined>();
  const [tagFilter, setTagFilter] = useState<string | undefined>();
  const [lifecycleFilter, setLifecycleFilter] = useState<KpiLifecycleStateV7 | undefined>();

  const [units, setUnits] = useState<KpiMeasurementUnitV7[]>([]);
  const [tags, setTags] = useState<KpiTagV7[]>([]);
  const [tagsError, setTagsError] = useState<string | null>(null);

  const [editorOpen, setEditorOpen] = useState(false);
  const [editingMetric, setEditingMetric] = useState<KpiMetricDefinitionV7 | null>(null);
  const [saving, setSaving] = useState(false);

  const requestRef = useRef(0);

  const loadMetrics = useCallback(async () => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const result = await listKpiMetricDefinitionsV7({
        page,
        page_size: 20,
        ...(search ? { search } : {}),
        ...(unitFilter ? { measurement_unit_id: unitFilter } : {}),
        ...(behaviorFilter ? { primary_behavior: behaviorFilter } : {}),
        ...(tagFilter ? { tag_ids: [tagFilter] } : {}),
        ...(lifecycleFilter ? { lifecycle_state: lifecycleFilter } : {}),
      });
      if (requestRef.current !== requestId) return;
      setMetrics(result.items);
      setTotal(result.total);
    } catch (err) {
      if (requestRef.current !== requestId) return;
      setError(errorMessage(err, "指标标签加载失败"));
    } finally {
      if (requestRef.current === requestId) setLoading(false);
    }
  }, [page, search, unitFilter, behaviorFilter, tagFilter, lifecycleFilter]);

  useEffect(() => {
    void loadMetrics();
  }, [loadMetrics]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [unitPage, tagPage] = await Promise.all([
          listKpiMeasurementUnitsV7({ page: 1, page_size: 200 }),
          listKpiTagsV7({ state: "active", page: 1, page_size: 200 }),
        ]);
        if (cancelled) return;
        setUnits(
          unitPage.items.filter(
            (unit) =>
              unit.measurement_unit_type === "pod_metric_unit" ||
              unit.measurement_unit_type === "container_metric_unit",
          ),
        );
        setTags(tagPage.items);
        setTagsError(null);
      } catch (err) {
        if (cancelled) return;
        setTagsError(errorMessage(err, "标签字典加载失败"));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const openEditor = (metric: KpiMetricDefinitionV7) => {
    setEditingMetric(metric);
    setEditorOpen(true);
  };

  const handleSave = async (
    metric: KpiMetricDefinitionV7,
    patch: Parameters<typeof updateKpiMetricDefinitionV7>[1],
  ) => {
    setSaving(true);
    try {
      const updated = await updateKpiMetricDefinitionV7(metric.metric_definition_id, patch);
      setMetrics((current) =>
        current.map((item) =>
          item.metric_definition_id === updated.metric_definition_id ? updated : item,
        ),
      );
      setEditingMetric(updated);
      setEditorOpen(false);
      message.success("指标标签已保存，只影响后续巡检");
    } finally {
      setSaving(false);
    }
  };

  const pendingCount = metrics.filter((metric) => metric.lifecycle_state === "pending").length;
  const taggedCount = metrics.filter((metric) => metric.additional_tags.length > 0).length;

  const columns: ColumnsType<KpiMetricDefinitionV7> = [
    {
      title: "指标",
      key: "metric",
      width: 300,
      render: (_, record) => (
        <div className="kpi-v7-object-cell">
          <Typography.Text strong>{record.name_zh}</Typography.Text>
          <Typography.Text type="secondary">{record.name_en}</Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.metric_id}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "测量单元",
      key: "units",
      width: 180,
      render: (_, record) =>
        record.measurement_units.length > 0 ? (
          <Space wrap size={4}>
            {record.measurement_units.map((unit) => (
              <Tag key={unit.measurement_unit_id}>{unit.name_zh}</Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary">未绑定</Typography.Text>
        ),
    },
    {
      title: "主行为",
      key: "behavior",
      width: 130,
      render: (_, record) => (
        <Tag color={BEHAVIOR_COLOR[record.primary_behavior]}>{record.primary_behavior_label}</Tag>
      ),
    },
    {
      title: "附加标签",
      key: "tags",
      width: 240,
      render: (_, record) =>
        record.additional_tags.length > 0 ? (
          <Space wrap size={4}>
            {record.additional_tags.map((tag) => (
              <TagWithColor key={tag.tag_id} tag={tag} />
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary">
            {record.lifecycle_state === "pending" ? "未添加 · 待人工确认" : "未添加"}
          </Typography.Text>
        ),
    },
    {
      title: "状态",
      key: "lifecycle",
      width: 160,
      render: (_, record) => {
        const meta = LIFECYCLE_META[record.lifecycle_state];
        return (
          <Space direction="vertical" size={0}>
            <Tag color={meta.color}>{meta.label}</Tag>
            <Typography.Text type="secondary">{SOURCE_LABEL[record.source]}</Typography.Text>
          </Space>
        );
      },
    },
    {
      title: "操作",
      key: "actions",
      width: 100,
      render: (_, record) =>
        canWrite ? (
          <Button size="small" onClick={() => openEditor(record)}>
            编辑标签
          </Button>
        ) : (
          <Tag>只读</Tag>
        ),
    },
  ];

  return (
    <div className="kpi-v7-page metrics-labels-page">
      <PageHeader
        breadcrumb={<span>基础指标 / 指标标签</span>}
        title="指标标签"
        description="按测量单元组织指标，维护单个指标的主行为标签、附加标签和绑定确认；主行为定义本身由系统内置，不可修改。"
        status={
          total > 0 ? <span className="kpi-v7-state is-ready">{total} 个指标定义</span> : undefined
        }
      />

      <Alert
        type="info"
        showIcon
        message="主行为标签固定为：仅展示、成功率关注、失败数关注、CPU 看护、内存看护。只能为指标选择主行为，不能新增、删除或修改判定语义。"
        description="未识别指标默认使用“仅展示”、无附加标签并标记待确认，系统不会根据名称相似度猜测标签。"
      />

      <div className="kpi-v7-summary">
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">指标定义</span>
          <span className="kpi-v7-summary-value">
            <strong>{total}</strong>
            <span>个</span>
          </span>
          <span className="kpi-v7-summary-hint">全部测量单元</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">待确认</span>
          <span className="kpi-v7-summary-value">
            <strong>{pendingCount}</strong>
            <span>个</span>
          </span>
          <span className="kpi-v7-summary-hint">当前页内</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">已配置附加标签</span>
          <span className="kpi-v7-summary-value">
            <strong>{taggedCount}</strong>
            <span>个</span>
          </span>
          <span className="kpi-v7-summary-hint">当前页内</span>
        </div>
      </div>

      <section className="kpi-v7-panel" aria-label="指标列表">
        <div className="kpi-v7-panel-head">
          <div>
            <h3 className="kpi-v7-panel-title">指标定义</h3>
            <p className="kpi-v7-panel-desc">编辑只影响后续巡检，当前任务继续使用冻结配置。</p>
          </div>
          <span className="kpi-v7-panel-count">共 {total} 个指标</span>
        </div>

        <div className="kpi-v7-panel-filters">
          <Input.Search
            allowClear
            aria-label="搜索指标"
            placeholder="搜索指标名称或业务码"
            style={{ width: 260 }}
            onSearch={(value) => {
              setSearch(value.trim());
              setPage(1);
            }}
          />
          <Select
            allowClear
            aria-label="按测量单元筛选"
            placeholder="测量单元：全部"
            style={{ width: 180 }}
            value={unitFilter}
            options={units.map((unit) => ({
              value: unit.measurement_unit_id,
              label: unit.name_zh,
            }))}
            onChange={(value) => {
              setUnitFilter(value);
              setPage(1);
            }}
          />
          <Select
            allowClear
            aria-label="按主行为筛选"
            placeholder="主行为：全部"
            style={{ width: 160 }}
            value={behaviorFilter}
            options={KPI_V7_PRIMARY_BEHAVIOR_OPTIONS.map((option) => ({
              value: option.value,
              label: option.label,
            }))}
            onChange={(value) => {
              setBehaviorFilter(value);
              setPage(1);
            }}
          />
          <Select
            allowClear
            aria-label="按附加标签筛选"
            placeholder="附加标签：全部"
            style={{ width: 160 }}
            value={tagFilter}
            options={tags.map((tag) => ({ value: tag.tag_id, label: tag.name }))}
            onChange={(value) => {
              setTagFilter(value);
              setPage(1);
            }}
          />
          <Select
            allowClear
            aria-label="按确认状态筛选"
            placeholder="状态：全部"
            style={{ width: 140 }}
            value={lifecycleFilter}
            options={LIFECYCLE_OPTIONS}
            onChange={(value) => {
              setLifecycleFilter(value);
              setPage(1);
            }}
          />
        </div>

        {tagsError ? (
          <Alert type="warning" showIcon message={tagsError} />
        ) : null}

        {error ? (
          <LoadErrorState
            title="指标标签加载失败"
            description={error}
            onRetry={() => void loadMetrics()}
            retrying={loading}
          />
        ) : loading && metrics.length === 0 ? (
          <PageSkeleton rows={4} />
        ) : (
          <Table
            rowKey="metric_definition_id"
            loading={loading}
            columns={columns}
            dataSource={metrics}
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
                  description="未找到符合条件的指标定义"
                  action={
                    <Button
                      onClick={() => {
                        setSearch("");
                        setUnitFilter(undefined);
                        setBehaviorFilter(undefined);
                        setTagFilter(undefined);
                        setLifecycleFilter(undefined);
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

      <MetricsLabelsEditor
        open={editorOpen}
        metric={editingMetric}
        tags={tags}
        saving={saving}
        onClose={() => setEditorOpen(false)}
        onSave={handleSave}
      />
    </div>
  );
}
