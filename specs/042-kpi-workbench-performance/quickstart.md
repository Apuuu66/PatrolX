# 快速验证：KPI 工作台大数据量读取性能

**功能**：[spec.md](spec.md) | **计划**：[plan.md](plan.md) | **数据模型**：[data-model.md](data-model.md)

**日期**：2026-11-17

## 前置条件

- 在实现 worktree 根目录执行。
- 已运行 `python build.py install`。
- 自动化测试只使用临时合成 SQLite。
- 真实库规模复测只能使用 SQLite `.backup` 生成的隔离副本。

## 1. 目标测试

先运行本次新增的自动化测试：

```bash
.venv/bin/python -m pytest tests/test_kpi_workbench_performance.py -q
```

预期：

- 非汇总读取默认不加载 `latest_measured_at`。
- 指标列表请求的捕获 SQL 不包含 `task_kpi_points_v6`。
- 汇总最新时间跨任务、跨网元类型隔离；零数据返回 `None`。
- 新库存在专用复合索引。
- 旧库重新初始化后补建索引。
- 重复初始化不报错且索引不重复。
- `EXPLAIN QUERY PLAN` 引用专用索引，不出现 `USE TEMP B-TREE FOR ORDER BY`。

## 2. 既有工作台回归

```bash
.venv/bin/python -m pytest tests/test_kpi_workbench_v6.py -q
```

预期所有既有汇总、指标、关注、证据、技术分析响应保持不变。

## 3. 项目质量门禁

```bash
.venv/bin/python build.py lint
.venv/bin/python build.py test
.venv/bin/python build.py contract
.venv/bin/python build.py verify
```

预期全部退出码为 0。API 未变更，OpenAPI 生成或校验不应出现差异。

## 4. 索引结构检查

使用临时合成库完成初始化后检查索引：

```bash
sqlite3 /tmp/patrolx-test-performance.db \
  "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='task_kpi_points_v6' ORDER BY name;"
```

预期包含：

```text
ix_task_kpi_points_v6_task_net_measured_at
CREATE INDEX ix_task_kpi_points_v6_task_net_measured_at
ON task_kpi_points_v6 (task_id, network_element_type, measured_at)
```

检查列序：

```bash
sqlite3 /tmp/patrolx-test-performance.db \
  "PRAGMA index_info('ix_task_kpi_points_v6_task_net_measured_at');"
```

预期依次出现 `task_id`、`network_element_type`、`measured_at`。

## 5. 隔离真实库副本复测

> 只读保护：以下命令不得直接对 `data/patrolx.db` 建索引、写入或执行迁移。运行前后核对原文件 SHA-256。

先停止 PatrolX 服务并确认没有进程持有数据库：

```bash
lsof data/patrolx.db data/patrolx.db-wal || true
```

记录原库与 WAL 哈希：

```bash
SOURCE_DB="$PWD/data/patrolx.db"
shasum -a 256 "$SOURCE_DB" "$SOURCE_DB-wal" 2>/dev/null || true
```

使用只读 URI 创建临时副本；禁止直接执行 `sqlite3 data/patrolx.db`：

```bash
BACKUP_DIR=$(mktemp -d /tmp/patrolx-kpi-perf.XXXXXX)
sqlite3 "file:${SOURCE_DB}?mode=ro" ".backup '$BACKUP_DIR/patrolx.db'"
sqlite3 "$BACKUP_DIR/patrolx.db" "PRAGMA quick_check;"
```

确认副本在迁移前缺少新索引：

```bash
sqlite3 "$BACKUP_DIR/patrolx.db" \
  "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name='ix_task_kpi_points_v6_task_net_measured_at';"
```

预期首次为 `0`，若原库已升级则为 `1`。

在副本上建索引并计时：

```bash
time sqlite3 "$BACKUP_DIR/patrolx.db" \
  "CREATE INDEX IF NOT EXISTS ix_task_kpi_points_v6_task_net_measured_at ON task_kpi_points_v6(task_id, network_element_type, measured_at);"
```

确认查询计划：

```bash
sqlite3 "$BACKUP_DIR/patrolx.db" \
  "EXPLAIN QUERY PLAN SELECT measured_at FROM task_kpi_points_v6 WHERE task_id='<task_id>' AND network_element_type='<network_element_type>' ORDER BY measured_at DESC LIMIT 1;"
```

预期计划引用 `ix_task_kpi_points_v6_task_net_measured_at`，且不出现 `USE TEMP B-TREE FOR ORDER BY`。

核对结果与原逻辑等价（把 `<task_id>` 替换为现场任务）：

```bash
sqlite3 "$BACKUP_DIR/patrolx.db" \
  "SELECT measured_at FROM task_kpi_points_v6 WHERE task_id='<task_id>' AND network_element_type='<network_element_type>' ORDER BY measured_at DESC LIMIT 1;"

sqlite3 "$BACKUP_DIR/patrolx.db" \
  "SELECT MAX(measured_at) FROM task_kpi_points_v6 WHERE task_id='<task_id>' AND network_element_type='<network_element_type>';"
```

预期两个输出相同；没有数据时两者均为空。

清理临时副本：

```bash
rm -rf "$BACKUP_DIR"
```

运行后再次执行同一 `shasum` 命令核对原库与 WAL 哈希，必须与运行前完全一致。
`patrolx.db-shm` 是 SQLite 运行时锁页；只读连接可能更新它，因此不纳入业务数据哈希，
但不得手工删除、移动原始 DB 或 WAL。

## 6. 用户路径验收

使用隔离副本或合成大任务启动服务后：

1. 打开 KPI 结果工作台，确认汇总中的 `latest_measured_at` 正确。
2. 切换到“全部指标”，确认列表响应与优化前字段和值一致。
3. 打开“管理团队关注”，确认无需等待与关注配置无关的最新时间扫描。
4. 加入或移出一条团队关注，保存后刷新，确认 count 和列表正确。
5. 打开任一指标证据，确认证据和趋势保持原值。

如本地启动：

```bash
.venv/bin/python build.py run
```

验收完成后停止服务。

## 7. 真实数据与 Git 检查

运行后必须执行：

```bash
git status --short
git diff --cached --name-status
git diff --name-only
```

确认没有以下路径进入工作区暂存区：

- `data/`
- `output/`
- `uploads/`
- `local_run/`
- SQLite 数据库或 WAL
- 运行日志、报告、截图或真实包副本

只允许提交本次规格、代码、测试和文档文件。

## 通过标准

- 自动化测试全部通过。
- lint、test、contract、verify 全部通过。
- 查询计划使用专用索引且无临时排序。
- 最新时间与 `MAX(measured_at)` 结果相同。
- 指标列表 SQL 不读取 KPI 点表。
- 旧库自动迁移且幂等。
- 原数据库、原包和 WAL 哈希未变化。
- 暂存区无真实数据或其派生内容。
