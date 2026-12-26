# 047 数据模型

**状态**：规划冻结 | **依据**：[spec.md](./spec.md) FR-006～019、FR-020～025、FR-033～041、[research.md](./research.md) D1～D6

本功能只扩展 046 的两类数据，不新建表族：

- **长期资产**（SQLite）：`kpi_metrics` 增加 `key_metric` 一列。
- **任务派生数据**（`output/<task_id>/kpi/`，随任务清理）：结果文件 `results/<unit_code>.json` 与 `summary.json` **按 10.0.0 结构整体替换**；新增只读缓存目录 `cache/`。

通用约定沿用 046：时间为 UTC ISO-8601 的系统字段以 `_at` 结尾；来自源文件的时间是**站点墙上时间字符串**，原样保存与展示，不做时区换算。

## 1. 测量指标 `kpi_metrics`（变更）

| 列 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `key_metric` | BOOL | NOT NULL DEFAULT 0 | 关键标记（FR-023）；默认关闭 |

不变量：`ignored = 1` 时不得设置 `key_metric = 1`（服务层校验，`400 KPI_METRIC_FLAG_CONFLICT`）；忽略一个关键指标时保留 `key_metric`，评估器按“忽略优先”跳过。旧库通过 `_ensure_kpi_metric_columns` 幂等补列。

DTO：`KpiMetric.key: bool = False`、`KpiMetricPatchRequest.key: bool | None`。资产指纹 `kpi_asset_signature` 纳入 `key`，快照 `KpiUnitSnapshot.metrics[].key` 冻结该值。

## 2. 单元结果 `kpi/results/<unit_code>.json`（`KpiUnitResult`，10.0.0）

```text
KpiUnitResult
  unit_code: str                 # 单元编码
  revision: int                  # 冻结时的单元版本
  period_minutes: int            # 选中周期
  status: MetricStatus           # fail > warn > pass > unreliable > no_data > not_judged
  window_start: str | null       # 判定范围起（窗口内第一个周期的开始时间，源文件格式）
  window_end: str | null         # 判定范围止（最后一个周期的开始时间）
  sample_rows: int               # 窗口内数据行数
  period_count: int              # 窗口内周期数（去重 start_time）
  unreliable_rows: int           # 窗口内不可靠行数
  unreliable_periods: int        # 含不可靠行的周期数
  unreliable_causes: list[{cause: str, rows: int}]   # 按原因计数，rows 降序
  invalid_time_rows: int         # 时间无法解析、未纳入窗口的行数
  judged_metrics: int            # 有阈值且未忽略的指标数
  display_only_metrics: int      # 无阈值且未忽略的指标数
  ignored_metrics: int           # 快照中已忽略的指标数
  metrics: list[KpiMetricResult] # 判定 + 仅展示，按严重度、指标名排序；不含已忽略
```

```text
KpiMetricResult
  metric_id, column_name, display_name, name_zh: str | null
  status: MetricStatus
  key: bool
  threshold: KpiThreshold | null      # 冻结阈值；null 表示仅展示
  tags: list[KpiTag]                  # 冻结标签（只含启用的）
  latest_value: float | null          # 判定范围内最新一个有值周期的值（不可靠行不计）
  latest_time: str | null
  worst_value: float | null           # 判定依据的极值（below 取最小，above 取最大）
  worst_time: str | null
  worst_sample: KpiWorstSample | null # 证据：path / start_time / value / threshold
  fail_periods / warn_periods: int    # 超出阈值的周期数（判定指标，按周期计）
  unreliable_rows / missing_rows: int
```

不变量：`metrics` 中不出现 `ignored=true` 的指标；`status` 为全部指标状态的最差聚合；`worst_sample` 的状态与 `status` 一致（已有语义）。

## 3. 任务汇总 `kpi/summary.json`（`KpiTaskSummary`，10.0.0）

```text
KpiTaskSummary
  task_id, rule_version("10.0.0"), network_element_type, generated_at
  rule_status: TaskKpiStatus, skip_reason
  counts: KpiSnapshotCounts           # 046 文件识别计数，不变
  window_start / window_end: str | null   # 各单元范围的最早起 / 最晚止
  sample_rows / period_count / unreliable_rows / unreliable_periods: int   # 各单元合计
  judged_metrics / display_only_metrics / ignored_metrics: int             # 各单元合计
  fail_metrics / warn_metrics: int                                         # 各单元合计（按指标计数）
  alerts: list[KpiAlertItem]           # 全部单元的失败与告警指标（FR-009）
  units: list[KpiTaskSummaryUnit]

KpiTaskSummaryUnit
  unit_code, name, status, period_minutes
  window_start, window_end: str | null
  sample_rows, period_count, unreliable_rows, unreliable_periods
  judged_metrics, display_only_metrics, ignored_metrics
  fail_metrics, warn_metrics           # 替代 046 的 fail_objects / warn_objects
  key_metrics: int                     # 关键且未忽略的指标数
  new_metrics: int

KpiAlertItem
  unit_code, unit_name, metric_id, column_name, display_name
  status: fail | warn
  worst_value, worst_time: str | null
  threshold: KpiThreshold
  key: bool
```

排序：`alerts` 按 `fail > warn`，同状态按值相对阈值的偏离比例降序，再按 `unit_code`、`column_name`。

任务摘要挂载（`task_summary.py`）随 `KpiTaskSummary` 新字段整体更新；`rule_version` 与当前规则不一致的结果不挂载摘要，由规则结果展示“需重跑”。

## 4. 只读序列缓存 `kpi/cache/<unit_code>/`（新增，派生）

| 文件 | 内容 |
| --- | --- |
| `timeline-<hash>.json` | `KpiTimelineResponse` |
| `trend-<hash>.json` | `KpiTrendResponse`，`hash = sha256(metric_id|aggregation|granularity)` 前 16 位 |

每个文件为 `{result_version: str, payload: {...}}`，`result_version = "<rule_version>@<generated_at>"`。评估器写结果前清空 `cache/`；读取时版本不一致直接丢弃并重算。缓存只含响应级聚合，不含逐采样点；随 `kpi/` 目录被留存清理或任务删除级联删除。

## 5. 序列响应 DTO（不入库）

```text
KpiTimelineResponse
  unit_code, period_minutes, window_start, window_end
  sample_rows, period_count, unreliable_rows, unreliable_periods
  unreliable_causes: list[{cause, rows}]
  unreliable_metrics: list[{metric_id, column_name, display_name, unreliable_rows, status, causes: list[{cause, rows}]}]  # FR-016，仅判定指标
  hourly: bool                        # 周期数 > 720 时按小时聚合
  buckets: list[{start_time, end_time, rows, periods, unreliable_rows, status}]   # status: pass | unreliable

KpiTrendResponse
  unit_code, metric_id, column_name, display_name
  granularity: hour | period, aggregation: sum | avg | max | min, threshold: KpiThreshold | null
  window_start, window_end
  points: list[{start_time, rows, value: float | null, fail_periods, warn_periods, pass_periods}]  # rows=行数，*_periods=周期数  # 无数据的时间段不出现
  peak: {value, start_time} | null, lowest: {value, start_time} | null, mean: float | null
  fail_periods, warn_periods: int      # 超出阈值的周期数（按周期计，不按行计）
  hourly: list[{start_time, status, fail_periods, warn_periods, pass_periods, unreliable_periods}]   # 日健康度，始终按小时
  daily: list[{date, sample_rows, period_count, judged_metrics, fail_periods}]             # 单元整体按天汇总
```
