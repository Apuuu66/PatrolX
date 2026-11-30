# 044 KPI 基础指标管理：阶段 0 研究结论（冻结）

**状态**：已冻结；作为 `plan.md`、`data-model.md`、API/文件契约和实现任务的共同依据。
**范围**：KPI 基础配置、任务执行选择、解析与判定、结果快照、证据下钻、任务生命周期、数据库清理和前端读取边界。
**证据约定**：`事实`来自当前工作区代码、规格和冻结契约；所有实现结论均已在本次规划收口时确认，不再保留待裁决项。

## 统一性能门禁

- 代表性参考包由 `tests/fixtures/make_real_package.py` 生成，生成过程固定时间戳并保持幂等。
- 任务从启动到 KPI snapshot 发布完成：`≤30s`。
- 结果页首屏：`≤2s`；单条证据：`≤3s`。
- 性能测量固定为 1 次 warmup + 5 个正式样本；warmup 不计入结果，n=5 时 P95 等价值取 5 个正式样本的最慢值。task、`uploads/`、`output/`、SQLite、`run_id`、端口、服务进程和前端浏览器上下文均按样本独立创建，warmup 与每个正式样本不得复用上一轮现场；功能 E2E、性能测试和真实包 A/B 不得并行。
- 范围外 CSV 的 `open`、`stat`、`hash`、`read` 是四个独立计数，任一非 `0` 或任一探针不可观测即失败。
- 结果首屏 CSV 解析数、evidence 文件打开数和原始点读取数必须为 `0`。
- 单个选中的 CSV 最多完整解析一次；按规范化任务相对路径统计的 parser 完整解析次数是唯一权威行为断言，解析结果供 evaluator、snapshot 和 evidence 复用，禁止重新打开 CSV。
- metrics 每页只允许读取 `current.json + result.json` 根索引 + 至多 8 个 result/index shard；evidence 只允许读取 `current.json + result.json` 根索引 + 至多 1 个 lookup shard + 至多 1 个 result row shard + `manifest.json` + 恰好 1 个目标 evidence。所有接口的文件数、单文件字节和总字节上限以文件契约的读取预算为准，`result.json` 全量读取、无界 shard 扫描和缺失读取计数均 fail-closed。
- 普通 Python 测试唯一入口是 `"$PYTHON" build.py test`，该入口显式排除 `tests/performance`；后端性能唯一入口是 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend`，前端性能唯一入口是 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`。不得直接运行裸 pytest/Playwright 性能命令，也不得把性能门禁混入普通测试或普通 E2E。
- T053 完成破坏性数据库清理后，必须重新执行 T051/T052 的后端、前端首屏和证据性能门禁；T053 前的性能结果不能作为最终验收证据。
- 性能 P95、读取计数或清理指纹任一缺失/无法观测时，门禁必须 fail-closed，不得 skip 或降级为人工判断。

## 1. Catalog 两阶段

### 冻结结论

`TaskFileCatalog` 分为路径索引和按需校验两个阶段：

1. `TaskFileCatalog.build()` 只读取并验证 manifest 结构，建立规范化 POSIX 相对路径索引；不读取业务文件内容，不对全部条目执行 `stat` 或 SHA-256。
2. 规则 `source_patterns` 先对路径执行 `re.fullmatch()` 粗筛。
3. KPI selector 依据任务启动时冻结的测量单元、已确认绑定和路径来源规则，只输出目标 CSV。
4. 仅对最终选中的文件调用 `resolve_verified()`，执行路径链安全检查、`stat`、SHA-256 和 manifest 一致性校验。
5. `verify-one` 与在线任务共用同一 selector 和文件校验路径，不得绕过范围控制。

`resolve_verified()` 返回已验证的任务相对路径；路径越界、链接、文件缺失、哈希不一致或读取失败必须返回稳定错误或 `skip_reason`，不得先打开 CSV 再判断范围。

性能探针必须在同一执行路径记录范围外 CSV 的 `open/stat/hash/read` 四个独立计数；不得用“读取次数”汇总值替代任一项。

### 拒绝方案

- Catalog 构建时全量 hash：范围成本与目标范围无关。
- 绕过 manifest 遍历目录：失去安全链和稳定文件清单。
- selector 打开 CSV 嗅探表头：违反“范围外读取为 0”。
- 只信路径而不校验最终文件：无法发现文件被替换或篡改。

## 2. KPI 选择与执行

### 冻结结论

- 只管理 `pod_metric_unit` 与 `container_metric_unit`；其他测量单元始终范围外，不创建配置资产。
- selector 只依据冻结配置、manifest 路径、路径中已知的测量单元/周期/分卷信息和 `source_patterns` 做粗筛，不打开 CSV、不嗅探表头、不解析行，也不按 CSV 内容日期排除文件。三天窗口属于解析后的点位窗口，不属于 selector 的文件范围。
- 任务发现只登记选中文件中出现的未知对象、指标和绑定；不得为发现扫描全部 CSV。
- 已录入配置优先；任务发现只登记候选/冲突，不自动覆盖已确认绑定。
- 规则只接收 selector 产出的文件集合；单个选中文件最多完整解析一次。
- KPI 私有 prepare 禁用通用 prepare 缓存：不得读取或写入通用 prepare marker，不得依据 owner Python 文件 SHA-256 命中/复用缓存；其复用只服从 KPI snapshot generation 协议。
- 无匹配文件返回 `skip` 并写入明确的 `skip_reason`；单文件失败不中断其他文件或整个任务，除非安全的发布/生命周期步骤失败。
- 任务执行保持现有 `EXTRACT → PREPARE → INSPECT` 屏障和固定并行度；KPI 文件选择发生在规则匹配之后、目标文件校验之前。

### 执行范围

- 只读分卷 `0`。
- 周期优先级固定为 `15m → 30m → 60m → 5m`，排除 `1440m`。
- parser 对全部选中文件各完整解析一次后，只在分卷 0、冻结周期内且满足 `Reliability == "Reliable"`、`Cause.strip() == ""` 的规范化记录中取最大 `StarTime` 作为窗口锚点；锚点换算为 `Asia/Shanghai` 后取所在自然日及前两日。指标值有效性只影响有效点和判定，不反向参与锚点选择；没有范围内有效 `StarTime` 时为 `unjudgeable/no_valid_start_time`。
- 有效点条件为 `Reliability == "Reliable"` 且 `Cause.strip() == ""`。
- CPU 只看当天最大值，成功率只看当天最低值，失败数只看当天有效点合计；内存只展示趋势。
- 不生成派生指标；成功率直接读取源字段。

## 3. 解析与判定

### 冻结结论

- parser 对单个选中 CSV 完整解析一次，统一规范化时间、对象、指标列、周期和分卷；所有选中文件解析完成后才确定全局最新有效 `StarTime`，再对规范化解点结果执行三天窗口过滤和周期优先级选择。不得为了求锚点二次打开 CSV。
- evaluator、snapshot 和 evidence 只消费同一批 parser 规范化结果，不重新打开文件；按规范化任务相对路径统计的 parser 完整解析次数必须 `≤1`，该断言由 parser/evaluator 层唯一权威测试覆盖，性能测试只消费机器可读探针。
- CPU：当天最大值严格大于冻结基线才需处理。
- 成功率：当天最低值低于 `100%` 才需处理。
- 失败数：当天有效点失败数合计大于 `0` 才需处理。
- 内存：不建立基线，不进入需处理，不导致任务失败。
- 仅展示：不因数值进入需处理。
- 无基线、无有效点、未知指标、缺失文件、配置冲突和不可判定必须使用稳定状态，不得静默当作 `normal`。
- `rule_version` 固定为 `7.0.0`。

## 4. 任务结果文件、快照与证据

### 冻结结论

任务结果目录固定为：

```text
output/<task_id>/
├── .kpi-result.lock
└── kpi/
    ├── current.json
    ├── publish-intent.json
    ├── publish-commit.json
    ├── .staging/
    └── generations/<generation_id>/
        ├── manifest.json
        ├── config-snapshot.json
        ├── summary.json
        ├── result.json
        ├── result-shards/shard-<4位小写十六进制>.json
        ├── result-index/shard-<4位小写十六进制>.json
        └── evidence/<evidence_id>.json
```

- `output/<task_id>/.kpi-result.lock` 是唯一任务级锁对象，位于 `kpi/` 清理边界之外；同一任务的 summary/metrics/evidence 读取持共享锁，publish、generation GC 和 KPI purge 持独占锁。不同任务互不阻塞。锁文件必须是普通文件且不得是符号链接，在任务存续期间不得 unlink、rename、replace 或用“文件存在”判定持锁；进程崩溃由操作系统释放 advisory lock，不能留下永久锁。读取方取得共享锁后必须重新读取 `current.json`，并持锁到本请求声明的全部 generation 文件打开、校验和读取完成；写方在读取旧 current 前取得独占锁，并持锁到 current 切换、`fsync`、commit 标记、任务终态或失败恢复完成为止。
- 固定锁顺序为“任务级文件锁 → 单任务数据库状态事务”；不得在持有数据库写事务时反向等待任务锁。读取锁等待 2 秒，publish/GC/purge 等待 30 秒；超时统一返回/记录稳定代码 `kpi_result_busy`，不得把锁存在或过期时间当作状态。所有路径检查必须拒绝符号链接。
- `config-snapshot.json` 在任务进入 KPI 计算前冻结；完成后不可变，且不包含自身摘要。
- `config-snapshot.json` 的摘要由 manifest、`current.json`、summary 和 result 外部引用。
- `result.json` 只是有界根索引，不得保存完整 `results` 行数组，也不得保存 `views.needs_attention`、`views.team_focus`、`views.all` 的完整 ID 数组；`views` 只允许 descriptor 与 index shard 引用。完整结果行只写 `result-shards/shard-<4位小写十六进制>.json`，视图分页和 `result_id` 精确索引只写 `result-index/shard-<4位小写十六进制>.json`，索引用途由 `shard_kind=view|lookup` 区分。
- 结果预算固定为：`result.json` 根索引 `≤4 MiB`；完整结果 `≤10,000` 行；`result-shards/` 与 `result-index/` 合计 `≤64` 个 shard 且总大小 `≤64 MiB`；任一 shard `≤4 MiB`；任一 result row shard `≤200` 行。任一上限先到即 fail-closed，过滤或分页不得通过全扫、全量 `result.json` 或目录枚举规避。
- 读取边界固定为：summary 只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引 + 至多 8 个 result/index shard；evidence 只读 `current.json + result.json` 根索引 + 至多 1 个 lookup shard + 至多 1 个 result row shard + `manifest.json` + 恰好 1 个目标 evidence。summary/metrics 不读 manifest、config-snapshot、evidence、CSV 或原始点；evidence 不读 config-snapshot、view index、其他 evidence、CSV 或原始点。
- config-snapshot、result 行和 evidence 的 `metric.unit_code` 均为 required、非空且三方一致；result 行 `evidence.evidence_id` 是 intended、required、非空，evidence 缺失也不得置 `null`。API 必须遵守显式投影别名矩阵，不得从 result 行补齐 evidence 的 required 字段。
- 首屏不读 manifest、config-snapshot、evidence、CSV 或原始点数据库；单条证据只读目标 `evidence_id` 对应文件，空窗口返回 `200 + empty_state=no_points`，不是 `424`。
- `KpiUnitBundleRef` 是 spawn 边界唯一允许的 bundle 引用，恰好包含五个必填字段：`prepared_relative_path`、`schema`、`size`、`sha256`、`row_count`，禁止额外载荷。`prepared_relative_path` 相对 `output/<task_id>/`，UTF-8 长度 `1..1024`，必须是 POSIX 相对路径且精确位于 `prepared/<owner_code>/` 下，禁止 NUL、绝对路径、反斜杠、空片段、`.`、`..`、越界和符号链接；`schema` 固定为 `patrolx.kpi.unit-bundle/1`；`size` 为 `1..1 GiB`；`sha256` 为 64 位小写十六进制；`row_count` 为 `0..10000000`。一次 `UnitOutcome` 最多 64 个 ref，总大小 `≤4 GiB`、总行数 `≤20000000`；父进程必须逐项重开普通文件，校验实际 size/SHA-256/bundle 行数后才可接收，spawn 返回值不得包含完整 CSV、evidence、parser 行或其他大载荷。
- 发布状态机固定为：独占锁与恢复闸门 → staging 写入并逐文件 `fsync` → manifest/root/shard 跨文件校验 → generation rename 与目录 `fsync` → `publish-intent.json` → 临时 current 写入 + 文件 `fsync` → `os.replace` → `kpi/` 目录 `fsync` → `publish-commit.json` → 任务 `completed`。`publish-intent` 保存旧 current 的原始字节、size、SHA-256 和候选 generation/current 身份；`publish-commit` 只记录已经由 replace + `kpi/` 目录 `fsync` 证明完成的候选。缺失、半写或哈希/事务不匹配的标记不得视为成功。
- 发布成功是任务进入 `completed` 的前置条件；首次发布失败且无可用 current 时返回 `409 kpi_result_not_ready(detail.reason="publish_failed")`，不得生成 completed、伪 current 或伪结果；已有旧 current 时所有可恢复失败都必须保留完整旧结果。恢复必须在独占锁内、任何 reader 读取 current 之前完成；无法唯一证明 old-current 或 candidate-current 时返回 `500 kpi_publish_state_uncertain`，不得暴露新旧混合结果。
- `.staging`、generation rename、current replace/fsync、commit 或任务终态任一点 `SIGKILL`/失败注入都必须有机器可读恢复矩阵；恢复只能选择完整旧 generation 或完整前向候选，不允许按目录时间猜测最新 generation。
- `.staging` 残留可在下一次发布前清理；已发布 generation 不可原地覆盖。
- generation GC 与 KPI purge 必须取得同一 `output/<task_id>/.kpi-result.lock` 独占写锁，先完成恢复闸门并等待全部 reader 释放；中断后的 GC/purge 必须可幂等恢复。GC 不得触碰 active/previous/intent 引用的 generation；purge 只删除 `output/<task_id>/kpi/`，不得删除锁文件、整个 `output/<task_id>/`、`uploads/<task_id>/`、台账、报告、任务元数据或 v7 配置资产。只有证明 `kpi/` 已不存在后才返回唯一清理态 `410 scene_cleaned`；原包清理前后必须核对 SHA-256、size、`mtime_ns`。
- KPI 私有 prepare 固定 `cache_policy=disabled`；毒 marker 夹具放在 `prepared/<owner_code>/.prepare.sha256` 并写入伪 owner SHA/伪产物。在线任务和 `verify-one --rule kpi.measurement_units` 都必须断言 marker 的 `open/stat/read/write=0`、owner Python 文件 SHA-256 计算/查询次数 `=0`、毒缓存未被消费，且仍生成新的 KPI snapshot generation；毒 marker 只用于验收，不是可复用缓存。

## 5. 数据库与保留边界

### 长期保留

SQLite 只保留以下 v7 配置表和既有长期业务资产：

```text
kpi_v7_measurement_units
kpi_v7_measurement_objects
kpi_v7_metric_definitions
kpi_v7_metric_bindings
kpi_v7_tag_definitions
kpi_v7_metric_tags
kpi_v7_baselines
kpi_v7_baseline_revisions
kpi_v7_config_audits
```

保留任务最小元数据、规则归属、台账、设备、观测、变更审计、认证、清理作业、`schema_migrations` 和 `uploads/<task_id>/`。

### 任务派生数据

任务结果、日聚合、原始点、evidence、generation、锁、lease 不进入长期数据库。任务结果和 evidence 只存在任务目录。

### 旧结构删除

- T053 使用固定的 25-name cleanup manifest：23 个当前可能存在的旧表 + 2 个历史 no-op tombstone（`task_kpi_points`、`task_kpi_points_v6`）；清单长度不代表现存表数量。
- 禁止使用 `%kpi%`、`kpi_*`、前缀、正则或动态发现删除，只允许精确名称 allowlist。
- 删除前执行 SQLite `foreign_key_check`；删除后核对保留资产计数和摘要不变。
- 旧 v2/v5/v6 KPI API、旧任务 KPI 派生路径不注册、不代理、不提供 `410` 兼容层；基线为 v2 5 paths/5 operations、v5 14 paths/17 operations、v6 18 paths/20 operations（合计 37 paths/42 operations）；T019A 迁移 4 个 v6 rule-network-assignment paths/4 operations，T049B 退役其余 33 paths/38 operations，并产出操作级 manifest。
- 二次 `init_db()` / `Base.metadata.create_all()` 不得重建旧表；`schema_migrations` 只允许新增 `044_drop_legacy_kpi_tables_v7`。
- 旧任务没有 v7 snapshot 时只返回重建提示，不在打开页面时隐式全量重算。

## 6. 配置模型与服务

### 冻结结论

- 测量单元固定为 `pod_metric_unit` / `container_metric_unit`。
- 对象身份为 `(measurement_unit_id, object_key)`，对象不是顶层关注维度。
- 指标定义使用全局 `metric_definition_id`；绑定按测量单元、对象和指标定义建立。
- 主行为标签固定为 `display_only`、`success_rate`、`failure_count`、`cpu_guard`、`memory_guard`，只存在指标定义的 `primary_behavior` 字段，不进入附加标签表。
- 附加标签是可维护的多对多关系；`团队关注` 只是普通附加标签，不建立独立关注表。
- 只有 CPU 指标可建立基线；基线唯一键为 `version + measurement_unit_id + object_key + metric_definition_id`。
- 空版本规范化为 `UNVERSIONED`；基线管理和任务冻结使用同一规范化规则。
- 预置 CSV 必须包含 `资源id`、`中文描述`、`英文描述` 三列基础数据，可选包含 `主行为标签`、`附加标签`；未知指标默认 `display_only`、`pending`、无附加标签，不按名称猜测主行为。
- 导入是整批原子提交：任一行失败整批回滚，不支持 `partial_success` 状态。
- viewer 只读；admin 可写；403 在鉴权层直接拒绝，不写业务审计。

## 7. 前端读取与交互边界

### 冻结结论

- KPI 管理、结果和证据统一使用 `/api/v7/kpi/...`。
- `/dicts` 保持普通数据字典；KPI 标签字典使用 `/tag-dictionary`。
- 任务详情是 KPI 结果唯一入口；结果页提供“需处理”“团队关注”“全部指标”三视图。
- 团队关注仅由附加标签 `team_focus` 推导；不提供独立团队关注关系或写接口。
- 首屏只请求 summary 和 metrics：summary 只读 `current.json + summary.json`；metrics 每页只读 `current.json + result.json` 根索引 + 至多 8 个 result/index shard；首屏不读 manifest/config-snapshot/evidence/CSV/原始点。打开单条证据抽屉后才请求 `current.json + result.json` 根索引 + 至多 1 个 lookup shard + 至多 1 个 result row shard + `manifest.json` + 恰好 1 个目标 evidence 文件，不读 view index、其他 evidence、config-snapshot、CSV 或原始点。
- 前端只调用生成的 OpenAPI 客户端；旧 v2/v5/v6 KPI 请求数为 0。
- 无数据、跳过、不可判定、证据不可用、配置冲突和 `scene_cleaned` 清理态必须使用明确状态展示，不得渲染为普通失败或空白。
- 四个配置页各自使用页面私有编辑器组件，不建立跨页面 `KpiConfigEditors.tsx` 写热点。

## 8. 验收结论

实现完成后必须提供以下证据：

1. OpenAPI、Pydantic、契约测试和生成客户端一致。
2. Catalog 范围外 `open/stat/hash/read` 分别计数且任一非 `0` 或不可观测即失败；首屏不读 manifest/config-snapshot/evidence/CSV/原始点；单 CSV 完整解析不超过一次；root `≤4 MiB`、完整结果 `≤10,000` 行、result/index shard 合计 `≤64` 个且 `≤64 MiB`、单 shard `≤4 MiB`、单 row shard `≤200` 行，metrics/evidence 的文件数、shard 数和字节上限探针均可机器读取。
3. CPU、成功率、失败数、内存、仅展示、无基线、无有效点、未知指标、缺失文件和周期边界用例全部通过。
4. 共享读与 publish/GC/purge 独占写竞争、锁超时 `kpi_result_busy`、publish-intent/publish-commit 的 replace/fsync/`SIGKILL` 矩阵、旧 current 保留、首次发布失败 `409 kpi_result_not_ready(detail.reason="publish_failed")`、恢复无法判定 `500 kpi_publish_state_uncertain`、任务终态、`410 scene_cleaned` 和只删除 `output/<task_id>/kpi/` 的清理边界测试通过。
5. 8 个已确认效果图页面和入口有前端测试/E2E 覆盖。
6. 真实包 A/B 每轮使用独立的仓库外 `uploads`、`output`、SQLite、`run_id`、端口、服务进程和浏览器上下文；原包只读，每轮开始前与结束后分别核对 `path_exists`、`sha256`、`size`、`mtime_ns`。两轮结果按冻结规则排除 generation/result/evidence ID、生成时间和临时绝对路径后比较业务字段；报告、trace、截图、数据库、解压内容等派生数据只写仓库外且不得进入 Git 候选。
7. 全量 `lint`、普通 `test`（唯一入口 `"$PYTHON" build.py test`，显式排除 `tests/performance`）、`contract`、`gen-web-api`、`verify`、`web-build`、`e2e` 和前端单测通过；独立性能命令显式 `PATROLX_RUN_PERF=1`，分别使用 `"$PYTHON" build.py perf-backend` / `"$PYTHON" build.py perf-web`，1 次 warmup + 5 个正式样本取最慢值，T053 后重跑 T051/T052，缺失计数 fail-closed。
