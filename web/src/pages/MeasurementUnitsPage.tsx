import {
  Alert,
  Button,
  Card,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import type { HTMLAttributes } from "react";
import { useCallback, useEffect, useState } from "react";

import type { KpiCandidate, KpiMetric, KpiTag, KpiUnit } from "../api/kpi046";
import {
  confirmKpiCandidate,
  disableKpiUnit,
  enableKpiUnit,
  ignoreKpiCandidate,
  importKpiNameLookup,
  importKpiUnitCatalog,
  listKpiCandidates,
  listKpiThresholdAudits,
  listKpiTagOptions,
  listKpiUnitMetrics,
  listKpiUnits,
  patchKpiMetric,
  patchKpiUnit,
  putKpiThreshold,
  restoreKpiCandidate,
  setKpiMetricTags,
  suggestKpiCandidateUnitCode,
} from "../api/kpi046";
import { useAuth } from "../auth/AuthContext";

const NETWORK_ELEMENT_TYPES = ["UMF", "CSP", "GENERIC"];
const ACTOR_FALLBACK = "local";

const CANDIDATE_STATUS_COLORS: Record<KpiCandidate["status"], string> = {
  pending: "gold",
  confirmed: "green",
  ignored: "default",
};

const UNIT_SOURCE_LABELS: Record<KpiUnit["source"], string> = {
  confirm: "识别确认",
  import: "资源导入",
};

function actorName(username?: string): string {
  return username || ACTOR_FALLBACK;
}

function thresholdText(metric: KpiMetric): string {
  const threshold = metric.threshold;
  if (!threshold) return "未判定";
  const direction = threshold.comparison === "below" ? "低于" : "高于";
  const parts = [];
  if (threshold.warn_value !== null && threshold.warn_value !== undefined) parts.push(`warn>=${threshold.warn_value}`);
  if (threshold.fail_value !== null && threshold.fail_value !== undefined) parts.push(`fail>=${threshold.fail_value}`);
  return `${direction} ${parts.join(" ") || "待补值"}`;
}

function actionError(cause: unknown, fallback: string): string {
  return cause instanceof Error ? cause.message : fallback;
}

type CandidateConfirmState = {
  candidate: KpiCandidate;
  mode: "create" | "merge";
  unitCode: string;
  nameZh: string | null;
  nameEn: string;
  networkElementTypes: string[];
  mergeUnitId: string | null;
};

type UnitEditState = {
  unit: KpiUnit;
  nameZh: string | null;
  nameEn: string;
  aliases: string;
  networkElementTypes: string[];
};

type TagState = {
  metric: KpiMetric;
  tagIds: string[];
};

type ThresholdState = {
  metric: KpiMetric;
  comparison: "above" | "below";
  warnValue: number | null;
  failValue: number | null;
};

type ImportKind = "unit_catalog" | "name_lookup";

type ImportState = {
  kind: ImportKind;
  file: File | null;
  result: import("../api/kpi046").KpiImportPreviewResult | null;
};

export function MeasurementUnitsPage() {
  const { user, canWrite } = useAuth();
  const [candidateStatus, setCandidateStatus] = useState<"pending" | "confirmed" | "ignored">("pending");
  const [candidateNeType, setCandidateNeType] = useState<string | undefined>();
  const [candidateKeyword, setCandidateKeyword] = useState("");
  const [unitKeyword, setUnitKeyword] = useState("");
  const [unitNeType, setUnitNeType] = useState<string | undefined>();
  const [unitEnabled, setUnitEnabled] = useState<"all" | "enabled" | "disabled">("all");
  const [candidatePage, setCandidatePage] = useState<{ items: KpiCandidate[]; total: number } | null>(null);
  const [unitPage, setUnitPage] = useState<{ items: KpiUnit[]; total: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionSaving, setActionSaving] = useState(false);
  const [confirmState, setConfirmState] = useState<CandidateConfirmState | null>(null);
  const [unitEdit, setUnitEdit] = useState<UnitEditState | null>(null);
  const [metrics, setMetrics] = useState<KpiMetric[] | null>(null);
  const [metricsUnit, setMetricsUnit] = useState<KpiUnit | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const [thresholdState, setThresholdState] = useState<ThresholdState | null>(null);
  const [tagOptions, setTagOptions] = useState<KpiTag[]>([]);
  const [tagState, setTagState] = useState<TagState | null>(null);
  const [auditMetric, setAuditMetric] = useState<KpiMetric | null>(null);
  const [audits, setAudits] = useState<import("../api/kpi046").KpiThresholdAudit[] | null>(null);
  const [importState, setImportState] = useState<ImportState | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [candidates, units] = await Promise.all([
        listKpiCandidates({
          status: candidateStatus,
          network_element_type: candidateNeType,
          keyword: candidateKeyword || undefined,
          page: 1,
          page_size: 50,
        }),
        listKpiUnits({
          keyword: unitKeyword || undefined,
          network_element_type: unitNeType,
          enabled: unitEnabled === "all" ? undefined : unitEnabled === "enabled",
          page: 1,
          page_size: 50,
        }),
      ]);
      setCandidatePage({ items: candidates.items, total: candidates.total });
      setUnitPage({ items: units.items, total: units.total });
    } catch (cause) {
      setError(actionError(cause, "KPI 测量单元数据加载失败"));
    } finally {
      setLoading(false);
    }
  }, [candidateKeyword, candidateNeType, candidateStatus, unitEnabled, unitKeyword, unitNeType]);

  useEffect(() => {
    void load();
  }, [load]);

  const openConfirmCreate = async (candidate: KpiCandidate) => {
    setConfirmState({
      candidate,
      mode: "create",
      unitCode: "",
      nameZh: null,
      nameEn: candidate.display_name,
      networkElementTypes: [],
      mergeUnitId: null,
    });
    try {
      const unitCode = await suggestKpiCandidateUnitCode(candidate.name_norm);
      setConfirmState((state) => (state && state.candidate.name_norm === candidate.name_norm ? { ...state, unitCode } : state));
    } catch (cause) {
      setError(actionError(cause, "建议编码加载失败"));
    }
  };

  const runAction = async (work: () => Promise<unknown>, fallback: string) => {
    setActionSaving(true);
    setError(null);
    try {
      await work();
      await load();
    } catch (cause) {
      setError(actionError(cause, fallback));
    } finally {
      setActionSaving(false);
    }
  };

  const confirmCandidate = async () => {
    if (!confirmState) return;
    const body =
      confirmState.mode === "create"
        ? {
            mode: "create" as const,
            unit_code: confirmState.unitCode.trim(),
            name_zh: confirmState.nameZh?.trim() || null,
            name_en: confirmState.nameEn.trim(),
            network_element_types: confirmState.networkElementTypes,
            actor: actorName(user?.username),
          }
        : {
            mode: "merge" as const,
            unit_id: confirmState.mergeUnitId ?? "",
            actor: actorName(user?.username),
          };
    await runAction(() => confirmKpiCandidate(confirmState.candidate.name_norm, body), "候选确认失败");
    setConfirmState(null);
  };

  const openMetrics = async (unit: KpiUnit) => {
    setMetricsUnit(unit);
    setMetrics(null);
    setMetricsLoading(true);
    try {
      const options = await listKpiTagOptions();
      setTagOptions(options);
    } catch {
      setTagOptions([]);
    }
    try {
      const data = await listKpiUnitMetrics(unit.unit_id, { page: 1, page_size: 200 });
      setMetrics(data.items);
    } catch (cause) {
      setError(actionError(cause, "KPI 指标加载失败"));
      setMetrics([]);
    } finally {
      setMetricsLoading(false);
    }
  };

  const openAudits = async (metric: KpiMetric) => {
    setAuditMetric(metric);
    setAudits(null);
    try {
      const data = await listKpiThresholdAudits(metric.metric_id, { page: 1, page_size: 50 });
      setAudits(data.items);
    } catch (cause) {
      setError(actionError(cause, "KPI 阈值审计加载失败"));
      setAudits([]);
    }
  };

  const saveMetricTags = async () => {
    if (!tagState) return;
    await runAction(
      () =>
        setKpiMetricTags(tagState.metric.metric_id, {
          tag_ids: tagState.tagIds,
          actor: actorName(user?.username),
        }),
      "指标标签保存失败",
    );
    if (metricsUnit) await openMetrics(metricsUnit);
    setTagState(null);
  };

  const saveThreshold = async () => {
    if (!thresholdState) return;
    await runAction(
      () =>
        putKpiThreshold(thresholdState.metric.metric_id, {
          comparison: thresholdState.comparison,
          warn_value: thresholdState.warnValue,
          fail_value: thresholdState.failValue,
          actor: actorName(user?.username),
        }),
      "阈值保存失败",
    );
    if (metricsUnit) await openMetrics(metricsUnit);
    setThresholdState(null);
  };

  const toggleMetricIgnored = async (metric: KpiMetric) => {
    await runAction(
      () =>
        patchKpiMetric(metric.metric_id, {
          ignored: !metric.ignored,
          display_name: metric.display_name,
          actor: actorName(user?.username),
        }),
      "指标更新失败",
    );
    if (metricsUnit) await openMetrics(metricsUnit);
  };

  const toggleMetricKey = async (metric: KpiMetric) => {
    await runAction(
      () =>
        patchKpiMetric(metric.metric_id, {
          key: !metric.key,
          display_name: metric.display_name,
          actor: actorName(user?.username),
        }),
      "关键指标更新失败",
    );
    if (metricsUnit) await openMetrics(metricsUnit);
  };

  const saveUnit = async () => {
    if (!unitEdit) return;
    await runAction(
      () =>
        patchKpiUnit(unitEdit.unit.unit_id, {
          name_zh: unitEdit.nameZh?.trim() || null,
          name_en: unitEdit.nameEn.trim(),
          aliases: unitEdit.aliases
            .split(/[,，]/)
            .map((item) => item.trim())
            .filter(Boolean),
          network_element_types: unitEdit.networkElementTypes,
          actor: actorName(user?.username),
        }),
      "测量单元更新失败",
    );
    setUnitEdit(null);
  };

  const runImport = async (mode: "preview" | "commit") => {
    if (!importState?.file) return;
    await runAction(
      () =>
        importState.kind === "unit_catalog"
          ? importKpiUnitCatalog(importState.file as File, mode, actorName(user?.username))
          : importKpiNameLookup(importState.file as File, mode, actorName(user?.username)),
      "资源导入失败",
    );
    setImportState(null);
  };

  const candidateColumns: ColumnsType<KpiCandidate> = [
    {
      title: "测量单元名称",
      dataIndex: "display_name",
      key: "display_name",
      render: (value: string, row) => (
        <div>
          <Typography.Text strong>{value}</Typography.Text>
          <div className="muted-code">{row.name_norm}</div>
        </div>
      ),
    },
    {
      title: "归属网元类型",
      dataIndex: "network_element_types",
      key: "network_element_types",
      render: (values: string[]) => values.map((value) => <Tag key={value}>{value}</Tag>),
    },
    { title: "出现次数", dataIndex: "occurrence_count", key: "occurrence_count", render: (value: number) => `${value} 次` },
    { title: "首次出现", dataIndex: "first_seen_at", key: "first_seen_at" },
    { title: "最近出现", dataIndex: "last_seen_at", key: "last_seen_at" },
    {
      title: "示例文件",
      dataIndex: "example_path",
      key: "example_path",
      render: (value: string | null) => <Typography.Text code>{value ?? "—"}</Typography.Text>,
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      render: (value: KpiCandidate["status"]) => <Tag color={CANDIDATE_STATUS_COLORS[value]}>{value}</Tag>,
    },
    {
      title: "操作",
      key: "actions",
      render: (_: unknown, row: KpiCandidate) => {
        if (!canWrite) return <span className="muted">只读</span>;
        if (row.status === "pending") {
          return (
            <Space size={4} wrap>
              <Button size="small" type="primary" onClick={() => void openConfirmCreate(row)}>
                确认为新单元
              </Button>
              <Button
                size="small"
                onClick={() =>
                  setConfirmState({
                    candidate: row,
                    mode: "merge",
                    unitCode: "",
                    nameZh: null,
                    nameEn: row.display_name,
                    networkElementTypes: [],
                    mergeUnitId: null,
                  })
                }
              >
                归入已有
              </Button>
              <Button size="small" danger onClick={() => void runAction(() => ignoreKpiCandidate(row.name_norm, actorName(user?.username)), "候选忽略失败")}>
                忽略
              </Button>
            </Space>
          );
        }
        if (row.status === "ignored") {
          return (
            <Button size="small" onClick={() => void runAction(() => restoreKpiCandidate(row.name_norm, actorName(user?.username)), "候选恢复失败")}>
              恢复
            </Button>
          );
        }
        return <span className="muted">已确认</span>;
      },
    },
  ];

  const unitColumns: ColumnsType<KpiUnit> = [
    {
      title: "单元编码",
      dataIndex: "unit_code",
      key: "unit_code",
      render: (value: string) => <Typography.Text code>{value}</Typography.Text>,
    },
    {
      title: "名称",
      key: "name",
      render: (_: unknown, row: KpiUnit) => (
        <div>
          <Typography.Text strong>{row.name_en}</Typography.Text>
          <div className="muted">{row.name_zh ?? "—"}</div>
        </div>
      ),
    },
    {
      title: "归属网元类型",
      dataIndex: "network_element_types",
      key: "network_element_types",
      render: (values: string[]) => values.map((value) => <Tag key={value}>{value}</Tag>),
    },
    {
      title: "指标",
      key: "metrics",
      render: (_: unknown, row: KpiUnit) => `${row.metric_count} 个 · 判定 ${row.judged_metric_count}`,
    },
    { title: "版本", dataIndex: "revision", key: "revision", render: (value: number) => `v${value}` },
    { title: "来源", dataIndex: "source", key: "source", render: (value: KpiUnit["source"]) => UNIT_SOURCE_LABELS[value] ?? value },
    { title: "最近更新", dataIndex: "updated_at", key: "updated_at" },
    {
      title: "操作",
      key: "actions",
      render: (_: unknown, row: KpiUnit) => (
        <Space size={4} wrap>
          <Button size="small" onClick={() => void openMetrics(row)}>
            指标
          </Button>
          {canWrite ? (
            <>
              <Button
                size="small"
                onClick={() =>
                  setUnitEdit({
                    unit: row,
                    nameZh: row.name_zh ?? null,
                    nameEn: row.name_en ?? null,
                    aliases: (row.aliases ?? []).map((item) => item.name_raw).join(", "),
                    networkElementTypes: row.network_element_types,
                  })
                }
              >
                编辑
              </Button>
              <Button
                size="small"
                danger={row.enabled}
                disabled={actionSaving}
                onClick={() =>
                  void runAction(
                    () => (row.enabled ? disableKpiUnit(row.unit_id, actorName(user?.username)) : enableKpiUnit(row.unit_id, actorName(user?.username))),
                    row.enabled ? "测量单元停用失败" : "测量单元启用失败",
                  )
                }
              >
                {row.enabled ? "停用" : "启用"}
              </Button>
            </>
          ) : null}
        </Space>
      ),
    },
  ];

  const metricColumns: ColumnsType<KpiMetric> = [
    { title: "指标列", dataIndex: "column_name", key: "column_name" },
    { title: "中文名", dataIndex: "name_zh", key: "name_zh", render: (value: string | null) => value ?? "—" },
    { title: "单位", dataIndex: "unit_text", key: "unit_text", render: (value: string | null) => value ?? "—" },
    { title: "阈值", key: "threshold", render: (_: unknown, row: KpiMetric) => thresholdText(row) },
    {
      title: "关键",
      key: "key_metric",
      width: 84,
      render: (_: unknown, row: KpiMetric) =>
        row.key ? <Tag color="gold">关键</Tag> : <Tag>普通</Tag>,
    },
    {
          title: "标签",
          dataIndex: "tags",
          key: "tags",
          render: (values: KpiTag[]) => values.map((value) => <Tag key={value.tag_id} color={value.color ?? undefined}>{value.name}</Tag>),
        },
    {
      title: "操作",
      key: "actions",
      render: (_: unknown, row: KpiMetric) => (
        <Space size={4} wrap>
          <Button size="small" onClick={() => setThresholdState({
            metric: row,
            comparison: row.threshold?.comparison ?? "above",
            warnValue: row.threshold?.warn_value ?? null,
            failValue: row.threshold?.fail_value ?? null,
          })}>
            阈值
          </Button>
          <Button size="small" onClick={() => setTagState({ metric: row, tagIds: row.tags?.map((tag) => tag.tag_id) ?? [] })}>
            标签
          </Button>
          <Button size="small" onClick={() => void openAudits(row)}>
            审计
          </Button>
          {canWrite ? (
            <Button size="small" disabled={actionSaving} onClick={() => void toggleMetricKey(row)}>
              {row.key ? "取消关键" : "标记关键"}
            </Button>
          ) : null}
          {canWrite ? (
            <Button size="small" onClick={() => void toggleMetricIgnored(row)}>
              {row.ignored ? "恢复" : "忽略"}
            </Button>
          ) : null}
        </Space>
      ),
    },
  ];

  const enabledCount = unitPage?.items.filter((unit) => unit.enabled).length ?? 0;

  return (
    <main className="page kpi046-page">
      <div className="page-header">
        <div>
          <Typography.Title level={3} style={{ marginBottom: 4 }}>
            测量单元
          </Typography.Title>
          <Typography.Text type="secondary">
            全局基础数据可归属多个网元类型；任务只使用已确认、已启用且归属相符的单元。
          </Typography.Text>
        </div>
        <Space>
          {canWrite ? (
            <Button onClick={() => setImportState({ kind: "unit_catalog", file: null, result: null })}>导入资源目录</Button>
          ) : null}
          <Button onClick={() => void load()}>刷新</Button>
          <Tag color={canWrite ? "blue" : "default"}>{canWrite ? "管理员" : "只读"}</Tag>
        </Space>
      </div>

      {error ? <Alert type="error" showIcon message="操作失败" description={error} className="kpi046-alert" /> : null}

      <section className="kpi046-overview" aria-label="测量单元总览">
        <div className="kpi046-stat">
          <span>已确认测量单元</span>
          <strong data-testid="kpi046-unit-total">{unitPage?.total ?? 0}</strong>
        </div>
        <div className="kpi046-stat">
          <span>已启用</span>
          <strong data-testid="kpi046-unit-enabled">{enabledCount}</strong>
        </div>
        <div className="kpi046-stat">
          <span>当前候选</span>
          <strong data-testid="kpi046-pending-total">{candidatePage?.total ?? 0}</strong>
        </div>
        <div className="kpi046-stat">
          <span>重复识别去重</span>
          <strong>按名称唯一</strong>
        </div>
      </section>

      <Card
        className="kpi046-card"
        title="测量单元基础数据"
        extra={
          <Space wrap>
            <Select
              aria-label="候选状态"
              value={candidateStatus}
              style={{ width: 130 }}
              onChange={(value) => setCandidateStatus(value)}
              options={[
                { value: "pending", label: "待确认" },
                { value: "confirmed", label: "已确认" },
                { value: "ignored", label: "已忽略" },
              ]}
            />
            <Select
              allowClear
              placeholder="全部网元类型"
              style={{ width: 160 }}
              value={candidateNeType}
              onChange={(value) => setCandidateNeType(value)}
              options={NETWORK_ELEMENT_TYPES.map((value) => ({ value, label: value }))}
            />
            <Input.Search
              allowClear
              placeholder="搜索候选名称"
              className="kpi046-search"
              onSearch={(value) => setCandidateKeyword(value.trim())}
            />
          </Space>
        }
      >
        <Table<KpiCandidate>
          rowKey="name_norm"
          size="small"
          loading={loading}
          pagination={{ pageSize: 10, hideOnSinglePage: true }}
          dataSource={candidatePage?.items ?? []}
          columns={candidateColumns}
          onRow={() => ({ "data-testid": "kpi046-candidate-row" }) as HTMLAttributes<HTMLTableRowElement>}
        />
      </Card>

      <Card
        className="kpi046-card"
        title="全部测量单元"
        extra={
          <Space wrap>
            <Select
              allowClear
              placeholder="全部网元类型"
              style={{ width: 160 }}
              value={unitNeType}
              onChange={(value) => setUnitNeType(value)}
              options={NETWORK_ELEMENT_TYPES.map((value) => ({ value, label: value }))}
            />
            <Select
              value={unitEnabled}
              style={{ width: 110 }}
              onChange={(value) => setUnitEnabled(value)}
              options={[
                { value: "all", label: "全部状态" },
                { value: "enabled", label: "已启用" },
                { value: "disabled", label: "已停用" },
              ]}
            />
            <Input.Search
              allowClear
              placeholder="搜索编码或名称"
              className="kpi046-search"
              onSearch={(value) => setUnitKeyword(value.trim())}
            />
          </Space>
        }
      >
        <Table<KpiUnit>
          rowKey="unit_id"
          size="small"
          loading={loading}
          pagination={{ pageSize: 10, hideOnSinglePage: true }}
          dataSource={unitPage?.items ?? []}
          columns={unitColumns}
          onRow={(record) => ({ "data-testid": `kpi046-unit-row-${record.unit_id}` }) as HTMLAttributes<HTMLTableRowElement>}
          locale={{ emptyText: <Empty description="暂无测量单元，请导入资源目录或确认任务候选" /> }}
        />
      </Card>

      <Modal
        open={!!confirmState}
        title="确认测量单元"
        onCancel={() => setConfirmState(null)}
        onOk={() => void confirmCandidate()}
        okText="确认并启用"
        okButtonProps={{ disabled: !confirmState || (confirmState.mode === "create" && (!confirmState.unitCode || !confirmState.nameEn || confirmState.networkElementTypes.length === 0)) || (confirmState.mode === "merge" && !confirmState.mergeUnitId) }}
        confirmLoading={actionSaving}
      >
        {confirmState ? (
          <Form layout="vertical">
            <Typography.Paragraph type="secondary">
              来源名称：{confirmState.candidate.display_name}
              <br />
              示例文件：{confirmState.candidate.example_path ?? "—"}
            </Typography.Paragraph>
            <Space className="kpi046-confirm-mode" size={8}>
              <Button type={confirmState.mode === "create" ? "primary" : "default"} onClick={() => setConfirmState({ ...confirmState, mode: "create" })}>
                新建测量单元
              </Button>
              <Button type={confirmState.mode === "merge" ? "primary" : "default"} onClick={() => setConfirmState({ ...confirmState, mode: "merge" })}>
                归入已有测量单元
              </Button>
            </Space>
            {confirmState.mode === "create" ? (
              <>
                <Form.Item label="单元编码" required>
                  <Typography.Text code data-testid="kpi046-suggested-code">
                    {confirmState.unitCode || "加载中…"}
                  </Typography.Text>
                </Form.Item>
                <Form.Item label="中文名">
                  <Input value={confirmState.nameZh ?? ""} onChange={(event) => setConfirmState({ ...confirmState, nameZh: event.target.value })} allowClear />
                </Form.Item>
                <Form.Item label="英文名" required>
                  <Input value={confirmState.nameEn} onChange={(event) => setConfirmState({ ...confirmState, nameEn: event.target.value })} />
                </Form.Item>
                <Form.Item label="归属网元类型" required>
                  <Select
                    aria-label="归属网元类型"
                    mode="multiple"
                    value={confirmState.networkElementTypes}
                    onChange={(value) => setConfirmState({ ...confirmState, networkElementTypes: value })}
                    options={NETWORK_ELEMENT_TYPES.map((value) => ({ value, label: value }))}
                  />
                </Form.Item>
              </>
            ) : (
              <Form.Item label="归入已有单元" required>
                <Select
                  showSearch
                  value={confirmState.mergeUnitId}
                  onChange={(value) => setConfirmState({ ...confirmState, mergeUnitId: value })}
                  options={(unitPage?.items ?? []).map((unit) => ({ value: unit.unit_id, label: `${unit.name_en} (${unit.unit_code})` }))}
                />
              </Form.Item>
            )}
          </Form>
        ) : null}
      </Modal>

      <Modal
        open={!!unitEdit}
        title="编辑测量单元"
        onCancel={() => setUnitEdit(null)}
        onOk={() => void saveUnit()}
        okText="保存单元"
        okButtonProps={{ disabled: !unitEdit || !unitEdit.nameEn || unitEdit.networkElementTypes.length === 0 }}
        confirmLoading={actionSaving}
      >
        {unitEdit ? (
          <Form layout="vertical">
            <Form.Item label="单元编码">
              <Typography.Text code>{unitEdit.unit.unit_code}</Typography.Text>
            </Form.Item>
            <Form.Item label="中文名">
              <Input value={unitEdit.nameZh ?? ""} onChange={(event) => setUnitEdit({ ...unitEdit, nameZh: event.target.value })} allowClear />
            </Form.Item>
            <Form.Item label="英文名" required>
              <Input value={unitEdit.nameEn} onChange={(event) => setUnitEdit({ ...unitEdit, nameEn: event.target.value })} />
            </Form.Item>
            <Form.Item label="别名">
              <Input aria-label="别名" value={unitEdit.aliases} onChange={(event) => setUnitEdit({ ...unitEdit, aliases: event.target.value })} />
            </Form.Item>
            <Form.Item label="归属网元类型" required>
              <Select
                aria-label="归属网元类型"
                mode="multiple"
                value={unitEdit.networkElementTypes}
                onChange={(value) => setUnitEdit({ ...unitEdit, networkElementTypes: value })}
                options={NETWORK_ELEMENT_TYPES.map((value) => ({ value, label: value }))}
              />
            </Form.Item>
          </Form>
        ) : null}
      </Modal>

      <Drawer
        open={!!metricsUnit}
        title={metricsUnit ? `${metricsUnit.name_en} · 指标` : "测量单元指标"}
        width={860}
        onClose={() => setMetricsUnit(null)}
      >
        <Table<KpiMetric>
          rowKey="metric_id"
          size="small"
          loading={metricsLoading}
          pagination={{ pageSize: 10, hideOnSinglePage: true }}
          dataSource={metrics ?? []}
          columns={metricColumns}
          onRow={(record) => ({ "data-testid": `kpi046-metric-row-${record.metric_id}` }) as HTMLAttributes<HTMLTableRowElement>}
        />
      </Drawer>

      <Modal
        open={!!tagState}
        title={`维护指标标签 · ${tagState?.metric.column_name ?? ""}`}
        okText="保存标签"
        cancelText="取消"
        confirmLoading={actionSaving}
        onOk={() => void saveMetricTags()}
        onCancel={() => setTagState(null)}
      >
        {tagState ? (
          <Select
            aria-label="指标标签"
            mode="multiple"
            allowClear
            style={{ width: "100%" }}
            value={tagState.tagIds}
            onChange={(values) => setTagState({ ...tagState, tagIds: values })}
            options={tagOptions.map((tag) => ({ value: tag.tag_id, label: tag.name }))}
          />
        ) : null}
      </Modal>

      <Modal
        open={!!thresholdState}
        title={`设置阈值 · ${thresholdState?.metric.column_name ?? ""}`}
        onCancel={() => setThresholdState(null)}
        onOk={() => void saveThreshold()}
        okText="保存阈值"
        okButtonProps={{ disabled: !thresholdState || (thresholdState.warnValue === null && thresholdState.failValue === null) }}
      >
        {thresholdState ? (
          <Form layout="vertical">
            <Form.Item label="比较方向">
              <Select
                value={thresholdState.comparison}
                onChange={(value) => setThresholdState({ ...thresholdState, comparison: value })}
                options={[
                  { value: "above", label: "高于（超限告警/失败）" },
                  { value: "below", label: "低于（下限告警/失败）" },
                ]}
              />
            </Form.Item>
            <Form.Item label="告警值">
              <InputNumber
                style={{ width: "100%" }}
                min={0}
                aria-label="告警值"
                value={thresholdState.warnValue}
                onChange={(value) => setThresholdState({ ...thresholdState, warnValue: value })}
              />
            </Form.Item>
            <Form.Item label="失败值">
              <InputNumber
                style={{ width: "100%" }}
                min={0}
                aria-label="失败值"
                value={thresholdState.failValue}
                onChange={(value) => setThresholdState({ ...thresholdState, failValue: value })}
              />
            </Form.Item>
            <Typography.Text type="secondary">告警值和失败值至少填一项；只填一项时该档位生效。</Typography.Text>
          </Form>
        ) : null}
      </Modal>

      <Modal open={!!auditMetric} title={`阈值审计 · ${auditMetric?.column_name ?? ""}`} footer={null} onCancel={() => setAuditMetric(null)}>
        <Table
          rowKey="audit_id"
          size="small"
          pagination={false}
          dataSource={audits ?? []}
          columns={[
            { title: "时间", dataIndex: "created_at", key: "created_at" },
            { title: "操作人", dataIndex: "actor", key: "actor" },
            { title: "变更前", dataIndex: "before", key: "before", render: (value: unknown) => (value ? JSON.stringify(value) : "—") },
            { title: "变更后", dataIndex: "after", key: "after", render: (value: unknown) => (value ? JSON.stringify(value) : "—") },
          ]}
        />
      </Modal>

      <Modal
        open={!!importState}
        title={importState?.kind === "unit_catalog" ? "导入测量单元资源目录" : "导入指标名称对照表"}
        onCancel={() => setImportState(null)}
        footer={
          importState?.file ? (
            <Space>
              <Button onClick={() => void runImport("preview")}>预览</Button>
              <Button type="primary" onClick={() => void runImport("commit")}>提交</Button>
            </Space>
          ) : null
        }
      >
        {importState ? (
          <Form layout="vertical">
            <Form.Item label="导入类型">
              <Select
                value={importState.kind}
                onChange={(value) => setImportState({ ...importState, kind: value, file: null, result: null })}
                options={[
                  { value: "unit_catalog", label: "测量单元资源目录" },
                  { value: "name_lookup", label: "指标名称对照表" },
                ]}
              />
            </Form.Item>
            <Upload.Dragger
              maxCount={1}
              beforeUpload={(file) => {
                setImportState({ ...importState, file, result: null });
                return false;
              }}
              onRemove={() => setImportState({ ...importState, file: null, result: null })}
            >
              点击或拖拽 CSV 文件
            </Upload.Dragger>
            {importState.result ? (
              <Alert
                type={importState.result.status === "ok" ? "success" : "error"}
                message={importState.result.status}
                description={JSON.stringify(importState.result.rows)}
              />
            ) : null}
          </Form>
        ) : null}
      </Modal>
    </main>
  );
}
