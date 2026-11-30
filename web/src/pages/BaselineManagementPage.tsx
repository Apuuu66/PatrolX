import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, App, Button, Input, Select, Space, Tag, Typography } from "antd";
import { Table } from "../components/ResizableTable";
import type { ColumnsType } from "antd/es/table";
import { useAuth } from "../auth/AuthContext";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadErrorState, PageSkeleton } from "../components/PageState";
import { BaselineEditor } from "../components/kpi-v7/config/BaselineEditor";
import {
  listKpiBaselineVersionsV7,
  listKpiBaselinesV7,
  listKpiMeasurementUnitsV7,
  updateKpiBaselineV7,
  type KpiBaselineStateV7,
  type KpiBaselineV7,
  type KpiBaselineVersionV7,
  type KpiMeasurementUnitV7,
} from "../api/kpiV7";

const STATE_META: Record<KpiBaselineStateV7, { label: string; color: string }> = {
  active: { label: "已配置", color: "green" },
  no_baseline: { label: "无基线", color: "gold" },
};

const STATE_OPTIONS: Array<{ label: string; value: KpiBaselineStateV7 }> = [
  { label: "已配置", value: "active" },
  { label: "无基线", value: "no_baseline" },
];

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function formatTimestamp(value: string | null): string {
  if (!value) return "尚未编辑";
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

export function BaselineManagementPage() {
  const { message } = App.useApp();
  const { canWrite } = useAuth();

  const [baselines, setBaselines] = useState<KpiBaselineV7[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const [versionFilter, setVersionFilter] = useState<string | undefined>();
  const [unitFilter, setUnitFilter] = useState<string | undefined>();
  const [stateFilter, setStateFilter] = useState<KpiBaselineStateV7 | undefined>();
  const [search, setSearch] = useState("");

  const [versions, setVersions] = useState<KpiBaselineVersionV7[]>([]);
  const [units, setUnits] = useState<KpiMeasurementUnitV7[]>([]);
  const [optionsError, setOptionsError] = useState<string | null>(null);

  const [editorOpen, setEditorOpen] = useState(false);
  const [editingBaseline, setEditingBaseline] = useState<KpiBaselineV7 | null>(null);
  const [saving, setSaving] = useState(false);

  const requestRef = useRef(0);

  const loadBaselines = useCallback(async () => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const result = await listKpiBaselinesV7({
        page,
        page_size: 20,
        ...(versionFilter ? { version: versionFilter } : {}),
        ...(unitFilter ? { measurement_unit_id: unitFilter } : {}),
        ...(stateFilter ? { state: stateFilter } : {}),
        ...(search ? { search } : {}),
      });
      if (requestRef.current !== requestId) return;
      setBaselines(result.items);
      setTotal(result.total);
    } catch (err) {
      if (requestRef.current !== requestId) return;
      setError(errorMessage(err, "基线加载失败"));
    } finally {
      if (requestRef.current === requestId) setLoading(false);
    }
  }, [page, versionFilter, unitFilter, stateFilter, search]);

  useEffect(() => {
    void loadBaselines();
  }, [loadBaselines]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const [versionPage, unitPage] = await Promise.all([
          listKpiBaselineVersionsV7(),
          listKpiMeasurementUnitsV7({ page: 1, page_size: 200 }),
        ]);
        if (cancelled) return;
        setVersions(versionPage.items);
        setUnits(
          unitPage.items.filter(
            (unit) =>
              unit.measurement_unit_type === "pod_metric_unit" ||
              unit.measurement_unit_type === "container_metric_unit",
          ),
        );
        setOptionsError(null);
      } catch (err) {
        if (cancelled) return;
        setOptionsError(errorMessage(err, "版本与测量单元加载失败"));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const openEditor = (baseline: KpiBaselineV7) => {
    setEditingBaseline(baseline);
    setEditorOpen(true);
  };

  const handleSave = async (
    baseline: KpiBaselineV7,
    patch: Parameters<typeof updateKpiBaselineV7>[1],
  ) => {
    setSaving(true);
    try {
      const updated = await updateKpiBaselineV7(baseline.baseline_id, patch);
      setBaselines((current) =>
        current.map((item) => (item.baseline_id === updated.baseline_id ? updated : item)),
      );
      setEditingBaseline(updated);
      setEditorOpen(false);
      message.success("基线已保存，只影响后续巡检");
    } finally {
      setSaving(false);
    }
  };

  const activeCount = baselines.filter((item) => item.state === "active").length;
  const noBaselineCount = baselines.filter((item) => item.state === "no_baseline").length;

  const columns: ColumnsType<KpiBaselineV7> = [
    {
      title: "版本",
      dataIndex: "version",
      key: "version",
      width: 120,
      render: (value: string) => <Tag>{value}</Tag>,
    },
    {
      title: "测量单元",
      dataIndex: "measurement_unit_name",
      key: "unit",
      width: 140,
    },
    {
      title: "对象",
      dataIndex: "object_key",
      key: "object",
      width: 260,
      render: (value: string) => (
        <Typography.Text className="kpi-v7-mono">{value}</Typography.Text>
      ),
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
      title: "基线值",
      dataIndex: "baseline_value",
      key: "value",
      width: 110,
      render: (value: number | null) =>
        value === null ? (
          <Typography.Text type="secondary">—</Typography.Text>
        ) : (
          <Typography.Text strong>{value}%</Typography.Text>
        ),
    },
    {
      title: "状态",
      dataIndex: "state",
      key: "state",
      width: 100,
      render: (state: KpiBaselineStateV7) => {
        const meta = STATE_META[state];
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    {
      title: "最近编辑",
      key: "edited",
      width: 200,
      render: (_, record) => (
        <Space direction="vertical" size={0}>
          <Typography.Text>{record.last_edited_by ?? "系统预置"}</Typography.Text>
          <Typography.Text type="secondary">
            {formatTimestamp(record.last_edited_at)}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 120,
      render: (_, record) => {
        if (!canWrite) return <Tag>只读</Tag>;
        if (String(record.primary_behavior) !== "cpu_guard") {
          return <Typography.Text type="secondary">内存看护不设基线</Typography.Text>;
        }
        return (
          <Button size="small" onClick={() => openEditor(record)}>
            编辑基线值
          </Button>
        );
      },
    },
  ];

  return (
    <div className="kpi-v7-page baseline-management-page">
      <PageHeader
        breadcrumb={<span>基础指标 / 基线管理</span>}
        title="基线管理"
        description="基线按版本、测量单元、对象和指标维护，只允许编辑既有身份的值或清空为 no_baseline；不提供新增或删除基线身份。"
        status={
          total > 0 ? <span className="kpi-v7-state is-ready">{total} 条基线</span> : undefined
        }
      />

      <Alert
        type="info"
        showIcon
        message="基线只适用于 CPU 看护指标；内存看护只看趋势，不设基线。"
        description="清空基线值会让该指标原子进入 no_baseline；修改只影响后续巡检，当前任务继续使用冻结基线。"
      />

      <div className="kpi-v7-summary">
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">基线</span>
          <span className="kpi-v7-summary-value">
            <strong>{total}</strong>
            <span>条</span>
          </span>
          <span className="kpi-v7-summary-hint">全部版本</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">已配置</span>
          <span className="kpi-v7-summary-value">
            <strong>{activeCount}</strong>
            <span>条</span>
          </span>
          <span className="kpi-v7-summary-hint">当前页内</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">无基线</span>
          <span className="kpi-v7-summary-value">
            <strong>{noBaselineCount}</strong>
            <span>条</span>
          </span>
          <span className="kpi-v7-summary-hint">当前页内</span>
        </div>
      </div>

      <section className="kpi-v7-panel" aria-label="基线列表">
        <div className="kpi-v7-panel-head">
          <div>
            <h3 className="kpi-v7-panel-title">基线值</h3>
            <p className="kpi-v7-panel-desc">身份字段只读；编辑值或清空需填写变更原因。</p>
          </div>
          <span className="kpi-v7-panel-count">共 {total} 条基线</span>
        </div>

        <div className="kpi-v7-panel-filters">
          <Select
            allowClear
            aria-label="按版本筛选"
            placeholder="版本：全部"
            style={{ width: 160 }}
            value={versionFilter}
            options={versions.map((item) => ({ value: item.version, label: item.version }))}
            onChange={(value) => {
              setVersionFilter(value);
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
            aria-label="按基线状态筛选"
            placeholder="状态：全部"
            style={{ width: 140 }}
            value={stateFilter}
            options={STATE_OPTIONS}
            onChange={(value) => {
              setStateFilter(value);
              setPage(1);
            }}
          />
          <Input.Search
            allowClear
            aria-label="搜索基线"
            placeholder="搜索对象或指标"
            style={{ width: 240 }}
            onSearch={(value) => {
              setSearch(value.trim());
              setPage(1);
            }}
          />
        </div>

        {optionsError ? <Alert type="warning" showIcon message={optionsError} /> : null}

        {error ? (
          <LoadErrorState
            title="基线加载失败"
            description={error}
            onRetry={() => void loadBaselines()}
            retrying={loading}
          />
        ) : loading && baselines.length === 0 ? (
          <PageSkeleton rows={4} />
        ) : (
          <Table
            rowKey="baseline_id"
            loading={loading}
            columns={columns}
            dataSource={baselines}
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
                  description="未找到符合条件的基线"
                  action={
                    <Button
                      onClick={() => {
                        setVersionFilter(undefined);
                        setUnitFilter(undefined);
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

      <BaselineEditor
        open={editorOpen}
        baseline={editingBaseline}
        saving={saving}
        onClose={() => setEditorOpen(false)}
        onSave={handleSave}
      />
    </div>
  );
}
