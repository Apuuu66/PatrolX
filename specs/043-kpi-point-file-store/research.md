# 阶段 0 研究：KPI 原始点文件化存储

**日期**：2026-11-17
**规格**：[spec.md](spec.md)
**结论**：采用任务级、按指标与自然日分区的 Parquet 文件作为 KPI 原始点唯一权威来源；SQLite 只保存可解释工作台的核心结果、日聚合、活动版本、文件清单和生命周期状态。旧逐点表直接删除，JSONL 不再双写或回退。

## 1. 文件格式与依赖

### Decision

- 使用 Apache Parquet + PyArrow 作为明细文件格式和读写实现。
- 将 `pyarrow>=16.0` 从可选 `data` 依赖提升为正式运行依赖；锁文件由 `python build.py lock` 统一刷新。
- 使用 zstd 压缩、固定 Arrow Schema、`schema_version=1`、约 32,768 行/row group。
- 禁止使用 pandas 读取整份 CSV 或构造整任务 DataFrame；CSV 与点位必须流式处理。
- 写入使用 `ParquetWriter`，按稳定批次追加 row group；最终文件关闭、`fsync`、计算 SHA-256 后再原子发布。

### Rationale

Parquet 支持列裁剪、谓词下推、行组统计和字典编码，适合“按指标读取、按日期和对象过滤”的证据访问。PyArrow 可以直接控制 Schema、row group、时间精度与嵌套来源证据，不需要把 190 万点全部物化到内存。zstd 在离线任务文件上提供稳定压缩率，且不改变逻辑行。

### Alternatives considered

- **CSV/JSONL**：可读但扫描成本高、无列裁剪和行组统计，容易重新形成第二套非结构化点位存储。
- **SQLite 逐点表**：已证明会带来 GB 级核心库和多组索引膨胀，直接违背本次目标。
- **DuckDB 单文件**：查询能力强，但增加新的数据库形态、生命周期和并发语义，当前只需不可变文件读取。
- **Arrow IPC/Feather**：读写快，但压缩、行组裁剪与生态查询能力弱于 Parquet。
- **整文件 pandas/pyarrow 物化**：内存峰值随真实包增长，不满足流式和故障隔离要求。

## 2. 文件目录、分区与清单

### Decision

每个任务的活动明细位于：

```text
output/<task_id>/kpi/points/<generation_id>/manifest.json
output/<task_id>/kpi/points/<generation_id>/<metric_file_id>/data_date=YYYY-MM-DD/part-00000.parquet
output/<task_id>/kpi/points/.tmp-<uuid>/
```

- `generation_id` 由服务端生成，不能由 CSV 内容或用户路径拼接。
- `metric_file_id` 是规范化分区键的稳定 SHA-256 派生标识；测量单元、指标、对象、日期等用户可控字符串不直接进入路径。
- 默认按“来源规则 + 测量单元 + 指标 + UTC+8 自然日”分文件；同一文件内按对象、周期和测量时间排序。必要时可按对象增加子分区，但分区决策必须记录进清单。
- 每个 generation 写一份不可变 `manifest.json`。SQLite 的 `task_kpi_point_files` 是查询索引，清单文件与 SQLite 行必须一一对应；任一不一致视为损坏。
- 清单至少记录：generation、schema 版本、来源规则、规则版本、文件相对路径、分区键、SHA-256、字节数、行数、最小/最大 `measured_at`、日期范围、row group 数量、创建时间。
- 读取只允许从 `task_id` 根目录下由清单给出的规范化相对路径定位；禁止 glob 整个任务目录，禁止绝对路径、`..`、NUL、目录逃逸和 symlink 逃逸。
- 发布时先写 `.tmp-<uuid>`，校验完成后将 generation 目录原子 rename 为最终名称。目录与文件权限沿用运行用户最小权限。

### Rationale

按指标和日期分文件能把单指标当前/昨日证据限制在目标文件集合，文件大小和 row group 统计稳定，便于满足 110% 扫描预算。使用哈希路径可避免对象键、指标 ID 或来源字段中的特殊字符导致路径穿越和跨平台问题。清单是文件系统与 SQLite 之间的校验边界。

### Alternatives considered

- **一个任务一个巨型 Parquet**：单指标请求仍可能扫描大量无关行，不能稳定满足查询预算。
- **一个对象一个文件**：对象数量多时产生数千小文件，读取元数据成本高；对象过滤可依赖排序和谓词下推。
- **完全按用户字符串建目录**：可读性好但路径安全、长度和跨平台兼容风险高。
- **只依赖目录扫描**：无法证明文件属于哪次完整发布，也无法安全处理残留版本。

## 3. Parquet 逻辑行与字段契约

### Decision

一行 Parquet 表示“一个非空 CSV 物理行 × 一个逻辑指标选择结果”，不是一个别名列一行。一个指标的多个别名列按表头顺序选出首个有效值，所有别名证据保存在同一行的有序 `source_rows` 中，不求和、不平均、不重复计数。

首版 Schema 至少包含：

```text
point_fingerprint: fixed_size_binary[32]
task_id: string
network_element_type: string
source_rule_code: string
rule_version: string
measurement_unit_id: string
metric_resource_id: string
object_key: string
period_minutes: int32 nullable
data_date: date32                 # NOT NULL; 非法/空时间使用 1970-01-01 哨兵分区
measured_at: timestamp[us, UTC] nullable
measured_at_raw: string
time_status: string              # valid | empty | invalid
value: float64 nullable
value_status: string             # valid | empty | zero_denominator | parse_error | non_finite | invalid_time
value_is_finite: bool
raw_value: string
source_file: string
line_number: int64
column_index: int32
source_rows: list<struct<
  source_file: string,
  line_number: int64,
  column_index: int32,
  column_name: string,
  raw_value: string,
  parsed_value: float64 nullable,
  value_status: string,
  time_status: string
>>
denominator_evidence: struct<
  source_file: string,
  line_number: int64,
  column_index: int32,
  column_name: string,
  raw_value: string,
  parsed_value: float64 nullable,
  parse_status: string
> nullable
```

- `0.0` 是合法值，不能转成 `NULL`。
- 空值、零分母不适用、解析失败、非有限值和非法时间必须使用不同状态，不得合并成“无数据”。
- `NaN`/`Inf` 若被既有 `float()` 接受，则保留原数值并写 `value_is_finite=false`；读取层禁用依赖有限值的统计，不得静默改写业务值。
- 有效值但时间非法时仍写 Parquet 行，`measured_at` 为空、`time_status=invalid`、`value_status=invalid_time`，固定写入 `data_date=1970-01-01` 哨兵分区；有效数值但时间为空时使用 `time_status=empty`、`value_status=invalid_time`，同样进入哨兵分区。两种行均不参与日期窗口、日聚合、趋势或当前/昨日证据查询。
- 成功率零分母的请求数分母必须保存列名、列索引、原值、解析值和状态；不能只保存一个派生结果。
- `data_date` 非空：有效 `measured_at` 转 UTC+8 自然日；非法或空时间固定写 `1970-01-01`，该哨兵分区永不进入日窗口、趋势、聚合或证据的当前/昨日查询。

### Rationale

该 Schema 同时服务于证据追溯、解析诊断和可重算聚合。一个物理行只产生一个逻辑点，可保持旧判定对多别名的“首个有效值”语义；显式状态避免零值、空值和解析失败混淆。嵌套来源证据保留列位置和原文，满足来源追溯要求。

### Alternatives considered

- **每个别名一行**：同一物理测量被重复计数，改变业务语义。
- **只保存数值和来源文件**：无法解释零分母、非法时间、解析失败与多列优先级。
- **把非法时间行丢弃**：丢失可追溯证据，违反单条脏数据不影响其他数据的原则。
- **将 NaN/Inf 直接转 NULL**：会静默改变既有判定。

## 4. 排序、去重与聚合语义

### Decision

Parquet 稳定排序键：

```text
data_date,
object_key,
period_minutes NULLS LAST,
measured_at,
source_file,
line_number,
column_index
```

- 写文件前不按 `(object_key, period_minutes, measured_at)` 去重；重复事实必须保留。
- 去重仍发生在日聚合层：同对象、同周期、同测量时间的有效值取均值；分子、分母和原始成功率按既有规则合并；来源文件保留完整集合。
- 派生指标只配对同对象、同周期、同测量时间的分子与分母；分子和分母的和、数量、零分母和双方均零状态进入日聚合。
- `latest` 使用稳定顺序中的最后有效去重点；该顺序通过日聚合的 `latest_point_order` 固化，避免未来读取顺序漂移。
- 7 日趋势固定按第 6 天到当天排列，标签继续使用既有 `measured_at.strftime("%H:%M")` 语义。

### Rationale

保留原始重复行可完整审计来源；把去重推迟到聚合层可以保持和现在 `_deduplicate_points()` 一致。稳定顺序让 `latest` 在相同测量时间、多个文件和多个来源下仍可重现。

### Alternatives considered

- **写入前去重**：无法说明哪些来源行被合并，也无法回放原始证据。
- **读取时依赖文件枚举顺序**：不同部署、清理和分区会产生不同 `latest`。
- **把 7 日趋势改成自然日标签**：改变既有可见语义，规格明确禁止。

## 5. Fingerprint、清单摘要与完整性

### Decision

- 点级 fingerprint 使用 canonical JSON + SHA-256，覆盖完整事实：任务、网元类型、来源规则、规则版本、测量单元、指标、对象、周期、时间原值和规范化时间、值原文/数值/状态、有限性、来源文件、行号、列索引、有序 `source_rows`、零分母证据。
- fingerprint 不包含任务目录、generation 目录、压缩参数、row group 大小或文件系统时间。
- 文件 SHA-256 覆盖实际 Parquet 字节；generation `manifest_digest` 覆盖排序后的文件摘要、行数、大小、schema 版本、分区和逻辑元数据。
- 发布前重新读取每个 Parquet 文件的元数据，校验 Schema、列集合、行数、字节数、最小/最大时间、分区值和 SHA-256。
- 读取证据前校验目标文件的清单摘要；哈希、行数、分区或时间范围任一不符均归为 `file_corrupt`。

### Rationale

canonical fingerprint 使相同逻辑输入在不同目录和不同运行中保持稳定；文件哈希保证实际字节未被替换。两层校验分别覆盖“业务事实是否一致”和“文件是否完整”。

### Alternatives considered

- **只用文件大小/修改时间**：无法检测内容损坏或静默替换。
- **只用文件 SHA-256**：无法证明逻辑字段和来源证据完整。
- **fingerprint 包含绝对路径或压缩参数**：同一逻辑输入重跑会产生不同身份，破坏幂等。

## 6. SQLite 核心模型与 generation 状态机

### Decision

新增或调整以下核心结构：

- `schema_migrations`：持久化破坏性迁移版本、阶段、重试次数、台账前后摘要和数据库空间统计。
- `task_kpi_point_generations`：generation 元数据、状态、序号、manifest 摘要、文件数、点数、总字节、时间范围。
- `task_kpi_point_files`：generation 下的文件清单与筛选索引，包含相对路径、哈希、行数、大小、分区、时间范围；增加 `purged_at` 表示活动清单仍在但文件已清理。
- `task_kpi_metric_daily_aggregates_v6`：按任务、来源规则、网元类型、测量单元、指标、对象、周期和日期固化的日统计。
- `task_kpi_point_generation_locks`：跨进程发布锁。
- `task_kpi_point_read_leases`：跨进程证据读取租约。
- `task_data_purge_jobs`：任务删除、留存清理、旧 generation 和失败 staging 的持久化清理任务。
- `task_kpi_scope_snapshots.latest_measured_at`：任务级最新测量时间缓存；发布事务从活动 generation 重算。

generation 状态固定为：

```text
building -> validated -> active -> superseded -> cleaned
building / validated -> failed
```

- `building`：文件或清单尚未完成，不可读取。
- `validated`：文件、哈希、行数、时间范围和清单均通过校验，尚未切换为活动版本。
- `active`：当前 scope 唯一权威版本；允许零文件/零点。
- `superseded`：已被新版本替换，等待无租约后的安全清理。
- `cleaned`：文件已由 purge job 清理，仅保留必要的已失效元数据或直接删除记录。
- `failed`：发布失败；不得被证据读取。

同一 `(task_id, network_element_type, source_rule_code)` 最多一个 active generation，使用部分唯一索引强制。同一逻辑 scope 的最终结果冲突必须在切换前显式拒绝，不能依赖偶然的唯一约束异常覆盖其他来源。

### Rationale

文件写入不能与 SQLite 事务原子提交，必须通过“不可变 generation + 短事务切换”提供可见性边界。状态机让崩溃恢复知道是继续校验、清理 staging 还是保留旧 active。来源规则是单规则重跑的最小隔离 scope。

### Alternatives considered

- **直接覆盖活动文件**：失败会暴露半套新数据。
- **只保留目录，不保留 generation 元数据**：无法证明活动版本，也无法处理 lease 和清理。
- **每个任务只有一个 generation**：单规则重跑会替换其他规则文件，违反隔离要求。
- **使用 `source_rule_code=NULL` 伪装公共 scope**：SQLite 唯一约束对 NULL 有缺陷，且无法区分归属。

## 7. 发布、幂等与并发

### Decision

发布流程：

1. 获取 scope 级持久化发布锁，写入 owner token、过期时间和 heartbeat。
2. 创建 `building` generation 和唯一 staging 目录。
3. 流式写 Parquet、manifest 和逐文件摘要。
4. 关闭文件、`fsync`、原子 rename、重新打开校验。
5. 将 generation 标为 `validated`。
6. 在同一短 SQLite 事务中执行 compare-and-set：
   - 复核旧 active generation；
   - 旧 active 改为 `superseded`；
   - 新 generation 改为 `active`；
   - 替换来源规则的最终指标结果和日聚合；
   - 更新 `task_kpi_scope_snapshots.latest_measured_at`；
   - 创建旧 generation/staging 的 purge job。
7. 事务成功后，才允许写 completed 任务终态文件并执行留存清理。
8. 若当前 active 的 `manifest_digest` 与候选完全相同，删除 staging 并复用 active，不新增 generation 序号。

- 发布锁必须有 TTL、heartbeat 和 owner token；崩溃后只能由确认过期的接管者重新获得。
- 同 scope 的 active 切换失败时旧 active、旧结果、旧聚合保持完整。
- 发布者不得在事务外修改 active 可见性；读取者只能在短事务中获取租约。

### Rationale

两步发布把慢文件 I/O 与短事务原子切换分开。manifest 相同直接复用，满足连续重跑不累积活动版本。CAS 防止两个发布者都基于同一旧 active 覆盖对方。

### Alternatives considered

- **文件写完再逐行更新 SQLite**：慢、并发窗口大，容易新旧混合。
- **把 staging 文件直接标 active**：未校验完成时读者可能打开不完整文件。
- **用进程内锁**：API、CLI 和工作进程不共享锁。
- **每次重跑都生成新 active**：活动版本和文件目录会持续累积。

## 8. 读租约、任务 fence 与清理

### Decision

读取协议：

1. 在 `BEGIN IMMEDIATE` 或等价短事务中读取 active generation。
2. 插入 `open` read lease，绑定 generation、manifest_digest、owner token 和过期时间。
3. 同一事务内再次确认该 generation 仍为 active 且 manifest 未变。
4. 提交后打开文件。
5. 长读按 heartbeat 续约，结束后写 `released_at`。
6. 若事务 busy 或快照变化，重试整个握手，不得使用旧 active 绕过租约。

清理语义：

- `superseded`/`failed` 的文件只有不存在未过期 lease 时才能由 purge job 删除。
- retention 可以清理活动文件，但必须保留 active generation 和 `task_kpi_point_files` 行，并写 `purged_at`；后续证据返回 `file_missing`，核心接口仍工作。
- 显式删除任务先提交删除 fence、逻辑删除和 purge job，再返回 `204`；物理删除失败保留可重试 job。
- 四类局点台账不参与任何任务级清理；其字符串 `task_id` 最小关联保留。
- 文件已不存在是 purge 的成功幂等结果，不得无限重试。

### Rationale

文件不在 SQLite 事务内，必须有跨进程租约避免“读者读到旧 active 后文件被清掉”。任务 fence 避免删除、重跑和留存清理交错产生孤儿或半套结果。

### Alternatives considered

- **长事务包住文件读取**：长期占用连接，且阻塞发布。
- **只在内存中计数引用**：多进程和崩溃后不可靠。
- **删除前只检查一次 active**：存在检查与打开文件之间的竞态。
- **retention 直接 `rmtree`**：会无协调地清掉活动证据，且无法产生可重试记录。

## 9. 日聚合、趋势、最新时间与核心查询

### Decision

`task_kpi_metric_daily_aggregates_v6` 至少保存：

- 去重后的点数和有效点数、零值数。
- `value_sum`、`value_min`、`value_max`、`latest_value`、`latest_point_order`。
- 首次/末次有效 `measured_at`。
- 普通空值、零分母不适用、解析失败、非有限值、非法时间计数。
- `has_unreadable`。
- 完整来源文件集合及兼容的 primary source file。
- 原始成功率统计：raw 值数量、加权和/权重和、最小/最大/最新。
- 派生精确配对统计：配对数量、分子/分母和、最小/最大/最新、零分母、双方均零、raw consistency 所需分量。
- `device_id` 等可索引技术分析维度；版本仍从任务汇总关联，不改变版本比较身份。

查询边界：

- 首屏、指标列表、需处理分组、团队关注、最终判定、`latest_measured_at`、日聚合和 7 日趋势只读 SQLite。
- 7 日趋势不建第二张物化表；发布事务写入每日统计，查询端对最多 7 行做确定性投影，并补齐缺失日期。
- 证据只读取目标指标、分子/分母指标和 raw 成功率对应的活动文件；先按清单选择文件，再下推日期、对象、周期和测量时间窗口及列裁剪。
- 跨任务技术分析使用日聚合/最终结果单条 SQL，不逐任务 N+1，也不扫描所有候选任务原始点。
- `mean` 由 `value_sum / valid_point_count` 重算；`sum`、`max`、`min`、`latest` 直接使用固化统计，配置切换不重新读 Parquet。

### Rationale

把首屏和趋势所需的全部解释字段固化后，文件缺失只影响证据，不影响核心结论。日级分文件与日聚合同时降低查询扫描和重算成本，并保持当前 UTC+8 日界和 7 日标签语义。

### Alternatives considered

- **只固化最终日值**：切换 `mean/sum/max/min` 时必须回扫文件，违反规格。
- **每次查询读取 Parquet 求趋势**：核心视图依赖明细文件，文件清理后不可用。
- **为 7 日趋势建独立表**：引入第二份派生状态和失效逻辑，收益不足。
- **每个任务查一次技术分析**：任务数增长时产生明显 N+1。

## 10. 旧表破坏性迁移与空间回收

### Decision

一次受控迁移状态机：

```text
requested
-> inventory_verified_before
-> dropped
-> checkpointed
-> vacuumed
-> inventory_verified_after
-> completed
```

任何阶段失败进入 `failed`，保留最后完成阶段，下次启动从安全阶段继续；绝不重建旧表。

启动顺序：

1. 先读取持久化迁移状态，再判断进程内 schema signature 快路径。未完成迁移不得被快路径跳过。
2. 获取跨进程维护文件锁和持久化 maintenance fence。
3. 阻止新任务写入、KPI 发布、租约获取、retention 和 purge。
4. 等待已有发布锁与读租约收敛；无法收敛则失败退出，不继续危险操作。
5. 捕获四类台账的行数、业务主键集合、全业务列 canonical 摘要和基线 `foreign_key_check`。
6. 在一个事务中执行 `DROP TABLE IF EXISTS task_kpi_points`、`DROP TABLE IF EXISTS task_kpi_points_v6`；SQLite 会同步删除专属索引。
7. 删除 `TaskKpiPoint`、`TaskKpiPointV6` 模型、索引补建函数、旧读取/写入/回填路径，确保 `create_all()` 不再重建旧表。
8. 执行 `PRAGMA wal_checkpoint(TRUNCATE)`，返回 `busy=0` 才继续。
9. 复核台账摘要、`integrity_check` 和基线外键问题；不一致则停止。
10. 事务外执行 `VACUUM`，不能包在 `engine.begin()` 中。
11. 再执行 WAL checkpoint、`integrity_check` 和台账前后摘要比较。
12. 校验旧表/索引不存在、`freelist_count` 和文件大小下降，再将迁移标记 `completed`。
13. 完成状态写入后再做一次安全 checkpoint；连续启动只做轻量校验，不重复 VACUUM。

台账校验：

- `inventory_devices` 使用 `device_id`。
- `inventory_observations` 使用 `observation_id`。
- `inventory_parse_results` 使用 `task_id`。
- `inventory_change_audits` 使用 `audit_id`。
- 行按业务主键排序，JSON 键排序、数组保持顺序、时间统一 UTC ISO；不使用 SQLite `rowid` 作为身份。
- 四类台账不得新增指向可丢弃 `tasks(task_id)` 的外键；任务删除也不能级联台账。

### Rationale

只有删除模型和所有补建入口，才能证明旧表不会在下次 `create_all()` 复活。checkpoint 与 VACUUM 必须在无活动连接、可验证的维护窗口内执行，因为 VACUUM 不能在事务中运行，busy checkpoint 继续执行会破坏空间回收安全性。

### Alternatives considered

- **只 `DELETE FROM` 旧表**：表和索引仍存在，空间和结构目标失败。
- **迁移或备份旧点**：用户明确禁止，且会延长破坏性升级窗口。
- **依赖 `PRAGMA schema_version` 快路径**：进程缓存不是持久化迁移事实。
- **VACUUM 包在事务中**：SQLite 直接拒绝。
- **忽略 checkpoint busy**：无法证明没有其他连接，VACUUM 可能失败或与其他进程竞争。

## 11. 证据不可用与技术分析降级契约

### Decision

证据接口：

- `200`：active 空 generation，返回合法空数据。
- `200`：文件存在、路径合法且清单校验通过。
- `424`：`code=kpi_evidence_unavailable`，专用 `detail` Schema。
- `detail.reason` 仅取：`file_missing`、`file_corrupt`、`read_failed`。
- `file_missing`：已有 v6 范围快照/最终结果但对应 source scope 无 active generation；或 active manifest 存在但目标文件/目录不存在，`retryable=false`。
- `file_corrupt`：哈希、字节数、行数、Schema、时间范围、分区、路径非法或 symlink 逃逸，`retryable=false`。
- `read_failed`：权限、I/O、超时等暂时性读取失败，`retryable=true`。
- `detail` 返回 `task_id`、`measurement_unit_id`、`metric_resource_id`、`reason`、`retryable` 和稳定的 `recovery_hint`；不暴露内部绝对路径、SQL 或异常文本。
- `EvidenceUnavailable` 响应引用专用 `KpiEvidenceUnavailableError`，不能继续使用宽松的通用 `Error`。

技术分析：

- 保持 `200`，新增服务端始终填充的 `point_data_available: bool` 和 `point_data_unavailable_reason: enum | null`。
- 明细无 generation、缺失、损坏或读取失败时，历史聚合仍尽可能从 SQLite 返回；`cross_task_history` 和 `version_comparisons` 不因明细故障返回 500。
- active 空 generation：`point_data_available=true`；合法空数组不等同于“明细不可用”。
- 若任务尚无 v6 范围快照/最终结果，所有需要指标上下文的接口沿用既有 `409 task_result_requires_rebuild`，不能先落入 `424` 或技术分析 `200` 降级分支。
- 保留最终结果但无 active generation 的旧 v6 任务：核心结果 `200`，证据 `424/file_missing`，技术分析 `200` 且 `point_data_available=false`。
- `evidence_available` 保持现有可选布尔字段，含义固定为“该指标结果对应的 source scope 存在 active generation”；零点 active generation 为 `true`。字段只通过 SQLite generation 状态判断，不能通过遍历或 stat Parquet 决定。

### Rationale

这组字段把“evidence 暂不可用但核心结论仍有效”变成可机读契约。失败原因只保留三种，避免前端和 API 对无限错误文本做分支。技术分析仍返回可用于决策的 SQLite 聚合，符合核心查询与明细解耦。

### Alternatives considered

- **统一返回 424**：会让技术分析失去仍可用的跨任务历史。
- **返回 500 或空数组**：无法区分合法空数据、清理和损坏。
- **所有错误都 `retryable=true`**：会诱导 UI 对永久缺失无限重试。
- **在 detail 暴露文件路径/异常**：泄露现场信息并形成不稳定契约。

## 12. 前端最小改动

### Decision

- 不新增页面、入口、抽屉或布局。
- 现有证据抽屉读取 `detail.reason` 和 `retryable`：不可重试错误显示“明细已清理/文件损坏，请重新上传或重建任务”，不展示重试按钮；可重试错误保留重试。
- 技术分析在既有区块内显示一条降级提示，说明跨任务汇总仍可用、原始点明细不可用。
- 通过 OpenAPI 修改后运行 `python build.py gen-web-api`，前端只消费生成客户端。

### Rationale

规格只改善底层响应和错误说明，布局不变可避开效果图门禁。现有抽屉已有错误态和技术分析区块，只需补充文案和禁用无效重试。

### Alternatives considered

- **新增独立降级页或弹窗**：改变入口和布局，需要效果图确认，且超出需求。
- **隐藏技术分析**：用户会丢失仍可用的历史聚合信息。

## 13. JSONL 与旧任务行为

### Decision

- 停止写 `kpi/history/index.jsonl` 作为长期点位副本。
- 启动时不再回填 JSONL，运行时不读取 JSONL，不保留 DB 缺失时的回退。
- 旧 JSONL 只作为任务现场派生文件，随 retention、显式删除或后续清理移除。
- 有 v6 最终结果的旧任务继续展示核心结果；没有结果快照的旧任务沿用既有“需要重建”语义。
- 清理任务时必须删除该任务的 generation、文件清单、日聚合、最终 KPI 结果和任务派生数据；保留四类台账及其字符串 `task_id`。

### Rationale

如果 JSONL 仍可回退，文件缺失就无法稳定映射为 424，且会重新形成大体积第二副本。旧任务的最终结果已经足够展示核心结论；原始点没有迁移义务。

### Alternatives considered

- **保留 JSONL 双写**：违反唯一文件和磁盘目标。
- **后台把 JSONL 回填数据库**：重新制造逐点表。
- **读取失败时回退 JSONL**：隐藏文件生命周期故障，破坏不可用语义。

## 14. 测试、性能与可观测性

### Decision

测试分层：

- 单元测试：Parquet Schema、流式解析、多别名、状态、fingerprint、日聚合去重和派生配对。
- 集成测试：generation 状态机、发布事务、lease、purge、迁移、台账摘要、失败恢复。
- 契约测试：OpenAPI、Pydantic、生成客户端、424 detail、技术分析 200 降级。
- E2E：现有 KPI 页面打开证据抽屉，覆盖不可重试错误和技术分析降级提示。
- 代表性样例：扩展 `tests/fixtures/make_real_package.py`，追加零点、单点、多点、多指标、零分母、重复时间、多来源和非法时间边界；固定时间戳、幂等、既有样例只增不减。

性能基线：

```text
75 指标 × 51 对象 × 500 个 5 分钟点 ≈ 191 万点
```

- 默认测试不跑大基准；`PATROLX_RUN_PERF=1` 显式启用。
- 首屏/翻页/关注 < 2 秒；单指标证据 < 3 秒。
- 证据读取记录 selected files、selected row groups、scanned rows、required rows；`scanned_rows <= required_rows * 1.10`。
- 技术分析断言固定数量 SQL，不随候选任务数增加。
- 结构化日志至少包含 task_id、source_rule_code、generation_id、file_count、point_count、bytes、failure_reason，不记录真实原始值或敏感路径。

### Rationale

这些测试分别验证格式正确性、并发安全、用户可见语义和性能边界。使用合成固定样例可重复并符合真实数据隔离。

### Alternatives considered

- **只做 API mock 测试**：无法发现 Parquet 损坏、lease 竞态和迁移台账损失。
- **把 191 万点放进默认单测**：反馈慢且不稳定。
- **只断言响应状态码**：无法验证空数据、损坏和降级的区分。
- **记录整个 CSV 行到日志**：可能泄露真实数据，且日志体积不可控。
