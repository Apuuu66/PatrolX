# KPI v7 数据模型（已冻结）

**功能**：044 KPI 基础指标管理与结果工作台重构

**状态**：规划冻结；用于 T001 契约冻结和实现评审，不代表已经实现。

**依据**：

- `specs/044-kpi-base-management/spec.md`
- `specs/044-kpi-base-management/plan.md`
- `specs/044-kpi-base-management/contracts/kpi-v7-api.md`
- `specs/044-kpi-base-management/contracts/task-result-files.md`

## 1. 冻结结论

1. **破坏性重建**：v7 不迁移、不回填、不双读旧 v5/v6 KPI 配置、团队关注、任务 KPI 结果、日聚合或原始点；不保留旧 KPI 配置迁移流程，不设兼容窗口。
2. **范围固定**：v7 只管理 `Pod Metric Unit` 和 `Container Metric Unit`，初始化固定两条测量单元，稳定 ID 为 `pod_metric_unit`、`container_metric_unit`，类型枚举为 `POD`、`CONTAINER`。不得新增其他测量单元。
3. **对象边界**：对象是测量单元内部属性，不是顶层关注维度。对象身份为 `(measurement_unit_id, object_key)`。
4. **指标身份**：`metric_definition_id` 是跨测量单元共享的稳定全局指标定义；绑定的 `metric_definition_id` 必须非空，未知指标必须先创建指标定义再创建 candidate binding。confirmed 绑定唯一身份固定为 `(measurement_unit_id, object_key, metric_definition_id)`，来源字段只作为绑定属性。
5. **网元维度退场**：`network_element_type` 不属于 v7 KPI 身份、DTO、路径、selector 或 baseline 键。`kpi_rule_assignment_states`、`kpi_rule_network_assignments`、`kpi_rule_assignment_global_state`、`kpi_rule_assignment_audits` 四张普通规则归属表保留，其 API 迁移到 `/api/v2/rule-network-assignments`，不进入 v7 KPI 模型。
6. **数据库边界**：SQLite 新增 11 张 v7 表，固定为 9 张配置表 + `kpi_v7_idempotency_records` + `kpi_v7_task_publication_states`。9 张配置表保存测量单元、对象、指标定义、绑定、标签定义/分配、基线/修订和配置审计；`kpi_v7_idempotency_records` 只保存可复用成功响应，`kpi_v7_task_publication_states` 只保存文件发布状态投影。任务级 KPI 结果只写入 `output/<task_id>/kpi/`。不得把“九张配置表”解释为 v7 全部表。
7. **结果发布**：generation 必须包含 `manifest.json`、`config-snapshot.json`、`summary.json`、有界 `result.json` 根索引、`result-shards/`、`result-index/` 和 `evidence/`。`ready`、`partial`、`empty`、`unjudgeable` 都是可成功发布的合法结果状态；只有 `current.json` 原子替换及 `kpi/` 目录 `fsync` 成功、`publish-commit.json` 持久化及文件/目录 `fsync` 成功，并完成任务状态 DB 写入后，任务才可进入 `completed`。
8. **清理边界**：KPI 清理只删除 `output/<task_id>/kpi/`，不得删除 `uploads/<task_id>/`、台账、设备、观测、变更审计、规则归属或长期配置资产。KPI completed purge fence 必须绑定 `task_id + run_id + run_epoch + job_kind`；同一任务的新 run 可越过旧 KPI fence，但旧 run 不得恢复已清理现场。
9. **权限**：只复用现有 `admin` / `viewer`。`admin` 可写，`viewer` 只读；不新增角色或权限位。
10. **API 边界**：以当前 `docs/api/openapi.yaml` 为准，旧 v2 KPI 为 5 paths / 5 operations、旧 v5 KPI 为 14 paths / 17 operations、旧 v6 KPI 为 18 paths / 20 operations，合计 37 paths / 42 operations；其中 4 个 v6 普通规则归属 paths / 4 operations 迁移到 `/api/v2/rule-network-assignments`，剩余 33 paths / 38 operations 退役。旧接口不保留 `410` 兼容层，也不代理到 v7。

## 2. 领域关系

```text
测量单元 1 ── N 单元内对象
测量单元 + 对象 + 指标定义 1 ── 0..1 有效绑定
指标定义 N ── N 附加标签（via 指标标签分配）
版本 + 测量单元 + 对象 + 指标定义 1 ── 1 当前基线
基线 1 ── N 基线修订
所有配置实体 1 ── N 配置审计
```

主行为标签不是独立关注关系，也不进入附加标签表；它是指标定义上的固定枚举字段。

## 3. 通用约定

- 配置主键使用应用生成的稳定字符串；`metric_definition_id` 和 `measurement_unit_id` 是跨任务稳定身份。
- 时间字段按 UTC 保存，使用 `*_at` 命名；任务统计窗口按 `Asia/Shanghai` 自然日解释。
- 可编辑的配置实体使用整数 `revision` 做乐观并发；业务语义更新时递增。追加型审计、基线修订和纯关联分配不引入 `revision`。
- 配置外键默认 `ON DELETE RESTRICT`；不使用级联删除长期配置资产。
- `source_task_id`、`origin_task_id` 等只作为历史溯源字符串，不建立指向 `tasks` 的外键。
- v7 配置表的 `source_kind` 或 `source` 只允许 `preset`、`import`、`discovered`、`manual`，不得出现 `migration` 或 `system`；审计表的来源仍可为 `api`、`import`、`system`。
- 每个指标定义、冻结配置快照、result/evidence 文件和公开 v7 API DTO 必须携带 required `unit_code`，枚举固定为 `percent`、`count`、`bytes`、`millicores`、`unknown`。`display_unit` 可为 `null`，但只用于展示，不参与聚合、比较、阈值、delta 或判定；不得从 `display_unit` 反推 `unit_code`。
- v7 列表 API 的 HTTP 分页口径以 `contracts/kpi-v7-api.md` 为准：`page` 默认 1，`page_size` 默认 10、最大 200；本文件的 shard ordinal 和稳定序位只定义文件内分页定位，不改变该 API 默认值。
- 所有配置写均在同一事务内写业务变更、对应表的 revision 递增（如有）和 `kpi_v7_config_audits`；只有 `POST /api/v7/kpi/imports` 与 `POST /api/v7/kpi/tags` 在收到合法 `Idempotency-Key` 时另写可复用幂等响应，Header 缺失时 `idempotency_key=null` 且不创建幂等记录；上述记录不得部分提交。
- `Idempotency-Key` 只适用于 `POST /api/v7/kpi/imports` 和 `POST /api/v7/kpi/tags`，且为可选 Header。缺失时合法，正常执行业务一次，不创建幂等记录、不缓存响应；存在时原值必须匹配 `[!-~]{1,255}`，不 trim、不改写大小写、不做 Unicode 规范化或大小写折叠。只有 Header 存在但非法时，才在鉴权后、进入业务前返回 `422 HTTPValidationError`；该请求不自动重试、不写审计、不创建幂等记录且不调用业务服务。其他端点不接受或解释该 Header。
- 幂等作用域固定为 `(actor, idempotency_operation, idempotency_key)`，其中 operation 使用 OpenAPI `operationId`，key 使用原始 Header 值。成功幂等记录保留 30 天；同键同指纹只允许一次业务写入且必须复用首次成功状态码与完整 JSON 响应，同键异指纹分别返回 `409 kpi_idempotency_conflict`（tags）或 `409 kpi_import_conflict`（imports）。任何失败和 `403` 均不消费或缓存 key，也不写业务审计。
- v7 KPI 配置表、任务快照、DTO、URL 和 selector 不得新增或保留 `network_element_type` 字段；保留的普通规则归属表可继续使用该字段，但不得进入 v7 KPI 模型。

## 4. 长期配置表

### 4.1 `kpi_v7_measurement_units` — 固定测量单元

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `measurement_unit_id` | TEXT | 否 | 主键；只能是 `pod_metric_unit` 或 `container_metric_unit` |
| `unit_type` | TEXT | 否 | `POD` 或 `CONTAINER` |
| `name_zh` | TEXT | 否 | 中文展示名，可编辑 |
| `name_en` | TEXT | 否 | 英文展示名，可编辑 |
| `inspection_enabled` | BOOLEAN | 否 | 唯一日常巡检启停门禁 |
| `revision` | INTEGER | 否 | 乐观并发版本 |
| `created_at` | DATETIME | 否 | UTC |
| `updated_at` | DATETIME | 否 | UTC |

**初始化与约束**：

- 固定预置两行：
  - `pod_metric_unit` / `POD` / `Pod 指标测量单元` / `Pod Metric Unit`
  - `container_metric_unit` / `CONTAINER` / `Container 指标测量单元` / `Container Metric Unit`
- 两行初始均为 `inspection_enabled = true`，并由系统初始化保证存在。
- 不允许通过 API 或导入创建、删除测量单元；只允许修改名称和启停状态。
- 巡检包发现、导入或自动发现流程均不得创建第三行；识别到的其他测量单元只按范围外排除，不写入 v7 KPI 配置。
- 规格中的“待补充/冲突”测量单元状态只作用于固定两类测量单元下的对象、指标定义和绑定；不产生第三个测量单元资产。
- `measurement_unit_id` 与 `unit_type` 必须成对匹配，不能把 Container 类型写入 Pod 记录。
- 表内必须且只能有上述两条记录。
- 不提供指标级启停；指标是否有数据仍由已确认绑定和文件匹配决定。

### 4.2 `kpi_v7_measurement_objects` — 单元内对象

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `measurement_unit_id` | TEXT | 否 | 外键到固定测量单元 |
| `object_key` | TEXT | 否 | 单元内规范化对象身份 |
| `display_name` | TEXT | 否 | 展示名称 |
| `source` | TEXT | 否 | `preset` / `import` / `discovered` / `manual` |
| `origin_task_id` | TEXT | 是 | 首次或最近发现任务，软溯源 |
| `origin_file` | TEXT | 是 | 任务相对来源文件，软溯源 |
| `last_seen_at` | DATETIME | 是 | 最近发现时间 |
| `revision` | INTEGER | 否 | 乐观并发版本 |
| `created_at` | DATETIME | 否 | UTC |
| `updated_at` | DATETIME | 否 | UTC |

**约束**：

- 主键为 `(measurement_unit_id, object_key)`。
- 不设置对象级 `inspection_enabled`；对象不是独立巡检开关。
- 对象记录由任务发现、预置绑定或绑定确认建立，作为绑定和基线的内部引用；对象视图只读，不提供独立对象 CRUD。`object_key` 一经被绑定或基线引用不得原地改义。
- 同一对象不能跨测量单元共享；Pod 和 Container 的同名对象视为两个内部对象。
- 对象表不持久化 `lifecycle_state`；`KpiMeasurementObjectV7.lifecycle_state` 必须按该对象全部绑定的状态实时派生，固定优先级为 `conflict > pending(candidate) > confirmed > ignored`。
- `KpiMeasurementObjectV7` 必须包含 `display_name`，直接投影对象表的 `display_name`；存储字段 `last_seen_at` 在 DTO 中映射为 `latest_seen_at`。

### 4.3 `kpi_v7_metric_definitions` — 全局指标定义

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `metric_definition_id` | TEXT | 否 | 全局稳定主键 |
| `metric_id` | TEXT | 否 | 来源指标业务 ID，规范化后全局唯一 |
| `name_zh` | TEXT | 否 | 中文名称 |
| `name_en` | TEXT | 否 | 英文名称 |
| `unit_code` | TEXT | 否 | 唯一机器判定单位；固定为 `percent` / `count` / `bytes` / `millicores` / `unknown` |
| `display_unit` | TEXT | 是 | 展示单位，例如 `%`、`次`；不参与判定 |
| `primary_behavior` | TEXT | 否 | 五个固定主行为码之一 |
| `lifecycle_state` | TEXT | 否 | `pending` / `confirmed` / `conflict` / `ignored` |
| `source` | TEXT | 否 | `preset` / `import` / `discovered` / `manual` |
| `origin_task_id` | TEXT | 是 | 软溯源 |
| `origin_file` | TEXT | 是 | 任务相对来源文件，软溯源 |
| `revision` | INTEGER | 否 | 乐观并发版本 |
| `created_at` | DATETIME | 否 | UTC |
| `updated_at` | DATETIME | 否 | UTC |

**唯一键与枚举**：

- `metric_definition_id` 全局唯一；一个定义可以在多个测量单元、多个对象下建立绑定。
- `metric_id` 由预置 CSV 的 `资源id` 规范化而来并全局唯一，但不作为跨表稳定 URL 主键。
- `primary_behavior` 固定为：

| 稳定码 | 中文名称 | 判定语义 | 是否允许基线 |
| --- | --- | --- | --- |
| `display_only` | 仅展示 | 不因数值进入需处理 | 否 |
| `success_rate` | 成功率关注 | 直接读取源成功率，当天最低值低于 100% 时需处理 | 否 |
| `failure_count` | 失败数关注 | 当天有效点失败数合计大于 0 时需处理 | 否 |
| `cpu_guard` | CPU 看护 | 当天最大值严格大于冻结基线时需处理 | 是 |
| `memory_guard` | 内存看护 | 只展示 3 天趋势，不进入需处理、不计失败 | 否 |

- 无指标级 `inspection_enabled` 字段。
- `unit_code` required、非 `null`；预置导入或任务发现没有可信机器单位时固定写 `unknown`，不得根据指标名称、中文名或 `display_unit` 猜测。`display_unit` 仅是可空展示文本，不是机器码；聚合、比较、阈值、delta 与判定只读 `unit_code`。
- 未识别的新指标默认 `display_only`、`pending`、`unit_code=unknown`、无附加标签；不得按名称相似度猜测主行为、附加标签或单位。
- 任务发现未知指标时，必须在同一配置事务内先创建指标定义，再以新定义的 `metric_definition_id` 创建 candidate binding；不得创建空指标归属的绑定。
- 指标定义和主行为标签变更只影响后续任务；已发布任务使用 `config-snapshot.json` 中的冻结值。

### 4.4 `kpi_v7_metric_bindings` — 测量单元对象指标绑定

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `binding_id` | TEXT | 否 | 稳定主键 |
| `measurement_unit_id` | TEXT | 否 | 所属测量单元 |
| `object_key` | TEXT | 否 | 单元内对象 |
| `metric_definition_id` | TEXT | 否 | 全局指标定义；不得为空 |
| `source_column` | TEXT | 否 | 源 CSV 原始字段名 |
| `source_column_key` | TEXT | 否 | 规范化字段名，用于冲突检测 |
| `source_path_patterns` | TEXT | 否 | JSON 编码的路径粗筛规则数组；selector 只做路径匹配，不打开 CSV |
| `state` | TEXT | 否 | `candidate` / `confirmed` / `conflict` / `ignored` |
| `source` | TEXT | 否 | `preset` / `import` / `discovered` / `manual` |
| `origin_task_id` | TEXT | 是 | 最近发现或修正来源，软溯源 |
| `origin_file` | TEXT | 是 | 任务相对来源文件，软溯源 |
| `last_seen_at` | DATETIME | 是 | 最近发现时间；DTO 映射为 `latest_seen_at` |
| `revision` | INTEGER | 否 | 乐观并发版本 |
| `created_at` | DATETIME | 否 | UTC |
| `updated_at` | DATETIME | 否 | UTC |

**约束与执行语义**：

- 对象归属由 `(measurement_unit_id, object_key)` 复合外键保证。
- confirmed 绑定唯一身份固定为 `(measurement_unit_id, object_key, metric_definition_id)`；`source_column`、`source_column_key`、`source_path_patterns` 和 `binding_id` 都不参与该身份。
- 同一 confirmed 身份最多一条有效绑定；candidate、conflict 记录可以为同一 confirmed 身份保留多条来源记录，用于展示来源证据，但不得被 selector 当作有效绑定。
- 所有状态的创建 DTO、响应 DTO、发现写入和审计快照中，`measurement_unit_id`、`object_key`、`metric_definition_id` 均 required、非空字符串、非 `null`；`metric_id` 与 `metric_name_zh` 是从所引用指标定义解析出的 required 非空投影。DTO 不得声明这些字段 nullable 或可选。
- `KpiMeasurementBindingPatchV7` 只接受 `expected_revision`、`state`、`change_reason`，不包含也不得接受 `binding_id`、`measurement_unit_id`、`object_key`、`metric_definition_id`、`metric_id`、`metric_name_zh` 或来源属性字段；请求携带身份字段按 `422 HTTPValidationError` 拒绝。confirmed 绑定的身份三元组不可新增、删除、替换或置空；服务端发现身份变更按 `409 kpi_binding_identity_immutable` 拒绝。
- 创建、更新或确认后若同一 confirmed 三元组重复，或三元组与解析出的 `metric_id/metric_name_zh` 不一致，返回 `409 kpi_binding_identity_conflict`，不得产生第二条 confirmed 绑定。
- `latest_seen_at` 投影存储字段 `last_seen_at`。
- `ignored` 只表示该发现映射不属于 v7 KPI，不是指标级巡检开关。
- 只有已启用测量单元下、状态为 `confirmed` 的绑定参与 selector。
- selector 只依据冻结配置和 manifest 路径索引选择文件；selector 前不得打开 CSV，范围外 CSV 的 `open/stat/hash` 必须为 0。
- 单个选中 CSV 最多完整解析一次；解析结果供 evaluator、snapshot 和 evidence 复用。
- 绑定身份不包含 `network_element_type`。

### 4.5 `kpi_v7_tag_definitions` — 附加标签字典

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `tag_id` | TEXT | 否 | 稳定主键 |
| `tag_code` | TEXT | 否 | 稳定业务码，创建后不可变 |
| `name` | TEXT | 否 | 展示名称，可维护 |
| `description` | TEXT | 是 | 说明，可维护 |
| `color` | TEXT | 是 | 展示色；只允许 `null` 或 `#RRGGBB` |
| `state` | TEXT | 否 | `active` / `disabled`；是否提供新分配和筛选入口 |
| `system_seeded` | BOOLEAN | 否 | 是否由预置初始化创建，不表示不可编辑 |
| `sort_order` | INTEGER | 否 | 展示排序 |
| `revision` | INTEGER | 否 | 乐观并发版本 |
| `created_at` | DATETIME | 否 | UTC |
| `updated_at` | DATETIME | 否 | UTC |

**标签规则**：

- 此表只保存附加标签；五个主行为标签由 `kpi_v7_metric_definitions.primary_behavior` 表达，不写入此表。
- `tag_id` 和 `tag_code` 均全局唯一；`tag_code` 创建后不可变。
- 初始化四条附加标签：`team_focus`（团队关注）、`media`（媒体）、`core_metric`（核心指标）、`on_call`（值班关注）。
- `team_focus` 是普通附加标签，`tag_code` 固定；名称、说明和启停可维护，使用中不可删除。
- 所有附加标签均遵循同一规则：`tag_code` 不可改；名称/说明/启停可改；使用中禁止删除；未使用可删除并写审计。
- `color` 只允许 `null` 或匹配 `^#[0-9A-Fa-f]{6}$` 的十六进制颜色；该值必须冻结到 `config-snapshot.json`，并原样进入 `result.json` 的 TagRef 和标签 API DTO。`KpiTagV7` 与 `KpiTagRefV7` 均包含 nullable `color`，标签创建和更新 DTO 同样接受 nullable `color`。
- 停用标签不删除已有分配和已发布任务中的冻结标签；停用后不再作为新分配入口。
- 标签不改变 KPI 判定，也不控制测量单元执行。

### 4.6 `kpi_v7_metric_tags` — 指标附加标签分配

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `metric_definition_id` | TEXT | 否 | 全局指标定义 |
| `tag_id` | TEXT | 否 | 附加标签 |
| `source` | TEXT | 否 | `preset` / `import` / `manual` |
| `assigned_by` | TEXT | 是 | 用户名快照 |
| `assigned_at` | DATETIME | 否 | UTC |

**约束**：

- 主键或唯一键为 `(metric_definition_id, tag_id)`。
- 两侧外键 `ON DELETE RESTRICT`；使用中的标签不能物理删除。
- 不得在此表存放主行为标签。
- “团队关注”视图只通过 `team_focus` 的普通分配关系推导，不存在独立团队关注表或个人关注表。
- 标签变更只影响后续任务；已发布任务使用快照中的标签代码、名称和颜色。

### 4.7 `kpi_v7_baselines` — 版本化基线

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `baseline_id` | TEXT | 否 | 稳定主键 |
| `version_key` | TEXT | 否 | 规范化版本键；空版本统一为 `UNVERSIONED` |
| `measurement_unit_id` | TEXT | 否 | 测量单元 |
| `object_key` | TEXT | 否 | 单元内对象 |
| `metric_definition_id` | TEXT | 否 | 全局指标定义 |
| `baseline_value` | REAL | 是 | CPU 百分比基线；尚无值时为空 |
| `state` | TEXT | 否 | `no_baseline` / `active` |
| `source` | TEXT | 否 | `preset` / `import` / `discovered` / `manual` |
| `origin_task_id` | TEXT | 是 | 首次发现任务，软溯源 |
| `origin_file` | TEXT | 是 | 首次发现来源文件，软溯源 |
| `last_source_task_id` | TEXT | 是 | 最近任务同步来源，软溯源 |
| `value_updated_by` | TEXT | 是 | 最近编辑值的用户名快照 |
| `value_updated_at` | DATETIME | 是 | 最近编辑值的 UTC 时间 |
| `revision` | INTEGER | 否 | 乐观并发版本 |
| `created_at` | DATETIME | 否 | UTC |
| `updated_at` | DATETIME | 否 | UTC |

**唯一键与约束**：

```text
UNIQUE(version_key, measurement_unit_id, object_key, metric_definition_id)
```

- 该唯一键是基线唯一身份；不增加 `network_element_type`、任务 ID、标签或展示名。
- 空或仅空白的版本在写入前规范化为 `UNVERSIONED`，API 展示文案为“未标注版本”；存储中不得用 `NULL` 绕过唯一键。
- `(measurement_unit_id, object_key)` 使用复合外键指向对象表；`metric_definition_id` 外键指向指标定义。
- 只有 `primary_behavior = 'cpu_guard'` 的指标可以存在 v7 基线；内存、成功率、失败数和仅展示指标不得建立基线。
- `state = 'active'` 时 `baseline_value` 必须非空；`state = 'no_baseline'` 时值必须为空。
- CPU 基线值范围为 `0..100`。
- 任务发现新唯一键时创建 `no_baseline` 身份；后续任务带入或管理员编辑值后转为 `active`。
- 管理端只能编辑已有 `baseline_id` 的值，不得新增、删除或修改唯一键。
- 任务进入 KPI 计算前冻结全部相关基线值；任务运行期间修改基线只影响后续任务。
- `KpiBaselineV7` 的 DTO 映射固定为：`first_seen_task_id = origin_task_id`、`first_seen_at = created_at`、`last_edited_by = value_updated_by`、`last_edited_at = value_updated_at`。

### 4.8 `kpi_v7_baseline_revisions` — 基线修订

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `baseline_revision_id` | TEXT | 否 | 稳定主键 |
| `baseline_id` | TEXT | 否 | 外键到基线 |
| `revision` | INTEGER | 否 | 对应基线修订序号 |
| `before_value` | REAL | 是 | 修改前值 |
| `after_value` | REAL | 是 | 修改后值；清空基线时为 null |
| `actor` | TEXT | 否 | 操作者用户名快照 |
| `reason` | TEXT | 否 | 修改原因 |
| `config_audit_id` | TEXT | 是 | 关联配置审计，逻辑关联 |
| `changed_at` | DATETIME | 否 | UTC |

**约束**：

- `UNIQUE(baseline_id, revision)`。
- `baseline_id` 外键 `ON DELETE RESTRICT`。
- 追加写，禁止更新和删除。
- 基线值修改和修订写入必须与配置审计处于同一事务。
- 清空基线值必须作为单事务原子执行：将 `kpi_v7_baselines.state` 置为 `no_baseline`、`baseline_value` 置空、递增 `revision`、追加 `revision` 等于新 revision 且 `after_value = null` 的基线修订、写入 `value_change` 审计，并更新 `value_updated_by` / `value_updated_at`。

### 4.9 `kpi_v7_config_audits` — 配置审计

| 字段 | 类型 | 空值 | 说明 |
| --- | --- | --- | --- |
| `audit_id` | TEXT | 否 | 稳定主键 |
| `entity_type` | TEXT | 否 | `measurement_unit` / `object` / `metric_definition` / `binding` / `tag` / `metric_tag` / `baseline` / `import` |
| `entity_id` | TEXT | 否 | 业务实体 ID 快照，不建外键 |
| `action` | TEXT | 否 | `create` / `update` / `delete` / `import` / `confirm` / `ignore` / `resolve_conflict` / `value_change` |
| `before_snapshot` | JSON | 是 | 必要字段快照，不含真实包内容或原始点 |
| `after_snapshot` | JSON | 是 | 必要字段快照，不含真实包内容或原始点 |
| `actor` | TEXT | 否 | 已认证用户名快照，或固定 `system:kpi-discovery` |
| `source` | TEXT | 否 | `api` / `import` / `system` |
| `request_id` | TEXT | 否 | 用户请求关联 ID；system audit 固定 `task:<task_id>:<run_id>`，均 required、非 null |
| `idempotency_operation` | TEXT | 否 | OpenAPI `operationId`；system audit 固定 `kpi_discovery_upsert` |
| `idempotency_key` | TEXT | 是 | 用户原始 key；无幂等头或 system audit 为 null |
| `request_fingerprint` | TEXT | 否 | JSON/CSV 规范请求或 system payload 的 SHA-256，64 位小写十六进制 |
| `response_status` | INTEGER | 是 | 用户/导入首次成功响应状态码；system audit 固定 null |
| `response_snapshot` | JSON | 是 | 具名成功响应快照；无响应体或 system audit 固定 null |
| `change_reason` | TEXT | 是 | 变更说明；导入、状态、绑定和基线写入必填 |
| `created_at` | DATETIME | 否 | UTC |

**约束**：

- 追加写，禁止更新和删除；只记录成功提交的写操作。`source=api/import` 时 `actor` 必须是已认证用户名；`source=system` 时 `actor` 必须且只能是 `system:kpi-discovery`。
- 任务发现是唯一允许 `source=system` 的内部写者；只能由任务发现服务在任务事务内写 object、metric_definition 或 binding 审计，不得由公开 API 触发。system audit 固定 `request_id=task:<task_id>:<run_id>`、`idempotency_operation=kpi_discovery_upsert`、`idempotency_key=null`、`response_status=null`、`response_snapshot=null`；`request_fingerprint` 是本次 canonical system payload 的 SHA-256，仅用于审计追溯，不进入、占用或遮蔽用户幂等作用域。
- 幂等作用域固定为 `(actor, idempotency_operation, idempotency_key)`；同一作用域和相同 `request_fingerprint` 在 30 天内必须复用 `response_status` / `response_snapshot`，不得重复写业务数据或审计。同键异指纹时，标签写返回 `409 kpi_idempotency_conflict`，CSV 导入返回 `409 kpi_import_conflict`。
- `idempotency_key` 只在 `POST /imports` 和 `POST /tags` 携带合法 Header 且成功写入时非空，原值必须匹配 `[!-~]{1,255}`；缺省 Header、其他写操作和 system audit 固定为 `null`。缺失 Header 合法且不创建幂等记录；只有 Header 存在但非法时才在业务执行前返回 `422`，不得创建幂等记录或调用业务服务。
- `response_status` 在用户/导入成功审计中 required、非空；仅 system audit 固定为 `null`。`response_snapshot` 在 system audit 或无响应体的成功写中可为 `null`，其余成功响应必须保存具名 DTO 快照。
- viewer、权限拒绝、认证失败和任何失败请求不得写业务审计，也不得消费或缓存幂等响应；同键同指纹重放不得新增审计。失败只通过结构化日志和指标观测。
- `entity_id` 不建外键，保留删除未使用标签后的审计可读性。
- `before_snapshot` / `after_snapshot` 只保存配置字段，不保存原始 CSV 行、证据点、上传包内容、截图或其他真实数据。
- 导入运行状态不是长期配置资产；不得为导入运行、临时解析进度或任务 KPI 明细新增 v7 数据库表。

## 5. 预置数据导入语义

预置导入沿用现有“资源描述 CSV”功能，但按 v7 规则解释：

| 列 | 必填 | 语义 |
| --- | --- | --- |
| `资源id` | 是 | 规范化后作为全局指标业务 ID（`metric_id`），用于匹配或创建指标定义；不得据此推断测量单元、对象、主行为或标签 |
| `中文描述` | 是 | 中文名称 |
| `英文描述` | 是 | 英文名称 |
| `主行为标签` | 否 | 显式继承主行为；缺省不得猜测 |
| `附加标签` | 否 | 显式继承附加标签；缺省不得猜测 |

**导入规则**：

1. 表头必须包含 `资源id`、`中文描述`、`英文描述`；不得包含 `network_element_type`。
2. 只有存在显式主行为列时才继承主行为；没有该列或值为空时，新指标使用 `display_only` 和 `pending`。
3. 只有存在显式附加标签列时才建立标签分配；三列基础数据不得从中文名、英文名或资源 ID 猜测标签。
4. 可选列中的未知主行为码或未知标签码必须作为导入冲突报告，不得静默降级为标签或猜测。
5. 同一规范化资源键和相同规范化载荷重复出现时幂等，不新增重复资产或分配。
6. 同一资源键出现不同值、不同主行为或不同标签集合时，冲突重复拒绝；不得 last-write-wins，也不得部分覆盖已确认资产。
7. 已确认的测量单元名称、对象、绑定、主行为或附加标签不得被自动导入覆盖；冲突进入待处理状态并保留来源。
8. 导入写入和审计在同一事务内完成；失败行不得留下部分资产或部分标签分配。
9. 只有整批成功才返回 `201 KpiImportResultV7`，且 `status` 只能是 `succeeded`；失败固定返回 `400`、`409` 或 `413 Error`，不得返回 `KpiImportResultV7`，也不存在 `partial_success` 或导入运行表。
10. UTF-8、CSV、表头、Schema 或结构非法返回 `400 kpi_import_invalid`；行级业务冲突、未知主行为/标签、同资源键不同规范化载荷、已确认资产不可覆盖或同 key 异指纹返回 `409 kpi_import_conflict`；文件、行数或其他资源预算超限返回 `413 kpi_import_too_large`。失败 `detail` 必须是具名 `KpiImportFailureDetailV7`。
11. 失败导入不包含 `import_id`，整批回滚，不写业务审计、不消费 `Idempotency-Key`、不写幂等缓存。失败请求不产生幂等记录，因此可用同一 key 修正内容后重试；某指纹成功并缓存后，后续同 key 异指纹才冲突，同指纹才重放。

## 6. 任务私有文件模型

### 6.1 目录

```text
output/<task_id>/
├── .kpi-result.lock
└── kpi/
    ├── current.json
    ├── publish-intent.json
    ├── publish-commit.json
    ├── .staging/
    │   └── <generation_id>/
    │       ├── manifest.json
    │       ├── config-snapshot.json
    │       ├── summary.json
    │       ├── result.json
    │       ├── result-shards/
    │       │   └── shard-<4位小写十六进制>.json
    │       ├── result-index/
    │       │   └── shard-<4位小写十六进制>.json
    │       └── evidence/
    │           └── <evidence_id>.json
    └── generations/
        └── <generation_id>/
            ├── manifest.json
            ├── config-snapshot.json
            ├── summary.json
            ├── result.json
            ├── result-shards/
            │   └── shard-<4位小写十六进制>.json
            ├── result-index/
            │   └── shard-<4位小写十六进制>.json
            └── evidence/
                └── <evidence_id>.json
```

- generation 一旦发布不可变；重跑创建新 generation。
- `current.json` 是唯一活动指针，通过同文件系统 staging、校验、fsync 和原子替换发布。
- 发布失败保留旧 `current.json` 和旧 generation；第一次运行没有旧结果时，失败任务不得伪造可读 KPI 结果。
- `ready`、`partial`、`empty`、`unjudgeable` 都是可成功发布的合法结果状态；`partial` 必须暴露 `partial_source_errors` 或 `configuration_conflict`，`unjudgeable` 必须暴露 `no_valid_start_time` 或 `configuration_conflict`，不得把二者顶层状态误标为 `data_error`。只有 `current.json` 原子替换及 `kpi/` 目录 `fsync` 成功、`publish-commit.json` 持久化及文件/目录 `fsync` 成功，并完成任务状态 DB 写入后，任务才可置为 `completed`；KPI 发布异常不得只记日志后静默完成。首次发布失败返回 `409 kpi_result_not_ready`，发布状态无法唯一证明时返回 `500 kpi_publish_state_uncertain`。
- `output/<task_id>/.kpi-result.lock` 是唯一稳定任务锁，位于 `kpi/` 清理边界之外；summary/metrics/evidence 持共享读锁，publish/GC/purge 持独占写锁。读等待上限 `2s`、写等待上限 `30s`，超时返回 `409 kpi_result_busy`。锁不能通过 unlink、rename、replace 或 mtime 判断持锁状态。
- 读取边界固定：summary 只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引及至多 8 个 `result-shards/`/`result-index/` shard；evidence 只读 `current.json + result.json` 根索引、至多 1 个 lookup shard、至多 1 个 result row shard、`manifest.json` 和恰好 1 个目标 evidence。首屏不得读取 manifest、config-snapshot、evidence、CSV 或原始点。

### 6.2 `config-snapshot.json`

任务进入 KPI 计算前冻结并至少包含：

- `schema_version`、`task_id`、`frozen_at`；
- `version_key`（空版本已规范化为 `UNVERSIONED`）；
- 3 天窗口、`Asia/Shanghai` 时区、周期优先级 `15m → 30m → 60m → 5m`；
- 两条固定测量单元及其 `inspection_enabled`、revision；
- 参与的对象、全局指标定义、主行为标签、required `unit_code`、仅展示的 `display_unit`、已确认绑定和来源字段；
- 参与指标的附加标签定义（含 nullable `color`）、全部分配及 revision；`team_focus` 仅为普通附加标签之一；
- 任务涉及的全部基线身份、`no_baseline`/`active` 状态、冻结值和 revision。

快照是任务可解释性的唯一配置输入；任务启动后数据库配置变化不得改变它。`config-snapshot.json` 不包含自身摘要，摘要由 `manifest.json`、`current.json`、summary 和 result 外部引用。

### 6.3 `manifest.json`、`summary.json`、`result.json`

- `manifest.json` 记录 generation、任务、规则版本、窗口、选中周期、选中文件、文件哈希、行数、required files 和 evidence 文件索引。
- `summary.json` 只包含首屏计数、测量单元状态、需处理/团队关注/全部指标计数、空状态和窗口摘要。
- `result.json` 只是不超过 4 MiB 的有界根索引，根字段严格为 `schema_version`、`task_id`、`generation_id`、`generated_at`、`result_state`、`state_reason`、`config_snapshot`、`measurement_units`、`counts`、`primary_behavior_counts`、`views`、`lookup`、`result_shards`、`shard_totals`。根不得包含完整结果行数组或三个视图的完整 `result_id` 数组。`measurement_units[]` 必须保留 `measurement_unit_id/measurement_unit_name/measurement_unit_name_en/measurement_unit_type/status/status_reason/window/selection`；`selection` 必须保留 `volume/period_minutes/source_files[]` 及 `source_file_id/relative_path/size_bytes/sha256`。
- 完整结果行只能位于 `result-shards/shard-<4位小写十六进制>.json` 的 `rows[]`；三视图稳定序位和 `result_id` 精确定位索引只能位于 `result-index/shard-<4位小写十六进制>.json`，并由 `shard_kind=view|lookup` 区分。每个 result row 必须包含完整对象、指标、主行为、TagRef 附加标签、当天值、3 天摘要、冻结基线依据、关注原因、状态、数据质量和 intended `evidence_id`。
- result row `additional_tags` 为 required、非 null 数组，每个元素只能包含四个 required 字段：`tag_id`、`code`、`name` 均为 required/non-null string，`color` 为 required/nullable string 且仅允许显式 null 或 `#RRGGBB`；四个字段原样冻结和投影，不得回查当前标签。
- result row `evidence` 对象及 `available`、`evidence_id`、`unavailable_reason` 三个字段均 required：`available` 为 non-null boolean，`evidence_id` 为发布时 intended、non-null、非空 ID，`unavailable_reason` 为 nullable enum。`available=false` 也不得清空或替换 `evidence_id`。
- 冻结 view 必须可稳定分页：根中每个具名 view 的 `index_shards[]` 按 shard ordinal 升序（以 `ordinal_start` 升序判定），shard 内 `entries[]` 按 `ordinal` 升序，同 `ordinal` 再按 API `metric_result_id` 升序（文件中为 `result_id`）；同一 generation 内顺序不可变，禁止跨页漂移。
- result root 与 result row 到 API DTO 的唯一逐字段映射是 `contracts/kpi-v7-api.md` §5.9.1。只允许三个唯一别名：`result_id → metric_result_id`、`today.unit → today.daily_unit_code`、`baseline.value_percent → baseline.value`；`status` 同名同义。未列字段不得投影，required 文件字段缺失时不得从其他文件、当前配置、默认值或展示文本补齐。
- result row `metric.unit_code` required，并与冻结配置一致；`today.unit` 必须为机器码并等于 `metric.unit_code`。判定、阈值、delta 和聚合只读 `unit_code`；`display_unit` 仅展示。
- `evidence_available_total` 是发布时按 result 行 `evidence.available` 统计的 intended availability；首屏和证据读取不得实时探测文件回写该计数。
- result root、result row shard 和 result index shard 均不得包含原始点；`evidence/` 只保存选中指标的 3 天有效点、异常点和来源信息。
- 结果首屏不得加载 evidence；用户打开单条下钻后才读取对应 `<evidence_id>.json`。完整 result 与 API 字段映射以 `contracts/kpi-v7-api.md` §5.9.1 为唯一矩阵。

### 6.4 证据返回语义

- evidence 文件根字段 `schema_version/task_id/generation_id/evidence_id/result_id/measurement_unit/object/metric/window/selection/baseline/summary/daily_summary/points/sources/data_errors/empty_state` 均 required，必须按 `contracts/kpi-v7-api.md` §5.10.1 的显式矩阵逐字段进入 `KpiMetricEvidenceV7`；nullable 字段必须显式写 `null`，数组必须显式写 `[]` 或实际元素，不得通过省略字段表达空值。不得按未列字段默认同名映射，也不得改名为 `counts`、`partition`、`period`、`source_file` 或 `line_number`。
- `summary` 的七个计数、`daily_summary[].date/value/aggregation/point_count`、`points[].star_at/end_at/included_in_calculation/exclusion_reason/source_file_id/source_line`、`sources[].period_minutes/volume/row_count` 和全部 `data_errors[]` 均 required，必须真实返回；空数组也必须显式返回 `[]`。
- `metric.unit_code` required 并与 active result 行冻结值严格一致，只能直接来自 evidence 文件；缺失、非法或不一致均为 `schema_invalid`。不得从 evidence 的 `display_unit`、指标名、result 行或当前配置推导。`display_unit` 仅展示。evidence `metric.additional_tags[]` 为 required/non-null 数组，四个子字段 `tag_id/code/name` 为 required/non-null，`color` 为 required/nullable 且仅允许显式 null 或 `#RRGGBB`；逐字段投影以 `contracts/kpi-v7-api.md` §5.10.1 为准。
- result 行必须携带 intended `evidence_id`，required、非空、非 `null`；即便 evidence 文件缺失、损坏、schema 无效或不可读，该 ID 也保留在 result 和 `424 KpiEvidenceUnavailableV7.detail.evidence_id` 中，不得置空或替换。
- 合法空窗口仍须生成可校验的 `<evidence_id>.json`，其中 `points = []`、`empty_state = no_points`；API 返回 `200` 和 `empty_state`，不得把无点误判为不可用。
- 路径 `metric_result_id` 无法在 active result 中定位时返回 `404 kpi_metric_result_not_found`，此时不打开 evidence 文件。result 行存在但对应文件缺失、损坏（包括 JSON/Schema 无效或校验失败）或不可读时返回 `424 kpi_evidence_unavailable`；result 行自身缺少 required intended `evidence_id` 属于 result 完整性错误，返回 `500 kpi_result_manifest_mismatch`。
- `424 KpiEvidenceUnavailableV7` 必须包含稳定 `reason`、`retryable`、`recovery_hint`、`task_id`、`generation_id`、intended `evidence_id`、`result_id` 和 required `object_key`，不得返回部分 evidence DTO。单个证据不可用不得使 summary/result 首屏失败。

## 7. 数据库持久化边界

### 7.1 v7 长期资产

v7 持久化边界共 11 张表：9 张配置表 + `kpi_v7_idempotency_records` + `kpi_v7_task_publication_states`。不得将“九张配置表”误写成 v7 全部只有九张。

九张配置表为：

- `kpi_v7_measurement_units`
- `kpi_v7_measurement_objects`
- `kpi_v7_metric_definitions`
- `kpi_v7_metric_bindings`
- `kpi_v7_tag_definitions`
- `kpi_v7_metric_tags`
- `kpi_v7_baselines`
- `kpi_v7_baseline_revisions`
- `kpi_v7_config_audits`

`kpi_v7_idempotency_records` 是第 10 张 v7 表，保存已成功写请求的可复用响应，不保存任务 KPI 结果。字段固定为：

| 字段 | 约束 |
| --- | --- |
| `id` | string 主键 |
| `actor` | required、non-null string |
| `idempotency_operation` | required、non-null string，用户操作使用 OpenAPI `operationId` |
| `idempotency_key` | required、non-null string |
| `request_fingerprint` | required、64 位小写十六进制 SHA-256 |
| `response_status` | required integer，仅记录首次成功状态 |
| `response_snapshot` | required JSON，保存可原样重放的具名成功响应快照 |
| `created_at` | required UTC |
| `expires_at` | required UTC，精确等于 `created_at + 30 * 24h` |

唯一键固定为 `(actor, idempotency_operation, idempotency_key)`。时间 `>= expires_at` 后记录立即失去复用资格，即使尚未被物理删除也必须视为未命中；同一 key 可重新占用并创建新记录。清理 owner 固定为 T006 配置写服务中的有界维护方法，只允许由显式维护调用触发，普通读请求和普通写请求不得顺手物理删除；清理必须在短事务内按 `expires_at` 分批删除，并在删除前复核记录仍已过期。并发写入由唯一键和单事务约束保证只有一个请求能创建记录，其余请求读取并复用该记录。

### 7.2 任务发布状态投影

`kpi_v7_task_publication_states` 是第 11 张 v7 表，也是任务级文件发布状态的数据库投影和恢复索引，不是 KPI 结果存储。文件系统中的 `publish-intent.json`、`current.json` 和 `publish-commit.json` 仍是发布权威；数据库不得用于替代或推导发布是否成功。字段固定为：

| 字段 | 约束 |
| --- | --- |
| `task_id` | 主键；既有任务业务主键 |
| `snapshot_schema_version` | required、non-null string，v7 固定由发布产物冻结 |
| `publish_state` | required enum：`not_started/publishing/committed/completed/failed/uncertain` |
| `publish_epoch` | required、非负整数；每次新发布事务单调递增 |
| `current_generation_id` | nullable string；仅为已提交 current 的投影 |
| `intent_transaction_id` | nullable string；仅记录当前未收敛发布意图 |
| `last_commit_transaction_id` | nullable string；仅记录最近一次已提交事务 |
| `last_committed_at` | nullable UTC |
| `updated_at` | required UTC |

- 发布者固定先持有任务文件锁，再在单任务 DB 状态事务中更新投影；不得反向等待。
- 文件系统关闭并证明 committed 后，数据库允许幂等推进为 `committed`。`ready`、`partial`、`empty`、`unjudgeable` 都是可提交状态。`partial` 必须暴露 `partial_source_errors` 或 `configuration_conflict`，`unjudgeable` 必须暴露 `no_valid_start_time` 或 `configuration_conflict`；两者都不得因结果状态本身被改成 `data_error` 或 `failed`。任务 `completed` 还必须同时满足：`current.json` 原子替换及 `kpi/` 目录 `fsync` 成功、`publish-commit.json` 文件及目录已持久化并 `fsync`、current 与 commit 能互相证明、任务状态 DB 写入成功。
- 发布首次失败返回 `409 kpi_result_not_ready`；发布状态无法唯一证明时返回 `500 kpi_publish_state_uncertain`。旧 current 存在时必须保留完整旧结果，任一情况下都不得把 `partial`/`unjudgeable` 的合法结果误报为 `data_error`。
- 数据库投影落后或写入失败不得回滚已 committed 的文件系统，但任务保持未 `completed`；恢复时以文件系统事务 ID 和 epoch 为准前向修复投影，且在 same-task DB 事务内复核当前 active `(task_id, run_id, run_epoch)`，旧 run 的延迟写入必须 no-op。
- 数据库投影不得保存 result 行、summary、证据、原始点、文件内容或 shard 索引。

### 7.3 明确不进入数据库

- 任务 KPI summary、result 行、分组计数和需要处理列表；
- 日聚合、3 天趋势、原始点、有效/异常证据点、来源行号和证据索引；
- generation 文件、结果 shard、发布锁、读取 lease 或 KPI 结果文件索引；仅允许 7.2 的任务级发布状态投影；
- 旧任务结果回填、v5/v6 任务结果双读缓存或团队关注关系。

### 7.4 保留的非 v7 资产

以下表和资产保留，不得随 v7 重构删除或替换。v7 KPI 配置/结果不得把它们当作 KPI 存储；既有任务生命周期、普通规则执行、清理作业和 `schema_migrations` 版本记录更新不受此限制。

- 任务与普通规则：`tasks`、`task_rule_results`、`rule_states`、`task_rule_scope_snapshots`、`task_rule_scope_items`
- KPI 规则归属：`kpi_rule_assignment_states`、`kpi_rule_network_assignments`、`kpi_rule_assignment_global_state`、`kpi_rule_assignment_audits`
- 台账：`inventory_devices`、`inventory_observations`、`inventory_parse_results`、`inventory_change_audits`
- 认证：`auth_users`、`auth_sessions`
- Schema 与清理元数据：`task_data_purge_jobs`、`schema_migrations`

上述四张普通规则归属表继续保留，但不进入 v7 KPI DTO、selector、基线键或结果文件模型；其管理和查询 API 迁移到 `/api/v2/rule-network-assignments`，不得以删除 KPI 路由为理由删除表。`task_data_purge_jobs` 是保留的既有任务清理元数据表，不计入上述 11 张 v7 表。

### 7.5 completed purge fence 与 run/epoch

`task_data_purge_jobs` 为 v7 KPI retention 提供持久化 completed purge fence。KPI retention 固定使用 `job_kind="kpi_v7"`；整任务逻辑删除继续使用独立的 `job_kind="task_data"`。fence 逻辑键固定为 `(task_id, run_id, run_epoch, job_kind)`，不得以“同一 task_id 存在任意 job”代替。

该表至少为 v7 新语义提供以下 required 字段；其余既有字段保持不变：

| 字段 | 约束 |
| --- | --- |
| `run_id` | required、non-null string；创建 job 时的任务运行身份 |
| `run_epoch` | required、non-negative integer；同一 `task_id` 每次新 run 严格递增 |
| `job_kind` | required；KPI retention 固定 `kpi_v7`，整任务逻辑删除固定 `task_data` |
| `status` | required；只有 `completed` 可参与 completed fence |
| `completed_at` | nullable UTC；与 `status=completed` 同时 required、非 `null` |

- completed fence 只接受精确满足 `task_id + run_id + run_epoch + job_kind="kpi_v7"`、`status="completed"` 且 `completed_at != null` 的记录。pending、running、failed、run/epoch 不匹配或其他 `job_kind` 均不是 fence；`410 scene_cleaned` 还必须同时证明 `output/<task_id>/kpi/` 不存在。
- 同一 `task_id` 的新 run 必须在任务生命周期事务中分配新的 `run_id` 和严格更大的 `run_epoch`，并以 `(task_id, run_id, run_epoch)` 作为 active run 身份。新 run 可以清除 active 判定并越过旧 `kpi_v7` completed fence 启动；旧 fence 保留为历史记录，不物理删除或改写为新 run。
- 新 run 在首次成功发布前没有 current，读取仍返回 `409 kpi_result_not_ready`，不得继承旧 run 的 `scene_cleaned`。旧 run 在 staging、generation、marker、current、任务状态或启动回填的每次写入前都必须复核 active run tuple；失去 active 身份后只能 no-op/fail-closed，不得恢复旧现场或回填到新 run。
- 启动回填只能接受与 active run 的 `run_id`、`run_epoch` 完全一致的现场。旧 run 残留的目录、marker 或数据库投影不得被新 run 当作自身现场复用。
- 跨 run 越过规则只适用于 `job_kind="kpi_v7"`。`job_kind="task_data"` 的整任务逻辑删除 fence 仍是终止性保护，普通重跑不得越过或触发残留现场自动复活。

## 8. 旧数据结构与 API 处置

### 8.1 明确删除 allowlist

以下表只允许在 v7 新链路、结果发布、清理和不依赖旧表的集成测试通过后，按逐表常量 allowlist DROP：

```text
kpi_measurement_resources
kpi_measurement_bindings
kpi_measurement_derived
kpi_metric_maintenance_configs
kpi_metric_maintenance_audits
kpi_v6_measurement_resources
kpi_v6_measurement_units
kpi_v6_measurement_bindings
kpi_v6_measurement_derived
kpi_v6_metric_maintenance_configs
kpi_team_focus_revisions
kpi_team_focus_items
kpi_legacy_recovery_audits
kpi_pending_attributions
kpi_maintenance_operations
task_kpi_scope_snapshots
task_kpi_scope_items
task_kpi_metric_results_v6
task_kpi_metric_daily_aggregates_v6
task_kpi_points
task_kpi_points_v6
task_kpi_point_generations
task_kpi_point_files
task_kpi_point_generation_locks
task_kpi_point_read_leases
```

- 禁止使用 `%kpi%`、`kpi_*` 或表名前缀自动删除。
- allowlist 之外的现有表一律保留，不得因名称含 `kpi`、路由删除或升级初始化而删除。
- 不导出旧 KPI 配置、团队关注、任务结果、日聚合或原始点，也不回填 v7。
- 初始化 v7 时不得重新创建任何已废弃 v5/v6 KPI 表或迁移函数。
- 删除前只记录保留资产 inventory 的计数和摘要，用于确认非 KPI 资产未被误删；不建立旧 KPI 数据迁移副本。
- `schema_migrations` 不属于 25 张物理删除 allowlist，也不能被宽泛匹配删除。T053 不得修改或删除既有迁移记录；只允许在表删除 DDL 的同一事务内新增一条精确记录 `044_drop_legacy_kpi_tables_v7`。重复执行时必须先逐表检查状态并安全 no-op，保留资产 inventory 摘要必须与删除前一致。
- 删除旧表的同时必须删除旧 ORM 类；T053 需要验证二次 `init_db()` 和 `Base.metadata.create_all()` 都不会重新创建 allowlist 中的旧表。

### 8.2 旧 API

- 当前 OpenAPI 中旧 v2 KPI 为 5 paths / 5 operations、旧 v5 KPI 为 14 paths / 17 operations、旧 v6 KPI 为 18 paths / 20 operations，合计 37 paths / 42 operations。
- 其中 4 个 v6 `rule-network-assignments` paths / 4 operations 迁移到 `/api/v2/rule-network-assignments`；其余 33 paths / 38 operations 退役。
- v2 旧 KPI 任务指标与日健康派生接口属于上述退役集合，直接移除。
- 不保留 `410` 兼容层、代理、双写、双读或隐式重算。
- `/api/v7/kpi` 的 `410 scene_cleaned` 若存在，只表示当前任务 KPI 现场已清理，不是旧路径兼容层；旧路径本身不得注册。
- 旧任务没有 v7 snapshot 时，结果接口返回 `task_result_requires_rebuild`；打开页面不得触发全量重算。
- 新的 KPI 管理和结果统一使用 `/api/v7/kpi/...`；接口以 `docs/api/openapi.yaml` 为唯一权威。

## 9. 权限与审计

| 能力 | viewer | admin |
| --- | --- | --- |
| 读取测量单元、对象、指标定义/绑定、标签、基线、审计、任务结果和证据 | 允许 | 允许 |
| 修改测量单元名称/启停、对象、绑定、主行为、附加标签、标签分配 | 禁止 | 允许 |
| 编辑已有基线值并写入修订 | 禁止 | 允许 |
| 导入预置 CSV | 禁止 | 允许 |

- 只使用现有 `admin` / `viewer`，不新增角色、临时权限或独立维护角色。
- 所有公开 `/api/v7/kpi/...` 读写接口都要求已认证；无匿名公开 API。任务发现的 system actor 只是内部审计写者，不是公开 API 的认证例外。
- `spec.md` / `plan.md` 所述既有维护写能力在 v7 只映射到 `admin`；`viewer` 始终只读。
- 未授权写必须返回稳定 `403`，且不得产生部分业务写入、部分审计或幂等响应；403 也不得消费或缓存 `Idempotency-Key`。
- 仅已认证且成功提交的用户/导入写操作写配置审计，记录 actor、source、request_id、before_snapshot/after_snapshot、idempotency_operation、request_fingerprint、response_status/response_snapshot；`POST /imports` 与 `POST /tags` 缺少 `Idempotency-Key` 时仍写审计，但 idempotency_key 为 null 且不创建可复用幂等记录；仅这两个端点收到合法 Header 时，才保存可复用幂等响应。基线值修改额外写入基线修订。
- system audit 只由任务发现服务在内部任务事务中写入，固定 `actor=system:kpi-discovery`、`source=system`、`request_id=task:<task_id>:<run_id>`、`idempotency_operation=kpi_discovery_upsert`、`idempotency_key=null`、`response_status=null`、`response_snapshot=null`；其请求指纹不创建、不占用也不遮蔽用户幂等作用域。

## 10. 必须验证的不变量

实现前至少要覆盖以下数据模型断言：

1. `kpi_v7_measurement_units` 初始化后且只能存在 `pod_metric_unit` / `container_metric_unit` 两行，类型分别为 `POD` / `CONTAINER`。
2. v7 表、DTO、路径、selector 和 baseline 键均不存在 `network_element_type`。
3. 同一个 `metric_definition_id` 可以绑定 Pod 和 Container，但绑定身份仍包含测量单元、对象和指标定义。
4. 同一 `(measurement_unit_id, object_key, metric_definition_id)` 只能有一条 confirmed 有效绑定。
5. 只有 `cpu_guard` 指标可有基线；内存、成功率、失败数和仅展示不得建立基线。
6. 空版本写入后为 `UNVERSIONED`，展示为“未标注版本”，且不产生两个逻辑基线。
7. 基线唯一键严格为 `version_key + measurement_unit_id + object_key + metric_definition_id`。
8. `team_focus` 是普通附加标签；存在分配时不能删除，可改名、改说明和停用。
9. 预置 CSV 三列基础数据不会猜测主行为或附加标签；相同键相同值重复幂等，冲突重复被拒绝。
10. generation 必含 `manifest.json`、`config-snapshot.json`、`summary.json`、`result.json`、`result-shards/`、`result-index/`、`evidence/`，首屏不读 evidence。
11. 空证据窗口返回 `200 + empty_state` 且 `points=[]`；缺失/损坏/不可读才返回 `424`。
12. `ready`、`partial`、`empty`、`unjudgeable` 均可成功发布；`partial` 必须为 `partial_source_errors` 或 `configuration_conflict`，`unjudgeable` 必须为 `no_valid_start_time` 或 `configuration_conflict`，且两者都不得改写为 `data_error`。snapshot 发布失败时旧 current 可读；首次发布失败返回 `409 kpi_result_not_ready`，发布状态无法唯一证明时返回 `500 kpi_publish_state_uncertain`，不得形成 completed 假结果。
13. KPI 清理只删除 `output/<task_id>/kpi/`，不删除 `uploads/<task_id>/`；completed fence 必须绑定精确 `task_id + run_id + run_epoch + job_kind="kpi_v7"`，任意 job 存在不得作为 fence。
14. 旧 allowlist 表可删除，保留任务、规则归属、台账、认证、清理作业和 `schema_migrations` 资产的计数/摘要不变。
15. viewer 所有写请求 `403`，admin 写入成功并产生同事务审计。
16. 对象表没有持久化 `lifecycle_state`；对象 DTO 的 `display_name` required、非空白、非 `null`，状态按 `conflict > pending(candidate) > confirmed > ignored` 从绑定实时派生，且 `last_seen_at` 映射为 `latest_seen_at`。
17. 标签 `color` 只允许 null 或 `#RRGGBB`，并在配置快照、result.json TagRef 和 API DTO 三处一致；状态色映射固定为 `normal→pass`、`attention→fail`、`observe/no_baseline→warn`、`data_error→error`、`unjudgeable→skip`。
18. 绑定 `measurement_unit_id`、`object_key`、`metric_definition_id` 均 required、非空、非 `null`；`metric_id/metric_name_zh` 是 required 非空投影；未知指标先创建定义再创建 candidate binding；confirmed 身份不包含来源字段且不可修改；PATCH 不含任何身份字段。
19. 清空基线值按固定事务写入 `no_baseline`、递增 revision、修订、`value_change` 审计和编辑人/时间，且 `after_value = null`；状态、值、revision、修订、审计和编辑信息必须原子提交。
20. `Idempotency-Key` 缺失合法且只执行业务一次，不创建幂等记录；存在时幂等作用域为 `(actor, idempotency_operation, idempotency_key)`，同键同指纹 30 天内写次数为 1 并复用响应，同键异指纹分别返回 `kpi_idempotency_conflict` 或 `kpi_import_conflict`。失败、认证失败和 `403` 的审计数、幂等缓存数、key 消费数均为 0；只有 Header 存在但非法时才只执行一次请求校验并返回 `422`。
21. 旧 KPI API 共 37 paths / 42 operations；4 paths / 4 operations 迁移到 `/api/v2/rule-network-assignments`，剩余 33 paths / 38 operations 退役。
22. result 与 evidence 的 API 字段必须按 `contracts/kpi-v7-api.md` §5.9.1/§5.10.1 的显式矩阵完整投影；只允许 `result_id → metric_result_id`、`today.unit → today.daily_unit_code`、`baseline.value_percent → baseline.value` 三个别名，`status` 同名同义，未列字段不得默认投影；evidence intended `evidence_id` 在 `available=false` 和 `424` 中均保留。
23. system audit 固定 `actor=system:kpi-discovery/source=system/request_id=task:<task_id>:<run_id>/idempotency_operation=kpi_discovery_upsert/idempotency_key=null/response_status=null/response_snapshot=null`，其指纹不创建用户幂等缓存。
24. v7 表总数严格为 11：9 张配置表 + `kpi_v7_idempotency_records` + `kpi_v7_task_publication_states`；`task_data_purge_jobs` 和四张普通规则归属表不计入这 11 张。
25. 任务 `completed` 必须同时满足 current 原子替换、`kpi/` 目录 `fsync`、`publish-commit.json` 文件/目录 `fsync` 和任务状态 DB 写入成功；任一缺失都不得标记 completed。
26. 同一 `task_id` 的新 run 必须使用严格更大的 `run_epoch`，并可越过旧 `kpi_v7` completed fence 启动；旧 run 失去 active 身份后不得写 marker、current、generation、任务状态或回填现场。`job_kind="task_data"` fence 保持终止性。

### 10.1 SC-017 可验证字段与语义

- 对象 DTO：`display_name` required、非空白；`lifecycle_state` 优先级固定；`latest_seen_at` 来自存储 `last_seen_at`。
- 标签与状态展示：TagRef `color` 在配置快照、result row shard 和 API 三处一致；`status` 仍是唯一判定事实，`status_tone` 仅是前端按固定五态规则从 `status` 派生的展示值，不进入 API DTO 或结果文件。
- 绑定：身份三元组 required、非空、非 `null`；PATCH 只含 `expected_revision/state/change_reason`；confirmed 身份不可变，重复或投影不一致返回 `kpi_binding_identity_conflict`，身份改写返回 `kpi_binding_identity_immutable`。
- 基线：清空值必须在同一事务完成 `no_baseline`、revision、`after_value=null` 修订、`value_change` 审计及编辑人/时间更新。
- 结果与证据：result/evidence 全字段投影矩阵可逐字段核验；`unit_code` 是机器判定单位，`display_unit` 只展示；intended `evidence_id`、空窗口与 unavailable 语义可区分。`ready`/`partial`/`empty`/`unjudgeable` 都是合法发布状态，`partial`/`unjudgeable` 的状态原因必须符合固定组合，`data_error` 只是行或测量单元状态。

### 10.2 SC-018 可验证幂等语义

- `POST /imports` 与 `POST /tags`：同 key 同指纹只产生一次业务写和一次成功审计，后续请求复用相同状态码与完整 JSON 响应。
- 同 key 异指纹：imports 返回 `409 kpi_import_conflict`，tags 返回 `409 kpi_idempotency_conflict`，不得追加业务写或审计。
- 导入成功只返回 `201 KpiImportResultV7` 且 `status=succeeded`；导入失败只返回 `400 kpi_import_invalid`、`409 kpi_import_conflict` 或 `413 kpi_import_too_large Error`，且审计数、缓存数、key 消费数均为 0。
- `403`、认证失败和 Header 非法均不消费 key、不创建幂等缓存且不写业务审计。Header 缺失仍正常执行业务一次，不创建幂等记录。
- 只有 Header 存在但非法时才在鉴权后、业务前返回 `422`，且只执行一次请求校验。
- system audit 固定字段不占用用户幂等作用域，不得使用、嵌套或复用用户 `Idempotency-Key`。

## 11. 进入实现前的契约落点

数据模型层不再保留产品未决问题。以下只属于 T001 契约冻结的实现落点，不得改变本文件的身份和存储语义：

- `docs/api/openapi.yaml` 采用 `/api/v7/kpi/...`，DTO 使用 `metric_definition_id`，不出现 `network_element_type`。
- `contracts/task-result-files.md` 采用本文件的 generation 文件集合和空证据返回语义。
- `contracts/kpi-v7-api.md` 与 OpenAPI 统一主行为稳定码、基线版本展示、权限、错误码和旧 API 移除策略。
- 具体不透明 ID 生成算法、路径 pattern 语法和 OpenAPI Schema 组织可在 T001 落点细化；结果文件字段、API 显式投影和本文件冻结语义不得改变，也不得引入旧结构兼容或第二套模型；`rule_version` 已冻结为 `7.0.1`。
