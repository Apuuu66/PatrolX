# 实现计划：KPI 基础指标管理与结果工作台重构

**分支**：`feature/044-kpi-base-management` | **日期**：2026-11-30 | **规格**：[spec.md](./spec.md)

**输入**：来自 `/specs/044-kpi-base-management/spec.md` 的功能规格

## 摘要

本功能不复用旧 KPI 任务结果模型，而是以“测量单元 → 指标绑定 → 主行为标签/附加标签 → 任务基线 → 任务私有文件快照 → 按需证据”为主线完整重建 KPI 基础管理和结果工作台。

核心技术路线：

1. 以 v7 OpenAPI 契约为唯一 API 边界，旧 v2/v5/v6 KPI 管理和结果接口不双读、不双写。
2. SQLite 只长期保存测量单元、指标定义/绑定、标签、标签分配、基线、审计、规则归属和台账资产；任务级 KPI 结果、日聚合、原始点不进入长期数据库。
3. `TaskFileCatalog` 改为两阶段：manifest 路径索引与规则路径粗筛先行，KPI selector 只选择已启用测量单元和已确认指标对应 CSV，最后才对目标文件执行 `stat/hash/安全校验`。
4. KPI 规则只做一次文件解析，生成任务私有 result snapshot 和 evidence 文件。读取边界固定为：summary 只读 current+summary；metrics 只读 current+result；evidence 读 current+result+manifest+单个目标 evidence；首屏不读 manifest/config/evidence/CSV/原始点。
5. 发布采用 staging 写入并逐文件 fsync → 跨文件校验 → generation rename/fsync → `publish-intent.json` → 临时 current 写入/fsync → `os.replace(current.json)` → `kpi/` 目录 fsync → `publish-commit.json` → DB completed；成功后才写 `completed`。发布失败保留旧 current，任务不得在 KPI 发布失败时静默显示 `completed`。
6. 前端建立“基础指标”父菜单和四个配置页，任务详情作为 KPI 结果唯一入口；结果页提供“需处理/团队关注/全部指标”三视图和按需证据抽屉。
7. 旧 KPI 结果表、日聚合表、原始点表、旧接口和旧服务在固定 25-name cleanup manifest 下最后删除，不迁移、不回填。

## 技术上下文

**语言/版本**：Python 3.11+；TypeScript 5.6；React 18。

**主要依赖**：FastAPI、Pydantic v2、SQLAlchemy 2、structlog、pandas、pyarrow；前端为 Vite、Ant Design、ECharts、React Router、Vitest、Playwright。

**存储**：SQLite 保存长期配置资产和任务元数据；任务 KPI 结果与证据写入 `output/<task_id>/kpi/`；原始包只读保存在 `uploads/<task_id>/`，不随任务派生数据清理删除。

**测试**：pytest、Ruff、OpenAPI 契约校验、前端 Vitest、Playwright E2E；代表性样例包由 `tests/fixtures/make_real_package.py` 生成。

**目标平台**：离线单节点 Web 服务；桌面浏览器优先；本地 CLI 与在线 API 共用同一巡检器和结果契约。

**性能目标**：

- 代表性参考包 KPI 任务从启动到结果快照发布完成 ≤ 30 秒。
- 结果页首屏 ≤ 2 秒；单指标证据 ≤ 3 秒。
- 结果页首屏 CSV 解析数 = 0、原始点读取数 = 0。
- 范围外 CSV 的 `open/stat/hash/read` 数分别 = 0。
- 单个选中 CSV 最多完整解析一次。
- 普通 E2E、性能、`verify`、`verify-one` 和真实包 A/B 共用同一仓库外非阻塞运行锁，第二个并发实例立即 fail-closed。

**约束条件**：

- 只管理 `Pod Metric Unit` 与 `Container Metric Unit`。
- 不生成派生指标；成功率直接读取源字段。
- 有效点为 `Reliability == "Reliable"` 且 `Cause.strip() == ""`。
- 统计窗口为任务最新有效 `StarTime` 所在 `Asia/Shanghai` 自然日及前两日。
- 只读分卷 `0`，周期顺序为 `15m → 30m → 60m → 5m`，排除 `1440m`。
- CPU 只在当天最大值严格大于冻结基线时需处理；成功率只在当天最低值低于 100% 时需处理；失败数只在当天合计大于 0 时需处理；内存只展示趋势。
- 基线唯一键严格为：版本 + 测量单元 + 对象 + 指标。

**规模/范围**：当前单节点、单任务包、单系统上下文；任务之间串行消费；同一任务内保留既有 EXTRACT → PREPARE → INSPECT 屏障和固定并行度。

## 宪法检查

*门禁：阶段 0 研究前检查；阶段 1 设计后复核。*

| 原则 | 本计划如何满足 |
| --- | --- |
| 离线优先 | 只消费上传/本地归档包，不引入任何在线采集或外部系统连接。 |
| 一个包、一个任务 | 保持 task_id 由包名派生，所有结果和证据写入该任务私有目录。 |
| 真实数据隔离 | 真实包只读；验收使用隔离临时目录和数据库，运行前后核对 SHA-256；Git 不纳入真实包、输出、日志、报告、截图或数据库。 |
| 任务派生数据可丢弃 | 任务 KPI 快照和证据可整体清理；任务清理不得删除 `uploads/<task_id>`、台账、设备、观测、变更审计、规则归属、测量单元、指标、标签、基线和审计。 |
| 效果图确认门禁 | 8 页合成效果图已于 2026-11-29 由用户确认；实现保持已确认的信息层级和关键交互。 |
| 契约驱动 | 先更新 `docs/api/openapi.yaml`，再生成 Pydantic/FastAPI schema 和前端客户端；破坏性变更新增 v7 前缀。 |
| 模式同构 | CLI `verify-one` 与在线任务都使用同一 selector、parser、evaluator 和 snapshot 协议。 |
| 源文件显式匹配 | 普通规则只声明自己的 `source_patterns`；KPI selector 在路径粗筛之后执行，不改变规则隔离。 |
| 增量重跑 | `verify-one` 走 `selector → owner prepare → inspect`，只改动目标规则产物。 |
| 幂等与可追溯 | generation 发布可重复执行；snapshot、manifest、行数、哈希和证据来源可追溯。 |
| 容错 | 单文件无数据、格式不适用或解析失败返回 `skip`/数据异常，不静默中断整个任务。 |
| 安全解压 | 复用现有 manifest v5、路径越界、链接和资源预算防护。 |
| 轻量默认 | 继续使用 SQLite + 文件存储，不引入外部数据库、消息队列或集群依赖。 |
| 测试与展示效果 | 新增代表性合成包、契约测试、集成测试、前端测试和端到端测试；规则逻辑变化升级 `rule_version`。 |

**阶段 0 结论**：通过。

**阶段 1 复核结论**：通过；本计划不引入与宪法冲突的长期 KPI 任务结果表或在线采集能力。

## 项目结构

### 文档（本功能）

```text
specs/044-kpi-base-management/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── kpi-v7-api.md
│   └── task-result-files.md
├── checklists/
│   └── requirements.md
├── assets/
│   └── 00-contact-sheet.png ... 08-tag-dictionary.png
└── tasks.md                 # 由 setup-tasks.sh 生成
```

### 源代码（仓库根目录）

```text
app/
├── api/
│   ├── router.py             # 挂载 v7/v2 路由；共享热点，单写
│   └── kpi_v7/
│       ├── __init__.py       # v7 路由包壳，单写
│       ├── dependencies.py   # 权限、错误和共享依赖
│       ├── results.py        # 结果查询端点
│       ├── evidence.py       # 证据端点
│       ├── config.py         # 配置端点
│       ├── baselines.py      # 基线端点
│       └── tags.py           # 标签字典端点
├── models/
│   ├── db.py                 # 长期配置资产模型与 v7 迁移；单写
│   └── kpi_v7.py             # v7 DTO
├── inspectors/
│   └── kpi/
│       └── measurement.py    # 规则入口，调用 v7 service
├── services/
│   ├── executor.py           # 两阶段 catalog 与执行集成；单写
│   ├── tasks.py              # KPI 发布成功后才终态；单写
│   ├── retention.py          # 通用 purge service；保留上传包、清理任务派生数据；单写
│   ├── scanning/
│   │   └── catalog.py        # manifest 路径索引与按需 resolve；单写
│   └── kpi_v7/
│       ├── config.py         # 测量单元、指标、标签、基线配置服务
│       ├── config_snapshot.py # 任务冻结配置快照；单写
│       ├── discovery.py      # 任务发现候选与冲突；单写
│       ├── selector.py       # 路径粗筛后的 KPI 文件选择
│       ├── parser.py         # CSV 单次解析与窗口过滤
│       ├── evaluator.py      # 五类行为判定
│       ├── snapshot.py       # generation 写入、校验、原子切换
│       ├── evidence.py       # 按指标读取任务证据
│       └── query.py          # summary/metrics/evidence 只读查询；单写
└── core/
    ├── config.py
    └── logging.py

web/src/
├── App.tsx                   # 路由；单写
├── layouts/MainLayout.tsx    # 菜单；单写
├── api/http.ts               # HTTP 封装；单写
├── api/client.ts             # OpenAPI 生成；单写
├── theme.css                 # 全局主题；主控单写
├── pages/
│   ├── MeasurementUnitsPage.tsx
│   ├── MetricsLabelsPage.tsx
│   ├── BaselineManagementPage.tsx
│   ├── TagDictionaryPage.tsx
│   ├── TaskDetailPage.tsx     # 任务 KPI 唯一入口
│   └── TaskKpiResultPage.tsx  # 结果工作台
└── components/kpi-v7/
    ├── KpiResultViews.tsx
    ├── KpiMetricResultsTable.tsx
    ├── KpiEvidenceDrawer.tsx
    └── config/
        ├── MeasurementUnitsEditor.tsx
        ├── MetricsLabelsEditor.tsx
        ├── BaselineEditor.tsx
        └── TagDictionaryEditor.tsx

tests/
├── contract/
├── integration/
├── kpi_v7/
│   ├── test_selector.py
│   ├── test_parser.py
│   ├── test_evaluator.py
│   ├── test_snapshot.py
│   └── test_retention.py
├── fixtures/
│   └── make_real_package.py
└── e2e/
```

**结构决策**：沿用现有 `app/api → app/services → app/inspectors/models` 分层。KPI v7 的解析、判定、快照、证据拆成 `app/services/kpi_v7/` 下的聚焦模块；共享热点仍由单 writer 修改。前端四个配置页独立成文件，结果工作台组件拆分为视图、表格、证据抽屉，避免继续扩大现有单体页面。

### 单写 owner

以下文件/服务在实现期间只由一个 owner 修改；其他代理只消费接口，不得并行改写：

| 文件/服务 | 唯一 owner | 边界 |
| --- | --- | --- |
| `app/services/kpi_v7/config_snapshot.py` | T010/T011A/T011B Snapshot owner | 任务启动前冻结配置快照、摘要和只读访问；T011A 唯一拥有发布协议，T011B 唯一拥有证据存储。 |
| `app/services/kpi_v7/discovery.py` | T007/T008A/T008B Selector owner | T008A 只选择文件，T008B 只登记选中文件中的发现候选/冲突，不扫描范围外 CSV。 |
| `app/services/kpi_v7/query.py` | T016/T017 API owner | 只实现 summary、metrics、evidence 的只读装配，不写 snapshot。 |
| 通用 purge service（`app/services/retention.py`） | T015A 独占公共 service；T015B 原地改写/替换 retention seed/spec 与独立配置 | KPI retention 只删除 `output/<task_id>/kpi/`，保留 uploads、报告、任务元数据和配置资产；任务重跑覆盖/清除 completed fence，未 completed 不得映射 `410 scene_cleaned`；T015B 不得迁移/拆分 `seed_kpi_measurement_history.py`，也不得改 T004A1 占有的公共 launcher、默认 Playwright 配置或 package scripts。 |
| 前端 runtime owner | MAIN（T018A1/T018A2） | `web/src/api/client.ts`、`http.ts`、`web/package*.json` 的生成/接线只由 MAIN 修改；页面不得手写路径。T018A1 先提供生成式客户端，T018A2 在 T019C 后复核 v7 operation equality、生成文件 drift 和零 drift；旧 operation 清零归 T049C/T050。 |
| `web/src/theme.css` | 主控 owner | 全局主题、状态色和跨页面样式统一由主控修改，页面代理不得并行改本文件。 |

## 阶段 0：研究与技术决策

详见 [research.md](./research.md)。阶段 0 冻结以下决策：

1. **Catalog 两阶段**
   - `TaskFileCatalog.build()` 只建立 manifest 路径索引，不读取文件内容、不做全量 SHA-256。
   - 规则 `source_patterns` 先对路径做 `re.fullmatch()` 粗筛。
   - KPI selector 读取冻结配置中的测量单元/指标来源映射，只选择目标 CSV。
   - 只对最终选中的路径执行 `resolve_verified()`：安全检查、`stat`、SHA-256 校验。
   - 范围外文件不得 `open/stat/hash`；manifest 本身的验证不等同于对全部 catalog 文件做内容校验。

2. **KPI 选择器与执行**
   - 选择器只基于路径和已确认配置，不打开 CSV。
   - 任务发现只在固定 Pod/Container 测量单元内登记选中文件中出现的未知对象、指标和绑定；不得为发现而扫描全部 CSV。未知测量单元始终按范围外排除，不创建第三类测量单元。
   - 规则只接收 selector 产出的文件集合；`verify-one` 也走同一路径。
   - 单个选中 CSV 由 `parser.py` 完整解析一次，后续 evaluator、snapshot、evidence 复用解析结果。
   - KPI 私有 prepare 禁用通用 prepare 缓存：不得读取或写入通用 prepare marker，不得依据 owner Python 文件 SHA-256 命中/复用缓存；KPI 结果复用只服从 snapshot generation 协议。

3. **KPI 计算口径**
   - 窗口以任务最新有效 `StarTime` 的 `Asia/Shanghai` 自然日为锚点，向前 2 个自然日。
   - 只读分卷 `0`；周期按固定优先级选择首个可用周期，不混合周期。
   - 有效点为 `Reliability == "Reliable"` 且 `Cause.strip() == ""`。
   - CPU、成功率、失败数、内存和仅展示按 spec 的严格边界执行，不生成派生指标。
   - `rule_version` 从 `3.4.0` 升级并冻结为 `7.0.0`。

4. **任务结果文件**
   - 结果目录固定为 `output/<task_id>/kpi/`。
   - generation 目录包含 `manifest.json`、`config-snapshot.json`、`summary.json`、`result.json`、`evidence/`。
   - `current.json` 是唯一活动指针；切换使用 `os.replace()`。
   - 发布顺序固定为：独占锁与恢复闸门 → staging 写入并逐文件 fsync → schema/哈希/行数/窗口/对象/周期/generation 归属跨文件校验 → generation rename 与 generation/generations 目录 fsync → `publish-intent.json` → 临时 current 写入/fsync → `os.replace(current.json)` → `kpi/` 目录 fsync → `publish-commit.json` → 任务状态 `completed`。
   - `publish-intent.json` 和 `publish-commit.json` 必须携带单调递增的 `publish_epoch` 与 `transaction_id`；新发布开始前先退役或按 epoch 排除旧 commit，禁止新 intent 与旧 commit 混合判定。
   - 任一写入、校验、切换或 fsync 失败都保留旧 current；首次发布失败没有旧 current 时，读取返回 `409 kpi_result_not_ready`。
   - 清理任务派生数据时只删除 `output/<task_id>/kpi/`，不得删除整个 `output/<task_id>/`。

5. **数据库资产边界**
   - 长期表：测量单元、指标定义/绑定、标签、标签分配、基线、基线修订、配置审计、幂等响应。
   - 任务级 `kpi_v7_task_publication_states` 只保存发布状态投影和恢复游标；`publish-intent/current/publish-commit` 仍是文件系统权威。
   - 保留表：台账、设备、观测、变更审计、规则归属、任务最小元数据、auth、schema_migrations。
   - 删除表：旧 KPI 结果、日聚合、原始点 generation/file/lease、旧团队关注、旧维护操作和旧恢复审计。
   - 删除使用固定 25-name cleanup manifest：23 个当前可能存在的旧表 + 2 个历史 no-op tombstone；只允许精确名称 allowlist，不使用 `%kpi%`、`kpi_*`、前缀、正则或动态发现。

6. **发布语义**
   - KPI snapshot 发布是任务进入 completed 的前置条件。
   - 发布异常必须返回稳定失败状态和原因，不得只记录日志。
   - 旧活动 generation 在新 generation 成功切换前保持可读。
   - current 切换后目录 fsync 失败时按冻结协议恢复旧 current；恢复失败返回 `kpi_publish_state_uncertain`，不得把新 generation 混入旧结果。
   - 任务文件锁先于单任务数据库状态事务获取；数据库 committed/completed 投影只能前向修复，不得回滚已提交文件系统。
   - 不发布新旧混合结果；前端旧任务没有 v7 snapshot 时显示重建提示，不打开页面时隐式全量重算。

7. **前端**
   - 路由和菜单以确认的效果图为依据。
   - `/dicts` 保持普通数据字典；KPI 标签字典走 `/tag-dictionary`。
   - 团队关注只是附加标签筛选，不建独立关系表。
   - 结果首屏只请求 summary 和 metrics；summary 只读 current+summary，metrics 只读 current+result 根索引及至多 8 个 result/index shard；首屏不读 manifest/config/evidence/CSV/原始点。证据抽屉打开后才读取 current+result 根索引、至多 1 个 lookup shard、至多 1 个 result row shard、manifest 和恰好 1 个目标 evidence。

## 阶段 1：设计与契约

阶段 1 产物：

- [data-model.md](./data-model.md)：实体、表、唯一键、状态、审计和删除边界。
- [contracts/kpi-v7-api.md](./contracts/kpi-v7-api.md)：v7 API 路径、DTO、错误码和权限。
- [contracts/task-result-files.md](./contracts/task-result-files.md)：任务私有文件 schema 和原子发布协议。
- [quickstart.md](./quickstart.md)：实现、验证、真实包验收步骤。

阶段 1 输出必须先于实现代码审查通过。T001 先冻结 `docs/api/openapi.yaml`、Pydantic DTO、错误码、`KpiUnitBundleRef`，并使用仓库外临时输出验证前端类型生成；此时应用尚未挂载 v7 路由，因此不得运行完整 `build.py contract`，也不生成或修改仓库内 `web/src/api/client.ts`。T017 建立 v7 API 包壳，T018A1 在 API 契约冻结后生成运行时客户端，页面可先消费；T019C 在全部领域 API 完成后验证运行时 equality；T018A2 随后复核生成客户端 drift；T018B 在页面完成后接入 Shell。T019B 在 T017/T019A 后挂载基础 runtime。T049B 仅在旧 KPI 请求数为 0 后，精确停止注册旧 routes、删除 OpenAPI 旧 paths 和旧客户端调用，再次运行契约、客户端生成和“旧路径未注册”测试。旧表删除只在 T053 执行。

## 阶段 2：实现任务编排

任务文件 `tasks.md` 是实现唯一清单；本节冻结依赖、写入边界和旧阶段编号到新任务编号的映射。任务编号含 A/B 子任务时，必须按顺序完成同一功能边界内的子任务。

### 任务组映射

| 任务组 | 冻结任务编号 | 说明 |
| --- | --- | --- |
| 契约与质量门禁 | T001、T003A、T003B | OpenAPI/DTO/错误码、普通测试排除性能目录、深度契约 equality |
| 数据与配置基础 | T005A、T005B、T006 | schema/bootstrap、repository、配置写服务与导入 |
| 扫描与判定 | T007、T008A、T008B、T009 | Catalog、selector、discovery、parser/evaluator |
| 快照与查询 | T010、T011A、T011B、T016、T017 | 配置冻结、发布/恢复、evidence store、query、API package shell |
| 执行与生命周期 | T012A、T012B、T013、T014、T015A、T015B | executor/unit_runtime、measurement 接线、终态发布、retention |
| 前端公共基础 | T018A1、T018A2、T018B | 生成式客户端、运行时复核、App/Layout/TaskDetail Shell |
| 规则归属迁移 | T019A、T019B、T019C | v2 规则归属迁移、基础挂载、全部领域 API 后的运行时 equality |
| 用户故事 1/2 | T021-T031 | 结果 API/页面、证据 API/抽屉、分故事 E2E |
| 用户故事 3/4/5 | T032-T048 | 配置 API、页面、baseline freeze、标签字典与分故事 E2E |
| 测试基建 | T002-T004、T003、T004A1、T004A2 | 合成夹具、性能探针、v7 E2E harness 与真实上传 smoke |
| 退役与性能 | T049A、T049B、T049C、T050、T051、T052 | 旧前端/route/客户端退役、完整旅程 E2E、独立性能门禁 |
| 最终交付 | T053、T054、T055、T056 | 固定 25-name cleanup、全量门禁、真实包 A/B、Git 审计 |

### T001 契约冻结（单写）

**目标**：v7 API、DTO、错误码、结果文件 schema、`rule_version=7.0.0`、仓库外临时前端生成类型和 `KpiUnitBundleRef` 边界先冻结；T001 不生成或修改仓库内 `web/src/api/client.ts`，首次正式生成由 T018A1 负责。

**文件**：`docs/api/openapi.yaml`、`app/models/kpi_v7.py`、`tests/contract/test_kpi_v7_contract.py`。

**验收**：YAML 可解析；DTO/错误码/路径名契约测试通过；404/409/410/424/500 稳定错误语义覆盖；`KpiUnitBundleRef` 仅允许五字段和受限路径；仓库外临时前端生成类型包含全部 v7 operation；旧 v2/v5/v6 路径不被新页面引用。T001 不运行完整 `build.py contract`，该命令留到路由接线后。

### T002-T004、T003A/T003B 夹具、探针与质量门禁

**T002**：扩展 `tests/fixtures/make_real_package.py`，生成固定时间戳、固定 ID、字节级幂等的 KPI v7 合成包；覆盖 CPU、成功率、失败数、内存、无基线、无有效点、未知指标、缺失文件和多个周期。

**T003**：在 `tests/performance/` 建立范围外 CSV `open/stat/hash/read`、首屏 evidence 读取和单 CSV 完整解析计数探针；计数缺失必须 fail-closed。

**T003A**：修改 `build.py`、`tests/build/test_build_quality.py` 并新增 `app/core/run_lock.py` / `tests/build/test_run_lock.py`。普通 Python 测试唯一入口固定为 `"$PYTHON" build.py test`，其内部显式排除 `tests/performance`；后端和前端性能唯一入口分别为 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend` 与 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`。运行锁文件必须位于仓库外，采用非阻塞、fail-closed 的进程级独占锁，第二实例立即非零失败；普通 E2E、性能、`verify`、`verify-one` 和真实包 A/B 全部接入。顶层 `verify` 持锁，子命令只继承并校验已获取的令牌/FD，禁止重复建锁形成自锁。

**T003B**：在 T001、T003A 完成后串行修改 `app/contract/export.py`、`tests/test_contract.py`、`build.py`、`tests/build/test_build_quality.py`，把 OpenAPI 门禁扩展为完整深度比较；不得与 T003A 并行写这两个共享文件。

**T004**：接入合成包并校验 SC-012、固定时间戳、重复生成哈希和真实数据路径隔离。

### T004A1/T004A2 v7 E2E harness

**目标**：在 `web/e2e/start-backend.sh`、v7 专用默认 launcher、Playwright 配置和 fixture manifest 中提供可重复 harness。

**硬约束**：

- 默认 v7 E2E 配置只运行 v7 specs；旧 v6 specs/seed 由 `web/playwright.v6-local.config.ts` 承载，并提供显式 legacy script；不得让默认 v7 配置收集或调用旧 v6 seed。
- 所有 database、port、uploads、output、trace、test-results 必须写入仓库外的 `$PATROLX_EVIDENCE_ROOT`；functional、retention、perf 配置互相排除。
- 通过真实上传/执行路径生成 snapshot，禁止手写 `current.json`；result/evidence ID 必须从发布结果、`current.json`、manifest 或 API 派生，fixture manifest 只能记录派生后的实际值。
- 提供受 T003A 运行锁保护的 `npm e2e` 与 `"$PYTHON" build.py e2e` 显式集成；运行锁不得被 package script、默认配置或 launcher 绕过。
- T004A1 固定 task ID、时间和配置实体 ID，禁止预固定 result/evidence ID；T004A2 从发布结果派生实际 ID。
- 禁止调用旧 v6 seed；
- manifest 至少包含任务 A/B、result/evidence ID、损坏 evidence、预期计数、baseline revision、配置实体和 cleaned task；
- Playwright 固定 `workers: 1`、`fullyParallel: false`、`reuseExistingServer: false`；
- `T026/T031/T037/T043/T048` 必须依赖 T004A1；T004A2 依赖 T004A1、T014、T019C、T018B。

### T005A/T005B DB、Bootstrap 与仓储

**T005A**：`app/models/db.py`、`app/services/task_db.py`、`tests/test_kpi_v7_schema_bootstrap.py`，建立 v7 共 11 张表：9 张配置表，加上 `kpi_v7_idempotency_records` 与 `kpi_v7_task_publication_states`；同时完成固定 Pod/Container 单元幂等初始化、revision/唯一键/外键和 schema/bootstrap 边界。

**T005B**：`app/services/kpi_v7/repository.py`、`tests/test_kpi_v7_repository.py`，实现仓储查询和 revision 读取；不得由其他代理并行修改 `db.py`/`task_db.py`。

**验收**：保留资产主键和摘要不变；T005A 不验证 T053 删除后的 `create_all()`；旧 ORM 到 T053 才移除。

### T006 配置服务、导入与审计

**文件**：`app/services/kpi_v7/config.py`、`app/services/kpi_v7/imports.py`、`tests/test_kpi_v7_config_core.py`。

**验收**：整批导入原子提交；未知指标默认 `display_only`；标签颜色、revision、审计和幂等作用域 `(actor, operation, key)` 在同一事务；失败请求不消费幂等；同键异指纹稳定冲突。

### T007/T008A/T008B 扫描、选择与发现

**T007**：`app/services/scanning/catalog.py` 两阶段 Catalog；build 只读 manifest 建路径索引，`resolve_verified()` 才做安全校验、stat、SHA-256；范围外文件不得进入 resolve。

**T008A**：`app/services/kpi_v7/selector.py` 只基于冻结配置和路径选择 CSV；3 天窗口、分卷 0、周期 `15m → 30m → 60m → 5m`；不查询 mutable DB。依赖 T007 和 T010。

**T008B**：`app/services/kpi_v7/discovery.py` 只扫描选中文件，登记未知对象/指标/绑定候选；未知测量单元不得写入配置。依赖 T005B、T006、T008A、T009。

### T009 parser/evaluator

**文件**：`app/services/kpi_v7/parser.py`、`evaluator.py`、对应测试。

**验收**：单 CSV 完整解析一次；有效点 `Reliability == "Reliable"` 且 `Cause.strip() == ""`；CPU、成功率、失败数、内存、仅展示边界正确；`rule_version=7.0.0`；不修改 `app/inspectors/kpi/measurement.py`。

### T010/T011A/T011B 配置快照、发布与证据

**T010**：`config_snapshot.py` 在任务进入 KPI 计算前冻结固定单元、已确认绑定、标签颜色、基线值和 revision；测试文件固定为 `tests/test_kpi_v7_config_snapshot_core.py`。

**T011A**：`result_lock.py`、`snapshot.py` 实现共享读/独占写锁、root/result/index shard、staging → 校验 → rename/fsync → `publish-intent.json` → `current.json` 原子切换 → `publish-commit.json`、GC/purge 恢复闸门。测试文件固定为 `tests/test_kpi_v7_snapshot.py`。

**T011B**：`evidence.py` 实现单 evidence 存储和读取；测试文件固定为 `tests/test_kpi_v7_evidence_store.py`。首屏不得预生成证据，损坏 evidence 不得拖垮 result snapshot。

**发布终态**：只有 snapshot 发布成功且 `publish-commit` 持久化后任务才能 completed；发布失败保留旧 current 或返回 `kpi_result_not_ready`。

### T012A/T012B Executor 与 unit_runtime

**文件**：`app/services/executor.py`、`app/services/unit_runtime.py`、`tests/test_executor_kpi_v7.py`、`tests/test_unit_runtime.py`。

**验收**：T012A 接入 selector 和 `KpiUnitBundleRef`，补全 worker→父进程的 bundle ref 通道，父进程重开/校验 bundle，完整 CSV/evidence 不进入 spawn 返回值，范围外 CSV `open/stat/hash/read=0`；T012B 在 T012A 后串行禁用 KPI 通用 prepare marker 和 owner Python SHA 缓存，并统一 `verify-one --rule kpi.measurement_units` 路径。

### T013 inspector、T014 lifecycle、T015A/T015B retention

**T013**：`app/inspectors/kpi/measurement.py` 是唯一 owner；接线 T009 结果到 T011A/T011B snapshot/evidence；单文件失败只产生 skip/error，不中断任务；`rule_version=7.0.0`。

**T014**：`app/services/tasks.py`、`app/cli.py` 清理旧 v6 terminal publication wiring，在线与 CLI 统一为 v7 终态发布门禁；保持任务锁 → DB 状态事务顺序；增加 import smoke、在线执行和 CLI 执行测试，确保两条路径都只认 `publish-commit` 与 `kpi_v7_task_publication_states`。T014 与 T015A/T015B 写集互斥。

**T015A/T015B**：T015A 清理旧 `TaskKpi*` model/service 依赖，只删除 `output/<task_id>/kpi/`，保留 `task_data_purge_jobs`、uploads、报告、任务元数据和 v7 配置/台账资产；任务重跑必须覆盖或清除旧 completed fence，未 completed 时不得映射 `410 scene_cleaned`。T015B 原地改写/替换 `seed_retention.py`、`retention.spec.ts`，保留独立 `playwright.retention.config.ts` 并建立 v7 measurement-history 覆盖；不得迁移或拆分 `seed_kpi_measurement_history.py`，该旧 seed 由 T049A 逐文件退役。两者均核对原包 SHA-256、size、mtime_ns。

### T016/T017/T019B 查询、API shell 与挂载

**T016**：`app/services/kpi_v7/query.py` 只读装配 summary/metrics/evidence；summary 只读 `current+summary`，metrics 只读 `current+result`，evidence 才读 `current+result+manifest` 和单目标证据。

**T017**：建立 `app/api/kpi_v7/__init__.py`、`dependencies.py`、API shell 测试；实现权限、错误结构和路由包导入边界；不修改 `app/api/router.py`/`app/main.py`，不实现领域端点。

**T019B**：依赖 T017 与 T019A，修改 `app/api/router.py`、`app/main.py`，挂载 v7 包和 v2 迁移路由；旧 v5/v6/v2 路由暂时保留；只运行基础挂载与路由快照测试，不在领域 API 未完成时断言完整 OpenAPI/运行时 equality。完整 equality 由 T019C 负责。

### T018A1/T018A2/T018B 前端 runtime 与 Shell

**T018A1**：`web/src/api/client.ts`、`http.ts`、`web/package.json`、`web/package-lock.json`；引入 `openapi-fetch`，页面不得手写 v7 路径；在 T001 的 OpenAPI 契约冻结后执行，页面可先消费。

**T018A2**：在 T019C 后重新运行生成器，只验证 v7 operation equality、生成文件 drift 和零 drift；旧 operation 清零由 T049C/T050 完成，不在本任务提前宣称。

**T018B**：只修改 `web/src/App.tsx`、`web/src/layouts/MainLayout.tsx`、`web/src/pages/TaskDetailPage.tsx`；在四个配置页和结果页完成后接入基础指标菜单、四个路由和任务详情唯一 KPI 入口。依赖闭包为 `T024/T025/T025B/T030B/T034/T035/T040/T046`。

### T019A 规则归属迁移

**文件**：`app/services/rule_network_assignments.py`、`app/api/rule_network_assignments_v2.py`、OpenAPI 迁移段落、`tests/test_rule_network_assignments_v2.py`。

**验收**：4 paths / 4 operations 迁移到 `/api/v2/rule-network-assignments`；四张资产表保留；不修改 `router.py`/`main.py`；不删除旧路由。

### T020 文档同步

更新 `docs/architecture.md`、`docs/data-model.md`、`docs/design/mechanisms.md`、`docs/design/DESIGN.md`；明确最近 3 天、v7 snapshot、旧 v6 退役和 Pod/Container 范围；文档不得再写 7 日趋势或 v6 快照。

### T021-T031 结果与证据

**T021-T023**：结果 API 契约、`app/api/kpi_v7/results.py`、summary/metrics 读取预算和 shard 上限测试。首屏不得读 evidence/manifest/CSV/原始点。

**T024/T025/T025B**：结果页、视图/表格、固定排序 `当前判定 → 昨日趋势 → 重要级别 → 稳定标识`、主行为/附加标签/测量单元/关键字组合筛选。禁止风险排序，禁止团队关注独立关系表。

**T027-T029**：evidence 契约和 API；测试文件固定为 `tests/test_kpi_v7_evidence_integration.py` 与 `tests/test_kpi_v7_api_evidence.py`；单目标、3 天窗口、损坏恢复和对象边界。

**T030A/T030B**：T030A 只拥有 `KpiEvidenceDrawer`；T030B 只在结果页表格“查看”动作做窄接线，依赖 `T024/T025/T025B/T030A`；不得重写结果视图。

**T031/T026**：分故事 E2E，必须依赖 T004A1；证据首屏请求数为 0。

### T032-T037 测量单元与指标标签

**T032/T033**：配置 API 契约和 `app/api/kpi_v7/config.py`；测量单元、对象、指标、绑定、确认/忽略/冲突修复；viewer 可写必须失败。

**T034/T035**：`MeasurementUnitsPage.tsx`、`MetricsLabelsPage.tsx` 及私有编辑抽屉；固定只有 Pod/Container；主行为固定枚举可编辑，附加标签多选。

**T036/T037**：discovery config 测试和 US3 页面 E2E；T036 依赖 `T008B/T005B/T006`，T037 只覆盖 US3，不承担完整八入口。

### T038-T043 基线

**T038/T039**：基线 API 契约与 `app/api/kpi_v7/baselines.py`；只能编辑既有身份的值，清空用 `after_value=null` 原子进入 `no_baseline`，不允许创建/删除身份。

**T040/T041**：基线页面和服务层清空/revision/并发/审计测试；T041 依赖 `T006/T010/T039`。

**T042**：`tests/test_kpi_v7_config_snapshot_freeze.py` 后端冻结测试；依赖 `T006/T010`，不依赖 T040，不重复 T011A/T011B/T014 的发布协议或终态断言。

**T043**：任务 A/B 基线 E2E；A 已发布结果不变，B 使用新值或 no_baseline；依赖 T004A1。

### T044-T048 标签字典

**T044/T045**：标签 API 契约和 `app/api/kpi_v7/tags.py`；附加标签字典、颜色、使用中删除冲突、主行为只读；不建立团队关注关系表。

**T046/T047**：`TagDictionaryPage.tsx`、标签分配/组合筛选/审计服务测试；T047 依赖 `T006/T045/T016`。

**T048**：新增标签、分配指标、结果筛选和删除阻断 E2E；依赖 T025B、T044-T047、T046、T018B、T004A1。

### T049A/T049B/T049C 旧入口退役

**T049A**：将 `InspectorsPage.tsx` 的旧 v6 规则归属调用迁移到 `/api/v2/rule-network-assignments`，并按 `legacy-cleanup-allowlist.json` 逐文件移除旧 KPI 页面、旧前端调用和旧 v6 specs/seed/launcher；禁止删除整个 `web/e2e/`，不得触碰 T004A1/T015B/T052 新增资产。不修改 `router.py`、`main.py`、OpenAPI；完成旧前端字符串扫描。

**T049B**：只处理 `app/api/router.py`、`app/main.py`、`app/api/kpi_v6.py`、`docs/api/openapi.yaml`、退役测试；明确拥有 `app/api/kpi_v6.py`，精确退役 33 paths / 38 operations，保留 4 paths / 4 operations 的 v2 规则归属迁移；不重做 T019A。

**T049C**：在 T049B 后重新运行 `gen-web-api`，断言退役 operation 为 0、生成客户端无 drift 且前端不再引用旧 KPI operation。

### T050-T052 E2E、性能

**T050**：完整 8 个页面入口 + 9 张 PNG 口径的功能 E2E；`00-contact-sheet.png` 只是总览，不是第 9 个入口；依赖 T049C/T004A2；主控串行运行。

**T051/T052**：分别编写后端和前端性能门禁；T051 依赖 T049B，T052 依赖 T049C；必须使用 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend` / `perf-web`，并获取 T003A 同一运行锁；缺计数、缺 trace 或无法观测必须失败，不能 skip；主控串行独占 CPU、磁盘、端口、数据库和浏览器。

### T053 旧结构删除（单写，最后执行）

**文件**：`app/models/db.py`、`app/services/task_db.py`、旧 KPI services/seed/fixture/tests，以及 `tests/test_kpi_v7_legacy_cleanup.py`。

**验收**：只按固定 25-name cleanup manifest（23 个当前旧表 + `task_kpi_points`、`task_kpi_points_v6` 两个历史 no-op tombstone）执行，48 个 `deletion_candidates` 不是删除批次；删除顺序固定为子表/引用表在前、父表在后，并在同一事务内按 allowlist 逐表 DROP，禁止 `kpi_*`、`%kpi%`、前缀、正则或动态发现；删除旧 ORM 和 repair/init/seed 调用；事务内执行 `PRAGMA foreign_key_check`，二次 `init_db()`/`Base.metadata.create_all()` 不重建旧表；`schema_migrations` 既有记录不变，只新增 `044_drop_legacy_kpi_tables_v7`；保留资产 inventory 的计数/业务键/摘要前后相等。开始前必须逐条核验 allowlist 中 20 条 `requires_main_confirmation` 均有 owner 且 `decision_status=planning_frozen`。完成后执行 import smoke：`import app.services.tasks`、`import app.services.retention`，并确认 `app.api.kpi_v6` 已删除或 router 不再引用。T053 不修改 `app/api/router.py`、`app/main.py`、`app/api/kpi_v6.py` 或 OpenAPI。

### T054-T056 全量门禁、真实包与交付

**T054**：T053 后先重跑 T051/T052 并保留证据，再区分依赖安装锁与运行锁：`"$PYTHON" build.py lock --check` 只检查依赖安装锁，`"$PYTHON" build.py run-lock --check` 只检查 T003A 运行锁。随后由主控严格串行执行 `"$PYTHON" build.py lint`、`"$PYTHON" build.py test`、`"$PYTHON" build.py contract`、`"$PYTHON" build.py gen-web-api`、`"$PYTHON" build.py verify`、`"$PYTHON" build.py verify-one --rule kpi.measurement_units`、`"$PYTHON" build.py web-build`、`"$PYTHON" build.py e2e`、`( cd web && npm test )`。普通 Python 测试唯一入口是 `"$PYTHON" build.py test`，不得再直接运行 pytest；OpenAPI → 生成客户端 → 前端构建必须串行。

**T055**：仓库外真实包 A/B，各自独立 input/output/database/port/process/browser context；开始前冻结并记录真实包绝对路径（仅运行现场使用）、SHA-256、size、mtime_ns、省份、运营商、产品形态、版本，以及预期 KPI、失败项和空状态，运行前后重新核对。当前没有已确认真实包路径时必须阻塞，禁止用合成包替代。运行前核对 required 四文件 `tdd-ledger.md`、`sc-coverage-matrix.md`、`fixture-provenance.json`、`legacy-cleanup-allowlist.json` 和 8 个页面入口 + 9 张 PNG 口径；不依赖旧 KPI 表；真实数据不入 Git；E2E/性能/verify 禁止并行。

**T056**：最终 Git 审计、显式暂存、中文 Conventional Commits；required 四文件必须齐全，并逐项核对 9 张 PNG（`00-contact-sheet.png` 至 `08-tag-dictionary.png`）和 8 个页面入口。主控负责 fast-forward 合入 `main`、推送 `origin/main` 和远端核验。

## 复杂度跟踪

| 复杂度项 | 为什么需要 | 更简单替代方案及拒绝原因 |
| --- | --- | --- |
| KPI selector 与两阶段 catalog | 避免全量 stat/hash 和范围外 CSV 解析 | 只在规则内过滤文件仍会在 catalog build 阶段全量校验，无法满足性能门禁。 |
| 任务私有 generation 文件 | 首屏和证据按需读取，数据库不保存任务级 KPI 结果 | 只把结果塞回 SQLite 会继续扩大数据库并导致首屏查询慢。 |
| 原子 current.json 切换 | 重跑和发布失败时避免新旧混合 | 直接覆盖 result.json 会在中途失败时破坏旧结果可读性。 |
| v7 破坏性契约 | 彻底移除旧 KPI 管理和结果包袱 | 兼容旧表/旧接口会形成双写双读和长期迁移负担。 |
| 共享热点单写 | 防止多 agent 同时改 OpenAPI、DB、executor、前端客户端产生冲突 | 多写并行会让合并成本和回归风险超过并行收益。 |

## 实施门禁

1. 规划产物提交到 `main` 前，必须完成 `speckit-analyze` 和两份只读 review。
2. 创建实现 worktree 前检查 `git worktree list` 和分支；当前目录必须是对应实现 worktree。
3. 每个实现任务必须先写失败测试，再最小实现，再跑定向测试并提交单一主题 commit。
4. 禁止 `git add -A`；暂存前检查 `git status --short` 和 `git diff --cached --name-status`。
5. T053 旧结构删除只能在 T001 至 T052 的新链路、功能 E2E 和独立性能门禁通过后执行，不得与其他写任务并行；顺序固定为 T053 → 重跑 T051/T052 → T054 → T055 → T056。
6. 合入后验证只跑一次；非 fast-forward 或代码树发生变化时重新验证。
