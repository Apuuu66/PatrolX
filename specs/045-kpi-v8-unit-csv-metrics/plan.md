# 实现计划：KPI 基础指标可用性重构

**分支**：`feature/kpi-v8-unit-csv-metrics` | **日期**：2026-12-02 | **规格**：[spec.md](./spec.md)

**输入**：`/specs/045-kpi-v8-unit-csv-metrics/spec.md`（已 clarify + review，决策见 Clarifications 与 review D1–D3=A）

## 摘要

045 在 044 的基础设施（安全解压、任务文件目录、发布协议、运行锁、执行契约）之上重建 KPI 基础指标链路，核心路线：

1. **资源模型**：`MU_ / ME_ / UNIT_` 三前缀、单下划线；资源只描述自身（编码、中英文名、计量单位），不声明单元—指标关系。指标语义键 = 规范化英文名；`ME_211` 式编码仅作外部标识。
2. **零配置可用**：文件选择只依赖“启用单元 + 文件识别片段”；片段默认由英文名派生、可覆盖。全新环境预置 + 导入即可产出结果，不写库、不确认绑定。
3. **绑定 = 任务表头观测事实**：身份 `(unit, source_column_key)`，随任务快照冻结，不进长期库；人工只做“忽略某列”。
4. **发现两阶段读**：PREPARE 读全部候选文件表头并集（不读数据行）+ 资源匹配 + 对象发现；INSPECT 只读默认分卷 0 + 首个选中周期。
5. **判定可配置**：阈值/严重级/持续条件全部进配置与快照；默认预置为合理值（成功率 99.9%、失败数 5、持续 3 点），基线按 `(版本, 单元, 列)` + 可选对象选择器，最具体者胜。
6. **新契约 `/api/v8/kpi`**：v7 端点冻结不删除；v8 不迁移、不导出 v7 配置，升级提示一次。
7. **真实包验收工装**：隔离运行 + SHA 前后核对 + 摘要（含每单元目录命中率基线）+ 黄金期望 diff。
8. **里程碑交付**：M1 让真实结构合成包零配置跑通并可用工装验收；M2 补治理与判定配置；M3 补报告/对比/文档退役。

## 技术上下文

- Python 3.11+ / FastAPI / Pydantic v2 / SQLAlchemy 2 / structlog / pandas；前端 React 18 + TS + Vite + AntD + ECharts。
- 存储：SQLite 长期资产（新表前缀 `kpi_v8_`，v7 表保留只读）；任务派生数据写 `output/<task_id>/kpi_v8/`。
- API：新增 `/api/v8/kpi` 前缀；`docs/api/openapi.yaml` 为唯一契约源；生成前端客户端。
- 测试：pytest + Ruff + 契约校验 + Vitest/Playwright；合成包 `tests/fixtures/make_real_package.py` 扩展；真实包只在仓库外隔离运行。
- 性能沿用 SC-020：任务 ≤ 30s、首屏 ≤ 2s、证据 ≤ 3s、范围外 CSV open/stat/hash/read = 0、单 CSV 解析 ≤ 1 次。
- 运行锁沿用 044 的 `app/core/run_lock.py`（E2E/性能/verify/verify-one/真实包 A/B 共用）。

## 宪法检查

| 原则 | 满足方式 |
| --- | --- |
| 离线优先 | 只消费上传包；无在线采集。 |
| 单包单任务单输出 | v8 产物全部位于 `output/<task_id>/kpi_v8/`，不跨任务写。 |
| 契约先行 | T001 先冻结 v8 OpenAPI + DTO + 契约测试，再实现。 |
| 解析失败不中断 | 逐文件 try/except → 状态 + 原因；单元间隔离（FR-040）。 |
| 原始包只读 | 发现阶段只读表头行；评估只读选中文件；FR-039 + harness SHA 核对。 |
| 真实数据不入 Git | harness 强制隔离目录；`.gitignore` 白名单不放宽；夹具只增合成数据。 |
| 规则不互依赖 | 发现留 `kpi.measurement_units` 私有 prepare；无新规则间依赖。 |
| rule_version | v8 判定/发现逻辑变更 → `kpi.measurement_units` 升 `rule_version`。 |
| 效果图门禁 | UI 改动实现前先在 `specs/045/design/mockups/` 出合成效果图并经用户确认。 |

## 项目结构

### 新增/修改（仓库根）

```
app/api/kpi_v8/            # __init__.py, resources.py, units.py, metrics.py, results.py, baselines.py, pending.py
app/models/kpi_v8.py       # Pydantic 契约 DTO
app/models/db.py           # +kpi_v8_* 表（追加，不改 v7 表）
app/services/kpi_v8/       # resources.py(导入/匹配/别名), discovery.py, snapshot.py,
                           # evaluator.py, presets.py, query.py, harness.py
app/inspectors/kpi/measurement.py  # 重写为 v8 语义 + rule_version 升级
deploy/config/kpi_presets.yaml     # 预置外置
tools/verify_real_package.py       # 真实包验收工装
docs/api/openapi.yaml              # +/api/v8/kpi/*
docs/{architecture,data-model}.md、docs/design/mechanisms.md、docs/example/real-package-structure.md、docs/roadmap.md
web/src/pages/MeasurementUnitsPage.tsx、TaskKpiResultPage.tsx（v8 数据源）＋新配置页
specs/045/design/mockups/*.html    # 合成效果图（实现前用户确认）
```

### 任务产物 `output/<task_id>/kpi_v8/`

```
snapshot.json        # 配置版本 + 每单元：匹配文件、片段、列清单{raw,key,来源文件,资源命中,状态}、对象、忽略、冲突、pending、质量
results/<unit>.json  # 每列×每对象判定与来源
summary.json         # 聚合（报告/导出/对比/工装摘要输入）
evidence/<unit>/<object>/<column>.json
```

### 数据模型（SQLite，追加）

| 表 | 关键列 | 说明 |
| --- | --- | --- |
| `kpi_v8_resource` | id, type(MU/ME/UNIT), code(去前缀小写), resource_id(归一化全名), name_zh, name_en, uom_code, source(preset/import/manual) | 资产主表 |
| `kpi_v8_unit_fragment` | unit_id PK, fragment, is_override | 片段派生/覆盖 |
| `kpi_v8_metric_alias` | id, metric_id, alias_key | 别名表（重度由命中率基线定） |
| `kpi_v8_discovered_metric` | id, source_column_key UK, first/last task, last_seen_at, display_only | 发现指标治理 |
| `kpi_v8_column_ignore` | id, unit_id, source_column_key | 长期忽略标记 |
| `kpi_v8_threshold` | id, unit_id, column_key?, warn/fail, sustained_points, severity | 判定配置 |
| `kpi_v8_baseline` | id, version, unit_id, column_key, object_selector?, value, source_task_id | 最具体者胜 |
| `kpi_v8_import_event` / `kpi_v8_audit` / `kpi_v8_setting` | — | 审计与一次性升级提示 |

绑定不建表：快照内 `(unit, column_key, ignored)`；冲突人工确认结果沉淀为 `kpi_v8_metric_alias`（column_key → 资源）复用。

## 阶段 0：研究与技术决策（已定）

| 决策 | 结论 |
| --- | --- |
| D1 默认判定 | 合理预置值；不兼容 044 硬编码口径（spec 已回写）。 |
| D2 待处理噪声 | 仅"周期列+时间列"结构特征文件进待处理；其余记忽略带原因。 |
| D3 维度标记 | `Reliability` 唯一标记；缺列 → 格式错误 + 待处理；harness 验证。 |
| 发现读范围 | 全候选表头并集；评估只读分卷 0 + `15m→30m→60m→5m` 首周期；1440m 降级。 |
| 匹配键 | 规范化英文名（NFKC、非字母数字→`_`、lower、词边界）为主，中文描述/别名为辅；资源 ID 不参与。 |
| 命中率 | 不设门槛；snapshot + harness 摘要输出基线；别名机制重度待基线。 |
| 旧契约 | v7 冻结；v8 全新 DTO；旧任务结果文件原样可读。 |
| 并发 | 沿用执行器固定并行度与阶段屏障；快照写入沿用 044 发布协议（staging→fsync→rename）。 |

## 阶段 1：契约与设计冻结

OpenAPI v8 端点（全部 `{code,message,detail}` 错误、分页遵循全局约定）：

- `POST /api/v8/kpi/resources/import?mode=preview|commit`（multipart CSV；202+Location 用于 commit）
- `GET /api/v8/kpi/resources?type=&page=`、`GET/PATCH /api/v8/kpi/measurement-units/{id}`
- `GET /api/v8/kpi/metrics/discovered`、`PUT /api/v8/kpi/units/{id}/columns/{key}/ignore|restore`
- `GET /api/v8/kpi/tasks/{task_id}/result`（读 snapshot/summary）、`GET .../result/evidence/{unit}/{object}/{column}`
- `GET/PUT /api/v8/kpi/thresholds`、`GET/POST /api/v8/kpi/baselines` + `POST .../baselines/suggestions`
- `GET /api/v8/kpi/pending`（未识别单元/资源冲突/待治理指标）

契约测试先失败后实现（T001）；前端客户端由 `build.py gen-web-api` 生成。

## 阶段 2：任务编排（里程碑）

| 里程碑 | 覆盖 | 出口 |
| --- | --- | --- |
| M1 可用性 | US1/2/3/9；FR-001..021,038..040,046,048 | 合成包零配置跑通 SC-001/002/003/010/015；harness 可跑；lint+test+verify 绿 |
| M2 治理与判定 | US4/5/6；FR-022..031,043,044 | 命中/冲突/发现指标/阈值/基线全链路 + 前端（效果图确认后） |
| M3 交付 | US7/8/10；FR-032..037,041,042,045,047 | 报告/导出/对比/v8 文档与退役标注；全量门禁 |

### 任务组映射（详单见 tasks.md）

- T001 契约冻结；T002 夹具扩展（全部边界）；T003 探针/锁接入。
- T010–T014 预置外置 + 资源导入（前缀归一化/原子/预览/审计）。
- T020–T027 发现（片段选择→表头并集→资源匹配→对象→快照发布）+ evaluator v8。
- T030–T032 `kpi.measurement_units` 重写接线 + verify/verify-one。
- T040–T048 v8 API + 前端（M2/M3，串行链）。
- T050–T053 harness + 真实包验收 + 命中率基线。
- T060–T064 报告/导出/对比/文档退役 + 全量门禁。

## 复杂度跟踪

| 决策 | 理由 |
| --- | --- |
| 绑定不入库、随快照 | 关系是任务观测事实；避免再次出现“确认死锁”，清理语义简单。 |
| 单规则承载全部单元 | 044 已证明单 owner+私有 prepare 可行；呼叫单元只是普通单元，消除 D2 硬编码。 |
| 复用 044 发布协议 | 发布原子性/幂等已验证，不重造。 |
| 新 `kpi_v8_*` 表而非复用 v7 表 | 身份模型不同；不做迁移，v7 表只读直到退役。 |

## 实施门禁

- 合入前 `python build.py lint && python build.py test`；涉及执行器/解压/报告加 `python build.py verify`；契约改动加 `contract + gen-web-api`。
- 前端改动实现前：mockups 用户确认；E2E 覆盖完整入口。
- 真实包验收：仓库外隔离目录、SHA 前后一致、摘要入验收记录；真实数据不进 Git。
- 每个任务先写失败测试再实现；判定逻辑变更必须递增 `rule_version`。
