# 046 数据模型

**状态**：规划冻结 | **依据**：[spec.md](./spec.md) 关键实体、[research.md](./research.md) D1/D4/D7/D10

数据分两类：

- **长期资产**（SQLite，表前缀 `kpi_`，由 `Base.metadata.create_all` 创建；v6/v7/v8 表按固定表名删除）：测量单元、别名、候选、指标、阈值、标签、名称对照表、导入事件及其审计。
- **任务派生数据**（`output/<task_id>/kpi/`，随任务清理，不进数据库）：识别快照、判定结果、汇总。

通用约定：主键为 UUID 字符串；时间为 UTC，列名以 `_at` 结尾；JSON 列只存列表或小型快照；多值网元类型统一大写。

## 1. 测量单元 `kpi_units`

| 列 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `unit_id` | TEXT | PK | UUID |
| `unit_code` | TEXT | UQ | 全局身份；小写字母/数字/下划线，`^[a-z0-9][a-z0-9_]{0,63}$` |
| `name_zh` | TEXT | nullable | 中文名 |
| `name_en` | TEXT | NOT NULL | 英文名，同时写入别名表 |
| `network_element_types` | JSON | NOT NULL，非空 | 归属网元类型列表（大写），每项必须存在于分类配置 `profiles` |
| `enabled` | BOOL | NOT NULL | 停用后不参与新任务 |
| `source` | TEXT | NOT NULL | `import` / `confirm` |
| `revision` | INT | NOT NULL | 名称、别名、网元类型、启停变化时 +1 |
| `created_by` / `updated_by` | TEXT | NOT NULL | 操作人 |
| `created_at` / `updated_at` | TEXT | NOT NULL | UTC ISO-8601 |

不变量：`unit_code` 不可修改；不提供删除。

## 2. 单元别名 `kpi_unit_aliases`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `alias_id` | TEXT | PK |
| `unit_id` | TEXT | FK → `kpi_units.unit_id`，INDEX |
| `name_raw` | TEXT | NOT NULL，原始写法（用于展示） |
| `name_norm` | TEXT | UQ（全局），归一化键 |
| `created_at` | TEXT | NOT NULL |

归一化（FR-010）：NFC → 去首尾成对引号 → 全角转半角 → 合并连续空白并去首尾 → `casefold`。单元的 `name_zh`、`name_en` 与候选归入的名称都写入别名表；`name_norm` 全局唯一保证一个名称只属于一个单元（FR-001）。

## 3. 单元变更记录 `kpi_unit_audits`

`audit_id` PK、`unit_id` FK、`revision`、`action`（`create` / `update` / `enable` / `disable`）、`before` JSON、`after` JSON、`actor`、`created_at`。

## 4. 测量单元候选 `kpi_unit_candidates`

| 列 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `name_norm` | TEXT | PK | 归一化名称，去重键（FR-006） |
| `display_name` | TEXT | NOT NULL | 最近一次出现的原始写法（去引号后） |
| `status` | TEXT | NOT NULL | `pending` / `confirmed` / `ignored` |
| `unit_id` | TEXT | nullable FK | 确认或归入后指向单元 |
| `network_element_types` | JSON | NOT NULL | 出现过的来源网元类型（去重） |
| `first_seen_at` / `last_seen_at` | TEXT | NOT NULL | |
| `occurrence_count` | INT | NOT NULL | 累计出现文件次数 |
| `example_path` | TEXT | nullable | 最近一次出现的任务相对路径 |
| `last_task_id` | TEXT | nullable | |
| `decided_by` / `decided_at` | TEXT | nullable | 确认/忽略操作人与时间 |

状态迁移：`pending → confirmed`（新建或归入，写 `unit_id`）、`pending → ignored`、`ignored → pending`（恢复）、`confirmed → pending`（单元被停用或移出网元类型后不自动回退；由管理员忽略/恢复管理）。再次识别到已存在候选只更新 `display_name`、`network_element_types`、`last_seen_at`、`occurrence_count`、`example_path`、`last_task_id`，不新增记录（FR-007）。

## 5. 测量指标 `kpi_metrics`

| 列 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `metric_id` | TEXT | PK | |
| `unit_id` | TEXT | FK，与 `column_norm` 组成 UQ | 指标从属于单元（FR-032） |
| `column_name` | TEXT | NOT NULL | 文件表头原样列名 |
| `column_norm` | TEXT | NOT NULL | 归一化列名（与名称归一化相同规则） |
| `display_name` | TEXT | NOT NULL | 默认等于 `column_name` |
| `lookup_metric_id` | TEXT | nullable | 命中名称对照表时填充 |
| `name_zh` | TEXT | nullable | 命中对照表或管理员填写 |
| `unit_text` | TEXT | nullable | 列名括号内原文（FR-040） |
| `ignored` | BOOL | NOT NULL | 忽略后不再登记和展示 |
| `first_seen_at` / `last_seen_at` | TEXT | NOT NULL | |
| `last_task_id` | TEXT | nullable | |

登记规则：只从实际读取的文件（分卷 0、选中周期）表头中 `Period(Minute)` 之后的列登记（FR-033/035）；重复出现只更新 `last_seen_*` 与 `last_task_id`（FR-034）。不提供别名与合并（FR-041）。

## 6. 指标阈值 `kpi_metric_thresholds` 与审计 `kpi_threshold_audits`

`kpi_metric_thresholds`：`metric_id` PK/FK、`comparison`（`above` / `below`）、`warn_value` REAL nullable、`fail_value` REAL nullable（两者至少一项非空）、`revision`、`updated_by`、`updated_at`。
校验：`above` 时 `warn_value < fail_value`，`below` 时 `warn_value > fail_value`（两者都有时）。

`kpi_threshold_audits`：`audit_id`、`metric_id`、`revision`、`before` JSON、`after` JSON、`actor`、`created_at`（FR-047）。清除阈值 = 删除阈值行并写一条 `before` 非空、`after` 为空的审计。

## 7. 标签 `kpi_tags` 与指标打标 `kpi_metric_tags`

`kpi_tags`：`tag_id` PK、`preset_key` nullable UQ（预置标签固定键）、`name` UQ、`color` nullable（`^#[0-9A-Fa-f]{6}$`）、`sort_order` INT、`enabled` BOOL、`created_at`、`updated_at`。预置：`team_focus` 团队关注 `#1677FF` 10、`media` 媒体 `#13C2C2` 20、`core_metric` 核心指标 `#722ED1` 30、`on_call` 值班关注 `#FA8C16` 40。

`kpi_metric_tags`：`metric_id` + `tag_id` 复合主键，两列均为外键。标签不参与判定（FR-053）。

## 8. 指标名称对照表 `kpi_metric_name_lookup`

`metric_id` PK（如 `ME_10382`）、`name_zh`、`name_en` NOT NULL、`name_norm` UQ（去括号与标点、小写）。只用于补 `lookup_metric_id` 与 `name_zh`（FR-037/038）。

## 9. 导入事件 `kpi_import_events`

`event_id` PK、`kind`（`unit_catalog` / `name_lookup`）、`mode`（`preview` / `commit`）、`file_sha256`、`status`（`ok` / `conflict` / `error`）、`counts` JSON（新增/更新/跳过/冲突）、`errors` JSON（行号、列、编码、原因）、`actor`、`created_at`。预览不写业务表；提交时任一行冲突则整批回滚（FR-011/012）。

## 10. 任务产物

- `output/<task_id>/prepared/kpi.measurement_units/snapshot.json`：prepare 阶段写入，随 prepare 缓存复用（重跑沿用、重建刷新）。
- `output/<task_id>/kpi/results/<unit_code>.json`、`output/<task_id>/kpi/summary.json`：INSPECT 阶段写入，供结果页、任务摘要与报告读取。

### `snapshot.json`（任务启动时冻结，FR-026）

```json
{
  "schema_version": "1",
  "rule_version": "9.0.0",
  "task_id": "…",
  "network_element_type": "UMF",
  "frozen_at": "2026-12-14T09:30:00+00:00",
  "format_config_sha256": "…",
  "units": [
    {
      "unit_id": "…", "unit_code": "pod_metric_unit", "revision": 3,
      "name_zh": "Pod 指标单元", "name_en": "Pod Metric Unit",
      "period_minutes": 15,
      "files": ["kpi/ne333_Pod_Metric_Unit_15_0_20261214092800.csv"],
      "metrics": [{"metric_id": "…", "column_name": "CPU Usage(%)", "threshold": {"comparison": "above", "warn_value": 90.0, "fail_value": 95.0, "revision": 2}}],
      "registered_new_metric_count": 1
    }
  ],
  "files": [
    {"path": "kpi/…csv", "unit_code": "pod_metric_unit", "outcome": "matched", "period_minutes": 15, "fragment": 0, "excluded_reason": null},
    {"path": "kpi/…csv", "unit_code": "pod_metric_unit", "outcome": "matched", "period_minutes": 5, "fragment": 0, "excluded_reason": "other_period"},
    {"path": "kpi/…csv", "outcome": "pending_candidate", "candidate_name": "…"}
  ],
  "counts": {
    "matched_units": 5, "files_matched": 9, "files_pending_candidate": 60, "files_ignored_unit": 0,
    "files_unit_out_of_scope": 0, "files_unit_disabled": 0, "files_ne_type_mismatch": 0,
    "files_format_error": 0, "files_unrecognized": 0, "files_other_fragment": 0, "files_other_period": 0,
    "new_candidates": 0, "new_metrics": 1
  }
}
```

`outcome` 枚举固定为 FR-016 的八类：`matched`、`unit_out_of_scope`、`pending_candidate`、`ignored_unit`、`unit_disabled`、`ne_type_mismatch`、`format_error`、`unrecognized`。每个 KPI 文件恰好一个结果。已匹配但不读取的文件（分卷非 0、非选中周期）`outcome=matched`，并用 `excluded_reason` 字段（`other_fragment` / `other_period`）说明未读取原因；`counts` 中相应计数由 `outcome + excluded_reason` 聚合得出。

### `results/<unit_code>.json`

```json
{
  "unit_code": "pod_metric_unit", "revision": 3, "period_minutes": 15,
  "status": "warn",
  "objects": [
    {
      "object_key": "umf-core-7d9f-xk2qv", "dimensions": ["umf-core-7d9f-xk2qv"],
      "status": "warn",
      "metrics": [
        {"metric_id": "…", "column_name": "CPU Usage(%)", "status": "warn", "worst_value": 91.2,
         "worst_sample": {"path": "kpi/…csv", "start_time": "2026-12-13 00:15:00", "value": 91.2,
                          "threshold": {"comparison": "above", "warn_value": 90.0, "fail_value": 95.0}},
         "unreliable_rows": 0, "missing_rows": 0}
      ]
    }
  ],
  "display_only_metrics": 14, "unreliable_rows": 0
}
```

状态聚合：采样点 `pass` / `warn` / `fail`；对象×指标取最差采样点；全部不可靠 → `unreliable`（数据不可靠）；无阈值 → `not_judged`（未判定）；无任何数值 → `no_data`（缺失）。对象状态、单元状态按 `fail > warn > pass` 取最差，仅有 `not_judged`/`no_data`/`unreliable` 时单元状态为 `not_judged`，并以计数展示。

### `summary.json`

`task_id`、`rule_version`、`network_element_type`、`generated_at`、`rule_status`（`pass`/`warn`/`fail`/`skip`）、`skip_reason`、`counts`（同快照）、`units[]`（`unit_code`、名称、`status`、`period_minutes`、`judged_metrics`、`display_only_metrics`、`fail_objects`、`warn_objects`、`new_metrics`）。任务列表摘要、结果页首屏与 HTML 报告只读本文件。
