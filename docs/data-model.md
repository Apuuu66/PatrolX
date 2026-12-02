# PatrolX 契约数据模型

本文档说明巡检输出的四层契约结构、SQLite 持久化角色与磁盘现场组织。机器可读契约以
[`docs/api/openapi.yaml`](api/openapi.yaml) 为准；界面核心查询的唯一来源是 SQLite，
KPI 任务结果则按预算读取 `output/<task_id>/kpi/` 文件现场（见第 12、13 节）。

## 1. 层级结构

```text
InspectionTask
└── SystemInspection
    └── RuleResult
        ├── Metric
        └── Finding[]
```

| 层级 | 模型 | 说明 |
| --- | --- | --- |
| 任务 | `InspectionTask` | 一次巡检执行，对应一个压缩包 |
| 系统 | `SystemInspection` | 一个包的完整巡检上下文 |
| 规则 | `RuleResult` | 一条规则的结果、指标和发现 |
| 发现 | `Finding` | 具体问题点，含证据、影响和建议 |

## 2. InspectionTask

核心字段：

| 字段 | 说明 |
| --- | --- |
| `task_id` | 任务 ID |
| `name` | 任务名 |
| `mode` | `local` / `online` |
| `status` | `pending` / `running` / `completed` / `failed` |
| `trigger` | `api` / `cli` / `rerun` |
| `created_at` | 创建时间，UTC；不随重跑/重建变化 |
| `completed_at` | 最近一次运行的完成时间，UTC |
| `last_run_at` | 最近一次运行的开始时间，UTC；从未运行为 `null` |
| `duration_ms` | 最近一次运行的耗时（毫秒）；仅终态写入，运行中与从未运行为 `null` |
| `stats` | 跨系统状态汇总 |
| `system` | 单系统巡检结果；当前模型为 1:1 |

状态机：

```text
pending → running → completed
                 ↘ failed
```

`InspectionTask.stats.systems` 表示系统数量。单系统任务下，其余状态统计与系统
`summary` 一致。

## 3. SystemInspection

核心字段：

| 字段 | 说明 |
| --- | --- |
| `package_file` | 原始包文件名 |
| `package_checksum` | 原始包校验和 |
| `version` | 可选版本信息 |
| `status` | `completed` / `failed` |
| `summary` | 规则状态统计 |
| `rules[]` | 规则结果列表 |
| `customer{}` | 可选省份/运营商/网元类型等扩展字典；展示名统一为“网元类型”，后端字段为 `product` |

统计口径：

```text
summary.total = pass + warn + fail + error + skip
```

`total` 只统计进入 `system.rules` 的活动普通规则结果（包括 `skip`）。隐藏的 `pkg.extract.main` 和 `pkg.extract.classification` 不进入普通规则结果或该统计。

## 4. RuleResult

核心字段：

| 字段 | 说明 |
| --- | --- |
| `code` | 规则 code，如 `kpi.measurement_units` |
| `name` | 展示名 |
| `category` | `log` / `kpi` / `traffic` / `alarm` / `config` / `resource` / `other` |
| `priority` | P0=0，P1=1，P2=2 |
| `execution_order` | 实际执行顺序 |
| `status` | `pass` / `warn` / `fail` / `error` / `skip` |
| `severity` | 规则严重程度 |
| `summary` | 一句话结果 |
| `skip_reason` | `status=skip` 时必填 |
| `executed_at` | 执行时间，UTC |
| `duration_ms` | 执行耗时 |
| `metrics[]` | 指标列表 |
| `findings[]` | 发现列表 |
| `metadata{}` | 规则自定义扩展数据 |

`RuleCategory` 的完整枚举保留用于历史结果、分类落位和契约兼容，不代表每类都有活动规则。当前活动普通规则仅 `kpi.measurement_units`；已删除规则的持久化结果仍可通过规则结果接口只读获取，但不能重跑或重建。隐藏的 `pkg.extract.main` 与 `pkg.extract.classification` 不进入普通规则目录或规则结果展示。

状态语义：

| 状态 | 语义 | 前端色 |
| --- | --- | --- |
| `pass` | 通过 | 绿 |
| `warn` | 告警 | 黄 |
| `fail` | 失败 | 红 |
| `error` | 执行异常 | 灰 |
| `skip` | 跳过 | 蓝 |

输出契约要求：

- `pass` / `warn` / `fail` 必须产出声明中的 metrics。
- `skip` / `error` 豁免输出契约校验。
- `skip` 必须提供原因。
- `error` 应尽量记录异常和错误码。
- 规则逻辑变化必须升级 `rule_version`。

## 5. Metric

| 字段 | 说明 |
| --- | --- |
| `key` | 契约级稳定标识 |
| `label` | 展示名 |
| `value` | 当前值 |
| `unit` | 单位 |
| `threshold{}` | 阈值，如 `max` / `min` |
| `baseline` | 基线 |
| `series[]` | 趋势数据 |

约束：

- `key` 必须稳定，跨任务、跨系统趋势聚合依赖它。
- 修改 metric 含义属于破坏性契约变更。
- 单位变化必须同步契约与展示层。

## 6. Finding

| 字段 | 说明 |
| --- | --- |
| `finding_id` | 单规则结果内唯一 |
| `title` | 问题标题 |
| `severity` | 问题严重程度 |
| `source_file` | 来源文件或包内路径 |
| `evidence` | 截断后的证据 |
| `details` | 详细说明 |
| `recommendation` | 处理建议 |
| `metrics[]` | 关联指标 |

要求：

- 必须能通过 `source_file` 和 `evidence` 追溯。
- evidence 默认截断，完整上下文保留在源文件。
- 告警、错误、资源异常等结论应尽量携带触发值或阈值。

## 7. Source Patterns 与 Prepared Data

规则不消费中间产物契约，也不依赖其他规则实现。

- `source_patterns[]` 是 Python regex，执行器对 `TaskFileCatalog` 中的 `/` 归一化相对路径执行 `re.fullmatch()`。
- 路径分隔符统一为 `/`，模式不得造成路径穿越或逃逸任务目录。
- 执行器把匹配到的相对路径交给规则；当前活动示例为 `^kpi/.*\.csv$`、`^traffic/.*\.csv$`。
- 分类目录仍保留 `logs/`、`alarm/` 等物理结构，用于安全保存证据和读取历史结果，但当前没有对应活动普通规则。
- 普通规则可以声明至多一个私有 prepare；prepare 继承 owner 的 `source_patterns` 和 priority。
- prepared 数据只保存在 `output/<task_id>/prepared/<owner_code>/`，只有 owner 规则可读取，不写入规则契约，也不作为公共输入。
- 无匹配文件、格式不适用或解析失败时必须返回 `skip` 和非空原因。

## 8. Manifest v5 与分类审计

`output/<task_id>/manifest.json` 是分类现场唯一发布凭据。目录扫描、临时文件、旧版清单和规则目录都不是分类事实。

### 发布模型

```text
原始包（只读）
  └─ pkg.extract.main
       └─ .main/ 证据现场
            └─ pkg.extract.classification
                 ├─ .classification.staging/ 目标根 + catalog 构建
                 ├─ 目标根交换（可逆）
                 └─ manifest.json 原子发布
```

- 分类只读取 `.main/`，不得重新消费外部输入。
- staging 摘要复核通过后才交换目标根；manifest 使用 `os.replace()` 原子发布。
- 发布失败按目标根交换的逆序回滚；成功后只清理 allowlist 内的 legacy 分类根。
- 发布不得修改 `.main/`、`prepared/`、`rules/`、`reports/`、`task.json` 或 `execution.log`。

### 顶层结构

顶层严格键集合：

```text
version
main
product
classification
path_limit
entries
ignored
conflicts
failures
catalog
summary
```

| 字段 | 说明 |
| --- | --- |
| `version` | 固定为 `5`；v1-v4 一律不可复用 |
| `main` | 原始包 checksum、证据路径、文件数、evidence fingerprint 和本次是否复用 |
| `product` | 巡检包为 `UMF`/`CSP`；日志补充包为 `null` |
| `classification` | package kind、profile、ruleset、配置/发布/path-limit 指纹、scene root、目标根和固定预算 |
| `path_limit` | 快照、fingerprint 与统一路径上限 |
| `entries[]` | 成功落位记录：来源、成员、route、product、category、target、action、status、reason、size 和 SHA-256 |
| `ignored[]` | 规则或 selection 明确忽略的来源/成员，必须带稳定 reason |
| `conflicts[]` | 目标重名且已按来源摘要稳定消歧的记录，不覆盖既有文件 |
| `failures[]` | 单归档/成员局部失败，使用稳定 error code 和非空 reason |
| `catalog[]` | 普通规则唯一可见的成功落位文件清单 |
| `summary` | entries/ignored/conflicts/failures/catalog 计数，以及按 route/category/action/status 的稳定汇总 |

### 复用与重建矩阵

| 条件 | 处理 |
| --- | --- |
| manifest v5 有效，checksum/product/kind/配置指纹/发布指纹/path-limit/evidence fingerprint/target roots/catalog 摘要全部一致 | 复用分类现场 |
| 仅 YAML 注释、空白、映射键顺序或 route 顺序变化 | fingerprint 不变，复用 |
| 任一有效 route、target、profile、action、预算或 path limit 语义变化 | 从 `.main/` 全量重建分类现场 |
| product 或 package kind 变化 | 从 `.main/` 全量重建分类现场 |
| manifest 缺失、损坏、版本低于 v5、summary 不一致或 catalog 摘要不符 | 从 `.main/` 全量重建 |
| `.main/` 缺失、含链接/非普通文件、指纹不可计算或不一致 | 复核原包 checksum 后重建证据现场，再重建分类现场 |
| 原始包 checksum 冲突 | 拒绝复用/重建并返回稳定冲突错误，不修改原包 |

单成员损坏、预算拒绝或目标失败写 `failures[]`，classification 为 `WARN`，其他合法文件继续发布。
配置无效、证据不可建立、catalog 预校验失败或原子发布失败为 `ERROR`，prepare/inspect 不得执行。
同一包、同一元数据和同一有效配置重复执行必须复用或产生完全相同的目标、audit 和 catalog。

## 9. TaskFileCatalog

`TaskFileCatalog` 是执行期内存清单，不属于 API、SQLite 或磁盘契约。

- 构建时机：`pkg.extract.main` 与 `pkg.extract.classification` 到达终态后；单规则重跑先确保 v5 现场可复用。
- 唯一来源：有效 manifest v5 的 `catalog[]`，不得扫描分类目录或回退旧 manifest。
- 路径形式：相对 `output/<task_id>/` 的 POSIX 路径，稳定排序、去重。
- 摘要校验：每个 catalog 项必须是普通文件，size 和 SHA-256 与磁盘一致，summary 与数组一致。
- 排除范围：`.main/`、manifest、staging、`prepared/`、任务元数据、规则结果、报告和执行日志。
- 安全约束：拒绝符号链接、越界路径、非法正则、路径穿越和不一致 catalog。

## 10. 文件组织

```text
output/<task_id>/
├── task.json
├── system.json
├── manifest.json
├── .main/
├── alarm/
├── basic/
├── chr/
├── debug/
├── host-debug/
├── host-system/
├── kpi/
├── logs/
├── mml/
├── operation-log/
├── other/
├── status/
├── rules/<rule_code>.json
├── report.html
└── execution.log
```

`.classification.staging/` 只在分类执行期间存在，不得作为已发布现场读取。目标根是 manifest
`classification.target_roots[]` 与配置模板的交集；目录存在本身不证明分类有效。

规则结果文件：

```text
output/<task_id>/rules/<code>.json
```

支持单规则重跑后原地更新。

规则私有 prepared 数据目录：

```text
output/<task_id>/prepared/<owner_code>/
```

该目录属于内部运行时数据，不进入公共 API 契约。

现场与数据库的角色边界：

- `output/<task_id>/` 中的规则 JSON 只作现场副本；KPI 任务结果以 `output/<task_id>/kpi/` 的 `current.json`、generation、summary/result shard 与 evidence 为唯一权威来源，SQLite 只保存 v7 配置实体与发布元数据。
- 现场按留存策略只保留最近 50 个任务；被清理后任务详情、规则结果与台账仍可从 DB 读取，KPI summary/metrics/evidence 返回 `410 scene_cleaned`，规则结果文件缺失不影响展示。
- 执行日志（`execution.log`）与报告（`report.html`）只存在于现场，不入库；现场缺失时对应接口返回 410 `scene_cleaned`。

## 11. 示例

以下为 `RuleResult` 结构示例，不代表存在多类活动规则。

```json
{
  "task_id": "task-20260909-001",
  "status": "completed",
  "stats": {
    "systems": 1,
    "pass": 8,
    "warn": 2,
    "fail": 1,
    "error": 0,
    "skip": 1
  },
  "system": {
    "package_file": "customer_a.tar.gz",
    "version": "R12",
    "status": "completed",
    "summary": {
      "total": 12,
      "pass": 8,
      "warn": 2,
      "fail": 1,
      "error": 0,
      "skip": 1
    },
    "rules": [
      {
        "code": "kpi.measurement_units",
        "name": "KPI 测量单元检查",
        "category": "kpi",
        "priority": 1,
        "execution_order": 3,
        "status": "warn",
        "severity": "medium",
        "summary": "KPI 测量单元检查完成：1 个文件未归属测量单元",
        "metrics": [
          {
            "key": "matched_files",
            "label": "匹配文件数",
            "value": 3,
            "unit": "个"
          },
          {
            "key": "unmatched_files",
            "label": "未匹配文件数",
            "value": 1,
            "unit": "个"
          },
          {
            "key": "skipped_files",
            "label": "周期跳过文件数",
            "value": 0,
            "unit": "个"
          },
          {
            "key": "measurement_units",
            "label": "测量单元数",
            "value": 2,
            "unit": "个"
          }
        ],
        "findings": [
          {
            "finding_id": "f-001",
            "title": "KPI 文件未归属测量单元",
            "severity": "medium",
            "source_file": "kpi/ne333_Call_Session_API_Statistics_5_0_202609020000.csv",
            "evidence": "测量开始时间,测量结束时间,周期(分钟),...",
            "recommendation": "确认测量单元与指标绑定"
          }
        ]
      }
    ]
  }
}
```

## 12. KPI v7 配置、任务快照与结果工作台

KPI v7 把长期配置与任务结果分离：SQLite 只保存可变配置与发布元数据；任务结果只写入
`output/<task_id>/kpi/` 文件现场。测量范围固定为 `pod_metric_unit` /
`container_metric_unit` / `call_session_api_statistics` 三类测量单元，不再按网元类型隔离测量单元、
指标或团队关注。

### 12.1 v7 表族

| 表 | 用途 |
| --- | --- |
| `kpi_v7_measurement_units` | 三个固定测量单元（Pod/Container/呼叫会话）及唯一巡检开关 `inspection_enabled`、revision |
| `kpi_v7_measurement_objects` | 测量对象（Pod/Container/呼叫服务）身份、展示名、来源与最近出现时间 |
| `kpi_v7_metric_definitions` | 指标定义、`unit_code`、`primary_behavior` 与 `lifecycle_state` |
| `kpi_v7_metric_bindings` | 原始指标列到指标定义的绑定；`candidate` / `confirmed` / `conflict` / `ignored` |
| `kpi_v7_tag_definitions` | 附加标签字典：`tag_code`、名称、说明、颜色、状态、排序与 revision |
| `kpi_v7_metric_tags` | 指标与标签的多对多分配；团队关注由 `team_focus` 标签推导，无独立关系表 |
| `kpi_v7_baselines` | 版本基线：`version_key + measurement_unit_id + object_key + metric_definition_id` 唯一，值域 0–100 |
| `kpi_v7_baseline_revisions` | 基线值变更的追加 revision 与前后值 |
| `kpi_v7_config_audits` | 配置变更审计，与业务写入同事务 |
| `kpi_v7_idempotency_records` | 按 `actor + operation + idempotency_key` 唯一的请求幂等记录 |
| `kpi_v7_task_publication_states` | 任务级 `publish_epoch`、`transaction_id`、`current_generation_id`、`publish_state` 与提交标记 |
| `task_data_purge_jobs` | 任务派生数据清理协议与 completed fence |
| `kpi_rule_assignment_states` / `kpi_rule_network_assignments` / `kpi_rule_assignment_global_state` / `kpi_rule_assignment_audits` | 规则网元归属与追加审计；由 `/api/v2/rule-network-assignments` 维护 |

### 12.2 身份与作用域不变量

- 测量单元身份固定为 `pod_metric_unit`（`unit_type=POD`）、`container_metric_unit`
  （`unit_type=CONTAINER`）或 `call_session_api_statistics`（`unit_type=CALL`），数据库 CHECK 约束
  身份与类型必须成对匹配。
- `metric_definition_id` 全局唯一；`metric_id` 也唯一。`primary_behavior` 取
  `display_only` / `success_rate` / `failure_count` / `cpu_guard` / `memory_guard`，
  `unit_code` 取 `percent` / `count` / `bytes` / `millicores` / `unknown`。
- 绑定以 `binding_id` 为键；同一 `(measurement_unit_id, object_key, metric_definition_id)`
  只允许一条 `state=confirmed` 绑定，由部分唯一索引保证。
- 标签以 `tag_code` 唯一；`kpi_v7_metric_tags` 主键为 `(metric_definition_id, tag_id)`，
  外键均为 `RESTRICT`，删除标签前必须先移除分配。
- 基线唯一身份为 `(version_key, measurement_unit_id, object_key, metric_definition_id)`；
  `state=active` 时值非空，`state=no_baseline` 时值为 `NULL`。
- 所有时间字段按 UTC 存储并以 `_at` 结尾；revision 从 0 开始，每次成功写入递增。

### 12.3 配置语义

`inspection_enabled` 是测量单元唯一的日常启停控制；停用只影响后续任务，不改写已发布 generation。
绑定发现只登记候选：未知指标先创建 `lifecycle_state=pending` 的指标定义，再创建 `state=candidate`
的绑定；人工确认后才进入执行。`display_only` 指标不创建基线，也不参与需处理判定。
`success_rate` 以 100% 为目标，`failure_count` 以 0 为目标，`cpu_guard` 使用冻结基线值，
`memory_guard` 只展示最近 3 天趋势。

标签分配只改变查看范围：冻结配置中存在 `code="team_focus"` 标签的指标进入“团队关注”视图；
团队关注不写独立表、不改变执行计划，也不改变结果判定。标签改名保持 `tag_id`、`tag_code` 与分配关系；
使用中的标签删除返回冲突。

基线编辑与清空都使用 `expected_revision` 乐观锁：条件更新先占用 revision，再在同一事务内写值、
revision 与审计；并发同 revision 只有一个事务成功，另一个返回 `409 kpi_baseline_revision_conflict`。
清空原子进入 `no_baseline`。配置写入通过 `kpi_v7_idempotency_records` 保证幂等，审计与业务写入同事务。

### 12.4 任务快照与结果发布

任务计算开始前生成 `config-snapshot.json`，冻结测量单元、对象、指标、绑定、标签与基线值/revision；
其 SHA-256 同时进入 `manifest.json`、`current.json`、`summary.json` 与 `result.json`。
任务执行、重试和发布期间不得用数据库中的可变配置替换冻结快照。

任务结果目录固定为：

```text
output/<task_id>/kpi/
├── current.json                       # 唯一活动 generation 指针
├── publish-intent.json                # 发布事务意图（恢复证据）
├── publish-commit.json                # 提交证据；持久化后任务才 completed
├── .staging/<generation_id>/          # 校验前的隔离写入区
└── generations/<generation_id>/
    ├── config-snapshot.json
    ├── manifest.json
    ├── summary.json
    ├── result.json                    # 有界根索引
    ├── result-shards/                 # 结果行分片
    ├── result-index/                  # 视图索引分片
    └── evidence/<evidence_id>.json    # 按需证据
```

`output/<task_id>/.kpi-result.lock` 位于清理边界之外：summary/metrics/evidence 读取持共享锁，
publish、generation GC 与 KPI purge 持独占锁。读取等待上限 2 秒、写等待上限 30 秒，超时返回
`409 kpi_result_busy`。锁顺序固定为任务文件锁 → 单任务 DB 状态事务。

发布协议固定为：staging 写入并校验 → generation 目录原子 rename + fsync → `publish-intent.json`
→ `current.json` 原子替换 + `kpi/` 目录 fsync → `publish-commit.json`。只有提交标记持久化后
任务才进入 `completed`。`kpi_v7_task_publication_states` 以
`task_id + publish_epoch + transaction_id + current_generation_id` 执行发布 CAS，旧 epoch 延迟写入
必须 no-op。首次发布失败且没有可用 current 时返回 `409 kpi_result_not_ready`；已有旧 current 时
继续读旧 generation，绝不暴露新旧混合结果。

结果预算固定：逻辑结果行不超过 10000；`result.json` 根索引不超过 4 MiB；`result-shards/` 与
`result-index/` 合计最多 64 个文件、总大小不超过 64 MiB，任一 shard 不超过 4 MiB，任一 row shard
不超过 200 行；任一上限先到即 fail-closed。

### 12.5 读取边界与错误映射

- summary 只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引
  与至多 8 个 shard；evidence 最多读 `current.json + result.json` 根索引、1 个 lookup shard、
  1 个 result row shard、`manifest.json` 与单个目标 evidence。
- summary/metrics 不得读取 manifest、config-snapshot、evidence、CSV 或原始点；evidence 不得读取
  config-snapshot、其他 evidence、CSV 或原始点。
- 结果状态为 `attention` / `normal` / `observe` / `no_baseline` / `unjudgeable` / `data_error`；
  需处理视图只包含 `attention`、`unjudgeable`、`data_error`，团队关注由 `team_focus` 标签推导。
- 证据窗口内没有点返回 `200 + points=[] + empty_state="no_points"`；文件缺失、损坏、Schema 非法或
  读取失败返回 `424 kpi_evidence_unavailable`，`detail.reason` 取
  `file_missing` / `file_corrupt` / `schema_invalid` / `read_failed`。
- 错误优先级固定为 task not found → `scene_cleaned` → `kpi_result_busy` → requires rebuild →
  `kpi_result_not_ready` → publish uncertain。任务清理后返回 `410 scene_cleaned`；发布状态无法判定
  返回 `409 kpi_publish_state_uncertain`；generation 不一致返回 `409 kpi_result_generation_stale`。

### 12.6 旧结构退役

v6 的任务级 KPI 范围快照、最终结果、日聚合、Parquet generation 索引、团队关注表和 `/api/v6/kpi/*`
路由不再是读取、写入或回退来源。旧表、旧服务、旧 seed、旧前端调用与旧 E2E 资产按
`legacy-cleanup-allowlist.json` 的固定 25 名称清单退役，并由迁移 `044_drop_legacy_kpi_tables_v7`
删除；二次 `init_db()` / `create_all()` 不得重建旧表。v5 表与接口只作为冻结兼容面保留，
不得原地改变字段语义。

旧任务没有 v7 snapshot 时，读取返回 `409 kpi_result_not_ready` 并引导在任务列表行内全量重建：
保持同一 `task_id`，按当前配置重新生成快照。原始上传包只读；现场清理返回 `410 scene_cleaned`，
原包缺失返回 `409 package_missing`。不得即时从 v5/v6 推导、降级展示或伪造重建成功。

## 13. 局点设备台账

台账把任务证据和跨任务资产分层保存。

### 包类型

| 包类型 | 语义 |
| --- | --- |
| `inspection` | 标准巡检包；完成后尝试解析并归档设备观测。 |
| `log_supplement` | 日志补充包；不要求局点元数据，不解析、不归档设备观测，也不产生台账质量问题。 |

日志补充包内即使存在 `LST ME.txt`，该文件仍按普通待检文件参与规则匹配，但不进入台账解析结果。

### 执行时间与观测口径

- `LST ME.txt` 头部区域（第一条网元记录之前）行尾可携带 `YYYY-MM-DD  HH:MM:SS`，例如
  `+++    CSP/*xx*/     2026-09-01  10:00:00`。每个来源文件只取第一个匹配行，文件内全部设备共用该时间。
- 时间按固定 UTC+8 解释并转为 UTC 存储，秒精度；晚于任务完成时间 5 分钟以上视为不可信。
- 设备观测时间取该设备命中来源文件中最近的可解析执行时间；无有效文件时间时回退任务完成时间，
  并在 `inventory_observations.time_source_reason` 记录 `header_time_missing`、`header_time_invalid` 或
  `time_in_future`。
- `observed_at` 及由其派生的当前版本观测时间、首次/最近观测时间、版本历史顺序和质量问题检测时间
  统一按执行时间口径；相同时间按 `task_id` 稳定排序。执行时间相同时仍按字符串序判断版本方向，
  版本冲突语义不变。

### 身份、网元类型与版本

- 局点：上传巡检包时选择的 `province + operator`。
- 设备身份：省份 + 规范化设备名。
- 网元类型：`LST ME.txt` 的记录级属性；上传 `product` 只作为记录筛选条件。规范化后相等的记录才匹配、归档并保留明细；不相等记录只计入 `unmatched_count`。
- 当前版本：只来自 `LST ME.txt`；保存原始版本、来源行号和来源文件。
- 版本方向：按字典序比较，`upgrade` / `downgrade` / `unchanged`；首个有效版本没有方向。

### 存储分层

```text
output/<task_id>/inventory.json            # 可重建的任务级证据
inventory_devices                          # 跨任务设备资产
inventory_observations                     # 跨任务设备观测
inventory_parse_results                    # 任务解析证据快照
inventory_change_audits                    # 覆盖、重建和变更审计
```

任务证据记录局点、设备、版本、来源文件、冲突、错误、归档状态和 UTC 时间。`schema_version=3` 起，
任务证据新增 `execution_time` 段，保存每个来源文件的原始时间文本、行号、解析结果、状态与回退原因；
`inventory_observations` 同时持久化 `time_source`（`lst_me` / `task`）与 `time_source_reason`。旧证据
（`schema_version < 3`）不自动回填，读取时按任务完成时间兜底语义处理。任务失败不等于台账失败；
台账解析或归档失败不改变巡检任务结果。任务目录删除后，跨任务台账资产仍然保留。

### 台账维护

- 设备档案由巡检任务观测写入，不提供手动建档和备注编辑接口。
- `DELETE /api/v2/inventory/devices/{device_id}`：管理员执行物理删除；同事务删除设备档案、全部观测和版本历史聚合，写入删除审计。任务原始包、任务详情和 `inventory.json` 不被修改；相同设备身份再次巡检时重新建账。

## 14. 扩展规则

新增能力时：

- 新增规则使用新 `code`。
- 新增指标使用新 `metric.key`。
- 规则私有结构放入 `metadata{}`。
- 不修改既有字段语义。
- 新类别必须同步：
  - Pydantic 模型。
  - OpenAPI 契约。
  - 前端生成客户端。
  - 分类规则表。
  - 目录处理逻辑。
  - 测试样例。

## 15. 任务数据持久化与磁盘留存

### 13.1 数据角色

| 数据 | 存储位置 | 生命周期 | 界面读取 |
| --- | --- | --- | --- |
| 任务元数据、运行字段、`stats`、准备摘要 | SQLite `tasks` | 长期保留（人工删除除外） | DB |
| 规则结果（含隐藏规则）、发现、指标 | SQLite `task_rule_results`（契约 JSON）+ `output/<task_id>/rules/*.json`（现场副本） | DB 保留至任务派生数据被显式删除；文件随现场清理 | DB |
| KPI 任务结果 | `output/<task_id>/kpi/` 的 `current.json`、generation、summary/result shard 与 evidence | 随任务现场保留或清理 | summary/metrics/evidence 按预算读取文件 |
| KPI 配置实体与发布元数据 | SQLite `kpi_v7_*` 表族、`task_data_purge_jobs` | 长期保留（配置）或至任务删除 | DB |
| 原始上传包 | `uploads/<task_id>/<package_file>` | 最近 50 个任务 | 不展示 |
| 解压数据、prepared、执行日志、报告、`task.json` / `system.json` | `output/<task_id>/` | 最近 50 个任务 | 仅报告/日志按文件读取，缺失时明确提示 |

### 13.2 `tasks` 增量列

| 列 | 类型 | 可空 | 语义 |
| --- | --- | --- | --- |
| `last_run_at` | DateTime(timezone) | 是 | 最近一次运行的开始时刻；每次运行开始时写入 |
| `duration_ms` | Integer | 是 | 最近一次运行的耗时（毫秒）；仅终态写入 |
| `package_checksum` | String(64) | 是 | 系统首次接收原始包的 SHA-256，作为创建接口同名兜底恢复与冲突判定依据（界面重传走覆盖重建，不依赖该字段） |
| `preparation` | JSON | 是 | 任务数据准备摘要（`DataPreparation` 契约快照），终态写入 |

迁移方式沿用 `_ensure_task_columns` 的 `ALTER TABLE ADD COLUMN`；旧行新列全部为 NULL。

### 13.3 结果与 KPI 索引表

| 表 | 关键列 | 写入语义 |
| --- | --- | --- |
| `task_rule_results` | `task_id`、`rule_code`、`priority`、`execution_order`、`status`、`severity`、`executed_at`、`finding_count`、`result`(JSON)、`updated_at`；`UNIQUE(task_id, rule_code)` | 终态发布与单规则重跑均整批替换该任务全部行（同一事务），实现“最新为准、不保留版本” |
| `kpi_v7_task_publication_states` | `task_id`、`publish_epoch`、`transaction_id`、`current_generation_id`、`publish_state`、`snapshot_schema_version`、`last_publish_commit_marker` | 任务级发布 CAS 与提交标记；旧 epoch 延迟写入 no-op |
| `kpi_v7_config_audits` / `kpi_v7_idempotency_records` | 审计实体、action、前后快照、actor、request_id、幂等键 | 配置写入同事务审计；按 actor + operation + key 幂等 |
| `kpi_v7_baselines` / `kpi_v7_baseline_revisions` | 版本、测量单元、对象、指标、值、状态、revision | 基线值与 revision 条件更新；清空进入 `no_baseline` |

单个损坏的规则结果文件跳过并记录结构化日志，不中断其他规则结果发布。KPI generation 在发布前完成
Schema、哈希、字节数、行数与分片预算校验；查询期文件异常映射为稳定 `424 kpi_evidence_unavailable`，
不返回半套或伪造证据。应用启动不回填旧 KPI 点表或 JSONL；旧表按清理清单退役后不得重建。

### 13.4 留存与恢复

- 保留集合 = 按 `COALESCE(last_run_at, created_at)` 倒序前 50 个任务 ∪ 全部 `pending`/`running` 任务。
- 触发时机：每次任务终态发布完成后（完成/失败/重跑/重建/单规则重跑）；创建接口的兜底恢复上传不触发。
- retention 通过 purge job 只清理 `output/<task_id>/kpi/`，不改动任务行、规则结果、四类台账或 v7 配置资产；保留父目录、上传包、`.kpi-result.lock`、报告和任务元数据。completed fence 持久化在 `task_data_purge_jobs`，清理后读取返回 `410 scene_cleaned`。
- 显式删除任务在同一逻辑事务中删除任务行及其全部派生 DB 行，并投递可重试 purge job 清理 `uploads/` 与 `output/`；物理删除失败不回滚逻辑删除。四类局点设备台账及其最小字符串 `task_id` 关联永久保留。
- 启动回填扫描全部任务目录；数据库仍为 `pending`/`running` 而现场 `system.json` 已终态且缺少 `task.json` 时，用任务行、规则结果和终态时间恢复任务并补写 `task.json`，不读取或回填 KPI JSONL/旧点表。
- 界面重传同名包先覆盖确认，确认后清空旧任务并用当前数据包全量重建；创建接口兜底矩阵：同名且 checksum 一致 → `202` + `Location`，只恢复 `uploads/<task_id>/` 现场、不自动重跑；checksum 不一致 → `409 package_checksum_conflict`。
- 手动设备 ID（`reserve` 与 `PATCH /api/v2/tasks/{task_id}/device-id`）必须命中 `inventory_devices.device_id`，否则 `400 device_not_found` 且不写任务记录。

## 16. KPI v8 基础指标模型

KPI v8 采用追加式表族，不迁移、不导出 v7 表：

- `kpi_v8_resources`：保存 `MU_`、`ME_`、`UNIT_` 资源的中英文名、语义键、来源与启停状态；`ME_` 资源编码必须是数字。
- `kpi_v8_unit_fragments` / `kpi_v8_metric_aliases`：辅助文件片段与指标别名，均显式治理，不自动成为绑定关系。
- `kpi_v8_discovered_metrics`、`kpi_v8_column_ignores`、`kpi_v8_pending_*`：任务表头发现、忽略列与治理事实。
- `kpi_v8_threshold_configs`、`kpi_v8_baselines`：长期阈值与基线，基线按版本、单元、列和对象选择器区分。
- `kpi_v8_import_events`、`kpi_v8_audits`、`kpi_v8_settings`：导入事件、操作审计与一次性升级提示。

测量单元与指标列的归属只冻结在 `output/<task_id>/kpi_v8/snapshot.json`；结果、证据和导出保存在同一任务
派生目录，任务清理时级联移除。长期资源、阈值、基线和审计不被任务清理删除。
