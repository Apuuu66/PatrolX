# 快速验证：KPI 原始点文件化存储

**日期**：2026-11-17
**前置**：Python 3.11+、Node.js、已安装项目依赖。
**安全边界**：以下所有步骤只使用 `tests/fixtures` 生成的合成数据、`tmp_path` 或隔离临时目录。不得把 `uploads/`、`output/`、真实数据库、日志、报告、截图或真实包内容加入 Git。

## 1. 安装与基础验证

```bash
python3 build.py install
.venv/bin/python build.py lint
.venv/bin/python build.py test
```

涉及契约或前端生成客户端时：

```bash
.venv/bin/python build.py contract
.venv/bin/python build.py gen-web-api
.venv/bin/python build.py web-build
```

## 2. 生成合成样例

```bash
.venv/bin/python - <<'PY'
from pathlib import Path
from tests.fixtures.make_real_package import build_real_package

root = Path("/tmp/patrolx-043-fixture")
root.mkdir(parents=True, exist_ok=True)
package = build_real_package(root)
print(package)
PY
```

如需运行代表性大任务，生成器应提供固定时间戳、可重复执行的合成输入，至少覆盖：

- 零 KPI 点、单点、多点、多指标、多对象和多测量单元。
- 同对象/周期/时间重复点、多来源文件和多别名列。
- `0.0`、空值、零分母不适用、非法时间、非有限值和 Unicode 对象键。
- UTC+8 日界。

样例追加到 `tests/fixtures/make_real_package.py` 时，既有样例只增不减；生成结果必须保持固定时间戳和幂等。

## 3. 在隔离目录执行任务

建议使用独立临时目录，避免碰到现场数据：

```bash
export PATROLX_SQLITE_PATH=/tmp/patrolx-043-runtime/patrolx.db
export PATROLX_UPLOADS_DIR=/tmp/patrolx-043-runtime/uploads
export PATROLX_OUTPUT_DIR=/tmp/patrolx-043-runtime/output
export PATROLX_LOCAL_RUN_DIR=/tmp/patrolx-043-runtime/local_run
mkdir -p "$PATROLX_UPLOADS_DIR" "$PATROLX_OUTPUT_DIR" "$PATROLX_LOCAL_RUN_DIR"
```

执行完整流程或目标规则：

```bash
.venv/bin/python build.py verify
.venv/bin/python build.py verify-one --rule kpi.measurement_units
```

验收任务成功并记录任务号：

```bash
find /tmp/patrolx-043-runtime/output -maxdepth 1 -mindepth 1 -type d -print
```

## 4. 验证 Parquet 是唯一点来源

查询 SQLite，确认旧表不存在、核心库没有逐点记录：

```bash
sqlite3 /tmp/patrolx-043-runtime/patrolx.db <<'SQL'
SELECT name
FROM sqlite_master
WHERE type = 'table'
  AND name IN ('task_kpi_points', 'task_kpi_points_v6');
SELECT COUNT(*) AS point_tables FROM sqlite_master
WHERE type = 'table' AND name IN ('task_kpi_points', 'task_kpi_points_v6');
SELECT status, COUNT(*) FROM task_kpi_point_generations GROUP BY status;
SELECT COUNT(*) AS point_file_rows FROM task_kpi_point_files;
SQL
```

确认输出目录中有 Parquet 和 manifest：

```bash
find /tmp/patrolx-043-runtime/output -path '*/kpi/points/*/manifest.json' -print
find /tmp/patrolx-043-runtime/output -path '*/kpi/points/*/*/data_date=*/part-00000.parquet' -print
```

对每个活动 generation：

- `files=[]` 且 `point_count=0` 是合法零点任务。
- SQLite `task_kpi_point_files` 行数应与 manifest 文件数一致。
- 每个 Parquet 的 SHA-256、字节数、行数、Schema、时间范围和分区应与 manifest/SQLite 清单一致。
- 核心库中不应出现逐点记录；JSONL 不再作为长期点副本被读取或回填。

## 5. 验证核心查询与证据读取

使用现有 API 或前端 KPI 工作台打开一个任务：

1. 查看 KPI 首屏、指标列表、需处理分组和团队关注。
2. 打开单指标证据抽屉。
3. 检查当前/昨日、来源文件、7 日趋势和技术分析。

可通过 OpenAPI 生成客户端验证以下接口：

- `GET /api/v6/kpi/tasks/{task_id}/metrics`：核心列表只读 SQLite。
- `GET /api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/evidence`：只读取目标指标 Parquet。
- `GET /api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/technical-analysis`：SQLite 历史 + 降级状态。

证据正常时：

- HTTP `200`。
- `sources`、当前值和来源可追溯到合成 CSV 行。
- 空 generation 返回 `200` 空数组，不是 `424`。
- 技术分析 `point_data_available=true`。

## 6. 验证文件缺失降级

在隔离目录中只删除目标指标的一个 Parquet（不要对真实现场执行）：

```bash
TASK_ID=<隔离任务号>
MEASUREMENT_UNIT_ID=<测量单元 ID>
METRIC_RESOURCE_ID=<指标 ID>
RELATIVE_PATH=$(sqlite3 /tmp/patrolx-043-runtime/patrolx.db <<SQL
SELECT f.relative_path
FROM task_kpi_point_files AS f
JOIN task_kpi_point_generations AS g ON g.generation_id = f.generation_id
WHERE g.task_id = '$TASK_ID'
  AND g.status = 'active'
  AND f.measurement_unit_id = '$MEASUREMENT_UNIT_ID'
  AND f.metric_resource_id = '$METRIC_RESOURCE_ID'
ORDER BY f.data_date
LIMIT 1;
SQL
)
rm -- "/tmp/patrolx-043-runtime/output/$TASK_ID/$RELATIVE_PATH"
```

随后验证：

- KPI 首屏、指标列表、需处理分组、团队关注、最终判定、最新时间和 7 日趋势仍为 `200`。
- 证据接口返回 `424`：

```json
{
  "code": "kpi_evidence_unavailable",
  "message": "指标证据当前不可用",
  "detail": {
    "reason": "file_missing",
    "retryable": false,
    "recovery_hint": "请重新上传数据包或重建该任务以生成 KPI 明细",
    "task_id": "<task_id>",
    "measurement_unit_id": "<measurement_unit_id>",
    "metric_resource_id": "<metric_resource_id>"
  }
}
```

- 技术分析仍为 `200`，`point_data_available=false`，`point_data_unavailable_reason=file_missing`，SQLite 历史聚合保留。
- 前端不显示无意义的重试按钮；若模拟 `read_failed`，重试按钮仍保留。

## 7. 验证损坏分类

在隔离临时目录复制一份 Parquet，分别做以下操作，每次重新建立测试任务或修复 fixture：

```bash
# 截断文件
truncate -s 10 "/tmp/patrolx-043-runtime/output/$TASK_ID/kpi/points/.../part-00000.parquet"

# 修改字节但保留文件名
printf 'x' >> "/tmp/patrolx-043-runtime/output/$TASK_ID/kpi/points/.../part-00000.parquet"
```

预期证据接口均为 `424`、`detail.reason=file_corrupt`、`retryable=false`。路径穿越、symlink 逃逸、Schema 不符、行数不符、字节数不符和分区不符也必须归为 `file_corrupt`。模拟无权限或 I/O 错误时预期 `read_failed`、`retryable=true`。

## 8. 验证幂等与重跑

对同一合成任务连续执行目标规则 10 次：

```bash
for i in {1..10}; do
  .venv/bin/python build.py verify-one --rule kpi.measurement_units
done
```

检查：

```bash
sqlite3 /tmp/patrolx-043-runtime/patrolx.db <<'SQL'
SELECT task_id, network_element_type, source_rule_code, COUNT(*) AS active_count
FROM task_kpi_point_generations
WHERE status = 'active'
GROUP BY task_id, network_element_type, source_rule_code
HAVING COUNT(*) != 1;
SELECT status, COUNT(*) FROM task_kpi_point_generations GROUP BY status;
SELECT COUNT(*) FROM task_kpi_point_files WHERE purged_at IS NULL;
SQL
```

预期：

- 每个 scope 恰好 1 个 active generation。
- 相同 `manifest_digest` 不累积新 generation。
- 用户可见结果与首次一致。
- 清理点后无孤儿文件。

## 9. 验证任务派生数据删除

只使用隔离任务执行显式删除：

1. 记录四类台账的行数、业务主键集合和 canonical 内容摘要。
2. 删除任务派生数据。
3. 检查 KPI generation、文件清单、日聚合、最终结果、范围快照、规则结果、任务行和 `output/<task_id>/` 已清理。
4. 检查 `inventory_devices`、`inventory_observations`、`inventory_parse_results`、`inventory_change_audits` 的行数、业务主键集合和内容摘要完全不变。
5. 检查台账中的字符串 `task_id` 仍存在，且没有指向 `tasks(task_id)` 的外键。

SQL 辅助：

```bash
sqlite3 /tmp/patrolx-043-runtime/patrolx.db <<'SQL'
SELECT COUNT(*), GROUP_CONCAT(device_id, ',') FROM inventory_devices ORDER BY device_id;
SELECT COUNT(*), GROUP_CONCAT(observation_id, ',') FROM inventory_observations ORDER BY observation_id;
SELECT COUNT(*), GROUP_CONCAT(task_id, ',') FROM inventory_parse_results ORDER BY task_id;
SELECT COUNT(*), GROUP_CONCAT(audit_id, ',') FROM inventory_change_audits ORDER BY audit_id;
SQL
```

实际验收应以测试中的 canonical 摘要是准；`GROUP_CONCAT` 仅用于人工快速比对。

## 10. 验证破坏性迁移与空间回收

迁移测试必须使用隔离的合成数据库，不得复制真实数据库：

```bash
.venv/bin/python -m pytest tests/test_kpi_v6_migration.py -q
```

人工检查：

```bash
sqlite3 /tmp/patrolx-043-runtime/patrolx.db <<'SQL'
SELECT migration_id, state, attempt_count FROM schema_migrations
WHERE migration_id = '043_kpi_point_file_store_v1';
SELECT name FROM sqlite_master
WHERE type IN ('table', 'index') AND (
  name IN ('task_kpi_points', 'task_kpi_points_v6')
  OR name LIKE 'ix_task_kpi_points%'
);
PRAGMA freelist_count;
PRAGMA integrity_check;
SQL
```

通过标准：

- 四类台账迁移前后行数、业务主键集合和内容摘要一致。
- 旧点表和专属索引不存在。
- `schema_migrations.state=completed`。
- `freelist_count` 有回收，数据库文件明显缩小。
- 第二次启动不重复 `VACUUM`，schema、active generation 和台账不变化。
- `wal_checkpoint(TRUNCATE)` 返回 `busy=0`；存在活动连接时迁移失败且不继续。

## 11. 性能验证

默认测试不启用大基准。需要时：

```bash
PATROLX_RUN_PERF=1 .venv/bin/python -m pytest tests/test_kpi_point_store_perf.py -q
```

基准：

```text
75 指标 × 51 对象 × 500 个 5 分钟点 ≈ 191 万点
```

必须验证：

- 核心库无逐点行；旧表不存在。
- KPI 首屏、指标翻页和关注分组 < 2 秒。
- 单指标证据 < 3 秒。
- 目标证据 `scanned_rows <= required_rows * 1.10`；不随其他指标规模增长。
- 技术分析 SQL 数量固定，不随候选任务数产生 N+1。
- 代表性升级库体积下降至少 70%，`freelist_count` 回收。

## 12. 完整门禁

```bash
.venv/bin/python build.py lock
.venv/bin/python build.py contract
.venv/bin/python build.py gen-web-api
.venv/bin/python build.py lint
.venv/bin/python build.py test
.venv/bin/python build.py verify
.venv/bin/python build.py verify-one --rule kpi.measurement_units
.venv/bin/python build.py web-build
.venv/bin/python build.py e2e
PATROLX_RUN_PERF=1 .venv/bin/python -m pytest tests/test_kpi_point_store_perf.py -q
```

提交前必须检查：

```bash
git status --short
git diff --cached --name-status
```

只暂存本次会话明确修改或创建的源代码、测试、契约和合成 fixture；禁止 `git add -A`，禁止提交真实数据、数据库、日志、报告或输出目录。
