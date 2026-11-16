# 任务清单：KPI 工作台大数据量读取性能

**输入**：[spec.md](spec.md) | [plan.md](plan.md) | [research.md](research.md) | [data-model.md](data-model.md) | [quickstart.md](quickstart.md)

**测试策略**：TDD。每个用户故事先写失败测试，再实现并验证目标测试。

## 阶段 1：设置

**目的**：准备可重复的性能边界测试现场与基线证据。

- [x] T001 [P] 在 `tests/test_kpi_workbench_performance.py` 建立测试辅助：复用 `kpi_v6_seed`、捕获 SQLAlchemy SQL、读取 SQLite 索引和查询计划，不修改既有夹具语义
- [x] T002 [P] 在隔离临时数据库副本上记录当前 `MAX(measured_at)` 查询计划作为基线，确认结果只保存在临时目录，不写入 `data/`、`output/` 或 Git

---

## 阶段 2：基础层

**目的**：确定共享契约与测试边界，阻塞三个用户故事。

- [x] T003 在 `tests/test_kpi_workbench_performance.py` 定义专用索引名 `ix_task_kpi_points_v6_task_net_measured_at` 的测试常量，并断言测试数据库路径均来自 `isolated_db`，禁止连接真实 `data/patrolx.db`

**检查点**：测试基础设施只使用临时数据；基线查询计划已记录。

---

## 阶段 3：用户故事 1 - 非汇总读取不再承担最新时间扫描（优先级：P1）

**目标**：指标列表、团队关注、证据、技术分析和历史候选读取默认不加载 `latest_measured_at`，只有任务汇总显式加载。

**独立测试**：调用 `get_kpi_workbench_source_data()` 验证默认字段为 `None`、显式参数返回真实值；通过 API 捕获 SQL，验证 metrics 不读取 `task_kpi_points_v6`，summary 仍返回正确时间。

### 测试

- [x] T004 [US1] 在 `tests/test_kpi_workbench_performance.py` 添加失败测试：源数据默认 `latest_measured_at is None`，`include_latest_measured_at=True` 返回 `2026-11-05T08:00:00+00:00`（FR-001、FR-003、FR-005）
- [x] T005 [US1] 在 `tests/test_kpi_workbench_performance.py` 添加失败测试：summary 请求读取最新时间，metrics 请求不读取 KPI 点表；团队关注、证据、技术分析和历史候选读取不触发汇总最新时间查询（FR-001、FR-002、FR-013）

### 实现

- [x] T006 [US1] 在 `app/services/task_db.py` 为 `get_kpi_workbench_source_data()` 增加仅关键字参数 `include_latest_measured_at: bool = False`，关闭时不执行 KPI 点最新时间查询（FR-003）
- [x] T007 [US1] 在 `app/services/kpi_workbench.py` 为 `_source_or_raise()` 透传同义关键字参数，并只在 `get_kpi_task_summary()` 显式传 `True`；metrics、evidence、technical analysis 和历史候选保持默认 `False`（FR-001、FR-002）
- [x] T008 [US1] 运行 `.venv/bin/python -m pytest tests/test_kpi_workbench_performance.py tests/test_kpi_workbench_v6.py -q`，确认用户故事 1 测试由红转绿且既有响应不变（FR-011、FR-013）

**检查点**：非汇总路径已无最新时间扫描，汇总仍返回正确字段。

---

## 阶段 4：用户故事 2 - 汇总的最新测量时间准确且可快速取得（优先级：P2）

**目标**：最新时间通过任务、网元类型和测量时间专用索引单行定位；有值与 `MAX` 等价，无值为 `None`，不混入其他范围。

**独立测试**：在临时库中构造同任务多时间和跨任务/跨类型数据，断言汇总最新时间只属于当前范围；`EXPLAIN QUERY PLAN` 使用专用索引且无临时排序。

### 测试

- [x] T009 [P] [US2] 在 `tests/test_kpi_workbench_performance.py` 添加失败测试：同任务最新时间、跨任务与跨网元类型隔离、网元类型为空时按任务范围取最新时间、零 KPI 点 `None`，并与 `MAX(measured_at)` 对照（FR-004、FR-005、FR-006）
- [x] T010 [P] [US2] 在 `tests/test_kpi_workbench_performance.py` 添加失败测试：最新时间查询计划引用专用索引，且不含 `USE TEMP B-TREE FOR ORDER BY`（FR-006、FR-007、SC-002）

### 实现

- [x] T011 [US2] 在 `app/models/db.py` 的 `TaskKpiPointV6.__table_args__` 增加 `(task_id, network_element_type, measured_at)` 专用 `Index`，保留既有索引和唯一约束（FR-007、FR-008）
- [x] T012 [US2] 在 `app/services/task_db.py` 将 `MAX()` 改为按任务和网元类型过滤、`measured_at DESC LIMIT 1` 的单行查询；网元类型为空时保持任务范围语义（FR-006）
- [x] T013 [US2] 运行 `.venv/bin/python -m pytest tests/test_kpi_workbench_performance.py -q`，确认范围、空值、索引列序和查询计划测试通过（FR-004～FR-008、FR-013）

**检查点**：代表查询不再扫描全部候选点，汇总正确性保持。

---

## 阶段 5：用户故事 3 - 既有数据库自动补齐索引（优先级：P3）

**目标**：全新库建表自带索引；缺少索引的旧库在启动时自动补齐；重复初始化幂等且不修改业务行。

**独立测试**：删除临时库中的目标索引模拟旧库，调用 `init_db()` 后索引恢复；连续初始化两次成功且只有一个同名索引；初始化前后 KPI 点行数和内容指纹不变。

### 测试

- [x] T014 [P] [US3] 在 `tests/test_kpi_workbench_performance.py` 添加失败测试：新库包含专用索引且列序正确（FR-008）
- [x] T015 [P] [US3] 在 `tests/test_kpi_workbench_performance.py` 添加失败测试：模拟旧库缺索引后 `init_db()` 自动补建，重复初始化幂等，KPI 点行数与指纹不变；模拟索引 DDL 失败时初始化明确报错，解除故障后重试成功（FR-009、FR-010、FR-013、SC-004）

### 实现

- [x] T016 [US3] 在 `app/models/db.py` 增加 `_ensure_kpi_point_indexes(engine)`，仅当表存在时执行同名 `CREATE INDEX IF NOT EXISTS`（FR-009）
- [x] T017 [US3] 在 `init_db()` 的增量迁移序列中调用 `_ensure_kpi_point_indexes(engine)`，保证旧库启动补齐、新库重复执行安全（FR-008、FR-009、FR-010）
- [x] T018 [US3] 运行 `.venv/bin/python -m pytest tests/test_kpi_workbench_performance.py tests/test_kpi_v6_migration.py -q`，确认新旧库、失败重试和迁移场景通过（FR-009、FR-010、FR-013、SC-004）

**检查点**：新库、旧库与重复启动均满足索引闭环。

---

## 阶段 6：收尾与横切关注点

**目的**：更新文档，完成质量门禁、隔离副本性能验收和 Git 数据保护检查。

- [x] T019 [P] 更新 `docs/data-model.md`，记录 KPI 点最新时间访问路径、专用索引和启动迁移约束（FR-007～FR-010）
- [x] T020 [P] 核对 `specs/042-kpi-workbench-performance/quickstart.md` 中目标测试、索引检查、真实副本保护与清理命令，确保可重复执行（FR-013、FR-014）
- [x] T021 执行 `.venv/bin/python build.py lint` 和 `.venv/bin/python build.py test`，修复所有失败（FR-011、FR-013）
- [x] T022 执行 `.venv/bin/python build.py contract`，确认 OpenAPI 与 Pydantic/FastAPI Schema 未发生差异（FR-011）
- [x] T023 执行 `.venv/bin/python build.py verify`，确认本地全流程、解压、执行器与报告未回归（FR-012）
- [x] T024 按 `quickstart.md` 在 SQLite `.backup` 副本上记录索引构建耗时、查询计划、冷/热最新时间查询和 summary/metrics 响应，核对优化前后最新时间完全一致（SC-001～SC-003）
- [x] T025 对比优化前后 summary、metrics、team-focus、evidence 响应 JSON，确认既有契约测试之外的用户路径字段和值一致（SC-005、SC-006）
- [x] T026 检查 `git status --short`、`git diff --name-status` 与 `git diff --cached --name-status`，确认没有 `data/`、`output/`、`uploads/`、`local_run/`、数据库、WAL、日志、报告、截图或真实数据进入暂存区（FR-010）

---

## 本轮验收记录（2026-11-17）

- 隔离副本基线 SHA-256：`ca3b51f5e6b8625cd6fb1bbf8974bf3ec9eb8eb6fc8f208221245f365816379c`；代表任务 `task-all_20261031173253`（UMF），1,891,947 个 KPI 点。
- 优化前查询计划使用 `ix_task_kpi_points_v6_scope_time` 并出现 `USE TEMP B-TREE FOR ORDER BY`；优化后使用
  `ix_task_kpi_points_v6_task_net_measured_at`，无临时排序。
- 新旧代码在独立临时库副本上启动 API 对照；`summary`、`metrics`、`team-focus`、`evidence` 响应 JSON 完全一致。
- API 热请求中位数：`summary` 221ms → 17ms，`metrics` 204ms → 18ms，`evidence` 224ms → 38ms；`team-focus` 均为 14ms。
- 旧库 `init_db()` 在隔离副本上自动补建专用索引并完成启动迁移，耗时 2.108s；索引列序为
  `task_id, network_element_type, measured_at`。

## 依赖与执行顺序

### 阶段依赖

- **阶段 1**：无依赖。
- **阶段 2**：依赖阶段 1，阻塞用户故事。
- **US1（P1）**：基础层后开始；先测试 T004～T005，再实现 T006～T007，最后 T008。
- **US2（P2）**：基础层后开始；先测试 T009～T010，再实现 T011～T012，最后 T013。
- **US3（P3）**：依赖 US2 的模型索引与 T011，先测试 T014～T015，再实现 T016～T017，最后 T018。
- **收尾**：依赖 US1～US3 全部完成。

### 每故事内部顺序

1. 先写测试并确认失败。
2. 最小实现使测试通过。
3. 运行目标测试。
4. 检查没有改变既有 API 响应。

### 并行机会

- T001、T002 可并行。
- T009、T010 可并行编写，但都在同一测试文件中，合并写入时避免冲突。
- T014、T015 可并行设计，但都在同一测试文件中，合并写入时避免冲突。
- T019、T020 可并行更新不同文档。

## 实施策略

### MVP 优先

先完成 US1：仅移除非汇总路径的无效最新时间查询即可显著改善团队关注和指标列表，不依赖索引迁移。

### 增量交付

1. US1 完成后独立验证指标列表和团队关注路径。
2. US2 完成后验证汇总正确性与查询计划。
3. US3 完成后验证新库、旧库和重复启动。
4. 最后统一跑 lint、test、contract、verify 和真实副本性能复测。

## 完成定义

- 所有任务勾选并具有验证证据。
- FR-001～FR-014 和 SC-001～SC-006 均有自动化测试或隔离副本证据。
- 非汇总请求不再触发最新时间查询。
- 汇总最新时间正确且使用专用索引。
- 新旧数据库迁移幂等。
- lint、test、contract、verify 全部通过。
- 暂存区与提交不包含真实数据或运行产物。
