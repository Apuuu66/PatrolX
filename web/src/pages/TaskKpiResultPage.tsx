import { Alert, Button, Empty } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import type {
  KpiEvidenceV8,
  KpiMetricResultV8,
  KpiTaskComparisonV8,
  KpiTaskResultV8,
} from "../api/kpiV8";
import { compareKpiTaskResultsV8, getKpiEvidenceV8, getKpiTaskResultV8 } from "../api/kpiV8";

type PageStatus = "loading" | "ready" | "error";

const STATUS_LABELS: Record<KpiMetricResultV8["judgment"]["status"], string> = {
  pass: "通过",
  warn: "告警",
  fail: "失败",
  not_evaluated: "未判定",
};

const STATUS_CLASS: Record<KpiMetricResultV8["judgment"]["status"], string> = {
  pass: "is-pass",
  warn: "is-warn",
  fail: "is-fail",
  not_evaluated: "is-missing",
};

function statusOrder(metric: KpiMetricResultV8): number {
  if (metric.judgment.need_action) {
    return metric.judgment.status === "fail" ? 0 : 1;
  }
  if (metric.judgment.status === "pass") return 2;
  return 3;
}

function statusLabel(metric: KpiMetricResultV8): string {
  if (metric.data_status === "config_conflict") return "冲突";
  if (metric.judgment.status === "not_evaluated") return "缺失";
  return STATUS_LABELS[metric.judgment.status];
}

function qualityLabel(metric: KpiMetricResultV8): string {
  if (metric.data_status === "config_conflict") return "配置冲突";
  if (metric.data_status === "no_data") return `缺失 ${metric.quality.missing_rows} 行`;
  if (metric.data_status === "partial_data") return `部分数据 · 缺失 ${metric.quality.missing_rows} 行`;
  return `${metric.quality.reliable_rows} / ${metric.quality.total_rows} 有效行`;
}

function judgmentDetail(metric: KpiMetricResultV8): string {
  const baseline = metric.judgment.baseline_source === "none" ? "无基线" : "基线已匹配";
  const threshold = metric.judgment.threshold_source === "none" ? "无阈值" : "阈值已匹配";
  const sustained =
    metric.judgment.sustained_points < metric.judgment.sustained_required
      ? `连续 ${metric.judgment.sustained_points}/${metric.judgment.sustained_required} 点`
      : "满足持续条件";
  return `${threshold} · ${baseline} · ${sustained}`;
}

function formatTimestamp(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat("zh-CN", {
        timeZone: "Asia/Shanghai",
        dateStyle: "short",
        timeStyle: "short",
        hour12: false,
      }).format(date);
}

function EvidenceDrawer({
  metric,
  onClose,
  taskId,
}: {
  metric: KpiMetricResultV8;
  onClose: () => void;
  taskId: string;
}) {
  const [evidence, setEvidence] = useState<KpiEvidenceV8 | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setEvidence(null);
    setError(null);
    getKpiEvidenceV8(taskId, metric.unit_id, metric.source_column_key, metric.object_key)
      .then((data) => {
        if (!cancelled) setEvidence(data);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "证据读取失败");
      });
    return () => {
      cancelled = true;
    };
  }, [metric]);

  return (
    <aside className="kpi-v8-evidence" role="dialog" aria-modal="false" aria-label="指标证据">
      <header>
        <div>
          <strong>{`${metric.object_name} / ${metric.source_column_key}`}</strong>
          <span className="kpi-v8-muted">证据按需加载，不做批量预取</span>
        </div>
        <Button size="small" onClick={onClose}>
          关闭证据
        </Button>
      </header>
      {error ? <Alert type="error" showIcon message={error} /> : null}
      {!error && !evidence ? <p className="kpi-v8-muted">正在读取证据…</p> : null}
      {evidence ? (
        <>
          <p data-testid="kpi-v8-evidence-path">{evidence.file_path}</p>
          <dl className="kpi-v8-evidence-facts">
            <div>
              <dt>评估周期</dt>
              <dd>{evidence.evaluated_period}</dd>
            </div>
            <div>
              <dt>文件</dt>
              <dd>{evidence.file_path}</dd>
            </div>
          </dl>
          <ul>
            {evidence.points.map((point) => (
              <li key={point.timestamp}>
                <span>{formatTimestamp(point.timestamp)}</span>
                <strong>{point.value === null || point.value === undefined ? "—" : point.value}</strong>
                <span className="kpi-v8-muted">{point.reliability || point.cause || ""}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </aside>
  );
}

function ComparisonDrawer({
  metric,
  onClose,
  taskId,
}: {
  metric: KpiMetricResultV8;
  onClose: () => void;
  taskId: string;
}) {
  const [comparison, setComparison] = useState<KpiTaskComparisonV8 | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setComparison(null);
    setError(null);
    compareKpiTaskResultsV8(taskId, {
      unit_id: metric.unit_id,
      source_column_key: metric.source_column_key,
      object_key: metric.object_key,
      limit: 5,
    })
      .then((data) => {
        if (!cancelled) setComparison(data);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "跨任务对比读取失败");
      });
    return () => {
      cancelled = true;
    };
  }, [metric, taskId]);

  const stateLabel = (state: KpiTaskComparisonV8["items"][number]["state"]): string => {
    if (state === "available") return "可对比";
    if (state === "cleaned") return "已清理";
    return "任务不存在";
  };

  return (
    <aside className="kpi-v8-evidence" role="dialog" aria-modal="false" aria-label="跨任务对比">
      <header>
        <div>
          <strong>{`${metric.object_name} / ${metric.source_column_key}`}</strong>
          <span className="kpi-v8-muted">只读取保留任务快照，不新增长期对比表</span>
        </div>
        <Button size="small" onClick={onClose}>
          关闭对比
        </Button>
      </header>
      {error ? <Alert type="error" showIcon message={error} /> : null}
      {!error && !comparison ? <p className="kpi-v8-muted">正在读取最近任务对比…</p> : null}
      {comparison ? (
        <ul className="kpi-v8-comparison-list">
          {comparison.items.map((item) => (
            <li key={item.task_id} data-testid="kpi-v8-comparison-row">
              <strong>{item.task_id}</strong>
              <span>{item.state === "available" && item.value !== null && item.value !== undefined ? String(item.value) : "—"}</span>
              <span className={`kpi-v8-status ${item.state === "cleaned" ? "is-missing" : item.need_action ? "is-fail" : "is-pass"}`}>
                {stateLabel(item.state)}
              </span>
              <span className="kpi-v8-muted">
                {item.state === "available" && item.generated_at
                  ? formatTimestamp(item.generated_at)
                  : item.state === "cleaned"
                    ? "任务派生数据已清理"
                    : "快照不可用"}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </aside>
  );
}

export function TaskKpiResultPage() {
  const { taskId } = useParams();
  const [result, setResult] = useState<KpiTaskResultV8 | null>(null);
  const [status, setStatus] = useState<PageStatus>("loading");
  const [error, setError] = useState<string | null>(null);
  const [inspected, setInspected] = useState<KpiMetricResultV8 | null>(null);
  const [compared, setCompared] = useState<KpiMetricResultV8 | null>(null);

  const load = useCallback(async () => {
    setStatus("loading");
    setError(null);
    setInspected(null);
    try {
      if (!taskId) throw new Error("缺少任务 ID");
      setResult(await getKpiTaskResultV8(taskId));
      setStatus("ready");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "KPI 结果加载失败");
      setStatus("error");
    }
  }, [taskId]);

  useEffect(() => {
    void load();
  }, [load]);

  const metrics = useMemo(() => {
    if (!result) return [];
    return result.units.flatMap((unit) =>
      unit.metrics.map((metric) => ({ ...metric, unitName: unit.name_zh })),
    );
  }, [result]);

  const sortedMetrics = useMemo(
    () => [...metrics].sort((left, right) => statusOrder(left) - statusOrder(right)),
    [metrics],
  );

  if (status === "loading") {
    return (
      <main className="kpi-v8-page" aria-busy="true">
        <Alert type="info" showIcon message="正在读取 v8 KPI 结果" />
      </main>
    );
  }

  if (status === "error") {
    return (
      <main className="kpi-v8-page">
        <section className="kpi-v8-state-card" role="alert">
          <h2>KPI 结果加载失败</h2>
          <p>{error}</p>
          <div className="kpi-v8-actions">
            <Link to={`/tasks/${encodeURIComponent(taskId ?? "")}`} className="kpi-v8-button">
              返回任务详情
            </Link>
            <button className="kpi-v8-button is-primary" type="button" onClick={() => void load()}>
              重试
            </button>
          </div>
        </section>
      </main>
    );
  }

  if (!result || result.counts.metric_results_total === 0 || result.units.length === 0) {
    return (
      <main className="kpi-v8-page">
        <section className="kpi-v8-state-card">
          <h2>当前任务没有 KPI 结果</h2>
          <p>
            冲突指标列 {result?.counts.conflict_total ?? 0} 个，请在测量单元页完成治理。
          </p>
          <div className="kpi-v8-actions">
            <Link to="/measurement-units" className="kpi-v8-button">
              前往测量单元
            </Link>
            <Link to={`/tasks/${encodeURIComponent(taskId ?? "")}`} className="kpi-v8-button is-primary">
              返回任务详情
            </Link>
          </div>
        </section>
      </main>
    );
  }

  return (
    <main className="kpi-v8-page">
      <header className="page-header">
        <div className="page-header-breadcrumb">
          <Link to="/tasks">巡检任务</Link>
          <span aria-hidden="true">/</span>
          <Link to={`/tasks/${encodeURIComponent(result.task_id)}`}>{result.task_id}</Link>
          <span aria-hidden="true">/</span>
          <span>任务 KPI 结果</span>
        </div>
        <div className="page-header-main">
          <div className="page-header-titles">
            <h1 className="page-header-title">任务 KPI 结果</h1>
            <p className="page-header-description">
              对象与指标范围来自任务快照；TopN 只做结果排序，证据按需下钻。
            </p>
          </div>
          <div className="page-header-actions">
            <span className="kpi-v8-muted">{formatTimestamp(result.generated_at)}</span>
            <Button onClick={() => void load()}>刷新结果</Button>
          </div>
        </div>
      </header>

      {result.status === "partial" ? (
        <Alert type="warning" showIcon message="部分数据源解析失败，以下仅展示已发布结果。" />
      ) : null}
      {result.status === "failed" ? (
        <Alert type="error" showIcon message="任务 KPI 评估失败，请检查源文件与配置。" />
      ) : null}

      <section className="kpi-v8-overview" aria-label="任务结果总览">
        <div className="kpi-v8-stat">
          <span>需处理</span>
          <strong data-testid="kpi-v8-attention-total">{result.counts.needs_attention_total}</strong>
        </div>
        <div className="kpi-v8-stat">
          <span>缺失</span>
          <strong data-testid="kpi-v8-missing-total">{result.counts.no_data_total}</strong>
        </div>
        <div className="kpi-v8-stat">
          <span>冲突</span>
          <strong data-testid="kpi-v8-conflict-total">{result.counts.conflict_total}</strong>
        </div>
        <div className="kpi-v8-stat">
          <span>已忽略列</span>
          <strong>{result.counts.ignored_columns_total}</strong>
        </div>
      </section>

      <section className="kpi-v8-results" aria-label="TopN 结果">
        {sortedMetrics.length === 0 ? (
          <Empty description="当前任务没有指标结果" />
        ) : (
          sortedMetrics.map((metric) => (
            <article
              key={`${metric.unit_id}:${metric.source_column_key}:${metric.object_key}`}
              data-testid="kpi-v8-result-row"
              className="kpi-v8-result-row"
            >
              <div className="kpi-v8-result-main">
                <strong>{`${metric.object_name} / ${metric.source_column_key}`}</strong>
                <span className="kpi-v8-muted">{metric.unitName}</span>
              </div>
              <div className="kpi-v8-result-value">
                <strong>{metric.value === null || metric.value === undefined ? "—" : metric.value}</strong>
                {metric.unit ? <span>{metric.unit}</span> : null}
                <span className="kpi-v8-muted">{qualityLabel(metric)}</span>
              </div>
              <div className="kpi-v8-result-judgment">
                <span className={`kpi-v8-status ${STATUS_CLASS[metric.judgment.status]}`}>
                  {statusLabel(metric)}
                </span>
                <span className="kpi-v8-muted">{judgmentDetail(metric)}</span>
              </div>
              <div className="kpi-v8-result-actions">
                <Button size="small" onClick={() => setCompared(metric)}>
                  跨任务对比
                </Button>
                <Button size="small" onClick={() => setInspected(metric)}>
                  查看证据
                </Button>
              </div>
            </article>
          ))
        )}
      </section>

      <p className="kpi-v8-note">
        待处理 {result.pending_total} 项；对象与指标不进入长期资源目录，修改配置不回写本任务。
      </p>
      {inspected ? (
        <EvidenceDrawer
          metric={inspected}
          onClose={() => setInspected(null)}
          taskId={result.task_id}
        />
      ) : null}
      {compared ? (
        <ComparisonDrawer
          metric={compared}
          onClose={() => setCompared(null)}
          taskId={result.task_id}
        />
      ) : null}
    </main>
  );
}
