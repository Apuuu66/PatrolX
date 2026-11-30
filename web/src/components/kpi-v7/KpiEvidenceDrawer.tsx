import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "../../api/http";
import {
  getKpiMetricEvidenceV7,
  type KpiEvidenceUnavailableReasonV7,
  type KpiMetricEvidenceV7,
  type KpiMetricResultV7,
} from "../../api/kpiV7";
import echarts from "../../lib/echarts";
import { formatMetricValue } from "./kpiV7ResultDisplay";

export interface KpiEvidenceDrawerProps {
  taskId: string;
  /** null 表示关闭；关闭状态不发起任何 evidence 请求。 */
  metricResult: KpiMetricResultV7 | null;
  generationId?: string | null;
  onClose: () => void;
}

interface EvidenceErrorState {
  message: string;
  hint: string | null;
}

const EVIDENCE_UNAVAILABLE_MESSAGES: Record<KpiEvidenceUnavailableReasonV7, string> = {
  file_missing: "证据文件缺失，无法展示该指标最近 3 天的原始点。",
  file_corrupt: "证据文件已损坏，无法解析该指标证据。",
  schema_invalid: "证据文件结构不符合 v7 契约，无法解析该指标证据。",
  read_failed: "暂时无法读取证据文件，请稍后重试。",
};

const AGGREGATION_LABELS: Record<KpiMetricEvidenceV7["daily_summary"][number]["aggregation"], string> = {
  max: "最大值",
  min: "最小值",
  sum: "求和",
  latest: "最新值",
};

const BASELINE_LABELS: Record<KpiMetricEvidenceV7["baseline"]["status"], string> = {
  configured: "已冻结",
  missing: "暂无基线",
  not_applicable: "不建基线",
};

function formatNumber(value: number): string {
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 }).format(value);
}

function formatDateTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function describeBaseline(baseline: KpiMetricEvidenceV7["baseline"]): string {
  if (baseline.status === "not_applicable") return BASELINE_LABELS.not_applicable;
  if (baseline.status === "missing") return BASELINE_LABELS.missing;
  const value = baseline.value_percent === null ? "—" : `${formatNumber(baseline.value_percent)}%`;
  const frozenAt = baseline.frozen_at ? ` · 冻结于 ${formatDateTime(baseline.frozen_at)}` : "";
  return `${BASELINE_LABELS.configured} ${value}${frozenAt}`;
}

function normalizeEvidenceError(error: unknown): EvidenceErrorState {
  const fallback =
    error instanceof Error && error.message ? error.message : "证据读取失败，请稍后重试";
  if (!(error instanceof ApiError) || error.code !== "kpi_evidence_unavailable") {
    return { message: fallback, hint: null };
  }
  const detail =
    error.detail && typeof error.detail === "object"
      ? (error.detail as Record<string, unknown>)
      : {};
  const reason =
    typeof detail.reason === "string" && detail.reason in EVIDENCE_UNAVAILABLE_MESSAGES
      ? (detail.reason as KpiEvidenceUnavailableReasonV7)
      : null;
  return {
    message: reason ? EVIDENCE_UNAVAILABLE_MESSAGES[reason] : fallback,
    hint: typeof detail.recovery_hint === "string" ? detail.recovery_hint : null,
  };
}

/** KPI v7 单指标证据抽屉：只在 metricResult 非空时读取目标 evidence。 */
export function KpiEvidenceDrawer({
  taskId,
  metricResult,
  generationId = null,
  onClose,
}: KpiEvidenceDrawerProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const chartRef = useRef<HTMLDivElement>(null);
  const requestVersion = useRef(0);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const [evidence, setEvidence] = useState<KpiMetricEvidenceV7 | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<EvidenceErrorState | null>(null);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);

  const resultId = metricResult?.metric_result_id ?? null;
  const resolvedGenerationId = generationId ?? null;

  const loadEvidence = useCallback(() => {
    if (!resultId) return;
    const version = ++requestVersion.current;
    const startedAt = performance.now();
    setLoading(true);
    setLoadError(null);
    setEvidence(null);
    setElapsedMs(null);
    getKpiMetricEvidenceV7(taskId, resultId, resolvedGenerationId ?? undefined)
      .then((nextEvidence) => {
        if (version !== requestVersion.current) return;
        setEvidence(nextEvidence);
      })
      .catch((error: unknown) => {
        if (version !== requestVersion.current) return;
        setLoadError(normalizeEvidenceError(error));
      })
      .finally(() => {
        if (version !== requestVersion.current) return;
        setElapsedMs(Math.round(performance.now() - startedAt));
        setLoading(false);
      });
  }, [resolvedGenerationId, resultId, taskId]);

  useEffect(() => {
    if (!resultId) {
      requestVersion.current += 1;
      return;
    }
    loadEvidence();
    return () => {
      requestVersion.current += 1;
    };
  }, [loadEvidence, resultId]);

  useEffect(() => {
    if (loading || !evidence || evidence.points.length === 0 || !chartRef.current) return;
    const chart = echarts.init(chartRef.current);
    const sorted = [...evidence.points].sort(
      (left, right) => Date.parse(left.measured_at) - Date.parse(right.measured_at),
    );
    chart.setOption({
      animation: false,
      tooltip: { trigger: "axis" },
      grid: { left: 48, right: 24, top: 24, bottom: 36 },
      xAxis: {
        type: "category",
        boundaryGap: false,
        data: sorted.map((point) => point.measured_at.slice(5, 16).replace("T", " ")),
      },
      yAxis: { type: "value" },
      series: [
        {
          name: evidence.metric.name_zh,
          type: "line",
          showSymbol: sorted.length <= 96,
          data: sorted.map((point) => point.value),
        },
      ],
    });
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [evidence, loading]);

  const openMetricName = metricResult?.metric.name_zh ?? null;
  useEffect(() => {
    if (!openMetricName) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      previous?.focus();
    };
  }, [openMetricName]);

  if (!metricResult) return null;

  const unitName = evidence?.measurement_unit.name_zh ?? metricResult.measurement_unit_id;
  const points = evidence?.points ?? [];
  const displayUnit = evidence?.metric.display_unit ?? metricResult.metric.display_unit;

  return (
    <div
      className="kpi-v7-evidence-overlay"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCloseRef.current();
      }}
    >
      <div
        className="kpi-v7-evidence-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={`${metricResult.metric.name_zh}证据`}
      >
        <header className="kpi-v7-evidence-header">
          <div className="kpi-v7-evidence-heading">
            <span className="kpi-v7-evidence-eyebrow">
              {unitName} · <code>{metricResult.metric.metric_id}</code>
            </span>
            <h2>{metricResult.metric.name_zh}</h2>
            <p>{metricResult.object.display_name} · 单指标证据</p>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            className="kpi-v7-button"
            onClick={onCloseRef.current}
          >
            关闭
          </button>
        </header>

        <div className="kpi-v7-evidence-content" aria-busy={loading}>
          {loading ? (
            <div className="kpi-v7-evidence-loading" role="status">
              <span className="kpi-v7-skeleton-bar is-wide" aria-hidden="true" />
              正在读取指标证据…
            </div>
          ) : loadError ? (
            <div className="kpi-v7-evidence-error" role="alert">
              <strong>指标证据加载失败</strong>
              <p>{loadError.message}</p>
              {loadError.hint ? <p>{loadError.hint}</p> : null}
              <button type="button" className="kpi-v7-button" onClick={loadEvidence}>
                重试加载证据
              </button>
            </div>
          ) : evidence ? (
            <>
              {evidence.empty_state === "no_points" ? (
                <section className="kpi-v7-evidence-section" aria-label="空数据状态">
                  <h3>窗口内无数据点</h3>
                  <p>该指标在 3 天窗口内没有可用数据点，请检查来源文件与采集周期。</p>
                </section>
              ) : (
                <section className="kpi-v7-evidence-section" aria-label="趋势图">
                  <div className="kpi-v7-evidence-section-title">
                    <h3>最近 3 天趋势</h3>
                    <p>按 measured_at 排序的 {points.length} 个原始点，仅展示当前对象。</p>
                  </div>
                  <div
                    ref={chartRef}
                    className="kpi-v7-evidence-chart"
                    role="img"
                    aria-label={`${metricResult.metric.name_zh}最近 3 天趋势图`}
                  />
                </section>
              )}

              <section className="kpi-v7-evidence-section" aria-label="对象与窗口">
                <div className="kpi-v7-evidence-section-title">
                  <h3>对象与窗口</h3>
                </div>
                <dl className="kpi-v7-evidence-facts">
                  <div>
                    <dt>对象</dt>
                    <dd data-testid="kpi-v7-evidence-object">{evidence.object.display_name}</dd>
                  </div>
                  <div>
                    <dt>测量单元</dt>
                    <dd>{evidence.measurement_unit.name_zh}</dd>
                  </div>
                  <div>
                    <dt>窗口</dt>
                    <dd>
                      {formatDateTime(evidence.window.start_at)} 至{" "}
                      {formatDateTime(evidence.window.end_at)}
                    </dd>
                  </div>
                  <div>
                    <dt>周期</dt>
                    <dd>
                      {evidence.selection.period_minutes === null
                        ? "未知"
                        : `${evidence.selection.period_minutes} 分钟`}
                    </dd>
                  </div>
                  <div>
                    <dt>冻结基线</dt>
                    <dd>{describeBaseline(evidence.baseline)}</dd>
                  </div>
                  <div>
                    <dt>来源列</dt>
                    <dd>
                      <code>{evidence.metric.source_column}</code>
                    </dd>
                  </div>
                </dl>
              </section>

              <section className="kpi-v7-evidence-section" aria-label="数据质量">
                <div className="kpi-v7-evidence-section-title">
                  <h3>数据质量</h3>
                </div>
                <dl className="kpi-v7-evidence-facts">
                  <div>
                    <dt>输入点数</dt>
                    <dd>{evidence.summary.input_point_count}</dd>
                  </div>
                  <div>
                    <dt>有效点数</dt>
                    <dd>{evidence.summary.effective_point_count}</dd>
                  </div>
                  <div>
                    <dt>不可靠点</dt>
                    <dd>{evidence.summary.not_reliable_count}</dd>
                  </div>
                  <div>
                    <dt>无效时间</dt>
                    <dd>{evidence.summary.invalid_time_count}</dd>
                  </div>
                  <div>
                    <dt>非空原因</dt>
                    <dd>{evidence.summary.nonempty_cause_count}</dd>
                  </div>
                  <div>
                    <dt>无效值</dt>
                    <dd>{evidence.summary.invalid_value_count}</dd>
                  </div>
                </dl>
              </section>

              {evidence.daily_summary.length ? (
                <section className="kpi-v7-evidence-section" aria-label="每日汇总">
                  <div className="kpi-v7-evidence-section-title">
                    <h3>每日汇总</h3>
                  </div>
                  <div className="kpi-v7-evidence-table-wrap">
                    <table className="kpi-v7-evidence-table">
                      <caption>每日汇总</caption>
                      <thead>
                        <tr>
                          <th scope="col">日期</th>
                          <th scope="col">聚合值</th>
                          <th scope="col">聚合方式</th>
                          <th scope="col">有效点</th>
                        </tr>
                      </thead>
                      <tbody>
                        {evidence.daily_summary.map((day) => (
                          <tr key={day.date}>
                            <td>{day.date}</td>
                            <td>{formatMetricValue(day.value, displayUnit)}</td>
                            <td>{AGGREGATION_LABELS[day.aggregation]}</td>
                            <td>{day.point_count}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              ) : null}

              <section className="kpi-v7-evidence-section" aria-label="来源文件">
                <div className="kpi-v7-evidence-section-title">
                  <h3>来源文件</h3>
                </div>
                {evidence.sources.length ? (
                  <div className="kpi-v7-evidence-table-wrap">
                    <table className="kpi-v7-evidence-table">
                      <caption>来源文件</caption>
                      <thead>
                        <tr>
                          <th scope="col">文件</th>
                          <th scope="col">行数</th>
                          <th scope="col">周期</th>
                          <th scope="col">大小</th>
                          <th scope="col">SHA-256</th>
                        </tr>
                      </thead>
                      <tbody>
                        {evidence.sources.map((source) => {
                          const file = evidence.selection.source_files.find(
                            (item) => item.source_file_id === source.source_file_id,
                          );
                          return (
                            <tr key={source.source_file_id}>
                              <td>
                                <code>{source.relative_path}</code>
                              </td>
                              <td>{source.row_count} 行</td>
                              <td>{source.period_minutes} 分钟</td>
                              <td>{file ? formatBytes(file.size_bytes) : "—"}</td>
                              <td title={file?.sha256 ?? undefined}>
                                {file ? `${file.sha256.slice(0, 12)}…` : "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="kpi-v7-evidence-muted">暂无来源文件记录。</p>
                )}
              </section>

              {evidence.data_errors.length ? (
                <section className="kpi-v7-evidence-section" aria-label="数据错误">
                  <div className="kpi-v7-evidence-section-title">
                    <h3>数据错误</h3>
                  </div>
                  <ul className="kpi-v7-evidence-errors">
                    {evidence.data_errors.map((error, index) => (
                      <li key={`${error.source_file_id}-${error.source_line}-${error.code}-${index}`}>
                        <code>
                          {error.source_file_id}:{error.source_line}
                        </code>
                        <span>{error.code}</span>
                        <span>{error.message}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
            </>
          ) : null}
        </div>

        {elapsedMs !== null ? (
          <footer className="kpi-v7-evidence-footer">
            <span data-testid="kpi-v7-evidence-elapsed">加载耗时 {elapsedMs} ms</span>
            <span>证据 ID {evidence?.evidence_id ?? "—"}</span>
          </footer>
        ) : null}
      </div>
    </div>
  );
}
