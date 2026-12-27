# 实现计划：047 KPI 巡检结果并入任务详情（概览与趋势）

**分支**：`feature/047-kpi-task-result-tabs` | **日期**：2026-12-26 | **规格**：[spec.md](./spec.md)

**输入**：来自 `/specs/047-kpi-task-result-tabs/spec.md` 的功能规格；阶段 0/1 产物：[research.md](./research.md)、[data-model.md](./data-model.md)、[contracts/](./contracts/)、[quickstart.md](./quickstart.md)。

## 摘要

本功能把 KPI 结果从独立页面改为 KPI 规则的结构化详情，任务详情不再分裂 KPI 与普通规则两个世界，并把“结论是否可信”做成可查看的数据：概览按“结论条 → 单元切换 → 失败与告警 → 关键指标 → 全部判定指标 → 折叠的仅展示指标与采样概况”排布，趋势提供小时 / 原始周期的序列、日健康度和按天汇总。判定只使用每单元最近两天（不少于 8 个周期）的数据；第一阶段不区分对象，结果按单元 × 指标组织；测量指标新增“忽略”和“关键”两个人工标记。

技术方案：后端在 046 的单一实现上增量演进——抽出 `reader.py` 共用解析，新增 `window.py`（判定窗口）、`aggregation.py`（聚合策略）、`series.py`（时间线 / 趋势 / 日健康度，按结果版本缓存）；评估器改为按窗口、按单元 × 指标输出并在 summary 内嵌告警清单，`rule_version` 升为 `10.0.0`；结果接口整体替换对象分页为指标分页，新增时间线与趋势接口；`kpi_metrics` 增加 `key_metric`。前端删除独立页面、入口卡片和 KPI 页签，`RuleDetailPage` 对 `kpi.measurement_units` 渲染结构化详情（`?kpiView=&unit=&metric=`），组件拆到 `components/task-detail/kpi/`。样例包新增 `KPI_047_Task_Result_Tab_UMF_20261226.zip`，E2E 新增规则详情完整路径并修正 046 的入口断言。

## 技术上下文

**语言/版本**：Python 3.11+（后端）、TypeScript（前端，Vite + React）

**主要依赖**：FastAPI、Pydantic v2、SQLAlchemy（SQLite）；标准库 `csv` / `datetime` / `hashlib`；前端 Ant Design、ECharts（`web/src/lib/echarts` 按需引入）、生成的 openapi-fetch 客户端

**存储**：SQLite `kpi_metrics.key_metric`（旧库幂等补列）；任务派生数据 `output/<task_id>/kpi/{summary.json, results/<unit_code>.json, cache/<unit_code>/*.json}` 与 `prepared/kpi.measurement_units/snapshot.json`

**测试**：pytest（单元 / 集成 / 契约）、Vitest（组件）、Playwright E2E、`tests/fixtures/make_real_package.py` 样例包

**目标平台**：Linux/macOS 单节点，Docker 可选

**性能目标**：代表性包首次打开趋势 ≤ 3 s、再次打开 ≤ 1 s（SC-006）；真实包（约 70 个 KPI 文件）单单元时间线 / 趋势计算内存不超过 256 MB

**约束条件**：完全离线；一个包一个任务一个目录；真实包只读且不入 Git；`build.py` 唯一构建入口；OpenAPI 先行；不兼容旧结果与旧页面；不新增逐采样点持久化；不区分对象

**规模/范围**：1 条规则升级、3 个新接口 + 1 个删除 + 2 个变更、1 列、约 10 个前端组件、1 个新样例包、1 个新 E2E

## 宪法检查

*门禁：必须在阶段 0 研究前通过。阶段 1 设计后重新检查。*

| 原则 | 结论 | 落地方式 |
| --- | --- | --- |
| 通用网元巡检平台 | ✅ | 关键 / 忽略是指标资产的人工标记，不按名称自动推断；判定窗口为规则常量而非网元分支；聚合默认由阈值方向和列名约定决定，可在请求中覆盖 |
| 离线优先 | ✅ | 时间线与趋势只读任务解压现场 |
| 一个包、一个任务 | ✅ | 结果、缓存只写 `output/<task_id>/kpi/` |
| 真实数据隔离 | ✅ | 样例全部合成并进 `make_real_package.py`；真实包验收走隔离目录 + SHA-256 前后核对；效果图真实数据版本不入库 |
| 任务派生数据可丢弃 | ✅ | `cache/` 位于 `kpi/` 下，随留存清理与任务删除级联；清理后接口返回 `TASK_DATA_PURGED` |
| 效果图确认门禁 | ✅ | 概览图与趋势图均于 2026-12-26 重排并经用户确认，spec 状态行已更新为“效果图已确认” |
| 契约驱动 | ✅ | 先改 `docs/api/openapi.yaml`；对象分页整体删除、指标分页新增，不改 v1 既有字段含义；前端只用生成客户端 |
| 模式同构 / 设计模式 | ✅ | 解析（reader）、窗口（window）、聚合（aggregation 策略）、序列（series）分离；CLI 与 API 共用评估器 |
| 巡检器插件架构 | ✅ | `kpi.measurement_units` 仍为普通注册规则；只递增 `rule_version`，不新增执行器分支 |
| 规则私有预处理 | ✅ | 快照结构不变，只冻结 `key`；prepare 缓存指纹纳入 `key` |
| 幂等与可追溯 | ✅ | 评估器写结果前清空缓存；缓存键含结果版本；证据保留最差采样点 |
| 必须验证 / 展示效果 | ✅ | 单元 + 集成 + 契约 + E2E；样例包追加 047 数据；quickstart 逐条可复现 |

## 项目结构

### 文档（本功能）

```text
specs/047-kpi-task-result-tabs/
├── plan.md              # 本文件
├── research.md          # 阶段 0 输出
├── data-model.md        # 阶段 1 输出
├── quickstart.md        # 阶段 1 输出
├── contracts/
│   └── kpi-v1-result-api.md
└── tasks.md             # 阶段 2 输出（speckit-tasks）
```

### 源代码（仓库根目录）

```text
app/
├── api/kpi.py                         # 结果接口：首屏、指标分页、时间线、趋势；PATCH 指标 key
├── models/db.py                       # kpi_metrics.key_metric + 幂等补列
├── models/kpi.py                      # KpiMetric.key、KpiMetricResult 扩展、KpiUnitResult/Summary 10.0.0、序列 DTO、错误码
├── inspectors/kpi/measurement.py      # rule_version 10.0.0（逻辑不变）
├── services/kpi/
│   ├── reader.py                      # 新：文件 → UnitRow（从 evaluator 抽出）
│   ├── window.py                      # 新：判定窗口
│   ├── aggregation.py                 # 新：聚合策略与默认值
│   ├── series.py                      # 新：时间线、趋势、日健康度、按天汇总
│   ├── series_cache.py                # 新：按结果版本的响应缓存
│   ├── evaluator.py                   # 改：按窗口、单元 × 指标评估；summary 内嵌 alerts；清缓存
│   ├── results.py                     # 改：load_unit_metrics / load_timeline / load_trend；旧版本 → 409
│   ├── metrics.py                     # 改：key 标记与互斥校验
│   ├── snapshot.py                    # 改：冻结 key
│   ├── cache.py                       # 改：资产指纹纳入 key
│   ├── task_summary.py                # 改：摘要字段随 10.0.0
│   └── verification.py                # 改：真实包核对脚本输出窗口与不可靠计数
├── services/report.py                 # 改：KPI 段落读取 10.0.0 摘要字段
└── reports/templates/report.html.j2   # 改：KPI 段落按单元 × 指标展示

deploy/config/kpi_formats.yaml         # 不变

web/
├── src/
│   ├── App.tsx                        # 删除 /tasks/:taskId/kpi 路由
│   ├── layouts/MainLayout.tsx         # 删除 KPI 结果标题项
│   ├── utils/taskDetailFilters.ts     # TaskDetailTab 增加 kpi；kpiView / unit / metric 参数
│   ├── api/kpi046.ts                  # 新增指标分页、时间线、趋势、key 封装
│   ├── pages/TaskDetailPage.tsx       # 移除 KPI 页签，统一规则列表进入规则详情
│   ├── pages/MeasurementUnitsPage.tsx # 指标表增加关键列与操作
│   ├── pages/TaskKpiResultPage.tsx    # 删除（含测试）
│   ├── pages/TaskDetailPage.test.tsx # 改：KPI 页签移除、规则详情入口保留
│   └── components/task-detail/kpi/
│       ├── TaskKpiPanel.tsx           # 状态、分段、单元切换
│       ├── KpiConclusionBar.tsx
│       ├── KpiAlertsSection.tsx
│       ├── KpiKeyMetricCards.tsx
│       ├── KpiJudgedMetricsTable.tsx
│       ├── KpiCollapsedSections.tsx   # 仅展示指标 + 采样概况
│       ├── KpiSamplingTimeline.tsx
│       ├── KpiTrendView.tsx           # 选择器、走势图（内部子组件）、日健康度、按天汇总
│       └── KpiMetricEvidenceDrawer.tsx
└── e2e/
    ├── kpi-047-task-result-tab.spec.ts  # 新
    ├── kpi-046-units-result.spec.ts     # 入口断言改为规则详情
    ├── start-backend-046.sh             # 同时生成 047 样例包
    └── ../playwright.config.ts          # testMatch 覆盖 046/047

tests/
├── fixtures/make_real_package.py      # build_kpi_047_fixture
├── test_kpi_window.py                 # 新
├── test_kpi_series.py                 # 新（聚合、时间线、趋势、日健康度、缓存）
├── test_kpi_evaluator.py              # 改：去对象、窗口、alerts、key
├── test_kpi_results_api.py            # 改：新接口与错误码
├── test_kpi_assets_api.py             # 改：key 标记
├── test_kpi_task_summary.py           # 改：摘要字段
├── test_kpi_report.py                 # 改：报告 KPI 段落
└── contract/                          # OpenAPI 快照
```

**结构决策**：沿用单一仓库的 `app/` + `web/` 结构；后端新增四个职责单一的小模块，不引入新的包或第三方依赖；前端组件按概览区块拆分在 `components/task-detail/kpi/`，页面只负责编排。

## 设计要点（阶段 1）

1. **判定与序列同源**：`reader.read_unit_rows()` 一次解析单元选中文件 → `window.resolve_window()` → 评估器判定并落盘 `window_*`；序列接口重新读取源文件后用同一窗口函数过滤，保证首屏与趋势口径一致。
2. **结果版本即缓存版本**：`generated_at` 由评估器每次运行写入，缓存文件携带 `result_version`，评估器清空 `cache/`，读取校验版本；不新增任何版本表或逐点存储。
3. **首屏一次请求**：summary 内嵌 `alerts`，单元切换只拉 `.../metrics`；时间线与趋势按需加载；关键指标卡的迷你走势按指标请求小时粒度趋势（命中缓存，并发请求）。
4. **地址栏是唯一状态源**：规则详情视图、单元、指标都写入查询参数；刷新、前进后退、从告警行进入趋势都靠参数还原。
5. **状态色沿用**：pass 绿、warn 黄、fail 红、error 灰、skip 蓝；不可靠用现有 `unreliable` 色。

## 需求追踪

| 规格 | 落点 | 里程碑 |
| --- | --- | --- |
| FR-001～005 规则详情路由、地址栏、六种状态、分段 | `taskDetailFilters.ts`、`TaskDetailPage`、`TaskKpiPanel` | M5 |
| FR-006～010 结论条、单元切换、失败与告警 | `KpiTaskSummary.alerts`、`KpiConclusionBar`、`KpiAlertsSection` | M2 / M5 |
| FR-011、019、023～025 关键指标 | `key_metric`、`KpiMetric.key`、`KpiKeyMetricCards`、基础数据页操作 | M1 / M5 |
| FR-012、017、018、022 判定指标表、证据、仅展示、已忽略计数 | `KpiUnitMetricPage`、`KpiJudgedMetricsTable`、`KpiMetricEvidenceDrawer` | M3 / M5 |
| FR-013～016 折叠区、采样概况、时间线、不可靠指标 | `KpiTimelineResponse`、`KpiCollapsedSections`、`KpiSamplingTimeline` | M3 / M5 |
| FR-020～022 忽略 | 046 已有 `ignored`；评估器与序列接口跳过；计数展示 | M2 / M3 |
| FR-026～032 趋势 | `aggregation.py`、`series.py`、`KpiTrendResponse`、`KpiTrendView` | M1 / M3 / M5 |
| FR-033～035 缓存、接口、契约先行 | `series_cache.py`、`results.py`、OpenAPI | M0 / M3 |
| FR-036 去对象 | `KpiUnitResult.metrics`、删除对象分页 | M0 / M2 |
| FR-037～040 判定窗口、规则版本 | `window.py`、`evaluator.py`、`rule_version 10.0.0` | M1 / M2 |
| SC-001～012 | quickstart §5 对照表；样例包 `KPI_047_*`；E2E `kpi-047` | M4 / M6 / M7 |

## 里程碑

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| M0 契约 | OpenAPI：删除对象分页、新增指标分页 / 时间线 / 趋势、`KpiMetricPatchRequest.key`、10.0.0 Schema；`build.py contract` 通过 | 契约测试、`gen-web-api` |
| M1 后端基础 | `reader.py` 抽取（行为不变）；`window.py`；`aggregation.py`；`key_metric` 列 + DTO + 指纹 | 单元测试：解析等价、窗口 2 天 / 8 周期 / 不足 8、聚合默认值 |
| M2 评估器 | 去对象、按窗口评估、`KpiMetricResult` 扩展、summary `alerts`、`task_summary`、`rule_version 10.0.0`、清缓存 | `test_kpi_evaluator`：SC-003/009/010 的数据层断言；CLI 与 API 一致 |
| M3 序列与接口 | `series.py`、`series_cache.py`、`results.py`、`api/kpi.py`；错误码 | `test_kpi_series`、`test_kpi_results_api`：SC-002/004/005/006、409/410 |
| M4 样例包 | `build_kpi_047_fixture`；看护测试 | 固定时间戳、幂等、既有样例不变 |
| M5 前端 | 删除独立页；规则详情与地址栏；概览组件；趋势组件；基础数据页关键操作；`kpi046.ts` | Vitest 组件测试；`web-build` |
| M6 E2E、报告与文档 | `kpi-047` E2E、修正 046 入口、launcher、`testMatch`；报告 KPI 段落改读 10.0.0 摘要；更新 `docs/architecture.md`、`docs/data-model.md`、`docs/design/DESIGN.md`（如需） | `build.py e2e`；lint / test / verify 全绿 |
| M7 真实包验收 | `tools/verify_real_package.py` 隔离目录运行 | SHA-256 前后一致；窗口与不可靠计数与源文件一致 |

依赖：M0 → M1 → M2 → M3 → M4 → M5 → M6 → M7；M4 可与 M3 并行。

## 风险与对策

| 风险 | 对策 |
| --- | --- |
| 旧任务结果在新模型下不可读 | 以 `rule_version` 判定 → `409 KPI_RESULT_OUTDATED`，页面提示重跑，不迁移 |
| 时间格式多样（带时区 / 不带 / 其他） | `fromisoformat` 优先，失败计入 `invalid_time_rows`，不中断任务；真实包验收核对 |
| 同一周期多行（多对象）导致“采样条数”歧义 | 明确 `sample_rows`（行）与 `period_count`（周期）两个字段；页面“采样”展示周期数并在悬停说明行数 |
| 大文件重复解析影响趋势首开 | 只解析选中文件、只取窗口内行；响应级缓存；真实包性能验收 |
| 删除独立页面导致旧链接 404 | 规格要求不兼容；`MainLayout` 标题与路由同步删除，E2E 断言入口不存在 |
| 046 E2E 与 047 E2E 共用隔离后端 | `workers: 1`；launcher 一次生成两份样例包；两份 spec 分别使用不同任务名 |

## 已确认事项

| 编号 | 事项 | 结论 |
| --- | --- | --- |
| D1 | 结果去对象化、接口整体替换 | spec FR-036；新路径替换旧对象分页 |
| D4 | 时间线显示上限 | 720 格，超出按小时聚合 |
| D8 | 047 样例包内容 | 两单元：15 分钟 10 天 + 1440 分钟 3 行 |

## 设计后宪法复核

- 单一实现与单一配置来源：通过（在 046 模块内增量，不新增平行实现）。
- 契约：新路径新增、旧对象分页删除、`KpiMetricPatchRequest` 只增字段；v1 既有字段含义不变。
- 预置数据：无新增预置；关键与忽略均为人工标记。
- 宪法版本：不要求修改宪法。
- 效果图：概览与趋势均已确认，无遗留待办。
