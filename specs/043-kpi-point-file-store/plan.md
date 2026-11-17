# 实现计划：KPI 原始点文件化存储

**分支**：`feature/043-kpi-point-file-store` | **日期**：2026-11-17 | **规格**：[spec.md](spec.md)

**输入**：来自 `/specs/043-kpi-point-file-store/spec.md` 的功能规格

## 摘要

本功能把 KPI 高频原始点从 SQLite 逐点表迁移为任务级不可变 Parquet 文件，核心结果库只保留任务、范围快照、最终指标结果、日聚合、7 日趋势投影所需统计、最新测量时间、活动 generation、文件清单和生命周期元数据。

这是经用户确认的破坏性存储演进：

- 直接删除 `task_kpi_points`、`task_kpi_points_v6` 及专属索引，不迁移、不备份、不双写。
- 旧 JSONL 不再写入、读取、回填或作为缺失回退。
- 文件与数据库通过“不可变 generation + 短事务 active 切换”发布，任何失败都保留上一完整版本。
- 核心汇总、指标列表、关注分组、最终判定、最新时间和趋势只读 SQLite；文件缺失只影响证据和技术分析明细。
- 破坏性升级启用跨进程维护 fence，删除旧表、截断 WAL、执行事务外 `VACUUM`，并在前后校验四类局点台账资产。
- 任务派生数据可完整删除；四类局点台账及最小字符串 `task_id` 关联永久保留。
- KPI 判定、阈值、归属、团队关注身份和 `rule_version` 不变；页面结构、入口和布局不变。

## 技术上下文

**语言/版本**：Python 3.11+；TypeScript + React + Vite。

**主要依赖**：FastAPI、Pydantic v2、SQLAlchemy 2、structlog；新增正式依赖 `pyarrow>=16.0`；前端继续使用 Ant Design、ECharts 和 OpenAPI 生成客户端。

**存储**：SQLite 核心结果库 + `output/<task_id>/kpi/points/` 下不可变 Parquet 文件 + 既有任务现场目录。

**测试**：pytest、FastAPI/httpx、前端 Vitest、Playwright E2E；大任务性能测试由 `PATROLX_RUN_PERF=1` 显式启用。

**目标平台**：单节点离线部署，macOS/Linux 开发和测试；不得引入外部数据库、消息代理或集群服务。

**项目类型**：FastAPI 后端 + React 前端的本地/在线双模式 Web 应用。

**性能目标**：

- 代表性任务：75 指标 × 51 对象 × 500 个 5 分钟点 ≈ 191 万点。
- KPI 首屏、指标翻页和关注分组在参考桌面环境 2 秒内可见。
- 单指标证据在 3 秒内可见。
- 单指标证据 `scanned_rows <= required_rows * 1.10`，不随其他指标的 191 万点规模增长。
- 跨任务技术分析使用常数数量 SQL，不逐任务 N+1，不扫描候选任务 Parquet。
- 代表性大库完成破坏性升级和空间回收后，核心 SQLite 体积下降至少 70%。

**约束条件**：

- 旧逐点表、模型、索引补建、启动回填和所有读写路径必须删除。
- 任务级列式文件是原始点唯一权威来源；JSONL 只能作为执行期临时派生数据，且成功发布会清理。
- 零点必须生成 active 空 generation；没有 generation、合法空 generation、文件缺失和文件损坏必须可区分。
- 所有时间持久化为 UTC，KPI 自然日按 UTC+8；7 日趋势继续使用 `measured_at.strftime("%H:%M")`。
- 文件发布、读取和清理必须防路径穿越、symlink 逃逸、哈希/行数/分区不一致。
- 不得改变 KPI 判定算法、规则归属、团队关注身份或 `rule_version`。
- 不得新增页面、入口或布局；只允许补充既有错误和技术分析降级说明。
- 真实包、解压内容、日志、报告、数据库导出和派生数据不得进入 Git。

**规模/范围**：

- 单任务可含约 191 万点、多个测量单元、多个指标、多个对象和重复时间点。
- 证据读取通常覆盖当前日与昨日，派生指标需要同时读取分子、分母和 raw 成功率相关指标。
- 日聚合行数按“任务 × 来源规则 × 指标 × 对象 × 周期 × 日期”增长，远小于逐点规模。
- 任务人工连续重跑至少 10 次仍只能存在一个活动 generation。

## 宪法检查（阶段 0 前）

| 门禁 | 结论 | 设计证据 |
| --- | --- | --- |
| 离线优先 | PASS | 只处理既有归档包及任务派生文件，不引入外部连接或在线采集。 |
| 一个包、一个任务 | PASS | generation 与文件仍以单一 `task_id` 隔离，路径不引入省份/运营商目录层。 |
| 真实数据隔离 | PASS | 测试仅使用固定合成样例；性能与迁移测试使用隔离临时目录。 |
| 任务派生数据可丢弃 | PASS | 完整级联 KPI 派生数据；四类局点台账独立保留，删除后返回一致清理语义。 |
| 效果图确认门禁 | PASS / 不适用 | 不新增或改变页面结构、入口和信息层级，仅补充既有错误/降级文案。 |
| 契约驱动 | PASS | 先更新 `docs/api/openapi.yaml`，再改 Pydantic/FastAPI 和生成前端客户端。 |
| 模式同构 | PASS | CLI 和 API 共用 point store、发布器、日聚合与核心查询。 |
| 巡检器插件架构 | PASS | 由 KPI 巡检器调用存储服务，不在调度器硬编码业务规则。 |
| 源文件显式匹配 | PASS | 仍按规则 `source_patterns` 获取文件，不解压或扫描任务目录外内容。 |
| 增量重跑 | PASS | generation scope 为来源规则；单规则重跑只替换该规则的明细、结果和日聚合。 |
| 轻量默认 | PASS | 正式依赖只增加单机 PyArrow，不引入外部服务。 |
| 容错 | PASS | 单行、单文件、单指标失败隔离；错误状态可追溯，不静默吞没。 |
| 输入文本编码兼容 | PASS | CSV 继续通过统一 UTF-8/GB18030 解码入口，写入 Parquet 后保持 Unicode。 |
| 安全解压与文件读取 | PASS | 路径只由清单提供并校验相对路径、真实路径、symlink 和哈希。 |
| 时间、命名与日志 | PASS | `*_at` UTC 时间、结构化日志，不记录原始敏感值。 |

阶段 0 无未解决澄清项，无宪法冲突，可进入设计。

## 项目结构

### 文档（本功能）

```text
specs/043-kpi-point-file-store/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── kpi-evidence-unavailable.md
│   └── kpi-point-generation.md
├── checklists/
│   └── requirements.md
└── tasks.md
```

### 源代码（仓库根目录）

```text
app/
├── models/
│   ├── db.py                         # SQLite 模型、初始化、破坏性迁移和台账摘要
│   └── kpi_v6.py                     # 证据/技术分析响应 Schema
├── services/
│   ├── kpi_point_store.py            # 新增：Parquet Schema、流式写读、清单与路径安全
│   ├── kpi_point_publish.py          # 新增：generation、发布锁、lease、CAS 切换
│   ├── kpi_point_migration.py        # 新增：维护 fence、删表、checkpoint/VACUUM/台账校验
│   ├── kpi_measurement_units.py      # CSV 流式解析并写入 staging generation
│   ├── kpi_v6_terminal_publish.py    # 使用 staging 清单发布，不再读 JSONL
│   ├── task_db.py                    # 核心结果、日聚合、最新时间、完整级联删除
│   ├── kpi_daily_health.py           # 去重/聚合统计语义与趋势投影
│   ├── kpi_daily_health_query.py     # 只读日聚合
│   ├── kpi_history.py                # 移除 JSONL 回退，改核心 SQL
│   ├── kpi_workbench.py              # 证据按需读 Parquet，技术分析降级
│   ├── tasks.py                      # 终态顺序、删除 fence 与留存清理协调
│   └── retention.py                  # 通过 purge job/lease 清理，不直接 rmtree
├── api/
│   └── kpi_v6.py                     # 424 专用错误和技术分析 200 降级
└── cli.py                            # 与 API 共享终态发布顺序

docs/api/openapi.yaml                 # 先更新契约
web/src/components/kpi-workbench/
├── KpiEvidenceDrawer.tsx             # 复用既有错误态，按 reason/retryable 展示
└── KpiEvidenceDrawer.test.tsx

tests/
├── test_kpi_point_store.py
├── test_kpi_point_generations.py
├── test_kpi_point_store_fixture.py
├── test_kpi_point_store_perf.py
├── test_kpi_v6_migration.py
├── test_task_terminal_kpi_publish_v6.py
├── test_kpi_measurement_inspector.py
├── test_kpi_daily_health.py
├── test_kpi_workbench_performance.py
└── fixtures/make_real_package.py
```

**结构决策**：沿用现有 `app/` 后端与 `web/` 前端分层。文件格式、路径安全和生命周期集中到新的 `kpi_point_store`/`kpi_point_publish`/`kpi_point_migration` 服务，API 不直接操作 Parquet 或 SQLite 表；巡检器只产生 staging 数据和最终结果，避免把存储细节硬编码进调度器。

## 核心设计

### 1. Parquet 点文件

每个 active generation 是某个 `(task_id, network_element_type, source_rule_code)` 的完整不可变版本：

```text
output/<task_id>/kpi/points/<generation_id>/manifest.json
output/<task_id>/kpi/points/<generation_id>/<metric_file_id>/data_date=YYYY-MM-DD/part-00000.parquet
output/<task_id>/kpi/points/.tmp-<uuid>/
```

- 使用 PyArrow `ParquetWriter`、固定 Schema、zstd 和约 32,768 行/row group。
- 一行代表“一个非空物理 CSV 行 × 一个逻辑指标选择结果”；多别名只产生一个点，完整列证据进入 `source_rows`。
- 排序键：`data_date, object_key, period_minutes NULLS LAST, measured_at, source_file, line_number, column_index`。
- `value_status` 区分 `valid`、`empty`、`zero_denominator`、`parse_error`、`non_finite` 和 `invalid_time`；`time_status` 区分 `valid`、`empty`、`invalid`；`0.0` 保持合法值。
- 非法或空时间但数值有效的点使用 `value_status=invalid_time`，并写入 `data_date=1970-01-01` 哨兵分区，但不参与日期窗口、趋势、聚合或当前/昨日证据查询。
- CSV 通过有界批次流式读取，按自然日/指标 flush；不得整文件或整任务点位进入内存。
- 写文件前不去重；去重仍在日聚合层按对象、周期、测量时间执行。

文件访问必须：

1. 从 active generation 读取 manifest。
2. 在 `task_kpi_point_files` 中按指标和日期选文件。
3. 校验相对路径、真实路径、symlink、Schema、哈希、大小、行数、时间范围和分区。
4. 只打开目标指标/日期文件，下推对象、周期和测量时间窗口及列裁剪。
5. 记录 selected files、selected row groups、scanned rows 和 required rows。

### 2. SQLite 核心结构

新增或调整：

- `schema_migrations`
- `task_kpi_point_generations`
- `task_kpi_point_files`
- `task_kpi_metric_daily_aggregates_v6`
- `task_kpi_point_generation_locks`
- `task_kpi_point_read_leases`
- `task_data_purge_jobs`
- `task_kpi_scope_snapshots.latest_measured_at`

删除：

- ORM 模型 `TaskKpiPoint`、`TaskKpiPointV6`。
- `_ensure_kpi_point_indexes()`。
- `task_kpi_points`、`task_kpi_points_v6` 的建表、补建索引、读写、启动回填和删除逻辑。

generation 状态：

```text
building -> validated -> active -> superseded -> cleaned
building / validated -> failed
```

约束：

- 同一 `(task_id, network_element_type, source_rule_code)` 最多一个 active generation，由部分唯一索引保证。
- 零点任务写 active 空 generation：文件数、点数、总字节均为 0，时间范围为 `NULL`。
- 文件缺失时保留 active generation 和文件清单，通过 `purged_at` 区分“清单存在但文件已清理”和“从未发布”。
- `task_kpi_scope_snapshots.latest_measured_at` 在 active 切换事务中按所有 active generation 的最大 `max_measured_at` 重算。

### 3. 发布与并发

```text
获取 scope 发布锁
  -> 写 .tmp staging
  -> fsync + 原子 rename
  -> 重新校验文件
  -> generation = validated
  -> SQLite 短事务 CAS active 切换
  -> 替换来源规则的最终结果和日聚合
  -> 更新 latest_measured_at
  -> 创建旧版本/失败 staging 清理任务
  -> 提交
  -> 原子写 completed task.json
  -> 允许 retention
```

- 同一 active `manifest_digest` 直接复用，清理 staging，不增加 generation 序号。
- active 切换失败时旧 generation、旧结果和旧聚合保持可读。
- 单规则重跑只替换该 `source_rule_code` 的 generation、结果和日聚合；其他规则保持不变。
- 新结果与另一来源规则产生同一最终指标身份时，发布前显式失败，不依赖 SQLite 异常覆盖。
- 终态顺序调整为 KPI active 切换先于 completed；KPI 发布失败不得清理现场或把首次任务标为 completed。
- API/CLI 共用同一发布器。

读取协议：

1. 短事务选择 active generation。
2. 插入 read lease 并再次确认 active/manifest。
3. 提交后打开文件；长读 heartbeat。
4. 完成后释放 lease。
5. 清理器只删除无未过期 lease 的 superseded/failed generation 文件。

### 4. 日聚合与核心查询

`task_kpi_metric_daily_aggregates_v6` 固化：

- 去重点数、有效点数、零值数、各类不可读计数。
- `value_sum/min/max/latest`、`latest_point_order`、首末有效时间。
- 来源文件全集和兼容的首个来源文件。
- 分母、分子、raw 成功率及派生精确配对统计。
- 派生零分母、双方均零、raw consistency 所需分量。
- `device_id` 和技术分析查询索引。

查询边界：

- 首屏、指标列表、需处理、团队关注、最终判定、`latest_measured_at`、日聚合和 7 日趋势只读 SQLite。
- 7 日趋势由最多 7 行日聚合确定性投影，缺失日期补 `no_data`，不扫描 Parquet。
- `latest/mean/sum/max/min` 可由固化统计重算，配置变化后不回扫点文件。
- 证据读取当前/昨日目标指标及必要的分子、分母、raw 成功率指标。
- 跨任务趋势和版本对比使用常数数量 SQL，结果由日聚合/最终结果支撑，不逐任务 N+1。

### 5. 不可用与降级契约

证据：

- `200`：合法空 generation 或校验通过的证据。
- `424`：`code=kpi_evidence_unavailable`，专用 `detail` Schema。
- `detail.reason`：`file_missing`、`file_corrupt`、`read_failed`。
- `retryable` 仅 `read_failed=true`。
- 路径非法、symlink、哈希/行数/Schema/分区不一致统一 `file_corrupt`。
- detail 不包含内部路径、SQL 或异常文本。

技术分析：

- 保持 `200`，新增 `point_data_available: bool` 和 `point_data_unavailable_reason: enum | null`。
- 明细不可用时仍返回 SQLite 支撑的历史聚合。
- active 空 generation 为 `point_data_available=true`；合法空数组不等同故障。
- `evidence_available` 继续可选，含义固定为“该指标结果对应的 `(task_id, network_element_type, source_rule_code)` 存在 active generation”；零点 active generation 必须为 `true`，只查 SQLite，不 stat 文件或读取 Parquet。
- 若任务尚无 v6 范围快照/最终结果，所有需要指标上下文的接口沿用既有 `409 task_result_requires_rebuild`；已有 v6 快照和最终结果但对应 source scope 无 active generation 时，核心结果 `200`、证据 `424/file_missing`、技术分析 `200` 且 `point_data_available=false`。

OpenAPI 先更新以下边界：

- `docs/api/openapi.yaml` 的 evidence `424` 响应和专用 Schema。
- `KpiTechnicalAnalysisV6` 的两个新增字段。
- 前端生成客户端和测试。

### 6. 删除、留存与旧数据

- `delete_task_data()` 级联删除任务 KPI generation、文件清单、日聚合、最终结果、范围快照、规则结果和任务行。
- 删除任务先提交逻辑删除/fence 和 `task_data_purge_jobs`，再返回 `204`；物理文件删除失败保留可重试 job。
- retention 通过 lease/fence 协调，可清理活动文件但要保留 manifest 行和 `purged_at`；后续证据返回 `file_missing`。
- purge 对已不存在文件幂等成功；不得无约束通配符或删除任务根外路径。
- 四类台账不参与 KPI 删除、retention、purge 或 VACUUM 以外的任何改写。
- 旧 JSONL 不写、不读、不回填；作为派生数据随后续清理移除。
- 有 v6 最终结果的旧任务继续展示；无结果快照的旧任务沿用既有“需要重建”。

### 7. 破坏性迁移与空间回收

必须先修正 `init_db()` 顺序：持久化迁移状态检查早于进程内 schema signature 快路径，未完成迁移不能被跳过。

迁移状态：

```text
requested
-> inventory_verified_before
-> dropped
-> checkpointed
-> vacuumed
-> inventory_verified_after
-> completed
```

关键步骤：

1. 获取跨进程维护文件锁和持久化 maintenance fence。
2. 阻止任务写入、KPI 发布、lease 获取、retention 和 purge。
3. 等待发布锁和读租约收敛；无法收敛则失败，不继续。
4. 记录四类台账行数、业务主键集合、canonical 内容摘要和 `foreign_key_check` 基线。
5. 在事务中删除两张旧表和全部专属索引。
6. 执行 `PRAGMA wal_checkpoint(TRUNCATE)`，`busy` 非 0 时停止。
7. 复核台账与 `integrity_check`，不一致则停止。
8. 事务外执行 `VACUUM`。
9. 再 checkpoint、做完整性和台账前后摘要比较，确认旧表不存在、空闲页回收、数据库文件缩小。
10. 标记完成；第二次启动只做轻量结构校验，不重复 VACUUM。

失败时保留最后完成阶段，下次启动安全续跑；任何阶段都不得重建旧表或恢复旧点数据。

## 实施阶段

### 阶段 A：依赖、Schema 与迁移骨架

- 将 PyArrow 提升为正式依赖并刷新锁。
- 新增 KPI point store 相关 SQLite 模型、索引和 `latest_measured_at`。
- 删除旧逐点 ORM 模型、索引补建和初始化路径。
- 实现 `schema_migrations`、维护 fence、台账摘要和破坏性迁移状态机。
- 先写失败注入测试：旧表重启复活、checkpoint busy、VACUUM 失败、台账变化。

### 阶段 B：Parquet 流式存储与读取

- 实现固定 Arrow Schema、路径安全、清单、fingerprint 和原子文件发布。
- 实现 CSV 有界流式解析、按指标/日期写 staging Parquet。
- 实现多别名首个有效值、零值、零分母、解析失败、非法时间和 NaN/Inf 语义。
- 实现文件校验、按清单选文件、row group 谓词下推和扫描行数预算。
- 实现 read lease、generation 发布锁、状态机和 CAS active 切换。
- 实现 generation 失败注入、相同 manifest 复用、连续重跑和孤儿清理。

### 阶段 C：核心聚合与业务查询替换

- 在发布事务中生成/替换 `task_kpi_metric_daily_aggregates_v6`。
- 修正 `_deduplicate_points()`、派生配对、raw consistency 和 7 日趋势投影，保持既有判定语义。
- 移除 `get_kpi_workbench_source_data()` 对 v6 点表和 JSONL 的依赖。
- 移除 `list_kpi_points_v6()`、旧 JSONL 回填和 `kpi_history.py` 回退。
- 将 `kpi_daily_health_query.py` 和跨任务技术分析改为核心 SQL。
- 在 active 切换事务中更新 `latest_measured_at`。
- 调整 `tasks.py`/`cli.py` 终态顺序，失败不完成、不清理。

### 阶段 D：API、前端与错误语义

- 先更新 OpenAPI：424 专用 Schema、reason/retryable、技术分析降级字段。
- 实现 Pydantic/FastAPI 响应和异常映射。
- 生成前端 API 客户端。
- 在现有 `KpiEvidenceDrawer` 中按 `reason/retryable` 展示可重试/不可重试提示。
- 在既有技术分析区块显示降级说明，不新增布局或入口。
- 补充前端组件测试和一条完整 E2E。

### 阶段 E：清理、代表性样例与性能

- 实现 `task_data_purge_jobs`、任务删除 fence、retention 与 lease 协调。
- 扩展 `tests/fixtures/make_real_package.py`：零点、单点、多点、多指标、重复时间、多来源、零分母、非法时间、Unicode 和 UTC+8 日界。
- 增加移除明细文件后核心 API 成功的测试。
- 增加 191 万点性能基准和 110% 扫描预算。
- 更新架构/数据模型/API 文档并完成全部门禁。

## 测试策略

### 单元测试

- Parquet Schema、无损往返、UTC 微秒、UTC+8 日界、Unicode。
- 零点、单点、多点、重复时间、多来源、多指标、多单位。
- `0.0`、NULL、零分母、解析失败、非法时间、NaN/Inf。
- 多别名：首别名空、第二别名有效、多个均有效、部分解析失败；一个逻辑点只产生一行。
- fingerprint canonical 覆盖、文件 SHA-256、行数、时间范围和分区。

### 集成测试

- generation 状态机、active 唯一、并发发布、CAS 冲突和 stale lock。
- 写入、校验、rename、active 切换失败注入；旧 active 保持可读。
- 连续同输入重跑 10 次、空 generation、失败 staging 清理。
- 409/424/200 降级矩阵；文件缺失/截断/哈希错/行数错/路径穿越/symlink。
- 删除明细文件后汇总、列表、关注、最终判定、趋势和最新时间仍正常。
- 删除任务后 KPI 派生数据清空，四类台账行数/主键/内容摘要不变。
- 连续启动两次，旧表不复活、活动清单不变、不重复 VACUUM。

### 契约测试

- OpenAPI 与 Pydantic evidence 424 detail 完全一致。
- 技术分析 200 降级字段、空数据和正常数据语义一致。
- `python build.py contract`、`python build.py gen-web-api` 通过。

### 前端测试

- 现有证据抽屉不可重试错误不显示重试；可重试错误保留重试。
- 技术分析降级提示与正常空数组文案可区分。
- 一条 E2E：从既有 KPI 入口打开证据抽屉，验证降级提示，不新增页面。

### 性能测试

```text
PATROLX_RUN_PERF=1 python -m pytest tests/test_kpi_point_store_perf.py
```

断言：

- 191 万点任务发布后核心库不新增逐点行。
- 首屏 < 2 秒，单指标证据 < 3 秒。
- 目标证据扫描行数不超过所需行数 110%。
- 跨任务技术分析 SQL 数量固定。
- 代表性升级库文件体积下降至少 70%，`freelist_count` 回收。

## 代表性样例与展示效果

`tests/fixtures/make_real_package.py` 追加固定时间戳、可重复生成的合成 CSV 文件，既有样例只增不减。样例至少覆盖：

- 合法零点指标。
- 单点与多点。
- 多对象、多指标、多测量单元。
- 同对象/周期/时间的重复点。
- 多来源文件。
- 多别名列且首个有效值规则。
- `0.0`、空值、零分母、非法时间和非有限值。
- Unicode 对象键。
- UTC+8 日期边界。

验收必须通过真实操作验证：使用样例运行任务，在既有 KPI 工作台看到指标结果，打开证据抽屉看到当前/昨日与来源；删除隔离临时目录中的明细文件后，核心列表仍可打开，证据显示明确不可用，技术分析显示降级提示。

## 风险与缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| SQLite 删除后旧模型重新建表 | 旧表复活、空间目标失败 | 删除模型、索引补建和所有 DDL；连续启动与 `sqlite_master` 断言。 |
| VACUUM 与其他连接竞争 | 迁移失败或锁库 | 跨进程维护 fence、lease 收敛、busy checkpoint 零容忍、独立连接执行。 |
| 台账被意外改写 | 资产损失 | 前后行数、业务主键和 canonical 内容摘要 fail closed。 |
| 文件写入和 DB 提交非原子 | 半套版本可见 | staging + validated + 短事务 active 切换 + lease。 |
| 按指标读取仍扫描过大文件 | 证据超时 | 指标/日期分文件、排序、row group 统计、列裁剪和 110% 测试。 |
| JSONL 残留回退 | 文件缺失语义失真 | 删除启动回填和所有运行时回退路径；反例测试。 |
| 终态先于 KPI 发布 | completed 任务无 KPI | KPI active 切换先于 completed，失败不清理。 |
| 前端把永久缺失当可重试 | 用户反复重试 | 专用 `retryable` 矩阵与组件测试。 |
| 真实数据进入 Git | 安全事件 | 只用合成 fixture；提交前检查 `git status` 与 `git diff --cached --name-status`。 |

## 复杂度跟踪

无宪法门禁违规。文件格式与数据库双存储带来的 generation、lease、purge 和破坏性迁移复杂度，均由“核心结果在文件缺失时仍可用”“单规则重跑不混合版本”“旧逐点表必须实际删除并回收空间”三个不可妥协需求直接驱动；没有采用会破坏这些需求的其他简化方案。

## 设计后宪法复核

| 门禁 | 阶段 1 复核 |
| --- | --- |
| 离线优先 | PASS：无新增在线来源或外部服务。 |
| 一个包、一个任务 | PASS：所有路径和索引仍以 `task_id` 和来源规则 scope 隔离。 |
| 真实数据隔离 | PASS：quickstart、fixture、迁移和性能测试均使用隔离合成数据。 |
| 任务派生数据可丢弃 | PASS：删除路径覆盖全部 KPI 派生数据，台账摘要保护资产。 |
| 效果图确认门禁 | PASS：只复用现有组件状态，不改变布局、信息层级或入口。 |
| 契约驱动 | PASS：OpenAPI → Pydantic/FastAPI → 生成客户端 → 前端测试顺序固定。 |
| 模式同构 | PASS：CLI/API 使用相同 point store、发布器和最终结果。 |
| 增量重跑 | PASS：来源规则 scope、active 唯一和 CAS 切换保证隔离。 |
| 轻量默认 | PASS：SQLite + 本地 Parquet + PyArrow，无外部依赖。 |
| 容错与安全 | PASS：单点/文件/指标失败隔离，路径、租约、哈希和资源访问有边界。 |

## 验证门禁

涉及依赖、数据模型、迁移、存储、API、前端和全流程，实现完成后必须执行：

```bash
python build.py lock
python build.py contract
python build.py gen-web-api
python build.py lint
python build.py test
python build.py verify
python build.py verify-one --rule kpi.measurement_units
python build.py web-build
python build.py e2e
PATROLX_RUN_PERF=1 python -m pytest tests/test_kpi_point_store_perf.py
```

完成定义还必须包含：

- 191 万点代表性任务核心库逐点记录为 0。
- 文件删除后核心 KPI 接口成功率 100%，证据返回稳定 424，技术分析返回 200 降级。
- 旧表和专属索引在连续两次启动后均不存在。
- 四类台账行数、业务主键集合和内容摘要前后一致。
- 连续重跑 10 次只保留一个 active generation。
- 现有 KPI 判定和 `rule_version` 无变化。
- 页面结构、入口和布局无变化。
