# 任务：047 KPI 巡检结果并入任务详情（概览与趋势）

**输入**：来自 `/specs/047-kpi-task-result-tabs/` 的设计文档

**前置条件**：plan.md（必须）、spec.md（用户故事必须）、research.md、data-model.md、contracts/kpi-v1-result-api.md、quickstart.md

**测试**：宪法要求每个功能必须具备自动化测试、代表性样例包与前端 E2E，因此各故事均含测试任务，且先写测试确认失败再实现。

**实现环境**：全部实现任务在 worktree `.worktrees/feature-047-kpi-task-result-tabs`（分支 `feature/047-kpi-task-result-tabs`）中执行；Speckit 产物在 `main` 提交后创建。实现时丢弃主工作区中 046 遗留的未提交原型改动（`web/src/pages/TaskKpiResultPage.tsx`、其测试、`web/src/theme.css`），不迁移其中代码。

## 格式：`[ID] [P?] [故事] 描述`

- **[P]**：可并行执行（不同文件，无依赖）
- **[故事]**：该任务所属的用户故事（US1–US7，对应 spec.md 中的 7 个用户故事；US1–US3 为 P1）

## 路径约定

- 后端：`app/`、`tests/`、`docs/api/openapi.yaml`
- 前端：`web/src/`、`web/e2e/`

---

## 阶段 1：设置

- [x] T001 确认 Speckit 产物已在 `main` 提交，创建 worktree `.worktrees/feature-047-kpi-task-result-tabs`（分支 `feature/047-kpi-task-result-tabs`），在 worktree 内执行本清单
- [x] T002 在 `docs/api/openapi.yaml` 中按 `specs/047-kpi-task-result-tabs/contracts/kpi-v1-result-api.md` 更新 tag `Kpi` 的结果接口，先于任何实现：删除 `GET /api/v1/kpi/tasks/{task_id}/result/units/{unit_code}`（对象分页）；新增 `.../units/{unit_code}/metrics`、`.../timeline`、`.../trend`；`KpiTaskSummary`、`KpiUnitResult`、`KpiMetricResult` 改为 10.0.0 结构（去对象、`window_*`、采样字段、`alerts[]`、`fail_metrics / warn_metrics`、`key_metrics`）；`KpiMetric.key`、`KpiMetricPatchRequest.key`；新增 Schema `KpiUnitMetricPage`、`KpiTimelineResponse`、`KpiTrendResponse`；错误码 `KPI_RESULT_OUTDATED`、`KPI_METRIC_FLAG_CONFLICT`、`KPI_TREND_PARAM_INVALID`、`KPI_SOURCE_UNAVAILABLE`；运行 `python build.py contract && python build.py gen-web-api`
- [x] T003 [P] 在 `tests/fixtures/make_real_package.py` 新增 `build_kpi_047_fixture`：`KPI_047_Task_Result_Tab_UMF_20261226.zip`（英文，固定时间戳 2026-12-26，幂等），内容按 quickstart §0：单元 A 15 分钟 × 10 天 960 行（含阈值告警 / 失败 / 不可靠 / 缺失 / 无阈值列），单元 B 1440 分钟 × 3 行；场景清单与阈值配置写入 quickstart §1；本任务只落数据，不接线测试

---

## 阶段 2：基础层（阻塞前置条件）

**⚠️ 关键**：本阶段完成前不得开始任何用户故事工作

- [x] T004 [P] 在 `app/models/kpi.py` 更新契约模型：`KpiMetric.key`、`KpiMetricResult`（去 `object_name`，新增 `window_*` 内的最差采样证据、`unreliable_rows / missing_rows`、`fail_periods / warn_periods`）、`KpiUnitResult`（`metrics` 直接挂指标、`window_start / window_end / period_count / sample_rows / unreliable_periods / fail_metrics / warn_metrics / key_metrics / ignored_metrics`）、`KpiTaskSummary`（`alerts[]`、`window_*`、采样合计）、新增 `KpiUnitMetricPage`、`KpiTimelineResponse`、`KpiTrendResponse` 与枚举 `TrendGranularity`、`TrendAggregation`，字段与 data-model.md §3～§5 一致
- [x] T005 [P] 在 `app/models/db.py` 的 `kpi_metrics` 增加 `key_metric`（布尔，默认 false）并在建表后幂等补列；在 `app/services/kpi/metrics.py` 增加 `set_key(metric_id, key)`：与 `ignored` 互斥，对已忽略指标设 `key=true` 返回 `KPI_METRIC_FLAG_CONFLICT`；`app/services/kpi/cache.py` 资产指纹纳入 `key`；`app/services/kpi/snapshot.py` 冻结 `key`，配套 `tests/test_kpi_db.py`、`tests/test_kpi_assets_api.py`
- [x] T006 [P] 新建 `app/services/kpi/reader.py`：从 `evaluator.py` 抽出“选中文件 → `UnitRow`（时间、周期、各列原值、不可靠原因）”的解析，`read_unit_rows(task_dir, unit, period_minutes)`；`evaluator.py` 改为调用它，行为不变，配套 `tests/test_kpi_evaluator.py` 现有用例全部保持通过
- [x] T007 [P] 新建 `app/services/kpi/window.py`：`resolve_window(rows, period_minutes)` → 最新一条往回两天；不足 8 个周期继续往前取到 8 个周期；文件不足 8 条全部纳入；返回 `window_start / window_end / period_count / sample_rows`，配套新建 `tests/test_kpi_window.py`（两天 / 8 周期 / 不足 8 / 单条 / 多行同周期）
- [x] T008 [P] 新建 `app/services/kpi/aggregation.py`：`resolve_default_aggregation(metric)`（阈值“低于”→ min、“高于”→ max、无阈值 `(%)` → min、其余 sum）与 `aggregate(values, aggregation)`，配套新建 `tests/test_kpi_series.py` 的聚合用例（先写，确认失败）

**检查点**：契约与生成客户端可用；窗口与聚合单元测试通过；`python build.py lint && python build.py test` 通过。

---

## 阶段 3：用户故事 1 - 在任务里直接看到 KPI 巡检结果（P1）🎯 MVP

**目标**：任务详情不新增 KPI 页签，KPI 规则详情首屏显示结论条；独立页面与入口卡片删除；地址栏表达规则详情视图。

**独立测试**：执行 047 样例包 → 打开任务详情 → 在统一规则结果中进入 KPI 规则详情看到结论条；刷新保持；`/tasks/{id}/kpi` 不再存在（SC-001 / SC-007 / SC-012）。

### 用户故事 1 的测试

- [x] T009 [P] [US1] 在 `web/src/utils/taskDetailFilters.test.ts` 增加：`kpiView / unit / metric` 查询参数与`kpiView=overview|trend`、`unit`、`metric` 参数的解析与序列化用例（先写，确认失败）
- [x] T010 [P] [US1] 在 `web/src/pages/TaskDetailPage.test.tsx` 增加：KPI 页签不存在、规则详情入口存在、六种页面状态（加载 / 执行中 / 错误重试 / 跳过含原因 / 已清理 / 正常）的用例（先写，确认失败）
- [x] T011 [P] [US1] 新建 `web/e2e/kpi-047-task-result-tab.spec.ts` 第一段：任务列表 → 详情 → KPI 规则详情 → 结论条可见、失败与告警区首屏可见、URL 为规则详情地址、刷新后保持；`web/e2e/kpi-046-units-result.spec.ts` 入口断言改为规则详情；`web/playwright.config.ts` 的 `testMatch` 扩为 `kpi-04[67]-*`；`web/e2e/start-backend-046.sh` 同时生成 047 样例包（先写，确认失败）

### 用户故事 1 的实现

- [x] T012 [US1] 在 `app/services/kpi/evaluator.py` 按 10.0.0 评估：调用 `reader` + `window`，去对象（全部行视为同一对象），按单元 × 指标输出 `KpiMetricResult`，summary 内嵌 `alerts[]`，写结果前清空 `output/<task_id>/kpi/cache/`；`app/inspectors/kpi/measurement.py` 的 `rule_version` 升为 `10.0.0`
- [x] T013 [US1] 在 `app/services/kpi/task_summary.py`、`app/services/report.py`、`app/reports/templates/report.html.j2` 改读 10.0.0 摘要字段（`fail_metrics / warn_metrics`、`alerts`），报告 KPI 段落按单元 × 指标展示
- [x] T014 [US1] 在 `app/services/kpi/results.py` 增加 `load_unit_metrics`、旧 `rule_version` → `KPI_RESULT_OUTDATED`（409）；在 `app/api/kpi.py` 增加指标分页接口，参数与排序按 contracts §3；在 `tests/test_kpi_evaluator.py`、`tests/test_kpi_results_api.py` 更新去对象 / 窗口 / `alerts` / 409 断言
- [x] T015 [US1] 在 `web/src/utils/taskDetailFilters.ts` 保留 `kpiView / unit / metric` 参数并用于规则详情路由；不再提供 `kpi` 页签值；在 `web/src/api/kpi046.ts` 用生成客户端封装首屏、指标分页、时间线、趋势、`key` 标记
- [x] T016 [US1] 新建 `web/src/components/task-detail/kpi/TaskKpiPanel.tsx`（六种状态、概览 / 趋势分段、单元切换；执行中轮询任务摘要自动更新；`skip` 态显示原因与文件识别概况，不渲染其他区块；`error` 态不显示旧结果）与 `KpiConclusionBar.tsx`（结论条：状态、一句话结论、四组计数、文件识别摘要与展开）；`web/src/pages/TaskDetailPage.tsx` 移除 KPI 页签并删除入口卡片，`RuleDetailPage` 渲染 KPI 规则详情；`web/src/App.tsx` 删除 `/tasks/:taskId/kpi` 路由，`web/src/layouts/MainLayout.tsx` 删除对应标题项，删除 `web/src/pages/TaskKpiResultPage.tsx` 及其测试

**检查点**：规则详情入口、结论条、地址栏、独立页面和 KPI 页签删除均可用；E2E 第一段通过。

---

## 阶段 4：用户故事 2 - 看清结论建立在什么数据之上（P1）

**目标**：结论条显示判定范围、采样周期、不可靠周期；采样概况列出不可靠指标及原因；采样时间线按周期显示状态。

**独立测试**：对 446 周期 / 1 不可靠的单元核对计数；对 445 个无值的指标显示“不可靠”并出现在采样概况（SC-002 / SC-005）。

### 用户故事 2 的测试

- [x] T017 [P] [US2] 在 `tests/test_kpi_evaluator.py` 增加：窗口字段、`sample_rows` 与 `period_count` 区分、`unreliable_periods`、仅不可靠周期的指标状态为 `unreliable`（先写，确认失败）
- [x] T018 [P] [US2] 在 `tests/test_kpi_series.py` 增加时间线用例：桶数与源文件一致、不可靠桶标记、`unreliable_metrics` 列表与原因、> 720 周期时 `hourly=true`（先写，确认失败）
- [x] T019 [P] [US2] 在 `tests/contract/test_kpi_v1_contract.py` 增加时间线与趋势接口的 Schema 与错误码断言（先写，确认失败）
- [x] T020 [P] [US2] 新建 `web/src/components/task-detail/kpi/KpiCollapsedSections.test.tsx`（折叠展开、不可靠指标列表、仅展示指标行）与 `KpiSamplingTimeline.test.tsx`（周期 / 小时格、不可靠格、悬停统计、源数据不可用提示）的组件测试（先写，确认失败）

### 用户故事 2 的实现

- [x] T021 [US2] 新建 `app/services/kpi/series.py` 的 `build_timeline(unit_rows, window, metrics)` 与 `app/services/kpi/series_cache.py`（`kpi/cache/<unit_code>/timeline-<hash>.json`，键 `rule_version@generated_at`，版本不符丢弃重算）；`results.load_timeline` 与 `api/kpi.py` 时间线接口，源文件缺失 → `KPI_SOURCE_UNAVAILABLE`
- [x] T022 [US2] 新建 `web/src/components/task-detail/kpi/KpiCollapsedSections.tsx`（仅展示指标、采样概况默认折叠，标题带数量 / 摘要，已忽略数量灰字）与 `KpiSamplingTimeline.tsx`（周期格 / 小时格、不可靠格、图例、悬停统计；源文件不可用时显示原因）；仅展示指标行显示最近值与缺失行数

**检查点**：结论条与采样概况数字与源文件一致；时间线可见。

---

## 阶段 5：用户故事 3 - 先看失败，再看单元与指标的判定和证据（P1）

**目标**：失败与告警置顶；判定指标整行表格、筛选、证据抽屉；告警行可进入趋势。

**独立测试**：失败与告警区列出全部单元的失败 / 告警（指标、最差值、阈值、时间、单元）；表格按状态 / 标签筛选；证据抽屉显示来源文件、采样时间、数值、阈值（SC-003 / SC-009）。

### 用户故事 3 的测试

- [x] T023 [P] [US3] 在 `tests/test_kpi_results_api.py` 增加指标分页：`judged`、`status`、`tag_id`、`keyword` 过滤与默认排序、分页总数（先写，确认失败）
- [x] T024 [P] [US3] 新建 `web/src/components/task-detail/kpi/KpiJudgedMetricsTable.test.tsx`（筛选、排序、整行点击）与 `KpiAlertsSection` 用例（严重度排序、无告警时提示行、点击趋势回调）（先写，确认失败）

### 用户故事 3 的实现

- [x] T025 [US3] 新建 `web/src/components/task-detail/kpi/KpiAlertsSection.tsx`（读取 summary `alerts`，显示指标、最差值、阈值、发生时间、单元、趋势入口；无告警时显示“本次判定范围内无失败、无告警”）
- [x] T026 [US3] 新建 `web/src/components/task-detail/kpi/KpiJudgedMetricsTable.tsx`（指标、状态、最差值、阈值、不可靠行、缺失行、标签、趋势入口；按状态与标签筛选；默认严重度排序；分页）与 `KpiMetricEvidenceDrawer.tsx`（来源文件、最差采样时间、数值、阈值、不可靠 / 缺失计数）

**检查点**：从失败与告警点击“趋势”后，趋势视图已选中该指标与单元。

---

## 阶段 6：用户故事 4 - 在任务内查看指标走势和每日健康度（P2）

**目标**：趋势视图提供粒度 / 聚合选择、只读范围、走势、四项统计、日健康度、按天汇总和范围说明。

**独立测试**：小时桶值与手工汇总一致；原始周期点值与源文件一致；无数据段不绘制；日健康度格子状态与该指标一致；按天汇总覆盖全部判定指标（SC-004 / SC-006 / SC-028）。

### 用户故事 4 的测试

- [x] T027 [P] [US4] 在 `tests/test_kpi_series.py` 增加趋势用例：四种聚合的桶值、`(%)` 默认 min、无阈值非比率默认 sum、`points` 不含无数据段、`peak / lowest / mean`、`fail_periods / warn_periods`、`hourly` 日健康度、`daily` 按天汇总、周期 ≥ 60 分钟只允许 `period`、缓存命中与结果版本不符时重算、首次计算与缓存命中的耗时上限（SC-006，宽松断言）（先写，确认失败）
- [x] T028 [P] [US4] 新建 `web/src/components/task-detail/kpi/KpiTrendView.test.tsx`：选择器默认值、范围只读、统计四项、日健康度图例四色、按天汇总列、底部说明（先写，确认失败）
- [x] T029 [P] [US4] 在 `web/e2e/kpi-047-task-result-tab.spec.ts` 增加趋势段：切到趋势、切换粒度与聚合、URL 参数、从告警行进入后指标已选中（先写，确认失败）

### 用户故事 4 的实现

- [x] T030 [US4] 在 `app/services/kpi/series.py` 实现 `build_trend(unit_rows, window, metric, aggregation, granularity)`：按小时或原始周期聚合、`points / peak / lowest / mean / fail_periods / warn_periods / hourly / daily`；`series_cache.py` 增加 `trend-<hash>.json`；`results.load_trend` 与 `api/kpi.py` 趋势接口，非法参数 → `KPI_TREND_PARAM_INVALID`
- [x] T031 [US4] 新建 `web/src/components/task-detail/kpi/KpiTrendView.tsx`（测量单元 / 指标选择、粒度与聚合分段、只读范围、ECharts 走势与阈值线、右侧统计、日健康度、按天汇总、底部范围说明；`KpiTrendChart` 为其内部子组件，不单独建文件；源文件不可用时显示原因）

**检查点**：quickstart §3 逐步可复现；首次 ≤ 3 s、再次 ≤ 1 s。

---

## 阶段 7：用户故事 5 - 多个测量单元时逐个查看（P2）

**目标**：单元切换行按严重度排序并默认选中最差单元；告警区覆盖全部单元；趋势的单元下拉与概览联动。

**独立测试**：两单元样例包中，默认选中含失败的单元；切换后关键指标、判定表、采样概况随之变化；URL `unit` 参数保持（SC-008）。

- [x] T032 [US5] 在 `web/src/components/task-detail/kpi/TaskKpiPanel.test.tsx` 增加单元切换用例（排序、默认选中、URL 参数、切换后各区块刷新）（先写，确认失败）
- [x] T033 [US5] 在 `TaskKpiPanel.tsx` 实现单元切换行，并把 `unit` 传给结论条以外的全部区块与趋势视图
- [x] T034 [US5] 在 `web/e2e/kpi-047-task-result-tab.spec.ts` 增加多单元段：默认单元、切换、刷新保持

---

## 阶段 8：用户故事 6 - 忽略对这个网元没有意义的指标（P2）

**目标**：结果页不判定、不展示、不计数已忽略指标，只显示已忽略数量；趋势下拉不含已忽略指标。

**独立测试**：忽略后判定指标数与总数各减 1、趋势下拉不含；恢复后一致（SC-010）。

- [x] T035 [US6] 在 `tests/test_kpi_evaluator.py` 与 `tests/test_kpi_series.py` 增加：`metrics` 不含 `ignored`、`ignored_metrics` 计数、`judged_metrics` 减 1、趋势接口对已忽略指标返回 `KPI_METRIC_NOT_FOUND`（先写，确认失败）
- [x] T036 [US6] 在 `app/services/kpi/evaluator.py`、`series.py` 跳过已忽略指标；在 `KpiCollapsedSections.tsx` 显示“已忽略 N 个”灰字

---

## 阶段 9：用户故事 7 - 把业务关键指标放到最显眼的位置（P2）

**目标**：基础数据页可标记关键；结果页关键指标卡片显示最近值、状态、迷你走势、最差值与阈值。

**独立测试**：标记两张卡片后概览出现关键指标区，数值与判定表一致；未配阈值卡片显示“未判定”；无关键指标时不显示该区（SC-011）。

### 用户故事 7 的测试

- [x] T037 [US7] 在 `tests/test_kpi_assets_api.py` 增加：`PATCH key=true / false`、忽略互斥 `KPI_METRIC_FLAG_CONFLICT`、`KpiMetric.key` 回显（先写，确认失败）
- [x] T038 [P] [US7] 在 `web/src/pages/MeasurementUnitsPage.test.tsx` 增加“标记关键 / 取消关键”操作用例；新建 `KpiKeyMetricCards.test.tsx`（排序、未判定、无关键指标）（先写，确认失败）

### 用户故事 7 的实现

- [x] T039 [US7] 在 `app/api/kpi.py` 的 `PATCH /api/v1/kpi/metrics/{metric_id}` 接入 `key`；在 `web/src/pages/MeasurementUnitsPage.tsx` 指标表增加“关键”列与操作
- [x] T040 [US7] 新建 `web/src/components/task-detail/kpi/KpiKeyMetricCards.tsx`（按状态严重度再按名称排序；每卡请求小时粒度趋势绘制迷你走势；卡片提供证据抽屉与趋势入口；无关键指标不渲染）

---

## 阶段 10：收尾

- [x] T041 运行 `python build.py verify` 执行 047 样例包，按 quickstart §2～§4 逐步核对并补充 §5 对照表
- [x] T042 运行 `python build.py lint && python build.py test && python build.py contract && python build.py e2e`，确认 046 既有样例与 E2E 不受影响
- [x] T043 更新 `docs/architecture.md`（KPI 结果位置、序列缓存）、`docs/data-model.md`（10.0.0 结果结构、`key_metric`）、`docs/design/DESIGN.md`（趋势视图配色与图例，如需）；检查 `docs/example/real-package-structure.md` 无需变更
- [x] T044 在隔离目录对真实包运行 `tools/verify_real_package.py`（`services/kpi/verification.py` 输出窗口与不可靠计数），运行前后核对 SHA-256 一致；真实包与派生产物不入库

---
## 依赖与并行

- **T002（契约）→ T004 → 其余后端任务**；**T002 → T015 → 全部前端任务**。
- T003 可与 T004～T008 并行；T004～T008 互为 `[P]`。
- US1（T009～T016）是 MVP，其余故事在 US1 完成后可按 US2 → US3 → US4 → US5 → US6 → US7 顺序推进；US6、US7 的后端部分（T035、T037、T039）可与 US2～US4 并行。
- 收尾 T041～T044 依赖全部故事完成。
