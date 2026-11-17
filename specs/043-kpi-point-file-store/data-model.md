# 数据模型：KPI 原始点文件化存储

**日期**：2026-11-17
**规格**：[spec.md](spec.md)
**实现计划**：[plan.md](plan.md)

## 1. 模型边界

本次是破坏性存储演进，保留两类数据的生命周期边界：

- **任务派生数据**：任务、规则结果、发现、KPI 最终结果、KPI 日聚合、KPI generation/文件清单、Parquet 点文件、范围快照、日志和报告。终态后可由统一删除路径级联清理，不要求备份。
- **局点台账资产**：`inventory_devices`、`inventory_observations`、`inventory_parse_results`、`inventory_change_audits`。不参与任务派生数据删除、KPI 文件清理或数据库空间回收后的数据改写；台账使用字符串 `task_id` 保留最小关联，不新增指向 `tasks(task_id)` 的外键。

直接删除 `task_kpi_points`、`task_kpi_points_v6` 及其专属索引。没有旧点表迁移、备份、双写、JSONL 回填或 JSONL 读取回退。

## 2. SQLite 实体

所有时间字段使用 UTC 持久化并以 `*_at` 命名；SQLite 中由 SQLAlchemy `DateTime(timezone=True)` 映射。JSON 字段只保存控制面元数据，不保存逐点数组。

### 2.1 `schema_migrations`

持久化破坏性迁移状态，避免 `init_db()` 的 schema signature 快路径跳过未完成迁移。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `migration_id` | TEXT | PK | 固定为 `043_kpi_point_file_store_v1` |
| `version` | INTEGER | NOT NULL | `1` |
| `state` | TEXT | NOT NULL, CHECK | 见下方状态机 |
| `attempt_count` | INTEGER | NOT NULL DEFAULT 0 | 启动重试次数 |
| `owner_token` | TEXT | NULL | 当前执行迁移的进程 token |
| `lease_expires_at` | DATETIME | NULL | 迁移 fence 租约 |
| `before_inventory_counts` | JSON | NOT NULL DEFAULT '{}' | 四类台账行数 |
| `before_inventory_digest` | TEXT(64) | NULL | 迁移前 canonical 摘要 |
| `after_inventory_counts` | JSON | NOT NULL DEFAULT '{}' | 迁移后行数 |
| `after_inventory_digest` | TEXT(64) | NULL | 迁移后 canonical 摘要 |
| `database_bytes_before` | INTEGER | NULL | 删除前数据库文件字节数 |
| `database_bytes_after` | INTEGER | NULL | `VACUUM` 后数据库文件字节数 |
| `freelist_count_before` | INTEGER | NULL | `PRAGMA freelist_count` 删除前值 |
| `freelist_count_after` | INTEGER | NULL | `PRAGMA freelist_count` 回收后值 |
| `last_error_code` | TEXT | NULL | 稳定错误码，不保存异常原文 |
| `started_at` | DATETIME | NULL | 首次开始时间 |
| `updated_at` | DATETIME | NOT NULL | 最近状态变更 |
| `completed_at` | DATETIME | NULL | 完成时间 |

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

任一步失败时保留最后成功状态与稳定 `last_error_code`。再次启动只从最后成功状态继续；`completed` 只做轻量校验，不重复 `VACUUM`。数据库空间回收必须使用独立连接，`PRAGMA wal_checkpoint(TRUNCATE)` 的 `busy != 0` 立即失败关闭，不得带其他活动连接继续。

### 2.2 `task_kpi_point_generations`

一个 generation 是 `(task_id, network_element_type, source_rule_code)` 的一次完整不可变发布单元。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `generation_id` | TEXT | PK | 服务端 UUID/ULID |
| `task_id` | TEXT | NOT NULL, FK `tasks.task_id` ON DELETE CASCADE | 单任务隔离 |
| `network_element_type` | TEXT | NOT NULL | 网元类型 |
| `source_rule_code` | TEXT | NOT NULL | 来源规则，不由其他规则消费 |
| `owner_key` | TEXT | NOT NULL | 固定为 `rule:<source_rule_code>` |
| `rule_version` | TEXT | NOT NULL | 产生该版本时的规则版本 |
| `generation_seq` | INTEGER | NOT NULL | scope 内单调递增 |
| `status` | TEXT | NOT NULL, CHECK | `building/validated/active/superseded/failed/cleaned` |
| `manifest_path` | TEXT | NOT NULL | 任务根下规范化相对路径 |
| `manifest_digest` | TEXT(64) | NOT NULL | 清单 canonical SHA-256 |
| `schema_version` | INTEGER | NOT NULL | Parquet Schema 版本，首版为 1 |
| `file_count` | INTEGER | NOT NULL DEFAULT 0 | 文件数量；零点空版本为 0 |
| `point_count` | INTEGER | NOT NULL DEFAULT 0 | Parquet 物理行数 |
| `byte_count` | INTEGER | NOT NULL DEFAULT 0 | 文件字节总和 |
| `min_measured_at` | DATETIME | NULL | 有效测量时间最小值 |
| `max_measured_at` | DATETIME | NULL | 有效测量时间最大值 |
| `failure_reason` | TEXT | NULL | 稳定失败原因，不写原始异常文本 |
| `files_purged_at` | DATETIME | NULL | 活动清单保留但文件已清理时非空 |
| `created_at` | DATETIME | NOT NULL | 创建时间 |
| `validated_at` | DATETIME | NULL | 校验通过时间 |
| `activated_at` | DATETIME | NULL | CAS 切换时间 |
| `superseded_at` | DATETIME | NULL | 被替换时间 |
| `cleaned_at` | DATETIME | NULL | 元数据许可删除时间 |

约束与索引：

- `UNIQUE(task_id, owner_key, generation_seq)`。
- 部分唯一索引：`UNIQUE(task_id, network_element_type, source_rule_code) WHERE status='active'`。
- 查询索引：`(task_id, source_rule_code, status)`、`(task_id, status, created_at)`。
- `source_rule_code` 不允许为空，避免 SQLite 对 `NULL` 唯一约束的漏洞。
- `manifest_digest` 相同时必须复用当前 active generation，不创建新 generation。
- active 零点版本必须存在：`file_count=0`、`point_count=0`、`manifest_digest` 仍为合法清单摘要。
- retention 清理活动文件后保留 active generation 和文件行，设置 `files_purged_at`；核心结果仍可读，证据按 `file_missing` 返回。

状态转换：

```text
building -> validated -> active -> superseded -> cleaned
building -> failed
validated -> failed
active -> cleaned                 # 仅显式删除任务或活动版本被任务级 purge 处理
superseded -> cleaned
failed -> cleaned
```

- `building` 不可读取。
- `validated` 只允许同一发布器在持有 scope 锁时切换到 `active`。
- `active` 在同一 scope 唯一。
- 切换失败时旧 active 不变；不得先覆盖旧结果或聚合。
- `failed` 不得被证据读取，其目录进入 purge job。

### 2.3 `task_kpi_point_files`

generation 下每个 Parquet 文件的 SQLite 查询索引。清单 JSON 与这些行必须能一一映射。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `file_id` | TEXT | PK | 服务端 UUID/ULID |
| `generation_id` | TEXT | NOT NULL, FK generation ON DELETE CASCADE | 所属版本 |
| `task_id` | TEXT | NOT NULL | 冗余查询键 |
| `network_element_type` | TEXT | NOT NULL | 冗余查询键 |
| `source_rule_code` | TEXT | NOT NULL | 来源规则 |
| `measurement_unit_id` | TEXT | NOT NULL | 测量单元 |
| `metric_resource_id` | TEXT | NOT NULL | 指标 |
| `partition_key` | TEXT | NOT NULL | canonical 分区键 JSON 或摘要 |
| `data_date` | DATE | NOT NULL | UTC+8 自然日；非法或空时间固定为 `1970-01-01` 哨兵分区 |
| `relative_path` | TEXT | NOT NULL | 规范化任务根下相对路径 |
| `sha256` | TEXT(64) | NOT NULL | 文件字节 SHA-256 |
| `byte_count` | INTEGER | NOT NULL | 文件大小 |
| `row_count` | INTEGER | NOT NULL | 物理行数 |
| `row_group_count` | INTEGER | NOT NULL | Parquet row group 数量 |
| `min_measured_at` | DATETIME | NULL | 文件内有效时间最小值 |
| `max_measured_at` | DATETIME | NULL | 文件内有效时间最大值 |
| `min_object_key` | TEXT | NULL | 行组/文件级对象下界 |
| `max_object_key` | TEXT | NULL | 行组/文件级对象上界 |
| `created_at` | DATETIME | NOT NULL | 写入时间 |
| `purged_at` | DATETIME | NULL | 文件已被 retention/purge 删除 |

约束与索引：

- `UNIQUE(generation_id, relative_path)`。
- `(task_id, network_element_type, source_rule_code, measurement_unit_id, metric_resource_id, data_date)` 用于按指标和日期选文件。
- `(generation_id, data_date)` 用于版本校验。
- `relative_path` 必须匹配 `kpi/points/<generation_id>/<metric_file_id>/data_date=YYYY-MM-DD/part-00000.parquet`，且解析后不得逃逸任务根、不得经过 symlink。
- 文件行中的 `sha256`、`byte_count`、`row_count`、时间范围和分区必须与 manifest 完全一致。

### 2.4 `task_kpi_metric_daily_aggregates_v6`

按“任务 × 网元类型 × 来源规则 × 测量单元 × 指标 × 对象 × 周期 × 日期”固化去重后的统计。它是 7 日趋势、日健康、跨任务汇总和配置重算的唯一点级统计来源。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `id` | INTEGER | PK AUTOINCREMENT | 内部主键 |
| `task_id` | TEXT | NOT NULL, FK `tasks.task_id` ON DELETE CASCADE | 任务 |
| `network_element_type` | TEXT | NOT NULL | 网元类型 |
| `source_rule_code` | TEXT | NOT NULL | 来源规则 |
| `measurement_unit_id` | TEXT | NOT NULL | 测量单元 |
| `metric_resource_id` | TEXT | NOT NULL | 指标 |
| `object_key` | TEXT | NOT NULL DEFAULT '__all__' | 对象 |
| `period_minutes` | INTEGER | NULL | 原始周期；未知为空 |
| `data_date` | DATE | NOT NULL | UTC+8 自然日 |
| `raw_row_count` | INTEGER | NOT NULL DEFAULT 0 | 去重前有效范围物理行数 |
| `point_count` | INTEGER | NOT NULL DEFAULT 0 | 去重后点数 |
| `valid_count` | INTEGER | NOT NULL DEFAULT 0 | 有效值数 |
| `zero_value_count` | INTEGER | NOT NULL DEFAULT 0 | 合法 `0.0` 数 |
| `empty_count` | INTEGER | NOT NULL DEFAULT 0 | 普通空值 |
| `not_applicable_count` | INTEGER | NOT NULL DEFAULT 0 | 零分母不适用 |
| `parse_error_count` | INTEGER | NOT NULL DEFAULT 0 | 解析失败 |
| `non_finite_count` | INTEGER | NOT NULL DEFAULT 0 | NaN/Inf |
| `invalid_time_count` | INTEGER | NOT NULL DEFAULT 0 | 有效值但时间非法 |
| `unreadable_count` | INTEGER | NOT NULL DEFAULT 0 | 不可读证据行 |
| `has_unreadable` | BOOLEAN | NOT NULL DEFAULT 0 | 判定降级标志 |
| `value_sum` | REAL | NULL | 有效值总和 |
| `value_min` | REAL | NULL | 有效值最小值 |
| `value_max` | REAL | NULL | 有效值最大值 |
| `value_latest` | REAL | NULL | 稳定顺序最后有效值 |
| `latest_point_order` | TEXT | NULL | 稳定排序键，保证 latest 可重现 |
| `first_valid_at` | DATETIME | NULL | 首个有效时间 |
| `last_valid_at` | DATETIME | NULL | 最后有效时间 |
| `numerator_sum` | REAL | NULL | 派生指标分子和 |
| `denominator_sum` | REAL | NULL | 派生指标分母和 |
| `numerator_count` | INTEGER | NOT NULL DEFAULT 0 | 分子有效配对计数 |
| `denominator_count` | INTEGER | NOT NULL DEFAULT 0 | 分母有效配对计数 |
| `paired_count` | INTEGER | NOT NULL DEFAULT 0 | 分子/分母同对象同周期同时间配对数 |
| `zero_denominator_count` | INTEGER | NOT NULL DEFAULT 0 | 零分母计数 |
| `both_zero_count` | INTEGER | NOT NULL DEFAULT 0 | 分子和分母均零计数 |
| `raw_value_sum` | REAL | NULL | raw 成功率加权分子 |
| `raw_value_weight_sum` | REAL | NULL | raw 成功率权重 |
| `raw_pair_count` | INTEGER | NOT NULL DEFAULT 0 | consistency 可用配对数 |
| `source_files` | JSON | NOT NULL DEFAULT '[]' | 完整来源文件集合 |
| `primary_source_file` | TEXT | NULL | 兼容既有展示的首个来源 |
| `created_at` | DATETIME | NOT NULL | 写入时间 |
| `updated_at` | DATETIME | NOT NULL | 更新时间 |

唯一性：

```text
UNIQUE(task_id, network_element_type, source_rule_code, measurement_unit_id,
       metric_resource_id, object_key, COALESCE(period_minutes, -1), data_date)
```

SQLite 用两个部分唯一索引表达空周期语义：一个覆盖 `period_minutes IS NOT NULL`，一个覆盖 `period_minutes IS NULL`。不得把 `period_minutes=NULL` 直接放进普通唯一约束。

重算公式：

- `latest`：`value_latest`；无值时为 `NULL`。
- `mean`：`value_sum / valid_count`；`valid_count=0` 时为 `NULL`。
- `sum`：`value_sum`；`valid_count=0` 时为 `NULL`。
- `max`：`value_max`。
- `min`：`value_min`。
- 配置改变只更新计算结果和最终结果，不重新扫描 Parquet。
- 7 日趋势标签继续使用 `measured_at.strftime("%H:%M")`；日期窗口按 UTC+8 自然日，第 6 天到当前日排列。
- 派生指标重算使用 `numerator_sum/denominator_sum`、`paired_count`、`zero_denominator_count`、`both_zero_count`、`raw_value_sum/raw_value_weight_sum`，不得从某个汇总均值反推分子或分母。

索引：

- `(task_id, data_date, network_element_type)`。
- `(task_id, network_element_type, source_rule_code, measurement_unit_id, metric_resource_id, data_date)`。
- `(task_id, network_element_type, object_key, period_minutes, data_date)`。
- 需要关注分组查询的 `(task_id, network_element_type, metric_resource_id)`。

### 2.5 `task_kpi_scope_snapshots`

保留既有字段，新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `latest_measured_at` | DATETIME NULL | 当前活动 generation 的有效最新测量时间 |

更新规则：

- 发布事务内从新 active generation 的 `max_measured_at` 更新。
- 不得在查询时扫描旧点表或 Parquet。
- 零 generation 时置空。
- 文件被 retention 清理后仍保留上述值，因为它是核心结果解释信息，不是点副本。

### 2.6 `task_kpi_point_generation_locks`

scope 级跨进程发布锁。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `scope_key` | TEXT | PK | `<task_id>:<network_element_type>:<source_rule_code>` 的稳定摘要 |
| `owner_token` | TEXT | NOT NULL | 当前持有者 |
| `acquired_at` | DATETIME | NOT NULL | 获取时间 |
| `heartbeat_at` | DATETIME | NOT NULL | 最近心跳 |
| `expires_at` | DATETIME | NOT NULL | TTL |
| `task_id` | TEXT | NOT NULL, INDEX | 清理时可查 |
| `network_element_type` | TEXT | NOT NULL | scope 信息 |
| `source_rule_code` | TEXT | NOT NULL | scope 信息 |

- 获取锁必须在 SQLite 短事务中使用 CAS；未过期锁不可抢占。
- 发布进程定期 heartbeat；超出 TTL 后清理器才可标记失效。
- 数据库空间回收 fence 期间禁止获取任何新锁。

### 2.7 `task_kpi_point_read_leases`

证据读取租约，防止读取过程中旧 generation 文件被删除。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `lease_id` | TEXT | PK | 读取 token |
| `generation_id` | TEXT | NOT NULL, FK generation | 读取的版本 |
| `task_id` | TEXT | NOT NULL, INDEX | 任务 |
| `owner_token` | TEXT | NOT NULL | 读者进程/请求 |
| `acquired_at` | DATETIME | NOT NULL | 获取时间 |
| `heartbeat_at` | DATETIME | NOT NULL | 最近心跳 |
| `expires_at` | DATETIME | NOT NULL | TTL |

- 读取者先在短事务中确认 active/superseded 状态并插入 lease，再打开 Parquet。
- 长读必须 heartbeat；清理器只删除没有未过期 lease 的 superseded/failed 文件。
- active 版本被 retention 清理时不依赖 lease 阻止“任务派生数据删除”，但必须先提交 purge job 和 fence。
- 读到文件缺失归为 `file_missing`；读取 I/O/权限错误归为 `read_failed`；哈希、行数、Schema、分区或路径异常归为 `file_corrupt`。

### 2.8 `task_data_purge_jobs`

统一记录任务派生物理清理。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `job_id` | TEXT | PK | UUID |
| `task_id` | TEXT | NOT NULL, INDEX | 任务 |
| `scope_key` | TEXT | NULL | generation/task scope；任务级删除为空 |
| `job_kind` | TEXT | NOT NULL | `task_data`、`generation`、`staging`、`retention` |
| `status` | TEXT | NOT NULL | `pending/running/succeeded/failed/blocked` |
| `attempt_count` | INTEGER | NOT NULL DEFAULT 0 | 重试次数 |
| `requested_at` | DATETIME | NOT NULL | 提交时间 |
| `started_at` | DATETIME | NULL | 开始时间 |
| `completed_at` | DATETIME | NULL | 完成时间 |
| `next_retry_at` | DATETIME | NULL | 重试时间 |
| `error_code` | TEXT | NULL | 稳定错误码 |
| `request_fingerprint` | TEXT(64) | NOT NULL | 幂等键 |
| `paths` | JSON | NOT NULL DEFAULT '[]' | 待删除规范化相对路径 |

- 物理文件不存在时仍为幂等成功。
- 删除任务时先提交逻辑删除/fence 和 `task_data` job，再返回 `204`；不得先直接 `rmtree`。
- 四类台账不进入 `paths`，任务删除也不执行这四张表的 DELETE。
- `blocked` 只用于存在活跃 lease、发布锁或维护 fence 的临时状态。

### 2.9 既有表调整

- `task_kpi_metric_results_v6` 保留最终结果与证据摘要；发布事务按来源规则替换。
- `task_kpi_scope_items`、`task_kpi_metric_results_v6`、`task_rule_results`、`tasks` 的删除由统一 `delete_task_data()` 级联处理。
- `TaskKpiPoint`、`TaskKpiPointV6` ORM 模型、索引补建、JSONL 回填、JSONL 回退和逐点写入路径全部删除。
- `tasks` 可在终态后被任务派生数据删除流程删除；`inventory_parse_results.task_id` 等台账字段是普通字符串，不建立外键，不依赖任务表存在。

## 3. Parquet 点文件

### 3.1 路径与分区

```text
output/<task_id>/kpi/points/<generation_id>/manifest.json
output/<task_id>/kpi/points/<generation_id>/<metric_file_id>/data_date=YYYY-MM-DD/part-00000.parquet
output/<task_id>/kpi/points/.tmp-<uuid>/
```

- `generation_id`、`metric_file_id` 均由服务端生成；用户可控字符串只进入字段值或稳定 SHA-256 标识，不直接进入路径。
- 默认文件分组键为 `(source_rule_code, measurement_unit_id, metric_resource_id, data_date)`；对象保留在文件行内，避免对象爆炸产生过多小文件。
- `data_date` 使用有效 `measured_at` 转 UTC+8 自然日；非法或空时间行以 `data_date=1970-01-01` 哨兵分区保存，分别使用 `time_status=invalid|empty`，不参与日期窗口、趋势、聚合或当前/昨日证据查询。
- 每个文件可有一个 `part-00000.parquet`；写入过程中使用 `.tmp-<uuid>` 目录，完成 `fsync` 后原子 rename。
- 发布前重新打开文件读取 Parquet metadata，校验 schema、列集合、row group 数、行数、字节数、最小/最大时间和分区。

### 3.2 点级 Schema

一行表示“一个非空 CSV 物理行 × 一个逻辑指标选择结果”。同一指标多个别名列只产生一个逻辑点；按表头顺序取首个有效值，所有别名证据进入 `source_rows`。

```text
task_id: string
network_element_type: string
source_rule_code: string
rule_version: string
measurement_unit_id: string
metric_resource_id: string
object_key: string
period_minutes: int32 nullable
data_date: date32
measured_at: timestamp[us, UTC] nullable
measured_at_raw: string
time_status: string
value: double nullable
value_raw: string
value_status: string
value_is_finite: bool
source_file: string
line_number: int64
column_index: int32
source_rows: list<struct<
  source_file: string,
  line_number: int64,
  column_index: int32,
  column_name: string,
  raw_value: string,
  parsed_value: double nullable,
  value_status: string,
  time_status: string
>>
denominator_evidence: struct<
  source_file: string,
  line_number: int64,
  column_index: int32,
  column_name: string,
  raw_value: string,
  parsed_value: double nullable,
  parse_status: string
> nullable
fingerprint: string
```

状态值：

- `value_status`：`valid`、`empty`、`zero_denominator`、`parse_error`、`non_finite`、`invalid_time`。
- `time_status`：`valid`、`empty`、`invalid`。
- `0.0` 是合法值，不得转成 `NULL`。
- 有效数值但时间非法时：`value_status=invalid_time`、`time_status=invalid`、`measured_at=NULL`，保留原值和来源，并写入 `data_date=1970-01-01` 哨兵分区。
- 数值有效但时间为空时：`value_status=invalid_time`、`time_status=empty`、`measured_at=NULL`，同样写入哨兵分区；非法和空时间均不参与日期窗口、趋势、聚合或当前/昨日证据查询。
- NaN/Inf 由既有 `float()` 接受时：保留 Python 浮点语义对应的原始文本，`value_is_finite=false`，不静默改写。
- `denominator_evidence` 只对派生指标/零分母相关点填充；保存列名、索引、原始值、解析值和状态，不能只保存一个派生结果。

### 3.3 排序、去重和来源

稳定排序键：

```text
data_date,
object_key,
period_minutes NULLS LAST,
measured_at,
source_file,
line_number,
column_index
```

- 写入前不按 `(object_key, period_minutes, measured_at)` 去重；重复事实保留在 Parquet。
- 日聚合层继续使用同一对象/周期/时间的有效值均值语义。
- `latest_point_order` 保存最后有效去重点的稳定顺序键，避免未来文件枚举顺序改变结果。
- 来源文件集合来自所有去重前证据，不能只保留第一个文件。
- fingerprint 使用 canonical JSON + SHA-256，覆盖完整事实、原文、列位置、状态、规则版本和有序 `source_rows`；不包含任务目录、generation 目录、压缩参数或 row group 大小。
- 同一 manifest digest 的逻辑输入重复发布必须复用 active generation。

### 3.4 Manifest

`manifest.json` 至少包含：

```json
{
  "schema_version": 1,
  "generation_id": "...",
  "task_id": "...",
  "network_element_type": "...",
  "source_rule_code": "...",
  "rule_version": "...",
  "created_at": "2026-11-17T00:00:00+00:00",
  "files": [
    {
      "file_id": "...",
      "relative_path": "kpi/points/.../part-00000.parquet",
      "partition": {"measurement_unit_id": "...", "metric_resource_id": "...", "data_date": "2026-11-17"},
      "sha256": "...",
      "byte_count": 123,
      "row_count": 10,
      "row_group_count": 1,
      "min_measured_at": "2026-11-17T00:00:00+00:00",
      "max_measured_at": "2026-11-17T23:55:00+00:00",
      "min_object_key": "...",
      "max_object_key": "..."
    }
  ],
  "point_count": 10,
  "byte_count": 123,
  "min_measured_at": "2026-11-17T00:00:00+00:00",
  "max_measured_at": "2026-11-17T23:55:00+00:00"
}
```

- `files=[]`、`point_count=0` 是合法空 generation。
- `manifest_digest` 覆盖排序后的文件摘要、行数、大小、schema、分区和逻辑元数据，不包含绝对路径。
- SQLite 清单与 manifest 任一不一致即 `file_corrupt`，不得尝试从另一个文件猜测修复。

## 4. 读取与聚合

### 4.1 核心 SQLite 查询

以下查询不得打开 Parquet、不得 glob 任务目录：

- KPI 首屏汇总。
- 指标列表、分页和筛选。
- 需处理分组和团队关注分组。
- 最终判定。
- `latest_measured_at`。
- 日聚合。
- 7 日趋势。
- 跨任务趋势和版本比较。

### 4.2 证据按需读取

1. 读取 active generation 和文件清单。
2. 用 SQLite 索引按任务、规则、测量单元、指标、对象、周期和日期选文件。
3. 获取 read lease。
4. 校验相对路径、symlink、manifest、文件 hash、字节数、行数和分区。
5. 通过 PyArrow 下推对象、周期和测量时间窗口，并做列裁剪。
6. 关闭 reader 后释放/允许 lease 过期。
7. 记录 selected files、selected row groups、scanned rows、required rows。

硬约束：`scanned_rows <= required_rows * 1.10`；不得调用 `to_table()` 读取整文件或整任务，不得按目录 glob。文件不存在、大小/哈希/行数/Schema/分区/路径异常、权限或 I/O 错误分别映射到证据不可用原因。

## 5. 删除与台账不变量

任务派生数据删除顺序：

1. 校验任务已终态且没有重跑/重建。
2. 写入任务级 purge job 和请求 fingerprint。
3. 阻止同任务新的发布、lease、retention 和 purge 并发。
4. 删除 KPI generation、文件清单、日聚合、最终结果、范围快照、规则结果、发现、报告和任务派生 JSON。
5. 删除任务行及 `output/<task_id>/` 现场。
6. 物理文件删除失败保留可重试 job；已不存在文件视为成功。

四类台账：

| 表 | 业务主键 | 保护 |
| --- | --- | --- |
| `inventory_devices` | `device_id` | 不删除、不依赖任务 FK |
| `inventory_observations` | `observation_id` | 不删除、字符串 `task_id` 保留 |
| `inventory_parse_results` | `task_id` | 不删除、字符串 `task_id` 保留 |
| `inventory_change_audits` | `audit_id` | 不删除、字符串 `task_id` 保留 |

迁移前后必须对每张表计算：

- 行数。
- 业务主键集合的 canonical 排序摘要。
- 全表规范化内容的 canonical JSON SHA-256（忽略 SQLite `rowid`，按业务主键稳定排序；时间统一 UTC ISO）。

任一行数、主键集合或内容摘要不一致，迁移停在当前状态并禁止继续 `VACUUM` 或标记 completed。

## 6. 并发和失败可见性

- 发布、删除、retention、迁移均使用跨进程文件锁 + 持久化 fence；SQLite 短事务只负责状态 CAS，不跨文件 I/O 持有长事务。
- 发布失败：删除/标记 staging，active、最终结果、日聚合、`latest_measured_at` 保持旧值。
- 校验失败：generation 进入 `failed`，不得进入证据查询。
- lease 活跃：旧 superseded 文件不删除；lease 过期后由 purge job 重试。
- 进程崩溃后，stale `building`/`validated` generation 没有对应 lease，下一次发布或启动清理器进入 purge job，不自动当作 active。
- 数据库空间回收期间禁止任务写入、发布、lease、retention 和 purge；不满足收敛条件时迁移失败并保留 fence，不得强制继续。
