# 044 任务 KPI 结果文件契约

**状态**：规划冻结  
**适用范围**：`output/<task_id>/kpi/` 的写入、读取、发布、回滚和清理  
**不适用范围**：长期配置资产、台账、任务通用元数据、原始上传包生命周期  
**契约版本**：`task-result-files/v1`

本文件冻结 044 任务 KPI 结果文件边界。修改目录结构、Schema 语义、发布协议、读取预算、错误码或清理边界，必须先回到 `spec.md` / `plan.md` 审查。

本文所有 JSON 代码块都是同一合成 generation 的结构示例；其中 `size_bytes`、`sha256` 和来源文件大小是占位值，生产写入必须按第 10 节重新计算。除明确标注为占位值的哈希和大小外，示例中的 `generation_id`、`result_id`、`evidence_id`、路径、状态和计数必须相互一致。

## 1. 冻结决策

1. KPI 任务结果只保存在任务私有文件现场，不向长期配置数据库写入任务级结果、日聚合或原始点。
2. `current.json` 是唯一活动 generation 指针；只有它被原子替换并完成 `kpi/` 目录 `fsync` 后，新 generation 才正式发布。`publish-intent.json`、`publish-commit.json` 只提供恢复与任务收敛证据，不替代该提交点。
3. generation 一旦发布即不可变。任何重跑、重建或重新计算都创建新 generation，不原地覆盖旧结果。
4. generation 必须同时包含 `config-snapshot.json`、`manifest.json`、`summary.json`、有界 `result.json` 根索引、全部 result row/index shard 和按需 evidence 文件；禁止用单个 `result.json` 承载全部结果或三个完整视图数组。
5. `config-snapshot.json` 是冻结配置的唯一文件事实源；其 SHA-256 必须同时进入 manifest 文件索引、`current.json` 和 result root/summary 的引用校验。
6. 每个任务只有一个稳定锁对象 `output/<task_id>/.kpi-result.lock`。summary、metrics、evidence 读取持共享锁；publish、generation GC 和 KPI purge 持独占锁；不同任务互不阻塞。读取等待上限为 2 秒，写等待上限为 30 秒，超时统一返回 `kpi_result_busy`。锁文件位于 `kpi/` 清理边界之外，任务存续期间不得 unlink、rename 或 replace。固定锁顺序为任务文件锁 → 单任务 DB 状态事务。
7. 读取方取得共享锁后必须重新读取 `current.json`，并持锁到本请求声明的全部 generation 文件打开、校验和读取完成。发现 `publish-intent.json`、`publish-commit.json` 或 `current.json` 存在未完成的发布事务时，读取方不得读取候选 generation；必须按第 11、12 节的恢复闸门等待恢复完成，无法判定时返回 `kpi_publish_state_uncertain`。
8. 读取边界固定为：summary 只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引及至多 8 个 `result-shards/`、`result-index/` shard 文件；evidence 最多读 `current.json + result.json` 根索引 + 1 个 lookup shard + 1 个 result row shard + `manifest.json` + 单个目标 evidence。summary/metrics 不得读取 manifest、config-snapshot、evidence、CSV 或原始点；evidence 不得读取 config-snapshot、其他 evidence、CSV 或原始点；CSV 与原始点只存在于任务提取现场，不属于本契约 KPI 读取源。
9. 结果集预算固定：逻辑结果行 `≤10000`；`result.json` 根索引 `≤4 MiB`；`result-shards/` 与 `result-index/` 合计最多 64 个 shard 文件且总大小 `≤64 MiB`；任一 shard `≤4 MiB`；任一 result row shard `≤200` 行。任一上限先到即 fail-closed，禁止通过分页全扫、全量 `result.json` 或无界 shard 枚举规避。
10. selector 只依据冻结配置、manifest 路径、路径中已知的测量单元/周期/分卷信息和 `source_patterns` 做粗筛，不打开、`stat`、hash 或读取 CSV 内容。parser 对每个最终选中 CSV 完整解析一次；全部选中 CSV 解析完成后，只以范围内、分卷 0、冻结周期内且满足 `Reliability == "Reliable"`、`Cause.strip() == ""` 的最新有效 `StarTime` 确定 `Asia/Shanghai` 自然日窗口，并将其所在自然日与前两日作为三天窗口；不得为求窗口重新打开 CSV。
11. evidence 窗口内没有点不是错误：接口返回 `200`、`points=[]`、`empty_state="no_points"`。`424` 只用于 evidence 文件缺失、损坏、Schema 不合法或读取失败。
12. 新 generation 发布失败时，若已有旧 `current.json`，旧 generation 继续可读且不得暴露新旧混合结果；重发/重试失败不得替换旧 current。首次发布失败且没有可用 current 时返回 `409 kpi_result_not_ready`，`detail.reason="publish_failed"`，不得生成伪造的 current、summary、result、shard 或 evidence。
13. `ready`、`partial`、`empty`、`unjudgeable` 都是可成功发布的合法结果状态。只有 `current.json` 原子替换成功、`kpi/` 目录 `fsync` 成功、`publish-commit.json` 已持久化并完成文件及 `kpi/` 目录 `fsync`，且任务状态 DB 写入成功后，任务才可进入 `completed`。发布异常、恢复未完成或任务终态写入失败必须落为稳定失败/待恢复状态，不得仅记录日志后完成；首次发布失败返回 `409 kpi_result_not_ready`，无法唯一证明旧 current、候选或 commit 持久化状态的恢复返回 `500 kpi_publish_state_uncertain`，不得暴露新旧混合结果。
14. `KpiUnitBundleRef` 是 spawn 边界唯一允许的大数据引用，必须精确满足第 10.4 节的五字段 Schema、路径、哈希、行数和总预算；worker 不得回传完整 CSV、parser 行、result 或 evidence。
15. KPI 私有 prepare 固定 `cache_policy=disabled`，不得读取/写入通用 prepare marker，也不得计算/查询 owner Python 文件 SHA-256 来命中缓存；毒 marker 验收见第 10.5 节。
16. KPI 清理只处理 `output/<task_id>/kpi/`。不得删除 `uploads/<task_id>/`、台账、报告、任务元数据或任何 v7 配置资产；清理完成后读取返回 `410 scene_cleaned`。
17. 旧 KPI 表、旧结果文件和旧 API 不迁移、不回填、不双读、不双写，也不作为 v7 读取回退。
18. 在线读取前缀统一为 `/api/v7/kpi`。旧 KPI 读取路径不得代理到 v7。
19. KPI 规则版本固定为 `7.0.0`；本文件契约版本固定为 `task-result-files/v1`。
20. 结果身份不包含网元类型。结果行身份为 generation + 测量单元 + 对象 + 冻结指标定义；不得新增派生指标。
21. `result.json` 只能是根索引：根中不得出现完整 `results` 行数组，也不得出现 `views.needs_attention`、`views.team_focus`、`views.all` 的完整 ID 数组。完整结果行只写入 `result-shards/shard-<4位小写十六进制>.json`；视图分页索引和 `result_id` 精确定位索引只写入 `result-index/shard-<4位小写十六进制>.json`，索引类型由 shard 内 `shard_kind` 区分。
22. result 行、evidence 和 config-snapshot 的 `metric.unit_code` 均为 required、非空且三方一致；`evidence.evidence_id` 在 result 行中必须是发布时 intended、required、非空、非 `null`，文件暂不可用也不得置空或改写。

## 2. 目录结构

```text
output/<task_id>/
├── .kpi-result.lock
└── kpi/
    ├── current.json
    ├── publish-intent.json
    ├── publish-commit.json
    ├── .staging/
    │   └── <generation_id>/
    │       ├── config-snapshot.json
    │       ├── manifest.json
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
            ├── config-snapshot.json
            ├── manifest.json
            ├── summary.json
            ├── result.json
            ├── result-shards/
            │   └── shard-<4位小写十六进制>.json
            ├── result-index/
            │   └── shard-<4位小写十六进制>.json
            └── evidence/
                └── <evidence_id>.json
```

约束：

- `<task_id>`、`<generation_id>`、`<evidence_id>`、shard 编号和事务编号均只能是单一路径片段，不得包含 `/`、`\`、空片段、`.`、`..`、NUL 或绝对路径。
- `output/<task_id>/`、`.kpi-result.lock`、`kpi/`、`.staging/`、`generations/`、`result-shards/`、`result-index/`、`evidence/` 及 generation 内所有文件都必须按普通目录/普通文件打开；任一层是符号链接即 fail-closed。
- `.kpi-result.lock` 是稳定 advisory lock 的载体，内容为空或实现私有字节，不包含 PID/租约；“文件存在”绝不等于“已持锁”，不得通过 mtime 或删除文件判断超时/陈旧。
- `publish-intent.json`、`publish-commit.json`、`current.json` 固定位于 `kpi/` 根目录；事务临时文件只能使用 `.<name>.tmp-<transaction_id>`，不得向读取接口暴露，恢复后必须清理。
- `.staging/` 不对读取接口暴露；只有持有独占任务锁并完成恢复闸门后，下一次发布或 GC 才可清理其中的残留。
- `config-snapshot.json`、`manifest.json`、`summary.json`、`result.json` 必须位于 generation 根目录且文件名固定。
- `result.json` 是有界根索引；结果行只能位于 `result-shards/shard-<4位小写十六进制>.json`，视图/过滤/定位索引只能位于 `result-index/shard-<4位小写十六进制>.json`。`result-index` 文件内用 `shard_kind="view"` 或 `shard_kind="lookup"` 区分用途，文件名不得再拼接 view/lookup/row 语义。不得在根或单个文件内嵌完整结果集。
- `result.json` 根只保存计数、测量单元摘要、三个视图的 shard 描述、lookup 分区描述、result row shard 描述和文件引用；不得保存 `results` 数组或任何完整视图 `result_id` 数组。分页由 `result-index` shard 的稳定序位和 result row shard 的定位指针完成。
- `result-shards/` 与 `result-index/` 合计最多 64 个文件、总大小 `≤64 MiB`；任一 shard `≤4 MiB`，任一 result row shard `≤200` 行。根索引 `≤4 MiB`，逻辑结果行 `≤10000`。
- evidence 文件路径必须固定为 `evidence/<evidence_id>.json`。result 行必须预留非空 intended `evidence_id`；该 ID 在文件缺失、损坏或不可读时也不得置空或改写。
- 不生成图表、HTML、截图或其他 evidence 派生产物；图表只由前端从 evidence JSON 点位绘制。

ID 格式：

| ID | 格式 |
| --- | --- |
| `generation_id` | `g_<UTC yyyyMMddTHHmmssZ>_<12位小写十六进制随机值>` |
| `result_id` | `kr_<32位小写十六进制>` |
| `evidence_id` | `ev_<32位小写十六进制>` |
| `source_file_id` | `sf_<32位小写十六进制>` |
| `transaction_id` | `pub_<UTC yyyyMMddTHHmmssZ>_<12位小写十六进制随机值>` |
| result row shard | `shard-<4位小写十六进制>`，位于 `result-shards/` |
| result index shard | `shard-<4位小写十六进制>`，位于 `result-index/`；用途由 JSON `shard_kind` 固定 |

`result_id` 的哈希输入固定为以下字段按顺序组成的规范 JSON 字节：`generation_id`、`measurement_unit_id`、`object_key`、`metric_definition_id`。`evidence_id` 使用同一身份和固定命名空间生成。同一 generation 内两者必须唯一且稳定。

结果身份明确不包含网元类型。任务元数据中的产品形态和版本只作为运行上下文，不进入结果 ID、evidence ID 或基线唯一键。

## 3. 通用 JSON 与枚举

所有 JSON 文件必须满足：

- UTF-8 编码，无 BOM。
- Python 兼容的规范序列化：`ensure_ascii=False`、键排序、紧凑分隔符 `(",", ":")`，文件末尾追加一个 LF。
- SHA-256 按包含末尾 LF 的完整文件字节计算，必须是 64 位小写十六进制。
- `generated_at`、`committed_at`、`start_at`、`end_at`、`frozen_at`、`measured_at` 使用 UTC RFC 3339 毫秒格式：`YYYY-MM-DDTHH:MM:SS.sssZ`。
- 业务展示时区固定为 `Asia/Shanghai`；文件中的判定日期使用 `YYYY-MM-DD`。
- JSON 数字必须有限，禁止 `NaN`、`Infinity` 和字符串化数字。
- 路径字段统一使用相对所属根目录的 POSIX 路径，禁止绝对路径、反斜杠、空片段、`.` 和 `..`。
- 除明确写为可空的字段外，不得为 `null`。
- 契约 JSON/Schema 为闭合 Schema：除明确声明的开放扩展元数据外，未声明字段均非法；不得依赖读取方忽略未知字段来实现兼容。写入方不得在同一 `schema_version` 下改变既有字段含义或枚举值。

统一枚举：

```text
result_state:
  ready | partial | empty | unjudgeable

measurement_unit_status:
  ready | empty | skipped | unjudgeable | configuration_conflict | data_error

metric_result_status:
  attention | normal | observe | no_baseline | unjudgeable | data_error

measurement_unit_type:
  pod_metric_unit | container_metric_unit

primary_behavior:
  display_only | success_rate | failure_count | cpu_guard | memory_guard

unit_code:
  percent | count | bytes | millicores | unknown

evidence_empty_state:
  null | no_points

evidence_unavailable_reason:
  file_missing | file_corrupt | schema_invalid | read_failed
```

`needs_attention` 视图索引与团队关注标签无关。它只包含 `status` 为 `attention`、`unjudgeable` 或 `data_error` 的结果；`no_baseline` 和 `observe` 不进入需处理。

`team_focus` 只是附加标签。冻结标签中存在 `code="team_focus"` 时，`is_team_focus=true`，该结果进入 `team_focus` 视图索引；没有该标签的结果不得因状态、主行为或历史关注关系进入团队关注视图。`unit_code` 是唯一机器判定单位，`display_unit` 只用于展示，不得由 `display_unit` 反推 `unit_code`。

## 4. `current.json`

这是小于 16 KiB 的活动指针文件，不包含指标明细、趋势、冻结配置全文或证据点。

```json
{
  "schema_version": "patrolx.kpi.current/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "previous_generation_id": null,
  "previous_manifest": null,
  "committed_at": "2026-09-18T10:00:00.123Z",
  "generation_dir": "generations/g_20260918T100000Z_0123456789ab",
  "files": {
    "manifest": {
      "path": "manifest.json",
      "size_bytes": 2048,
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
    },
    "config_snapshot": {
      "path": "config-snapshot.json",
      "size_bytes": 8192,
      "sha256": "1111111111111111111111111111111111111111111111111111111111111111"
    },
    "summary": {
      "path": "summary.json",
      "size_bytes": 4096,
      "sha256": "2222222222222222222222222222222222222222222222222222222222222222"
    },
    "result": {
      "path": "result.json",
      "size_bytes": 65536,
      "sha256": "3333333333333333333333333333333333333333333333333333333333333333"
    }
  }
}
```

字段规则：

| 字段 | 规则 |
| --- | --- |
| `previous_generation_id` | 首次发布为 `null`；再次成功发布时为被替换活动 generation 的 ID |
| `previous_manifest` | 首次发布为 `null`；存在 previous 时为该 generation `manifest.json` 的 path、size 和 SHA-256 |
| `generation_dir` | 相对 `kpi/`，必须等于 `generations/<generation_id>` |
| `files.*.path` | 相对 generation 根目录，必须分别固定为 `manifest.json`、`config-snapshot.json`、`summary.json`、`result.json` |
| `files.*.sha256` | `config_snapshot`、`summary`、`result` 必须等于对应文件完整字节和 manifest 文件索引中的 SHA-256；`manifest` 必须等于实际 `manifest.json` 字节，manifest 不包含自身摘要 |
| `files.config_snapshot` | 必须包含在 manifest `files` 索引中，并与 summary/result 引用的配置摘要一致 |

`current.json` 的原子替换并完成 `kpi/` 目录 `fsync` 是发布提交点。读取方不得自行扫描 `.staging/`、猜测最新 generation 或通过目录时间推断结果。

公共 v7 读取只服务 active `current.json`。请求的 `generation_id` 必须等于 active generation，否则返回 `409 kpi_result_generation_stale`。previous generation 只用于回滚、保留和诊断，不构成公共读取回退。

## 5. `config-snapshot.json`

`config-snapshot.json` 在 KPI 计算开始前生成一次，是当前 generation 唯一权威的冻结配置输入。任务执行、重试和发布期间不得用数据库中的可变配置替换它。

```json
{
  "schema_version": "patrolx.kpi.config-snapshot/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "frozen_at": "2026-09-18T09:59:58.000Z",
  "rule_version": "7.0.0",
  "timezone": "Asia/Shanghai",
  "task_context": {
    "province": "DEMO_PROVINCE",
    "operator": "DEMO_OPERATOR",
    "product": "UMF",
    "version": "R24.1"
  },
  "selection_policy": {
    "window_days": 3,
    "window_anchor": "latest_valid_star_at",
    "period_priority_minutes": [15, 30, 60, 5],
    "excluded_period_minutes": [1440],
    "volume": 0
  },
  "measurement_units": [
    {
      "measurement_unit_id": "container_metric_unit",
      "measurement_unit_type": "container_metric_unit",
      "name_zh": "容器媒体资源",
      "name_en": "Container Media",
      "revision": 7,
      "objects": [
        {
          "object_key": "demo-pod_demo-container",
          "display_name": "demo-pod-01",
          "revision": 3
        }
      ],
      "metrics": [
        {
          "metric_definition_id": "md_media_success_rate",
          "metric_id": "ME_MEDIA_CREATION_SUCCESS_RATE",
          "name_zh": "媒体资源创建成功率",
          "name_en": "Media Resource Creation Success Rate",
          "unit_code": "percent",
          "display_unit": "percent",
          "primary_behavior": "success_rate",
          "revision": 4,
          "additional_tags": [
            {
              "tag_id": "tag_team_focus",
              "code": "team_focus",
              "name": "团队关注",
              "color": "#1677FF"
            },
            {
              "tag_id": "tag_media",
              "code": "media",
              "name": "媒体",
              "color": null
            }
          ]
        }
      ],
      "bindings": [
        {
          "binding_id": "bind_media_success_rate",
          "object_key": "demo-pod_demo-container",
          "metric_definition_id": "md_media_success_rate",
          "source_column": "Media Resource Creation Success Rate(%)",
          "source_path_patterns": [
            "extracted/KPI/container_metric_unit_*_0_*.csv"
          ],
          "revision": 2
        }
      ],
      "baselines": []
    }
  ]
}
```

约束：

- `measurement_units` 只允许 `pod_metric_unit` 和 `container_metric_unit`；不包含 Node、Container Process、Container Ports。
- `source_column`、`source_path_patterns` 只是绑定来源属性，不参与 confirmed 身份；`source_path_patterns` 只用于纯路径粗筛，selector 在读取文件前不得打开 CSV。
- 每个 binding 必须引用本测量单元内已冻结的对象和 metric definition。confirmed 业务身份严格为 `(measurement_unit_id, object_key, metric_definition_id)`；来源属性变化不得创建第二条 confirmed 绑定。任务发现未知指标时，必须先创建 `pending` 且默认 `display_only` 的 metric definition，再创建 candidate binding。
- baseline 条目如存在，必须包含 `baseline_id`、`version`、`measurement_unit_id`、`object_key`、`metric_definition_id`、`state`、`value`、`unit`、`revision`、`frozen_at`；唯一键严格为版本 + 测量单元 + 对象 + 指标定义。
- 每个 metric 定义必须包含 required `unit_code`，取值为 `percent | count | bytes | millicores | unknown`；`display_unit` 可以是可选人类展示文本，但不得替代机器判定单位。result 行和 evidence 的 `metric.unit_code` 必须与这里冻结值完全一致。
- 主行为标签和附加标签都来自本快照；任务后续读取不得回查当前标签配置。标签 `color` 仅允许 `null` 或 `#RRGGBB`，并原样进入 result/evidence 的 TagRef。
- `config-snapshot.json` 完成后不可变，不包含自身摘要。其摘要由 manifest、`current.json`、summary 和 result 根引用。

## 6. `manifest.json`

manifest 是 generation 的不可变文件索引和来源清单。它不重复嵌入冻结配置全文，而是索引 `config-snapshot.json`；不包含原始点值。

```json
{
  "schema_version": "patrolx.kpi.manifest/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "generated_at": "2026-09-18T10:00:00.000Z",
  "state": "complete",
  "result_state": "ready",
  "producer": {
    "rule_code": "kpi.measurement_units",
    "rule_version": "7.0.0",
    "app_version": "0.44.0"
  },
  "timezone": "Asia/Shanghai",
  "selection": {
    "volume": 0,
    "period_priority_minutes": [15, 30, 60, 5],
    "excluded_period_minutes": [1440],
    "selected_files": [
      {
        "relative_path": "extracted/KPI/container_metric_unit_15_0_202609180000.csv",
        "measurement_unit_ids": ["container_metric_unit"],
        "period_minutes": 15,
        "volume": 0,
        "size_bytes": 12345,
        "sha256": "4444444444444444444444444444444444444444444444444444444444444444"
      }
    ],
    "excluded_counts": {
      "unit_disabled": 0,
      "unit_out_of_scope": 0,
      "unconfirmed_binding": 0,
      "unmapped_file": 0,
      "volume_not_zero": 0,
      "period_not_selected": 0
    }
  },
  "counts": {
    "measurement_units": 1,
    "metric_results": 1,
    "result_rows": 1,
    "result_row_shards": 1,
    "result_index_shards": 4,
    "result_shard_files": 5,
    "result_shard_bytes": 4096,
    "evidence_files": 1,
    "effective_points": 1,
    "data_errors": 0
  },
  "files": [
    {
      "path": "config-snapshot.json",
      "kind": "config_snapshot",
      "media_type": "application/json",
      "size_bytes": 8192,
      "sha256": "1111111111111111111111111111111111111111111111111111111111111111"
    },
    {
      "path": "summary.json",
      "kind": "summary",
      "media_type": "application/json",
      "size_bytes": 4096,
      "sha256": "2222222222222222222222222222222222222222222222222222222222222222"
    },
    {
      "path": "result.json",
      "kind": "result",
      "media_type": "application/json",
      "size_bytes": 65536,
      "sha256": "3333333333333333333333333333333333333333333333333333333333333333"
    },
    {
      "path": "result-shards/shard-0000.json",
      "kind": "result_row_shard",
      "media_type": "application/json",
      "size_bytes": 2048,
      "sha256": "6666666666666666666666666666666666666666666666666666666666666666"
    },
    {
      "path": "result-index/shard-0001.json",
      "kind": "result_index_shard",
      "media_type": "application/json",
      "size_bytes": 512,
      "sha256": "7777777777777777777777777777777777777777777777777777777777777777"
    },
    {
      "path": "result-index/shard-0002.json",
      "kind": "result_index_shard",
      "media_type": "application/json",
      "size_bytes": 512,
      "sha256": "8888888888888888888888888888888888888888888888888888888888888888"
    },
    {
      "path": "result-index/shard-0003.json",
      "kind": "result_index_shard",
      "media_type": "application/json",
      "size_bytes": 512,
      "sha256": "9999999999999999999999999999999999999999999999999999999999999999"
    },
    {
      "path": "result-index/shard-0007.json",
      "kind": "result_index_shard",
      "media_type": "application/json",
      "size_bytes": 512,
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    {
      "path": "evidence/ev_0123456789abcdef0123456789abcdef.json",
      "kind": "evidence",
      "media_type": "application/json",
      "size_bytes": 8192,
      "sha256": "5555555555555555555555555555555555555555555555555555555555555555"
    }
  ]
}
```

约束：

- `state` 固定为 `complete`；未完成 generation 不得进入 `generations/`。
- `producer.rule_version` 固定为 `7.0.0`。
- `files` 必须覆盖除 `manifest.json` 自身外的全部数据文件，必须包含且只包含一个 `config-snapshot.json`，不能遗漏 summary、`result.json` 根、任一 result row shard、任一 result index shard 或任一 evidence 文件。manifest 遗漏、重复或额外索引 shard 均 fail-closed。
- `files.path` 在 generation 内必须唯一；`files.kind` 与固定路径的对应关系为 `config_snapshot`、`summary`、`result`、`result_row_shard`、`result_index_shard`、`evidence`。row/index shard 的 `path` 必须分别匹配 `result-shards/shard-<4位小写十六进制>.json` 和 `result-index/shard-<4位小写十六进制>.json`。
- `current.json.files.result` 只索引根 `result.json`，不得指向 shard。根和每个 shard 的 `size_bytes`、`sha256` 必须与 manifest 条目、实际文件字节及根索引中的描述完全一致；shard 的根描述不得引用 manifest 未声明的文件。
- manifest 中 `config-snapshot.json` 的 size/SHA-256 必须与 `current.json.files.config_snapshot`、summary 和 result 根中的配置摘要一致。
- `counts.result_rows` 必须等于全部 row shard 的 `rows` 数之和；`result_row_shards`、`result_index_shards`、`result_shard_files` 和 `result_shard_bytes` 必须与 `files[]` 中的实际 shard 条目一一汇总，满足第 10.3 节预算。
- `selection.selected_files` 只记录实际进入 KPI prepare 的文件；范围外 CSV 不得被 stat、hash、open 或 read。
- `excluded_counts` 是纯路径筛选和已知配置排除统计，不包含逐点排除原因；逐点计数放在 result/evidence。
- `manifest.json` 完成后不可再修改；其自身摘要只记录在 `current.json.files.manifest`。

## 7. `summary.json`

summary 是任务概览和结果页首屏的轻量聚合，不包含 result 行、冻结配置全文、原始点或 evidence 内容。

```json
{
  "schema_version": "patrolx.kpi.summary/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "rule_version": "7.0.0",
  "config_snapshot_sha256": "1111111111111111111111111111111111111111111111111111111111111111",
  "generated_at": "2026-09-18T10:00:00.000Z",
  "result_state": "ready",
  "state_reason": null,
  "task_context": {
    "province": "DEMO_PROVINCE",
    "operator": "DEMO_OPERATOR",
    "product": "UMF",
    "version": "R24.1"
  },
  "counts": {
    "measurement_units_total": 1,
    "measurement_units_ready": 1,
    "measurement_units_empty": 0,
    "measurement_units_skipped": 0,
    "measurement_units_unjudgeable": 0,
    "measurement_units_configuration_conflict": 0,
    "measurement_units_data_error": 0,
    "metric_results_total": 1,
    "needs_attention_total": 1,
    "team_focus_total": 1,
    "all_metrics_total": 1,
    "data_error_total": 0,
    "unjudgeable_total": 0,
    "no_baseline_total": 0,
    "evidence_available_total": 1
  },
  "primary_behavior_counts": {
    "display_only": 0,
    "success_rate": 1,
    "failure_count": 0,
    "cpu_guard": 0,
    "memory_guard": 0
  },
  "units": [
    {
      "measurement_unit_id": "container_metric_unit",
      "measurement_unit_name": "容器媒体资源",
      "measurement_unit_name_en": "Container Media",
      "measurement_unit_type": "container_metric_unit",
      "status": "ready",
      "status_reason": null,
      "window": {
        "anchor_date": "2026-09-18",
        "start_at": "2026-09-15T16:00:00.000Z",
        "end_at": "2026-09-18T16:00:00.000Z",
        "timezone": "Asia/Shanghai"
      },
      "selection": {
        "volume": 0,
        "period_minutes": 15,
        "source_files": [
          {
            "source_file_id": "sf_0123456789abcdef0123456789abcdef",
            "relative_path": "extracted/KPI/container_metric_unit_15_0_202609180000.csv",
            "size_bytes": 12345,
            "sha256": "4444444444444444444444444444444444444444444444444444444444444444"
          }
        ]
      },
      "metric_results_total": 1,
      "needs_attention_total": 1
    }
  ]
}
```

`result_state` 语义：

| 值 | 语义 |
| --- | --- |
| `ready` | 所有范围内测量单元均有可用结果，且无跳过或数据异常 |
| `partial` | 至少一个单元有可用结果，同时存在跳过、不可判定或数据异常 |
| `empty` | 无匹配文件或无有效点；这是合法空结果 |
| `unjudgeable` | 有匹配数据但缺少可判定时间等关键条件，无法形成有效窗口 |

`state_reason` 固定枚举：

```text
null | no_matching_files | no_effective_points | no_valid_start_time |
partial_source_errors | configuration_conflict
```

对应关系固定为：

| `result_state` | 允许的 `state_reason` |
| --- | --- |
| `ready` | `null` |
| `partial` | `partial_source_errors`、`configuration_conflict` |
| `empty` | `no_matching_files`、`no_effective_points` |
| `unjudgeable` | `no_valid_start_time`、`configuration_conflict` |

`ready`、`partial`、`empty`、`unjudgeable` 四态均可成功发布。`partial` 存在配置冲突时 `state_reason` 必须为 `configuration_conflict`，否则必须为 `partial_source_errors`；`unjudgeable` 存在配置冲突时 `state_reason` 必须为 `configuration_conflict`，否则必须为 `no_valid_start_time`。`data_error` 只属于结果行或测量单元运行状态，不是 `KpiResultStateV7`；不得把 `partial` 或 `unjudgeable` 顶层状态改写为 `data_error`，且 `partial` 内仍可包含 `data_error` 行或单元。

summary 必须与 result 根及全部 shard 同 generation。发布器在冻结 generation 前校验全部内容；summary API 只读取 `current.json + summary.json`，不得为了复算计数读取 result 根、shard、manifest、config-snapshot、evidence、CSV 或原始点。文件间必须满足：

- `config_snapshot_sha256` 等于 current 与 manifest 文件索引中的 `config-snapshot.json` 摘要。
- `rule_version` 固定为 `7.0.0`，且必须等于 `config-snapshot.json.rule_version` 与 `manifest.producer.rule_version`。
- 六类 measurement unit 状态计数之和等于 `measurement_units_total`。
- `metric_results_total` 包含 `attention`、`normal`、`observe`、`no_baseline`、`unjudgeable`、`data_error` 全部结果行。
- `primary_behavior_counts` 各项之和等于 `metric_results_total`，且必须等于全部 result row shard 中 `rows[].primary_behavior` 的逐项汇总。
- `metric_results_total == sum(result_shards[].row_count)`，并等于全部 row shard 中实际 `rows` 数之和；row shard 的 `row_start` 必须从 0 连续覆盖到最后一行。
- `needs_attention_total == sum(views.needs_attention.index_shards[].entry_count)`。
- `team_focus_total == sum(views.team_focus.index_shards[].entry_count)`。
- `all_metrics_total == sum(views.all.index_shards[].entry_count)`。
- 三个视图的 `total`、根 `counts`、summary `counts` 与对应 index shard 的实际 `entries` 数必须逐项一致；空视图必须为空 descriptor 集合且 `total=0`，不得写空 fake shard。
- `evidence_available_total` 必须等于发布校验时 result 行 `evidence.available=true` 的计数；`manifest.counts.evidence_files` 必须等于 manifest 中 `kind=evidence` 的文件数。
- 每个 measurement unit 的窗口、周期、状态和 `metric_results_total` 必须与 result 根的 unit 摘要一致，且 root/shard 中该单元的 result 行数、窗口和周期必须一致。

`needs_attention_total` 不依赖 `team_focus` 标签；`team_focus_total` 不因需处理状态自动增加。

## 8. `result.json`、result row shard 与 result index shard

`result.json` 只是小于等于 4 MiB 的 generation 根索引，不保存结果行、完整视图 ID 数组、点位或 CSV 行。完整结果行只能写入 `result-shards/shard-<4位小写十六进制>.json`；三视图的稳定序位和 `result_id` 精确定位索引只能写入 `result-index/shard-<4位小写十六进制>.json`。`result-index` 的内部类型只由 `shard_kind=view|lookup` 区分，文件名不得包含 `row`、`view`、`lookup` 等第二种语义。

### 8.1 `result.json` 根索引

```json
{
  "schema_version": "patrolx.kpi.result/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "generated_at": "2026-09-18T10:00:00.000Z",
  "result_state": "ready",
  "state_reason": null,
  "config_snapshot": {
    "path": "config-snapshot.json",
    "size_bytes": 8192,
    "sha256": "1111111111111111111111111111111111111111111111111111111111111111"
  },
  "measurement_units": [
    {
      "measurement_unit_id": "container_metric_unit",
      "measurement_unit_name": "容器媒体资源",
      "measurement_unit_name_en": "Container Media",
      "measurement_unit_type": "container_metric_unit",
      "status": "ready",
      "status_reason": null,
      "window": {
        "anchor_date": "2026-09-18",
        "start_at": "2026-09-15T16:00:00.000Z",
        "end_at": "2026-09-18T16:00:00.000Z",
        "timezone": "Asia/Shanghai"
      },
      "selection": {
        "volume": 0,
        "period_minutes": 15,
        "source_files": [
          {
            "source_file_id": "sf_0123456789abcdef0123456789abcdef",
            "relative_path": "extracted/KPI/container_metric_unit_15_0_202609180000.csv",
            "size_bytes": 12345,
            "sha256": "4444444444444444444444444444444444444444444444444444444444444444"
          }
        ]
      }
    }
  ],
  "counts": {
    "metric_results_total": 1,
    "needs_attention_total": 1,
    "team_focus_total": 1,
    "all_metrics_total": 1,
    "evidence_files_total": 1
  },
  "primary_behavior_counts": {
    "display_only": 0,
    "success_rate": 1,
    "failure_count": 0,
    "cpu_guard": 0,
    "memory_guard": 0
  },
  "views": {
    "needs_attention": {
      "total": 1,
      "index_shards": [
        {
          "path": "result-index/shard-0001.json",
          "shard_kind": "view",
          "size_bytes": 512,
          "sha256": "7777777777777777777777777777777777777777777777777777777777777777",
          "entry_count": 1,
          "ordinal_start": 0,
          "ordinal_end": 0
        }
      ]
    },
    "team_focus": {
      "total": 1,
      "index_shards": [
        {
          "path": "result-index/shard-0002.json",
          "shard_kind": "view",
          "size_bytes": 512,
          "sha256": "8888888888888888888888888888888888888888888888888888888888888888",
          "entry_count": 1,
          "ordinal_start": 0,
          "ordinal_end": 0
        }
      ]
    },
    "all": {
      "total": 1,
      "index_shards": [
        {
          "path": "result-index/shard-0003.json",
          "shard_kind": "view",
          "size_bytes": 512,
          "sha256": "9999999999999999999999999999999999999999999999999999999999999999",
          "entry_count": 1,
          "ordinal_start": 0,
          "ordinal_end": 0
        }
      ]
    }
  },
  "lookup": {
    "algorithm": "u32(result_id[3:11], 16) % partition_count",
    "partition_count": 8,
    "partitions": [
      {
        "partition": 7,
        "index_shard": {
          "path": "result-index/shard-0007.json",
          "shard_kind": "lookup",
          "size_bytes": 512,
          "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "entry_count": 1
        }
      }
    ]
  },
  "result_shards": [
    {
      "path": "result-shards/shard-0000.json",
      "size_bytes": 2048,
      "sha256": "6666666666666666666666666666666666666666666666666666666666666666",
      "row_start": 0,
      "row_count": 1
    }
  ],
  "shard_totals": {
    "row_count": 1,
    "row_shard_count": 1,
    "index_shard_count": 4,
    "shard_file_count": 5,
    "shard_size_bytes": 4096,
    "max_shard_size_bytes": 2048,
    "max_row_shard_rows": 1
  }
}
```

根字段规则：

| 字段 | 规则 |
| --- | --- |
| `schema_version` | 固定为 `patrolx.kpi.result/1` |
| `task_id` / `generation_id` / `generated_at` / `result_state` / `state_reason` | 必须与 manifest、summary 和全部 shard 同 generation；状态枚举与第 7 节一致 |
| `config_snapshot` | 只引用 `config-snapshot.json`；`size_bytes`、`sha256` 必须与 current、manifest 和 summary 的配置摘要一致 |
| `measurement_units[]` | 只允许 `pod_metric_unit`、`container_metric_unit` 的冻结摘要；每个 ID 唯一，窗口、周期、状态和 source file 身份必须与全部 result 行一致 |
| `counts` | `metric_results_total`、三个视图 total 和 `evidence_files_total` 必须等于全部 shard/manifest 的发布校验汇总 |
| `primary_behavior_counts` | 五个固定主行为计数之和必须等于 `counts.metric_results_total` |
| `views.needs_attention.total` / `views.team_focus.total` / `views.all.total` | 每个 `total` 必须等于对应视图全部 `index_shards[].entry_count` 之和，且与 summary 对应 total 一致 |
| `views.needs_attention.index_shards[]` / `views.team_focus.index_shards[]` / `views.all.index_shards[]` | 每个视图只允许 0 或 1 个 view shard；空视图固定 `[] + total=0`，不写空 shard |
| `views.needs_attention.index_shards[].ordinal_start/end` / `views.team_focus.index_shards[].ordinal_start/end` / `views.all.index_shards[].ordinal_start/end` | 每个视图都必须覆盖 `0..total-1` 且无空洞；最后一个 descriptor 的 `ordinal_end + 1 == total` |
| `lookup.partition_count` | 固定为 `8` |
| `lookup.algorithm` | 固定为 `u32(result_id[3:11], 16) % partition_count`，即取 `result_id` 的 `kr_` 后 8 个十六进制字符，按无符号 32 位大端语义解释后取模 |
| `lookup.partitions[]` | `partition` 在 `0..7` 唯一；空分区不写条目。每个非空分区恰好一个 lookup shard；同一 `result_id` 只能落入一个分区 |
| `result_shards[]` | 按 `row_start` 升序连续；`row_start` 从 0 开始，前一项的 `row_start + row_count` 必须等于后一项的 `row_start`；最后一项必须覆盖全部 `row_count` |
| `shard_totals` | 必须是 root 和各 shard 的唯一预算汇总；满足第 10.3 节全部上限 |

根中的 `views` 只是三个具名视图的 descriptor 对象，不是完整视图数组；每个视图只允许 `total` 与 `index_shards[]`。根不得包含完整行数组，也不得直接包含或等价展开 `needs_attention`、`team_focus`、`all` 的完整 `result_id` 数组。独立字段 `results`、`items`、`series`、`points`、`source_rows` 以及任何包含原始 CSV 行的字段都不得出现在根或任一 result/index shard。根只能通过 `views.needs_attention.index_shards[]`、`views.team_focus.index_shards[]`、`views.all.index_shards[]`、`lookup.partitions[]`、`result_shards[]` 的 descriptor 和定位指针表达数据位置。

### 8.2 result row shard

```json
{
  "schema_version": "patrolx.kpi.result-shard/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "shard_kind": "result_rows",
  "shard_id": "0000",
  "row_start": 0,
  "row_count": 1,
  "rows": [
    {
      "result_id": "kr_0123456789abcdef0123456789abcdef",
      "measurement_unit_id": "container_metric_unit",
      "object": {
        "object_key": "demo-pod_demo-container",
        "display_name": "demo-pod-01"
      },
      "metric": {
        "metric_definition_id": "md_media_success_rate",
        "metric_id": "ME_MEDIA_CREATION_SUCCESS_RATE",
        "name_zh": "媒体资源创建成功率",
        "name_en": "Media Resource Creation Success Rate",
        "unit_code": "percent",
        "display_unit": "percent",
        "source_column": "Media Resource Creation Success Rate(%)"
      },
      "primary_behavior": "success_rate",
      "primary_behavior_label": "成功率关注",
      "additional_tags": [
        {
          "tag_id": "tag_team_focus",
          "code": "team_focus",
          "name": "团队关注",
          "color": "#1677FF"
        },
        {
          "tag_id": "tag_media",
          "code": "media",
          "name": "媒体",
          "color": null
        }
      ],
      "is_team_focus": true,
      "status": "attention",
      "status_reason": "success_rate_below_100",
      "status_detail": "当天最低成功率为 91.40%，低于 100%。",
      "today": {
        "date": "2026-09-18",
        "value": 91.4,
        "aggregation": "min",
        "unit": "percent",
        "point_count": 1
      },
      "trend": [
        {
          "date": "2026-09-18",
          "value": 91.4,
          "aggregation": "min",
          "point_count": 1
        }
      ],
      "baseline": {
        "status": "not_applicable",
        "value_percent": null,
        "frozen_at": null
      },
      "data_quality": {
        "input_point_count": 1,
        "effective_point_count": 1,
        "invalid_time_count": 0,
        "not_reliable_count": 0,
        "nonempty_cause_count": 0,
        "invalid_value_count": 0
      },
      "evidence": {
        "available": true,
        "evidence_id": "ev_0123456789abcdef0123456789abcdef",
        "unavailable_reason": null
      }
    }
  ]
}
```

row shard 约束：

- `schema_version` 固定为 `patrolx.kpi.result-shard/1`；`shard_kind` 固定为 `result_rows`；`shard_id` 为 4 位小写十六进制，且与文件名一致。
- `row_start` 是 generation 内零基逻辑行号；`row_count` 必须等于 `len(rows)`，范围为 `1..200`。空结果不得写空 row shard。
- 全部 row shard 按 root `result_shards[]` 顺序连续覆盖 `0..metric_results_total-1`；文件内 `rows` 顺序就是逻辑行顺序，禁止重复、跳号或乱序。
- `result_id` 在全部 row shard 中唯一。每个 row 必须且只能属于一个 row shard；`metric.unit_code` required、非空并等于 config-snapshot 与该结果 evidence 的 `unit_code`。
- `today.unit` required、非空并必须等于 `metric.unit_code`。`trend[]` 最多 3 个按 `Asia/Shanghai` 自然日聚合的元素，不得出现原始点。
- `additional_tags` 为 required、非 null 数组，每个元素只能包含以下四个 required 字段：`tag_id` 为 required/non-null string，`code` 为 required/non-null string，`name` 为 required/non-null string，`color` 为 required/nullable string 且仅允许显式 `null` 或 `#RRGGBB`。四个字段均原样投影到 `KpiTagRefV7`，不得回查当前标签；`is_team_focus` 必须与冻结标签中是否存在 `code="team_focus"` 一致。
- `evidence.evidence_id` 是发布时 intended ID，required、非空字符串、不得为 `null`；即使 evidence 文件缺失、损坏或不可读，也只能令 `available=false` 并填写 `unavailable_reason`，不得清空、替换或从 API 补齐该 ID。
- `today` 和 `trend` 只包含日级聚合；`aggregation` 固定为 `max | min | sum | latest`。CPU、成功率、失败数和内存分别使用 `max`、`min`、`sum`、`latest`。
- CPU 基线使用 `status=configured` 并给出 `value_percent`；无基线为 `missing`；非 CPU 为 `not_applicable`。`status_reason` 固定枚举为 `cpu_above_baseline | success_rate_below_100 | failure_count_positive | no_baseline | no_effective_points | no_valid_start_time | file_parse_error | invalid_metric_value | configuration_conflict | display_only | memory_trend_display_only | null`。
- row 不得嵌入 `frozen_config`、manifest、文件 hash 表、CSV 行、原始点、图表、HTML 或截图。配置依据只通过 root 的 `config_snapshot` 引用和 row 的冻结摘要表达。
- 数据异常必须使用 `data_error`，不得伪装成 `normal`；异常点不参与业务判定。

### 8.3 view index shard

```json
{
  "schema_version": "patrolx.kpi.result-index/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "shard_kind": "view",
  "shard_id": "0001",
  "view": "needs_attention",
  "ordinal_start": 0,
  "ordinal_end": 0,
  "entries": [
    {
      "ordinal": 0,
      "result_id": "kr_0123456789abcdef0123456789abcdef",
      "result_row_shard": "result-shards/shard-0000.json",
      "result_row_offset": 0
    }
  ]
}
```

view index 约束：

- `schema_version` 固定为 `patrolx.kpi.result-index/1`；`shard_kind` 固定为 `view`；`view` 只能是 `needs_attention | team_focus | all`；`shard_id` 为 4 位小写十六进制且与文件名一致。
- `needs_attention` 包含 `status=attention|unjudgeable|data_error` 的全部结果；`team_focus` 只包含冻结标签存在 `code="team_focus"` 的结果；`all` 包含全部结果。
- 对每个冻结 view，root `index_shards[]` 必须按 shard ordinal 升序；本契约以 `ordinal_start` 升序定义 shard ordinal，禁止按目录枚举或文件名猜测。`ordinal_start/ordinal_end` 必须等于首尾 entry 的 `ordinal`，并连续覆盖 root 声明的该 shard 范围。
- 每个 shard 内 `entries[]` 按 `ordinal` 升序；同 `ordinal` 再按文件 `result_id` 升序，即 API `metric_result_id` 升序。`ordinal` 从 0 开始且在一个视图内连续；分页必须先完成该稳定全序再切页。同一 generation 内顺序不可变，禁止跨页漂移。
- 每个 entry 只允许 `ordinal`、`result_id`、`result_row_shard`、`result_row_offset` 四个字段，禁止加入指标、对象、tag、状态、点位或其他过滤载荷。
- `result_row_shard` 必须引用同 generation、root `result_shards[]` 和 manifest 已声明的 row shard；`result_row_offset` 是零基数组下标，必须在目标 shard 的 `0..row_count-1` 内并命中同一 `result_id`。
- 空视图固定 `total=0`、`index_shards=[]`，不得写空 entries 的假 shard。任一 shard 必须 `≤4 MiB`，且只索引，不复制结果行。

### 8.4 lookup index shard

```json
{
  "schema_version": "patrolx.kpi.result-index/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "shard_kind": "lookup",
  "shard_id": "0007",
  "partition": 7,
  "entries": [
    {
      "result_id": "kr_0123456789abcdef0123456789abcdef",
      "result_row_shard": "result-shards/shard-0000.json",
      "result_row_offset": 0
    }
  ]
}
```

lookup index 约束：

- `shard_kind` 固定为 `lookup`；`partition` 固定为 `0..7`，必须等于 root 声明的 `u32(result_id[3:11], 16) % 8`。
- 每个 entry 只允许 `result_id`、`result_row_shard`、`result_row_offset` 三个字段。全部 `result_id` 必须在 generation 内唯一，并各出现一次。
- lookup shard 的 `shard_id` 在 root 的 partition 描述中唯一绑定，不得通过目录枚举猜测。空分区不写 shard；查找时计算 partition 后在 root 找到 descriptor，找不到即返回 `404 kpi_metric_result_not_found`，不得回退扫描其他 shard。
- `result_row_shard` 与 `result_row_offset` 的约束同 view index，必须精确命中 active result row。lookup 不得保存 evidence、manifest 内容、metric.unit_code 或任何其他可被 API 回填的字段。

### 8.5 API 投影边界

`kpi-v7-api.md` §5.9.1 是 result 文件到 v7 API DTO 的唯一逐字段投影矩阵。本节只声明文件侧的固定别名和 required/nullable 约束，不建立第二套投影表。只允许投影 §5.9.1 逐项列出的路径；未列出的文件字段不得进入 API，禁止按字段名自动映射、前缀展开、数组展开或任何默认补齐规则。

唯一别名只有以下三项：

| 文件字段 | API 字段 | 规则 |
| --- | --- | --- |
| result row `result_id` | `items[].metric_result_id` | 原值，不改写 |
| result row `today.unit` | `items[].today.daily_unit_code` | 原值，必须等于 `metric.unit_code` |
| result row `baseline.value_percent` | `items[].baseline.value` | 原值；仅 `unit_code=percent` 的基线有值 |

只有 §5.9.1 显式列出的同名字段才允许按同名同义投影；不得把本句扩展为未列字段的默认映射。`items[].status` 直接来自 result row `status`，API 和文件都只使用该字段作为判定事实；前端如需展示色，只能从 `status` 派生，不得写回 API 或文件。

result row `additional_tags[]` 的 required/nullable 与投影固定如下，且每个元素不得包含额外字段：

| 文件字段 | API 字段 | 类型 / required/nullable | 规则 |
| --- | --- | --- | --- |
| `additional_tags` | `additional_tags` | `KpiTagRefV7[]` / required / non-null | 容器 required/non-null；可为空数组，但元素仅按下列四行逐字段投影，禁止未列成员或整对象展开 |
| `additional_tags[].tag_id` | `additional_tags[].tag_id` | string / required / non-null | 原样；不回查当前标签 |
| `additional_tags[].code` | `additional_tags[].code` | string / required / non-null | 原样；不回查当前标签 |
| `additional_tags[].name` | `additional_tags[].name` | string / required / non-null | 原样；不回查当前标签 |
| `additional_tags[].color` | `additional_tags[].color` | string / required / nullable | 原样；仅允许显式 null 或 `#RRGGBB` |

result row `evidence` 对象及其三个字段均 required：`available` 为 required/non-null boolean，`evidence_id` 为 required/non-null 的发布时 intended ID，`unavailable_reason` 为 required/nullable enum。`available=false` 时也必须保留非空 `evidence_id`；不得清空、替换或从当前配置补齐。

evidence 文件到 `KpiMetricEvidenceV7` 的唯一映射以 `kpi-v7-api.md` §5.10.1 为准。evidence 根字段及全部嵌套字段均 required，nullable 必须显式写 `null`，数组必须显式写 `[]` 或实际元素；`metric.additional_tags[]` 的四个子字段也按上表相同的 required/nullable 规则投影。`metric.unit_code` 必须直接来自 evidence 文件，result 行只用于一致性校验。任一 required 字段缺失、非法或与 result 不一致时，evidence 下钻按 `schema_invalid` 失败，不得返回部分 DTO，也不得从 result、当前配置、默认值或展示文本补齐。

## 9. `evidence/<evidence_id>.json`

每个 evidence 文件只对应一个 `result_id`，保存该结果在最新有效 `StarTime` 所锚定的最近 3 个 `Asia/Shanghai` 自然日、分卷 0 和冻结周期内的点位。最新有效 `StarTime` 定义为全部选中 CSV 完整解析后，在分卷 0、冻结周期内且满足 `Reliability == "Reliable"`、`Cause.strip() == ""` 的可规范化记录中的最大 `StarTime`；该时间换算为 `Asia/Shanghai` 后取所在自然日及前两日作为窗口。指标值有效性只影响该点是否进入计算，不改变已冻结的窗口锚点。点位为空仍是合法 evidence 文件。

```json
{
  "schema_version": "patrolx.kpi.evidence/1",
  "task_id": "task_20260918_001",
  "generation_id": "g_20260918T100000Z_0123456789ab",
  "evidence_id": "ev_0123456789abcdef0123456789abcdef",
  "result_id": "kr_0123456789abcdef0123456789abcdef",
  "measurement_unit": {
    "measurement_unit_id": "container_metric_unit",
    "name_zh": "容器媒体资源",
    "measurement_unit_type": "container_metric_unit"
  },
  "object": {
    "object_key": "demo-pod_demo-container",
    "display_name": "demo-pod-01"
  },
  "metric": {
    "metric_definition_id": "md_media_success_rate",
    "metric_id": "ME_MEDIA_CREATION_SUCCESS_RATE",
    "name_zh": "媒体资源创建成功率",
    "name_en": "Media Resource Creation Success Rate",
    "unit_code": "percent",
    "display_unit": "percent",
    "primary_behavior": "success_rate",
    "source_column": "Media Resource Creation Success Rate(%)",
    "additional_tags": [
      {
        "tag_id": "tag_team_focus",
        "code": "team_focus",
        "name": "团队关注",
        "color": "#1677FF"
      },
      {
        "tag_id": "tag_media",
        "code": "media",
        "name": "媒体",
        "color": null
      }
    ]
  },
  "window": {
    "start_at": "2026-09-15T16:00:00.000Z",
    "end_at": "2026-09-18T16:00:00.000Z",
    "timezone": "Asia/Shanghai"
  },
  "selection": {
    "volume": 0,
    "period_minutes": 15,
    "source_files": [
      {
        "source_file_id": "sf_0123456789abcdef0123456789abcdef",
        "relative_path": "extracted/KPI/container_metric_unit_15_0_202609180000.csv",
        "size_bytes": 12345,
        "sha256": "4444444444444444444444444444444444444444444444444444444444444444"
      }
    ]
  },
  "baseline": {
    "status": "not_applicable",
    "value_percent": null,
    "frozen_at": null
  },
  "summary": {
    "input_point_count": 1,
    "point_count": 1,
    "effective_point_count": 1,
    "invalid_time_count": 0,
    "not_reliable_count": 0,
    "nonempty_cause_count": 0,
    "invalid_value_count": 0
  },
  "daily_summary": [
    {
      "date": "2026-09-18",
      "value": 91.4,
      "aggregation": "min",
      "point_count": 1
    }
  ],
  "points": [
    {
      "object_key": "demo-pod_demo-container",
      "measured_at": "2026-09-18T02:00:00.000Z",
      "star_at": "2026-09-18T02:00:00.000Z",
      "end_at": "2026-09-18T02:15:00.000Z",
      "value": 91.4,
      "reliability": "Reliable",
      "cause": "",
      "included_in_calculation": true,
      "exclusion_reason": null,
      "source_file_id": "sf_0123456789abcdef0123456789abcdef",
      "source_line": 2
    }
  ],
  "sources": [
    {
      "source_file_id": "sf_0123456789abcdef0123456789abcdef",
      "relative_path": "extracted/KPI/container_metric_unit_15_0_202609180000.csv",
      "period_minutes": 15,
      "volume": 0,
      "row_count": 1
    }
  ],
  "data_errors": [],
  "empty_state": null
}
```

约束：

- 每个 evidence 文件只对应一个 `result_id`、一个测量单元和一个对象，文件名为 `evidence/<evidence_id>.json`，文件内 `evidence_id` 必须与文件名一致。
- 只写入冻结窗口内的点位；不得混入窗口外数据、非分卷 0 数据或其他周期。有效点条件固定为 `Reliability == "Reliable"` 且 `Cause.strip() == ""`。
- `metric.unit_code` 是 evidence 文件中的 required、非空字段，必须与 config-snapshot 的对应 metric definition、active result 行的 `metric.unit_code` 完全一致。`display_unit` 只用于展示；不得从 `display_unit`、指标名或 result 行反推、补齐 `unit_code`。
- `points` 必须存在。空结果固定为 `points=[]`、`empty_state="no_points"`；非空结果 `empty_state=null`。
- 空点仍是成功读取：读取接口返回 `200`，不得把 `no_points` 映射为 `424`。
- 空窗口不得因为 `points=[]` 省略 evidence 文件；必须生成文件并在 result 中保留可下钻的 intended `evidence_id`。`summary.input_point_count`、`point_count`、`effective_point_count` 与 `daily_summary[].point_count` 必须按实际文件内容统计。
- `reliability`、`cause` 原样保存安全截断后的值；可靠性不为 `Reliable` 或 `Cause.strip()` 非空的点写入 evidence，但 `included_in_calculation=false`。
- 非法时间、非法数值等不可安全转换为点对象的记录进入 `data_errors`，不得静默丢弃。
- `included_in_calculation=false` 时 `exclusion_reason` 必须为 `not_reliable | nonempty_cause`；否则为 `null`。
- evidence 不得保存图表、前端组件、报告 HTML、截图或绝对路径。
- evidence 根字段及全部嵌套字段均为 required 的闭合 Schema；nullable 字段必须显式写 `null`，数组必须显式写 `[]` 或实际元素。evidence 全字段按 `kpi-v7-api.md` §5.10.1 逐字段矩阵投影；只有该矩阵显式列出的同名字段可使用同名映射，不得对未列字段作默认投影。`metric.additional_tags[]` 为 required/non-null 数组，四个子字段 `tag_id/code/name` 为 required/non-null，`color` 为 required/nullable 且仅允许显式 null 或 `#RRGGBB`。`metric.unit_code` 必须从 evidence 文件直接投影，禁止 API 从 result 行补齐。任一 required 字段缺失、类型非法、`metric.unit_code` 不一致、文件缺失、损坏或不可读只影响当前下钻，返回 `424 kpi_evidence_unavailable`；缺失字段的 `detail.reason=schema_invalid`，不得影响 summary、metrics 首屏。
- result 行 `evidence.available` 是发布时冻结的 intended availability；发布后文件损坏不得回写 `available`。result 行 `evidence.evidence_id` 始终 required、非空；`available=false`、`424.detail.evidence_id` 和 manifest 中目标文件身份均使用同一个 intended ID。
- 合法空窗口必须令 `available=true`；只有发布时已确定无法生成目标文件，或运行时探测到文件缺失/损坏/不可读，才使用 unavailable 语义。运行时探测不得修改 generation。

## 10. 哈希、文件索引、读取预算与 worker 引用

### 10.1 generation 内所有权

| 文件 | 所有者 | 是否进入 manifest `files` | 是否进入 current `files` | 读取用途 |
| --- | --- | --- | --- | --- |
| `config-snapshot.json` | generation | 是，且恰好一条 | 是 | 发布校验、诊断、冻结配置追溯 |
| `manifest.json` | generation | 否，不能自引用 | 是 | 全文件索引和 evidence 定点校验 |
| `summary.json` | generation | 是，且恰好一条 | 是 | 首屏摘要 |
| `result.json` 根 | generation | 是，且恰好一条 `kind=result` | 是 | metrics 根索引 |
| `result-shards/shard-<4位小写十六进制>.json` | generation | 是，每个 row shard 一条 `kind=result_row_shard` | 否 | metrics 当前页结果行 |
| `result-index/shard-<4位小写十六进制>.json` | generation | 是，每个 index shard 一条 `kind=result_index_shard` | 否 | metrics 视图分页定位、evidence 查找与行定位 |
| `evidence/<evidence_id>.json` | generation | 是，每个存在文件一条 `kind=evidence` | 否 | 单结果按需下钻 |
| `current.json`、`publish-intent.json`、`publish-commit.json` | publisher | 否，位于 generation 外 | 不适用 | active 指针、发布恢复证据 |

所有 generation 数据文件必须由父进程统一写入。worker、进程池和 spawn 返回值不得携带完整 CSV、完整 result/index shard、完整 evidence 或 parser 行。

### 10.2 哈希与跨文件约束

- manifest `files` 必须覆盖除 `manifest.json` 自身外 generation 内的全部数据文件：恰好一个 config-snapshot、一个 summary、一个 result 根、全部 row/index shard 和全部存在 evidence；不得遗漏、重复或索引不存在文件。
- manifest 中 config-snapshot、summary、result 根、每个 row/index shard 和每个 evidence 的 `size_bytes`/`sha256` 必须与实际普通文件字节一致。
- `current.files.config_snapshot`、`current.files.summary`、`current.files.result` 必须分别等于 manifest 对应条目；`current.files.manifest` 必须等于实际 `manifest.json` 字节。manifest 不包含自身摘要。
- root `result_shards[]`、`views.needs_attention.index_shards[]`、`views.team_focus.index_shards[]`、`views.all.index_shards[]` 和 `lookup.partitions[].index_shard` 中的 shard path、size、SHA-256、entry/row count 必须同时等于实际 shard、manifest 条目和 current 中 result 根的字节身份。
- summary `config_snapshot_sha256`、root `config_snapshot.sha256` 必须等于 `current.files.config_snapshot.sha256` 和 manifest 配置条目。
- config-snapshot、manifest、summary、result 根、全部 row/index shard 和全部 evidence 的 `task_id`/`generation_id` 必须一致；row/index 的 shard ID 必须与文件名一致；index 只能引用同 generation row shard，且 offset 必须命中同一 `result_id`。
- `result_state`、`state_reason`、measurement unit 摘要、counts、三视图 total、lookup partition 分布和 evidence intended ID 必须跨 config-snapshot、manifest、summary、root、shards 与 evidence 校验一致。
- evidence 文件 hash 只写入 manifest。evidence API 先按第 10.3 节读取 current/root/一个 lookup/一个 row/manifest，再在 manifest 中定位目标 evidence 条目；最后只校验该单文件。不得枚举 evidence 目录。
- 目标 evidence 的 size/SHA-256 不匹配按 `424 kpi_evidence_unavailable` 的 `file_corrupt` 处理；Schema 不合法或缺少 required `metric.unit_code` 按 `schema_invalid`，读取失败按 `read_failed`。current、manifest、summary、root、index 或 row shard 的哈希链/跨文件一致性失败按 `500 kpi_result_manifest_mismatch` 处理。
- 发布时由发布器读取并校验全部文件；summary/metrics 正常读取不得校验整代文件或扫描未请求 shard。

### 10.3 冻结结果预算与读取边界

| 预算 | 上限 |
| --- | --- |
| `result.json` 根索引单文件 | `≤4 MiB` |
| 逻辑 result 行 | `≤10000` |
| `result-shards/` + `result-index/` shard 文件总数 | `≤64` |
| 全部 shard 文件总大小 | `≤64 MiB` |
| 任一 shard 单文件 | `≤4 MiB` |
| 任一 result row shard 行数 | `≤200` |

任一上限先到即发布 fail-closed。root `shard_totals`、manifest counts 和实际文件必须同时满足预算；不得用分页全扫、全量 `result.json`、目录枚举或拆分 shard 绕过限制。root 不得超过 4 MiB，完整结果行不得超过 10,000；单个 row shard 不得超过 200 行，全部 row/index shard 合计不得超过 64 个文件和 64 MiB。

| 接口 | 每请求允许读取的 KPI 文件 | 明确禁止 |
| --- | --- | --- |
| summary | 恰好 `current.json + summary.json` | manifest、config-snapshot、result 根、全部 shard、evidence、CSV、原始点 |
| metrics | `current.json + result.json` 根索引 + 至多 8 个 `result-shards/`/`result-index/` shard 文件 | manifest、config-snapshot、evidence、CSV、原始点；禁止读取第 9 个 shard |
| evidence | `current.json + result.json` 根索引 + 至多 1 个 lookup index shard + 至多 1 个 result row shard + `manifest.json` + 恰好 1 个目标 evidence | config-snapshot、其他 evidence、CSV、原始点；禁止读取 view index、其他 lookup/row shard |

- metrics 的 8 个 shard 计数是本次请求实际打开的文件总数，view index 和 row shard 都计入；不得通过目录枚举、重复打开同一路径或先加载其他请求缓存规避。若所需页无法在 8 个 shard 内确定，必须按 `500 kpi_result_manifest_mismatch` fail-closed，不得全扫或返回伪分页。
- evidence 先用 request `metric_result_id` 计算 lookup partition，读取 root 声明的至多一个 lookup shard；再用唯一命中 entry 读取至多一个 row shard并校验 offset。root 无该 partition 或 lookup/row 不命中时返回 `404 kpi_metric_result_not_found`，不读取 evidence。
- summary、metrics、evidence 取得共享任务锁后重新读取 current；持有共享锁直到本请求声明的全部 generation 文件和校验完成。所有路径均以 generation 根解析并拒绝绝对路径、反斜杠、空片段、`.`、`..`、越界和符号链接。
- 响应设置 `ETag` / `If-None-Match`；任务结果按私有数据返回，默认 `Cache-Control: private, no-store`。

### 10.4 `KpiUnitBundleRef`

`KpiUnitBundleRef` 是 worker → 父进程 spawn 边界唯一允许的大数据引用。对象必须恰好包含以下五个 required 字段，`additionalProperties=false`，不得携带 parser 行、CSV 内容、result、evidence、压缩包字节或其他大载荷。

```json
{
  "prepared_relative_path": "prepared/kpi.measurement_units/container_metric_unit.bundle.json",
  "schema": "patrolx.kpi.unit-bundle/1",
  "size": 1048576,
  "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "row_count": 12000
}
```

| 字段 | 约束 |
| --- | --- |
| `prepared_relative_path` | string，长度 `1..1024`；相对 `output/<task_id>/` 的 POSIX 相对路径；必须位于 `prepared/<owner_code>/` 下；禁止 NUL、绝对路径、反斜杠、空片段、`.`、`..`、路径越界和符号链接 |
| `schema` | 固定为 `patrolx.kpi.unit-bundle/1` |
| `size` | integer，`1..1073741824` 字节（`1 B..1 GiB`） |
| `sha256` | 64 位小写十六进制 |
| `row_count` | integer，`0..10000000` |

聚合约束：

- 单个 `UnitOutcome` 最多 64 个 `KpiUnitBundleRef`。
- 全部 refs 的 `size` 合计 `≤4 GiB`。
- 全部 refs 的 `row_count` 合计 `≤20000000`。
- 任一 ref 超限、字段缺失/多余、类型错误、路径非法或聚合超限时整个 unit outcome 为 `error`，worker 输出不得被父进程接收。

父进程必须逐项重新打开 `prepared_relative_path` 指向的普通文件，重新执行路径链安全校验，并校验实际 size、SHA-256、bundle 内 `schema=patrolx.kpi.unit-bundle/1` 和实际 `row_count`。任一不一致即拒绝该 ref；不得信任 worker 返回的大小、哈希、行数或 `stat` 结果。

### 10.5 KPI prepare 缓存固定 disabled

- KPI 私有 prepare 固定 `cache_policy=disabled`，不得读取、探测、写入或删除通用 prepare marker。
- 不得计算、查询或比较 owner Python 文件 SHA-256 来命中/复用缓存；KPI prepare 每次执行都必须生成新的 KPI snapshot generation，复用只服从 generation 发布协议。
- 毒 marker 验收夹具固定为 `prepared/<owner_code>/.prepare.sha256`，其中写入伪 owner SHA 和伪产物引用。在线任务与 `verify-one --rule kpi.measurement_units` 必须走同一 prepare/selector 路径，并分别断言该 marker 的 `open`、`stat`、`read`、`write` 计数均为 `0`。
- 同一验收还必须断言 owner Python 文件 SHA-256 的计算次数和查询次数均为 `0`，毒 marker 未被消费、未被改写，且在线与 `verify-one` 都产生新的 snapshot generation。

## 11. 发布、fsync 与原子切换协议

发布由单一任务发布者执行。发布者必须在整个事务中持有 `output/<task_id>/.kpi-result.lock` 独占写锁，并在修改任何发布现场前完成恢复闸门。同一任务不得并发 publish、GC 或 purge。

固定顺序不可重排：

1. 获取独占任务锁；解析残留 `publish-intent.json`、`publish-commit.json` 和临时文件并完成第 12 节恢复闸门；清理可证明无效的上一事务残留。恢复完成后读取已提交事务的 `publish_epoch`，新 intent 固定使用 `publish_epoch + 1`；旧 commit 在新 intent 创建后视为历史 epoch，只有与 intent 的 epoch、transaction 和候选 generation 全部匹配时才参与新事务判定。
2. 在 `kpi/.staging/<generation_id>/` 写入全部 config-snapshot、summary、result 根、row/index shard 和 evidence，manifest 最后写入；每个文件均执行 `flush()` 与 `fsync(file)`，全部文件持久化后再对 generation 各子目录和 generation 根目录执行目录 `fsync`。
3. 重新读取实际文件字节，校验 manifest/root/row/index shard/evidence 的文件集合、路径、普通文件、无符号链接、size/SHA-256、Schema、预算、连续 row 范围、视图/lookup 定位、counts 和跨文件身份。
4. 在同一文件系统执行 `os.replace(.staging/<generation_id>, generations/<generation_id>)`；对 renamed generation 目录和 `generations/` 父目录分别执行目录 `fsync`。此后 generation 不可原地修改。
5. 持久化 `publish-intent.json`。该标记必须原子写入，并保存旧 current 原始字节、候选 generation/current 身份和恢复所需验证字段。
6. 以 `publish-intent.candidate.current.raw_bytes_base64` 的精确字节写入 `current.json.tmp-<transaction_id>`，执行 `flush()` 和 `fsync(file)`。
7. 执行 `os.replace(current.json.tmp-<transaction_id>, current.json)`。
8. 对 `kpi/` 目录执行 `fsync`。只有这一步成功后，文件系统发布才算 committed；此前任何 process exit 都不得视为成功。
9. 持久化 `publish-commit.json`。该标记只能记录已经由步骤 7 + 8 证明完成文件系统提交的候选；它本身不是新的文件系统提交点，也不能让候选提前可见。commit 必须经临时文件 `flush + fsync`、同目录 `os.replace()` 和 `kpi/` 目录 `fsync` 完成；旧 commit 不得与新 intent 混合判定。未完成 commit 持久化时任务不得进入 `completed`。
10. 只有步骤 9 的 `publish-commit.json` 文件及 `kpi/` 目录 `fsync` 均已成功后，才可在持有同一独占锁的情况下，以任务文件锁 → 单任务 DB 状态事务的顺序把任务幂等推进到 `completed`。DB 终态写入失败不得回滚已提交文件系统，但任务不得被误报 completed。

所有步骤失败都立即停止后续步骤。不得直接修改 active generation 中任何文件，不得按目录时间猜测 active generation，不得只替换 root/manifest/summary/部分 shard 或以“最新目录”形成混合 generation。

### 11.1 `publish-intent.json`

```json
{
  "schema_version": "patrolx.kpi.publish-intent/1",
  "transaction_id": "pub_20260918T100000Z_0123456789ab",
  "publish_epoch": 7,
  "task_id": "task_20260918_001",
  "created_at": "2026-09-18T10:00:00.100Z",
  "candidate": {
    "generation_id": "g_20260918T100000Z_0123456789ab",
    "generation_dir": "generations/g_20260918T100000Z_0123456789ab",
    "manifest": {
      "path": "manifest.json",
      "size_bytes": 2048,
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
    },
    "current": {
      "path": "current.json",
      "size_bytes": 1024,
      "sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
      "raw_bytes_base64": "<<<候选 current.json 的完整 UTF-8 JSON 字节，小写 base64>>>"
    }
  },
  "old_current": null
}
```

`old_current` 存在时必须是：

```json
{
  "path": "current.json",
  "size_bytes": 1024,
  "sha256": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
  "raw_bytes_base64": "<<<旧 current.json 的完整原始字节，小写 base64>>>"
}
```

- `old_current=null` 只能用于首次发布且发布开始时不存在 current；不得用空对象、空字符串或零字节冒充 null。
- `candidate.current.raw_bytes_base64` 必须是候选 `current.json` 的完整精确字节编码，`sha256`/`size_bytes` 必须匹配解码后的字节。候选 generation、manifest、current 和 transaction 身份必须互相一致。
- 若存在旧 current，intent 必须保存其完整原始字节、size 和 SHA-256；恢复不得从旧 generation 重建或格式化旧 current。
- intent 只能在 generation rename + 目录 fsync 成功后写入，写入或 fsync 失败时不得继续 current 切换。完成后的 intent 不可原地改写；新事务只能在前一事务恢复并清理后创建。

### 11.2 `publish-commit.json`

```json
{
  "schema_version": "patrolx.kpi.publish-commit/1",
  "transaction_id": "pub_20260918T100000Z_0123456789ab",
  "publish_epoch": 7,
  "task_id": "task_20260918_001",
  "candidate_generation_id": "g_20260918T100000Z_0123456789ab",
  "generation_dir": "generations/g_20260918T100000Z_0123456789ab",
  "manifest": {
    "path": "manifest.json",
    "size_bytes": 2048,
    "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
  },
  "current": {
    "path": "current.json",
    "size_bytes": 1024,
    "sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  },
  "filesystem_commit_complete": true,
  "committed_at": "2026-09-18T10:00:00.123Z"
}
```

- commit 只记录已完成 current replace + `kpi/` 目录 fsync 的唯一候选，不保存旧 current，也不构成新的提交点。
- `publish_epoch` 必须与本事务 intent 精确相等，并在同一任务内单调递增；epoch、transaction、candidate generation/current 或 manifest 任一不匹配时，commit 属于历史或其他事务，不能作为成功证据。
- commit 存在但 current 不等于其记录、candidate generation 不完整、manifest/root/shard 不一致或 transaction 不匹配时，不得当作成功；必须进入第 12 节 uncertain/恢复判定。
- commit 写入失败不自动回滚已证明完成的文件系统提交；恢复可依据有效 intent、候选 current 字节和完整 generation 幂等重建 commit 并推进任务状态。
- intent/commit 均使用临时文件 `.<name>.tmp-<transaction_id>`、`flush + fsync`、同目录 `os.replace` 和 `kpi/` 目录 `fsync` 持久化。半写、缺失、无法解析或 hash/cross-check 不匹配的 marker 都不是成功证据。

## 12. kill/fsync/replace 恢复矩阵

恢复闸门始终在独占任务锁内、任何 reader 读取 current 之前执行。恢复先严格解析 marker，再比较 current 原始字节与 intent 的 `old_current`/`candidate.current`：

- **old-proven**：old current 字节完整、hash/size 匹配 intent，且旧 generation 全链校验通过。恢复可以清理候选和标记，旧结果继续活动。
- **candidate-proven**：current 字节完整、hash/size 等于候选 current，候选 generation 全链校验通过，且 current replace 已发生。此时只能前向收敛，不得回滚为新旧混合。
- **unknown**：current 缺失、解析失败、大小/hash 既非 old 也非 candidate、marker 半写/不匹配、两代链不完整或目录 fsync/回滚无法证明。unknown 时不得对外暴露任何新旧混合内容。

| 失败/中断点 | 持久观察 | 恢复动作与可读结果 |
| --- | --- | --- |
| staging 写入中或逐文件 fsync 失败 | 无 generation rename，current 未变化 | 停止发布；保留完整 old current（如有），清理不完整 staging；首次发布返回 `409 kpi_result_not_ready(detail.reason="publish_failed")` |
| manifest/root/shard/evidence 跨文件校验失败 | 新 generation 尚在 staging，current 未变化 | 不 rename；保留 old current（如有），删除/隔离 staging 并 fail-closed |
| generation rename 或 generation/`generations/` 目录 fsync 失败 | candidate 未取得可信 durable 目录身份，current 未变化 | 保留 old current（如有）；未引用目录不得提升；首次发布返回 `publish_failed` |
| 在 generation rename 后、intent 写入前崩溃 | current 仍为 old 或不存在，无有效 intent | 保留 old current；将未引用 generation 视为孤儿，后续 GC；不得按目录时间激活 |
| intent 写入或 fsync 失败 | current 未切换；intent 缺失/半写/不匹配 | 不得继续 current 切换；old current 可继续服务，首次发布返回 `publish_failed`；malformed intent 不是成功证据 |
| current 临时文件写入/fsync 失败 | 目标 `current.json` 仍为 old 或不存在 | 保留 old current（如有）；删除临时文件并结束本次发布；首次发布返回 `publish_failed` |
| `os.replace` 失败 | current 仍为 old 或不存在 | 保留 old current（如有）；删除临时文件；首次发布返回 `publish_failed` |
| replace 成功后 `kpi/` 目录 fsync 失败 | current 可能已是 candidate，但提交耐久性未证明 | 若 old current 存在，按 intent 原始字节原子恢复 old 并再次 fsync；只有恢复/fsync 证明成功才保留旧结果并返回失败；否则 `500 kpi_publish_state_uncertain`。首次发布无 old 时尝试移除 candidate current 并 fsync，不能证明则 uncertain |
| replace + `kpi/` fsync 成功后、commit marker 前崩溃 | current=candidate，intent 完整，候选全链通过 | 重新 fsync `kpi/` 后可证明 committed；幂等写 commit 并推进任务 `completed`；对外只服务完整 candidate |
| commit marker 写入/fsync 失败 | 文件系统提交已经完成但 marker 可能缺失/半写 | 只能前向恢复：验证 candidate-proven 后重建 commit；不得回滚为旧结果。无法证明 candidate/current 身份时 uncertain |
| 任务 `completed` DB 状态写入失败 | 文件系统已 committed，commit 可存在，任务状态未完成 | 保持结果读取闸门，按任务文件锁 → DB 状态事务幂等重试；在成功前不得暴露新旧混合，无法完成时 `kpi_publish_state_uncertain` |
| commit 存在但 current 不匹配/invalid，或 current 未知 | 无法证明 old/candidate | 返回 `500 kpi_publish_state_uncertain`；隔离事务现场，不提供任何 mixed view |

统一规则：

- 首次发布且没有可用 old current、又未完成 candidate 文件系统提交时，读取返回 `409 kpi_result_not_ready`，`detail.reason="publish_failed"`。
- 有 old current 且 recovery 可证明时，旧 generation 必须继续完整可读；失败的候选不得部分替换旧文件。
- 一旦证明 current replace + `kpi/` fsync 已完成，恢复只能幂等补 commit/task 状态，不得回滚到候选半完成事务状态。
- 缺失、半写、hash 不匹配、epoch 不匹配或 transaction 不匹配的 intent/commit 不得视为成功；若其存在使 old/candidate 无法唯一判定，返回 `500 kpi_publish_state_uncertain`。
- reader 不能在候选发布未收敛时自行选目录、拼 generation 或从 `.staging/` 读取；恢复未完成时保持 `busy`、`not_ready` 或 `uncertain` 的稳定失败语义。

## 13. 锁、generation 保留与 GC

### 13.1 共享读锁与独占写锁

- 唯一稳定锁路径固定为 `output/<task_id>/.kpi-result.lock`，位于 `kpi/` 清理边界之外。锁文件必须是任务目录直接子普通文件，不得是符号链接，任务存续期间不得 unlink、rename 或 replace。
- summary、metrics、evidence 请求持共享读锁；publish、generation GC 和 KPI purge 持独占写锁。不同 task 的锁互不阻塞。
- reader 获取锁最多等待 2 秒；writer 最多等待 30 秒。任一超时返回 `409 kpi_result_busy`，不得把锁文件存在、mtime、PID 文本或 lease 猜测为持锁状态。进程崩溃由操作系统释放 advisory lock。
- reader 取得共享锁后必须重新读取 current，并持锁到本请求允许的全部文件打开、校验和读取完成。writer 必须先取得独占锁，再读取/修改 current、marker、generation 或 purge 边界。
- 固定锁顺序为任务文件锁 → 单任务 DB 状态事务；不得在持有单任务 DB 写事务时反向等待任务文件锁。
- `kpi_v7_task_publication_states` 只能投影文件系统已证明的状态；每次 DB 更新必须同时匹配 `task_id + publish_epoch + transaction_id + current_generation_id`，旧 epoch 的延迟写入必须 no-op。
- 读到 `publish-intent.json`/`publish-commit.json` 未收敛事务时，reader 不得读取候选 generation。应先完成恢复闸门；等待锁超时返回 `kpi_result_busy`，可证明尚未发布且无当前结果时返回 `kpi_result_not_ready`，无法唯一判定时返回 `kpi_publish_state_uncertain`。

### 13.2 generation 保留与 GC

- 成功发布后保留 active current generation 和 current 声明的最近一个 previous generation；`previous_generation_id` 与 `previous_manifest` 必须同时存在或同时为 `null`。
- active 和 previous 的 manifest、config-snapshot、summary、result 根、全部 row/index shard 和 evidence 均不可变。previous 只用于回滚、保留和诊断；公共 v7 读取只服务 active current。
- generation GC 必须取得同一 `output/<task_id>/.kpi-result.lock` 独占写锁，先执行第 12 节恢复闸门，再等待该任务全部 reader 释放后清理。GC 与 publish/purge 不得并行。
- GC 只能删除 active/previous 之外、可证明未被任何 current/intent 引用的 generation，以及可证明无效的 `.staging` 和事务临时文件。禁止删除 lock file、`output/<task_id>/`、uploads、报告、任务元数据或配置资产。
- GC 必须幂等：目录已不存在、临时文件已清理或上一轮 GC 中断，都能在下次独占锁事务中重新核对并继续；不得因目录缺失把 active/previous 置空或改写 current。
- 旧任务没有 v7 current 时返回 `409 task_result_requires_rebuild`；GC 和读取均不得触发重建、旧表查询或隐式全量重算。

## 14. 清理边界、独占锁与幂等恢复

### 14.1 KPI purge 可以删除

- `output/<task_id>/kpi/.staging/`
- `output/<task_id>/kpi/generations/`
- `output/<task_id>/kpi/current.json`
- `output/<task_id>/kpi/publish-intent.json`
- `output/<task_id>/kpi/publish-commit.json`
- 最终的空 `output/<task_id>/kpi/` 目录

KPI purge 的删除根只能是 `output/<task_id>/kpi/`，且必须先取得 `output/<task_id>/.kpi-result.lock` 独占写锁、完成恢复闸门并等待全部共享 reader 释放。锁文件位于删除边界之外，必须保留；`output/<task_id>/` 也必须保留。

### 14.2 KPI purge 不得删除

- `output/<task_id>/.kpi-result.lock`
- `output/<task_id>/` 本身
- `uploads/<task_id>/` 及其中原始上传包
- 原始压缩包、台账、设备、观测、变更审计
- 测量单元、对象、指标定义、指标绑定、标签、标签分配、基线、基线修订和配置审计
- 规则归属、用户、认证、迁移记录、清理任务和其他长期配置资产
- 不属于当前 task 的输出目录

### 14.3 purge 幂等与旧 KPI 数据

- purge 是幂等操作：同一任务重复执行时，若 `kpi/` 已不存在，直接核对锁文件仍存在且边界外资产未改变，返回已清理结果；若删除只完成一部分，则保留 current 不可读，继续完成删除或保持稳定失败，绝不允许新/旧 generation 混合暴露。
- 中断恢复只能继续 purge 同一任务目录，不能通过目录时间、`latest` 猜测 generation，也不能把 `.staging` 或残留 shard 当作结果。
- 旧 KPI 表、旧日聚合、旧原始点、旧 scope/result 文件和旧 API 不迁移、不回填。新链路不得读旧 KPI 表或旧结果文件，也不得向旧表或旧结果文件双写。
- 旧 API 不得代理到 v7，v7 不得回退调用旧 API。旧任务只能显式重建并重新发布 v7 generation，不得在打开结果页时隐式重算。
- 删除旧结构必须使用明确表名/文件 allowlist，禁止 `%kpi%`、`kpi_*` 宽泛匹配或动态发现。

### 14.4 清理后读取

- 只有当前 active run 的精确 completed purge fence 成立、且 `output/<task_id>/kpi/` 不存在时，读取才返回 `410 scene_cleaned`。这是冻结清理态的唯一起点；任意历史 run、任意 job 存在或仅锁文件存在都不构成 `scene_cleaned`。
- purge 过程中或无法证明清理完成时不得返回 `scene_cleaned`；可返回 `kpi_result_busy`、`kpi_result_not_ready` 或 `kpi_publish_state_uncertain`，但不得返回部分 result、shard 或 evidence。
- 清理失败不得把 current 指向半删除目录；必须保留可诊断的任务现场和稳定失败原因。所有清理状态文案统一为 `scene_cleaned`，不得定义其他替代对外状态。

### 14.5 completed purge fence 与 run/epoch

- KPI retention purge 固定使用 `task_data_purge_jobs.job_kind="kpi_v7"`，completed purge fence 身份固定为 `(task_id, run_id, run_epoch, job_kind)`。`task_data_purge_jobs` 必须持久化 required 非空 `run_id` 和 required 非负整数 `run_epoch`；仅凭同一 `task_id` 存在任意 job 不得形成 fence。
- 只有精确匹配 `(task_id, run_id, run_epoch, job_kind="kpi_v7")`、`status="completed"` 且 `completed_at` 非 `null` 的记录才是 completed fence。pending、running、failed、run/epoch 不匹配或其他 `job_kind` 都不是 fence；`410 scene_cleaned` 还必须同时满足 `output/<task_id>/kpi/` 不存在。
- 同一 `task_id` 的新 run 必须在任务生命周期事务中分配新的 `run_id` 和严格大于旧 run 的 `run_epoch`，并以 `(task_id, run_id, run_epoch)` 作为 active run 身份。新 run 可以越过旧 `kpi_v7` completed fence 启动；旧 fence 保留为历史记录，不物理删除、不改写为新 run。新 run 在首次成功发布前没有 current，读取返回 `409 kpi_result_not_ready`，不得继承旧 run 的 `scene_cleaned`。
- 旧 run 每次执行 staging 写入、generation rename、publish-intent/current/publish-commit 写入、任务状态投影或启动回填前，都必须原子复核自己仍是 active `(task_id, run_id, run_epoch)`。一旦新 run 已成为 active，旧 run 必须 no-op 或 fail-closed，不得重建已清理的 `kpi/`、current、generation 或 marker，也不得把旧现场恢复、回填到新 run。
- 启动回填只能接受与 active run 的 `run_id`、`run_epoch` 完全一致的现场；旧 run 的残留目录、marker 或数据库投影不得被新 run 当作自身现场复用。
- 上述跨 run 规则只适用于 KPI retention 的 `job_kind="kpi_v7"` completed fence。整任务逻辑删除的 `job_kind="task_data"` fence 仍是终止性保护，普通重跑不得越过，也不得把残留 `output/` 或 `uploads/` 现场自动回填复活。

## 15. v7 读取接口、读取边界与错误

在线读取统一使用 `/api/v7/kpi/...`。三个接口均先取得 `output/<task_id>/.kpi-result.lock` 的共享读锁，并在共享锁内重新读取 active `current.json`；读取锁等待上限为 2 秒，超时返回 `409 kpi_result_busy`。请求允许打开的 generation 文件边界固定如下：

| 方法 | 路径 | 允许读取 | 明确禁止读取 |
| --- | --- | --- | --- |
| `GET` | `/api/v7/kpi/tasks/{task_id}/summary` | `current.json + summary.json` | manifest、config-snapshot、result 根、全部 shard、evidence、CSV、原始点 |
| `GET` | `/api/v7/kpi/tasks/{task_id}/metrics` | `current.json + result.json` 根索引 + 至多 8 个 `result-shards/`/`result-index/` shard 文件 | manifest、config-snapshot、evidence、CSV、原始点；禁止读取第 9 个 shard |
| `GET` | `/api/v7/kpi/tasks/{task_id}/metrics/{metric_result_id}/evidence` | `current.json + result.json` 根索引 + 至多 1 个 lookup `result-index/` shard + 至多 1 个 result row shard + `manifest.json` + 恰好 1 个目标 evidence | config-snapshot、view index、其他 lookup/row shard、其他 evidence、CSV、原始点 |

通用规则：

- 三个接口均可携带可选 `generation_id`；缺省读 active current，显式值必须等于 active generation，否则返回 `409 kpi_result_generation_stale`。响应不得包含绝对路径、临时路径或 `.staging/` 内容。
- metrics 每页只能读取 `current.json`、`result.json` 根索引和至多 8 个 result/index shard；这 8 个文件是本次请求实际打开的总数，view index 与 result row shard 都计入。分页定位只能依据根 descriptor、view index shard 的稳定序位和 row shard 的 offset；不得读取 manifest/config-snapshot/evidence/CSV/原始点，不得目录枚举、全扫或读取第 9 个 shard。
- evidence 先用请求 `metric_result_id` 计算 `u32(result_id[3:11], 16) % 8`，在 root 的 `lookup.partitions[]` 定位至多一个 lookup shard；再用唯一命中 entry 定位至多一个 result row shard 并校验 `result_row_offset`，最后通过 manifest 的单个目标条目校验并读取恰好一个 `evidence/<evidence_id>.json`。不得读取 config-snapshot、view index 或其他 evidence，不得枚举 evidence 目录。
- summary 只读 `current.json + summary.json`，不得为复算摘要读取 manifest、config-snapshot、result 根、shard、evidence、CSV 或原始点。
- 共享锁必须持有到本请求允许的全部文件打开、校验和读取完成；读到未收敛的 `publish-intent.json`/`publish-commit.json` 时必须先完成恢复闸门，等待锁超时返回 `kpi_result_busy`，首次尚未发布返回 `kpi_result_not_ready(detail.reason="publish_failed")`，无法唯一判定返回 `kpi_publish_state_uncertain`，不得读取候选或混合 generation。
- 错误响应统一使用 `{code, message, detail}`。窗口内无点返回 `200 KpiMetricEvidenceV7`，其中 `points=[]`、`empty_state="no_points"`；不得返回 `424`。`424` 只用于 evidence 文件缺失、损坏、Schema 不合法或读取失败。

统一错误表：

| HTTP | code | 语义 |
| --- | --- | --- |
| `401` | `unauthorized` | 未登录或会话失效 |
| `404` | `task_not_found` | 任务不存在且没有可诊断 KPI 现场 |
| `404` | `kpi_metric_result_not_found` | `metric_result_id` 不在 active result 中 |
| `409` | `kpi_result_not_ready` | 无 active current；`detail.reason` 为 `running`、`not_started` 或 `publish_failed` |
| `409` | `kpi_result_busy` | 任务读写锁在 2 秒读等待或 30 秒写等待内不可获得 |
| `409` | `kpi_result_generation_stale` | 请求 generation 不是 active generation |
| `409` | `task_result_requires_rebuild` | 旧任务没有 v7 current，需要显式重建 |
| `410` | `scene_cleaned` | 当前任务 KPI 现场已清理 |
| `424` | `kpi_evidence_unavailable` | evidence 缺失、损坏、Schema 不合法或读取失败；`detail.reason` 仅允许 `file_missing`、`file_corrupt`、`schema_invalid`、`read_failed` |
| `500` | `kpi_result_manifest_mismatch` | current、manifest、summary 或 result 的索引/哈希链/跨文件一致性校验失败；目标 evidence 自身的字节、哈希或 Schema 异常走 `424 kpi_evidence_unavailable` |
| `500` | `kpi_publish_state_uncertain` | current 切换后的 fsync、旧 current 保留或候选完备性无法唯一判定；不得暴露新旧混合内容 |

合法结果状态不是发布失败：

- `result_state=ready`、`partial`、`empty` 或 `unjudgeable` 均返回 `200` 和与状态匹配的 `state_reason`；`partial`/`unjudgeable` 不得因状态本身返回 `409` 或被写成 `data_error`。
- evidence `empty_state=no_points` 返回 `200` 和 `points=[]`。
- `no_points`、`not_in_window` 不得作为 `424.detail.reason`。清理完成后唯一清理态为 `scene_cleaned`。

## 16. 性能与验收约束

性能测量协议固定如下：

1. 每个门禁使用 1 次 warmup + 5 个正式样本，warmup 不计入统计；n=5 的 P95 等价值取 5 个正式样本中最慢的一次。warmup 和每个正式样本都必须独立创建 `uploads/`、`output/`、SQLite、`run_id`、端口、服务进程和浏览器上下文，不得复用上一轮任务、文件现场、服务或页面会话。
2. KPI 任务从启动到 snapshot 发布 P95 `≤30s`；结果页首屏 P95 `≤2s`；单证据下钻 P95 `≤3s`。任务 span 至少记录 extract/catalog/selector/prepare/result write/publish；首屏性能采样使用 `GET summary` 与显式 `GET metrics?view=needs_attention&page_size=50`（该值不超过 API 最大值 200，不是 API 默认值）的请求到内容可见时间；证据下钻记录请求到抽屉内容可见时间。
3. 范围外 CSV 的 `open`、`stat`、`hash`、`read` 必须分别计数，不得合并为单一“读取次数”。任一计数非 `0`、探针缺失或不可观测，性能门禁必须 fail-closed。
4. 每个最终选中的 CSV 完整解析次数必须 `≤1`；按规范化任务相对路径统计 parser 完整解析次数，解析结果供 evaluator、snapshot 和 evidence 复用，不得为窗口、判定或 evidence 二次打开 CSV。
5. 结果页首屏的 manifest/config-snapshot/evidence 文件打开数、CSV 解析数和原始点读取数均必须为 `0`；metrics 每页最多读取 `current.json + result.json` 根索引 + 8 个 result/index shard，evidence 最多读取 `current.json + result.json` 根索引 + 1 个 lookup shard + 1 个 result row shard + manifest + 恰好 1 个目标 evidence。读取计数或分片数任一超界即失败，不得 skip、降级或全扫兜底。
6. result 根和 shard 不得包含原始点；Schema 探针必须禁止 `points`、`series`、`source_rows` 出现在 `result.json` 或 result/index shard。evidence 下钻只允许打开当前 `evidence_id` 对应文件，不得跨指标或对象加载。
7. 真实包 A/B 每轮必须使用仓库外独立的 `uploads/`、`output/`、SQLite、`run_id`、端口、服务进程和浏览器上下文；原包只读，每轮开始前和结束后分别核对原包的 `path_exists`、`sha256`、`size`、`mtime_ns`。两轮结果按冻结规则排除 generation/result/evidence ID、生成时间和临时绝对路径后比较业务字段；报告、trace、截图、数据库、解压内容等派生数据只写仓库外且不得进入 Git 候选。功能 E2E、性能测试和真实包 A/B 不得并行。
8. T053 完成破坏性数据库清理后，必须重新执行 T051/T052 的后端、前端首屏和证据性能门禁；T053 前的性能结果不能作为最终验收证据。

`make_real_package.py` 的代表性 KPI fixture 必须覆盖：

- 多周期 `5/15/30/60` 和 `1440` 反例。
- 中文、英文和混合表头。
- CPU、源成功率、失败数、内存、仅展示。
- 无基线、无有效点、非法时间、非 `Reliable`、非空 `Cause`，以及最新有效 `StarTime` 的 `Asia/Shanghai` 三日窗口边界。
- 多个对象、重复点、缺失文件和未知测量单元。
- current/previous 切换、`result.json` 根索引与 result/index shard 的示例文件、evidence 空点、evidence 删除/损坏、`scene_cleaned` 清理后读取状态。
- `result.json` 根 `≤4 MiB`、完整结果 `≤10,000` 行、result/index shard 合计 `≤64` 个且 `≤64 MiB`、单 shard `≤4 MiB`、单 row shard `≤200` 行的正常与边界样例。
- 根和 shard 只能使用 `result-shards/shard-<4位小写十六进制>.json`、`result-index/shard-<4位小写十六进制>.json`；不得生成单体 `result.json`、完整 `results` 数组或三个完整视图数组。
- 范围外 CSV 的 `open/stat/hash/read` 四项访问计数均为 `0`。
- 单个选中 CSV 完整解析次数不超过 `1`。

## 17. 不变量

实现、测试和读取方必须同时满足：

1. 任一时刻最多一个 `current.json`，且只指向唯一 active generation。
2. `result.json` 只能是根索引，不得包含完整 `results` 行数组，也不得包含 `views.needs_attention`、`views.team_focus`、`views.all` 的完整 ID 数组；`views` 只允许 descriptor 和 index shard 引用。
3. 完整结果行只允许位于 `result-shards/shard-<4位小写十六进制>.json`；视图分页和 `result_id` 精确定位只允许位于 `result-index/shard-<4位小写十六进制>.json`，内部用途只能由 `shard_kind=view|lookup` 区分。任何 row/view/lookup 专用文件名变体均不合法。
4. 结果预算同时满足：`result.json` 根索引 `≤4 MiB`；完整结果 `≤10,000` 行；`result-shards/` 与 `result-index/` 合计 `≤64` 个 shard 且总大小 `≤64 MiB`；任一 shard `≤4 MiB`；任一 result row shard `≤200` 行。任一上限先到即发布和读取 fail-closed。
5. current 引用的 manifest、config-snapshot、summary、result 根、全部 result/index shard 和 evidence 均属于同一 generation；文件集合、路径、普通文件/无符号链接、size、SHA-256、Schema、row 连续范围、视图/lookup 定位和 counts 必须跨文件一致。active 和 previous generation 均不得原地修改。
6. `config-snapshot.json`、result 行和对应 evidence 的 `metric.unit_code` 均为 required、非空且三方一致；`today.unit` 必须等于 `metric.unit_code`。不得从 `display_unit`、指标名、当前配置或其他文件补齐 required 字段。
7. result 行的 `evidence.evidence_id` 必须是发布时 intended、required、非空字符串，不得为 `null`；evidence 缺失、损坏或不可读时只允许 `available=false + unavailable_reason`，不得清空、替换或从 API 补齐该 ID。API 投影必须遵守第 8.5 节显式别名矩阵，evidence 的 `metric.unit_code` 只能来自 evidence 文件。
8. summary/result、三视图和计数一致；needs_attention 不依赖团队关注标签。team_focus 只由冻结附加标签 `code="team_focus"` 推导，不读取当前配置或旧关注关系。
9. 结果身份不包含网元类型；只由 generation、测量单元、对象和指标定义决定。result 不包含原始点；evidence 不包含其他指标或对象点位。
10. evidence 窗口锚点固定为全部选中 CSV 完整解析后，分卷 0、冻结周期内且满足 `Reliability == "Reliable"`、`Cause.strip() == ""` 的最新有效 `StarTime`；锚点换算为 `Asia/Shanghai` 后取所在自然日及前两日。evidence 不包含三天窗口外数据、非分卷 0 数据或其他周期。evidence 空点返回 `200 + points=[] + empty_state=no_points`，不返回 `424`。
11. 发布顺序固定为：独占锁与恢复闸门 → staging 写入并逐文件 `fsync` → manifest/root/shard 跨文件校验 → generation rename 与目录 `fsync` → `publish-intent.json` → 临时 current 写入/`fsync` → `os.replace` → `kpi/` 目录 `fsync` → `publish-commit.json` 原子写入及文件/目录 `fsync` → 任务 `completed`。`publish-intent` 保存旧 current 原始字节与候选身份，`publish-commit` 只记录已完成文件系统提交的候选。
12. `ready`、`partial`、`empty`、`unjudgeable` 都可成功发布。只有 current 原子替换和 `kpi/` 目录 `fsync` 完成后，文件系统发布才算 committed；只有 committed 后，且 `publish-commit.json` 文件及目录 `fsync` 完成、任务状态 DB 写入成功后，任务才可进入 `completed`。首次发布失败返回 `409 kpi_result_not_ready(detail.reason="publish_failed")`，已有旧 current 时必须保留完整旧结果。
13. 发布恢复不得产生新旧混合 generation；无法唯一证明 old-current、candidate-current 或 `publish-commit` 持久化状态时返回 `500 kpi_publish_state_uncertain`，不得读取候选、`.staging/` 或拼接 generation。
14. 唯一任务锁固定为 `output/<task_id>/.kpi-result.lock`，位于 `kpi/` 清理边界之外且任务存续期间不得 unlink、rename、replace。summary/metrics/evidence 持共享读锁；publish/GC/purge 持独占写锁；读等待 `2s`、写等待 `30s`，超时返回 `409 kpi_result_busy`。锁顺序固定为任务文件锁 → 单任务 DB 状态事务。
15. GC 和 purge 必须在独占锁内先完成恢复闸门并等待全部 reader 释放，执行可幂等恢复；GC 只删除未被 active/previous/intent 引用的 generation 和无效临时现场。purge 只删除 `output/<task_id>/kpi/`，不得删除锁文件、`output/<task_id>/`、`uploads/<task_id>/`、台账、报告、任务元数据或 v7 配置资产；唯一清理完成态为 `410 scene_cleaned`。
16. 旧 KPI 表、旧结果文件和旧 API 不参与 v7 迁移、回填、双读、双写或回退。旧任务没有 v7 current 时只返回 `409 task_result_requires_rebuild`，不得在打开结果页时隐式全量重算。
17. summary 每请求只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引和至多 8 个 result/index shard；evidence 只读 `current.json + result.json` 根索引、至多 1 个 lookup shard、至多 1 个 result row shard、`manifest.json` 和恰好 1 个目标 evidence。summary/metrics 不读 manifest/config-snapshot/evidence/CSV/原始点；evidence 不读 config-snapshot/其他 evidence/CSV/原始点。
18. `KpiUnitBundleRef` 必须恰好包含 `prepared_relative_path/schema/size/sha256/row_count` 五个 required 字段，并满足第 10.4 节的路径、大小、哈希、行数、refs 数量和聚合上限；父进程必须重开普通文件校验实际字节。KPI prepare 固定 `cache_policy=disabled`，不得读写/探测通用 marker，也不得计算或查询 owner Python SHA；在线和 `verify-one` 必须生成新的 snapshot generation。
19. 性能门禁固定为 1 次 warmup + 5 个正式样本，n=5 的 P95 等价值取最慢正式样本；每个样本独立创建 `uploads/`、`output/`、SQLite、`run_id`、端口、服务进程和浏览器上下文。范围外 CSV 的 `open/stat/hash/read` 分别计数，任一非 `0` 或不可观测即失败；单 CSV 完整解析次数 `≤1`；T053 后必须重跑 T051/T052。
20. completed purge fence 必须精确匹配 `(task_id, run_id, run_epoch, job_kind="kpi_v7")`、`status="completed"` 且 `completed_at` 非 `null`；任意 job、错误 run/epoch 或未完成状态均不得触发 `scene_cleaned`。
21. 同一 `task_id` 的新 run 必须使用严格更大的 `run_epoch` 并可越过旧 `kpi_v7` completed fence 启动；旧 run 在失去 active 身份后不得再写 marker、current、generation、任务状态或执行现场回填。整任务 `task_data` fence 仍为终止性保护。
