---
description: "KPI 原始点文件化存储实现任务"
---

# 任务：KPI 原始点文件化存储

**输入**：来自 `/specs/043-kpi-point-file-store/` 的规格、计划、研究、数据模型与契约
**前置条件**：[plan.md](plan.md)、[spec.md](spec.md)、[research.md](research.md)、[data-model.md](data-model.md)、[contracts/](contracts/)
**测试策略**：全程 TDD。每项行为先写失败测试并确认失败原因，再写最小实现；禁止生产代码先于测试。
**组织方式**：按用户故事分组；`[P]` 表示文件互不冲突且无未完成依赖；每个任务路径均为仓库根目录相对路径。

## 阶段 1：设置（共享基础设施）

**目的**：固定依赖、契约入口和实现边界。

- [x] T001 在 `pyproject.toml` 将 `pyarrow>=16.0` 提升为正式依赖，并更新 `requirements.lock` 与平台锁文件
- [x] T002 [P] 在 `tests/test_kpi_point_store_contract.py` 写失败测试，断言 Parquet Schema、`1970-01-01` 哨兵分区、`time_status=empty|invalid`、manifest 字段、路径安全和指纹稳定性契约
- [x] T003 [P] 在 `tests/test_kpi_point_generations.py` 写失败测试，断言 generation/文件清单/lease/lock/purge 行模型、唯一约束和删除级联协议
- [x] T004 先更新 `docs/api/openapi.yaml`：新增 `KpiEvidenceUnavailableError`/`KpiEvidenceUnavailableDetail`，扩展 `KpiTechnicalAnalysisV6` 的 `point_data_available` 与 `point_data_unavailable_reason`
- [x] T005 在 `tests/test_kpi_v6_contract.py` 写失败契约测试，验证 OpenAPI、Pydantic、无快照 `409` 与有快照无 active `424` 的分布、424 枚举矩阵和 200 技术分析降级字段
- [x] T006 在 `tests/test_kpi_point_store_fixture.py` 定义合成样例验收断言：零点、单点、多点、重复时间、多来源、多别名、非法时间、非有限值和 UTC+8 日界

**检查点**：依赖、API 契约和测试骨架就位，后续任务可以独立推进。

---

## 阶段 2：基础层（阻塞全部用户故事）

**目的**：建立不可变点文件、SQLite 生命周期实体、安全路径和统一发布/清理原语。

### 基础模型与点存储

- [x] T007 在 `app/models/db.py` 新增 `SchemaMigration`、`TaskKpiPointGeneration`、`TaskKpiPointFile`、`TaskKpiMetricDailyAggregateV6`、`TaskKpiPointGenerationLock`、`TaskKpiPointReadLease`、`TaskDataPurgeJob` ORM 模型与索引
- [x] T008 在 `app/models/db.py` 给 `TaskKpiScopeSnapshot` 增加 `latest_measured_at`，并删除 `TaskKpiPoint`、`TaskKpiPointV6` 模型、专属索引函数和建表调用
- [x] T009 在 `app/models/db.py` 重构 `init_db()`：先读取持久化 migration 状态，再使用 schema signature 快路径；禁止未完成 043 迁移被跳过
- [x] T010 [P] 在 `app/services/kpi_point_store.py` 实现固定 Arrow Schema、canonical fingerprint、manifest canonical 摘要和稳定排序键
- [x] T011 [P] 在 `app/services/kpi_point_store.py` 实现任务根路径解析、相对路径校验、symlink 逃逸拒绝和 manifest/SQLite 清单一致性校验
- [x] T012 在 `app/services/kpi_point_store.py` 实现 `PointParquetWriter`：有界批次、zstd、约 32,768 行/row group、关闭后 `fsync`、SHA-256/字节数/行数校验
- [x] T013 在 `app/services/kpi_point_store.py` 实现按 generation/指标/日期选择文件的只读 API，拒绝 glob 和整目录枚举
- [x] T014 在 `app/services/kpi_point_store.py` 实现证据读取统计：selected files/row groups、required rows、scanned rows，并强制 110% 预算
- [x] T015 在 `tests/test_kpi_point_store.py` 覆盖 Schema、`1970-01-01` 哨兵分区、空 generation、fingerprint、非法路径、symlink、截断、hash/行数/分区校验和读取预算
- [x] T016 在 `tests/test_kpi_point_generations.py` 覆盖 generation 状态 CHECK、active 部分唯一索引、文件清单唯一性和 scope 删除级联

### 锁、lease、purge 与目录

- [x] T017 在 `app/services/kpi_point_publish.py` 实现 cross-process 文件锁、scope 发布锁 CAS、TTL 和 heartbeat
- [x] T018 [P] 在 `app/services/kpi_point_publish.py` 实现 read lease 获取、heartbeat、释放和过期判定
- [x] T019 [P] 在 `app/services/kpi_point_publish.py` 实现 `task_data_purge_jobs` 的幂等入队、claim、成功/失败重试和 fence 检查
- [x] T020 在 `app/services/kpi_point_publish.py` 实现 staging 目录命名、fsync 后原子 rename、崩溃 recovery 和 stale generation 清理
- [x] T021 在 `tests/test_kpi_point_generations.py` 覆盖发布锁过期/抢占、lease 阻止旧文件删除、purge 幂等、缺失文件成功和崩溃恢复

### 聚合基础

- [x] T022 在 `app/services/kpi_daily_health.py` 提取可复用的去重、日值统计、派生配对和 consistency 分量计算，不改变既有判定函数
- [x] T023 在 `app/services/task_db.py` 实现 `task_kpi_metric_daily_aggregates_v6` 批量 upsert/查询和按来源规则替换
- [x] T024 在 `tests/test_kpi_daily_health.py` 覆盖合法零值、空值、零分母、非法时间、非有限值、重复时间、多来源、派生配对和 latest 稳定排序
- [x] T025 在 `tests/test_task_db_v6.py` 覆盖日聚合唯一性、配置重算 `latest/mean/sum/max/min`、分母/consistency 分量和 scope 替换

### 基础 API 与日志

- [x] T026 在 `app/models/kpi_v6.py` 增加证据不可用专用模型、原因枚举、技术分析降级字段及 200/424 语义校验
- [x] T027 在 `app/services/kpi_workbench.py` 定义 `file_missing`、`file_corrupt`、`read_failed` 稳定映射和不再硬编码 `retryable=True`
- [x] T028 在 `app/core/logging.py` 增加点文件发布、证据读取、retention、purge 和迁移的结构化事件字段约定
- [x] T029 在 `tests/test_kpi_v6_contract.py` 验证 OpenAPI/Pydantic 字段、枚举、`additionalProperties=false` 和迁移状态无关的现有 KPI 契约不漂移

**检查点**：点存储、生命周期实体、锁/lease、日聚合和错误模型可用；可以开始用户故事。

---

## 阶段 3：用户故事 1 - 新任务不再放大核心数据库（P1）🎯 MVP

**目标**：KPI 原始点只进 Parquet，任务完成后核心 SQLite 无逐点行，零点任务仍有合法空 generation。
**独立测试**：合成多点任务和零点任务执行后，成果/证据正确；`task_kpi_points*` 不存在，核心库逐点计数为 0，JSONL 不产生长期副本。

### 测试

- [x] T030 [P] [US1] 在 `tests/test_kpi_measurement_inspector.py` 写失败测试，覆盖 CSV 流式解析、多别名首个有效值、状态隔离和点文件批次写入
- [x] T031 [P] [US1] 在 `tests/test_kpi_v6_fixture.py` 写失败测试，断言多点与零点任务分别产生非空/空 manifest，核心库均无逐点行
- [x] T032 [P] [US1] 在 `tests/test_task_terminal_kpi_publish_v6.py` 写失败测试，断言终态发布只消费 staging 清单，JSONL 缺失不影响发布
- [x] T033 [P] [US1] 在 `tests/test_kpi_point_store_perf.py` 写性能基线骨架，生成约 191 万点并以 `PATROLX_RUN_PERF=1` 显式启用

### 实现

- [x] T034 [US1] 改造 `app/services/kpi_measurement_units.py`：流式读取 CSV，按来源规则/测量单元/指标/UTC+8 日期写入 staging Parquet，不整文件、整任务物化
- [x] T035 [US1] 在 `app/services/kpi_measurement_units.py` 保留多别名首个有效值语义，将全部别名证据、列位置、原文和状态写入同一 Parquet 行
- [x] T036 [US1] 在 `app/services/kpi_measurement_units.py` 处理 `0.0`、空值、零分母、解析失败、非法/空时间和非有限值；非法/空时间写入 `1970-01-01` 哨兵分区，状态分别为 `invalid|empty`，保留但不参与聚合
- [x] T037 [US1] 改造 `app/services/kpi_v6_terminal_publish.py`：从 staging manifest 生成候选 generation，不再读取 JSONL/旧点表
- [x] T038 [US1] 改造 `app/services/kpi_measurement_units.py` 和 `app/services/kpi_v6_terminal_publish.py`：零点仍生成 active 空 generation/manifest；单文件失败不终止其他文件
- [x] T039 [US1] 删除 `app/services/task_db.py` 中 `publish_kpi_v6_snapshot()` 的逐点插入、`list_kpi_points_v6()` 旧表读取和启动 JSONL 回填
- [x] T040 [US1] 删除 `app/services/kpi_measurement_units.py` 的 JSONL 长期写入和 `app/services/kpi_history.py` 的 JSONL 回退；旧 JSONL 仅等待派生数据清理
- [x] T041 [US1] 在 `app/services/task_db.py` 写入最终指标结果、日聚合和 `latest_measured_at`，并让零点 active generation 的 `evidence_available=true`，全程不插入逐点记录
- [x] T042 [US1] 扩展 `tests/fixtures/make_real_package.py`，追加固定时间戳、幂等的 KPI 样例，覆盖正常路径和关键边界且不删除既有样例
- [x] T043 [US1] 更新 `app/cli.py` 和 `app/services/tasks.py`，确保 CLI/API 共享点文件写入、终态发布和完成顺序

**检查点**：P1 MVP 可用；新任务核心库不随原始点线性增长，零点和解析失败边界可见。

---

## 阶段 4：用户故事 2 - KPI 首屏和核心判断不依赖原始点文件（P1）

**目标**：首屏、指标列表、关注分组、最终判定、最新时间、日聚合和 7 日趋势只读 SQLite。
**独立测试**：删除全部 Parquet 后核心 KPI API 仍返回一致结果，测试监视器记录零次文件打开。

### 测试

- [x] T044 [P] [US2] 在 `tests/test_kpi_workbench_v6.py` 写失败测试，断言首屏/指标列表/需处理/团队关注/最终判定仅调用 SQLite
- [x] T045 [P] [US2] 在 `tests/test_kpi_daily_health.py` 写失败测试，断言 7 日趋势使用日聚合且标签仍为 `measured_at.strftime("%H:%M")`
- [x] T046 [P] [US2] 在 `tests/test_kpi_history_db.py` 和 `tests/test_kpi_device_history.py` 写失败测试，断言跨任务历史/版本比较按日聚合常数 SQL 读取，不走文件

### 实现

- [x] T047 [US2] 改造 `app/services/kpi_daily_health_query.py`，所有指标点查询改为读 `task_kpi_metric_daily_aggregates_v6`
- [x] T048 [US2] 改造 `app/services/kpi_daily_health.py`，从固化统计计算当前值、昨日值、趋势和配置重算，不扫描 Parquet
- [x] T049 [US2] 改造 `app/services/kpi_workbench.py` 首屏/列表/分组/最终判定查询，只使用最终结果、范围快照、日聚合和 `latest_measured_at`
- [x] T050 [US2] 改造 `app/services/kpi_history.py` 和 `app/services/task_db.py`，移除 `list_kpi_points_v6()`、旧表扫描和 JSONL 回退，跨任务技术分析改常数 SQL
- [x] T051 [US2] 更新 `app/services/kpi_metric_maintenance.py`，配置变更只重算 SQLite 日聚合的 `latest/mean/sum/max/min` 与最终结果
- [x] T052 [US2] 在 `app/services/task_db.py` 增加 SQLite-only 查询测试钩子/计数器，证明核心路径不打开 Parquet
- [x] T053 [US2] 更新 `docs/architecture.md` 与 `docs/data-model.md` 中的 KPI 查询边界和日聚合字段说明

**检查点**：删除 Parquet 后核心工作台仍完整可用，趋势时间语义不变。

---

## 阶段 5：用户故事 3 - 指标证据和技术分析按需读取（P1）

**目标**：证据只读取目标指标/日期/对象窗口；技术分析使用 SQLite 聚合，不因明细故障中断。
**独立测试**：大任务中打开单个指标，只打开其文件和相关 row group；扫描行数不超过所需行数 110%；技术分析 SQL 数固定。

### 测试

- [x] T054 [P] [US3] 在 `tests/test_kpi_workbench_performance.py` 写失败测试，断言单指标读取只选目标文件、列裁剪、谓词下推和 110% 扫描预算
- [x] T055 [P] [US3] 在 `tests/test_kpi_history_api.py` 写失败测试，断言技术分析跨任务查询 SQL 数量不随候选任务数增长
- [x] T056 [P] [US3] 在 `tests/test_kpi_workbench_v6.py` 写失败测试，覆盖证据当前/昨日、来源追溯、派生分子/分母和 active 空 generation

### 实现

- [x] T057 [US3] 改造 `app/services/kpi_workbench.py` 的 `get_kpi_metric_evidence`：先读 SQLite 文件索引，再取 read lease、校验并读目标 Parquet 行组
- [x] T058 [US3] 在 `app/services/kpi_workbench.py` 组装证据当前/昨日、分组、来源、组件、7 日趋势和配置快照；不重新执行 KPI 判定
- [x] T059 [US3] 改造 `app/services/kpi_workbench.py` 技术分析：跨任务历史和版本比较只读 SQLite，补齐 `point_data_available`/原因
- [x] T060 [US3] 改造 `app/services/kpi_history.py`，将跨任务候选和历史窗口查询批量化，消除 N+1
- [x] T061 [US3] 在 `app/api/kpi_v6.py` 接入专用 424 异常映射和技术分析 200 降级，保持路由/页面入口不变
- [x] T062 [US3] 在 `tests/test_kpi_point_store_perf.py` 实现 191 万点性能断言：首屏 <2 秒、证据 <3 秒、核心逐点行 0、无全文件物化
- [x] T063 [US3] 在 `tests/test_kpi_point_store_fixture.py` 验证界面/API 可见的代表性样例：当前/昨日、来源、7 日趋势、技术分析和 Unicode/日界线

**检查点**：证据按需读取达标，技术分析不扫描 Parquet，页面仍走现有入口。

---

## 阶段 6：用户故事 4 - 重跑和重建不会暴露混合明细（P2）

**目标**：generation 不可变并通过 scope 锁/CAS 原子切换；失败保留旧版本，连续重跑幂等且只替换来源规则。
**独立测试**：发布写入、校验、CAS 分别注入失败；旧 active 可读；10 次重跑后每 scope 只有一个 active，无混合结果。

### 测试

- [x] T064 [P] [US4] 在 `tests/test_kpi_point_generations.py` 写失败测试，覆盖写入/校验/CAS 失败点、旧结果保持和禁止半套可见
- [x] T065 [P] [US4] 在 `tests/test_kpi_point_store_fixture.py` 写失败测试，覆盖同一规则 10 次重跑、相同 manifest 复用和单规则隔离
- [x] T066 [P] [US4] 在 `tests/test_task_terminal_kpi_publish_v6.py` 写失败测试，断言 KPI active 切换先于 `completed task.json`，失败不触发 retention

### 实现

- [x] T067 [US4] 在 `app/services/kpi_point_publish.py` 实现完整发布状态机：building→validated→CAS active，失败旧版本不变
- [x] T068 [US4] 在 `app/services/kpi_point_publish.py` 实现 manifest digest 幂等复用、source scope 单规则替换和旧 active superseded
- [x] T069 [US4] 在 `app/services/kpi_v6_terminal_publish.py` 接入发布状态机，在短事务中替换最终结果、日聚合和 latest，再写完成终态
- [x] T070 [US4] 在 `app/services/kpi_point_publish.py` 实现旧版本/staging purge job 和 lease-safe 清理
- [x] T071 [US4] 改造 `app/services/tasks.py`、`app/cli.py` 的终态顺序与失败处理，确保 API/CLI 一致且不提前 retention
- [x] T072 [US4] 在 `tests/test_task_terminal_kpi_publish_v6.py` 和 `tests/test_kpi_point_store_fixture.py` 验证发布日志、重跑幂等和孤儿文件清理

**检查点**：发布失败不暴露混合明细，单规则重跑隔离成立。

---

## 阶段 7：用户故事 5 - 明细不可用时安全降级（P2）

**目标**：证据故障返回稳定 424 原因；技术分析仍 200；核心结果不受影响；前端只做最小错误文案调整。
**独立测试**：无快照 `409` 与有快照无 active `424` 分布正确；文件缺失、截断、hash/行数/路径穿越、权限/I/O 分别得到正确原因矩阵；核心 KPI 全部成功；前端重试按钮语义正确。

### 测试

- [x] T073 [P] [US5] 在 `tests/test_kpi_v6_contract.py` 写失败测试，覆盖 424 detail 枚举/`retryable`/`recovery_hint`、未知字段拒绝和敏感信息不泄露
- [x] T074 [P] [US5] 在 `tests/test_kpi_workbench_v6.py` 写失败测试，覆盖无快照 `409`、有快照无 active `424/file_missing`、`file_corrupt`、`read_failed` 和 active 空 generation 的证据/技术分析矩阵
- [x] T075 [P] [US5] 在 `web/src/components/kpi-workbench/KpiEvidenceDrawer.test.tsx` 写失败组件测试，断言不可重试错误不显示重试、可重试错误保留重试、技术分析降级提示可见

### 实现

- [x] T076 [US5] 在 `app/api/kpi_v6.py` 和 `app/services/kpi_workbench.py` 实现无快照 `409`、有快照无 active `424`、原因分类、`retryable` 和 recovery hint，不泄露路径/异常文本
- [x] T077 [US5] 在 `app/models/kpi_v6.py` 与生成客户端中落实新增 Schema，保持其他 KPI 响应字段/状态码不变
- [x] T078 [US5] 修改 `web/src/components/kpi-workbench/KpiEvidenceDrawer.tsx`，按 `detail.reason`/`retryable` 展示现有错误态并隐藏无意义重试；不新增页面或布局
- [x] T079 [US5] 修正 `web/src/components/kpi-workbench/KpiEvidenceDrawer.test.tsx` 与 `web/src/api/http` 错误解析测试，覆盖新 detail 形状
- [x] T080 [US5] 执行 `python build.py gen-web-api` 并更新 `web/src/api/generated`（仅生成文件），禁止手写不一致调用

**检查点**：故障降级契约完整，前端最小改动通过测试，核心结果仍可用。

---

## 阶段 8：用户故事 6 - 破坏性升级安全删除旧表并保护台账（P3）

**目标**：自动删除旧点表、WAL 截断和 `VACUUM`，前后校验四类台账；任务派生数据完整级联删除，台账永久保留。
**独立测试**：迁移前后台账行数/主键/摘要一致；旧表和索引不存在；数据库缩小；连续两次启动幂等；任务删除后 KPI 派生数据全清但台账不变。

### 测试

- [x] T081 [P] [US6] 在 `tests/test_kpi_v6_migration.py` 写失败测试，覆盖迁移状态机、旧表/索引删除、checkpoint busy 失败、VACUUM 和第二次启动短路径
- [x] T082 [P] [US6] 在同文件写失败测试，覆盖四类台账行数、业务主键集合、canonical 内容摘要和迁移失败保护
- [x] T083 [P] [US6] 在 `tests/test_task_db.py`/`tests/test_task_db_v6.py` 写失败测试，覆盖 `delete_task_data()` 完整级联、文件幂等删除和台账零影响
- [x] T084 [P] [US6] 在 `tests/test_retention.py` 写失败测试，断言 retention 只通过 fence/purge job 清理，不直接 `rmtree`，活动 generation 文件清理后保留清单
- [x] T085 [P] [US6] 在 `tests/test_kpi_point_store_perf.py` 写迁移空间断言：代表性库体积下降 ≥70%，`freelist_count` 回收

### 实现

- [x] T086 [US6] 新建 `app/services/kpi_point_migration.py`：跨进程文件锁、迁移 fence、状态机、台账 canonical 摘要和 fail-closed 校验
- [x] T087 [US6] 在 `app/services/kpi_point_migration.py` 删除旧点表和专属索引，执行 `wal_checkpoint(TRUNCATE)`、台账复核、独立连接 `VACUUM`、再次 checkpoint/复核
- [x] T088 [US6] 在 `app/models/db.py::init_db()` 接入 migration service，移除 `_ensure_kpi_point_indexes()` 和启动 JSONL 回填；`completed` 后走轻量校验
- [x] T089 [US6] 在 `app/services/task_db.py::delete_task_data()` 实现任务派生数据级联删除：generation、文件清单、日聚合、最终结果、范围快照、规则结果、发现、任务行和输出目录
- [x] T090 [US6] 在 `app/services/task_db.py` 实现逻辑删除/fence + purge job 后返回 204 的删除协议，物理失败保留可重试 job
- [x] T091 [US6] 改造 `app/services/retention.py`，移除直接 `shutil.rmtree`，通过 fence、lease、purge job 清理；保留四类台账和最小字符串 task_id
- [x] T092 [US6] 在 `app/services/tasks.py`/`app/api` 接入删除与 retention 的 fence/lease 协调，确保执行中任务和重跑不会被误删
- [x] T093 [US6] 在 `app/services/kpi_point_migration.py` 输出结构化迁移/空间回收日志，包含 migration_id、stage、before/after bytes、freelist、台账摘要结果和失败原因

**检查点**：破坏性升级安全、空间实际回收、台账资产保持完整，删除路径不留下孤儿或半套结果。

---

## 阶段 9：收尾与横切验证

**目的**：清理残留、验证文档/契约/页面/性能，完成合入门禁。

- [x] T094 [P] 清理 `app/services/task_db.py`、`app/services/kpi_history.py`、`app/services/kpi_measurement_units.py`、`app/services/kpi_v6_terminal_publish.py` 中所有旧点表、JSONL 回填/读取、双写和回退代码
- [x] T095 [P] 更新 `docs/architecture.md`、`docs/data-model.md`、`docs/api/openapi.yaml` 与实现一致，搜索并消除旧表/JSONL 活跃路径描述
- [x] T096 [P] 更新 `specs/043-kpi-point-file-store/quickstart.md` 的实际命令、fixture 路径和性能开关，确保只使用合成数据
- [x] T097 运行 `python build.py lock`，确认 `pyarrow` 正式依赖和锁文件已更新
- [x] T098 运行 `python build.py contract` 和 `python build.py gen-web-api`，确认 OpenAPI、Pydantic、生成客户端一致
- [x] T099 运行 `python build.py lint` 和 `python build.py test`，修复全部失败且不降低断言
- [x] T100 运行 `python build.py verify`、`python build.py verify-one --rule kpi.measurement_units`、`python build.py web-build` 和 `python build.py e2e`
- [x] T101 运行 `PATROLX_RUN_PERF=1 python -m pytest tests/test_kpi_point_store_perf.py -q`，记录首屏/证据/扫描预算/DB 体积结果
- [x] T102 按 `service-boundaries`、真实数据隔离和契约红线做最终 diff 审查；确认未修改规则判定/`rule_version`、未新增页面/入口、未提交真实数据
- [x] T103 提交前执行 `git status --short` 和 `git diff --cached --name-status`，只暂存本次会话明确文件，禁止 `git add -A`

---

## 依赖与执行顺序

### 阶段依赖

```text
设置 T001-T006
  -> 基础 T007-T029
    -> US1 T030-T043（MVP）
      -> US2 T044-T053
      -> US3 T054-T063
    -> US4 T064-T072（依赖基础 + US1 的发布入口）
    -> US5 T073-T080（依赖基础 + US3 的证据读取）
    -> US6 T081-T093（依赖基础模型；迁移可与 US1 并行，但空间回收测试依赖最终模型）
      -> 收尾 T094-T103
```

- US1 是首个可演示 MVP；未完成前不得宣称数据库体积目标达成。
- US2 与 US3 可在 US1 发布契约稳定后并行；US5 依赖 US3 的证据读取路径。
- US4 与 US1 的文件写入/发布边界必须由同一 generation/scope 契约驱动；不得各自实现第二套状态机。
- US6 的删表/VACUUM 依赖新模型已落库；不得在旧表仍被 ORM `create_all()` 重建时执行。
- 收尾任务依赖所有必要用户故事完成；性能门禁未过不得合入。

### 用户故事独立验收

| 故事 | 独立验收 |
| --- | --- |
| US1 | 多点/零点合成任务执行成功；核心库无逐点行；Parquet/manifest 正确；JSONL 不回填。 |
| US2 | 删除所有 Parquet 后核心 KPI API 结果不变；无文件打开；7 日趋势标签不变。 |
| US3 | 单指标只读取目标文件/相关 row group，110% 预算通过；技术分析 SQL 常数。 |
| US4 | 发布写入/校验/CAS 失败均保留旧 active；10 次重跑每 scope 仅一个 active。 |
| US5 | 三种故障原因矩阵通过；核心结果 200；技术分析 200 降级；前端重试语义正确。 |
| US6 | 旧表/索引消失；数据库缩小；台账行数/主键/摘要不变；连续启动和任务删除幂等。 |

## 并行机会

- T002/T003/T005/T006 可并行；T001 的依赖锁更新需在代码导入 `pyarrow` 前完成。
- T010-T014、T017-T019、T022-T025 可在模型定稿后并行，但写同一文件的实现任务不得由不同执行者同时修改。
- US2、US3、US4、US5 的不同文件测试可并行编写；生产实现按依赖顺序合入。
- T081-T085 可并行编写，但 T086-T092 按迁移→删除→retention 顺序推进。
- T094-T096 可并行；T097-T101 必须串行执行并记录证据。

## 实施验证记录

- 2026-11-18：`lint`、`contract`、`gen-web-api`、`web-build` 全部通过。
- 2026-11-18：后端全量测试 `1500 passed, 2 skipped`；前端 E2E 主套件 `67 passed`，retention 套件 `5 passed`。
- 2026-11-18：191 万点性能门禁通过，首屏/指标查询 < 2 秒、证据读取 < 3 秒、扫描行数不超过必需行数的 110%、迁移后数据库体积不超过迁移前的 30% 且 `freelist_count=0`。
- 2026-11-18：真实 UMF 包隔离全流程与 `kpi.measurement_units` 单规则重跑通过；源包运行前后 SHA-256 一致，活跃 generation 为 6081 点、32 个文件，指标结果 18 条、日聚合 96 条，无 KPI 发布失败日志。

## 实施策略

1. 先完成 T001-T029，建立唯一 generation/文件/聚合/锁/lease 基础设施。
2. 交付 US1 MVP，停止并独立验证核心库不再逐点增长。
3. 依次接入 US2/US3/US4/US5，始终复用同一发布器和 SQLite-only 查询边界。
4. 完成 US6 破坏性迁移、空间回收、任务派生数据删除和台账保护。
5. 运行全部门禁和性能基准；未通过时不得标记任务完成或合入。
