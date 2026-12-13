# 046 接口契约：`/api/v1/kpi`

**状态**：规划冻结 | **依据**：[spec.md](../spec.md) FR-011/012/029/030/031/037/039/042/047/050–052、[research.md](../research.md) D2/D3/D9/D10

实现时先把本文内容写入 `docs/api/openapi.yaml`（tag `Kpi`），再运行 `python build.py contract` 与 `python build.py gen-web-api`；前端只使用生成客户端。本文不复制完整 Schema，只固定路径、方法、语义、状态码和错误码；字段名以 OpenAPI 为准。

## 0. 通用约定

- 前缀 `/api/v1/kpi`；`/api/v7/kpi/*`、`/api/v8/kpi/*` 随 v7/v8 实现一并删除（research D1/D2）。
- 列表：`page`（默认 1）、`page_size`（默认 10，上限 200），响应 `{items, page, page_size, total}`。
- 资源接口直接返回资源 JSON；创建类接口返回 `202 + Location`（响应体仍为资源）。
- 错误体 `{code, message, detail}`；`detail` 为结构化对象（字段路径、行号、冲突键）。
- 修改类接口接受 `actor`（从登录态解析，离线本地模式为 `local`），写入审计表。
- 所有 `*_at` 为 UTC ISO-8601。
- 写操作均要求「管理员」角色（与现有 KPI 管理接口一致）；读接口对已登录用户开放。

## 1. 测量单元

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/units?keyword&network_element_type&enabled&page&page_size` | 列表；`keyword` 匹配编码、中英文名、别名（归一化后匹配） |
| GET | `/units/{unit_id}` | 详情：单元字段 + `aliases[]` + `metric_count` + `judged_metric_count` |
| PATCH | `/units/{unit_id}` | 修改 `name_zh`、`name_en`、`aliases[]`、`network_element_types[]`（整体替换语义）；`unit_code` 不可改；`revision + 1`，写 `kpi_unit_audits` |
| POST | `/units/{unit_id}/enable`、`/disable` | 启停；`revision + 1`，写审计 |

约束：`name_en` 非空；`network_element_types` 非空且每项属于分类配置 `profiles`；`name_zh`/`name_en`/别名归一化后不得与其他单元冲突（409 `KPI_NAME_CONFLICT`，`detail.norm_name`）。

## 2. 候选

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/candidates?status&network_element_type&keyword&page&page_size` | 列表；`status` ∈ `pending` / `confirmed` / `ignored`，缺省 `pending` |
| GET | `/candidates/{name_norm}/suggested-code` | 根据候选名称生成建议 `unit_code`（冲突时追加 `_2`、`_3`） |
| POST | `/candidates/{name_norm}/confirm` | 请求体 `{mode: "create", unit_code, name_zh?, name_en, network_element_types[]}` 或 `{mode: "merge", unit_id}`；`create` 新建单元（`source=confirm`），`merge` 把名称作为别名写入目标单元；候选 → `confirmed`，写 `unit_id` |
| POST | `/candidates/{name_norm}/ignore` | → `ignored` |
| POST | `/candidates/{name_norm}/restore` | 仅 `ignored → pending` |

`name_norm` 作为路径参数需 URL 编码。候选不存在 → 404 `KPI_CANDIDATE_NOT_FOUND`；状态不允许迁移 → 409 `KPI_CANDIDATE_STATE_INVALID`。

## 3. 资源导入

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/imports/units?mode=preview\|commit` | `multipart/form-data` 上传单元目录 CSV；`preview` → 200，不写业务表；`commit` → 任一行错误/冲突则 400 `KPI_IMPORT_CONFLICT`（整批不写入），否则 202 + `Location: /api/v1/kpi/import-events/{event_id}` |
| POST | `/imports/name-lookup?mode=preview\|commit` | 指标名称对照表 CSV，全量替换语义；预览返回 `replace_count`；提交同上 |
| GET | `/import-events/{event_id}` | 导入事件详情（`kind`、`mode`、`status`、`counts`、`errors[]`） |
| GET | `/import-events?kind&page&page_size` | 导入事件列表 |

导入结果体：`{event_id, kind, mode, status: ok|conflict|error, counts: {created, updated, skipped, conflicts}, rows[]}`，`rows[]` 每项 `{line, unit_code, action: create|update|skip|conflict, reasons[]}`。CSV 列定义见 research D9。

## 4. 指标、阈值与标签

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/units/{unit_id}/metrics?ignored&tag_id&keyword&page&page_size` | 单元下的指标列表（含 `threshold`、`tags[]`、`lookup_metric_id`、`name_zh`、`unit_text`） |
| GET | `/metrics?keyword&tag_id&has_threshold&page&page_size` | 跨单元指标检索（阈值维护入口） |
| PATCH | `/metrics/{metric_id}` | 修改 `ignored`、`display_name`（缺省等于列名） |
| PUT | `/metrics/{metric_id}/threshold` | 请求体 `{comparison: above\|below, warn_value?, fail_value?}`；至少一项非空；校验失败 400 `KPI_THRESHOLD_INVALID`；`revision + 1`，写 `kpi_threshold_audits` |
| DELETE | `/metrics/{metric_id}/threshold` | 清除阈值；写一条 `after=null` 的审计 |
| GET | `/metrics/{metric_id}/threshold-audits?page&page_size` | 阈值变更记录 |
| PUT | `/metrics/{metric_id}/tags` | 请求体 `{tag_ids[]}`，整体替换 |
| GET | `/name-lookup?keyword&page&page_size` | 名称对照表 |

标签：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/tags?page&page_size` | 管理列表（含停用） |
| GET | `/tags/options` | 不分页的启用标签列表，供打标与结果页筛选（字典，非数据分页） |
| POST | `/tags` | 新建 `{name, color?, sort_order?}`；202 + Location |
| PATCH | `/tags/{tag_id}` | 修改 `name`、`color`、`sort_order` |
| POST | `/tags/{tag_id}/enable`、`/disable` | 启停 |
| DELETE | `/tags/{tag_id}` | 仅非预置标签；级联删除打标关系；预置 → 409 `KPI_TAG_PRESET_UNDELETABLE` |

标签名冲突 → 409 `KPI_TAG_NAME_CONFLICT`；颜色格式 `^#[0-9A-Fa-f]{6}$` → 400 `KPI_TAG_INVALID`。

## 5. 任务结果

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/tasks/{task_id}/result` | 首屏：规则状态（`pass/warn/fail/skip/error`）、`skip_reason`、`network_element_type`、快照 `counts`、`units[]`（`unit_code`、名称、`revision`、`period_minutes`、`status`、对象数、判定/仅展示/不可靠计数、`new_metric_count`） |
| GET | `/tasks/{task_id}/result/units/{unit_code}?keyword&tag_id&status&page&page_size` | 对象分页列表，每个对象内含 `metrics[]`（状态、最差值、`worst_sample`、不可靠/缺失行数） |
| GET | `/tasks/{task_id}/result/files?outcome&page&page_size` | 文件归属明细（FR-016/027） |

- 数据来源：`output/<task_id>/kpi/summary.json` 与 `results/<unit_code>.json`（data-model §10）；任务列表/摘要中的紧凑计数来自 SQLite 任务行上由 `attach_task_summary` 挂载的 `metadata.kpi_summary`。
- 规则为 `skip` 时 `units[]` 为空且 `skip_reason` 必填。
- 任务不存在 → 404 `TASK_NOT_FOUND`（沿用任务模块错误码）；任务存在但 `output/<task_id>/kpi/` 已清理 → 410 `TASK_DATA_PURGED`，文案「任务数据已清理」，不表现为 500。
- 结果页不提供「修改归属」或「重跑任务」入口（FR-028），接口不返回此类提示字段。

## 6. 错误码

| code | HTTP | 场景 |
| --- | --- | --- |
| `KPI_UNIT_NOT_FOUND` / `KPI_METRIC_NOT_FOUND` / `KPI_TAG_NOT_FOUND` / `KPI_CANDIDATE_NOT_FOUND` | 404 | 资源不存在 |
| `KPI_NAME_CONFLICT` | 409 | 归一化名称已被其他单元占用 |
| `KPI_UNIT_CODE_CONFLICT` | 409 | 建议编码被占用且未修改 |
| `KPI_NE_TYPE_UNKNOWN` | 400 | 网元类型不在分类配置 `profiles` 中 |
| `KPI_CANDIDATE_STATE_INVALID` | 409 | 候选状态迁移不允许 |
| `KPI_IMPORT_INVALID` | 400 | CSV 结构错误（缺列、编码非法、表头未知） |
| `KPI_IMPORT_CONFLICT` | 400 | 行级冲突（同码不同名 / 不同码同名），整批未写入 |
| `KPI_THRESHOLD_INVALID` | 400 | 告警/失败值缺失或大小关系错误 |
| `KPI_TAG_INVALID` / `KPI_TAG_NAME_CONFLICT` / `KPI_TAG_PRESET_UNDELETABLE` | 400 / 409 / 409 | 标签校验 |
| `TASK_DATA_PURGED` | 410 | 任务派生数据已清理 |

对照配置 `deploy/config/kpi_formats.yaml` 的错误不走接口：加载失败直接阻止服务启动并在日志中给出字段路径（FR-022）。
