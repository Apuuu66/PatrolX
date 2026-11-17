# 契约：KPI 证据不可用

**适用范围**：`GET /api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/evidence`
**相关接口**：`GET /api/v6/kpi/tasks/{task_id}/metrics/{measurement_unit_id}/{metric_resource_id}/technical-analysis`
**契约源**：[../../../docs/api/openapi.yaml](../../../docs/api/openapi.yaml)

## 1. 原则

- KPI 汇总、指标列表、需处理分组、团队关注、最终判定、最新测量时间和日聚合必须继续成功，即使 Parquet 文件已删除或损坏。
- 证据接口只读取当前 active generation 的目标指标/日期文件；证据不可用不得返回未处理的 `500`。
- 技术分析接口保持 `200`，在 SQLite 历史聚合仍可用时返回降级结果。
- 不暴露内部绝对路径、SQL、异常栈、文件名、哈希实现细节或其他现场敏感信息。
- active 空 generation 与故障必须区分：`files=[]` 返回 `200` 空数组；已有清单但文件无法读取返回 `424`；尚无 v6 快照则沿用 `409`。

## 2. 证据不可用响应

HTTP 状态：`424 Failed Dependency`

```json
{
  "code": "kpi_evidence_unavailable",
  "message": "指标证据当前不可用",
  "detail": {
    "reason": "file_missing",
    "retryable": false,
    "recovery_hint": "请重新上传数据包或重建该任务以生成 KPI 明细",
    "task_id": "example-task",
    "measurement_unit_id": "example-mu",
    "metric_resource_id": "example-metric"
  }
}
```

### 2.1 `detail` Schema

| 字段 | 类型 | 必填 | 约束 | 说明 |
| --- | --- | --- | --- | --- |
| `reason` | enum | 是 | `file_missing` / `file_corrupt` / `read_failed` | 稳定机读原因 |
| `retryable` | boolean | 是 | 仅 `read_failed` 为 `true` | 是否值得重试 |
| `recovery_hint` | string | 是 | 1..256 字符 | 用户可执行恢复建议 |
| `task_id` | string | 是 | 1..64 | 任务 |
| `measurement_unit_id` | string | 是 | 1..128 | 测量单元 |
| `metric_resource_id` | string | 是 | 1..128 | 指标 |

OpenAPI 使用专用 `KpiEvidenceUnavailableError` 与 `KpiEvidenceUnavailableDetail` Schema，不能让 `EvidenceUnavailable` 继续引用宽松的通用 `Error`。`additionalProperties: false` 对所有明细生效。

### 2.2 原因分类

| 条件 | `reason` | `retryable` | `recovery_hint` |
| --- | --- | --- | --- |
| 已有 v6 快照和最终结果但 active generation 不存在；manifest 或目标文件/目录不存在；active 文件已被 retention 标记 `purged_at` | `file_missing` | `false` | `请重新上传数据包或重建该任务以生成 KPI 明细` |
| 路径非法、symlink 逃逸、hash/字节数/行数/Schema/分区/时间范围与清单不符、Parquet 损坏或被替换 | `file_corrupt` | `false` | `KPI 明细文件已损坏，请重建该任务` |
| 权限不足、I/O 错误、读取超时、临时资源不可用 | `read_failed` | `true` | `暂时无法读取 KPI 明细，请稍后重试` |

分类顺序：

1. 先做路径和清单校验；路径非法或 symlink 逃逸归 `file_corrupt`。
2. 文件不存在归 `file_missing`。
3. 无法 stat/打开且不是“不存在”归 `read_failed`。
4. 读取后 hash、字节数、行数、Schema、分区或时间范围不符归 `file_corrupt`。
5. 读取过程中发生权限/I/O/超时归 `read_failed`；不得把异常文本拼进 `message`。

## 3. 状态矩阵

| 当前数据状态 | 核心 KPI 接口 | 证据接口 | 技术分析接口 | `evidence_available` |
| --- | --- | --- | --- | --- |
| 任务尚无 v6 范围快照/最终结果 | `409 task_result_requires_rebuild` | `409 task_result_requires_rebuild` | `409 task_result_requires_rebuild` | 不适用 |
| 已有 v6 快照和最终结果，但对应 source scope 无 active generation | `200` | `424 / file_missing` | `200`，`point_data_available=false`，`point_data_unavailable_reason=file_missing` | `false` |
| active 空 generation（零点任务） | 成功 | `200`，空数组 | `200`，`point_data_available=true` | `true` |
| active generation 文件正常 | 成功 | `200` | `200`，`point_data_available=true` | `true` |
| active generation 文件被 retention/显式删除 | 成功 | `424 / file_missing` | `200`，`point_data_available=false`，原因 `file_missing`，历史聚合仍返回 | `true` |
| active generation 文件损坏 | 成功 | `424 / file_corrupt` | `200`，`point_data_available=false`，原因 `file_corrupt`，历史聚合仍返回 | `true` |
| active generation 临时 I/O 读取失败 | 成功 | `424 / read_failed` | `200`，`point_data_available=false`，原因 `read_failed`，历史聚合仍返回 | `true` |

`evidence_available` 的含义固定为“该指标结果对应的 `(task_id, network_element_type, source_rule_code)` 存在 active generation”，只通过 SQLite generation 状态判断；不得为了填充该字段遍历目录、stat 文件或读取 Parquet。零点 active generation 必须为 `true`。

## 4. 技术分析降级

证据明细不可用不改变技术分析的 HTTP 状态，仍为 `200`。响应新增两个始终填充的字段：

```json
{
  "task_id": "example-task",
  "measurement_unit_id": "example-mu",
  "metric_resource_id": "example-metric",
  "generated_at": "2026-11-17T00:00:00+00:00",
  "point_data_available": false,
  "point_data_unavailable_reason": "file_missing",
  "cross_task_history": [],
  "version_comparisons": []
}
```

字段规则：

- `point_data_available`: boolean，必填。
- `point_data_unavailable_reason`: `file_missing | file_corrupt | read_failed | null`，必填但允许 `null`。
- `point_data_available=true` 时原因必须为 `null`；包括 active 空 generation。
- `point_data_available=false` 时原因不得为 `null`。
- `cross_task_history` 和 `version_comparisons` 来自 SQLite 日聚合/核心结果；明细不可用时仍尽量返回，不返回 500。
- 不改变现有历史字段含义；该两个字段是本接口的新增降级说明，不是新的明细数据接口。

## 5. 首屏与错误语义

- KPI 汇总接口不得通过读取 Parquet 或 stat 文件决定 `evidence_available`。
- 证据不可用只能让当前证据请求失败，不影响其他指标、其他规则、核心结果和任务摘要。
- `file_missing` / `file_corrupt` 前端不得展示无意义的重试按钮；应显示重建/重新上传提示。
- `read_failed` 可以保留重试动作，且重试仍必须走同一接口和同一原因分类。
- 无快照、无 active generation 与 active 空 generation 不能混淆：无快照是 `409`，有快照但无 active generation 是 `424/file_missing`，active 空 generation 是合法 `200` 空数组。
- 任何技术分析响应都不得因为 Parquet 缺失而返回 `424`；只有任务/指标不存在或既有快照缺失等既有错误语义才可返回对应状态码。

## 6. 契约测试清单

1. OpenAPI 的 `EvidenceUnavailable` 只接受专用 Schema；枚举、`retryable` 和 `recovery_hint` 无缺省。
2. 无 v6 快照/最终结果时，核心、证据和技术分析均返回 `409 task_result_requires_rebuild`。
3. 已有 v6 快照和最终结果但没有 active generation 时，核心结果 `200`，证据 `424/file_missing` 且 `retryable=false`，技术分析 `200` 降级。
4. 删除 Parquet 后证据返回 `424/file_missing`，核心 KPI 接口仍为 `200`。
5. 截断/篡改文件返回 `424/file_corrupt`，不返回异常文本。
6. 模拟权限/I/O 错误返回 `424/read_failed`、`retryable=true`。
7. active 空 generation 证据返回 `200` 空数组，`evidence_available=true`，技术分析 `point_data_available=true`。
8. 技术分析在三种明细故障下均返回 `200`，`point_data_available=false` 且原因匹配。
9. 前端不可重试错误不展示重试按钮；可重试错误保留重试。
10. 首屏请求不产生 Parquet 打开/stat 调用，也不因文件缺失返回失败。
