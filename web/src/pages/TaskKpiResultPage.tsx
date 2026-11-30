import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiError } from "../api/http";
import {
  getKpiTaskSummaryV7,
  listKpiTaskMetricsV7,
  type KpiMetricResultPageV7,
  type KpiMetricResultV7,
  type KpiResultStateV7,
  type KpiResultStatusV7,
  type KpiResultViewV7,
  type KpiStateReasonV7,
  type KpiTaskSummaryV7,
} from "../api/kpiV7";

type PageErrorKind = "cleaned" | "rebuild" | "busy" | "error";
type SummaryStatus = "loading" | "ready" | PageErrorKind;

interface PageError {
  kind: PageErrorKind;
  message: string;
}

const VIEW_ORDER: KpiResultViewV7[] = ["needs_attention", "team_focus", "all"];

const VIEW_META: Record<
  KpiResultViewV7,
  {
    label: string;
    count: (summary: KpiTaskSummaryV7) => number;
    emptyTitle: string;
    emptyDescription: string;
  }
> = {
  needs_attention: {
    label: "需处理",
    count: (summary) => summary.counts.needs_attention_total,
    emptyTitle: "当前没有需要处理的指标",
    emptyDescription: "需处理视图只包含关注、无法判定和数据异常结果。",
  },
  team_focus: {
    label: "团队关注",
    count: (summary) => summary.counts.team_focus_total,
    emptyTitle: "当前没有团队关注指标",
    emptyDescription: "团队关注只是普通附加标签，可在“指标与标签”中为指标分配该标签。",
  },
  all: {
    label: "全部指标",
    count: (summary) => summary.counts.all_metrics_total,
    emptyTitle: "当前任务没有 KPI 指标",
    emptyDescription: "请检查测量单元启停与指标绑定，完成重建后再刷新当前结果。",
  },
};

const RESULT_STATE_LABELS: Record<KpiResultStateV7, string> = {
  ready: "结果完整",
  partial: "部分结果",
  empty: "无结果",
  unjudgeable: "无法判定",
};

const STATE_REASON_COPY: Record<KpiStateReasonV7, string> = {
  no_matching_files: "任务范围内没有匹配的 KPI 文件",
  no_effective_points: "任务范围内没有有效 KPI 数据点",
  no_valid_start_time: "没有可用的有效开始时间",
  partial_source_errors: "部分数据源解析失败，已发布结果不包含失败文件",
  configuration_conflict: "测量单元配置存在冲突，请先完成配置核对",
};

const STATUS_LABELS: Record<KpiResultStatusV7, string> = {
  attention: "需处理",
  normal: "正常",
  observe: "观察",
  no_baseline: "暂无基线",
  unjudgeable: "无法判定",
  data_error: "数据异常",
};

function classifyError(error: unknown): PageError {
  if (error instanceof ApiError) {
    if (error.code === "scene_cleaned") {
      return { kind: "cleaned", message: "任务数据已清理" };
    }
    if (error.code === "kpi_result_not_ready") {
      return { kind: "rebuild", message: "当前任务需要重建" };
    }
    if (error.code === "kpi_result_busy") {
      return { kind: "busy", message: "KPI 结果正在发布" };
    }
    return { kind: "error", message: error.message };
  }
  return {
    kind: "error",
    message: error instanceof Error ? error.message : "请求失败，请稍后重试",
  };
}

function formatNumber(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 }).format(value);
}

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
    second: "2-digit",
    hour12: false,
  }).format(date);
}

function PageSkeleton() {
  return (
    <div className="kpi-v7-skeleton" role="status" aria-busy="true" aria-label="正在读取 KPI 结果">
      <span className="kpi-v7-skeleton-bar is-wide" aria-hidden="true" />
      <span className="kpi-v7-skeleton-bar" aria-hidden="true" />
      <span className="kpi-v7-skeleton-bar is-short" aria-hidden="true" />
      <span className="kpi-v7-sr-only">正在读取 KPI 结果…</span>
    </div>
  );
}

function FullPageState({
  status,
  message,
  onRetry,
  onBack,
}: {
  status: Exclude<SummaryStatus, "loading" | "ready">;
  message: string;
  onRetry: () => void;
  onBack: () => void;
}) {
  if (status === "cleaned") {
    return (
      <section className="kpi-v7-state-card" role="alert">
        <span className="kpi-v7-state-mark" aria-hidden="true">
          !
        </span>
        <div>
          <h2>任务数据已清理</h2>
          <p>该任务的 KPI 结果文件已按保留策略清理，历史快照不可再查看。</p>
        </div>
        <button type="button" className="kpi-v7-button" onClick={onBack}>
          返回任务详情
        </button>
      </section>
    );
  }

  if (status === "rebuild") {
    return (
      <section className="kpi-v7-state-card" role="alert">
        <span className="kpi-v7-state-mark" aria-hidden="true">
          !
        </span>
        <div>
          <h2>当前任务需要重建</h2>
          <p>该任务没有 v7 KPI 结果快照。旧结果不迁移，也不参与本次判读。</p>
        </div>
        <button type="button" className="kpi-v7-button is-primary" onClick={onBack}>
          返回任务详情并重建
        </button>
      </section>
    );
  }

  if (status === "busy") {
    return (
      <section className="kpi-v7-state-card" role="status" aria-label="KPI 结果忙碌">
        <span className="kpi-v7-state-mark is-busy" aria-hidden="true">
          …
        </span>
        <div>
          <h2>{message}</h2>
          <p>结果正在发布或被其他请求占用，请稍后重试。</p>
        </div>
        <button type="button" className="kpi-v7-button is-primary" onClick={onRetry}>
          重试
        </button>
      </section>
    );
  }

  return (
    <section className="kpi-v7-state-card" role="alert">
      <span className="kpi-v7-state-mark" aria-hidden="true">
        !
      </span>
      <div>
        <h2>KPI 结果加载失败</h2>
        <p>{message}</p>
      </div>
      <button type="button" className="kpi-v7-button is-primary" onClick={onRetry}>
        重试
      </button>
    </section>
  );
}

function InlineMetricsState({
  error,
  onRetry,
  onBack,
}: {
  error: PageError;
  onRetry: () => void;
  onBack: () => void;
}) {
  if (error.kind === "cleaned") {
    return (
      <div className="kpi-v7-inline-state" role="alert">
        <div>
          <h3>任务数据已清理</h3>
          <p>该任务的 KPI 结果文件已按保留策略清理，历史快照不可再查看。</p>
        </div>
        <button type="button" className="kpi-v7-button" onClick={onBack}>
          返回任务详情
        </button>
      </div>
    );
  }

  if (error.kind === "rebuild") {
    return (
      <div className="kpi-v7-inline-state" role="alert">
        <div>
          <h3>当前任务需要重建</h3>
          <p>该任务没有 v7 KPI 结果快照。旧结果不迁移，也不参与本次判读。</p>
        </div>
        <button type="button" className="kpi-v7-button" onClick={onBack}>
          返回任务详情并重建
        </button>
      </div>
    );
  }

  return (
    <div className="kpi-v7-inline-state" role="alert">
      <div>
        <h3>{error.kind === "busy" ? "KPI 结果正在发布" : "KPI 结果加载失败"}</h3>
        <p>{error.kind === "busy" ? "结果正在发布或被其他请求占用，请稍后重试。" : error.message}</p>
      </div>
      <button type="button" className="kpi-v7-button" onClick={onRetry}>
        重试
      </button>
    </div>
  );
}

function ResultTable({ items }: { items: KpiMetricResultV7[] }) {
  return (
    <div className="kpi-v7-table-wrap">
      <table className="kpi-v7-table">
        <thead>
          <tr>
            <th scope="col">状态</th>
            <th scope="col">指标 / 测量对象</th>
            <th scope="col">标签</th>
            <th scope="col">当天值</th>
            <th scope="col">关注原因</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.metric_result_id} data-testid="kpi-v7-result-row">
              <td>
                <span className={`kpi-v7-status is-${item.status}`}>
                  {STATUS_LABELS[item.status]}
                </span>
              </td>
              <td>
                <div className="kpi-v7-metric-cell">
                  <span className="kpi-v7-metric-name">{item.metric.name_zh}</span>
                  <span className="kpi-v7-metric-object">
                    {item.measurement_unit_id} · {item.object.display_name}
                  </span>
                </div>
              </td>
              <td>
                <div className="kpi-v7-tag-list">
                  <span className="kpi-v7-tag is-behavior">{item.primary_behavior_label}</span>
                  {item.additional_tags.map((tag) => (
                    <span key={tag.tag_id} className="kpi-v7-tag">
                      {tag.name}
                    </span>
                  ))}
                </div>
              </td>
              <td className="kpi-v7-number">
                {formatNumber(item.today.value)}
                {item.metric.display_unit ? item.metric.display_unit : ""}
              </td>
              <td className="kpi-v7-reason">{item.status_reason ?? item.status_detail ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TaskKpiResultPageContent({ taskId }: { taskId: string }) {
  const navigate = useNavigate();
  const [summary, setSummary] = useState<KpiTaskSummaryV7 | null>(null);
  const [summaryStatus, setSummaryStatus] = useState<SummaryStatus>("loading");
  const [summaryError, setSummaryError] = useState<PageError | null>(null);
  const [summaryRefreshing, setSummaryRefreshing] = useState(false);
  const [metricsPage, setMetricsPage] = useState<KpiMetricResultPageV7 | null>(null);
  const [metricsStatus, setMetricsStatus] = useState<"idle" | "loading" | "ready" | "error">("idle");
  const [metricsError, setMetricsError] = useState<PageError | null>(null);
  const [view, setView] = useState<KpiResultViewV7>("needs_attention");
  const [refreshVersion, setRefreshVersion] = useState(0);
  const summaryRequest = useRef(0);
  const metricsRequest = useRef(0);
  const summaryRef = useRef<KpiTaskSummaryV7 | null>(null);

  const loadSummary = useCallback(async () => {
    const requestId = ++summaryRequest.current;
    if (summaryRef.current) {
      setSummaryRefreshing(true);
    } else {
      setSummaryStatus("loading");
    }
    setSummaryError(null);
    try {
      const data = await getKpiTaskSummaryV7(taskId);
      if (requestId !== summaryRequest.current) return;
      summaryRef.current = data;
      setSummary(data);
      setSummaryStatus("ready");
    } catch (error) {
      if (requestId !== summaryRequest.current) return;
      const classified = classifyError(error);
      setSummaryError(classified);
      setSummaryStatus(classified.kind);
    } finally {
      if (requestId === summaryRequest.current) setSummaryRefreshing(false);
    }
  }, [taskId]);

  const loadMetrics = useCallback(async () => {
    const requestId = ++metricsRequest.current;
    setMetricsStatus("loading");
    setMetricsError(null);
    try {
      const data = await listKpiTaskMetricsV7(taskId, { view, page: 1, page_size: 50 });
      if (requestId !== metricsRequest.current) return;
      setMetricsPage(data);
      setMetricsStatus("ready");
    } catch (error) {
      if (requestId !== metricsRequest.current) return;
      setMetricsError(classifyError(error));
      setMetricsStatus("error");
    }
  }, [taskId, view]);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary, refreshVersion]);

  useEffect(() => {
    if (!summary || summaryStatus !== "ready") return;
    if (summary.result_state === "empty") {
      setMetricsPage(null);
      setMetricsError(null);
      setMetricsStatus("idle");
      return;
    }
    void loadMetrics();
  }, [loadMetrics, summary, summaryStatus]);

  const refresh = () => setRefreshVersion((version) => version + 1);

  const changeView = (nextView: KpiResultViewV7) => {
    if (nextView !== view) setView(nextView);
  };

  const onTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    const currentIndex = VIEW_ORDER.findIndex((item) => item === view);
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % VIEW_ORDER.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + VIEW_ORDER.length) % VIEW_ORDER.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = VIEW_ORDER.length - 1;
    }
    if (nextIndex === null) return;
    event.preventDefault();
    changeView(VIEW_ORDER[nextIndex]!);
    document.getElementById(`kpi-v7-tab-${VIEW_ORDER[nextIndex]}`)?.focus();
  };

  const pageHeading = (
    <header className="kpi-v7-heading">
      <div className="kpi-v7-heading-main">
        <nav className="kpi-v7-breadcrumb" aria-label="面包屑">
          <Link to="/tasks">巡检任务</Link>
          <span aria-hidden="true">/</span>
          <Link to={`/tasks/${encodeURIComponent(taskId)}`}>{taskId}</Link>
          <span aria-hidden="true">/</span>
          <span>KPI 巡检结果</span>
        </nav>
        <div className="kpi-v7-title-line">
          <h2>KPI 巡检结果</h2>
          {summary ? (
            <span className={`kpi-v7-state is-${summary.result_state}`}>
              {RESULT_STATE_LABELS[summary.result_state]}
            </span>
          ) : null}
          {summary ? (
            <span className="kpi-v7-attention-chip">
              需处理 {summary.counts.needs_attention_total}
            </span>
          ) : null}
        </div>
        <p className="kpi-v7-subtitle">
          按主行为标签看护，以测量单元和原始数据为证据；内存仅展示趋势、不参与需处理；下钻只读取最近 3 天。
        </p>
      </div>
      <div className="kpi-v7-actions">
        <button
          type="button"
          className="kpi-v7-button"
          onClick={() => navigate(`/tasks/${encodeURIComponent(taskId)}/report`)}
        >
          查看任务报告
        </button>
        <button
          type="button"
          className="kpi-v7-button is-primary"
          onClick={refresh}
          disabled={summaryRefreshing || metricsStatus === "loading"}
        >
          {summaryRefreshing ? "刷新中…" : "刷新结果"}
        </button>
      </div>
    </header>
  );

  if (!summary) {
    const fullPageStatus: Exclude<SummaryStatus, "loading" | "ready"> =
      summaryStatus === "loading" || summaryStatus === "ready" ? "error" : summaryStatus;
    return (
      <div className="kpi-v7-page">
        {pageHeading}
        {summaryStatus === "loading" ? (
          <PageSkeleton />
        ) : (
          <FullPageState
            status={fullPageStatus}
            message={summaryError?.message ?? "未读取到 KPI 汇总"}
            onRetry={refresh}
            onBack={() => navigate(`/tasks/${encodeURIComponent(taskId)}`)}
          />
        )}
      </div>
    );
  }

  const viewMeta = VIEW_META[view];
  const activeMetricsPage = metricsPage?.view === view ? metricsPage : null;
  const hasResults = Boolean(
    activeMetricsPage && activeMetricsPage.view_total > 0 && activeMetricsPage.items.length > 0,
  );

  return (
    <div className="kpi-v7-page">
      {pageHeading}

      {summaryStatus !== "ready" && summaryError ? (
        <InlineMetricsState
          error={summaryError}
          onRetry={refresh}
          onBack={() => navigate(`/tasks/${encodeURIComponent(taskId)}`)}
        />
      ) : null}

      <section className="kpi-v7-task-context" aria-label="任务上下文">
        <div className="kpi-v7-context-item">
          <span className="kpi-v7-context-label">任务</span>
          <span className="kpi-v7-mono">{summary.task_id}</span>
        </div>
        <div className="kpi-v7-context-item">
          <span className="kpi-v7-context-label">省份</span>
          <span>{summary.task_context.province ?? "—"}</span>
        </div>
        <div className="kpi-v7-context-item">
          <span className="kpi-v7-context-label">运营商</span>
          <span>{summary.task_context.operator ?? "—"}</span>
        </div>
        <div className="kpi-v7-context-item">
          <span className="kpi-v7-context-label">产品</span>
          <span>{summary.task_context.product ?? "—"}</span>
        </div>
        <div className="kpi-v7-context-item">
          <span className="kpi-v7-context-label">版本</span>
          <span>{summary.task_context.version}</span>
        </div>
        <div className="kpi-v7-context-item">
          <span className="kpi-v7-context-label">发布时间</span>
          <span>{formatTimestamp(summary.published_at)}</span>
        </div>
      </section>

      <section className="kpi-v7-summary" aria-label="KPI 汇总">
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">需处理</span>
          <div className="kpi-v7-summary-value">
            <strong>{summary.counts.needs_attention_total}</strong>
            <span>项</span>
          </div>
          <span className="kpi-v7-summary-hint">关注 / 无法判定 / 数据异常</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">数据异常</span>
          <div className="kpi-v7-summary-value">
            <strong>{summary.counts.data_error_total}</strong>
            <span>项</span>
          </div>
          <span className="kpi-v7-summary-hint">非法值或数据缺失，不参与判定</span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">巡检指标</span>
          <div className="kpi-v7-summary-value">
            <strong>{summary.counts.all_metrics_total}</strong>
            <span>项</span>
          </div>
          <span className="kpi-v7-summary-hint">
            Pod · Container {summary.counts.measurement_units_total} 个单元
          </span>
        </div>
        <div className="kpi-v7-summary-card">
          <span className="kpi-v7-summary-label">测量单元就绪</span>
          <div className="kpi-v7-summary-value">
            <strong>
              {summary.counts.measurement_units_ready}
              <span className="kpi-v7-summary-divider">/</span>
              {summary.counts.measurement_units_total}
            </strong>
          </div>
          <span className="kpi-v7-summary-hint">就绪单元已参与本次判定</span>
        </div>
      </section>

      {summary.result_state === "empty" ? (
        <section className="kpi-v7-empty" role="status" aria-label="KPI 结果为空">
          <h3>当前任务没有 KPI 结果</h3>
          <p>
            {summary.state_reason
              ? STATE_REASON_COPY[summary.state_reason]
              : "当前任务没有发布任何 KPI 结果，请检查任务范围后重建。"}
          </p>
        </section>
      ) : (
        <>
          {summary.result_state === "partial" || summary.result_state === "unjudgeable" ? (
            <div className="kpi-v7-notice" role="note">
              {summary.result_state === "partial"
                ? "部分数据源解析失败，以下仅展示已发布结果。"
                : "当前任务结果整体无法判定，请检查测量单元状态与数据质量。"}
            </div>
          ) : null}

          <div
            className="kpi-v7-view-tabs"
            role="tablist"
            aria-label="KPI 结果视图"
          >
            {VIEW_ORDER.map((item) => (
              <button
                key={item}
                id={`kpi-v7-tab-${item}`}
                type="button"
                role="tab"
                aria-selected={view === item}
                aria-controls="kpi-v7-view-panel"
                tabIndex={view === item ? 0 : -1}
                className={`kpi-v7-view-tab${view === item ? " is-selected" : ""}`}
                onClick={() => changeView(item)}
                onKeyDown={onTabKeyDown}
              >
                <span className="kpi-v7-tab-label">{VIEW_META[item].label}</span>{" "}
                <span className="kpi-v7-tab-count">{VIEW_META[item].count(summary)}</span>
              </button>
            ))}
          </div>

          <section
            id="kpi-v7-view-panel"
            role="tabpanel"
            aria-labelledby={`kpi-v7-tab-${view}`}
            className="kpi-v7-results-panel"
            aria-busy={metricsStatus === "loading"}
          >
            {metricsStatus === "error" && metricsError ? (
              <InlineMetricsState
                error={metricsError}
                onRetry={() => void loadMetrics()}
                onBack={() => navigate(`/tasks/${encodeURIComponent(taskId)}`)}
              />
            ) : metricsStatus === "loading" && !activeMetricsPage ? (
              <PageSkeleton />
            ) : hasResults && activeMetricsPage ? (
              <ResultTable items={activeMetricsPage.items} />
            ) : (
              <div className="kpi-v7-empty" role="status" aria-label={`${viewMeta.label}为空`}>
                <h3>{viewMeta.emptyTitle}</h3>
                <p>{viewMeta.emptyDescription}</p>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

export function TaskKpiResultPage() {
  const { taskId = "" } = useParams();
  return <TaskKpiResultPageContent key={taskId} taskId={taskId} />;
}
