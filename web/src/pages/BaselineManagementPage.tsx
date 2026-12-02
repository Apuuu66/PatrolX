import { App, Button, InputNumber, Modal, Select, Switch, Tag } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "../auth/AuthContext";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadErrorState, PageSkeleton } from "../components/PageState";
import type {
  KpiBaselineSuggestionV8,
  KpiBaselineV8,
  KpiThresholdV8,
  KpiThresholdsV8,
} from "../api/kpiV8";
import {
  createKpiBaselineV8,
  getKpiThresholdsV8,
  listKpiBaselineSuggestionsV8,
  listKpiBaselinesV8,
  putKpiThresholdsV8,
} from "../api/kpiV8";

const SEVERITY_LABELS: Record<KpiThresholdV8["severity"], string> = {
  warn: "告警",
  fail: "失败",
};

function formatSelector(selector: Record<string, string> | null | undefined): string {
  if (!selector || Object.keys(selector).length === 0) return "全局基线";
  return Object.keys(selector)
    .sort()
    .map((key) => `${key}=${selector[key]}`)
    .join(", ");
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

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

export function BaselineManagementPage() {
  const { message } = App.useApp();
  const { canWrite } = useAuth();

  const [thresholds, setThresholds] = useState<KpiThresholdsV8 | null>(null);
  const [baselines, setBaselines] = useState<KpiBaselineV8[]>([]);
  const [suggestions, setSuggestions] = useState<KpiBaselineSuggestionV8[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editing, setEditing] = useState<KpiThresholdV8 | null>(null);
  const [saving, setSaving] = useState(false);
  const [adopting, setAdopting] = useState<string | null>(null);

  const requestRef = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const [thresholdConfig, baselinePage, suggestionPage] = await Promise.all([
        getKpiThresholdsV8(),
        listKpiBaselinesV8({ page: 1, page_size: 50 }),
        listKpiBaselineSuggestionsV8({ page: 1, page_size: 50 }),
      ]);
      if (requestRef.current !== requestId) return;
      setThresholds(thresholdConfig);
      setBaselines(baselinePage.items);
      setSuggestions(suggestionPage.items);
    } catch (cause) {
      if (requestRef.current !== requestId) return;
      setError(errorMessage(cause, "阈值基线配置加载失败"));
    } finally {
      if (requestRef.current === requestId) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const updateEdit = (patch: Partial<KpiThresholdV8>) => {
    setEditing((current) => (current ? { ...current, ...patch } : current));
  };

  const saveThreshold = async () => {
    if (!thresholds || !editing) return;
    setSaving(true);
    try {
      const items = thresholds.items.map((item) =>
        item.unit_id === editing.unit_id && item.column_key === editing.column_key ? editing : item,
      );
      const saved = await putKpiThresholdsV8({
        config_version: thresholds.config_version,
        items,
      });
      setThresholds(saved);
      setEditing(null);
      message.success("阈值配置已保存。");
    } catch (cause) {
      message.error(errorMessage(cause, "阈值配置保存失败"));
    } finally {
      setSaving(false);
    }
  };

  const adoptSuggestion = async (suggestion: KpiBaselineSuggestionV8) => {
    setAdopting(`${suggestion.unit_id}:${suggestion.column_key}`);
    try {
      const created = await createKpiBaselineV8({
        version: suggestion.version,
        unit_id: suggestion.unit_id,
        column_key: suggestion.column_key,
        object_selector: null,
        value: suggestion.p95,
        source_task_id: suggestion.source_task_id,
      });
      setBaselines((current) => [created, ...current]);
      message.success("基线已采纳。");
    } catch (cause) {
      message.error(errorMessage(cause, "基线采纳失败"));
    } finally {
      setAdopting(null);
    }
  };

  return (
    <div className="kpi-v8-page baseline-management-page">
      <PageHeader
        title="阈值基线配置"
        description="阈值与基线只影响后续任务；对象选择器按最具体配置覆盖全局基线。"
        status={thresholds ? <Tag>{thresholds.config_version}</Tag> : null}
        actions={
          <Button onClick={() => void load()} loading={loading}>
            刷新配置
          </Button>
        }
      />

      {error ? (
        <LoadErrorState
          title="配置加载失败"
          description={error}
          onRetry={() => void load()}
          retrying={loading}
        />
      ) : loading && !thresholds ? (
        <PageSkeleton rows={3} />
      ) : (
        <>
          <section aria-label="阈值配置" className="kpi-v8-config-section">
            <header>
              <h2>阈值配置</h2>
              <p>按单元和指标维护成功率、失败数、持续条件与严重级。</p>
            </header>
            <div className="kpi-v8-config-list">
              {(thresholds?.items ?? []).map((item) => (
                <article
                  key={`${item.unit_id}:${item.column_key}`}
                  data-testid="threshold-row"
                  className="kpi-v8-result-row"
                >
                  <div className="kpi-v8-result-main">
                    <strong>{`${item.unit_id} / ${item.column_key}`}</strong>
                    <span className="kpi-v8-muted">{SEVERITY_LABELS[item.severity]}</span>
                  </div>
                  <div className="kpi-v8-threshold-facts">
                    <span>
                      {item.success_rate_warn_below === null || item.success_rate_warn_below === undefined
                        ? "成功率阈值未配置"
                        : `成功率 ≥ ${item.success_rate_warn_below}%`}
                    </span>
                    <span>
                      {`失败数 ≤ ${item.failure_count_warn_above ?? "—"} · 持续 ${item.sustained_points} 点`}
                    </span>
                  </div>
                  <div className="kpi-v8-result-judgment">
                    <span className={`kpi-v8-status ${item.enabled ? "is-pass" : "is-missing"}`}>
                      {item.enabled ? "启用" : "停用"}
                    </span>
                  </div>
                  <Button size="small" disabled={!canWrite} onClick={() => setEditing(item)}>
                    编辑阈值
                  </Button>
                </article>
              ))}
              {(thresholds?.items.length ?? 0) === 0 ? (
                <EmptyState description="暂无阈值配置，请检查预置配置是否加载。" />
              ) : null}
            </div>
          </section>

          <section aria-label="长期基线" className="kpi-v8-config-section">
            <header>
              <h2>长期基线</h2>
              <p>身份由版本、单元、指标和可选对象选择器组成；值只能通过采纳建议或新建追加。</p>
            </header>
            <div className="kpi-v8-config-table">
              <div className="kpi-v8-config-head">
                <span>单元 / 指标</span>
                <span>对象选择器</span>
                <span>基线值</span>
                <span>来源</span>
              </div>
              {baselines.map((item) => (
                <div
                  key={item.baseline_id}
                  data-testid="baseline-row"
                  className="kpi-v8-config-row"
                >
                  <span>{`${item.unit_id} / ${item.column_key}`}</span>
                  <span>
                    <strong>{formatSelector(item.object_selector)}</strong>
                    {item.object_selector && Object.keys(item.object_selector).length > 0 ? (
                      <small>{`${Object.keys(item.object_selector).length} 个字段 · 字段越多匹配越具体`}</small>
                    ) : (
                      <small>无覆盖字段，匹配所有对象</small>
                    )}
                  </span>
                  <span>{item.value}</span>
                  <span className="kpi-v8-muted">
                    {`${item.source_task_id} · ${formatTimestamp(item.updated_at)}`}
                  </span>
                </div>
              ))}
              {baselines.length === 0 ? (
                <EmptyState description="暂无长期基线，可从最近任务建议中采纳。" />
              ) : null}
            </div>
          </section>

          <section aria-label="基线建议" className="kpi-v8-config-section">
            <header>
              <h2>最近任务建议</h2>
              <p>建议来自最近保留任务快照；采纳 P95 后记录来源任务。</p>
            </header>
            <div className="kpi-v8-config-list">
              {suggestions.map((item) => (
                <article
                  key={`${item.unit_id}:${item.column_key}`}
                  data-testid="baseline-suggestion"
                  className="kpi-v8-result-row"
                >
                  <div className="kpi-v8-result-main">
                    <strong>{`${item.unit_id} / ${item.column_key}`}</strong>
                    <span className="kpi-v8-muted">来源任务 {item.source_task_id}</span>
                  </div>
                  <div className="kpi-v8-threshold-facts">
                    <span>{`P95 ${item.p95} · P99 ${item.p99}`}</span>
                    <span>版本 {item.version}</span>
                  </div>
                  <div className="kpi-v8-result-judgment">
                    <span className="kpi-v8-muted">P95 是推荐默认值</span>
                  </div>
                  <Button
                    size="small"
                    disabled={!canWrite}
                    loading={adopting === `${item.unit_id}:${item.column_key}`}
                    onClick={() => void adoptSuggestion(item)}
                  >
                    采纳 P95
                  </Button>
                </article>
              ))}
              {suggestions.length === 0 ? (
                <EmptyState description="最近任务还没有可用于建议的历史结果。" />
              ) : null}
            </div>
          </section>
        </>
      )}

      <Modal
        title="编辑阈值"
        open={editing !== null}
        onCancel={() => setEditing(null)}
        footer={
          <>
            <Button onClick={() => setEditing(null)}>取消</Button>
            <Button type="primary" loading={saving} onClick={() => void saveThreshold()}>
              保存
            </Button>
          </>
        }
      >
        {editing ? (
          <div className="kpi-v8-threshold-editor">
            <label>
              成功率告警下界
              <InputNumber
                aria-label="成功率告警下界"
                min={0}
                max={100}
                value={editing.success_rate_warn_below}
                onChange={(value) => updateEdit({ success_rate_warn_below: value })}
              />
            </label>
            <label>
              成功率失败下界
              <InputNumber
                aria-label="成功率失败下界"
                min={0}
                max={100}
                value={editing.success_rate_fail_below}
                onChange={(value) => updateEdit({ success_rate_fail_below: value })}
              />
            </label>
            <label>
              失败数告警上界
              <InputNumber
                aria-label="失败数告警上界"
                min={0}
                value={editing.failure_count_warn_above}
                onChange={(value) => updateEdit({ failure_count_warn_above: value })}
              />
            </label>
            <label>
              失败数失败上界
              <InputNumber
                aria-label="失败数失败上界"
                min={0}
                value={editing.failure_count_fail_above}
                onChange={(value) => updateEdit({ failure_count_fail_above: value })}
              />
            </label>
            <label>
              持续点数
              <InputNumber
                aria-label="持续点数"
                min={1}
                value={editing.sustained_points}
                onChange={(value) => updateEdit({ sustained_points: value ?? 1 })}
              />
            </label>
            <label>
              严重级
              <Select
                aria-label="严重级"
                value={editing.severity}
                options={[
                  { label: "告警", value: "warn" },
                  { label: "失败", value: "fail" },
                ]}
                onChange={(value) => updateEdit({ severity: value })}
              />
            </label>
            <label>
              启用
              <Switch
                aria-label="启用"
                checked={editing.enabled}
                onChange={(value) => updateEdit({ enabled: value })}
              />
            </label>
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
