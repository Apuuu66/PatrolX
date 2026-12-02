import { Alert, Button, Card, Empty, Input, Space, Switch, Table, Tag } from "antd";
import { useCallback, useEffect, useState } from "react";

import type {
  KpiMeasurementUnitV8,
  KpiObservedColumnV8,
  KpiPendingItemV8,
} from "../api/kpiV8";
import {
  ignoreKpiUnitColumnV8,
  listKpiMeasurementUnitsV8,
  listKpiPendingItemsV8,
  resolveKpiPendingItemV8,
  restoreKpiUnitColumnV8,
  updateKpiMeasurementUnitV8,
} from "../api/kpiV8";
import { useAuth } from "../auth/AuthContext";

type LoadStatus = "loading" | "ready" | "error";

const MATCH_STATE_LABELS: Record<KpiObservedColumnV8["match_state"], string> = {
  matched: "匹配",
  discovered: "发现",
  conflict: "冲突",
  ignored: "已忽略",
};

const DATA_STATUS_LABELS: Record<KpiObservedColumnV8["data_status"], string> = {
  with_data: "有数据",
  partial_data: "部分数据",
  no_data: "无数据",
  undecidable: "无法判定",
  out_of_evaluated_period: "周期外",
  config_conflict: "配置冲突",
};

const PENDING_KIND_LABELS: Record<KpiPendingItemV8["kind"], string> = {
  unrecognized_unit: "未识别单元",
  metric_conflict: "指标冲突",
  discovered_metric: "发现指标",
  format_error: "格式错误",
};

export function MeasurementUnitsPage() {
  const { canWrite } = useAuth();
  const [units, setUnits] = useState<KpiMeasurementUnitV8[]>([]);
  const [pending, setPending] = useState<KpiPendingItemV8[]>([]);
  const [status, setStatus] = useState<LoadStatus>("loading");
  const [error, setError] = useState<string | null>(null);
  const [editingUnitId, setEditingUnitId] = useState<string | null>(null);
  const [fragmentDraft, setFragmentDraft] = useState("");
  const [savingUnitId, setSavingUnitId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setStatus((current) => (current === "ready" ? "ready" : "loading"));
    setError(null);
    try {
      const [unitPage, pendingPage] = await Promise.all([
        listKpiMeasurementUnitsV8({ page: 1, page_size: 200 }),
        listKpiPendingItemsV8({ page: 1, page_size: 200, status: "open" }),
      ]);
      setUnits(unitPage.items);
      setPending(pendingPage.items);
      setStatus("ready");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "v8 测量单元加载失败");
      setStatus("error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const replaceUnit = (next: KpiMeasurementUnitV8) => {
    setUnits((items) => items.map((item) => (item.unit_id === next.unit_id ? next : item)));
  };

  const runUnitAction = async (unitId: string, action: () => Promise<KpiMeasurementUnitV8>) => {
    setSavingUnitId(unitId);
    setError(null);
    try {
      replaceUnit(await action());
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "测量单元更新失败");
    } finally {
      setSavingUnitId(null);
    }
  };

  const saveFragment = async (unit: KpiMeasurementUnitV8) => {
    if (!fragmentDraft.trim()) return;
    await runUnitAction(unit.unit_id, () =>
      updateKpiMeasurementUnitV8(unit.unit_id, {
        fragment: fragmentDraft.trim(),
        fragment_override: true,
      }),
    );
    setEditingUnitId(null);
  };

  const resolvePending = async (item: KpiPendingItemV8) => {
    setSavingUnitId(item.item_id);
    setError(null);
    try {
      await resolveKpiPendingItemV8(item.item_id, {
        action: "ignore",
        note: "由测量单元页标记忽略",
      });
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "待处理项处理失败");
    } finally {
      setSavingUnitId(null);
    }
  };

  const enabledCount = units.filter((unit) => unit.enabled).length;
  const observedCount = units.reduce((total, unit) => total + unit.observed_columns.length, 0);

  if (status === "loading") {
    return (
      <main className="kpi-v8-page" aria-busy="true">
        <Alert type="info" showIcon message="正在读取 v8 测量单元" />
      </main>
    );
  }

  return (
    <main className="kpi-v8-page">
      <header className="page-header">
        <div className="page-header-breadcrumb">
          <span>基础指标 / 测量单元</span>
        </div>
        <div className="page-header-main">
          <div className="page-header-titles">
            <h1 className="page-header-title">测量单元</h1>
            <p className="page-header-description">
              动态测量单元来自预置、资源导入或管理员新增；资源目录只描述资源本身，不建立单元与指标关系。
            </p>
          </div>
          <div className="page-header-actions">
            <Tag color={canWrite ? "blue" : "default"}>{canWrite ? "管理员" : "只读"}</Tag>
            <Button onClick={() => void load()}>刷新</Button>
          </div>
        </div>
      </header>

      {error ? (
        <Alert type="error" showIcon message="操作失败" description={error} style={{ marginBottom: 16 }} />
      ) : null}

      <section className="kpi-v8-overview" aria-label="测量单元治理总览">
        <div className="kpi-v8-stat">
          <span>可见单元</span>
          <strong data-testid="kpi-v8-unit-total">{units.length}</strong>
        </div>
        <div className="kpi-v8-stat">
          <span>启用中</span>
          <strong data-testid="kpi-v8-unit-enabled">{enabledCount}</strong>
        </div>
        <div className="kpi-v8-stat">
          <span>任务观测指标列</span>
          <strong data-testid="kpi-v8-observed-total">{observedCount}</strong>
        </div>
        <div className="kpi-v8-stat">
          <span>待处理</span>
          <strong data-testid="kpi-v8-pending-total">{pending.length}</strong>
        </div>
      </section>

      {pending.length > 0 ? (
        <section className="kpi-v8-pending" aria-label="待处理治理" data-testid="kpi-v8-pending-list">
          <h2>待处理治理</h2>
          <p>未识别单元、指标冲突和格式错误必须显式处理，不能自动进入长期配置。</p>
          {pending.map((item) => (
            <article key={item.item_id} data-testid="kpi-v8-pending-item">
              <div>
                <Tag>{PENDING_KIND_LABELS[item.kind]}</Tag>
                <strong>{item.title}</strong>
                {item.task_id ? <span className="kpi-v8-muted"> · {item.task_id}</span> : null}
                {item.detail ? <p>{item.detail}</p> : null}
              </div>
              {canWrite ? (
                <Button
                  size="small"
                  onClick={() => void resolvePending(item)}
                  disabled={savingUnitId === item.item_id}
                >
                  忽略 {item.title}
                </Button>
              ) : null}
            </article>
          ))}
        </section>
      ) : (
        <section className="kpi-v8-pending is-empty" aria-label="待处理治理">
          <Empty description="当前没有待处理项" />
        </section>
      )}

      <section className="kpi-v8-unit-list" aria-label="动态测量单元列表">
        {units.length === 0 ? (
          <Card>
            <Empty description="暂无动态测量单元，请先完成资源导入或管理员新增" />
          </Card>
        ) : (
          units.map((unit) => (
            <section
              key={unit.unit_id}
              className="kpi-v8-unit-card"
              aria-label={`${unit.name_zh} 配置与观测指标列`}
              data-testid="kpi-v8-unit-card"
            >
              <Card
                title={<h3 className="kpi-v8-unit-title">{unit.name_zh}</h3>}
                extra={
                  <Space>
                    <span className="kpi-v8-muted">{unit.last_matched_file_count} 个最近匹配文件</span>
                    {canWrite ? (
                      <Switch
                        checked={unit.enabled}
                        checkedChildren="启用"
                        unCheckedChildren="停用"
                        aria-label={`${unit.enabled ? "停用" : "启用"} ${unit.name_zh}`}
                        disabled={savingUnitId === unit.unit_id}
                        onChange={(enabled) =>
                          void runUnitAction(unit.unit_id, () =>
                            updateKpiMeasurementUnitV8(unit.unit_id, { enabled }),
                          )
                        }
                      />
                    ) : (
                      <Tag color={unit.enabled ? "green" : "default"}>
                        {unit.enabled ? "启用" : "停用"}
                      </Tag>
                    )}
                  </Space>
                }
              >
                <div className="kpi-v8-unit-facts">
                  <span>{unit.code}</span>
                  <span>{unit.fragment_override ? "片段已覆盖" : "片段来自英文名"}</span>
                </div>
                <div className="kpi-v8-fragment-editor">
                  {editingUnitId === unit.unit_id ? (
                    <>
                      <label htmlFor={`fragment-${unit.unit_id}`}>文件识别片段</label>
                      <Input
                        id={`fragment-${unit.unit_id}`}
                        value={fragmentDraft}
                        onChange={(event) => setFragmentDraft(event.target.value)}
                      />
                      <Space>
                        <Button
                          type="primary"
                          size="small"
                          onClick={() => void saveFragment(unit)}
                          disabled={savingUnitId === unit.unit_id || !fragmentDraft.trim()}
                        >
                          保存片段
                        </Button>
                        <Button size="small" onClick={() => setEditingUnitId(null)}>
                          取消
                        </Button>
                      </Space>
                    </>
                  ) : (
                    <>
                      <div>
                        <span className="kpi-v8-muted">文件识别片段</span>
                        <strong>{unit.fragment}</strong>
                        <span className="kpi-v8-muted">影响后续任务文件匹配</span>
                      </div>
                      {canWrite ? (
                        <Button
                          size="small"
                          onClick={() => {
                            setEditingUnitId(unit.unit_id);
                            setFragmentDraft(unit.fragment);
                          }}
                        >
                          编辑片段
                        </Button>
                      ) : null}
                    </>
                  )}
                </div>

                <Table
                  size="small"
                  rowKey="source_column_key"
                  pagination={false}
                  dataSource={unit.observed_columns}
                  columns={[
                    { title: "原始表头", dataIndex: "raw_header", key: "raw_header" },
                    { title: "规范化列", dataIndex: "semantic_key", key: "semantic_key" },
                    {
                      title: "匹配状态",
                      dataIndex: "match_state",
                      key: "match_state",
                      render: (_: unknown, column: KpiObservedColumnV8) => MATCH_STATE_LABELS[column.match_state],
                    },
                    {
                      title: "数据状态",
                      dataIndex: "data_status",
                      key: "data_status",
                      render: (_: unknown, column: KpiObservedColumnV8) => DATA_STATUS_LABELS[column.data_status],
                    },
                    {
                      title: "操作",
                      key: "actions",
                      render: (_: unknown, column: KpiObservedColumnV8) =>
                        canWrite ? (
                          <Button
                            size="small"
                            onClick={() =>
                              void runUnitAction(unit.unit_id, () =>
                                column.ignored
                                  ? restoreKpiUnitColumnV8(unit.unit_id, column.source_column_key)
                                  : ignoreKpiUnitColumnV8(unit.unit_id, column.source_column_key),
                              )
                            }
                            disabled={savingUnitId === unit.unit_id}
                          >
                            {column.ignored ? `恢复 ${column.source_column_key}` : `忽略 ${column.source_column_key}`}
                          </Button>
                        ) : (
                          <span className="kpi-v8-muted">只读</span>
                        ),
                    },
                  ]}
                />
              </Card>
            </section>
          ))
        )}
      </section>

      <p className="kpi-v8-note">
        对象与指标范围来自任务快照；修改测量单元只影响后续巡检，不回写已发布任务。
      </p>
    </main>
  );
}
