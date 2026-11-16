# 数据模型：KPI 工作台大数据量读取性能

**功能**：[spec.md](spec.md) | **计划**：[plan.md](plan.md)

**日期**：2026-11-17

## 范围

本功能不新增表、列、枚举或公共 Schema，只调整内部读取契约并增加一个 SQLite 索引。

## 实体 1：TaskKpiPointV6

**表名**：`task_kpi_points_v6`

**职责**：保存单个任务、网元类型、测量单元和指标资源的历史 KPI 点。

### 与本次性能路径相关的字段

| 字段 | 类型/约束 | 本次语义 |
| --- | --- | --- |
| `task_id` | `String(64)`，非空，已有单列索引 | 任务等值过滤，必须始终存在 |
| `network_element_type` | `String(32)`，非空，已有单列索引 | 网元类型等值过滤；正常汇总路径必须固定 |
| `measured_at` | `DateTime(timezone=True)`，非空，已有单列索引 | 最新值排序键，UTC 存储 |
| `measurement_unit_id` | `String(128)`，非空 | 本次不参与最新时间索引 |
| `metric_resource_id` | `String(128)`，非空 | 本次不参与最新时间索引 |
| `id` | 自增主键 | 不用于推断时间顺序 |

### 新索引

```sql
CREATE INDEX IF NOT EXISTS ix_task_kpi_points_v6_task_net_measured_at
ON task_kpi_points_v6(task_id, network_element_type, measured_at);
```

**索引规则**：

- 列顺序固定为 `task_id`、`network_element_type`、`measured_at`。
- 所有列保持升序索引定义；SQLite 可反向扫描满足 `measured_at DESC`。
- 索引名全局唯一，模型声明与迁移声明必须完全相同。
- 不替换既有 `ix_task_kpi_points_v6_scope_time`。
- 索引不包含其他字段，不改变唯一性约束。
- 对既有表执行 `CREATE INDEX IF NOT EXISTS` 只增加访问结构，不重写业务行。

### 查询约束

最新测量时间必须使用类似以下语义读取：

```sql
SELECT measured_at
FROM task_kpi_points_v6
WHERE task_id = :task_id
  AND network_element_type = :network_element_type
ORDER BY measured_at DESC
LIMIT 1;
```

如果任务冻结快照的 `network_element_type` 为 `NULL`，只保留 `task_id` 等值条件，保持原任务范围语义。

**返回规则**：

- 至少一个匹配点：返回最大 `measured_at`，内部为 UTC `datetime`，对外为既有 UTC ISO 字符串。
- 无匹配点：返回 `None`，对外为 `null`。
- 不得使用 `id DESC` 代替 `measured_at DESC`。
- 不得混入其他 `task_id` 或 `network_element_type` 的数据。

## 实体 2：KpiWorkbenchSourceData

**位置**：`app/services/task_db.py`

**职责**：服务层一次性加载工作台读取所需的冻结范围、关注配置和最终判定。

### 字段加载策略

| 字段 | 普通读取 | 汇总读取 | 说明 |
| --- | --- | --- | --- |
| `task_id` | 加载 | 加载 | 身份字段 |
| `network_element_type` | 加载 | 加载 | 范围字段 |
| `snapshot_present` | 加载 | 加载 | 重建判断 |
| `team_focus_revision` | 加载 | 加载 | 汇总/关注上下文 |
| `data_date` | 加载 | 加载 | 趋势与证据上下文 |
| `frozen_at` | 加载 | 加载 | 快照元数据 |
| `snapshot_payload` | 加载 | 加载 | 冻结范围 |
| `scope_items` | 加载 | 加载 | 指标范围 |
| `focus_items` | 加载 | 加载 | 团队关注 |
| `metric_results` | 加载 | 加载 | 最终判定 |
| `latest_measured_at` | `None`，不查询 | 查询并加载 | 仅任务汇总消费 |
| `business_rule_count` | 加载 | 加载 | 汇总提示 |

### 内部读取契约

```python
get_kpi_workbench_source_data(
    task_id: str,
    *,
    include_latest_measured_at: bool = False,
) -> KpiWorkbenchSourceData | None
```

**验证规则**：

- `include_latest_measured_at=False` 时不得查询 `task_kpi_points_v6` 的最新时间，字段必须为 `None`。
- `include_latest_measured_at=True` 时必须在任务和网元类型范围内执行一次最新时间查询。
- 任务不存在时返回 `None`，不触发最新时间查询。
- 任务存在但无 KPI 快照时返回 `snapshot_present=False`，`latest_measured_at=None`。
- 参数只控制读取意图，不进入公共 API 或持久化状态。

### 调用矩阵

| 调用路径 | `include_latest_measured_at` | 原因 |
| --- | --- | --- |
| `get_kpi_task_summary()` | `True` | 响应包含 `latest_measured_at` |
| `list_kpi_task_metrics()` | `False` | 响应不包含该字段 |
| `get_kpi_metric_evidence()` | `False` | 使用单指标点，不需要任务全局最新时间 |
| `get_kpi_metric_technical_analysis()` | `False` | 使用历史范围和结果，不需要全局最新时间 |
| `_completed_metric_history()` 候选读取 | `False` | 每个候选指标另有自己的点查询 |
| 直接内部读取未显式传参 | `False` | 默认防止未来回退 |

## 实体 3：任务汇总投影

**位置**：`app/services/kpi_workbench.py`

**职责**：向工作台首屏返回全局汇总。

**本次约束**：

- `latest_measured_at` 仍是唯一公开消费该读取意图的字段。
- `KpiTaskSummaryV6`、Pydantic Schema 和 OpenAPI 不发生变化。
- 时间为空时继续返回 `null`；有值时继续使用现有 `_iso_utc()` 序列化。
- 汇总计数、分组顺序、关注数量、规则提示和 notice 不受优化影响。

## 迁移状态

本功能不增加迁移版本表。迁移完成状态由同名索引是否存在表示。

**状态转换**：

1. `absent`：数据库缺少专用索引。
2. 应用启动执行 `CREATE INDEX IF NOT EXISTS`。
3. `present`：索引存在且列序正确。
4. 后续启动再次执行相同 DDL，数据库保持 `present` 且不产生重复对象。
5. DDL 失败：启动失败并清除初始化缓存；数据库仍为 `absent` 或由 SQLite 回滚，可重试。

**不可变条件**：

- 迁移不得 `UPDATE`、`DELETE`、`INSERT` 或重写 `task_kpi_points_v6` 业务行。
- 迁移不得改变 `point_fingerprint` 唯一约束。
- 迁移不得修改真实上传包、输出目录、报告或日志。

## 性能验证模型

### 自动化验证

- 使用 `EXPLAIN QUERY PLAN` 验证查询计划引用 `ix_task_kpi_points_v6_task_net_measured_at`。
- 验证计划字符串不包含 `USE TEMP B-TREE FOR ORDER BY`。
- 使用 SQLAlchemy 引擎事件捕获 metrics 请求 SQL，验证无 `task_kpi_points_v6` 读取。
- 使用临时数据库模拟索引缺失和重复初始化。

### 手工规模验证

- 隔离副本必须由 SQLite `.backup` 生成。
- 记录优化前后同一任务、同一网元类型的最新时间。
- 记录查询计划、冷/热查询耗时和接口响应耗时。
- 不为真实数据生成可提交的夹具、SQLite 文件、截图或报告。
