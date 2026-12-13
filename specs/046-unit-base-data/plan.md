# 实现计划：046 测量单元基础数据

**分支**：`feature/046-unit-base-data` | **日期**：2026-12-14 | **规格**：[spec.md](./spec.md)

**输入**：来自 `/specs/046-unit-base-data/spec.md` 的功能规格；阶段 0/1 产物：[research.md](./research.md)、[data-model.md](./data-model.md)、[contracts/](./contracts/)、[quickstart.md](./quickstart.md)。

## 摘要

本功能把 KPI 巡检的基础数据模型重写为「通用网元巡检平台」的一部分：测量单元是全局资产（`unit_code` 身份、归属网元类型、启停、版本、审计），只能通过资源目录导入或任务识别候选经人工确认进入系统；测量指标从属于单元、由任务自动登记、默认仅展示；异常识别第一阶段只用直接阈值（逐采样点判定，最差聚合到对象与单元）；标签只挂在指标上，只用于筛选。

技术方案：新建无版本后缀的 `app/services/kpi/` 模块与 `kpi_*` 长期表，重写 `kpi.measurement_units` 规则（`rule_version` 9.0.0）：私有 prepare 冻结快照并登记候选/指标，INSPECT 用标准库 `csv` 逐文件判定并把结果写入 `output/<task_id>/kpi/`；表头/元数据对照配置放在 `deploy/config/kpi_formats.yaml`（默认 + 按网元类型覆盖，英文正确、中文占位）。接口统一到 `/api/v1/kpi/*`，前端用三个页面替换现有全部 KPI 页面。v6/v7/v8 的代码、表、配置、测试与前端一并退役，消除三套平行实现。

**已确认**（2026-12-14，research D1、D9）：整体退役 v6/v7/v8 及其基线/对比/导出能力；资源目录 CSV 多值分隔符使用 `|`。

## 技术上下文

**语言/版本**：Python 3.11+（后端）、TypeScript（前端，Vite + React）

**主要依赖**：FastAPI、Pydantic v2、SQLAlchemy（SQLite）、python-multipart；标准库 `csv` / `re` / `unicodedata` / `hashlib`；前端 Ant Design、ECharts、TanStack Query（沿用现有）

**存储**：SQLite 长期表 `kpi_*`（Base.metadata.create_all）；任务派生数据 `output/<task_id>/prepared/kpi.measurement_units/snapshot.json`、`output/<task_id>/kpi/{summary.json,results/}`；配置文件 `deploy/config/kpi_formats.yaml`

**测试**：pytest（单元 / 集成 / 契约）、Playwright E2E、`tests/fixtures/make_real_package.py` 样例包

**目标平台**：Linux/macOS 单节点，Docker 可选

**性能目标**：代表性样例包 KPI 规则 prepare + inspect ≤ 现有 v8 水平；真实包（约 70 个 KPI 文件）INSPECT 阶段内存不超过 512 MB

**约束条件**：完全离线；一个包一个任务一个目录；真实包只读且不入 Git；`build.py` 唯一构建入口；中英文档；**零兼容**——彻底废弃 v6/v7/v8 历史设计，无兼容路由/配置/数据迁移/行为开关（research D16）；新模块按设计模式组织（注册表、策略化格式解析、仓储/服务分层、状态化文件归属）

**规模/范围**：约 11 张表、20 个接口、3 个前端页面、1 条规则、1 份配置；删除约 14k 行旧实现

## 宪法检查

*门禁：必须在阶段 0 研究前通过。阶段 1 设计后重新检查。*

| 原则 | 结论 | 落地方式 |
| --- | --- | --- |
| 通用网元巡检平台 | ✅ | 单元/指标/阈值/标签均为可版本化资产；网元类型来自分类配置而非代码；对照配置按网元类型组织；无预置单元；v7/v8 平行实现删除，只保留一套实现与一个配置来源 |
| 离线优先 | ✅ | 只读已解压文件，无任何在线采集 |
| 一个包、一个任务 | ✅ | 结果只写 `output/<task_id>/`；候选 upsert 属于全局资产登记，不存任务结果 |
| 真实数据隔离 | ✅ | 样例全部合成并进 `make_real_package.py`；真实包验收走隔离目录 + SHA-256 前后核对 |
| 任务派生数据可丢弃 | ✅ | 快照/结果/汇总均在任务目录，随任务级联删除；接口对已清理任务返回 `TASK_DATA_PURGED` |
| 效果图确认门禁 | ✅ | 8 张效果图已由用户确认（提交 `91cb226`） |
| 契约驱动 | ✅ | 先改 `docs/api/openapi.yaml` 再实现；前端只用生成客户端；v7/v8 路径删除属整体替换而非修改 v1 字段语义 |
| 模式同构 | ✅ | 候选登记、指标登记、判定逻辑在规则与 service 层，CLI 与 API 共用 |
| 巡检器插件架构 | ✅ | `kpi.measurement_units` 为普通注册规则，完整元数据；执行器删除 KPI 专属分支 |
| 源文件显式匹配 | ✅ | `source_patterns` 匹配 `kpi/**`，`source_refs=["kpi_all"]`，`run_on_no_match=True`；不依赖其他规则 |
| 增量重跑 | ✅ | `verify-one` 复用 prepare 缓存快照，只重写本规则 JSON |
| 解压先行 | ✅ | 规则只读 `output/<task_id>/kpi/` |
| 规则私有预处理 | ✅ | 快照写入 `prepared/kpi.measurement_units/`，缓存键为规则代码 SHA-256 |
| 幂等与可追溯 | ✅ | 候选按 `name_norm` upsert；指标按 `(unit, column_norm)` upsert；每条告警内嵌来源文件/对象/时间/数值/阈值 |
| 轻量默认 | ✅ | SQLite + 文件；标准库 csv；无新依赖 |
| 数据分页默认 | ✅ | 所有数据列表 `page_size` 默认 10（contracts §0）；`/tags/options` 为字典不分页 |
| 容错 | ✅ | 单文件解析失败 → `format_error` 计数 + 结构化日志，不中断任务；无单元 → `skip` |
| 输入文本编码兼容 | ✅ | CSV 经统一解码入口（UTF-8 / GB18030） |
| 安全解压 | ✅ | 不涉及新的解压逻辑 |
| 时间、命名与日志 | ✅ | `*_at` UTC；`kpi_*` 表小写复数；structlog 带任务/规则上下文 |
| 存储与运行时数据（SQLite 为界面唯一来源） | ✅（说明） | 长期资产与任务摘要计数在 SQLite；KPI 判定结果与现有 v8 一样属于任务派生文件、无数据库行，因此不触发「数据库行仍存在时必须从 SQLite 读取」的约束；任务列表只读 SQLite 上的 `metadata.kpi_summary` |

## 项目结构

### 文档（本功能）

```text
specs/046-unit-base-data/
├── spec.md              # 需求规格（已定稿）
├── plan.md              # 本文件
├── research.md          # 阶段 0：现状与决策 D1–D14
├── data-model.md        # 阶段 1：表结构与任务产物
├── quickstart.md        # 阶段 1：验证手册
├── contracts/
│   ├── kpi-v1-api.md    # /api/v1/kpi 接口与错误码
│   └── task-kpi-files.md# 任务目录产物与写入责任
├── assets/              # 已确认的效果图
└── tasks.md             # 阶段 2（speckit-tasks 生成）
```

### 源代码（仓库根目录）

```text
app/
├── models/
│   ├── kpi.py               # Pydantic 契约模型（请求/响应/枚举）
│   └── db.py                # SQLAlchemy 长期表 kpi_*；预置标签种子；_LEGACY_KPI_DROP_GROUPS 增加 v7/v8 表
├── api/
│   └── kpi.py               # /api/v1/kpi 路由（单元、候选、导入、指标、阈值、标签、任务结果）
├── services/
│   ├── kpi/
│   │   ├── __init__.py
│   │   ├── normalization.py # 名称/列名归一化、建议编码
│   │   ├── formats.py       # kpi_formats.yaml 加载、校验、SHA 缓存
│   │   ├── units.py         # 单元 CRUD、别名、审计、启停
│   │   ├── candidates.py    # 候选 upsert、确认/归入/忽略/恢复
│   │   ├── imports.py       # 单元目录 / 名称对照表 CSV 预览与原子提交、导入事件
│   │   ├── metrics.py       # 指标登记、忽略、名称对照匹配、打标
│   │   ├── thresholds.py    # 阈值设置/清除、校验、审计
│   │   ├── tags.py          # 标签 CRUD、预置种子
│   │   ├── files.py         # 文件名解析、文件归属、周期/分卷选择（prepare 与结果页共用）
│   │   ├── snapshot.py      # prepare：冻结快照、候选/指标登记
│   │   ├── evaluator.py     # INSPECT：读文件、对象维度、逐采样判定、聚合
│   │   ├── results.py       # 任务结果读取（summary / unit / files）
│   │   └── task_summary.py  # attach_task_summary 读取 kpi/summary.json
│   ├── bootstrap.py         # 改为种子化新标签；删除 ensure_kpi_v8_presets
│   ├── executor.py          # 删除 KPI 专属 selector / KpiUnitBundleRef
│   ├── tasks.py             # 删除 _verify_kpi_v7_snapshot
│   ├── retention.py / task_db.py / store.py / report.py  # 去除 v7/v8 耦合，读取新 summary
│   └── kpi_v7/、kpi_v8/、kpi_measurement_units.py         # 删除
├── inspectors/kpi/measurement.py   # 重写：prepare + inspect，rule_version 9.0.0
└── contract/export.py              # 删除 pending_kpi_v7/v8_runtime.json 引用
deploy/config/
└── kpi_formats.yaml         # 表头/元数据对照：defaults + profiles 覆盖；en 完整，zh 占位
deploy/config/kpi_presets.yaml      # 删除
docs/
├── api/openapi.yaml         # 新增 /api/v1/kpi/*；删除 /api/v7|v8/kpi/*
├── architecture.md / data-model.md / design/mechanisms.md   # 更新 KPI 章节
tests/
├── test_kpi_*               # 新：normalization / formats / files / snapshot / evaluator / units / candidates / imports / thresholds / tags / api / task_summary
├── contract/test_kpi_v1_contract.py
├── test_kpi_v7_*、test_kpi_v8_*、contract/test_kpi_v7|v8_*、kpi_v7_* 辅助  # 删除
├── test_executor_kpi.py     # 替换 test_executor_kpi_v7.py：规则按普通 source_refs 执行
└── fixtures/make_real_package.py  # 去 kpi_v7 依赖；追加 046 英文/中文样例包
tools/verify_real_package.py        # 改用新模块
web/
├── src/api/                 # 删除 kpiV7.ts、kpiV8.ts；使用生成客户端
├── src/pages/
│   ├── MeasurementUnitsPage.tsx   # 重写：候选 / 单元列表 / 单元详情（指标、阈值、标签）
│   ├── TagDictionaryPage.tsx      # 重写
│   └── TaskKpiResultPage.tsx      # 重写
│   └── MetricsLabelsPage.tsx、BaselineManagementPage.tsx、KpiMetricMaintenancePanel  # 删除
├── src/components/kpi/      # 新组件；删除 components/kpi-v7/
└── e2e/kpi-046-*.spec.ts    # 新 E2E；删除 kpi-v7-*、v8 夹具清单
```

**结构决策**：后端沿用 `api → services → inspectors/models` 分层，service 按职责拆成小模块（替代 v7/v8 的单文件巨型模块），便于逐模块测试；规则文件只做编排，解析与判定逻辑在 service 中以便 CLI/API 复用。前端沿用现有页面路由（`/measurement-units`、`/tag-dictionary`、`/tasks/:taskId/kpi`），删除 `/metrics-labels` 与 `/baselines` 路由，页面内结构按已确认效果图。

## 数据模型摘要

长期表（详见 [data-model.md](./data-model.md)）：

| 表 | 作用 | 关键约束 |
| --- | --- | --- |
| `kpi_units` | 测量单元 | `unit_code` UQ 不可改；`network_element_types` ⊂ 分类 profiles；无删除 |
| `kpi_unit_aliases` | 名称/别名 | `name_norm` 全局 UQ |
| `kpi_unit_audits` | 单元变更记录 | 每次 revision 变化一条 |
| `kpi_unit_candidates` | 任务发现候选 | `name_norm` PK；三态 |
| `kpi_metrics` | 指标 | `(unit_id, column_norm)` UQ；`ignored` |
| `kpi_metric_thresholds` / `kpi_threshold_audits` | 直接阈值与审计 | 与指标 1:1；方向校验 |
| `kpi_tags` / `kpi_metric_tags` | 标签与打标 | 预置 `preset_key`；标签不参与判定 |
| `kpi_metric_name_lookup` | 可选名称对照表 | 只补 ID/中文名 |
| `kpi_import_events` | 导入事件 | 预览不落业务表；提交原子 |

任务产物：`prepared/kpi.measurement_units/snapshot.json`（冻结）、`kpi/summary.json`、`kpi/results/<unit_code>.json`。

## 实施阶段与里程碑

> 每个阶段的详细任务、文件路径与 TDD 顺序在 `tasks.md` 中生成；此处只固定阶段边界与验收口径。实现分支：`feature/046-unit-base-data`，worktree `.worktrees/feature-046-unit-base-data`。

| 阶段 | 内容 | 里程碑 / 验收 |
| --- | --- | --- |
| M0 契约先行 | 更新 `docs/api/openapi.yaml`（新增 `/api/v1/kpi/*`，删除 v7/v8 路径），`python build.py contract` 通过 | 契约测试通过，前端客户端可生成 |
| M1 基础层 | `app/models/kpi.py`、`db.py` 新表与标签种子、`normalization.py`、`formats.py` + `kpi_formats.yaml`、`files.py` | 单元测试：归一化、配置校验（错误即失败）、文件名/归属/周期选择 |
| M2 资产服务 | `units.py`、`candidates.py`、`imports.py`、`metrics.py`、`thresholds.py`、`tags.py` + 路由 | API 测试覆盖 CRUD、冲突、原子导入、阈值校验、审计 |
| M3 规则重写 | 重写 `inspector`：prepare 快照 + 登记；INSPECT 判定；`task_summary.py`；执行器/任务/报告去耦 | 集成测试：空库 → skip + 候选；确认后 → 匹配；周期/分卷；不可靠/未判定/缺失；`verify-one` 可用 |
| M4 退役旧实现 | 删除 v6/v7/v8 代码、表（固定表名 drop）、配置、测试、`kpi_presets.yaml`；清理 `build.py` perf 入口、`export.py`、`tools/verify_real_package.py` | 全仓无 `kpi_v7|kpi_v8` 引用；旧表在升级时被删除并记录 |
| M5 前端 | 生成客户端；重写三个页面；删除旧页面/组件/E2E | `python build.py e2e` 覆盖候选确认、阈值设置、结果页；`web-build` 通过 |
| M6 样例与文档 | `make_real_package.py` 去 v7 依赖并追加 046 样例包；更新架构/数据模型/机制文档 | `python build.py verify`、`lint`、`test` 全绿；quickstart 逐条可复现 |
| M7 真实包验收 | 隔离目录运行 `tools/verify_real_package.py` | SHA-256 前后一致；输出候选数/归属/周期/判定汇总 |

阶段间依赖：M0 → M1 → M2 → M3 → M4 → M5 → M6 → M7。M4 必须在 M3 通过后进行，避免中间状态无 KPI 实现。

## 旧实现退役清单

| 范围 | 动作 |
| --- | --- |
| `app/services/kpi_v7/`、`kpi_v8/`、`kpi_measurement_units.py` | 删除 |
| `app/api/kpi_v7/`、`kpi_v8/` | 删除 |
| `app/models/kpi_v6.py`、`kpi_v7.py`、`kpi_v8.py` | 删除；表名加入 `_LEGACY_KPI_DROP_GROUPS` |
| `app/models/db.py` | 删除 `ensure_kpi_v7_schema` 与 v7 标签种子；新增 `kpi_*` 表与预置标签种子 |
| `app/services/bootstrap.py` | 删除 `ensure_kpi_v8_presets` |
| `executor.py`、`tasks.py`、`retention.py`、`task_db.py`、`store.py`、`report.py` | 删除 v7/v8 专属逻辑；`attach_task_summary` 改读新模块 |
| `deploy/config/kpi_presets.yaml` | 删除（宪法禁止预置测量单元） |
| `build.py` 性能入口、`app/contract/export.py` pending 文件、`tools/verify_real_package.py` | 改接新模块或删除 |
| 测试：`test_kpi_v7_*`、`test_kpi_v8_*`、`contract/test_kpi_v7|v8_*`、`kpi_v7_*` 辅助脚本 | 删除并以新测试替换 |
| 前端：`kpiV7.ts`、`kpiV8.ts`、`components/kpi-v7/`、`MetricsLabelsPage`、`BaselineManagementPage`、`KpiMetricMaintenancePanel`、`e2e/kpi-v7-*` | 删除 |
| `make_real_package.py` | 内联 `CALL_METRIC_COLUMNS` 等常量，保持既有样例包可生成 |

随之移除的能力：v7 基线/证据库/对比/导出、v8 基线建议/待处理项/预置阈值、v7 任务发布状态与 KPI 专属清理 fence。

## 风险与对策

| 风险 | 对策 |
| --- | --- |
| 一次性删除量大，中间提交不可运行 | 按 M0→M6 顺序提交；M3 完成前不删旧代码；每阶段 lint/test 通过 |
| 旧环境数据库存在 v7/v8 表 | 固定表名 drop + `schema_migrations` 记录；启动幂等 |
| 真实文件表头与合成样例差异 | `tools/verify_real_package.py` 输出 `format_error`/`unrecognized` 明细；对照配置可按网元类型覆盖 |
| 候选登记在 prepare 中写库，verify-one 复用缓存时不再登记 | 符合「同一名称只登记一次」；首次执行已登记 |
| 结果 JSON 过大 | 结果只存最差采样点与计数，不存全部采样点；对象分页由 API 过滤 |
| 前端删除页面导致路由/菜单残留 | 全仓 grep `kpiV7|kpiV8|kpi-v7|BaselineManagement|MetricsLabels`，E2E 覆盖菜单入口 |

## 已确认事项

| 编号 | 事项 | 结论 |
| --- | --- | --- |
| D1 | 整体退役 v6/v7/v8（含基线、对比、导出、发布状态） | 确认退役（2026-12-14 用户确认） |
| D9 | 资源目录 CSV 多值分隔符 | `|` |

## 设计后宪法复核

- 单一实现与单一配置来源：通过（v7/v8 删除，`kpi_presets.yaml` 删除）。
- 预置数据：标签按规格预置在数据库种子中；测量单元/指标/阈值无任何预置。
- 契约：`/api/v1/kpi` 为新增资源；v7/v8 路径随实现删除，不修改 v1 既有字段。
- 宪法版本：本计划不要求修改宪法（3.1.0 已包含通用平台原则）。
