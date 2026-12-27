# 047 研究与决策（阶段 0）

**日期**：2026-12-26 | **输入**：[spec.md](./spec.md)、`.specify/memory/constitution.md`、现有代码（`app/services/kpi/`、`app/inspectors/kpi/measurement.py`、`app/api/kpi.py`、`docs/api/openapi.yaml`、`web/src/pages/TaskDetailPage.tsx`、`web/src/pages/TaskKpiResultPage.tsx`、`tests/fixtures/make_real_package.py`）

本文件只记录规格没有固定、但实现必须二选一的技术决策。未标记的决策由本文件定稿。

## 现状结论（只读调研）

- 046 已交付单一实现：`kpi.measurement_units`（`rule_version` 9.0.2）在 prepare 冻结快照 `output/<task_id>/prepared/kpi.measurement_units/snapshot.json`，inspect 用 `evaluator.py` 逐文件判定并写 `kpi/results/<unit_code>.json`（对象 × 指标）与 `kpi/summary.json`。结果 API 三个：任务首屏、单元**对象**分页、文件归属分页。
- `evaluator._parse_file` 自带解码、表头定位、维度推导和样本收集，只服务判定；结果只存最差采样点与计数，没有逐点序列，也没有时间线或趋势能力。
- 判定目前读取单元选中文件的全部行，没有时间窗口；时间列只作为字符串透传，不解析。
- `KpiMetric` 已有 `ignored`（指标级忽略，prepare 冻结进快照，资产指纹已包含），`PATCH /api/v1/kpi/metrics/{metric_id}` 已支持 `ignored`；没有“关键”标记。
- 前端：任务详情 `TaskDetailPage` 用 `?view=` 表达页签（`rules | inventory | logs | report`），`Tabs` 只承载后三个；KPI 是一张入口卡片 `task-kpi-entry`，跳转独立页 `/tasks/:taskId/kpi`（`TaskKpiResultPage.tsx`，659 行）。`web/src/api/kpi046.ts` 是基于生成客户端的类型化封装。
- 真实文件（只读核对）：时间列为 ISO-8601 带时区（`2026-10-31 17:25:00+00:00`）；`Call_Session_API_Statistics_5_0` 共 446 行 = 446 个周期（5 分钟），`Reliability=Unreliable` 1 行，`Cause=4(Service startup)`；维度列 `Service Name` 全文件只有一个值、`Instance` 为空。
- E2E：`playwright.config.ts` 的 `testMatch` 只匹配 `kpi-046-*.spec.ts`，`workers: 1`；后端由 `start-backend.sh` 按场景分发到 `start-backend-046.sh`（隔离数据库，启动时生成 046 样例包）。
- 旧任务现场：9.x 结果文件没有窗口、采样、关键等字段，新模型校验会失败。

## 决策

### D1 去对象化：结果文件与接口以“单元 × 指标”为粒度，整体替换，不兼容

- **决策**：删除 `KpiObjectResult`；`KpiUnitResult.metrics: list[KpiMetricResult]` 直接挂指标；`KpiTaskSummaryUnit` 的 `fail_objects / warn_objects` 改为 `fail_metrics / warn_metrics`。对象分页接口 `GET /api/v1/kpi/tasks/{task_id}/result/units/{unit_code}` **删除**，新增 `.../units/{unit_code}/metrics` 返回 `KpiUnitMetricPage`。`rule_version` 升为 `10.0.0`。
- **理由**：宪法禁止改变 `/api/v1` 既有字段含义；把 `items` 从对象改为指标属于语义变更，因此用新路径整体替换而不是改旧响应。规格明确不兼容、不预留对象参数。
- **旧结果处理**：summary 的 `rule_version` 不等于当前规则版本时，结果接口返回 `409 KPI_RESULT_OUTDATED`（“KPI 结果由旧版本生成，重跑 KPI 规则后查看”），前端按“错误（可重试）”状态展示并提供重跑入口；不迁移、不补字段。

### D2 判定窗口在评估器内计算，窗口是单元结果的一部分

- **决策**：新增 `app/services/kpi/window.py`：`resolve_window(period_starts, period_minutes) -> JudgementWindow`。规则：`latest = max(start_time)`，`cutoff = latest - 2 天`，窗口 = `start_time >= cutoff` 的周期；不足 8 个周期时取按时间排序的最后 8 个周期；总周期不足 8 个时全部纳入。周期 = 单元内去重后的 `start_time`；同一周期多行全部纳入。
- 落盘：`KpiUnitResult` 新增 `window_start`、`window_end`、`sample_rows`（窗口内行数）、`period_count`（窗口内周期数）、`unreliable_periods`、`unreliable_rows`（已有）、`invalid_time_rows`（时间无法解析、不参与判定与展示的行）。`KpiTaskSummaryUnit` 与 `KpiTaskSummary` 携带对应汇总。
- **理由**：窗口是判定语义，必须与最差值、计数在同一处用同一份数据得出；时间线和趋势复用同一个窗口函数，保证 SC-002/003/009 口径一致。

### D3 解析复用：抽出 `reader.py`，评估器与序列计算共用

- **决策**：把 `evaluator.py` 的 `_decode`、表头定位、`_numeric`、`_metric_index`、行遍历抽到 `app/services/kpi/reader.py`，输出 `UnitRow(start_time: datetime | None, start_text: str, unreliable: bool, cause: str, values: dict[metric_id, float | None])`；`evaluator.py` 只保留判定与聚合。
- **时间解析**：`datetime.fromisoformat`（真实文件带 `+00:00`；合成样例为 `YYYY-MM-DD HH:MM:SS`）；无时区按 UTC 处理仅用于排序；**展示与分桶一律使用文件中的墙上时间，不做时区换算**。

### D4 序列、时间线、趋势：新模块 `series.py` + `aggregation.py`，按结果版本缓存

- **决策**：
  - `aggregation.py`：`Aggregation = sum | avg | max | min`；`default_aggregation(threshold, column_name)`：判定指标 `below → min`、`above → max`；无阈值且列名以 `(%)` 结尾（忽略大小写与空白）→ `min`；其余 → `sum`。
  - `series.py`：
    - `build_timeline(rows, window, period_minutes)`：按周期聚合行；周期状态 `unreliable`（该周期任一行不可靠）或 `pass`；原因计数 `Counter(cause)`。显示上限 **720 个格子**：窗口周期数 > 720 时按小时聚合（每格 = 该小时的周期统计）。
    - `build_trend(rows, window, metric, aggregation, granularity)`：小时粒度按墙上时间整点分桶；原始周期粒度每周期一点。桶内有值才产生点（无数据不补 0）；`avg` 对桶内非空值取平均。判定指标每桶统计 `fail_periods / warn_periods / pass_periods`（按周期计，不可靠周期不计入）。响应同时带：峰值（值 + 时间）、最低值、均值、超阈值周期数、小时状态序列（日健康度用：`fail > warn > pass > no_data`）、按天汇总（单元整体，覆盖全部判定指标）。
    - `period_minutes >= 60` 的单元请求 `granularity=hour` → `400 KPI_TREND_PARAM_INVALID`。
- **缓存**：`output/<task_id>/kpi/cache/<unit_code>/<kind>-<sha256(参数)[:16]>.json`，内容 `{result_version, payload}`；`result_version = f"{rule_version}@{generated_at.isoformat()}"`。读取时版本不一致即丢弃；评估器在写新结果前清空 `kpi/cache/`；留存清理删除整个 `kpi/`，自然覆盖。只缓存**响应级**产物，不新增逐采样点持久化。读取在共享锁下进行，写缓存在独占锁下短暂完成。
- **理由**：评估器每次重跑都改变 `generated_at`，用它做版本键可同时满足“重跑后失效”和“不引入新的版本管理”。

### D5 指标“关键”标记：新增列 `key_metric`，接口字段 `key`

- **决策**：`kpi_metrics` 增加 `key_metric BOOLEAN NOT NULL DEFAULT 0`（通过 `_ensure_kpi_metric_columns` 为旧库补列）；`KpiMetric.key`、`KpiMetricPatchRequest.key`；`ignored=true` 时设置 `key=true` → `400 KPI_METRIC_FLAG_CONFLICT`；忽略一个关键指标允许（保留 `key`，不应用）。快照冻结 `key`，`kpi_asset_signature` 纳入 `key`，使标记变化后重跑得到新快照。
- **理由**：标记是长期资产，随指标走；结果只读取快照中的值。

### D6 结果接口补充字段与告警清单

- **决策**：`KpiMetricResult` 增加 `display_name`、`name_zh`、`key`、`tags`、`threshold`（冻结阈值，独立于 `worst_sample`）、`latest_value`、`latest_time`、`worst_time`、`fail_periods`、`warn_periods`。`KpiTaskSummary` 增加 `alerts: list[KpiAlertItem]`（全部单元的失败与告警指标，按 `fail > warn`、值离阈值最远优先，再按单元、指标名），由评估器在写 summary 时生成，避免前端为“失败与告警”逐单元拉取。
- 单元指标分页参数：`keyword`、`tag_id`、`status`、`judged: bool | null`（`true` 仅判定指标，`false` 仅展示指标）、`page`、`page_size`；默认排序严重度 → 指标名。

### D7 前端：页签 + 分段，地址栏表达全部状态

- **决策**：复用既有规则详情路由 `/tasks/:taskId/rules/kpi.measurement_units`；查询参数 `kpiView=overview|trend&unit=<unit_code>&metric=<metric_id>`（`kpiView` 缺省 `overview`；`unit`、`metric` 只在趋势视图写入）。删除路由 `/tasks/:taskId/kpi`、`TaskKpiResultPage.tsx` 及其测试、`MainLayout` 标题项、`task-kpi-entry` 卡片和任务详情 `kpi` 页签。
- 组件拆分（`web/src/components/task-detail/kpi/`）：`TaskKpiPanel`（六种状态 + 分段 + 单元切换）、`KpiConclusionBar`、`KpiAlertsSection`、`KpiKeyMetricCards`、`KpiJudgedMetricsTable`、`KpiCollapsedSections`（仅展示指标 / 采样概况）、`KpiSamplingTimeline`、`KpiTrendView`（选择器、`KpiTrendChart`、日健康度、按天汇总）、`KpiMetricEvidenceDrawer`。ECharts 使用项目已有的 `lib/echarts` 按需引入；现有 `MetricTrendChart` 面向规则指标契约，不复用。
- 测量单元基础数据页：指标表增加“关键”列与“标记关键 / 取消关键”操作；`已忽略` 行禁用关键操作。
- 数据获取沿用页面内 `useEffect` + `kpi046.ts` 封装的方式，不引入新的数据层。

### D8 样例包与 E2E

- **决策**：`make_real_package.py` 新增 `build_kpi_047_fixture` → `KPI_047_Task_Result_Tab_UMF_20261226.zip`（UMF，固定时间戳 2026-12-26 09:00，幂等）：
  - `Call_Session_5_0`（15 分钟，2026-12-11 00:00 → 12-20 23:45，960 行）：`Call Requests(times)`（关键，阈值 `above 800 告警 / 1000 失败`，窗口内 1 个失败周期，5 天前 1 个失败周期用于 SC-003）、`Call Success Rate(%)`（`below 99.9 告警 / 99 失败`，窗口内 1 个告警）、`Call Failure Responses(times)`（`above 0 失败`，全 0）、`Unused DC Requests(times)`（全 0，用于“忽略”）、`CPU Usage(%)` 与 `Memory Usage(MB)`（无阈值，仅展示）；窗口内 2 行不可靠（原因 `4(Service startup)`、`68(...)`），窗口外 1 行不可靠。
  - `Media_Metric_Unit`（1440 分钟，3 行，其中 1 行失败）：验证 SC-009 与多单元切换。
- E2E：新增 `web/e2e/kpi-047-task-result-tab.spec.ts`（通过 API 准备基础数据：确认候选、设阈值、标记关键、忽略；上传运行；UI 走“任务列表 → 任务详情 → KPI 规则详情 → 概览断言 → 趋势 → 刷新保持 → 返回概览”）。`kpi-046-units-result.spec.ts` 保留基础数据路径，但把入口断言从 `task-kpi-entry` 改为 KPI 规则详情。`start-backend-046.sh` 同时生成 047 样例包并写入 `harness.json`；`playwright.config.ts` 的 `testMatch` 扩为 `kpi-04[67]-*.spec.ts`。

### D9 不做的事（与规格一致，记录以防回潮）

- 不新增逐点结果表、不在 SQLite 保存任务级 KPI 结果；不做对象维度；不自动推断关键指标；不做按任务临时忽略；不保存趋势偏好；不提供导出。
