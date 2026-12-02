import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  App,
  Button,
  Input,
  Segmented,
  Select,
  Space,
  Switch,
  Tag,
  Typography,
} from "antd";
import { Table } from "../components/ResizableTable";
import type { ColumnsType } from "antd/es/table";
import { useAuth } from "../auth/AuthContext";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadErrorState, PageSkeleton } from "../components/PageState";
import {
  listKpiMeasurementBindingsV7,
  listKpiMeasurementObjectsV7,
  listKpiMeasurementUnitsV7,
  updateKpiMeasurementUnitV7,
  type KpiBindingStateV7,
  type KpiLifecycleStateV7,
  type KpiMeasurementBindingV7,
  type KpiMeasurementObjectV7,
  type KpiMeasurementUnitV7,
  type MeasurementUnitTypeV7,
} from "../api/kpiV7";

const FIXED_UNIT_TYPES: MeasurementUnitTypeV7[] = [
  "pod_metric_unit",
  "container_metric_unit",
  "call_session_api_statistics",
];

const UNIT_TYPE_META: Record<MeasurementUnitTypeV7, { short: string; description: string }> = {
  pod_metric_unit: {
    short: "Pod",
    description: "Pod 级资源与业务字段的统一看护范围",
  },
  container_metric_unit: {
    short: "Container",
    description: "容器级 CPU、内存与媒体业务指标的统一看护范围",
  },
  call_session_api_statistics: {
    short: "Call",
    description: "呼叫会话 API 统计指标看护范围",
  },
};

const LIFECYCLE_META: Record<KpiLifecycleStateV7, { label: string; color: string }> = {
  pending: { label: "待补充", color: "gold" },
  confirmed: { label: "正常", color: "green" },
  conflict: { label: "冲突", color: "red" },
  ignored: { label: "已忽略", color: "default" },
};

const BINDING_STATE_META: Record<KpiBindingStateV7, { label: string; color: string }> = {
  candidate: { label: "候选", color: "gold" },
  confirmed: { label: "已确认", color: "green" },
  conflict: { label: "冲突", color: "red" },
  ignored: { label: "已忽略", color: "default" },
};

const LIFECYCLE_OPTIONS: Array<{ label: string; value: KpiLifecycleStateV7 }> = [
  { label: "待补充", value: "pending" },
  { label: "正常", value: "confirmed" },
  { label: "冲突", value: "conflict" },
  { label: "已忽略", value: "ignored" },
];

const DISABLE_NOTICE = "只影响后续巡检，现有配置、团队关注和历史结果保留";

type DiscoveryState = "candidate" | "conflict";

function formatTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function UnitCard({
  unit,
  selected,
  canWrite,
  updating,
  onSelect,
  onToggle,
}: {
  unit: KpiMeasurementUnitV7;
  selected: boolean;
  canWrite: boolean;
  updating: boolean;
  onSelect: (unitId: string) => void;
  onToggle: (unit: KpiMeasurementUnitV7) => void;
}) {
  const typeMeta = UNIT_TYPE_META[unit.measurement_unit_type];
  return (
    <article
      className={`kpi-v7-unit-card${selected ? " is-selected" : ""}`}
      data-selected={selected ? "true" : "false"}
    >
      <div className="kpi-v7-unit-card-head">
        <div className="kpi-v7-unit-card-heading">
          <Tag color={unit.measurement_unit_type === "pod_metric_unit" ? "blue" : "purple"}>
            {typeMeta.short}
          </Tag>
          <h3>{unit.name_en}</h3>
          <p>
            {unit.name_zh} · {typeMeta.description}
          </p>
        </div>
        <button
          type="button"
          className="kpi-v7-button"
          aria-label={`选择 ${unit.name_en}`}
          aria-pressed={selected}
          onClick={() => onSelect(unit.measurement_unit_id)}
        >
          {selected ? "当前查看" : "查看对象"}
        </button>
      </div>
      <div className="kpi-v7-unit-metrics">
        <span className="kpi-v7-unit-metric">
          <span>指标绑定</span>
          <strong>{unit.metric_binding_count}</strong>
        </span>
        <span className="kpi-v7-unit-metric">
          <span>待补全</span>
          <strong>{unit.pending_binding_count + unit.conflict_binding_count}</strong>
        </span>
      </div>
      <div className="kpi-v7-unit-card-footer">
        {canWrite ? (
          <Switch
            aria-label={`${unit.inspection_enabled ? "停用" : "启用"} ${unit.name_en}`}
            checked={unit.inspection_enabled}
            loading={updating}
            onChange={() => onToggle(unit)}
          />
        ) : (
          <Tag>只读</Tag>
        )}
        <span className={`kpi-v7-unit-status${unit.inspection_enabled ? " is-enabled" : ""}`}>
          {unit.inspection_enabled ? "已启用 · 后续任务" : "已停用 · 配置保留"}
        </span>
        {!unit.inspection_enabled ? <span className="kpi-v7-unit-notice">{DISABLE_NOTICE}</span> : null}
      </div>
    </article>
  );
}

export function MeasurementUnitsPage() {
  const { message } = App.useApp();
  const { canWrite } = useAuth();

  const [units, setUnits] = useState<KpiMeasurementUnitV7[]>([]);
  const [outOfScopeUnits, setOutOfScopeUnits] = useState<KpiMeasurementUnitV7[]>([]);
  const [unitsLoading, setUnitsLoading] = useState(true);
  const [unitsError, setUnitsError] = useState<string | null>(null);
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null);

  const [objectSearch, setObjectSearch] = useState("");
  const [objectLifecycle, setObjectLifecycle] = useState<KpiLifecycleStateV7 | undefined>();
  const [objectPage, setObjectPage] = useState(1);
  const [objects, setObjects] = useState<KpiMeasurementObjectV7[]>([]);
  const [objectTotal, setObjectTotal] = useState(0);
  const [objectsLoading, setObjectsLoading] = useState(false);
  const [objectsError, setObjectsError] = useState<string | null>(null);

  const [discoveryState, setDiscoveryState] = useState<DiscoveryState>("candidate");
  const [bindingPage, setBindingPage] = useState(1);
  const [bindings, setBindings] = useState<KpiMeasurementBindingV7[]>([]);
  const [bindingsTotal, setBindingsTotal] = useState(0);
  const [bindingsLoading, setBindingsLoading] = useState(false);
  const [bindingsError, setBindingsError] = useState<string | null>(null);

  const [updatingUnitId, setUpdatingUnitId] = useState<string | null>(null);

  const objectsRequestRef = useRef(0);
  const bindingsRequestRef = useRef(0);

  const loadUnits = useCallback(async () => {
    setUnitsLoading(true);
    setUnitsError(null);
    try {
      const page = await listKpiMeasurementUnitsV7({ page: 1, page_size: 200 });
      const fixed = page.items.filter((unit) => FIXED_UNIT_TYPES.includes(unit.measurement_unit_type));
      const outOfScope = page.items.filter(
        (unit) => !FIXED_UNIT_TYPES.includes(unit.measurement_unit_type),
      );
      setUnits(fixed);
      setOutOfScopeUnits(outOfScope);
      setSelectedUnitId((current) => {
        if (current && fixed.some((unit) => unit.measurement_unit_id === current)) {
          return current;
        }
        return fixed[0]?.measurement_unit_id ?? null;
      });
    } catch (error) {
      setUnitsError(errorMessage(error, "测量单元加载失败"));
    } finally {
      setUnitsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadUnits();
  }, [loadUnits]);

  const selectedUnit =
    units.find((unit) => unit.measurement_unit_id === selectedUnitId) ?? null;

  const selectUnit = (unitId: string) => {
    if (unitId === selectedUnitId) return;
    setSelectedUnitId(unitId);
    setObjectSearch("");
    setObjectLifecycle(undefined);
    setObjectPage(1);
    setObjects([]);
    setObjectTotal(0);
    setObjectsError(null);
    setBindings([]);
    setBindingsTotal(0);
    setBindingsError(null);
    setBindingPage(1);
    setDiscoveryState("candidate");
  };

  const loadObjects = useCallback(async () => {
    if (!selectedUnitId) {
      setObjects([]);
      setObjectTotal(0);
      return;
    }
    const requestId = ++objectsRequestRef.current;
    setObjectsLoading(true);
    setObjectsError(null);
    try {
      const page = await listKpiMeasurementObjectsV7(selectedUnitId, {
        page: objectPage,
        page_size: 20,
        ...(objectSearch ? { search: objectSearch } : {}),
        ...(objectLifecycle ? { lifecycle_state: objectLifecycle } : {}),
      });
      if (objectsRequestRef.current !== requestId) return;
      setObjects(page.items);
      setObjectTotal(page.total);
    } catch (error) {
      if (objectsRequestRef.current !== requestId) return;
      setObjectsError(errorMessage(error, "对象加载失败"));
    } finally {
      if (objectsRequestRef.current === requestId) setObjectsLoading(false);
    }
  }, [selectedUnitId, objectPage, objectSearch, objectLifecycle]);

  useEffect(() => {
    void loadObjects();
  }, [loadObjects]);

  const loadBindings = useCallback(async () => {
    if (!selectedUnitId) {
      setBindings([]);
      setBindingsTotal(0);
      return;
    }
    const requestId = ++bindingsRequestRef.current;
    setBindingsLoading(true);
    setBindingsError(null);
    try {
      const page = await listKpiMeasurementBindingsV7({
        measurement_unit_id: selectedUnitId,
        state: discoveryState,
        page: bindingPage,
        page_size: 100,
      });
      if (bindingsRequestRef.current !== requestId) return;
      setBindings(page.items);
      setBindingsTotal(page.total);
    } catch (error) {
      if (bindingsRequestRef.current !== requestId) return;
      setBindingsError(errorMessage(error, "绑定候选加载失败"));
    } finally {
      if (bindingsRequestRef.current === requestId) setBindingsLoading(false);
    }
  }, [selectedUnitId, discoveryState, bindingPage]);

  useEffect(() => {
    void loadBindings();
  }, [loadBindings]);

  const toggleInspection = async (unit: KpiMeasurementUnitV7) => {
    const nextEnabled = !unit.inspection_enabled;
    setUpdatingUnitId(unit.measurement_unit_id);
    try {
      const updated = await updateKpiMeasurementUnitV7(unit.measurement_unit_id, {
        expected_revision: unit.revision,
        name_zh: null,
        name_en: null,
        inspection_enabled: nextEnabled,
        change_reason: null,
      });
      setUnits((current) =>
        current.map((item) =>
          item.measurement_unit_id === updated.measurement_unit_id ? updated : item,
        ),
      );
      message.success(
        nextEnabled
          ? "测量单元已启用，只影响后续巡检"
          : "测量单元已停用，现有配置和历史结果保留",
      );
    } catch (error) {
      message.error(errorMessage(error, "测量单元状态更新失败"));
      await loadUnits();
    } finally {
      setUpdatingUnitId(null);
    }
  };

  const podCount = units.filter((unit) => unit.measurement_unit_type === "pod_metric_unit").length;
  const containerCount = units.filter(
    (unit) => unit.measurement_unit_type === "container_metric_unit",
  ).length;
  const bindingTotal = units.reduce((sum, unit) => sum + unit.metric_binding_count, 0);
  const candidateTotal = units.reduce((sum, unit) => sum + unit.pending_binding_count, 0);
  const conflictTotal = units.reduce((sum, unit) => sum + unit.conflict_binding_count, 0);
  const pendingTotal = candidateTotal + conflictTotal;

  const objectColumns: ColumnsType<KpiMeasurementObjectV7> = [
    {
      title: "对象内部标识",
      key: "object",
      width: 320,
      render: (_, record) => (
        <div className="kpi-v7-object-cell">
          <Typography.Text strong>{record.display_name}</Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.object_key}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "指标绑定",
      key: "binding",
      width: 140,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text strong>{record.binding_count} 项</Typography.Text>
          <Typography.Text type="secondary">{record.metric_count} 个指标</Typography.Text>
        </Space>
      ),
    },
    {
      title: "附加标签",
      key: "tags",
      width: 220,
      render: (_, record) =>
        record.additional_tags.length > 0 ? (
          <Space wrap size={4}>
            {record.additional_tags.map((tag) => (
              <Tag key={tag.tag_id} color={tag.color ?? "default"}>
                {tag.name}
              </Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="secondary">未添加</Typography.Text>
        ),
    },
    {
      title: "最近识别",
      key: "latest",
      width: 270,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text>
            {record.latest_seen_at ? formatTimestamp(record.latest_seen_at) : "尚未识别"}
          </Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.origin_file ?? "无来源文件"}
          </Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.origin_task_id ?? "无来源任务"}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: "状态",
      key: "lifecycle",
      width: 100,
      render: (_, record) => {
        const meta = LIFECYCLE_META[record.lifecycle_state];
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
  ];

  const bindingColumns: ColumnsType<KpiMeasurementBindingV7> = [
    {
      title: "对象",
      key: "object",
      width: 280,
      render: (_, record) => {
        const object = objects.find((item) => item.object_key === record.object_key);
        return (
          <div className="kpi-v7-object-cell">
            <Typography.Text strong>{object?.display_name ?? record.object_key}</Typography.Text>
            <Typography.Text type="secondary" className="kpi-v7-mono">
              {record.object_key}
            </Typography.Text>
          </div>
        );
      },
    },
    {
      title: "指标",
      key: "metric",
      width: 240,
      render: (_, record) => (
        <div className="kpi-v7-object-cell">
          <Typography.Text strong>{record.metric_name_zh}</Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.metric_id}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "来源列",
      key: "source",
      width: 220,
      render: (_, record) => (
        <div className="kpi-v7-object-cell">
          <Typography.Text>{record.source_column}</Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.source_column_key}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "状态",
      key: "state",
      width: 100,
      render: (_, record) => {
        const meta = BINDING_STATE_META[record.state];
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "来源证据",
      key: "origin",
      width: 280,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text>
            {record.latest_seen_at ? formatTimestamp(record.latest_seen_at) : "尚未识别"}
          </Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.origin_file ?? "无来源文件"}
          </Typography.Text>
          <Typography.Text type="secondary" className="kpi-v7-mono">
            {record.origin_task_id ?? "无来源任务"}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: "诊断",
      dataIndex: "diagnostic",
      key: "diagnostic",
      width: 240,
      render: (value: string | null) => value || "—",
    },
  ];

  return (
    <div className="kpi-v7-page measurement-units-page">
      <PageHeader
        breadcrumb={<span>基础指标 / 测量单元</span>}
        title="测量单元"
        description="以 Pod / Container 两类测量单元作为配置作用域边界；对象是单元内的范围属性，包内识别只补充映射，不覆盖已确认配置。"
        status={
          units.length > 0 ? (
            <span className="kpi-v7-state is-ready">{units.length} 个测量单元</span>
          ) : undefined
        }
      />

      <Alert
        type="info"
        showIcon
        message="范围固定：只启用 Pod Metric Unit 和 Container Metric Unit。Node Metric Unit、Container Process Metric Unit、Container Ports 不进入 KPI 配置，也不参与结果计算。"
      />

      {outOfScopeUnits.length > 0 ? (
        <Alert
          type="warning"
          showIcon
          message="已排除范围外测量单元类型"
          description={`已排除：${outOfScopeUnits
            .map((unit) => `${unit.name_en} (${unit.measurement_unit_id})`)
            .join("、")}`}
        />
      ) : null}

      {units.length === 0 && unitsLoading ? <PageSkeleton rows={2} /> : null}

      {unitsError ? (
        <LoadErrorState
          title="测量单元加载失败"
          description={unitsError}
          onRetry={() => void loadUnits()}
          retrying={unitsLoading}
        />
      ) : null}

      {!unitsError && units.length > 0 ? (
        <>
          <div className="kpi-v7-summary">
            <div className="kpi-v7-summary-card">
              <span className="kpi-v7-summary-label">测量单元</span>
              <span className="kpi-v7-summary-value">
                <strong>{units.length}</strong>
                <span>个</span>
              </span>
              <span className="kpi-v7-summary-hint">
                Pod {podCount} · Container {containerCount}
              </span>
            </div>
            <div className="kpi-v7-summary-card">
              <span className="kpi-v7-summary-label">当前单元对象</span>
              <span className="kpi-v7-summary-value">
                <strong>{objectTotal}</strong>
                <span>个</span>
              </span>
              <span className="kpi-v7-summary-hint">
                {selectedUnit?.name_en ?? "尚未选择测量单元"}
              </span>
            </div>
            <div className="kpi-v7-summary-card">
              <span className="kpi-v7-summary-label">指标绑定</span>
              <span className="kpi-v7-summary-value">
                <strong>{bindingTotal}</strong>
                <span>项</span>
              </span>
              <span className="kpi-v7-summary-hint">待补全 {pendingTotal}</span>
            </div>
            <div className="kpi-v7-summary-card">
              <span className="kpi-v7-summary-label">待补全</span>
              <span className="kpi-v7-summary-value">
                <strong>{pendingTotal}</strong>
                <span>个</span>
              </span>
              <span className="kpi-v7-summary-hint">
                候选 {candidateTotal} · 冲突 {conflictTotal}
              </span>
            </div>
          </div>

          <div className="kpi-v7-unit-grid">
            {units.map((unit) => (
              <UnitCard
                key={unit.measurement_unit_id}
                unit={unit}
                selected={unit.measurement_unit_id === selectedUnitId}
                canWrite={canWrite}
                updating={updatingUnitId === unit.measurement_unit_id}
                onSelect={selectUnit}
                onToggle={(target) => void toggleInspection(target)}
              />
            ))}
          </div>
        </>
      ) : null}

      {!unitsError && !unitsLoading && units.length === 0 ? (
        <EmptyState
          description="未找到固定的 Pod / Container 测量单元"
          action={<Button onClick={() => void loadUnits()}>刷新列表</Button>}
        />
      ) : null}

      {selectedUnit ? (
        <>
          <section className="kpi-v7-panel" aria-label="对象范围">
            <div className="kpi-v7-panel-head">
              <div>
                <h3 className="kpi-v7-panel-title">{selectedUnit.name_en} 对象范围</h3>
                <p className="kpi-v7-panel-desc">
                  对象只是单元内部属性，可单独配置绑定与标签。
                </p>
              </div>
              <span className="kpi-v7-panel-count">共 {objectTotal} 个对象</span>
            </div>
            <div className="kpi-v7-panel-filters">
              <Input.Search
                allowClear
                aria-label="搜索对象"
                placeholder="搜索对象标识或名称"
                style={{ width: 280 }}
                onSearch={(value) => {
                  setObjectSearch(value.trim());
                  setObjectPage(1);
                }}
              />
              <Select
                allowClear
                aria-label="按对象状态筛选"
                placeholder="状态：全部"
                style={{ width: 160 }}
                value={objectLifecycle}
                options={LIFECYCLE_OPTIONS}
                onChange={(value) => {
                  setObjectLifecycle(value);
                  setObjectPage(1);
                }}
              />
            </div>
            {objectsError ? (
              <LoadErrorState
                title="对象加载失败"
                description={objectsError}
                onRetry={() => void loadObjects()}
                retrying={objectsLoading}
              />
            ) : (
              <Table
                rowKey="object_key"
                loading={objectsLoading}
                columns={objectColumns}
                dataSource={objects}
                pagination={{
                  current: objectPage,
                  pageSize: 20,
                  total: objectTotal,
                  showSizeChanger: false,
                  onChange: (page) => setObjectPage(page),
                }}
                locale={{
                  emptyText: (
                    <EmptyState
                      description="当前测量单元下没有对象"
                      action={<Button onClick={() => void loadObjects()}>刷新列表</Button>}
                    />
                  ),
                }}
              />
            )}
          </section>

          <section className="kpi-v7-panel" aria-label="识别候选与冲突">
            <div className="kpi-v7-panel-head">
              <div>
                <h3 className="kpi-v7-panel-title">识别候选与冲突</h3>
                <p className="kpi-v7-panel-desc">
                  包内识别只补充映射，不覆盖已确认绑定；确认与忽略在“指标与标签”页完成。
                </p>
              </div>
              <Segmented
                value={discoveryState}
                onChange={(value) => {
                  setBindingPage(1);
                  setDiscoveryState(value as DiscoveryState);
                }}
                options={[
                  {
                    label: `候选 ${selectedUnit.pending_binding_count}`,
                    value: "candidate",
                  },
                  {
                    label: `冲突 ${selectedUnit.conflict_binding_count}`,
                    value: "conflict",
                  },
                ]}
              />
            </div>
            {bindingsError ? (
              <LoadErrorState
                title="绑定候选加载失败"
                description={bindingsError}
                onRetry={() => void loadBindings()}
                retrying={bindingsLoading}
              />
            ) : (
              <Table
                rowKey="binding_id"
                loading={bindingsLoading}
                columns={bindingColumns}
                dataSource={bindings}
                pagination={{
                  current: bindingPage,
                  pageSize: 100,
                  total: bindingsTotal,
                  showSizeChanger: false,
                  onChange: (page) => setBindingPage(page),
                }}
                locale={{
                  emptyText: (
                    <EmptyState
                      description={
                        discoveryState === "candidate"
                          ? "当前没有候选绑定"
                          : "当前没有冲突绑定"
                      }
                    />
                  ),
                }}
              />
            )}
            {!canWrite ? (
              <Typography.Text type="secondary">只读：确认与忽略操作仅管理员可用。</Typography.Text>
            ) : null}
          </section>
        </>
      ) : null}
    </div>
  );
}
