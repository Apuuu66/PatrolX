import { Alert, Button, Card, Drawer, Empty, Select, Space, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import type {
  KpiMetricResult,
  KpiObjectResult,
  KpiTaskSummary,
  KpiUnitResultPage,
  MetricStatus,
} from "../api/kpi046";
import type { KpiTag } from "../api/kpi046";
import { listKpiTagOptions, loadKpiTaskResult, loadKpiUnitResult } from "../api/kpi046";

const STATUS_META: Record<MetricStatus, { color: string }> = {
  pass: { color: "green" },
  warn: { color: "gold" },
  fail: { color: "red" },
  not_judged: { color: "purple" },
  no_data: { color: "default" },
  unreliable: { color: "volcano" },
};

const RULE_STATUS_COLOR: Record<string, string> = {
  pass: "green",
  warn: "gold",
  fail: "red",
  skip: "blue",
  error: "default",
  no_data: "default",
};

function thresholdText(metric: KpiMetricResult): string {
  const threshold = metric.worst_sample?.threshold;
  if (!threshold) return "未判定";
  const comparison = threshold.comparison === "below" ? "<" : ">=";
  const values = [
    threshold.warn_value === null || threshold.warn_value === undefined ? null : `warn ${comparison} ${threshold.warn_value}`,
    threshold.fail_value === null || threshold.fail_value === undefined ? null : `fail ${comparison} ${threshold.fail_value}`,
  ].filter(Boolean);
  return values.join(" / ") || "未判定";
}

function EvidenceDrawer({
  metric,
  objectKey,
  onClose,
}: {
  metric: KpiMetricResult;
  objectKey: string;
  onClose: () => void;
}) {
  const sample = metric.worst_sample;
  return (
    <Drawer open title="KPI 指标证据" onClose={onClose} width={560}>
      <div className="kpi046-evidence">
        <Typography.Title level={5} style={{ marginTop: 0 }}>
          {objectKey} / {metric.column_name}
        </Typography.Title>
        <dl className="kpi046-evidence-facts">
          <div>
            <dt>状态</dt>
            <dd>
              <Tag color={STATUS_META[metric.status].color}>{metric.status}</Tag>
            </dd>
          </div>
          <div>
            <dt>最差值</dt>
            <dd data-testid="kpi046-evidence-value">
              {metric.worst_value === null || metric.worst_value === undefined ? "—" : metric.worst_value}
            </dd>
          </div>
          <div>
            <dt>阈值</dt>
            <dd>{thresholdText(metric)}</dd>
          </div>
          <div>
            <dt>采样时间</dt>
            <dd>{sample?.start_time ?? "—"}</dd>
          </div>
          <div>
            <dt>来源文件</dt>
            <dd data-testid="kpi046-evidence-path">{sample?.path ?? "—"}</dd>
          </div>
          <div>
            <dt>数据质量</dt>
            <dd>
              不可靠 {metric.unreliable_rows} 行 / 缺失 {metric.missing_rows} 行
            </dd>
          </div>
        </dl>
        {!sample ? <Alert type="info" showIcon message="该状态没有可展示的最差采样点。" /> : null}
      </div>
    </Drawer>
  );
}

export function TaskKpiResultPage() {
  const { taskId = "" } = useParams();
  const [summary, setSummary] = useState<KpiTaskSummary | null>(null);
  const [unitPage, setUnitPage] = useState<KpiUnitResultPage | null>(null);
  const [selectedUnit, setSelectedUnit] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [unitLoading, setUnitLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unitError, setUnitError] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<{ objectKey: string; metric: KpiMetricResult } | null>(null);
  const [tagOptions, setTagOptions] = useState<KpiTag[]>([]);
  const [tagId, setTagId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setSummary(null);
    setUnitPage(null);
    setSelectedUnit(null);
    loadKpiTaskResult(taskId)
      .then((data) => {
        if (cancelled) return;
        setSummary(data);
        setSelectedUnit((data.units ?? [])[0]?.unit_code ?? null);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "KPI 结果加载失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [taskId]);

  useEffect(() => {
    let cancelled = false;
    listKpiTagOptions()
      .then((data) => {
        if (!cancelled) setTagOptions(data);
      })
      .catch(() => {
        if (!cancelled) setTagOptions([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const loadUnit = useCallback(
    async (unitCode: string, page = 1) => {
      setUnitLoading(true);
      setUnitError(null);
      try {
        const data = await loadKpiUnitResult(taskId, unitCode, {
          page,
          page_size: 10,
          tag_id: tagId || undefined,
        });
        setUnitPage(data);
      } catch (cause) {
        setUnitPage(null);
        setUnitError(cause instanceof Error ? cause.message : "KPI 单元结果加载失败");
      } finally {
        setUnitLoading(false);
      }
    },
    [tagId, taskId],
  );

  useEffect(() => {
    if (!selectedUnit) return;
    void loadUnit(selectedUnit);
  }, [loadUnit, selectedUnit]);

  const objectColumns: ColumnsType<KpiObjectResult> = [
    {
      title: "对象",
      dataIndex: "object_key",
      key: "object_key",
      render: (value: string) => <code>{value}</code>,
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      render: (value: MetricStatus) => <Tag color={STATUS_META[value].color}>{value}</Tag>,
    },
    {
      title: "指标数",
      key: "metric_count",
      render: (_: unknown, object: KpiObjectResult) => (object.metrics ?? []).length,
    },
    {
      title: "指标状态",
      key: "metric_statuses",
      render: (_: unknown, object: KpiObjectResult) => (
        <Space size={4} wrap>
          {(object.metrics ?? []).map((metric) => (
            <span key={metric.column_name}>
              {metric.column_name}{' '}
              <Tag color={STATUS_META[metric.status].color}>{metric.status}</Tag>
            </span>
          ))}
        </Space>
      ),
    },
    {
      title: "最差指标",
      key: "worst_metric",
      render: (_: unknown, object: KpiObjectResult) => {
        const metric = (object.metrics ?? []).find((item) => item.worst_value !== null && item.worst_value !== undefined);
        if (!metric) return "—";
        return (
          <span>
            {metric.column_name} <strong>{metric.worst_value}</strong>
          </span>
        );
      },
    },
    {
      title: "需关注指标",
      key: "attention",
      render: (_: unknown, object: KpiObjectResult) =>
        (object.metrics ?? [])
          .filter((metric) => metric.status === "warn" || metric.status === "fail")
          .map((metric) => metric.column_name)
          .join("、") || "—",
    },
    {
      title: "证据",
      key: "evidence",
      render: (_: unknown, object: KpiObjectResult) => {
        const metric =
          (object.metrics ?? []).find((item) => item.status === "fail") ??
          (object.metrics ?? []).find((item) => item.status === "warn") ??
          (object.metrics ?? [])[0];
        if (!metric) return "—";
        return (
          <Button size="small" onClick={() => setEvidence({ objectKey: object.object_key, metric })}>
            查看证据
          </Button>
        );
      },
    },
  ];

  if (loading) {
    return (
      <main className="page" aria-busy="true">
        <Alert type="info" showIcon message="正在读取 KPI 巡检结果" />
      </main>
    );
  }

  if (error || !summary) {
    return (
      <main className="page">
        <Alert
          type="error"
          showIcon
          data-testid="kpi046-load-error"
          message="KPI 巡检结果加载失败"
          description={error ?? "结果不存在"}
          action={
            <Space>
              <Button onClick={() => window.location.reload()}>重试</Button>
              <Link to={`/tasks/${encodeURIComponent(taskId)}`}>
                <Button type="primary">返回任务详情</Button>
              </Link>
            </Space>
          }
        />
      </main>
    );
  }

  const counts = summary.counts ?? {
    files_matched: 0,
    files_pending_candidate: 0,
    files_format_error: 0,
    files_unrecognized: 0,
    new_candidates: 0,
    new_metrics: 0,
  };
  return (
    <main className="page kpi046-page">
      <div className="page-header">
        <div>
          <Typography.Title level={3}>KPI 巡检结果</Typography.Title>
          <Typography.Text type="secondary">
            任务 {summary.task_id} ｜ 网元类型 {summary.network_element_type} ｜ 生成时间 {summary.generated_at}
          </Typography.Text>
        </div>
        <Space>
          <Tag color={RULE_STATUS_COLOR[summary.rule_status] ?? "default"}>{summary.rule_status}</Tag>
          <Link to={`/tasks/${encodeURIComponent(taskId)}`}>
            <Button>返回任务详情</Button>
          </Link>
        </Space>
      </div>

      {summary.skip_reason ? (
        <Alert type="info" showIcon message={`KPI 状态：${summary.rule_status}`} description={summary.skip_reason} />
      ) : null}

      <section className="kpi046-overview" aria-label="KPI 结果总览">
        <div className="kpi046-stat">
          <span>测量单元</span>
          <strong data-testid="kpi046-unit-count">{(summary.units ?? []).length}</strong>
        </div>
        <div className="kpi046-stat">
          <span>匹配文件</span>
          <strong>{counts.files_matched}</strong>
        </div>
        <div className="kpi046-stat">
          <span>新识别测量单元</span>
          <strong data-testid="kpi046-new-candidates">{counts.new_candidates}</strong>
        </div>
        <div className="kpi046-stat">
          <span>新登记指标</span>
          <strong data-testid="kpi046-new-metrics">{counts.new_metrics}</strong>
        </div>
        <div className="kpi046-stat">
          <span>待确认文件</span>
          <strong>{counts.files_pending_candidate}</strong>
        </div>
        <div className="kpi046-stat">
          <span>格式错误</span>
          <strong>{counts.files_format_error}</strong>
        </div>
        <div className="kpi046-stat">
          <span>无法识别</span>
          <strong>{counts.files_unrecognized}</strong>
        </div>
      </section>

      <section aria-label="测量单元结果">
        <div className="kpi046-unit-list">
          {(summary.units ?? []).map((unit) => (
            <Card
              key={unit.unit_code}
              hoverable
              size="small"
              className={`kpi046-unit-card${selectedUnit === unit.unit_code ? " is-selected" : ""}`}
              onClick={() => setSelectedUnit(unit.unit_code)}
              title={<h2 className="kpi046-unit-title">{unit.name}</h2>}
            >
              <Space direction="vertical" size={4}>
                <Tag color={STATUS_META[unit.status].color}>{unit.status}</Tag>
                <Typography.Text type="secondary">
                  周期 {unit.period_minutes} 分钟 ｜ 判定 {unit.judged_metrics} / 仅展示 {unit.display_only_metrics}
                </Typography.Text>
                <Typography.Text type="secondary">
                  失败对象 {unit.fail_objects} ｜ 告警对象 {unit.warn_objects} ｜ 新指标 {unit.new_metrics}
                </Typography.Text>
              </Space>
            </Card>
          ))}
        </div>
      </section>

      <Card
        size="small"
        title={`对象结果 · ${unitPage?.unit_code ?? selectedUnit ?? ""}`}
        extra={
          <Space wrap>
            <Select
              allowClear
              aria-label="按标签筛选"
              placeholder="全部标签"
              style={{ minWidth: 150 }}
              value={tagId ?? undefined}
              onChange={(value) => setTagId(value ?? null)}
              options={tagOptions.map((tag) => ({ value: tag.tag_id, label: tag.name }))}
            />
            {unitPage ? (
              <Typography.Text type="secondary">
                周期 {unitPage.period_minutes} 分钟 ｜ 共 {unitPage.total} 个对象
              </Typography.Text>
            ) : null}
          </Space>
        }
      >
        {unitError ? <Alert type="error" showIcon message={unitError} /> : null}
        {unitLoading ? <Alert type="info" showIcon message="正在读取单元结果" /> : null}
        {!unitLoading && !unitError && unitPage?.items?.length === 0 ? <Empty description="当前单元没有对象结果" /> : null}
        {!unitLoading && !unitError && unitPage?.items?.length ? (
          <Table
            size="small"
            rowKey="object_key"
            columns={objectColumns}
            dataSource={unitPage.items}
            pagination={{
              current: unitPage.page,
              pageSize: unitPage.page_size,
              total: unitPage.total,
              showSizeChanger: false,
              onChange: (page) => selectedUnit && void loadUnit(selectedUnit, page),
            }}
          />
        ) : null}
      </Card>

      {evidence ? (
        <EvidenceDrawer metric={evidence.metric} objectKey={evidence.objectKey} onClose={() => setEvidence(null)} />
      ) : null}
    </main>
  );
}
