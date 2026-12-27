# 047 接口契约：`/api/v1/kpi` 结果与指标标记增量

**状态**：规划冻结 | **依据**：[spec.md](../spec.md) FR-020～025、FR-033～036、[research.md](../research.md) D1/D5/D6

实现时先把本文内容写入 `docs/api/openapi.yaml`（tag `Kpi`），再运行 `python build.py contract` 与 `python build.py gen-web-api`；前端只使用生成客户端。字段以 OpenAPI 为准，结构见 [data-model.md](../data-model.md)。

## 0. 通用约定

- 错误体 `{code, message, detail}`；本功能新增错误码：

| 错误码 | HTTP | 场景 |
| --- | --- | --- |
| `KPI_RESULT_OUTDATED` | 409 | 结果由旧版规则生成，需重跑 KPI 规则 |
| `KPI_METRIC_FLAG_CONFLICT` | 400 | 对已忽略指标设置 `key=true` |
| `KPI_TREND_PARAM_INVALID` | 400 | `granularity` / `aggregation` 非法，或周期 ≥ 60 分钟的单元请求小时粒度 |
| `KPI_SOURCE_UNAVAILABLE` | 409 | 时间线 / 趋势所需的源文件缺失或不可读，`detail.path` |
| `KPI_UNIT_NOT_FOUND` | 404 | 单元不在本任务快照中（已有） |
| `KPI_METRIC_NOT_FOUND` | 404 | 指标不属于该单元、已被忽略，或不在文件列中（复用） |
| `TASK_DATA_PURGED` | 410 | 任务 KPI 派生数据已清理（已有） |
| `TASK_NOT_FOUND` | 404 | 任务不存在（已有） |

- 时间线与趋势接口在源文件不可用时不影响首屏聚合结论。
- 任务结果只读接口（首屏、单元指标、时间线、趋势、文件）访客可读；
  `PATCH /metrics/{metric_id}` 保持 `admin`。

## 1. 变更：任务首屏 `GET /api/v1/kpi/tasks/{task_id}/result`

响应 `KpiTaskSummary` 按 10.0.0 结构替换（见 data-model §3）：新增 `window_*`、采样合计、`ignored_metrics`、`alerts[]`；`units[].fail_objects / warn_objects` **删除**，改为 `fail_metrics / warn_metrics`，新增 `key_metrics`、窗口与采样字段。

## 2. 删除：单元对象分页 `GET /api/v1/kpi/tasks/{task_id}/result/units/{unit_code}`

整体删除，不做兼容跳转（research D1）。

## 3. 新增：单元指标分页 `GET /api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/metrics`

| 参数 | 说明 |
| --- | --- |
| `keyword` | 匹配列名、展示名、中文名 |
| `tag_id` | 只返回带该标签的指标 |
| `status` | `MetricStatus` |
| `judged` | `true` 仅判定指标；`false` 仅展示指标；缺省全部 |
| `page` / `page_size` | 默认 1 / 50，上限 200 |

响应 `KpiUnitMetricPage`：`unit_code, revision, period_minutes, status, window_start, window_end, ignored_metrics, items: list[KpiMetricResult], page, page_size, total`。默认排序：`fail > warn > unreliable > no_data > not_judged > pass`，再按 `display_name`。

## 4. 新增：采样时间线 `GET /api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/timeline`

无查询参数。响应 `KpiTimelineResponse`（data-model §5）。

## 5. 新增：趋势 `GET /api/v1/kpi/tasks/{task_id}/result/units/{unit_code}/trend`

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `metric_id` | 是 | 该单元已登记、未忽略的指标 |
| `aggregation` | 否 | `sum / avg / max / min`；缺省按 FR-028 由服务端决定并在响应中回显 |
| `granularity` | 否 | `hour`（默认）/ `period`；周期 ≥ 60 分钟的单元只允许 `period` |

响应 `KpiTrendResponse`（data-model §5）。

## 6. 变更：指标标记 `PATCH /api/v1/kpi/metrics/{metric_id}`

请求体新增可选 `key: boolean`（与 `ignored`、`display_name` 并列，至少一项）。约束：`ignored=true` 的指标设置 `key=true` → `400 KPI_METRIC_FLAG_CONFLICT`；设置 `ignored=true` 不清除已有的 `key`。响应 `KpiMetric` 新增 `key`。

`GET /units/{unit_id}/metrics`、`GET /metrics` 的响应项同步包含 `key`；`GET /units/{unit_id}/metrics?ignored=` 已有，保持。

## 7. 契约测试

- `tests/contract`：OpenAPI 导出通过；新路径与 Schema 存在；旧对象分页路径不存在；`KpiMetricPatchRequest` 含 `key`。
- `tests/test_kpi_results_api.py`：首屏告警清单、指标分页过滤、时间线计数、趋势参数校验与缓存命中、旧版本结果 → 409、清理后 → 410。
