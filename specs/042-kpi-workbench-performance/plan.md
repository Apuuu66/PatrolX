# 实现计划：KPI 工作台大数据量读取性能

**分支**：`042-kpi-workbench-performance` | **日期**：2026-11-17 | **规格**：[spec.md](spec.md)

**输入**：来自 `specs/042-kpi-workbench-performance/spec.md` 的功能规格

**说明**：本计划由 Speckit 规划工作流生成。规划阶段在 `main` 完成；实现阶段使用独立 worktree。

## 摘要

性能瓶颈来自两个叠加问题：

1. `get_kpi_workbench_source_data()` 无条件执行 `MAX(task_kpi_points_v6.measured_at)`，但只有任务汇总使用该值；指标列表和团队关注读取因此承担无关的大表扫描。
2. 现有复合索引把 `measured_at` 放在多个不固定过滤列之后，无法直接定位任务与网元类型的最新时间；约 189 万行时冷缓存查询约 1.9 秒。

实现采取最小闭环：

- 在源数据读取 API 增加显式 `include_latest_measured_at` 意图参数，默认关闭；只有任务汇总显式开启。
- 最新时间读取改为按 `task_id + network_element_type` 过滤、`measured_at DESC LIMIT 1`。
- 为 `task_kpi_points_v6(task_id, network_element_type, measured_at)` 增加专用复合索引。
- 模型声明保证新库建索引，启动迁移使用 `CREATE INDEX IF NOT EXISTS` 保证旧库补齐且幂等。
- 不修改 API 字段、巡检判定、报告、规则版本或前端交互。

## 技术上下文

**语言/版本**：Python 3.11+

**主要依赖**：FastAPI、SQLAlchemy 2.x、SQLite、Pydantic v2

**存储**：SQLite，当前运行库为 WAL 模式；本功能不新增表或字段，只增加索引

**测试**：pytest、FastAPI TestClient、SQLite `EXPLAIN QUERY PLAN`

**目标平台**：本地在线模式 Web 服务与既有 SQLite 现场数据库

**项目类型**：单体 Web 服务 + React 前端；本次仅后端查询与存储优化

**性能目标**：

- 非汇总读取不执行任何 KPI 点最新时间查询。
- 最新时间查询使用专用索引，不扫描全部候选行，不创建排序临时 B-tree。
- 当前 189 万点级别的代表任务在热缓存下，最新时间查询应由毫秒级索引查找代替约 0.16～0.19 秒的宽索引扫描；冷缓存下避免约 1.9 秒的聚合扫描。

**约束条件**：

- 不改变 `/api/v6/kpi/...` 契约。
- 不改变巡检判定，不升级 `rule_version`。
- 不得修改真实数据库、真实包或其派生数据；性能复测只能使用副本或合成数据。
- 迁移必须幂等，失败时启动失败并可重试，不得静默跳过。
- 首次为既有大表建索引可能产生一次性启动维护成本。

## 宪法检查

*门禁：实现前与设计后均需通过。*

| 原则 | 检查结果 | 说明 |
| --- | --- | --- |
| 离线优先 | PASS | 只读取本地 SQLite，不新增任何被检系统连接或采集 |
| 一个包、一个任务 | PASS | 查询继续按 `task_id` 隔离；新增索引不改变任务身份模型 |
| 真实数据隔离 | PASS | 测试使用临时合成库；真实副本复测不纳入 Git |
| 效果图确认门禁 | PASS | 本功能不改变 UI 结构或关键交互，依据宪法无需效果图 |
| 契约驱动 | PASS | API 字段与语义不变；OpenAPI 无需修改，仍需运行契约一致性验证 |
| 模式同构 | PASS | 只改共享工作台读取服务，不影响 CLI/API 巡检结果 |
| 巡检器插件架构 | PASS | 不修改规则或调度器 |
| 源文件显式匹配 | PASS | 不使用原始文件匹配逻辑 |
| 增量重跑 | PASS | 不修改重跑路径 |
| 状态与结果语义 | PASS | 保持现有判定、跳过和证据语义 |
| 测试与质量门禁 | PASS | 新增性能边界测试，并执行 lint、test、verify 和契约校验 |

**设计后复核**：新增索引不改变业务实体关系；按需加载只减少无关读取，不改变响应内容；无宪法冲突。

## 项目结构

### 文档与规格

- `specs/042-kpi-workbench-performance/spec.md`
- `specs/042-kpi-workbench-performance/plan.md`
- `specs/042-kpi-workbench-performance/research.md`
- `specs/042-kpi-workbench-performance/data-model.md`
- `specs/042-kpi-workbench-performance/quickstart.md`
- `specs/042-kpi-workbench-performance/tasks.md`

### 后端实现

- `app/models/db.py`：模型索引声明、启动幂等迁移、`init_db()` 接线。
- `app/services/task_db.py`：按需最新时间参数、专用单行查询、候选历史读取默认关闭。
- `app/services/kpi_workbench.py`：汇总显式请求最新时间；其他读取路径保持默认关闭。
- `docs/data-model.md`：记录 KPI 点访问路径与迁移约束。

### 测试

- `tests/test_kpi_workbench_performance.py`：按需读取、范围/空值、API SQL 捕获、索引定义、旧库迁移、查询计划。
- `tests/test_kpi_workbench_v6.py`：既有响应回归；仅在需要补充 API 级断言时调整。

## 阶段 0：研究与决策

详见 [research.md](research.md)。关键决策：

1. **按调用意图加载**：默认不计算最新时间，汇总显式开启，避免把“偶尔需要”误做成“所有路径共用”。
2. **单行有序查询替代聚合**：索引顺序与过滤条件对齐后，数据库可只读取一条最新记录。
3. **复合索引列序固定**：`task_id`、`network_element_type` 为等值过滤，`measured_at` 为排序键。
4. **启动时显式迁移**：项目无 Alembic；沿用现有 `init_db()` 增量迁移模式。
5. **优先测试失败再实现**：先用 SQL 捕获证明非汇总路径存在无效查询，再通过参数化和查询改写转绿。

## 阶段 1：设计与契约

### 数据模型

详见 [data-model.md](data-model.md)。

- `KpiWorkbenchSourceData.latest_measured_at` 保留为可选字段，但只在显式请求时加载。
- `TaskKpiPointV6` 新增索引实体，不改变字段与唯一约束。
- 迁移状态由 SQLite 索引是否存在表达，不使用新表记录版本。

### 接口契约

本次不新增或修改外部 HTTP 接口：

- 汇总响应 `latest_measured_at` 保持原有类型、UTC 序列化与空值语义。
- 指标列表、证据、技术分析响应字段不变。
- 不修改 `docs/api/openapi.yaml`；实现后执行 `python build.py contract` 证明契约一致。

### 验证指南

详见 [quickstart.md](quickstart.md)。覆盖：

- 临时 SQLite 上的迁移、幂等和查询计划。
- API 级按需读取与既有响应回归。
- 隔离真实库副本上的性能前后对照。
- 真实数据哈希保护与暂存路径检查。

## 实施边界

### 修改

- `get_kpi_workbench_source_data(task_id, *, include_latest_measured_at=False)`。
- `_source_or_raise(task_id, *, include_latest_measured_at=False)`。
- 汇总调用显式传 `True`；其他调用不传或显式传 `False`。
- 最新时间单行查询与专用索引。
- 启动迁移函数及测试。

### 不修改

- OpenAPI、Pydantic 响应模型和前端 API 客户端。
- React 页面、抽屉、请求编排和用户交互。
- KPI 判定、规则实现、任务执行器、报告模板和 `rule_version`。
- 既有 KPI 点字段、唯一约束、保留策略和真实数据。

## 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 首次建索引阻塞 SQLite 写事务 | 在部署维护窗口启动；迁移只执行一次；失败可重试 |
| 查询规划器仍选择旧宽索引 | 用 `EXPLAIN QUERY PLAN` 断言专用索引且无临时排序 |
| 某个非汇总调用漏传默认值导致回归 | `include_latest_measured_at` 默认 `False`，并用 API 级 SQL 捕获测试覆盖 |
| 汇总漏算最新时间 | 汇总显式 `True`，覆盖有值、跨任务隔离和零数据测试 |
| 迁移测试误用生产数据库 | 全部使用 `isolated_db` 临时路径；真实副本仅手工 quickstart 验证 |
| 索引迁移与新库建表重复 | 模型索引和迁移均使用同名索引；SQLite `IF NOT EXISTS` 保证幂等 |

## 交付顺序

1. 先写失败测试：按需读取、非汇总无 KPI 点表查询、索引存在与查询计划。
2. 实现按需参数和汇总接线。
3. 实现单行最新时间查询。
4. 实现模型索引与启动迁移。
5. 运行目标测试，再执行 lint、test、contract、verify。
6. 在隔离副本上记录查询计划与响应等价证据；不提交任何运行数据。

## 完成定义

- 规格中的 FR-001～FR-014 均有测试或验收证据。
- 非汇总路径不再触发 KPI 点最新时间查询。
- 汇总结果与原逻辑一致，零数据仍为 `null`。
- 新库与旧库均存在唯一专用索引，重复初始化成功。
- 查询计划使用专用索引且无 `USE TEMP B-TREE FOR ORDER BY`。
- `python build.py lint`、`python build.py test`、`python build.py contract`、`python build.py verify` 全部通过。
- 工作区无 `data/`、`output/`、日志、报告、数据库、WAL 或真实数据进入暂存区。
