# KPI v7 API 契约（规划冻结）

> 状态：规划冻结；本文件是 T001 编写 `docs/api/openapi.yaml` 的输入，不代表接口已经实现。
>
> 权威来源：实现前必须先修改 `docs/api/openapi.yaml`，再生成 Pydantic Schema 与前端客户端。本文件不得作为手写请求路径、DTO 或客户端代码的依据。
>
> 适用范围：KPI 配置资产、KPI 任务结果与按需证据。OpenAPI 只能实现第 4 节列出的端点；普通规则归属不属于 KPI API。

## 1. 范围与不可变约束

- 所有 KPI 接口统一使用 `/api/v7/kpi/...` 前缀；本版本不新增导出 API、独立团队关注 API、维护操作 API 或旧接口代理。
- 普通规则归属不属于 v7 KPI，迁移到 `/api/v2/rule-network-assignments`；`kpi_rule_assignment_states`、`kpi_rule_network_assignments`、`kpi_rule_assignment_global_state`、`kpi_rule_assignment_audits` 四张资产表保留，但不进入任何 v7 KPI DTO、路径、筛选器或配置快照。
- 只支持固定的 `pod_metric_unit`、`container_metric_unit` 两类测量单元。不得通过 API、预置导入或任务发现创建第三类测量单元。
- `measurement_unit_id` 是跨任务稳定、全局唯一的测量单元身份；`measurement_unit_type` 只是测量单元属性，不作为路径段、复合身份或基线键。v7 KPI 路径、身份、DTO、selector、任务快照和基线唯一键均不包含 `network_element_type`。
- `metric_definition_id` 是跨测量单元共享的稳定全局指标定义。同一指标定义可以经多条 measurement binding 绑定到不同测量单元和对象，但定义本身只存在一份。
- 任务级 KPI 结果、日聚合和原始点只来自任务私有文件；本 API 不从 SQLite 读取 KPI 结果。
- 结果首屏只读取已发布快照；证据接口在用户打开单条下钻时读取最近 3 天、分卷 0，不重新扫描全部 CSV。
- 软删除优先：配置资产不得因任务清理而删除；本版本不提供测量单元、指标定义或核心基线的硬删除接口。
- `团队关注` 只是预置附加标签，不提供独立关注表、个人关注或 `/team-focus` 写接口。
- 不提供派生指标、指标级巡检启停、成功率重算或任意指标公式接口。
- 本轮 KPI 规则版本固定为 `7.0.1`；任务快照 `producer.rule_version` 和结果摘要中的 `rule_version` 必须一致。

## 2. 通用 HTTP 约定

### 2.1 编码、时间与字段

- JSON 字段使用 `snake_case`；时间为 UTC ISO 8601，字段以 `_at` 结尾。
- 日期、统计窗口按 `Asia/Shanghai` 自然日计算，并在 DTO 的 `timezone` 字段显式返回。
- 列表统一分页：`page` 默认 1；`page_size` 默认 10、最大 200；响应统一为 `items`、`page`、`page_size`、`total`。
- 资源详情直接返回资源 DTO，不包 `data` 信封。
- 文件路径只返回任务相对路径，不返回宿主机绝对路径。

### 2.2 身份与路径

- 测量单元全局业务键：`measurement_unit_id`。固定值为 `pod_metric_unit`、`container_metric_unit`；`measurement_unit_type` 只用于展示和筛选。
- 指标定义使用服务端稳定 ID：`metric_definition_id`；`metric_id` 是业务/来源标识，不作为全系统唯一 URL 键。一个 `metric_definition_id` 可被多个 `(measurement_unit_id, object_key)` 绑定。
- 绑定使用 `binding_id`；confirmed 绑定的业务身份固定为 `(measurement_unit_id, object_key, metric_definition_id)`。`source_column`、`source_path_patterns` 只是来源属性，不参与 confirmed 身份，也不得因来源属性变化复制第二条 confirmed 绑定。
- 所有绑定请求、响应、发现写入和审计快照中，`measurement_unit_id`、`object_key`、`metric_definition_id` 均必须 required、非空字符串、非 `null`；`metric_id` 与 `metric_name_zh` 是从所引用指标定义解析出的 required 非空投影。绑定 PATCH 不接受任何身份字段；confirmed 后三元组不可变。confirmed 身份重复或三元组与解析出的指标属性不一致返回 `409 kpi_binding_identity_conflict`。
- 任务发现遇到未知指标时，必须先自动创建 `pending` 且默认 `display_only` 的全局 metric definition，再创建 candidate binding；不得创建 `metric_definition_id=null` 的候选绑定，也不得自动确认该绑定。
- 任务结果行使用任务快照内唯一的 `metric_result_id`，且一条结果只对应一个测量单元、一个对象和一个指标定义；证据接口据此定位，不提供跨对象切换。
- 基线使用 `baseline_id`；其唯一业务身份严格为 `version + measurement_unit_id + object_key + metric_definition_id`，不包含 `network_element_type`。
- 版本字段在写入、筛选和快照前必须 `trim`；`null`、空字符串或仅空白统一规范化为 `UNVERSIONED`。API 字段返回规范值 `UNVERSIONED`，前端统一展示“未标注版本”；不得用 `null` 或空字符串参与基线唯一键。

### 2.3 写操作、revision 与幂等

- 所有 PATCH 必须携带 `expected_revision`；版本不一致返回 `409`，不得产生部分写入。成功写入后资源 `revision` 递增，响应返回最新完整资源。
- `Idempotency-Key` 只适用于 `POST /api/v7/kpi/imports`（`createKpiImportV7`）和 `POST /api/v7/kpi/tags`（`createKpiTagV7`）；其他端点不接受或解释该 Header。上述两个端点的 Header 可选：缺失时正常执行业务一次且不创建幂等记录、不缓存响应；存在时原值必须匹配 `[!-~]{1,255}`（1..255 个可见 ASCII 字符），原值直接使用，不 trim、不改写大小写、不做 Unicode 规范化或大小写折叠。
- Header 缺失合法，不报错，正常执行业务一次，不创建幂等记录、不缓存响应。只有 Header 存在但违反长度/字符约束时，才在鉴权后的业务执行前返回 `422 HTTPValidationError`。
- 上述 Header 非法 `422` 只执行一次请求校验，不进入业务、不自动重试、不写审计、不消费 key、不创建幂等记录，也不调用业务服务。Header 通过校验但权限拒绝时同样不进入业务。
- 幂等作用域固定为 `(actor, idempotency_operation, idempotency_key)`：`actor` 是已认证用户的稳定规范化用户名；`idempotency_operation` 固定使用 OpenAPI `operationId`；`idempotency_key` 使用原始 Header 值。system audit 不属于用户幂等作用域，不得复用、占用或遮蔽用户 key。
- 请求体指纹固定为 64 位小写十六进制 SHA-256。JSON 请求先按对应 OpenAPI Schema 校验，拒绝重复键；再保留字段存在性与显式 `null` 的区别，不合成缺省字段，递归按对象键排序、数组保持原顺序，以 UTF-8、无 BOM、紧凑分隔符序列化后计算 SHA-256。CSV multipart 请求先取 filename 的最后路径片段并做 Unicode NFC 规范化，再以规范 JSON `{filename,size_bytes,content_sha256}` 的同一序列化规则计算请求指纹；文件内容 SHA-256 覆盖原始上传字节。
- 成功幂等记录保留 30 天，从首次成功事务提交时间起算。保留期内同一作用域且指纹相同：不得重复业务写入或追加审计，必须复用首次成功状态的 HTTP 状态码与完整 JSON 响应体，并返回 `Idempotency-Replayed: true`；首次成功响应不返回该 Header 或返回 `Idempotency-Replayed: false`，二者语义等价。
- 保留期内同键异指纹：`POST /tags` 返回 `409 kpi_idempotency_conflict`；`POST /imports` 返回 `409 kpi_import_conflict`。冲突只调用 Header/指纹/幂等记录校验，不执行目标业务，不写审计、不消费 key、不覆盖首次缓存。不得跨 actor、operation 或 key 复用响应。
- 只有已认证且成功提交的写操作才写入业务审计和幂等结果。业务变更、revision 递增（如有）、审计记录与幂等响应快照必须在同一事务提交；提交失败时均不得可见。viewer/权限拒绝返回 `403 kpi_write_forbidden`，不写业务审计，也不消费或缓存 key。
- 任何失败响应（包括认证失败、导入 `400/409/413`、Header 非法 `422`、revision 冲突、业务校验失败和 `403`）均不消费 `Idempotency-Key`、不创建或更新幂等缓存、不写业务审计，只通过结构化日志和指标观测。调用方修复后可继续使用同一 key 和同一指纹重试；重试成功时仍只产生一次业务写入。同键同指纹成功重放不是失败，且不新增业务审计。
- 同一幂等作用域并发提交时由唯一约束串行化：一个请求执行写入，其余同指纹请求复用其提交结果；异指纹请求按上述冲突码失败，不得产生第二次业务写入。
- `change_reason` 对状态类、绑定类和基线写入必填；普通展示字段编辑可选。审计 DTO 只表达成功事实，不包含失败结果或错误码。

### 2.4 权限

当前角色模型只有 `admin` 和 `viewer`：

| 能力 | viewer | admin |
| --- | --- | --- |
| 查询测量单元、指标、绑定、标签、基线、审计、任务结果和证据 | 允许 | 允许 |
| 修改测量单元、指标标签、绑定状态、附加标签、基线 | 禁止 | 允许 |
| 导入预置数据 | 禁止 | 允许 |

- 所有 v7 KPI 操作要求已登录的 `viewer` 或 `admin`；无匿名读写。
- `viewer` 对所有资源只读；`admin` 可写。不得新增 KPI 维护角色、临时写权限或独立权限位。
- 未授权写返回 `403 kpi_write_forbidden`，不得产生业务写入、部分写入或审计记录。

### 2.5 错误格式

- 业务错误复用现有 `Error`：`{code, message, detail}`。
- 请求结构校验保留现有 FastAPI `422 HTTPValidationError` 形状，不新增第三套错误信封。
- 预置导入只有整批成功时返回 `201 KpiImportResultV7`，且 `status` 只能为 `succeeded`；成功 DTO 不存在失败态或部分成功态。UTF-8/CSV/表头/Schema/结构不合法返回 `400 kpi_import_invalid`，行级业务冲突或同资源键不同载荷返回 `409 kpi_import_conflict`，文件、行数或其他资源预算超限返回 `413 kpi_import_too_large`。失败体均为 `Error`，`detail` 使用具名 `KpiImportFailureDetailV7`。
- 标签创建成功返回 `201`；无响应体删除返回 `204`。所有失败都不写业务审计、不消费幂等 key、不缓存响应。

## 3. 枚举

### 3.1 配置枚举

| 名称 | 值 |
| --- | --- |
| `measurement_unit_type` | `pod_metric_unit`, `container_metric_unit` |
| `lifecycle_state`（测量单元/指标） | `pending`, `confirmed`, `conflict`, `ignored` |
| `binding_state` | `candidate`, `confirmed`, `conflict`, `ignored` |
| `primary_behavior` | `display_only`, `success_rate`, `failure_count`, `cpu_guard`, `memory_guard` |
| `tag_state` | `active`, `disabled` |
| `baseline_state` | `no_baseline`, `active` |
| `config_source` | `preset`, `import`, `discovered`, `manual` |
| `unit_code` | `percent`, `count`, `bytes`, `millicores`, `unknown` |

`unit_code` 是唯一机器判定单位，固定五值且不得扩展别名。`display_unit` 是可选的人类可读展示文本，例如 `%`、`次`、`B`、`m`；它不参与聚合、比较、阈值、delta 或任何判定。`display_unit` 不得传入判定函数，展示层不得从 `display_unit` 反推 `unit_code`。

主行为固定映射：

| code | 中文 | 判定语义 |
| --- | --- | --- |
| `display_only` | 仅展示 | 不因数值进入需处理 |
| `success_rate` | 成功率关注 | 直接读取成功率，当天最小值低于 100% 才关注；不重算 |
| `failure_count` | 失败数关注 | 当天有效点求和大于 0 才关注 |
| `cpu_guard` | CPU 看护 | 当天最大值严格大于冻结基线最大值才关注 |
| `memory_guard` | 内存看护 | 只展示 3 天趋势，不建基线、不进入需处理 |

### 3.2 结果枚举

| 名称 | 值 |
| --- | --- |
| `result_view` | `needs_attention`, `team_focus`, `all` |
| `KpiResultStatusV7` | `attention`, `normal`, `observe`, `no_baseline`, `unjudgeable`, `data_error` |
| `KpiResultStateV7` | `ready`, `partial`, `empty`, `unjudgeable` |
| `KpiStateReasonV7` | `no_matching_files`, `no_effective_points`, `no_valid_start_time`, `partial_source_errors`, `configuration_conflict` |
| `KpiMeasurementUnitRunStatusV7` | `ready`, `empty`, `skipped`, `unjudgeable`, `configuration_conflict`, `data_error` |
| `attention_group` | `cpu_baseline`, `success_rate`, `failure_count`, `data_error`, `unjudgeable`, `config_required` |
| `aggregation` | `max`, `min`, `sum`, `latest` |
| `evidence_empty_state` | `null`, `no_points` |
| `evidence_unavailable_reason` | `file_missing`, `file_corrupt`, `schema_invalid`, `read_failed` |
| `status_tone` | `pass`, `warn`, `fail`, `error`, `skip` |

`KpiStateReasonV7` 与 `KpiResultStateV7` 的允许组合固定为：`ready + null`、`partial + partial_source_errors/configuration_conflict`、`empty + no_matching_files/no_effective_points`、`unjudgeable + no_valid_start_time/configuration_conflict`。`KpiStateReasonV7` 除 `ready` 外不得为 `null`。

结果状态与发布语义固定为：

- `ready`、`partial`、`empty`、`unjudgeable` 都是可以成功发布的合法结果状态。generation 完整且 `current.json` 发布事务成功提交后，summary/metrics 必须返回 `200`，不得因 `partial` 或 `unjudgeable` 将发布判为失败。
- `partial` 存在配置冲突时 `state_reason` 必须为 `configuration_conflict`，否则必须为 `partial_source_errors`；`unjudgeable` 存在配置冲突时 `state_reason` 必须为 `configuration_conflict`，否则必须为 `no_valid_start_time`。
- `data_error` 只是 `KpiResultStatusV7` / `KpiMeasurementUnitRunStatusV7` 的行或测量单元状态，不是 `KpiResultStateV7` 的替代值；不得把 `partial` 或 `unjudgeable` 改写为 `data_error`。`partial` 内仍可同时存在 `data_error` 行或单元。

`status_tone` 只是展示层派生值，不新增也不改变 `KpiResultStatusV7` 业务枚举。固定映射为：`normal → pass`（绿色）、`attention → fail`（红色）、`observe → warn`（黄色）、`no_baseline → warn`（黄色）、`data_error → error`（灰色）、`unjudgeable → skip`（蓝色）。API DTO、前端和报告中必须使用同一映射；结果行 `status` 始终是唯一判定事实。

约定：

- `needs_attention` 视图和计数包含全部 `status` 为 `attention`、`unjudgeable` 或 `data_error` 的结果，完全不依赖 `team_focus` 标签；`normal`、`observe`、`no_baseline` 不进入该视图。
- `team_focus` 视图只筛选冻结结果中带 `code=team_focus` 附加标签的结果，包含这些结果的全部状态，不额外要求其进入 `needs_attention`。
- `all` 返回任务快照中的全部指标结果。
- 多个附加标签筛选使用 AND 语义；主行为标签和测量单元筛选为单选。
- `attention_group` 是查询筛选值，不是结果响应字段；对需处理结果必须恰有一个非空值，`needs_attention` 计数等于各派生分组计数之和。`data_error` 分组对应 `status=data_error`，UI 文案为“数据异常”；`status=observe` 表示仅展示或内存趋势，`no_baseline` 表示暂无 CPU 基线，二者均不进入需处理。
- `config_required` 是 `status=unjudgeable` 下的关注原因；不得新增独立结果状态或把配置缺失伪装成 `data_error`。

## 4. 端点清单

### 4.1 预置导入

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| POST | `/api/v7/kpi/imports` | `createKpiImportV7` | `multipart/form-data`：`file`；可选 `Idempotency-Key` | `201 KpiImportResultV7`（仅 `status=succeeded`）；业务失败 `400/409/413 Error` |

导入约束：

- 仅接受 UTF-8 CSV。表头必须包含 `资源id`、`中文描述`、`英文描述`；只允许额外出现 `主行为标签`、`附加标签`，其他列一律拒绝；`network_element_type` 明确禁止。

| 列名 | 必填 | 语义 |
| --- | --- | --- |
| `资源id` | 是 | 规范化后作为全局指标定义业务键 |
| `中文描述` | 是 | 指标中文名 |
| `英文描述` | 是 | 指标英文名 |
| `主行为标签` | 否 | 显式继承固定的主行为稳定码；缺省或空值不得猜测 |
| `附加标签` | 否 | 显式继承附加标签稳定码；缺省或空值不得猜测 |

- 可选列只有在有显式非空值时才生效。未识别的新指标默认 `display_only`、`pending`、无附加标签；三列基础数据不得根据名称、资源 ID 或相似度推断主行为或标签。
- 可选多值分隔符、大小上限、错误截断和 schema version 属于 T001 OpenAPI 实现细节，必须在 OpenAPI 中写死。
- 同一规范化资源键和相同规范化载荷重复出现时幂等，不重复创建定义或标签分配；同一资源键出现不同中文名、英文名、主行为或标签集合时为冲突重复，必须拒绝该冲突组并记录稳定错误，不得 last-write-wins。
- 导入不得覆盖已确认的测量单元名称、对象、绑定、主行为或附加标签；冲突进入待处理状态并保留来源。
- 导入只维护全局指标定义及显式附加标签分配，不创建测量单元、对象或 measurement binding；因此预置数据不会创建第三类测量单元。导入写入、标签分配和审计必须在同一事务内提交；失败行不得留下部分资产或部分标签分配。
- 导入是同步请求，不创建导入运行表或异步状态端点。整批导入采用原子提交：全部行成功才返回 `201 KpiImportResultV7.status=succeeded`；任一行失败则整批回滚，不写业务审计、不消费 key、不写幂等缓存，并按稳定语义返回 `Error`：`400 kpi_import_invalid` 表示 UTF-8、CSV、表头、Schema 或结构非法；`409 kpi_import_conflict` 表示行级业务冲突、未知主行为/标签、同资源键不同规范化载荷、已确认资产不可覆盖或同 key 异指纹；`413 kpi_import_too_large` 表示文件、行数或其他资源预算超限。失败 `detail` 必须是具名 `KpiImportFailureDetailV7`；不存在成功 DTO 的失败状态，不支持 `partial_success` 或把失败行留在配置中。
- 预置导入在通过认证、权限和请求校验后，业务失败响应只允许 `400 kpi_import_invalid`、`409 kpi_import_conflict`、`413 kpi_import_too_large`。`import_id` 只在整批成功响应中存在，用于关联本次成功审计；不提供后续查询。

### 4.2 测量单元与对象视图

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/measurement-units` | `listKpiMeasurementUnitsV7` | `search`、`measurement_unit_type`、`inspection_enabled`、分页 | `200 KpiMeasurementUnitPageV7` |
| GET | `/api/v7/kpi/measurement-units/{measurement_unit_id}` | `getKpiMeasurementUnitV7` | 路径参数 `measurement_unit_id` | `200 KpiMeasurementUnitV7` |
| PATCH | `/api/v7/kpi/measurement-units/{measurement_unit_id}` | `updateKpiMeasurementUnitV7` | `KpiMeasurementUnitPatchV7` | `200 KpiMeasurementUnitV7` |
| GET | `/api/v7/kpi/measurement-units/{measurement_unit_id}/objects` | `listKpiMeasurementObjectsV7` | 路径参数 `measurement_unit_id`；`search`、`lifecycle_state`、`tag_id`、分页 | `200 KpiMeasurementObjectPageV7` |

系统初始化后只能存在 `pod_metric_unit` 和 `container_metric_unit` 两条测量单元记录。对象不是独立顶层资产：对象视图由绑定和指标定义派生，只读，不提供对象 CRUD。“编辑对象”只能跳转/打开该对象的绑定配置。

### 4.3 指标定义

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/metrics` | `listKpiMetricDefinitionsV7` | `search`、`measurement_unit_id`、`primary_behavior`、`tag_ids`（可重复）、`lifecycle_state`、分页 | `200 KpiMetricDefinitionPageV7` |
| GET | `/api/v7/kpi/metrics/{metric_definition_id}` | `getKpiMetricDefinitionV7` | 路径参数 `metric_definition_id` | `200 KpiMetricDefinitionV7` |
| PATCH | `/api/v7/kpi/metrics/{metric_definition_id}` | `updateKpiMetricDefinitionV7` | `KpiMetricDefinitionPatchV7` | `200 KpiMetricDefinitionV7` |

指标定义由预置导入或任务发现创建，不提供任意手工新增/删除接口。`metric_definition_id` 跨测量单元共享；列表中的同一个定义通过 `measurement_units` 汇总所有绑定位置，不得为每个测量单元复制定义。`binding_count` 是全部绑定的数量，而不是测量单元数量。指标级巡检启停不提供；是否执行由启用的测量单元和已确认绑定决定。

### 4.4 测量绑定

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/measurement-bindings` | `listKpiMeasurementBindingsV7` | `measurement_unit_id`、`object_key`、`metric_definition_id`、`state`、`search`、分页 | `200 KpiMeasurementBindingPageV7` |
| GET | `/api/v7/kpi/measurement-bindings/{binding_id}` | `getKpiMeasurementBindingV7` | 路径参数 `binding_id` | `200 KpiMeasurementBindingV7` |
| PATCH | `/api/v7/kpi/measurement-bindings/{binding_id}` | `resolveKpiMeasurementBindingV7` | `KpiMeasurementBindingPatchV7` | `200 KpiMeasurementBindingV7` |

绑定把全局指标定义连接到某个测量单元内的对象；confirmed 身份严格为 `(measurement_unit_id, object_key, metric_definition_id)`，同一 `metric_definition_id` 可以出现在多个不同测量单元和对象的绑定中。`source_column` 与 `source_path_patterns` 仅记录来源映射和诊断信息，不属于 confirmed 身份。绑定 PATCH 只用于确认、忽略或修正待处理映射；不改变原始来源文件事实，不提供批量覆盖。已确认绑定不能被任务发现自动改写。任务发现发现未知指标时，先创建 `pending` 且默认 `display_only` 的 metric definition，再登记 candidate binding；新增绑定只能通过任务发现或明确的后续独立契约产生，预置导入不创建绑定。

- 绑定的 `measurement_unit_id`、`object_key`、`metric_definition_id` 在所有状态（`candidate/confirmed/conflict/ignored`）都必须 required、非空、非 `null`。不允许用 `null` 表示“待归属”；未知指标必须先创建定义。`metric_id` 与 `metric_name_zh` 必须从该定义解析为 required 非空投影，不得由客户端另行改写。
- candidate/conflict 记录在确认前必须校验 `metric_definition_id` 与解析出的 `metric_id`、`metric_name_zh` 一致。确认或任何更新操作重复了同一 confirmed 三元组，或同一请求内的身份与指标投影不一致，返回 `409 kpi_binding_identity_conflict`。
- confirmed 绑定的身份三元组不可变。`KpiMeasurementBindingPatchV7` 只接受 `expected_revision/state/change_reason`，不包含 `measurement_unit_id`、`object_key`、`metric_definition_id`、`metric_id`、`metric_name_zh` 或任何来源身份字段；尝试提交这些字段按 `422 HTTPValidationError` 拒绝。服务端业务校验发现身份变更返回 `409 kpi_binding_identity_immutable`。

### 4.5 标签字典

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/tags` | `listKpiTagsV7` | `state`、`search`、分页 | `200 KpiTagPageV7` |
| POST | `/api/v7/kpi/tags` | `createKpiTagV7` | `KpiTagCreateV7` + 可选 `Idempotency-Key` | `201 KpiTagV7` |
| PATCH | `/api/v7/kpi/tags/{tag_id}` | `updateKpiTagV7` | `KpiTagPatchV7` | `200 KpiTagV7` |
| DELETE | `/api/v7/kpi/tags/{tag_id}` | `deleteKpiTagV7` | 路径参数 `tag_id`；无请求体 | `204` |

- `POST` 只创建 `auxiliary` 标签，不能创建主行为标签。
- 五个主行为定义由系统内置、只读、不可删除，也不得修改判定语义；指标当前主行为通过指标 PATCH 在固定枚举内分配。
- `team_focus` 是普通预置附加标签，`code` 固定为 `team_focus`；名称、说明和启停可编辑。它是普通标签，不是受保护标签，也不存在独立关注关系。
- 任何附加标签被当前指标使用时，`DELETE` 返回 `409 kpi_tag_in_use`；可先停用或解除分配。未被使用时允许删除并写审计。
- 停用标签保留已有分配；已发布任务继续使用冻结标签，标签改名、停用或删除不得改变历史结果和 `team_focus` 视图。

### 4.6 基线

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/baselines` | `listKpiBaselinesV7` | `version`、`measurement_unit_id`、`metric_definition_id`、`state`、`task_id`、`compare_version`、`search`、分页 | `200 KpiBaselinePageV7` |
| GET | `/api/v7/kpi/baselines/versions` | `listKpiBaselineVersionsV7` | 分页 | `200 KpiBaselineVersionPageV7` |
| GET | `/api/v7/kpi/baselines/{baseline_id}` | `getKpiBaselineV7` | `baseline_id`；可选 `task_id` | `200 KpiBaselineV7` |
| PATCH | `/api/v7/kpi/baselines/{baseline_id}` | `updateKpiBaselineV7` | `KpiBaselinePatchV7` | `200 KpiBaselineV7` |

- 基线只允许 PATCH `baseline_value` 和 `change_reason`，不接受 PATCH `state`；不允许新增唯一键、改版本、对象、指标或测量单元。`state` 由服务端按 `baseline_value` 是否为空派生：`null` 为 `no_baseline`，非 `null` 为 `active`。
- 基线唯一键严格为 `version + measurement_unit_id + object_key + metric_definition_id`，不包含 `network_element_type`。版本筛选与写入使用同一规范化规则；空版本查询和写入均为 `UNVERSIONED`。API 的 `version` 是持久化 `version_key` 的投影；API 的 `measurement_unit_type` 是持久化 `unit_type` 的投影（`POD→pod_metric_unit`、`CONTAINER→container_metric_unit`），两者都不构成额外身份。
- 当前只允许 CPU 看护建立基线；内存指标 PATCH 返回 `409 kpi_baseline_unsupported_metric`。
- `task_id` 只用于叠加“当前任务最大值、判定、冻结时间”等任务上下文，不改变基线资产的长期身份。
- `compare_version` 用于同唯一键的版本间基线对比；不支持跨测量单元或跨对象合并。

### 4.7 配置审计

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/audits` | `listKpiAuditsV7` | `entity_type`、`entity_id`、`action`、`actor`、`from_at`、`to_at`、分页 | `200 KpiAuditPageV7` |

审计只追加，不提供 POST、PATCH、DELETE。`entity_type` 固定覆盖 `measurement_unit`、`object`、`metric_definition`、`binding`、`tag`、`metric_tag`、`baseline`、`import`。用户/导入写操作只有已认证且成功提交才写入同一事务内的审计事件；viewer/权限拒绝和任何失败请求不写业务审计，只通过结构化日志和指标观测。

任务发现是唯一允许非用户 system audit 的内部写者。自动 upsert 对象、指标定义以及创建 candidate binding 时，每一类实际变更都写一条 system audit，`entity_type` 分别使用 `object`、`metric_definition`、`binding`。system audit 固定为 `actor=system:kpi-discovery`、`source=system`、`request_id=task:<task_id>:<run_id>`、`idempotency_operation=kpi_discovery_upsert`、`idempotency_key=null`、`response_status=null`、`response_snapshot=null`；`request_fingerprint` 是该次 canonical system payload 的 SHA-256。system audit 不进入用户幂等作用域，也不得使配置写操作消费用户 key。

### 4.8 任务结果与证据

| 方法 | 路径 | operationId | 请求 | 成功响应 |
| --- | --- | --- | --- | --- |
| GET | `/api/v7/kpi/tasks/{task_id}/summary` | `getKpiTaskSummaryV7` | `task_id`；`generation_id` 可选 | `200 KpiTaskSummaryV7` |
| GET | `/api/v7/kpi/tasks/{task_id}/metrics` | `listKpiTaskMetricsV7` | `task_id`；`generation_id` 可选；`view`、`search`、`measurement_unit_id`、`primary_behavior`、`tag_ids`、`attention_group`、`status`、分页 | `200 KpiMetricResultPageV7` |
| GET | `/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence` | `getKpiMetricEvidenceV7` | `task_id`、`metric_result_id`；`generation_id` 可选 | 窗口无点 `200 KpiMetricEvidenceV7 + empty_state`；文件不可用 `424` |

结果读取规则：

- `summary`、`metrics` 和 `evidence` 均接受可选 `generation_id`；省略时读取当前 `current.json`，返回的 `generation_id` 必须在后续列表/证据请求中回传。
- 请求的 `generation_id` 已不是当前代时返回 `409 kpi_result_generation_stale`，前端刷新摘要后重新请求，禁止混合两代结果。
- 任务记录存在但仍在生成、尚无已成功提交的 v7 `current.json` 时返回 `409 kpi_result_not_ready`；旧 v5/v6/v2 任务没有 v7 快照，或快照不是 `rule_version=7.0.1` 时返回 `409 task_result_requires_rebuild`。
- `ready`、`partial`、`empty`、`unjudgeable` 只要来自完整且已提交的 generation，summary/metrics 均正常返回 `200`；`partial`/`unjudgeable` 不得映射为 `409`、`data_error` 或隐藏为未完成。
- 任务现场已清理返回 `410 scene_cleaned`。
- 结果读取、发布、generation GC 或 KPI purge 的任务文件锁超时返回 `409 kpi_result_busy`；读锁等待上限 2 秒，写锁等待上限 30 秒。
- 读取边界固定：summary 只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引及至多 8 个 `result-shards/`/`result-index/` shard；evidence 只读 `current.json + result.json` 根索引、至多 1 个 lookup shard、至多 1 个 result row shard、`manifest.json` 和恰好 1 个目标 evidence。summary/metrics 首屏绝不读取 manifest、config-snapshot、evidence、CSV 或原始点。
- 任务 `completed` 必须同时满足：`current.json` 原子替换成功；`kpi/` 目录 `fsync` 成功；`publish-commit.json` 已持久化并完成文件及 `kpi/` 目录 `fsync`；任务状态 DB 写入成功。任一条件未满足都不得进入 `completed`。首次发布失败返回 `409 kpi_result_not_ready`（`detail.reason="publish_failed"`）；已有旧 current 时发布失败必须保留旧 current 和旧 generation，不得暴露半发布结果；发布状态无法唯一证明时返回 `500 kpi_publish_state_uncertain`。
- 证据窗口固定为任务最新有效 `StarTime` 所在自然日及之前两个自然日；不接受客户端扩大日期窗口。
- 采样周期固定按 `15m → 30m → 60m → 5m` 选择，永不读取 `1440m`；仅读取分卷 0。
- 证据文件可读但窗口内无点时返回 `200`、`points=[]`、`empty_state=no_points`，单条证据不可用不得使 summary/result 首屏失败。只有 evidence 文件缺失、损坏、schema 无效或不可读时返回 `424 kpi_evidence_unavailable`。

## 5. DTO

### 5.1 通用分页

| DTO | 字段 |
| --- | --- |
| `KpiPageV7` | `items: T[]`, `page: integer`, `page_size: integer`, `total: integer` |
| `KpiIdNameV7` | `id: string`, `name_zh: string`, `name_en: string` |
| `KpiMeasurementUnitRefV7` | `measurement_unit_id: string`, `name_zh: string`, `name_en: string`, `measurement_unit_type: measurement_unit_type` |
| `KpiTagRefV7` | `tag_id: string`, `code: string`, `name: string`, `color: string/null`（仅 `null` 或 `#RRGGBB`） |
| `KpiRevisionFieldsV7` | `revision: integer`, `created_at: string`, `updated_at: string` |
| `KpiMeasurementUnitPageV7` | `KpiPageV7<KpiMeasurementUnitV7>`，别名 |
| `KpiMeasurementObjectPageV7` | `KpiPageV7<KpiMeasurementObjectV7>`，别名 |
| `KpiMetricDefinitionPageV7` | `KpiPageV7<KpiMetricDefinitionV7>`，别名 |
| `KpiMeasurementBindingPageV7` | `KpiPageV7<KpiMeasurementBindingV7>`，别名 |
| `KpiTagPageV7` | `KpiPageV7<KpiTagV7>`，别名 |
| `KpiBaselinePageV7` | `KpiPageV7<KpiBaselineV7>`，别名 |
| `KpiBaselineVersionPageV7` | `KpiPageV7<KpiBaselineVersionV7>`，别名 |
| `KpiAuditPageV7` | `KpiPageV7<KpiAuditEventV7>`，别名 |

### 5.2 导入

`KpiImportCreateV7`（multipart 字段）：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `file` | binary | 是 | UTF-8 CSV；大小上限由 OpenAPI 声明 |

`KpiImportResultV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `import_id` | string | 本次同步导入的审计关联 ID |
| `filename` | string | 客户端文件名，仅展示，不作为路径 |
| `sha256` | string | 文件校验值 |
| `schema_version` | string | 预置数据格式版本 |
| `status` | `succeeded` | 仅表示整批成功。业务失败不得返回本 DTO，也不得出现 `failed` 值 |
| `counts` | `KpiImportCountsV7` | `total_rows`, `created_definitions`, `unchanged_definitions`, `created_tag_assignments`, `conflicts`, `ignored` |
| `errors` | `KpiImportErrorV7[]` | 最多返回配置行数和摘要，必须按 `error_limit` 截断 |
| `created_at` | string | UTC |
| `completed_at` | string | UTC |

`KpiImportCountsV7`：`total_rows: integer`, `created_definitions: integer`, `unchanged_definitions: integer`, `created_tag_assignments: integer`, `conflicts: integer`, `ignored: integer`，均 required 非负整数；成功时 `conflicts=0`。

`KpiImportErrorV7`：`row_number: integer/null`, `column: string/null`, `code: KpiImportErrorCodeV7`, `message: string`。`KpiImportErrorCodeV7` 固定为 `invalid_utf8`, `invalid_csv`, `invalid_header`, `schema_invalid`, `row_invalid`, `unknown_primary_behavior`, `unknown_tag`, `resource_conflict`, `resource_budget_exceeded`。同一资源键冲突重复使用稳定 `resource_conflict` code；不得只保留最后一行。

`KpiImportFailureDetailV7`（`400/409/413 Error.detail`）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `failure_kind` | `invalid/conflict/too_large` | 与 `400/409/413` 一一对应 |
| `filename` | string | 客户端文件名，仅展示 |
| `error_limit` | integer | 本次错误摘要上限 |
| `truncated` | boolean | 是否因上限截断 |
| `errors` | `KpiImportErrorV7[]` | 结构化错误摘要；`413` 可只返回资源预算错误 |

导入失败响应不包含 `import_id`，不写业务审计、不消费 `Idempotency-Key`、不写幂等缓存。由于失败请求不产生幂等记录，调用方可以修正请求内容后继续使用同一 key 重试；只有某次请求成功后，后续同 key 异指纹请求才按 `409 kpi_import_conflict` 拒绝，同 key 同指纹请求才复用首次成功响应。

### 5.3 测量单元

`KpiMeasurementUnitV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `measurement_unit_id` | string | 全局稳定 ID；固定为 `pod_metric_unit` 或 `container_metric_unit` |
| `measurement_unit_type` | `pod_metric_unit/container_metric_unit` | 测量单元类型 |
| `name_zh` | string | 中文名 |
| `name_en` | string | 英文名 |
| `inspection_enabled` | boolean | 唯一巡检启停粒度；只影响后续任务 |
| `metric_binding_count` | integer | 已绑定指标数 |
| `pending_binding_count` | integer | 待补充绑定数 |
| `conflict_binding_count` | integer | 冲突绑定数 |
| `revision` | integer | 乐观锁版本 |
| `created_at` | string | UTC |
| `updated_at` | string | UTC |

`KpiMeasurementUnitPatchV7`：

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `expected_revision` | integer | 是 | 必须等于当前 revision |
| `name_zh` | string | 否 | 不能通过任务发现自动覆盖 |
| `name_en` | string | 否 | 不能通过任务发现自动覆盖 |
| `inspection_enabled` | boolean | 否 | 只影响后续任务 |
| `change_reason` | string | 启停变更时必填 | 写入审计 |

`KpiMeasurementObjectV7`（只读派生 DTO）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `measurement_unit_id` | string | 所属测量单元 |
| `object_key` | string | 测量单元内部对象身份，不构成顶层配置键 |
| `display_name` | string | 对象展示名 |
| `binding_count` | integer | 绑定数 |
| `metric_count` | integer | 唯一指标数 |
| `additional_tags` | `KpiTagRefV7[]` | 绑定指标附加标签的只读聚合 |
| `lifecycle_state` | `pending/confirmed/conflict/ignored` | 对象状态由绑定状态派生 |
| `latest_seen_at` | string/null | 最近发现时间 |
| `origin_task_id` | string/null | 最近来源任务 |
| `origin_file` | string/null | 最近来源文件 |

`display_name` required、非空白、非 `null`，不得用 `object_key` 的空值或空白替代。`lifecycle_state` 不持久化，按该对象全部绑定实时派生，固定优先级为 `conflict > pending（任意 candidate） > confirmed > ignored`。`latest_seen_at` 必须直接投影存储字段 `last_seen_at`（取该对象绑定的最新非空值），API 不得输出 `last_seen_at` 别名。`origin_task_id/origin_file` 取与 `latest_seen_at` 对应的最近来源；完全无绑定的对象不得出现在对象视图。

### 5.4 指标定义

`KpiMetricDefinitionV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `metric_definition_id` | string | 服务端稳定身份 |
| `metric_id` | string | 来源指标业务 ID |
| `name_zh` | string | 中文名 |
| `name_en` | string | 英文名 |
| `unit_code` | `unit_code` | 机器判定单位；required，未知时显式 `unknown` |
| `display_unit` | string/null | 仅展示，例如 `%`、`次`、`B`、`m`；不参与任何判定 |
| `primary_behavior` | `primary_behavior` | 固定主行为 |
| `primary_behavior_label` | string | 当前语言的只读展示文案 |
| `additional_tags` | `KpiTagRefV7[]` | 附加标签的完整只读展示；主行为只由 `primary_behavior` 表达 |
| `lifecycle_state` | `pending/confirmed/conflict/ignored` | 确认状态 |
| `source` | `preset/import/discovered/manual` | 来源 |
| `binding_count` | integer | 绑定总数 |
| `measurement_units` | `KpiMetricMeasurementUnitUsageV7[]` | 此全局定义当前绑定的测量单元汇总；同一测量单元只出现一次 |
| `origin_task_id` | string/null | 诊断来源 |
| `origin_file` | string/null | 任务相对路径 |
| `revision` | integer | 乐观锁版本 |
| `created_at` | string | UTC |
| `updated_at` | string | UTC |

`KpiMetricMeasurementUnitUsageV7`：`measurement_unit_id: string`, `name_zh: string`, `name_en: string`, `measurement_unit_type: measurement_unit_type`, `binding_count: integer`。同一 `metric_definition_id` 可通过多个该 DTO 实例表达跨测量单元绑定。

`KpiMetricDefinitionPatchV7`：

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `expected_revision` | integer | 是 | 必须等于当前 revision |
| `name_zh` | string | 否 | 修改后写审计 |
| `name_en` | string | 否 | 修改后写审计 |
| `unit_code` | `unit_code` | 否 | 修改后写审计；只影响后续任务判定 |
| `display_unit` | string/null | 否 | 仅修改展示文本，不改变判定单位 |
| `primary_behavior` | `primary_behavior` | 否 | 只能填系统固定枚举 |
| `tag_ids` | string[] | 否 | 全量替换附加标签；主行为不在该数组 |
| `lifecycle_state` | `confirmed/ignored` | 否 | 只允许从 `pending/conflict` 转入 |
| `change_reason` | string | 状态或主行为变更时必填 | 写入审计 |

主行为标签和附加标签变更只影响配置读取及后续任务；已发布任务使用其冻结快照，不触发自动重算。

### 5.5 测量绑定

`KpiMeasurementBindingCreateV7`（系统发现写入 DTO；不新增公开创建端点）：

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `measurement_unit_id` | string | 是 | 非空、非 `null`；只能是固定两个测量单元之一 |
| `object_key` | string | 是 | 非空、非 `null`；在该测量单元内稳定 |
| `metric_definition_id` | string | 是 | 非空、非 `null`；必须是已存在或同一事务先创建的指标定义 |
| `source_column` | string | 是 | CSV 原始字段名 |
| `source_column_key` | string | 是 | 匹配用规范化字段名 |
| `source_path_patterns` | string[] | 是 | 可为空数组，不得为 `null` |
| `source` | `preset/import/discovered/manual` | 是 | 来源 |
| `origin_task_id` | string/null | 否 | 软溯源 |
| `origin_file` | string/null | 否 | 任务相对路径 |
| `latest_seen_at` | string/null | 否 | 最近发现时间 |

创建时服务端必须解析 `metric_definition_id` 对应的 `metric_id` 与 `metric_name_zh`，并校验二者非空；请求不得另行提交或覆盖这两项。create/update 均须校验完整 confirmed 身份 `(measurement_unit_id, object_key, metric_definition_id)` 与解析出的指标投影一致。

`KpiMeasurementBindingV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `binding_id` | string | 绑定 ID |
| `measurement_unit_id` | string | 测量单元；required、非空、非 `null` |
| `measurement_unit_name` | string | 测量单元中文名 |
| `measurement_unit_type` | `measurement_unit_type` | Pod/Container |
| `object_key` | string | 对象内部身份；required、非空、非 `null` |
| `metric_definition_id` | string | 已归属指标定义；required、非空、非 `null` |
| `metric_id` | string | 指标业务 ID；required、非空、非 `null` |
| `metric_name_zh` | string | 指标中文名；required、非空白、非 `null` |
| `source_column` | string | CSV 原始字段名，保持原样 |
| `source_column_key` | string | 匹配用规范化字段名，仅用于诊断与冲突检测，不参与 confirmed 身份 |
| `source_path_patterns` | string[] | 路径粗筛规则，仅作为来源属性，不参与 confirmed 身份 |
| `unit_code` | `unit_code` | 机器判定单位；required |
| `display_unit` | string/null | 仅展示，不参与判定 |
| `state` | `candidate/confirmed/conflict/ignored` | 绑定状态 |
| `source` | `preset/import/discovered/manual` | 来源 |
| `origin_task_id` | string/null | 来源任务 |
| `origin_file` | string/null | 任务相对路径 |
| `latest_seen_at` | string/null | 最近发现 |
| `diagnostic` | string/null | 冲突原因/恢复建议，不含敏感本机路径 |
| `revision` | integer | 乐观锁版本 |
| `created_at` | string | UTC |
| `updated_at` | string | UTC |

`KpiMeasurementBindingPatchV7`：

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `expected_revision` | integer | 是 | 必须等于当前 revision |
| `state` | `confirmed/ignored` | 是 | 只允许 candidate/conflict 转入 |
| `change_reason` | string | 是 | 写入审计 |

PATCH 不得包含 `binding_id`、`measurement_unit_id`、`object_key`、`metric_definition_id`、`metric_id`、`metric_name_zh`、`source_column`、`source_column_key`、`source_path_patterns`、`unit_code` 或 `display_unit`。confirmed 绑定的身份三元组不可新增、删除、替换或置空；请求携带身份字段按 `422 HTTPValidationError` 拒绝，服务端发现身份变更按 `409 kpi_binding_identity_immutable` 拒绝。

同一 `metric_definition_id` 绑定到多个测量单元或对象时，每个位置必须有独立 `binding_id`；不得把测量单元或对象写入指标定义的全局身份。同一 `(measurement_unit_id, object_key, metric_definition_id)` 最多只能有一条 `confirmed` 有效绑定，candidate、conflict 记录仅用于待处理展示。confirmed 身份重复或身份三元组与指标投影不一致统一返回 `409 kpi_binding_identity_conflict`；`source_column`、`source_path_patterns` 的差异不改变该唯一键。

### 5.6 标签

`KpiTagV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `tag_id` | string | 稳定标签 ID |
| `code` | string | 稳定代码；预置附加标签使用固定代码 |
| `name` | string | 展示名称 |
| `description` | string/null | 说明 |
| `color` | string/null | 仅允许 `null` 或 `#RRGGBB`；进入 DTO、配置快照和 result.json TagRef |
| `state` | `active/disabled` | 是否提供新分配和筛选入口 |
| `sort_order` | integer | 展示排序 |
| `usage_count` | integer | 当前指标定义使用数 |
| `revision` | integer | 乐观锁版本 |
| `created_at` | string | UTC |
| `updated_at` | string | UTC |

`KpiTagCreateV7`：`name: string`, `description: string/null`, `color: string/null`, `state: active/disabled`, `sort_order: integer`。`color` 仅允许 `null` 或匹配 `^#[0-9A-Fa-f]{6}$` 的 `#RRGGBB`。标签字典只创建附加标签，并生成稳定 `tag_id/code`。

`KpiTagPatchV7`：`expected_revision: integer`, `name?: string`, `description?: string/null`, `color?: string/null`, `state?: active/disabled`, `sort_order?: integer`, `change_reason?: string`。`color` 仅允许 `null` 或匹配 `^#[0-9A-Fa-f]{6}$` 的 `#RRGGBB`。出现 `state` 时 `change_reason` 必填；只编辑名称/说明/颜色/排序时可选。禁止修改 `code`。

### 5.7 基线

`KpiBaselineV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `baseline_id` | string | 稳定 ID |
| `version` | string | 规范化版本键，例如 `V1`；空值统一返回 `UNVERSIONED`，前端展示“未标注版本” |
| `measurement_unit_id` | string | 测量单元 |
| `measurement_unit_name` | string | 中文名 |
| `measurement_unit_type` | `pod_metric_unit/container_metric_unit` | 单元类型 |
| `object_key` | string | 对象身份 |
| `metric_definition_id` | string | 指标定义 |
| `metric_id` | string | 指标业务 ID |
| `metric_name_zh` | string | 指标中文名 |
| `primary_behavior` | `cpu_guard` | 当前基线只支持 CPU |
| `baseline_value` | number/null | 百分比原值，精确到三位小数；null 表示暂无基线 |
| `unit_code` | `percent` | 当前基线唯一的机器判定单位 |
| `display_unit` | string | 当前固定展示为 `%`；仅用于展示 |
| `state` | `no_baseline/active` | 基线状态；`no_baseline` 时值必须为空 |
| `source` | `preset/import/discovered/manual` | 来源 |
| `first_seen_task_id` | string/null | 首次发现任务，仅诊断 |
| `first_seen_at` | string/null | 首次发现时间 |
| `last_edited_by` | string/null | 最近编辑人 |
| `last_edited_at` | string/null | 最近编辑时间 |
| `revision` | integer | 乐观锁版本 |
| `task_context` | `KpiBaselineTaskContextV7/null` | 可选任务叠加 |
| `comparison` | `KpiBaselineComparisonV7/null` | 可选版本比较 |
| `created_at` | string | UTC |
| `updated_at` | string | UTC |

`KpiBaselineTaskContextV7`：`task_id: string`, `task_max_value: number/null`, `assessment: KpiResultStatusV7`, `frozen_at: string/null`。

`KpiBaselineComparisonV7`：`compare_version: string`, `compare_baseline_value: number/null`, `delta: number/null`, `compare_state: string`。以上均为 required 字段，仅允许外层 `task_context` / `comparison` 整体为 `null`。

`KpiBaselinePatchV7`：

| 字段 | 类型 | 必填 | 约束 |
| --- | --- | --- | --- |
| `expected_revision` | integer | 是 | 必须等于当前 revision |
| `baseline_value` | number/null | 是 | 0..100，三位小数；`null` 表示清除为 `no_baseline`；内存指标禁止 |
| `change_reason` | string | 是 | 写入基线审计 |

补丁不接受 `state`；服务端根据 `baseline_value` 派生 `active/no_baseline`，并保证 `active` 有值、`no_baseline` 为空。

`KpiBaselineVersionV7`：`version: string`, `baseline_count: integer`, `no_baseline_count: integer`, `latest_updated_at: string`。

基线响应中的 `version` 一律是规范化后的非空字符串；唯一键、筛选和版本列表使用同一规范化结果，展示层不得把 `UNVERSIONED` 原样作为用户文案。

### 5.8 审计

`KpiAuditEventV7`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `audit_id` | string | 审计 ID |
| `entity_type` | `KpiAuditEntityTypeV7` | `measurement_unit/object/metric_definition/binding/tag/metric_tag/baseline/import` |
| `entity_id` | string | 资源 ID |
| `action` | `KpiAuditActionV7` | `create/update/delete/import/confirm/ignore/resolve_conflict/value_change` 稳定 code |
| `actor` | string | 已认证用户稳定用户名，或固定 `system:kpi-discovery` |
| `source` | `api/import/system` | 来源；UI 写请求按 `api` 记录 |
| `request_id` | string / required / non-null | 用户请求关联 ID；system audit 固定 `task:<task_id>:<run_id>`，不得为空 |
| `before` | `KpiAuditEntitySnapshotV7/null` | 具名实体快照 union；变更前快照，不含敏感路径 |
| `after` | `KpiAuditEntitySnapshotV7/null` | 具名实体快照 union；变更后快照，不含敏感路径 |
| `idempotency_operation` | string | 用户操作使用 OpenAPI `operationId`；system 固定 `kpi_discovery_upsert` |
| `idempotency_key` | string/null | 用户原始 `Idempotency-Key`；无幂等头或 system audit 为 `null` |
| `request_fingerprint` | string | canonical 请求/system payload 的 SHA-256，64 位小写十六进制 |
| `response_status` | integer/null | 用户首次成功响应的 HTTP 状态码；system audit 为 `null` |
| `response_snapshot` | `KpiAuditResponseSnapshotV7/null` | 具名成功响应快照；无响应体或 system audit 为 `null` |
| `change_reason` | string/null | 变更说明 |
| `created_at` | string | UTC |

`KpiAuditEntityTypeV7`、`KpiAuditActionV7` 为具名 enum。审计动作固定为 `create/update/delete/import/confirm/ignore/resolve_conflict/value_change`，不得使用 `created/updated/enabled/disabled/deleted/confirmed/ignored/conflict_resolved/value_changed/imported` 等别名。启停和普通字段编辑统一记 `update`；绑定确认、忽略和冲突修复分别记 `confirm`、`ignore`、`resolve_conflict`；基线值变化记 `value_change`；预置导入记 `import`。

`before` / `after` 不得使用未类型化 JSON。`KpiAuditEntitySnapshotV7` 是以下八个具名 Schema 的 exact `oneOf`，由 `entity_type` 唯一判别；每个成员的所有字段均 required，nullable 只按下列快照声明，不允许额外字段：

| `entity_type` | 审计快照 Schema |
| --- | --- |
| `measurement_unit` | `KpiMeasurementUnitAuditSnapshotV7` |
| `object` | `KpiObjectAuditSnapshotV7` |
| `metric_definition` | `KpiMetricDefinitionAuditSnapshotV7` |
| `binding` | `KpiMeasurementBindingAuditSnapshotV7` |
| `tag` | `KpiTagAuditSnapshotV7` |
| `metric_tag` | `KpiMetricTagAuditSnapshotV7` |
| `baseline` | `KpiBaselineAuditSnapshotV7` |
| `import` | `KpiImportAuditSnapshotV7` |

- `KpiMeasurementUnitAuditSnapshotV7`：`measurement_unit_id`, `measurement_unit_type`, `name_zh`, `name_en`, `inspection_enabled`, `revision`。
- `KpiObjectAuditSnapshotV7`：`measurement_unit_id`, `object_key`, `display_name`, `source`, `origin_task_id`, `origin_file`, `last_seen_at`, `revision`。
- `KpiMetricDefinitionAuditSnapshotV7`：`metric_definition_id`, `metric_id`, `name_zh`, `name_en`, `unit_code`, `display_unit`, `primary_behavior`, `lifecycle_state`, `source`, `revision`。
- `KpiMeasurementBindingAuditSnapshotV7`：`binding_id`, `measurement_unit_id`, `object_key`, `metric_definition_id`, `metric_id`, `metric_name_zh`, `state`, `source`, `unit_code`, `display_unit`, `revision`。
- `KpiTagAuditSnapshotV7`：`tag_id`, `code`, `name`, `description`, `color`, `state`, `sort_order`, `revision`。
- `KpiMetricTagAuditSnapshotV7`：`metric_definition_id`, `tag_id`, `source`, `assigned_by`, `assigned_at`。
- `KpiBaselineAuditSnapshotV7`：`baseline_id`, `version`, `measurement_unit_id`, `object_key`, `metric_definition_id`, `baseline_value`, `unit_code`, `display_unit`, `state`, `revision`。
- `KpiImportAuditSnapshotV7`：`import_id`, `filename`, `sha256`, `schema_version`, `status`, `counts`, `completed_at`。

`KpiAuditResponseSnapshotV7` 是具名成功响应 DTO 的 exact `oneOf`，只能包含 `KpiMeasurementUnitV7`、`KpiMetricDefinitionV7`、`KpiMeasurementBindingV7`、`KpiTagV7`、`KpiBaselineV7`、`KpiImportResultV7` 或无响应体 `null`；不得保存认证头、Cookie、绝对路径、真实包内容或其他敏感数据。

system audit 规则：

- 任务发现自动 upsert `object`、`metric_definition` 或创建 candidate `binding` 时，每一类发生实际写入的实体都产生一条 system audit。
- system audit 固定为 `actor=system:kpi-discovery`、`source=system`、`request_id=task:<task_id>:<run_id>`、`idempotency_operation=kpi_discovery_upsert`、`idempotency_key=null`、`response_status=null`、`response_snapshot=null`。
- system audit 的 `request_fingerprint` 是本次 canonical system payload 的 SHA-256；该指纹仅用于审计追溯，不创建用户幂等缓存、不占用用户 key，也不参与 `(actor, operationId, raw key)` 作用域。
- system audit 属于内部成功写入，不需要用户认证；但它只能由任务发现服务在任务事务内产生，不能由公开 API 触发。

用户/导入 audit 只记录成功提交的写操作；不允许 `result=failure`、`error_code` 字段或失败审计记录。同键同指纹重放不再新增审计。viewer、认证失败、任何 `400/403/409/413/422` 或业务失败均不写业务审计。

### 5.9 任务结果

`KpiTaskSummaryV7`（读取 `current.json + summary.json`）：

本表容器字段只表示 API 容器本身；容器 required/non-null，成员仅按下文对应具名 Schema 的显式字段逐项投影，禁止整对象透传、未列成员和默认同名展开。

| 字段 | 类型 / required/nullable | 来源与约束 |
| --- | --- | --- |
| `task_id` | string / required / non-null | `summary.json.task_id`，必须等于路径参数 |
| `result_contract_version` | `v7` / required / non-null | API 契约常量；必须与 `summary.json.schema_version` 对应的 v7 结果契约一致 |
| `rule_version` | string / required / non-null | `summary.json.rule_version`，固定为 `7.0.1` |
| `generation_id` | string / required / non-null | `summary.json.generation_id`，必须与 current 一致 |
| `published_at` | string / required / non-null | `current.json.committed_at`，UTC RFC 3339 |
| `result_state` | `KpiResultStateV7` / required / non-null | `summary.json.result_state`；枚举见第 3.2 节 |
| `state_reason` | `KpiStateReasonV7` / required / nullable | `summary.json.state_reason`；null 仅在允许的组合中出现 |
| `task_context` | `KpiTaskContextV7` / required / non-null | `summary.json.task_context`，按 `KpiTaskContextV7` 的显式字段逐项投影；禁止整对象透传 |
| `counts` | `KpiSummaryCountsV7` / required / non-null | `summary.json.counts`，按 `KpiSummaryCountsV7` 的显式字段逐项投影；禁止整对象透传 |
| `primary_behavior_counts` | `KpiPrimaryBehaviorCountsV7` / required / non-null | `summary.json.primary_behavior_counts`，按 `KpiPrimaryBehaviorCountsV7` 的显式字段逐项投影；禁止整对象透传 |
| `units` | `KpiTaskMeasurementUnitSummaryV7[]` / required / non-null | `summary.json.units[]`，元素按 `KpiTaskMeasurementUnitSummaryV7` 的显式字段逐项投影；禁止数组元素默认展开，不得从 result 或 evidence 补齐 |

`KpiTaskContextV7`：`province: string|null`、`operator: string|null`、`product: string|null`、`version: string`，均 required、非 null 的字段不得用空串；`version` 为 required 非空字符串，文件中的 `null`、空串或纯空白必须在发布前规范化为 `UNVERSIONED`。

`KpiSummaryCountsV7`：`measurement_units_total`、`measurement_units_ready`、`measurement_units_empty`、`measurement_units_skipped`、`measurement_units_unjudgeable`、`measurement_units_configuration_conflict`、`measurement_units_data_error`、`metric_results_total`、`needs_attention_total`、`team_focus_total`、`all_metrics_total`、`data_error_total`、`unjudgeable_total`、`no_baseline_total`、`evidence_available_total`，均 required、非 null、非负整数。

`KpiPrimaryBehaviorCountsV7`：`display_only`、`success_rate`、`failure_count`、`cpu_guard`、`memory_guard`，均 required、非 null、非负整数。`evidence_available_total` 是发布时按 result 行 `evidence.available` 统计的 intended availability；summary/metrics 读取不得实时探测 evidence 文件。

`KpiTaskMeasurementUnitSummaryV7`（summary 与 API 共用的完整单元摘要）：

| 字段 | 类型 / required/nullable | 来源与约束 |
| --- | --- | --- |
| `measurement_unit_id` | string / required / non-null | `summary.json.units[].measurement_unit_id`；仅允许两条固定 ID |
| `measurement_unit_name` | string / required / non-null | `summary.json.units[].measurement_unit_name`，非空 |
| `measurement_unit_name_en` | string / required / non-null | `summary.json.units[].measurement_unit_name_en`，非空 |
| `measurement_unit_type` | `measurement_unit_type` / required / non-null | `summary.json.units[].measurement_unit_type` |
| `status` | `KpiMeasurementUnitRunStatusV7` / required / non-null | `summary.json.units[].status` |
| `status_reason` | `KpiStateReasonV7` / required / nullable | `summary.json.units[].status_reason`；无原因时为显式 null |
| `window` | `KpiWindowV7` / required / non-null | `summary.json.units[].window`，按 `KpiWindowV7` 的 `anchor_date/start_at/end_at/timezone` 逐项投影 |
| `selection` | `KpiTaskMeasurementUnitSelectionV7` / required / non-null | `summary.json.units[].selection`，按 `KpiTaskMeasurementUnitSelectionV7` 的显式字段逐项投影；`selection.period_minutes` 是冻结周期的唯一来源 |
| `metric_results_total` | integer / required / non-null | `summary.json.units[].metric_results_total`，非负 |
| `needs_attention_total` | integer / required / non-null | `summary.json.units[].needs_attention_total`，非负 |

`KpiTaskMeasurementUnitSelectionV7`：

| 字段 | 类型 / required/nullable | 约束 |
| --- | --- | --- |
| `volume` | integer / required / non-null | 当前固定为 `0`；不得读取其他分卷 |
| `period_minutes` | `5/15/30/60` 或 null / required / nullable | 仅无选中周期时显式 null；不得出现 `1440` |
| `source_files` | `KpiTaskMeasurementUnitSourceFileV7[]` / required / non-null | 可为空数组；元素仅按 `KpiTaskMeasurementUnitSourceFileV7` 的四个显式字段逐项投影，禁止默认展开 |

`KpiTaskMeasurementUnitSourceFileV7`：

| 字段 | 类型 / required/nullable | 约束 |
| --- | --- | --- |
| `source_file_id` | string / required / non-null | 稳定 source file ID，非空 |
| `relative_path` | string / required / non-null | 任务相对路径；禁止绝对路径、`..` 和反斜杠 |
| `size_bytes` | integer / required / non-null | 非负 |
| `sha256` | string / required / non-null | 64 位小写十六进制 |

`KpiWindowV7`：`anchor_date: string`、`start_at: string`、`end_at: string`、`timezone: "Asia/Shanghai"`，均 required、非 null；日期按 `Asia/Shanghai` 解释，时间按 UTC 保存和返回。

`KpiMetricResultPageV7`（读取 `current.json + result.json + 当前页所需 result/index shard`）：

本表容器/数组字段只表示 API 容器本身；成员仅按 §5.9.1 的显式叶子路径投影，禁止整对象透传、未列成员和数组元素默认同名展开。

| 字段 | 类型 / required/nullable | 来源与约束 |
| --- | --- | --- |
| `schema_version` | string / required / non-null | `result.json.schema_version`，原样 |
| `task_id` | string / required / non-null | `result.json.task_id`，必须等于路径参数 |
| `generation_id` | string / required / non-null | `result.json.generation_id`，必须与 summary 一致 |
| `generated_at` | string / required / non-null | `result.json.generated_at`，原样 |
| `result_state` | `KpiResultStateV7` / required / non-null | `result.json.result_state`，原样 |
| `state_reason` | `KpiStateReasonV7` / required / nullable | `result.json.state_reason`，原样 |
| `config_snapshot` | `KpiResultConfigSnapshotRefV7` / required / non-null | `result.json.config_snapshot`，含 `path/size_bytes/sha256` |
| `measurement_units` | `KpiResultMeasurementUnitV7[]` / required / non-null | `result.json.measurement_units[]`，按 §5.9.1 的 `measurement_units[]` 嵌套表逐字段投影；禁止整对象或未列成员展开 |
| `counts` | `KpiResultCountsV7` / required / non-null | `result.json.counts`，按 §5.9.1 中 `counts` 的显式叶子行逐字段投影；禁止整对象或未列成员展开 |
| `primary_behavior_counts` | `KpiPrimaryBehaviorCountsV7` / required / non-null | `result.json.primary_behavior_counts`，按 §5.9.1 中 `primary_behavior_counts` 的显式叶子行逐字段投影；禁止整对象或未列成员展开 |
| `views` | `KpiResultViewsV7` / required / non-null | `result.json.views`，按 §5.9.1 中三个视图的显式叶子行逐字段投影；禁止整对象或未列成员展开 |
| `lookup` | `KpiResultLookupV7` / required / non-null | `result.json.lookup`，按 §5.9.1 中 `lookup` 的显式叶子行逐字段投影；禁止整对象或未列成员展开 |
| `result_shards` | `KpiResultRowShardRefV7[]` / required / non-null | `result.json.result_shards[]`，按 §5.9.1 的 `result_shards[]` 显式字段逐元素投影；禁止未列字段展开 |
| `shard_totals` | `KpiResultShardTotalsV7` / required / non-null | `result.json.shard_totals`，按 §5.9.1 中 `shard_totals` 的显式叶子行逐字段投影；禁止整对象或未列成员展开 |
| `items` | `KpiMetricResultV7[]` / required / non-null | `result_shards[].rows[]` 经 view、搜索和分页定位后的当前页；不得从其他文件补齐 |
| `page` | integer / required / non-null | 请求分页参数，默认 1 |
| `page_size` | integer / required / non-null | 请求分页参数，默认 10、最大 200 |
| `total` | integer / required / non-null | 对当前 `view` 应用搜索、标签和状态筛选后的结果总数；不是根文件字段 |
| `view` | `result_view` / required / non-null | 请求的 `needs_attention/team_focus/all`，不是根文件字段 |
| `view_total` | integer / required / non-null | 根据请求 `view` 取 `result.json.views.needs_attention.total`、`result.json.views.team_focus.total` 或 `result.json.views.all.total`；只按视图、不追加搜索/标签/状态筛选 |

`KpiResultConfigSnapshotRefV7`：`path: string`、`size_bytes: integer`、`sha256: string`，均 required、非 null；`path` 只允许 generation 内相对路径，`size_bytes` 非负，`sha256` 64 位小写十六进制。

`KpiResultMeasurementUnitV7`：`measurement_unit_id: string`、`measurement_unit_name: string`、`measurement_unit_name_en: string`、`measurement_unit_type: measurement_unit_type`、`status: KpiMeasurementUnitRunStatusV7`、`status_reason: KpiStateReasonV7|null`、`window: KpiWindowV7`、`selection: KpiTaskMeasurementUnitSelectionV7`，均 required；除 `status_reason` 外均非 null。

`KpiResultCountsV7`：`metric_results_total`、`needs_attention_total`、`team_focus_total`、`all_metrics_total`、`evidence_files_total`，均 required、非 null、非负整数。

`KpiResultViewShardRefV7`：`path: string`、`shard_kind: "view"`、`size_bytes: integer`、`sha256: string`、`entry_count: integer`、`ordinal_start: integer`、`ordinal_end: integer`，均 required、非 null。

`KpiResultLookupShardRefV7`：`path: string`、`shard_kind: "lookup"`、`size_bytes: integer`、`sha256: string`、`entry_count: integer`，均 required、非 null。

`KpiResultViewV7`：`total: integer`、`index_shards: KpiResultViewShardRefV7[]`，均 required、非 null；`total` 非负，空视图必须为 `[] + 0`。

`KpiResultViewsV7`：`needs_attention: KpiResultViewV7`、`team_focus: KpiResultViewV7`、`all: KpiResultViewV7`，均 required、非 null。

`KpiResultLookupPartitionV7`：`partition: integer`、`index_shard: KpiResultLookupShardRefV7`，均 required、非 null；`partition` 为 `0..7`。

`KpiResultLookupV7`：`algorithm: string`、`partition_count: integer`、`partitions: KpiResultLookupPartitionV7[]`，均 required、非 null；`partition_count` 固定 8。

`KpiResultRowShardRefV7`：`path: string`、`size_bytes: integer`、`sha256: string`、`row_start: integer`、`row_count: integer`，均 required、非 null。

`KpiResultShardTotalsV7`：`row_count`、`row_shard_count`、`index_shard_count`、`shard_file_count`、`shard_size_bytes`、`max_shard_size_bytes`、`max_row_shard_rows`，均 required、非 null、非负整数。

`KpiMetricResultV7`（result row 的 API 投影；嵌套字段均为具名 Schema）：

本表只声明 API DTO 根字段；嵌套对象/数组仅按对应具名 Schema 或下方显式叶子表投影，禁止整对象或未列成员透传。

| 字段 | 类型 / required/nullable | 来源 |
| --- | --- | --- |
| `metric_result_id` | string / required / non-null | row `result_id` 的唯一 API 别名，原值不改写 |
| `measurement_unit_id` | string / required / non-null | row `measurement_unit_id`，同名同义 |
| `object` | `KpiMetricResultObjectV7` / required / non-null | row `object`，按 `KpiMetricResultObjectV7` 的 `object_key/display_name` 逐字段投影 |
| `metric` | `KpiMetricResultMetricV7` / required / non-null | row `metric`，按 `KpiMetricResultMetricV7` 的显式字段逐字段投影 |
| `primary_behavior` | `primary_behavior` / required / non-null | row `primary_behavior` |
| `primary_behavior_label` | string / required / non-null | row `primary_behavior_label` |
| `additional_tags` | `KpiTagRefV7[]` / required / non-null | row `additional_tags[]`，按 §5.9.1 的四个显式字段逐元素投影；不得回查当前标签或默认展开 |
| `is_team_focus` | boolean / required / non-null | row `is_team_focus` |
| `status` | `KpiResultStatusV7` / required / non-null | row `status`，同名同义 |
| `status_reason` | string / required / nullable | row `status_reason` |
| `status_detail` | string / required / nullable | row `status_detail`，仅安全文案 |
| `today` | `KpiMetricResultTodayV7` / required / non-null | row `today`，按 `KpiMetricResultTodayV7` 的显式字段逐字段投影 |
| `trend` | `KpiMetricResultTrendPointV7[]` / required / non-null | row `trend[]`，按 `KpiMetricResultTrendPointV7` 的显式字段逐元素投影 |
| `baseline` | `KpiMetricResultBaselineV7` / required / non-null | row `baseline`，按 `KpiMetricResultBaselineV7` 的显式字段逐字段投影 |
| `data_quality` | `KpiMetricResultDataQualityV7` / required / non-null | row `data_quality`，按 `KpiMetricResultDataQualityV7` 的显式字段逐字段投影 |
| `evidence` | `KpiMetricResultEvidenceV7` / required / non-null | row `evidence`，仅投影 `available/evidence_id/unavailable_reason` 三个字段 |

`KpiMetricResultObjectV7`：`object_key: string`、`display_name: string`，均 required、非 null、非空白。

`KpiMetricResultMetricV7`：`metric_definition_id: string`、`metric_id: string`、`name_zh: string`、`name_en: string`、`unit_code: unit_code`、`display_unit: string|null`、`source_column: string`，均 required；除 `display_unit` 外均非 null。`unit_code` 只能为 `percent/count/bytes/millicores/unknown`，是判定、聚合、阈值和 delta 的唯一机器单位；`display_unit` 仅展示。

`KpiMetricResultTodayV7`：`date: string|null`、`value: number|null`、`aggregation: aggregation`、`daily_unit_code: unit_code`、`point_count: integer`，均 required；`date` 与 `value` 可为显式 null，`daily_unit_code` 必须等于 `metric.unit_code`，`point_count` 非负。`daily_unit_code` 的唯一来源是 row `today.unit`。

`KpiMetricResultTrendPointV7`：`date: string`、`value: number|null`、`aggregation: aggregation`、`point_count: integer`，均 required；`value` 可为显式 null，`date` 与 `point_count` 非空/非负。

`KpiMetricResultBaselineV7`：`status: configured/missing/not_applicable`、`value: number|null`、`frozen_at: string|null`，均 required；`value` 的唯一来源是 row `baseline.value_percent`，`frozen_at` 可为显式 null。不得在 API 读取时回查当前基线。

`KpiMetricResultDataQualityV7`：`input_point_count`、`effective_point_count`、`invalid_time_count`、`not_reliable_count`、`nonempty_cause_count`、`invalid_value_count`，均 required、非 null、非负整数。

`KpiMetricResultEvidenceV7`：`available: boolean`、`evidence_id: string`、`unavailable_reason: evidence_unavailable_reason|null`，均 required；`evidence_id` 非空、非 null，表示发布时 intended ID；`unavailable_reason` 可为显式 null。

#### 5.9.1 result 文件全字段投影矩阵

本节是 result 文件到 API 的唯一映射，且只允许投影本节逐项列出的路径。未列出的文件字段不得进入 API，禁止按字段名自动映射、前缀展开、数组展开或任何默认补齐规则；required 文件字段缺失、类型非法或跨字段约束不成立均为发布完整性错误，不得返回部分 DTO。`result.json` 根只允许本节列出的固定字段，不得包含根级完整结果行数组；完整结果行只允许位于 `result_shards[].rows[]`，视图与 lookup 定位只允许位于 `result-index/` shard。

**唯一别名（仅此三项）**：

| result 文件路径 | API 路径 | 规则 |
| --- | --- | --- |
| `result_shards[].rows[].result_id` | `items[].metric_result_id` | 原值，不改写 |
| `result_shards[].rows[].today.unit` | `items[].today.daily_unit_code` | 原值，必须等于 `items[].metric.unit_code` |
| `result_shards[].rows[].baseline.value_percent` | `items[].baseline.value` | 原值；仅 `unit_code=percent` 的基线有值 |

**result 根与索引字段（逐项投影）**：

| result.json 路径 | API 字段 | 类型 / required/nullable | 来源或定义 |
| --- | --- | --- | --- |
| `schema_version` | `schema_version` | string / required / non-null | 原样 |
| `task_id` | `task_id` | string / required / non-null | 原样；必须等于路径参数 |
| `generation_id` | `generation_id` | string / required / non-null | 原样；必须与 summary 一致 |
| `generated_at` | `generated_at` | string / required / non-null | 原样 |
| `result_state` | `result_state` | enum / required / non-null | 原样 |
| `state_reason` | `state_reason` | enum / required / nullable | 原样 |
| `config_snapshot.path` | `config_snapshot.path` | string / required / non-null | 原样并校验相对路径 |
| `config_snapshot.size_bytes` | `config_snapshot.size_bytes` | integer / required / non-null | 原样并校验非负 |
| `config_snapshot.sha256` | `config_snapshot.sha256` | string / required / non-null | 原样并校验摘要 |
| `measurement_units[]` | `measurement_units[]` | `KpiResultMeasurementUnitV7[]` / required / non-null | 仅按下方 `measurement_units[]` 嵌套表的显式字段逐元素投影；禁止整对象、未列成员或默认同名展开 |
| `counts.metric_results_total` | `counts.metric_results_total` | integer / required / non-null | 原样 |
| `counts.needs_attention_total` | `counts.needs_attention_total` | integer / required / non-null | 原样 |
| `counts.team_focus_total` | `counts.team_focus_total` | integer / required / non-null | 原样 |
| `counts.all_metrics_total` | `counts.all_metrics_total` | integer / required / non-null | 原样 |
| `counts.evidence_files_total` | `counts.evidence_files_total` | integer / required / non-null | 原样 |
| `primary_behavior_counts.display_only` | `primary_behavior_counts.display_only` | integer / required / non-null | 完全同名 |
| `primary_behavior_counts.success_rate` | `primary_behavior_counts.success_rate` | integer / required / non-null | 完全同名 |
| `primary_behavior_counts.failure_count` | `primary_behavior_counts.failure_count` | integer / required / non-null | 完全同名 |
| `primary_behavior_counts.cpu_guard` | `primary_behavior_counts.cpu_guard` | integer / required / non-null | 完全同名 |
| `primary_behavior_counts.memory_guard` | `primary_behavior_counts.memory_guard` | integer / required / non-null | 完全同名 |
| `views.needs_attention` | `views.needs_attention` | `KpiResultViewV7` / required / non-null | 仅按本表后续 `views.needs_attention` 的显式 `total` 和 `index_shards` 叶子行投影；索引仅用于定位 |
| `views.team_focus` | `views.team_focus` | `KpiResultViewV7` / required / non-null | 仅按本表后续 `views.team_focus` 的显式 `total` 和 `index_shards` 叶子行投影；索引仅用于定位 |
| `views.all` | `views.all` | `KpiResultViewV7` / required / non-null | 仅按本表后续 `views.all` 的显式 `total` 和 `index_shards` 叶子行投影；索引仅用于定位 |
| `views.needs_attention.total` | `views.needs_attention.total` | integer / required / non-null | 原样；非负 |
| `views.needs_attention.index_shards[].path` | `views.needs_attention.index_shards[].path` | string / required / non-null | 原样 |
| `views.needs_attention.index_shards[].shard_kind` | `views.needs_attention.index_shards[].shard_kind` | `"view"` / required / non-null | 原样 |
| `views.needs_attention.index_shards[].size_bytes` | `views.needs_attention.index_shards[].size_bytes` | integer / required / non-null | 原样；非负 |
| `views.needs_attention.index_shards[].sha256` | `views.needs_attention.index_shards[].sha256` | string / required / non-null | 原样；64 位小写十六进制 |
| `views.needs_attention.index_shards[].entry_count` | `views.needs_attention.index_shards[].entry_count` | integer / required / non-null | 原样；非负 |
| `views.needs_attention.index_shards[].ordinal_start` | `views.needs_attention.index_shards[].ordinal_start` | integer / required / non-null | 原样；非负 |
| `views.needs_attention.index_shards[].ordinal_end` | `views.needs_attention.index_shards[].ordinal_end` | integer / required / non-null | 原样；非负 |
| `views.team_focus.total` | `views.team_focus.total` | integer / required / non-null | 原样；非负 |
| `views.team_focus.index_shards[].path` | `views.team_focus.index_shards[].path` | string / required / non-null | 原样 |
| `views.team_focus.index_shards[].shard_kind` | `views.team_focus.index_shards[].shard_kind` | `"view"` / required / non-null | 原样 |
| `views.team_focus.index_shards[].size_bytes` | `views.team_focus.index_shards[].size_bytes` | integer / required / non-null | 原样；非负 |
| `views.team_focus.index_shards[].sha256` | `views.team_focus.index_shards[].sha256` | string / required / non-null | 原样；64 位小写十六进制 |
| `views.team_focus.index_shards[].entry_count` | `views.team_focus.index_shards[].entry_count` | integer / required / non-null | 原样；非负 |
| `views.team_focus.index_shards[].ordinal_start` | `views.team_focus.index_shards[].ordinal_start` | integer / required / non-null | 原样；非负 |
| `views.team_focus.index_shards[].ordinal_end` | `views.team_focus.index_shards[].ordinal_end` | integer / required / non-null | 原样；非负 |
| `views.all.total` | `views.all.total` | integer / required / non-null | 原样；非负 |
| `views.all.index_shards[].path` | `views.all.index_shards[].path` | string / required / non-null | 原样 |
| `views.all.index_shards[].shard_kind` | `views.all.index_shards[].shard_kind` | `"view"` / required / non-null | 原样 |
| `views.all.index_shards[].size_bytes` | `views.all.index_shards[].size_bytes` | integer / required / non-null | 原样；非负 |
| `views.all.index_shards[].sha256` | `views.all.index_shards[].sha256` | string / required / non-null | 原样；64 位小写十六进制 |
| `views.all.index_shards[].entry_count` | `views.all.index_shards[].entry_count` | integer / required / non-null | 原样；非负 |
| `views.all.index_shards[].ordinal_start` | `views.all.index_shards[].ordinal_start` | integer / required / non-null | 原样；非负 |
| `views.all.index_shards[].ordinal_end` | `views.all.index_shards[].ordinal_end` | integer / required / non-null | 原样；非负 |
| `lookup.algorithm` | `lookup.algorithm` | string / required / non-null | 原样 |
| `lookup.partition_count` | `lookup.partition_count` | integer / required / non-null | 固定 8 |
| `lookup.partitions[]` | `lookup.partitions[]` | `KpiResultLookupPartitionV7[]` / required / non-null | 仅按本表后续 `lookup.partitions[]` 的显式 `partition` 和 `index_shard` 叶子行逐元素投影；禁止未列成员展开 |
| `lookup.partitions[].partition` | `lookup.partitions[].partition` | integer / required / non-null | 原样 |
| `lookup.partitions[].index_shard.path` | `lookup.partitions[].index_shard.path` | string / required / non-null | 原样 |
| `lookup.partitions[].index_shard.shard_kind` | `lookup.partitions[].index_shard.shard_kind` | `"lookup"` / required / non-null | 原样 |
| `lookup.partitions[].index_shard.size_bytes` | `lookup.partitions[].index_shard.size_bytes` | integer / required / non-null | 原样 |
| `lookup.partitions[].index_shard.sha256` | `lookup.partitions[].index_shard.sha256` | string / required / non-null | 原样 |
| `lookup.partitions[].index_shard.entry_count` | `lookup.partitions[].index_shard.entry_count` | integer / required / non-null | 原样 |
| `result_shards[]` | `result_shards[]` | `KpiResultRowShardRefV7[]` / required / non-null | 仅按本表后续 `result_shards[]` 的显式 `path/size_bytes/sha256/row_start/row_count` 行逐元素投影；禁止未列成员展开 |
| `result_shards[].path` | `result_shards[].path` | string / required / non-null | 原样 |
| `result_shards[].size_bytes` | `result_shards[].size_bytes` | integer / required / non-null | 原样 |
| `result_shards[].sha256` | `result_shards[].sha256` | string / required / non-null | 原样 |
| `result_shards[].row_start` | `result_shards[].row_start` | integer / required / non-null | 原样 |
| `result_shards[].row_count` | `result_shards[].row_count` | integer / required / non-null | 原样 |
| `shard_totals.row_count` | `shard_totals.row_count` | integer / required / non-null | 完全同名 |
| `shard_totals.row_shard_count` | `shard_totals.row_shard_count` | integer / required / non-null | 完全同名 |
| `shard_totals.index_shard_count` | `shard_totals.index_shard_count` | integer / required / non-null | 完全同名 |
| `shard_totals.shard_file_count` | `shard_totals.shard_file_count` | integer / required / non-null | 完全同名 |
| `shard_totals.shard_size_bytes` | `shard_totals.shard_size_bytes` | integer / required / non-null | 完全同名 |
| `shard_totals.max_shard_size_bytes` | `shard_totals.max_shard_size_bytes` | integer / required / non-null | 完全同名 |
| `shard_totals.max_row_shard_rows` | `shard_totals.max_row_shard_rows` | integer / required / non-null | 完全同名 |

`measurement_units[]` 嵌套字段逐项投影如下；`status_reason` 允许显式 null，`selection.period_minutes` 仅在无选中周期时允许显式 null，其余列为 non-null。

| result.json 路径 | API 字段 | 类型 / required/nullable | 来源或定义 |
| --- | --- | --- | --- |
| `measurement_units[].measurement_unit_id` | `measurement_units[].measurement_unit_id` | string / required / non-null | 原样 |
| `measurement_units[].measurement_unit_name` | `measurement_units[].measurement_unit_name` | string / required / non-null | 原样 |
| `measurement_units[].measurement_unit_name_en` | `measurement_units[].measurement_unit_name_en` | string / required / non-null | 原样 |
| `measurement_units[].measurement_unit_type` | `measurement_units[].measurement_unit_type` | `measurement_unit_type` / required / non-null | 原样 |
| `measurement_units[].status` | `measurement_units[].status` | `KpiMeasurementUnitRunStatusV7` / required / non-null | 原样 |
| `measurement_units[].status_reason` | `measurement_units[].status_reason` | `KpiStateReasonV7` / required / nullable | 原样 |
| `measurement_units[].window.anchor_date` | `measurement_units[].window.anchor_date` | string / required / non-null | 原样 |
| `measurement_units[].window.start_at` | `measurement_units[].window.start_at` | string / required / non-null | 原样 |
| `measurement_units[].window.end_at` | `measurement_units[].window.end_at` | string / required / non-null | 原样 |
| `measurement_units[].window.timezone` | `measurement_units[].window.timezone` | `"Asia/Shanghai"` / required / non-null | 原样 |
| `measurement_units[].selection.volume` | `measurement_units[].selection.volume` | integer / required / non-null | 原样；固定 0 |
| `measurement_units[].selection.period_minutes` | `measurement_units[].selection.period_minutes` | `5/15/30/60|null` / required / nullable | 原样；无选中周期为显式 null |
| `measurement_units[].selection.source_files[]` | `measurement_units[].selection.source_files[]` | `KpiTaskMeasurementUnitSourceFileV7[]` / required / non-null | 仅按下方四个显式字段逐元素投影；可为空数组，禁止未列成员展开 |
| `measurement_units[].selection.source_files[].source_file_id` | `measurement_units[].selection.source_files[].source_file_id` | string / required / non-null | 原样 |
| `measurement_units[].selection.source_files[].relative_path` | `measurement_units[].selection.source_files[].relative_path` | string / required / non-null | 原样 |
| `measurement_units[].selection.source_files[].size_bytes` | `measurement_units[].selection.source_files[].size_bytes` | integer / required / non-null | 原样；非负 |
| `measurement_units[].selection.source_files[].sha256` | `measurement_units[].selection.source_files[].sha256` | string / required / non-null | 原样；64 位小写十六进制 |

**result row 字段（从 `result_shards[].rows[]` 投影）**：

| result row 路径 | API 字段 | 类型 / required/nullable | 转换或来源 |
| --- | --- | --- | --- |
| `result_id` | `metric_result_id` | string / required / non-null | 唯一别名，见上表 |
| `measurement_unit_id` | `measurement_unit_id` | string / required / non-null | 同名同义 |
| `object.object_key` | `object.object_key` | string / required / non-null | 同名同义 |
| `object.display_name` | `object.display_name` | string / required / non-null | 同名同义 |
| `metric.metric_definition_id` | `metric.metric_definition_id` | string / required / non-null | 同名同义 |
| `metric.metric_id` | `metric.metric_id` | string / required / non-null | 同名同义 |
| `metric.name_zh` | `metric.name_zh` | string / required / non-null | 同名同义 |
| `metric.name_en` | `metric.name_en` | string / required / non-null | 同名同义 |
| `metric.unit_code` | `metric.unit_code` | `unit_code` / required / non-null | 同名同义；缺失即 schema invalid |
| `metric.display_unit` | `metric.display_unit` | string / required / nullable | 同名同义；只展示 |
| `metric.source_column` | `metric.source_column` | string / required / non-null | 同名同义 |
| `primary_behavior` | `primary_behavior` | enum / required / non-null | 同名同义 |
| `primary_behavior_label` | `primary_behavior_label` | string / required / non-null | 同名同义 |
| `additional_tags[]` | `additional_tags[]` | `KpiTagRefV7[]` / required / non-null | 仅按下方四个显式字段逐元素投影；不得回查当前标签，禁止未列成员或默认展开 |
| `additional_tags[].tag_id` | `additional_tags[].tag_id` | string / required / non-null | 原样 |
| `additional_tags[].code` | `additional_tags[].code` | string / required / non-null | 原样 |
| `additional_tags[].name` | `additional_tags[].name` | string / required / non-null | 原样 |
| `additional_tags[].color` | `additional_tags[].color` | string / required / nullable | 原样；仅允许显式 null 或 `#RRGGBB` |
| `is_team_focus` | `is_team_focus` | boolean / required / non-null | 同名同义 |
| `status` | `status` | enum / required / non-null | 同名同义 |
| `status_reason` | `status_reason` | string / required / nullable | 同名同义 |
| `status_detail` | `status_detail` | string / required / nullable | 同名同义 |
| `today.date` | `today.date` | string / required / nullable | 同名同义 |
| `today.value` | `today.value` | number / required / nullable | 同名同义 |
| `today.aggregation` | `today.aggregation` | enum / required / non-null | 同名同义 |
| `today.unit` | `today.daily_unit_code` | `unit_code` / required / non-null | 唯一别名；必须等于 `metric.unit_code` |
| `today.point_count` | `today.point_count` | integer / required / non-null | 同名同义 |
| `trend[].date` | `trend[].date` | string / required / non-null | 同名同义 |
| `trend[].value` | `trend[].value` | number / required / nullable | 同名同义 |
| `trend[].aggregation` | `trend[].aggregation` | enum / required / non-null | 同名同义 |
| `trend[].point_count` | `trend[].point_count` | integer / required / non-null | 同名同义 |
| `baseline.status` | `baseline.status` | enum / required / non-null | 同名同义 |
| `baseline.value_percent` | `baseline.value` | number / required / nullable | 唯一别名；原样 |
| `baseline.frozen_at` | `baseline.frozen_at` | string / required / nullable | 同名同义 |
| `data_quality.input_point_count` | `data_quality.input_point_count` | integer / required / non-null | 同名同义 |
| `data_quality.effective_point_count` | `data_quality.effective_point_count` | integer / required / non-null | 同名同义 |
| `data_quality.invalid_time_count` | `data_quality.invalid_time_count` | integer / required / non-null | 同名同义 |
| `data_quality.not_reliable_count` | `data_quality.not_reliable_count` | integer / required / non-null | 同名同义 |
| `data_quality.nonempty_cause_count` | `data_quality.nonempty_cause_count` | integer / required / non-null | 同名同义 |
| `data_quality.invalid_value_count` | `data_quality.invalid_value_count` | integer / required / non-null | 同名同义 |
| `evidence.available` | `evidence.available` | boolean / required / non-null | 同名同义 |
| `evidence.evidence_id` | `evidence.evidence_id` | string / required / non-null | 同名同义；intended ID 不清空 |
| `evidence.unavailable_reason` | `evidence.unavailable_reason` | enum / required / nullable | 同名同义 |

**API 分页和筛选字段（不是 result 文件额外行）**：

- 对冻结 view 建立稳定全序：根 `index_shards[]` 按 shard ordinal 升序（以 `ordinal_start` 升序判定，禁止按目录枚举或文件名猜测）；shard 内 `entries[]` 按 `ordinal` 升序，同 `ordinal` 再按 API `metric_result_id` 升序（文件中为 `result_id`）。分页必须先按该全序确定筛选后的视图范围，再切页；同一 generation 内顺序不可变，禁止跨页漂移。
- `items[]` 只从稳定全序命中的当前页 entry 经 `result_row_shard + result_row_offset` 定位并读取 `result_shards[].rows[]`；`items` 为空时必须是 `[]`。
- `page`、`page_size` 来自请求；`view` 来自请求且只能是 `needs_attention/team_focus/all`。
- `view_total` 只按请求 `view` 取 `result.json.views.needs_attention.total`、`result.json.views.team_focus.total` 或 `result.json.views.all.total`；`total` 是同一视图再应用 `search`、`tag_ids`、`status` 后的行数，不写回 result 文件。
- `status` 查询参数直接筛选 row `status`；响应对应 `KpiResultStatusV7`。
- `attention_group` 查询参数不是响应字段，只允许按以下确定性规则从 row `status/status_reason` 派生：`data_error→data_error`；`status_reason=cpu_above_baseline→cpu_baseline`；`status_reason=success_rate_below_100→success_rate`；`status_reason=failure_count_positive→failure_count`；`status=unjudgeable` 且 `status_reason=configuration_conflict→config_required`；其他 `status=unjudgeable→unjudgeable`；其余为 null。
- `status_tone` 不进入本结果 DTO；如需展示，前端只能按第 3.2 节由 `status` 确定性映射，不得写回 API 或文件。

### 5.10 证据

`GET /api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence` 先用路径参数在 active result 中定位结果行。API result DTO 的 `metric_result_id` 是 result 文件 `result_id` 的唯一 JSON 身份投影；evidence 文件和证据响应保留文件字段 `result_id`，其值必须与路径参数解析出的 active result 行 `result_id` 严格相等，不得改写身份。

`KpiMetricEvidenceV7`（读取一个目标 evidence 文件）：

| 字段 | 类型 / required/nullable | 来源与约束 |
| --- | --- | --- |
| `schema_version` | string / required / non-null | evidence 根同名字段 |
| `task_id` | string / required / non-null | evidence 根同名字段，必须等于路径 `task_id` |
| `generation_id` | string / required / non-null | evidence 根同名字段，必须等于当前 generation |
| `evidence_id` | string / required / non-null | evidence 根同名字段，且等于 active result intended ID |
| `result_id` | string / required / non-null | evidence 根同名字段，必须等于 active result `result_id` |
| `measurement_unit` | `KpiEvidenceMeasurementUnitV7` / required / non-null | evidence 根同名字段 |
| `object` | `KpiEvidenceObjectV7` / required / non-null | evidence 根同名字段 |
| `metric` | `KpiEvidenceMetricV7` / required / non-null | evidence 根同名字段 |
| `window` | `KpiEvidenceWindowV7` / required / non-null | evidence 根同名字段 |
| `selection` | `KpiEvidenceSelectionV7` / required / non-null | evidence 根同名字段 |
| `baseline` | `KpiEvidenceBaselineV7` / required / non-null | evidence 根同名字段 |
| `summary` | `KpiEvidenceSummaryV7` / required / non-null | evidence 根同名字段 |
| `daily_summary` | `KpiEvidenceDayV7[]` / required / non-null | evidence 根同名数组 |
| `points` | `KpiEvidencePointV7[]` / required / non-null | evidence 根同名数组；空窗口为 `[]` |
| `sources` | `KpiEvidenceSourceV7[]` / required / non-null | evidence 根同名数组 |
| `data_errors` | `KpiEvidenceDataErrorV7[]` / required / non-null | evidence 根同名数组；空为 `[]` |
| `empty_state` | `evidence_empty_state` / required / nullable | 合法空窗口为 `no_points`，非空窗口为显式 null |

`KpiEvidenceMeasurementUnitV7`：`measurement_unit_id: string`、`name_zh: string`、`measurement_unit_type: measurement_unit_type`，均 required、非 null、非空。

`KpiEvidenceObjectV7`：`object_key: string`、`display_name: string`，均 required、非 null、非空白。

`KpiEvidenceMetricV7`：`metric_definition_id: string`、`metric_id: string`、`name_zh: string`、`name_en: string`、`unit_code: unit_code`、`display_unit: string|null`、`primary_behavior: primary_behavior`、`source_column: string`、`additional_tags: KpiTagRefV7[]`，均 required；除 `display_unit` 外均非 null。`metric.unit_code` 必须直接来自 evidence 文件，不能从 `display_unit`、指标名称、result 行或当前配置补齐；API 服务必须校验文件中的 `metric.unit_code` 与 active result 行冻结 `metric.unit_code` 严格相等，任何缺失、非法或不一致均为 `schema_invalid`。

`KpiEvidenceWindowV7`：`start_at: string`、`end_at: string`、`timezone: "Asia/Shanghai"`，均 required、非 null；时间保持 UTC RFC 3339。

`KpiEvidenceSelectionV7`：`volume: integer`、`period_minutes: 5/15/30/60|null`、`source_files: KpiEvidenceSourceFileV7[]`，均 required；`volume` 当前固定 0，`period_minutes` 仅在无选中周期时为显式 null，`source_files` 可为空数组但不得为 null。

`KpiEvidenceSourceFileV7`：`source_file_id: string`、`relative_path: string`、`size_bytes: integer`、`sha256: string`，均 required、非 null；约束与 `KpiTaskMeasurementUnitSourceFileV7` 相同。

`KpiEvidenceBaselineV7`：`status: configured/missing/not_applicable`、`value_percent: number|null`、`frozen_at: string|null`，均 required；后两项允许显式 null；不改名为 `state/value`。

`KpiEvidenceSummaryV7`：`input_point_count`、`point_count`、`effective_point_count`、`invalid_time_count`、`not_reliable_count`、`nonempty_cause_count`、`invalid_value_count`，均 required、非 null、非负整数，必须与 evidence 同名字段一致。

`KpiEvidenceDayV7`：`date: string`、`value: number|null`、`aggregation: aggregation`、`point_count: integer`，均 required；`value` 可为显式 null，其余字段非 null。

`KpiEvidencePointV7`：`object_key: string`、`measured_at: string`、`star_at: string`、`end_at: string`、`value: number`、`reliability: string`、`cause: string`、`included_in_calculation: boolean`、`exclusion_reason: not_reliable/nonempty_cause|null`、`source_file_id: string`、`source_line: integer`，均 required；仅 `exclusion_reason` 可为显式 null，`cause` 可为空字符串但不得为 null。

`KpiEvidenceSourceV7`：`source_file_id: string`、`relative_path: string`、`period_minutes: 5/15/30/60`、`volume: integer`、`row_count: integer`，均 required、非 null。

`KpiEvidenceDataErrorV7`：`source_file_id: string`、`source_line: integer`、`code: string`、`message: string`，均 required、非 null。

#### 5.10.1 evidence 文件全字段投影矩阵

本节是 evidence 文件到 `KpiMetricEvidenceV7` 的唯一映射；仅按下表逐字段同名投影，不使用额外别名，也不对未列字段作默认同名投影。evidence 根字段及本节列出的全部嵌套字段均为 required；允许为空的字段必须在文件中显式写 `null`，允许为空的数组必须显式写 `[]`。任一 required 字段缺失、类型或约束非法、跨字段一致性校验失败均为 `schema_invalid`，不得从 result、当前配置、默认值或展示文本补齐，也不得返回部分 DTO。`metric.unit_code` 来源只能是 evidence 文件。

| evidence 文件路径 | API 字段 | 类型 / required/nullable | 转换与缺失语义 |
| --- | --- | --- | --- |
| `schema_version` | `schema_version` | string / required / non-null | 原样 |
| `task_id` | `task_id` | string / required / non-null | 原样且等于路径 |
| `generation_id` | `generation_id` | string / required / non-null | 原样且等于 current |
| `evidence_id` | `evidence_id` | string / required / non-null | 原样，且等于 active result intended ID |
| `result_id` | `result_id` | string / required / non-null | 原样，且等于 active result `result_id` |
| `measurement_unit.measurement_unit_id` | `measurement_unit.measurement_unit_id` | string / required / non-null | 同名同义 |
| `measurement_unit.name_zh` | `measurement_unit.name_zh` | string / required / non-null | 同名同义 |
| `measurement_unit.measurement_unit_type` | `measurement_unit.measurement_unit_type` | enum / required / non-null | 同名同义 |
| `object.object_key` | `object.object_key` | string / required / non-null | 同名同义 |
| `object.display_name` | `object.display_name` | string / required / non-null | 同名同义 |
| `metric.metric_definition_id` | `metric.metric_definition_id` | string / required / non-null | 同名同义 |
| `metric.metric_id` | `metric.metric_id` | string / required / non-null | 同名同义 |
| `metric.name_zh` | `metric.name_zh` | string / required / non-null | 同名同义 |
| `metric.name_en` | `metric.name_en` | string / required / non-null | 同名同义 |
| `metric.unit_code` | `metric.unit_code` | `unit_code` / required / non-null | 直接读取 evidence；缺失/非法/与 result 不一致均为 `schema_invalid`，禁止补齐 |
| `metric.display_unit` | `metric.display_unit` | string / required / nullable | 同名同义，仅展示 |
| `metric.primary_behavior` | `metric.primary_behavior` | enum / required / non-null | 同名同义 |
| `metric.source_column` | `metric.source_column` | string / required / non-null | 同名同义 |
| `metric.additional_tags[]` | `metric.additional_tags[]` | `KpiTagRefV7[]` / required / non-null | 容器 required/non-null；仅按下列四个子字段逐元素投影，禁止未列成员、整对象或默认同名展开 |
| `metric.additional_tags[].tag_id` | `metric.additional_tags[].tag_id` | string / required / non-null | 同名同义 |
| `metric.additional_tags[].code` | `metric.additional_tags[].code` | string / required / non-null | 同名同义 |
| `metric.additional_tags[].name` | `metric.additional_tags[].name` | string / required / non-null | 同名同义 |
| `metric.additional_tags[].color` | `metric.additional_tags[].color` | string / required / nullable | 同名同义；仅允许显式 null 或 `#RRGGBB` |
| `window.start_at` | `window.start_at` | string / required / non-null | 同名同义 |
| `window.end_at` | `window.end_at` | string / required / non-null | 同名同义 |
| `window.timezone` | `window.timezone` | `"Asia/Shanghai"` / required / non-null | 同名同义 |
| `selection.volume` | `selection.volume` | integer / required / non-null | 同名同义；固定 0 |
| `selection.period_minutes` | `selection.period_minutes` | enum / required / nullable | 同名同义；无选中周期为 null |
| `selection.source_files[]` | `selection.source_files[]` | `KpiEvidenceSourceFileV7[]` / required / non-null | 容器 required/non-null；仅按下列四个子字段逐元素投影，禁止未列成员、整对象或默认同名展开 |
| `selection.source_files[].source_file_id` | `selection.source_files[].source_file_id` | string / required / non-null | 同名同义 |
| `selection.source_files[].relative_path` | `selection.source_files[].relative_path` | string / required / non-null | 同名同义 |
| `selection.source_files[].size_bytes` | `selection.source_files[].size_bytes` | integer / required / non-null | 同名同义，非负 |
| `selection.source_files[].sha256` | `selection.source_files[].sha256` | string / required / non-null | 同名同义，64 位小写十六进制 |
| `baseline.status` | `baseline.status` | enum / required / non-null | 同名同义 |
| `baseline.value_percent` | `baseline.value_percent` | number / required / nullable | 同名同义 |
| `baseline.frozen_at` | `baseline.frozen_at` | string / required / nullable | 同名同义 |
| `summary.input_point_count` | `summary.input_point_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `summary.point_count` | `summary.point_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `summary.effective_point_count` | `summary.effective_point_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `summary.invalid_time_count` | `summary.invalid_time_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `summary.not_reliable_count` | `summary.not_reliable_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `summary.nonempty_cause_count` | `summary.nonempty_cause_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `summary.invalid_value_count` | `summary.invalid_value_count` | integer / required / non-null | 完全同名；不得改名 `counts` 或重算 |
| `daily_summary[].date` | `daily_summary[].date` | string / required / non-null | 同名同义 |
| `daily_summary[].value` | `daily_summary[].value` | number / required / nullable | 同名同义 |
| `daily_summary[].aggregation` | `daily_summary[].aggregation` | enum / required / non-null | 同名同义 |
| `daily_summary[].point_count` | `daily_summary[].point_count` | integer / required / non-null | 同名同义 |
| `points[].object_key` | `points[].object_key` | string / required / non-null | 同名同义 |
| `points[].measured_at` | `points[].measured_at` | string / required / non-null | 同名同义 |
| `points[].star_at` | `points[].star_at` | string / required / non-null | 同名同义 |
| `points[].end_at` | `points[].end_at` | string / required / non-null | 同名同义 |
| `points[].value` | `points[].value` | number / required / non-null | 同名同义 |
| `points[].reliability` | `points[].reliability` | string / required / non-null | 同名同义 |
| `points[].cause` | `points[].cause` | string / required / non-null | 同名同义；可为空串 |
| `points[].included_in_calculation` | `points[].included_in_calculation` | boolean / required / non-null | 同名同义 |
| `points[].exclusion_reason` | `points[].exclusion_reason` | enum / required / nullable | 同名同义 |
| `points[].source_file_id` | `points[].source_file_id` | string / required / non-null | 同名同义 |
| `points[].source_line` | `points[].source_line` | integer / required / non-null | 同名同义 |
| `sources[].source_file_id` | `sources[].source_file_id` | string / required / non-null | 同名同义 |
| `sources[].relative_path` | `sources[].relative_path` | string / required / non-null | 同名同义 |
| `sources[].period_minutes` | `sources[].period_minutes` | enum / required / non-null | 同名同义 |
| `sources[].volume` | `sources[].volume` | integer / required / non-null | 同名同义 |
| `sources[].row_count` | `sources[].row_count` | integer / required / non-null | 同名同义 |
| `data_errors[].source_file_id` | `data_errors[].source_file_id` | string / required / non-null | 同名同义 |
| `data_errors[].source_line` | `data_errors[].source_line` | integer / required / non-null | 同名同义 |
| `data_errors[].code` | `data_errors[].code` | string / required / non-null | 同名同义 |
| `data_errors[].message` | `data_errors[].message` | string / required / non-null | 同名同义 |
| `empty_state` | `empty_state` | enum / required / nullable | 原样；空窗口 `no_points`，非空为 null |

证据文件缺失、损坏、任一 required 字段缺失、JSON/Schema 无效、`metric.unit_code` 缺失/非法/与 result 不一致或读取失败，只能返回 `424 kpi_evidence_unavailable`；`evidence_id` 必须使用 active result 行保留的 intended 非空 ID。窗口无点不是错误，必须返回 `200`、`points=[]`、`empty_state=no_points`。禁止返回部分 evidence DTO，也禁止在 API 层从 result 行、当前配置或 `display_unit` 补齐 evidence 字段。

`KpiEvidenceUnavailableV7` 是 `424` 的唯一 `Error.detail` 类型：

| 字段 | 类型 / required/nullable | 约束 |
| --- | --- | --- |
| `reason` | `evidence_unavailable_reason` / required / non-null | 仅 `file_missing/file_corrupt/schema_invalid/read_failed` |
| `retryable` | boolean / required / non-null | 仅 `read_failed=true` |
| `recovery_hint` | string / required / non-null | 重试、重建或重新上传建议 |
| `task_id` | string / required / non-null | 任务 ID |
| `generation_id` | string / required / non-null | 当前结果代 |
| `evidence_id` | string / required / non-null | active result intended ID；不得置空或替换 |
| `result_id` | string / required / non-null | active result `result_id` |
| `object_key` | string / required / non-null | active result 行对象身份 |

## 6. 错误码

| HTTP | code | 场景 |
| --- | --- | --- |
| 400 | `kpi_filter_invalid` | 互斥筛选、非法复合查询 |
| 400 | `kpi_import_invalid` | CSV 格式或列不合法 |
| 401 | `unauthorized` | 未登录或会话失效 |
| 403 | `kpi_write_forbidden` | viewer 或非管理员执行写操作 |
| 404 | `task_not_found` | 任务不存在 |
| 404 | `kpi_measurement_unit_not_found` | 测量单元不存在 |
| 404 | `kpi_metric_not_found` | 指标定义不存在 |
| 404 | `kpi_binding_not_found` | 绑定不存在 |
| 404 | `kpi_tag_not_found` | 标签不存在 |
| 404 | `kpi_baseline_not_found` | 基线不存在 |
| 404 | `kpi_metric_result_not_found` | 指标结果不在任务快照中 |
| 409 | `kpi_measurement_unit_revision_conflict` | 测量单元 revision 过期 |
| 409 | `kpi_metric_revision_conflict` | 指标 revision 过期 |
| 409 | `kpi_binding_revision_conflict` | 绑定 revision 过期 |
| 409 | `kpi_tag_revision_conflict` | 标签 revision 过期 |
| 409 | `kpi_baseline_revision_conflict` | 基线 revision 过期 |
| 409 | `kpi_lifecycle_transition_invalid` | 非法状态迁移 |
| 409 | `kpi_measurement_unit_identity_immutable` | 尝试修改单元身份 |
| 409 | `kpi_metric_identity_immutable` | 尝试修改指标身份 |
| 409 | `kpi_binding_identity_immutable` | 尝试修改 confirmed 绑定身份三元组 `(measurement_unit_id, object_key, metric_definition_id)` |
| 409 | `kpi_binding_identity_conflict` | confirmed 身份三元组重复，或 `(measurement_unit_id, object_key, metric_definition_id)` 与解析出的 `metric_id/metric_name_zh` 不一致 |
| 409 | `kpi_binding_not_correctable` | 已确认绑定不可按候选绑定处理 |
| 409 | `kpi_tag_in_use` | 使用中的标签不可删除 |
| 409 | `kpi_tag_system_immutable` | 主行为标签不可改语义或删除 |
| 409 | `kpi_baseline_identity_immutable` | 尝试修改基线唯一键 |
| 409 | `kpi_baseline_unsupported_metric` | 内存或非 CPU 指标建立基线 |
| 409 | `kpi_idempotency_conflict` | 同一 `(actor, idempotency_operation, idempotency_key)` 的请求指纹不同（JSON/标签）；不执行写入 |
| 409 | `kpi_import_conflict` | 同一 CSV 幂等作用域的请求指纹不同，或同一资源键出现不同规范化载荷；冲突重复拒绝 |
| 409 | `kpi_result_not_ready` | 首次发布尚无可读 v7 current，或首次发布失败；合法的 `partial`/`unjudgeable` 结果不得使用此错误 |
| 409 | `kpi_result_generation_stale` | 请求的结果代已非当前代 |
| 409 | `task_result_requires_rebuild` | 旧任务没有 v7 结果，需要显式重建 |
| 409 | `kpi_result_busy` | summary/metrics/evidence 读锁 2 秒等待超时，或 publish/GC/purge 写锁 30 秒等待超时 |
| 410 | `scene_cleaned` | 任务现场已清理 |
| 413 | `kpi_import_too_large` | 导入文件超过上限 |
| 422 | `HTTPValidationError` | 请求结构或参数类型不合法 |
| 424 | `kpi_evidence_unavailable` | evidence 文件缺失、损坏、Schema 不合法或不可读；窗口内无点不得使用此错误 |
| 500 | `kpi_result_manifest_mismatch` | manifest/摘要/文件校验不一致 |
| 500 | `kpi_publish_state_uncertain` | old/candidate/current、`publish-commit` 持久化或其目录 `fsync` 状态无法唯一确认 |

## 7. 审计与发布边界

- 配置写接口在返回成功前必须完成业务修改、revision 递增、审计追加和事务提交；审计 `response_snapshot` 仅在存在成功响应体时保存对应具名成功响应快照，无响应体或 system audit 时必须为 `null`。其中 `POST /api/v7/kpi/imports` 与 `POST /api/v7/kpi/tags` 仅在收到合法 `Idempotency-Key` 时，才在同一事务中另写可复用幂等记录与响应；Header 缺失时不创建幂等记录。
- 只有成功的导入写一条成功审计；审计 `response_snapshot` 保存文件 SHA-256、结果状态和计数，不保存文件内容。任何导入业务失败均整批回滚，不写业务审计、不消费 key、不缓存响应。
- 任务执行在开始 KPI 计算前冻结测量单元、指标定义、主行为、附加标签、绑定和基线。
- 任务结果发布不在 kpi_v7 配置 API 中提供写接口；由任务执行器以 staging、manifest 校验和 `current.json` 原子替换完成。`ready`、`partial`、`empty`、`unjudgeable` 均可发布；`partial`/`unjudgeable` 的发布成功与否只由发布事务决定，`data_error` 不是 `KpiResultStateV7`。
- 任务只有在 `current.json` 原子替换及 `kpi/` 目录 `fsync` 成功、`publish-commit.json` 持久化及文件/目录 `fsync` 成功、任务状态 DB 写入成功后才可进入 `completed`；首次发布失败返回 `409 kpi_result_not_ready`，发布状态无法唯一证明时返回 `500 kpi_publish_state_uncertain`。
- API 读不到当前结果时不得回退 SQLite 旧结果，也不得按任务现场文件临时重算。

## 8. 前端入口对应关系

前端路由为固定契约，不得在实现阶段换成 `/measurement-units/{child}` 等子路径：

| 效果图/入口 | 前端路由 | 主要 v7 API |
| --- | --- | --- |
| 01 KPI 结果总览 | `/tasks/:taskId/kpi` | `summary`、`metrics` |
| 02 KPI 证据下钻 | `/tasks/:taskId/kpi` 同页证据 Drawer | `metrics/{metric_result_id}/evidence`，仅在打开 Drawer 时调用 |
| 03 测量单元 | `/measurement-units` | `/api/v7/kpi/measurement-units`、`objects`、`measurement-bindings`、`imports` |
| 04 指标与标签 | `/metrics-labels` | `/api/v7/kpi/metrics`、`/api/v7/kpi/tags` |
| 05 指标标签编辑 | `/metrics-labels` 同页 Drawer/Dialog | `/api/v7/kpi/metrics/{metric_definition_id}` GET/PATCH、`measurement-bindings`、`tags` |
| 06 基线管理 | `/baselines` | `/api/v7/kpi/baselines`、`/api/v7/kpi/baselines/versions` |
| 07 基线编辑 | `/baselines` 同页 Drawer/Dialog | `/api/v7/kpi/baselines/{baseline_id}` GET/PATCH、`audits` |
| 08 标签字典 | `/tag-dictionary` | `/api/v7/kpi/tags` GET/POST/PATCH/DELETE、`/api/v7/kpi/metrics?tag_ids=` |

- 05 和 07 是同页 Drawer/Dialog，不新增独立路由。
- “刷新结果”只重新调用 GET 结果接口；“查看任务报告”跳转既有任务报告页；不新增导出或快照导出 API。
- “同步识别结果”在任务执行完成后通过重新读取测量单元/绑定列表体现；不新增手动触发发现接口。
- 前端必须使用 OpenAPI 生成的客户端。禁止在 `web/src/api/http.ts` 或页面中手写 `/api/v7/kpi/...` 字符串调用；生成客户端完成后再实现页面。

## 9. 兼容与废弃策略

### 9.1 v7 生效顺序

1. T001 先更新 `docs/api/openapi.yaml`：加入 v7 paths、operationId、Schema、错误响应和 security；此时应用尚未挂载 v7 路由，旧 v5/v6/v2 KPI paths 暂留，保证静态契约与运行时一致。T001 不运行完整 `build.py contract`。
2. 生成 Pydantic Schema、仓库外临时前端类型和静态 v7 契约测试；T001 只检查 v7 端点、DTO、错误码和临时类型生成，不断言旧路由未注册，也不生成或修改仓库内 `web/src/api/client.ts`。首次正式生成由 T018A1 负责。
3. 实现 v7 配置接口、结果接口和证据接口。
4. T017 只建立 v7 API 包壳、共享依赖、权限和错误结构，不修改 `app/api/router.py` 或 `app/main.py`。T019B 在 T017 与 T019A 完成后挂载基础 runtime，暂时保留旧 v5/v6/v2 KPI routes 和 OpenAPI paths；T019C 聚合全部领域 API 后验证运行时 OpenAPI equality。
5. T018 完成前端生成式客户端、四个配置入口、任务结果入口和证据按需加载；前端旧 KPI 请求数必须为 0。
6. T049 仅在旧 KPI 请求数为 0 后，先完成 4 个规则归属 operation 的 v2 迁移，再按第 9.2.2 节 operation manifest 精确停止注册 38 个旧 operation、删除对应 OpenAPI paths 和旧客户端调用；随后运行 `build.py contract`、`build.py gen-web-api` 和 operation 级运行时集合 equality 测试。
7. T053 删除旧 KPI 服务、模型、旧结果表、旧迁移/repair 初始化和旧结果文件读取代码；不迁移旧 KPI 数据，不保留代理层。T053 不承担 API 行为切换。

### 9.2 旧 API 与数据边界

以下口径来自冻结时 `docs/api/openapi.yaml` 的实际 operation 集合，不沿用历史“30 个删除”口径。旧 KPI 相关集合合计 **37 paths / 42 operations**：v2 旧 KPI **5/5**、v5 KPI **14/17**、v6 KPI **18/20**。其中 4 个 v6 普通规则归属 operation 迁移到 `/api/v2/rule-network-assignments`，因此最终退役 **33 paths / 38 operations**。operation 集合必须按下面的 `(method, path, operationId)` 精确 equality 校验，禁止用 wildcard、路径前缀或 path 数量代替。

#### 9.2.1 迁移的普通规则归属 operation（4 paths / 4 operations）

| 方法 | v6 path | v6 operationId | v2 目标 path | v2 目标 operationId |
| --- | --- | --- | --- | --- |
| GET | `/api/v6/kpi/rule-network-assignments` | `listKpiRuleNetworkAssignmentsV6` | `/api/v2/rule-network-assignments` | `listRuleNetworkAssignmentsV2` |
| POST | `/api/v6/kpi/rule-network-assignments/batch` | `batchUpdateKpiRuleNetworkAssignmentsV6` | `/api/v2/rule-network-assignments/batch` | `batchUpdateRuleNetworkAssignmentsV2` |
| GET | `/api/v6/kpi/rule-network-assignments/audits` | `listKpiRuleNetworkAssignmentAuditsV6` | `/api/v2/rule-network-assignments/audits` | `listRuleNetworkAssignmentAuditsV2` |
| PATCH | `/api/v6/kpi/rule-network-assignments/{rule_code}` | `updateKpiRuleNetworkAssignmentV6` | `/api/v2/rule-network-assignments/{rule_code}` | `updateRuleNetworkAssignmentV2` |

- 迁移后旧 `/api/v6/kpi/rule-network-assignments...` operation 从 OpenAPI 和运行时同时消失；新 v2 路径只承载普通规则归属，不得使用 `Kpi*V7` Schema、v7 错误码或 KPI 配置快照字段。
- `kpi_rule_assignment_states`、`kpi_rule_network_assignments`、`kpi_rule_assignment_global_state`、`kpi_rule_assignment_audits` 四张资产表和既有数据必须保留；它们不得出现在任何 v7 KPI DTO、路径、配置快照、筛选器或结果中。

#### 9.2.2 退役 operation manifest（33 paths / 38 operations）

**v2 旧 KPI（5 paths / 5 operations）**

| 方法 | path | operationId |
| --- | --- | --- |
| GET | `/api/v2/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}/version-candidates` | `getMeasurementVersionCandidatesV2` |
| GET | `/api/v2/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}/version-compare` | `getMeasurementVersionCompareV2` |
| GET | `/api/v2/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}/history-trend` | `getMeasurementHistoryTrendV2` |
| GET | `/api/v2/tasks/{task_id}/rules/{rule_code}/measurement-units/{measurement_unit_id}/metrics/{metric_resource_id}` | `getMeasurementMetricDetailV2` |
| GET | `/api/v2/tasks/{task_id}/rules/{rule_code}/daily-health/{measurement_unit_id}/{metric_resource_id}` | `getKpiDailyHealthMetricV2` |

**v5 KPI（14 paths / 17 operations）**

| 方法 | path | operationId |
| --- | --- | --- |
| POST | `/api/v5/kpi/measurement-units/import` | `importKpiMeasurementUnitsV5` |
| GET | `/api/v5/kpi/measurement-units` | `listKpiMeasurementUnitsV5` |
| PATCH | `/api/v5/kpi/measurement-units/{resource_id}` | `setKpiMeasurementUnitEnabledV5` |
| GET | `/api/v5/kpi/measurement-bindings` | `listKpiMeasurementBindingsV5` |
| POST | `/api/v5/kpi/measurement-bindings/batch-confirm` | `batchConfirmKpiMeasurementBindingsV5` |
| PATCH | `/api/v5/kpi/measurement-bindings/{binding_id}` | `setKpiMeasurementBindingStatusV5` |
| GET | `/api/v5/kpi/measurement-resources` | `listKpiMeasurementResourcesV5` |
| GET | `/api/v5/kpi/metric-maintenance-configs` | `listKpiMetricMaintenanceConfigsV5` |
| GET | `/api/v5/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}` | `getKpiMetricMaintenanceConfigV5` |
| PATCH | `/api/v5/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}` | `updateKpiMetricMaintenanceConfigV5` |
| GET | `/api/v5/kpi/metric-maintenance-configs/{measurement_unit_id}/{metric_resource_id}/audits` | `listKpiMetricMaintenanceAuditsV5` |
| POST | `/api/v5/kpi/measurement-bindings/{binding_id}/register-metric` | `registerKpiMeasurementMetricV5` |
| PATCH | `/api/v5/kpi/measurement-resources/{resource_id}` | `updateKpiMeasurementResourceV5` |
| GET | `/api/v5/kpi/measurement-derived` | `listKpiMeasurementDerivedV5` |
| POST | `/api/v5/kpi/measurement-derived` | `createKpiMeasurementDerivedV5` |
| GET | `/api/v5/kpi/measurement-derived/{derived_id}` | `getKpiMeasurementDerivedV5` |
| PATCH | `/api/v5/kpi/measurement-derived/{derived_id}` | `updateKpiMeasurementDerivedV5` |

**v6 退役 KPI（14 paths / 16 operations；已排除迁移的 4 个规则归属 operation）**

| 方法 | path | operationId |
| --- | --- | --- |
| GET | `/api/v6/kpi/team-focus/{network_element_type}` | `listKpiTeamFocusV6` |
| PATCH | `/api/v6/kpi/team-focus/{network_element_type}` | `patchKpiTeamFocusV6` |
| GET | `/api/v6/kpi/measurement-units` | `listKpiMeasurementUnitsV6` |
| GET | `/api/v6/kpi/measurement-units/{network_element_type}/{measurement_unit_id}` | `getKpiMeasurementUnitV6` |
| PATCH | `/api/v6/kpi/measurement-units/{network_element_type}/{measurement_unit_id}` | `setKpiMeasurementInspectionEnabledV6` |
| GET | `/api/v6/kpi/measurement-bindings` | `listKpiMeasurementBindingsV6` |
| PATCH | `/api/v6/kpi/measurement-bindings/{network_element_type}/{binding_id}` | `correctKpiMeasurementBindingV6` |
| GET | `/api/v6/kpi/legacy-recovery-audits` | `listKpiLegacyRecoveryAuditsV6` |
| POST | `/api/v6/kpi/legacy-recovery-audits/retry` | `retryKpiLegacyRecoveryV6` |
| GET | `/api/v6/kpi/pending-attributions` | `listKpiPendingAttributionsV6` |
| POST | `/api/v6/kpi/pending-attributions/{pending_id}/resolve` | `resolveKpiPendingAttributionV6` |
| GET | `/api/v6/kpi/maintenance-operations/{operation_id}` | `getKpiMaintenanceOperationV6` |
| GET | `/api/v6/kpi/tasks/{task_id}/summary` | `getKpiTaskSummaryV6` |
| GET | `/api/v6/kpi/tasks/{task_id}/metrics` | `listKpiTaskMetricsV6` |
| GET | `/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/evidence` | `getKpiMetricEvidenceV6` |
| GET | `/api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/technical-analysis` | `getKpiMetricTechnicalAnalysisV6` |

退役边界：

- 上述 38 个 operation 必须从 OpenAPI 和运行时同时移除：不注册、不提供 `410 kpi_contract_retired` 兼容响应、不保留旧 API 适配器或代理层。
- v2/v5/v6 与 v7 不得双读、双写或共享旧结果表。v7 读取不得回退旧表、旧结果文件或旧 API。
- 旧任务没有 v7 快照，或快照不是 `rule_version=7.0.1` 时返回 `409 task_result_requires_rebuild`；用户必须通过现有 `POST /api/v2/tasks/{task_id}/rebuild` 显式重建，不在打开页面时隐式重算。
- 旧 KPI 数据表属于破坏性删除范围，具体表名使用明确 allowlist；不得使用 `%kpi%`、`kpi_*`、正则或动态发现。
- 四张普通规则归属资产表不进入退役 manifest，也不得因删除 KPI 路由而删除。

## 10. T001 OpenAPI 实现细节

以下事项只属于 T001 的 OpenAPI 落点和测试夹具细节，不是产品待确认项，不得改变第 1～9 节已经冻结的产品、身份、权限和返回语义：

1. Schema component 统一使用 `Kpi*V7` 命名；path operationId 使用第 4 节表中的名称；共享错误使用现有 `Error`/`HTTPValidationError`，不新增平行信封。
2. security 复用现有登录会话或等价安全方案；所有 `/api/v7/kpi/...` 路由都声明登录要求，并在 OpenAPI 响应中声明 `401 unauthorized` 与 `403 kpi_write_forbidden`。
3. 列表参数统一声明 `page`、`page_size`、稳定排序字段和搜索参数；固定 `page` 默认 1、`page_size` 默认 10 且最大 200，并把默认值、范围和互斥筛选校验放入 schema/参数约束。
4. 预置 CSV 的可选列多值分隔、引号转义、文件大小上限、行数上限、错误摘要上限和 `schema_version` 示例在 OpenAPI 中写死；不得改变三列必需列和两类可选列的语义。
5. 错误 `detail` 结构固定：revision 冲突返回当前/期望 revision；导入冲突返回 `row_number`、`column`、稳定冲突 code；证据不可用只返回第 5.10 节的文件类 `reason`；旧任务重建错误返回可用于前端提示的稳定上下文。
6. `Idempotency-Key` 的三元作用域 `(actor, idempotency_operation, idempotency_key)`、保留期、成功响应状态/响应体复用、JSON 与 CSV 请求体规范化、SHA-256 指纹和失败不缓存规则在 OpenAPI 描述与契约测试中写死；同键同指纹复用成功响应，JSON 异指纹为 `kpi_idempotency_conflict`，CSV 异指纹为 `kpi_import_conflict`。审计 DTO 的四个追溯字段必须与幂等记录同值。
7. OpenAPI 示例至少覆盖：成功分页、revision 冲突、CSV 重复冲突、空 `points` + `empty_state=no_points`、424 文件不可用、旧任务 `task_result_requires_rebuild`、`UNVERSIONED` 基线版本。
8. T001 契约测试必须检查：OpenAPI 可解析；仓库外临时生成类型可构建；第 4 节 v7 端点集合无遗漏；v7 path/DTO/selector 不出现 legacy 网元字段；`rule_version`、状态枚举和错误码与本文一致。旧 operation 的退役断言属于 T049 运行时 cutover，不在 T001 检查；T001 允许旧 operation 暂时保留，且不得写入仓库内 `web/src/api/client.ts`。
9. T049 必须用 OpenAPI、路由表和应用实际注册结果分别生成 `(method, path, operationId)` 精确集合，并与第 9.2 节迁移/退役 manifest 做 equality 校验。禁止仅检查前缀、wildcard、正则、路径数量或沿用“30 个删除”口径；目标 v2 规则归属 operation 必须存在，38 个退役 operation 必须全部不存在。
10. 前端类型生成和契约测试必须确认 `KpiTagRefV7.color` 仅允许 `null` 或 `#RRGGBB`，结果 DTO 使用 `display_name`，且同键同指纹响应复用不会产生第二次写审计。
