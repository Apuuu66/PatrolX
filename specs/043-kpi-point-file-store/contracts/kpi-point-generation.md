# 契约：KPI 点 generation

**适用范围**：任务级 KPI Parquet generation 的写入、校验、发布、读取、清理和维护迁移。
**数据模型**：[../data-model.md](../data-model.md)
**规格**：[../spec.md](../spec.md)

## 1. 定位与不变量

- 原始 KPI 点只持久化到 `output/<task_id>/kpi/points/<generation_id>/` 下的 Parquet 文件。
- 一个 generation 是 `(task_id, network_element_type, source_rule_code)` 的完整不可变发布单元。
- SQLite 只保存 generation、文件清单、日聚合、最终结果、最新时间和生命周期元数据。
- 同一 scope 最多一个 `active` generation。
- 发布失败时旧 active、最终结果、日聚合、`latest_measured_at` 保持可读。
- 单规则重跑只替换该来源规则的 generation。
- 零点必须生成 active 空 generation（`files=[]`）；不得把“没有 generation”当作零点。
- 旧 `task_kpi_points`、`task_kpi_points_v6` 不迁移、不备份、不双写；旧 JSONL 不读写、不回填、不用于回退。
- 数据文件不得通过 glob 枚举；读取只使用 SQLite 文件索引和 manifest 中的规范化相对路径。

## 2. 磁盘布局

```text
output/<task_id>/kpi/points/<generation_id>/manifest.json
output/<task_id>/kpi/points/<generation_id>/<metric_file_id>/data_date=YYYY-MM-DD/part-00000.parquet
output/<task_id>/kpi/points/.tmp-<uuid>/
```

- `<generation_id>`、`<metric_file_id>` 由服务端生成，不使用未经处理的用户输入。
- 分区按 `(measurement_unit_id, metric_resource_id, data_date)`；来源规则和网元类型由 generation 目录隔离。
- 每个文件暂时只有一个 `part-00000.parquet`；不得把整任务数据写成单个超大文件。
- 临时目录使用 `.tmp-<uuid>`；完成写入、关闭、`fsync`、哈希和 metadata 校验后再原子 rename 为最终 generation 目录。
- 最终 generation 目录不可就地修改。任何重跑都必须创建新 generation/staging。

## 3. Generation 状态

```text
building -> validated -> active -> superseded -> cleaned
building / validated -> failed
active -> cleaned                 # 任务级删除
superseded -> cleaned
failed -> cleaned
```

- `building`：staging 正在写入，任何读取路径都看不到。
- `validated`：文件、清单、哈希、行数、时间范围均已校验，但尚未被 active CAS 选中。
- `active`：当前 scope 的唯一权威版本；允许零文件/零点。
- `superseded`：已被新版本替换，等待 lease 消失后清理。
- `failed`：发布失败，不得读取，进入 purge job。
- `cleaned`：文件已清除，仅保留必要元数据或直接删除记录。

`building` 或 `validated` generation 如果属于崩溃进程，启动/清理器通过锁 TTL 和 owner token 判断 stale，并进入 purge job；不得自动将其当作 active。

## 4. Manifest 契约

`manifest.json` 的固定字段见 [data-model.md §3.4](../data-model.md)。必须满足：

- `schema_version=1` 固定。
- `files` 按 `relative_path` 稳定排序。
- 每个文件的 `file_id`、`relative_path`、分区、`sha256`、`byte_count`、`row_count`、`row_group_count`、最小/最大 `measured_at`、对象下界/上界均与 SQLite 清单一致。
- 顶层 `point_count`、`byte_count`、时间和对象范围由文件清单确定。
- 空 generation 使用 `files=[]`、`point_count=0`、`byte_count=0`，仍生成合法 manifest。
- `manifest_digest` 是 canonical JSON + SHA-256，不包含 generation 目录、绝对路径、压缩参数或文件系统 mtime。
- manifest 解析失败、摘要不一致或字段缺失均为 `file_corrupt`，不得猜测修复。

## 5. Parquet 行契约

详细 Schema 见 [data-model.md §3.2](../data-model.md)。固定规则：

- 一行 = 一个非空 CSV 物理行 × 一个逻辑指标选择结果。
- 同一指标多个别名只产生一行；按表头顺序取首个有效值，所有别名证据进入有序 `source_rows`。
- `0.0` 是合法值；空值、零分母不适用、解析失败、非有限值、非法时间必须处于不同状态。
- 有效数值但时间非法时保留行，`measured_at=NULL`、`time_status=invalid`、`value_status=invalid_time`，写入 `data_date=1970-01-01` 哨兵分区且不参与日聚合；有效数值但时间为空时使用 `time_status=empty`、`value_status=invalid_time`，并进入同一哨兵分区。
- 写入前不按业务时间去重；去重在日聚合层按 `(object_key, period_minutes, measured_at)` 取有效值均值。
- 稳定排序键为：
  ```text
  data_date, object_key, period_minutes NULLS LAST, measured_at,
  source_file, line_number, column_index
  ```
- fingerprint 覆盖完整事实和来源证据，不包含目录、压缩和文件系统元数据。
- Parquet 使用 zstd、固定 Schema、约 32,768 行/row group；禁止 `to_table()` 整文件物化。

## 6. 发布流程

```text
获取 scope 发布锁
  -> 创建 building generation 和 staging 目录
  -> 流式写 Parquet、manifest、逐文件摘要
  -> 关闭文件、fsync、原子 rename
  -> 重新读取文件并校验 schema/hash/rows/time/partition
  -> generation = validated
  -> SQLite 短事务 CAS：
       旧 active -> superseded
       新 generation -> active
       替换该来源规则的最终结果和日聚合
       更新 latest_measured_at
       创建旧版本/staging purge job
  -> 提交
  -> 写 completed task.json
  -> 才允许 retention
```

强制规则：

- 发布锁必须包含 owner token、获取时间、heartbeat 和 TTL；未过期锁不可抢。
- 发布事务外完成所有文件 I/O 和哈希；SQLite 事务必须短。
- active CAS 必须复核旧 generation；发现并发切换则整体失败，不得覆盖其他发布者版本。
- 相同 `manifest_digest` 且校验通过的 active generation 直接复用，不增加 generation、文件或可见结果。
- 最终结果、日聚合、`latest_measured_at` 必须与新 active generation 同事务提交。
- 发布失败时清理 staging，旧 active/结果保持完整；不得把 `building` 数据暴露给证据或核心查询。
- 任务 `completed` 状态只能在 KPI 发布成功后写入；发布失败不得触发 retention。
- 发布日志包含 `task_id`、`source_rule_code`、`generation_id`、文件数、点数、字节数和失败原因，不记录原始值。

## 7. 并发与读租约

- 读取者先在一个短事务中查 active generation 和文件索引，并插入 read lease，然后才打开 Parquet。
- lease 记录 `lease_id`、`generation_id`、`owner_token`、`heartbeat_at`、`expires_at`。
- 长读必须定期 heartbeat；过期 lease 由清理器视为可回收。
- 清理器只删除 superseded/failed/staging 且无未过期 lease 的文件；active 文件的删除必须走任务派生数据删除或 retention job。
- 版本切换不中断正在读取的旧 generation。
- 发布锁、lease、retention 或 purge job 活跃时，维护 fence 必须 fail closed，不得执行删表或 `VACUUM`。

## 8. 读取安全与故障分类

读取顺序固定：

1. 从 SQLite 选择 active generation 和文件索引，禁止 glob。
2. 校验 `relative_path` 是任务根下规范化相对路径，拒绝绝对路径、`..`、NUL 和 symlink 逃逸。
3. 校验 manifest digest、文件 SHA-256、字节数、行数、Schema、分区和时间范围。
4. 用 PyArrow 选择目标行组/列并下推对象、周期、时间窗口。
5. 记录 `selected_files`、`selected_row_groups`、`scanned_rows`、`required_rows`；断言 `scanned_rows <= required_rows * 1.10`。
6. active 空 generation 返回 `200` 空数组且 `evidence_available=true`；已有快照但无 active generation 或文件已清理返回 `file_missing`；尚无 v6 快照时先返回 `409 task_result_requires_rebuild`。

证据 API 分类：

| 故障 | reason | retryable |
| --- | --- | --- |
| 已有 v6 快照但 active generation 不存在 | `file_missing` | false |
| manifest/文件/目录不存在或已 purge | `file_missing` | false |
| 路径/symlink/hash/字节数/行数/Schema/分区/时间范围异常 | `file_corrupt` | false |
| 权限、I/O、超时 | `read_failed` | true |

技术分析遇到任何上述故障保持 `200`，返回 `point_data_available=false` 和同一原因；核心 SQLite 查询不受影响。

## 9. 清理、retention 与任务删除

- 所有物理删除都创建 `task_data_purge_jobs`，先提交 job/逻辑 fence，再执行删除。
- `delete_task_data()` 级联删除 generation、文件清单、日聚合、最终 KPI 结果、范围快照、规则结果、发现、任务行和 `output/<task_id>/`。
- 文件已不存在时 purge 仍为幂等成功；删除失败保留可重试 job。
- retention 不得直接 `rmtree`，必须经过 fence、lease 和 purge job。
- superseded/failed 文件的清理不得越过未过期 lease。
- active generation 文件被 retention 清理时保留 generation 和文件清单，设置 `files_purged_at`/`purged_at`；核心结果继续可读，证据变为 `file_missing`。
- 四类台账不进入 purge job，也不在任何 KPI 删除、retention 或迁移 SQL 中删除。

## 10. 破坏性迁移

- `init_db()` 必须先读取持久化 `schema_migrations` 状态，再判断 schema signature 快路径；未完成迁移不得被跳过。
- 迁移状态固定为 `requested -> inventory_verified_before -> dropped -> checkpointed -> vacuumed -> inventory_verified_after -> completed`。
- 执行期间使用跨进程文件锁和持久化 fence，阻止任务写入、发布、lease、retention 和 purge。
- 等待发布锁与 lease 收敛；无法收敛时停在当前状态并返回可诊断错误，不得强行删表。
- 在事务中删除 `task_kpi_points`、`task_kpi_points_v6` 及专属索引。
- `PRAGMA wal_checkpoint(TRUNCATE)` 必须 `busy=0`；否则失败。
- 在事务外执行 `VACUUM`，随后再次 checkpoint 并复核台账、表结构和文件缩小。
- 四类台账前后行数、业务主键集合和 canonical 内容摘要必须完全一致。
- `completed` 后第二次启动只做轻量校验，不重复 `VACUUM`，且旧点表仍不得出现。

## 11. 验证清单

1. 191 万点代表性任务后核心库逐点行数为 0，旧点表和索引不存在。
2. 连续重跑 10 次同一规则只有一个 active generation；无孤儿文件。
3. 相同输入 manifest digest 复用 active，不新增文件。
4. 发布写入、校验、CAS 三个阶段分别注入失败，旧 active 仍可读。
5. 删除 Parquet 后核心 KPI 接口成功，证据 424/file_missing，技术分析 200 降级。
6. 截断/哈希/行数/路径故障返回 file_corrupt；模拟 I/O 返回 read_failed。
7. 零点生成 active manifest，证据返回 200 空数组且 `evidence_available=true`。
8. read lease 阻止 superseded 旧文件删除；lease 过期后 purge 成功。
9. 任务删除级联清理全部 KPI 派生数据，四类台账行数、业务主键和摘要不变。
10. 连续两次启动后 schema、活动 generation 和台账不发生非预期变化。
11. 无 v6 快照返回 409；已有快照但无 active generation 返回 424/file_missing。
12. 非法和空时间写入 `1970-01-01` 哨兵分区，状态分别为 `invalid|empty`，均不进入日窗口/聚合。
