# 046 研究与决策（阶段 0）

**日期**：2026-12-14 | **输入**：[spec.md](./spec.md)、`.specify/memory/constitution.md`、现有代码（`app/services/kpi_v7`、`app/services/kpi_v8`、`app/inspectors/kpi`、`web/src`）

本文件只记录规格没有固定、但实现必须二选一的技术决策。标 **[待用户确认]** 的决策在 plan review 时请用户确认；未标记的决策由本文件定稿。

## 现状结论（只读调研）

- 代码库中同时存在三代 KPI 实现：`kpi_v6`（仅模型残留）、`kpi_v7`（约 7.9k 行服务 + 前端全部 KPI 页面）、`kpi_v8`（约 6k 行服务 + 后端接口，前端未接入）。前端仍调用 v7，而实际执行的规则 `kpi.measurement_units` 是 v8 实现，报告模板读 v8 产物。
- v7/v8 都依赖 046 已否定的机制：预置测量单元（`kpi_presets.yaml`、`db.py` 启动写入）、文件识别片段（`kpi_v8_unit_fragments`）、全局指标身份（`source_column_key` 跨单元共享）、预置阈值、基线与持续点判定。
- 执行器、任务服务、留存清理和报告对 v7/v8 有硬编码耦合：`executor.py` 用 v7 `selector` 收窄 KPI 文件范围；`tasks.py` 在任务终态前校验 v7 快照；`retention.py` / `task_db.py` 带有 `kpi_v7` 专属清理 fence；`report.py` 读 `kpi_v8/` 目录。
- 任务创建已有网元类型字段 `rule_network_element_type`（巡检包必选、大写归一），分类配置 `classify_rules.yaml` 以 `profiles` 声明网元类型（如 `UMF`、`CSP`），`kpi/` 目录由分类规则统一落盘。
- v8 的资源导入已具备「CSV + 预览 + 原子提交 + 导入事件」骨架；v8 的文件解析已具备元数据行、周期列、对象维度、质量列处理，可作为新模块的参考实现，但不直接复用其身份模型。

## 决策

### D1 单一实现：新建无版本后缀的 `kpi` 模块，退役 v6/v7/v8（用户已确认）

- **决策**：新建 `app/services/kpi/`、`app/models/kpi.py`（DTO）与 `kpi_*` 长期表；`app/inspectors/kpi/measurement.py` 重写为 046 语义（`rule_version` 升为 `9.0.0`）。同一提交内删除 `app/services/kpi_v7`、`app/services/kpi_v8`、`app/api/kpi_v7`、`app/api/kpi_v8`、`app/models/kpi_v6.py`、`app/models/kpi_v7.py`、`app/models/kpi_v8.py`、`app/services/kpi_measurement_units.py`、`deploy/config/kpi_presets.yaml`，以及 v7/v8 的专属测试、契约快照、E2E 夹具和前端页面/组件；v7/v8 长期表通过既有「固定表名 drop」机制清理。
- **理由**：宪法要求同一能力只能有一套实现和一个配置来源；v7/v8 的身份模型（预置单元、片段、跨单元指标、预置阈值、基线）与 046 规格正面冲突，保留它们等于保留第四套平行实现。
- **随之移除的能力**（均属 046「不在第一阶段范围」或被 046 取代）：v7 基线与版本、v7 证据库、v7/v8 任务对比与导出、v8 基线建议、v8 待处理项、v8 预置阈值、v7 任务发布状态与清理 fence 中的 KPI 专属部分。任务通用的派生数据清理机制保留。
- **替代方案**：在 v8 上原地改造——违反「破坏性变更必须进入新版本」且会把 046 与已否定的片段/资源模型绑在一起；再建 `v9` 与 v7/v8 并存——违反宪法的单一实现原则。均不采用。

### D2 接口前缀：`/api/v1/kpi/*`

- **决策**：新接口全部位于 `/api/v1/kpi/...`；`/api/v7/kpi` 与 `/api/v8/kpi` 随实现一起删除。
- **理由**：`/api/v1` 目前没有 `kpi` 资源，新增不改变 v1 既有字段含义；KPI 是平台能力而非外部版本化 API，继续堆叠 `v9` 只会延续平行实现。前端是唯一消费者，随本次一起切换。

### D3 网元类型来源

- **决策**：沿用任务字段 `rule_network_element_type` 作为任务唯一的网元类型，取值来自 `classify_rules.yaml` 的 `profiles` 键；测量单元的 `network_element_types`、格式配置的覆盖键都必须是该集合的子集，保存或加载时校验。

### D4 测量单元名称匹配与候选

- **决策**：单元身份为 `unit_code`（小写字母、数字、下划线）。名称匹配走 `kpi_unit_aliases`（含单元自身的 `name_en`、`name_zh` 与别名，均保存 `name_norm`，`name_norm` 全局唯一）。候选表 `kpi_unit_candidates` 以 `name_norm` 为唯一键。
- **归一化**（FR-010）：NFC → 去成对引号（`“”‘’"'`）→ 全角转半角 → 合并空白 → `casefold`。
- **文件归属顺序**（FR-015/016）：文件内名称 → 命中别名 → 已匹配单元（校验启用、归属网元类型）；未命中 → 候选表（待确认 / 已忽略 / 已确认但单元已停用或不在本网元范围）；文件内无名称 → 文件名推导（`ne333_<Unit_Name>_<period>_<fragment>_<ts>.csv` 中 `Unit_Name` 的下划线转空格）后走同一流程；仍无法得到名称 → 无法识别。文件内 `NE Type` 与任务网元类型不一致 → 网元类型不匹配（优先级高于其他判断）。
- **候选写入时机**：在规则私有 prepare（发现阶段）内 upsert，任务串行执行保证无并发写；候选只更新 `last_seen_*` 与出现次数。

### D5 格式配置文件

- **决策**：新增 `deploy/config/kpi_formats.yaml`，结构为 `defaults` + `network_element_types.<TYPE>` 覆盖项；每项包含 `format`（`wide`，第一阶段只有宽表；`long` 为保留值但加载时拒绝）、`unit_name_line`（正则，取第一个捕获组）、`ne_type_line`（正则）、`period_columns`、`time_columns`、`quality_columns`。每种文字都提供 `en` 与 `zh` 两组列名，`zh` 以空列表占位供用户填写，生效集合为 `en ∪ zh(非空)`。
- **校验**（FR-022）：Pydantic `extra="forbid"` 严格模型；未知网元类型、未知字段、空 `period_columns`、`long` 格式、重复的列名均在加载时抛出带字段路径的错误，服务启动失败而不是静默忽略。
- **加载缓存**：按文件内容 SHA-256 缓存解析结果（与 prepare 缓存同样的轻量策略）。

### D6 文件选择

- **分卷与周期**：优先从文件名解析 `_(?P<period>\d+)_(?P<fragment>\d+)_(?P<ts>\d{8,14})\.csv$`；解析失败时周期取 `Period(Minute)` 列的唯一值、分卷视为 0。
- **选择规则**：每个单元先过滤分卷 0，再按 `15 → 5 → 30 → 1440` 取第一个有文件的周期；同一周期多个文件（多个时间戳）全部读取并按采样时间合并。其他分卷与非选中周期只计数为「未纳入（其他分卷 / 其他周期）」。

### D7 任务产物目录

- **决策**：prepare 阶段写 `output/<task_id>/prepared/kpi.measurement_units/snapshot.json`（冻结的单元定义版本、阈值、选中周期与文件、各文件归属结果、候选与指标登记计数），遵守「prepared 数据只写入 `prepared/<owner_code>/`」的宪法约束；INSPECT 阶段按规则自身惯例写 `output/<task_id>/kpi/results/<unit_code>.json`（对象 × 指标判定与最差采样点）与 `kpi/summary.json`（单元级汇总，供结果页首屏、任务摘要和报告）。证据（FR-048）直接内嵌在结果的 `worst_sample` 中（文件、对象、时间、数值、阈值），不单独建证据库。
- **重跑语义**：任务重跑与单规则重跑复用 prepare 缓存中的快照（缓存键为规则代码文件 SHA-256），因此沿用冻结定义；任务重建删除 `output/<task_id>/`，重新冻结最新定义。
- **理由**：规则 JSON 由父进程统一写入；任务派生数据可丢弃；不引入 044 的 generation 发布协议。

### D8 标签预置位置

- **决策**：预置标签由 schema 初始化按 `preset_key` 幂等写入 `kpi_tags`（与现有 v7 标签种子相同的做法），不进入任何 YAML；启动时只补缺失的预置键，不覆盖管理员的修改。

### D9 资源目录与名称对照表的导入格式

- **测量单元资源目录 CSV**：必填列 `unit_code`、`name_en`、`network_element_types`；可选列 `name_zh`、`aliases`。多值用 `|` 分隔。表头接受中英文别名（如 `单元编码`、`英文名`、`归属网元类型`）。预览/提交复用 v8 的 `dry_run` + 原子提交 + 导入事件模式。
- **指标名称对照表 CSV**：`metric_id,name_zh,name_en`，导入为全量替换（预览后整批替换，失败不写入）。对照匹配键为「去计量单位括号、去标点、小写」的英文名。
- 分隔符（用户已确认）：`network_element_types` 多值使用 `|`。

### D10 阈值模型

- **决策**：`kpi_metric_thresholds` 与指标一对一：`comparison`（`above`/`below`）、`warn_value`、`fail_value`（至少一项非空）、`revision`、`updated_by/at`；每次变更写入 `kpi_threshold_audits`。校验：`above` 时若两者都有则 `warn < fail`，`below` 时 `warn > fail`。任务启动时把阈值冻结进快照；判定按采样点独立进行。

### D11 结果读取

- **决策**：INSPECT 阶段只读快照中列出的文件，逐文件单次顺序读取（标准库 `csv`，按 `Period(Minute)` 之前的列推导对象维度），不引入 pandas 以保持 worker 内存可控；不可靠行保留并标记。

### D12 前端

- **决策**：用新页面替换全部 KPI 页面：`MeasurementUnitsPage`（候选页签 + 单元列表 + 单元详情/指标）、`TagDictionaryPage`（标签）、`TaskKpiResultPage`（结果）；删除 `MetricsLabelsPage`、`BaselineManagementPage`、`KpiMetricMaintenancePanel`、`components/kpi-v7/*`、`api/kpiV7.ts`、`api/kpiV8.ts`。所有请求经 OpenAPI 生成的客户端。

### D13 执行器与任务服务去耦

- **决策**：删除 `executor.py` 中的 KPI 专属文件收窄与 bundle 引用，KPI 规则按普通规则的 `source_refs=["kpi_all"]` + `run_on_no_match=True` 执行；删除 `tasks.py` 的 v7 快照校验、`retention.py` / `task_db.py` 的 `kpi_v7` 专属 fence 与发布状态函数；`store.attach_task_summary` 改为读取新的 `summary.json`。

### D14 真实包验收

- **决策**：`tools/verify_real_package.py` 改为调用新模块的发现与判定，输出：候选数、各归属类别的文件数、每单元选中周期与指标登记数、判定汇总；运行前后核对包的 SHA-256，使用隔离的输入/输出/数据库目录。

## 对规格假设的落地

| 规格假设 | 落地 |
| --- | --- |
| 资源目录增加「归属网元类型」列 | D9：`network_element_types`，`|` 分隔 |
| 确认时给出建议编码 | 由 `name_en` 生成：小写、非字母数字转下划线、合并下划线、去首尾下划线；冲突时追加 `_2`、`_3` |
| 测量单元不提供删除 | 无删除接口；停用后新任务不匹配，历史快照不受影响 |
| 旧预置不迁移、旧片段不再使用 | D1：表随 v7/v8 一起删除 |
| 分卷序号取时间戳之前的数字段 | D6 |
| 整体对象标记 `__all__` | 对象维度列全部为空时使用 |

### D15 规则整体状态与「全部未判定」（规划冻结）

- **决策**：`RuleResult` 状态按判定结果聚合：任一单元 `fail` → `fail`；否则任一 `warn` → `warn`；否则存在至少一个已判定采样点 → `pass`；已匹配单元存在但所有指标均未判定/无数值/不可靠 → `skip`，`skip_reason` 说明「已匹配 N 个测量单元，但没有配置阈值的指标」。结果页仍展示这些单元与未判定明细（FR-027），不引导重跑（FR-028）。
- **理由**：`pass` 必须代表「巡检执行且未发现异常」；没有任何可判定指标时返回 `pass` 会误导用户，与 SC-001 的意图一致；AGENTS 要求 `skip` 必须说明原因，此处满足。

### D16 设计模式与零兼容（用户约束，2026-12-14）

- **决策**：新 `kpi` 模块按明确的设计模式组织，而不是延续 v7/v8 的巨型脚本：规则走注册表（既有 Inspector 机制）；文件格式解析与表头对照走「策略 + 按网元类型覆盖的配置对象」；单元/候选/指标/阈值/标签等资产访问走清晰的仓储/服务分层；文件归属结果用状态机表达（`FileOutcome` + `excluded_reason`）；任务快照与结果写入走模板化的「prepare 冻结 → inspect 判定」两段式。
- **零兼容**：不保留任何历史 KPI 实现的兼容层——没有兼容路由（`/api/v7|v8/kpi` 直接删除，无 deprecated 别名）、没有兼容配置（`kpi_presets.yaml` 直接删除）、没有数据迁移（v6/v7/v8 表按固定表名 drop，不做导入转换）、没有行为开关（不存在 v8/v9 双跑或回退开关）。历史任务不迁移、不可在新 UI 查看，随任务派生数据清理。
- **理由**：宪法「单一实现与单一配置来源」只允许一套实现；兼容层会立即产生第四套平行实现。设计模式化是为了模块可替换、可测试，新增网元类型/格式只加策略与配置。
