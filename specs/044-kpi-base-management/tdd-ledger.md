# KPI v7 TDD 账本

## 冻结口径

- 唯一任务来源为 [`tasks.md`](./tasks.md)，账本冻结其中全部 75 个唯一任务 ID；每行只对应一个任务，不得用区间、前缀或合并任务替代。
- 每个任务必须先产生可观测的有效 RED，再只实现使该 RED 转绿的最小 GREEN 边界。失败原因必须命中该行声明的行为，不得因语法错误、测试收集失败、缺依赖或无关异常形成假 RED。
- 普通 Python 测试的唯一权威入口是 `"$PYTHON" build.py test`。该入口必须显式排除 `tests/performance`，不得直接调用测试框架或新增另一套普通测试入口。
- 前端组件普通测试入口是 `( cd web && npm test )`；功能 E2E 入口是 `"$PYTHON" build.py e2e`；契约门禁入口是 `"$PYTHON" build.py contract`。这些入口不得互相替代。
- 独立后端性能入口是 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend`；独立前端性能入口是 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`。两条性能门禁均不混入普通 Python 测试或普通 E2E。
- `T003A` 冻结仓库外、非阻塞、fail-closed 的进程级运行锁。普通 E2E、性能、`verify`、`verify-one` 和真实包 A/B 都必须持锁；顶层 `verify` 持锁，子命令只继承并校验令牌/FD，禁止再次建锁形成自锁。该锁不复用依赖安装锁。
- 任一测试发生 runner skip、xfail、零测试收集、计数缺失、探针缺失、trace 缺失或观测失败，一律 fail-closed。业务要求的 KPI `skip + skip_reason` 是可断言的业务结果，不是允许测试 runner 跳过。
- 标为“测试先行”的任务只在任务内新增或收紧失败测试，生产 GREEN 由声明的后继实现任务闭合；后继任务开始前，该 RED 必须持续存在且不得被删除、弱化或改成 skip。
- 表中测试路径是对应任务冻结的权威规划路径；若实现拆分辅助测试文件，辅助测试只能转调权威断言，不得形成第二个权威层。
- 证据根统一使用仓库外 `PATROLX_EVIDENCE_ROOT`。所有报告、trace、截图、数据库摘录和真实包指纹只写入该目录或另一个仓库外隔离现场，不得进入 Git。

## 不可拆分串行链

下列链是执行屏障。前一任务未通过自己的 RED 到 GREEN 验证时，后一任务不得开始写测试或实现。

| 串行链 | 冻结含义 |
| --- | --- |
| T003A → T003B → T004A1 | 先建立仓库外运行锁并接入 build，再扩展 OpenAPI 深度门禁，最后才由公共 E2E harness 接管 build 入口集成。 |
| T012A → T012B → T013 → T014 → T015A → T015B | bundle 通道、缓存禁用、巡检器接线、任务终态发布、精确 purge 和 retention E2E 依次串行。 |
| T021 → T022 → T023 | 结果 API 契约测试先红，随后实现 summary 和 metrics，再以读取预算测试封闭端口。 |
| T027 → T028 → T029 → T031 | 证据 API 契约测试先红，随后实现单证据端点、证据集成和损坏恢复，最后执行 E2E。 |
| T032 → T033 | 配置 API 契约测试先红，随后才实现配置写端点。 |
| T038 → T039 | 基线 API 契约测试先红，随后才实现基线值编辑端点。 |
| T044 → T045 | 标签 API 契约测试先红，随后才实现标签字典端点。 |
| T024 → T025 → T025B → T030B | 结果页容器、结果视图、组合筛选和证据抽屉窄接线依次串行，禁止并行重写 `TaskKpiResultPage.tsx`。 |
| T019C → T018A2 | 运行时 OpenAPI equality 完成后，才允许复核生成客户端的 v7 operation equality 和零 drift。 |
| T049A → T049B → T049C → T050 | 旧前端逐文件退役、旧后端 operation 退役、生成客户端清零和全旅程网络请求计数依次封闭。 |

## 共享写链

下列共享热点只允许按箭头方向移交写入权。任务标为 `[P]` 不覆盖这些链。

| 共享写链 | 移交条件 |
| --- | --- |
| T001 → T019A → T049B | OpenAPI 契约冻结后迁移 4 paths 和 4 operations，最后由 T049B 精确退役旧 route 并拥有 `app/api/kpi_v6.py`。 |
| T005A → T053 | schema、publication/fence DAO、幂等表、revision/唯一键/外键和保留资产边界冻结后，破坏性旧表清理才允许执行。 |
| T014 → T015A → T015B | 终态发布完成后，T015A 才可只删除 `output/<task_id>/kpi/`；T015B 最后只写 retention seed/spec 与独立配置。 |
| T018A2 + T049B → T049C → T050 | T049C 负责生成客户端旧 operation 清零；T050 负责浏览器全旅程旧 KPI 请求计数为零。 |
| T053 → 重跑 T051/T052 → T054 → T055 → T056 | 清理后必须重新形成性能和运行证据，随后全量门禁、真实包 A/B 和 Git 审计串行执行。 |

## 冻结依赖总表

```text
T003A -> T003B -> T004A1
T014 -> T015A -> T015B
T024 -> T025 -> T025B -> T030B
T021 -> T022 -> T023
T027 -> T028 -> T029 -> T031
T032 -> T033
T038 -> T039
T044 -> T045
T020 -> T001
T019C -> T018A2
T018A2 + T049B -> T049C -> T050
T049A -> T049B
T049B 依赖 T001 + T017 + T019A + T049A
T049A 依赖 T026 + T031 + T037 + T043 + T048 + T018A2
T031 依赖 T029 + T004A1
T051 依赖 T003 + T003A + T049B
T052 依赖 T003 + T003A + T049C
T005A -> T053
T053 依赖 T005A + T049B + T050 + T051/T052 清扫前运行证据
T053 -> 重跑 T051 + T052 -> T054
T056 依赖 T054 + T055
```

`T018A2` 只验证 v7 operation equality 和零 drift，不得要求旧 operation 已在 T018A2 清零；旧 operation 清零归 T049C（生成客户端）和 T050（全旅程网络请求）。

## 证据类型

- `契约`：OpenAPI、Pydantic、runtime schema、operation 或错误码 equality。
- `单元`：纯判断、解析、选择、状态派生和组件行为。
- `集成`：事务、revision、审计、文件读取预算、发布、恢复和清理编排。
- `E2E`：真实用户入口、跨层接线、trace、请求清单和截图。
- `性能`：独立 warmup 与正式样本、机器可读耗时和文件访问计数。
- `构建`：`"$PYTHON" build.py test`、`"$PYTHON" build.py contract`、`"$PYTHON" build.py gen-web-api`、`"$PYTHON" build.py web-build` 的退出码与无 drift 结果。
- `文档`：链接检查、术语扫描和冻结文档口径。
- `真实数据审计`：仓库外 A/B 现场、原包 SHA-256/size/mtime_ns 和结果一致性。
- `Git 审计`：暂存路径、禁入后缀、人工归属确认和提交记录。

## 75 任务 TDD 账本

| 任务 ID | 权威测试文件 / 测试入口 | RED 断言（预期先失败的具体行为） | 最小 GREEN 实现边界 | 依赖 | 证据类型 | 最终执行 owner |
| --- | --- | --- | --- | --- | --- | --- |

| T001 | `tests/contract/test_kpi_v7_contract.py`；`"$PYTHON" build.py test` | 缺少任一冻结 v7 operation；`color` 不接受 `null`；绑定允许空 `metric_definition_id`；缺少 `409 kpi_result_not_ready` 或 `409 kpi_result_busy`；`KpiUnitBundleRef` 接受额外字段或越界路径。 | 先写契约 RED，再只更新 `docs/api/openapi.yaml`、`app/models/kpi_v7.py` 和该契约测试，冻结 DTO、错误码、导入、标签颜色、审计、幂等、结果端点及五字段 bundle；不修改路由或仓库内生成客户端。 | 无 | 契约 | MAIN |
| T002 | `tests/test_kpi_v7_fixture.py`；`"$PYTHON" build.py test` | 固定时间戳或固定 ID 不稳定；生成器缺少 CPU 超基线、成功率低、失败数、内存、无基线、无有效点、未知指标、缺失文件或多周期场景；两次生成哈希不同。 | 只扩展 `tests/fixtures/make_real_package.py` 生成合成 v7 包及确定性边界，不写生产实现。 | 无 | 单元，fixture | C |
| T003 | `tests/performance/test_kpi_v7_probe.py`；独立后端性能入口 | 计数缺失时测试仍继续；范围外 CSV 的 `open/stat/hash/read` 漏计；首屏 evidence 读取或单 CSV 完整解析次数不可观测；探针引用真实数据。 | 只在 `tests/performance/conftest.py` 和 `tests/performance/kpi_v7_probe.py` 建立 fail-closed 探针与机器可读计数，不运行最终阈值门禁。 | 无 | 性能探针 | B |
| T003A | `tests/build/test_run_lock.py`、`tests/build/test_build_quality.py`；`"$PYTHON" build.py test` | 锁文件落入仓库、阻塞等待、获取失败仍继续、第二实例未立即非零退出、子命令再次建锁、令牌/FD 未校验、复用依赖安装锁；普通 E2E、性能、`verify`、`verify-one` 或真实包 A/B 绕过运行锁。 | 只新增 `app/core/run_lock.py`、`tests/build/test_run_lock.py` 并接入 `build.py`、`tests/build/test_build_quality.py`：建立仓库外非阻塞 fail-closed 进程锁；重型入口统一持锁；顶层 `verify` 持锁，子命令仅继承并校验令牌/FD，禁止自锁。 | 无 | 构建，运行锁 | MAIN |
| T003B | `tests/test_contract.py`、`tests/build/test_build_quality.py`；`"$PYTHON" build.py test` | schema、required、nullable、enum、错误响应、security、parameters、path、operationId 或 `$ref` 闭包任一不同仍通过；运行时缺 operation 未被发现；门禁子命令未继承 T003A 令牌/FD。 | 只扩展 `app/contract/export.py`、契约测试、`build.py` 和 build 质量门禁，完成静态与运行时深度 equality；不新增领域路由，不复用安装锁。 | T001、T003A；串行 T003A → T003B | 契约，构建 | MAIN |
| T004 | `tests/test_kpi_v7_fixture.py`；`"$PYTHON" build.py test` | SC-012 少任一场景、固定时间戳不稳、二次生成哈希不同或 fixture 引用真实数据路径。 | 只在 fixture 测试中接入 T002 产物并冻结场景映射、固定元数据和哈希幂等断言，不改变生产代码。 | T002 | 单元，fixture | C |
| T004A1 | `web/e2e/v7-harness.test.ts`；`( cd web && npm test )`、`"$PYTHON" build.py e2e` 配置校验 | harness 串用共享目录或端口；手写 `current.json`；调用旧 v6 seed；固定 result/evidence ID；Playwright 允许并行或复用 server；成功路径不保留 trace；`npm e2e` 或 build 入口绕过 T003A 运行锁。 | 只由 MAIN 建立 v7 专用默认 launcher、公共 Playwright 默认配置、`start-backend.sh`、manifest schema、独立 database/port/uploads/output、`workers: 1`、`fullyParallel: false`、`reuseExistingServer: false` 和受锁保护的 package/build 入口；独占默认 launcher/config 与 package scripts。 | T001、T002、T003A、T003B；串行 T003A → T003B → T004A1 | E2E harness | MAIN |
| T004A2 | `web/e2e/kpi-v7-upload-smoke.spec.ts`；`"$PYTHON" build.py e2e` | 真实上传不可达；manifest 缺任务 A/B、result/evidence ID、损坏 evidence、计数、baseline revision、配置实体或 cleaned task；ID 不由 `current.json`、manifest 或 API 派生。 | 只新增真实上传 smoke 和 manifest 派生校验，使用 T004A1 现场，不手写发布文件。 | T004A1, T014, T019C, T018B | E2E smoke | C |
| T005A | `tests/test_kpi_v7_schema_bootstrap.py`；`"$PYTHON" build.py test` | `kpi_v7_task_publication_states` 的 DDL、ORM、bootstrap、DAO 任一缺失；`task_data_purge_jobs` completed-fence DAO 缺失；`kpi_v7_idempotency_records` 或唯一键缺失；publication CAS 少 `task_id + publish_epoch + transaction_id + current_generation_id` 任一字段；旧 epoch 延迟写入覆盖新 generation；revision、唯一键、外键或保留资产错误。 | 只修改 `app/models/db.py`、`app/services/task_db.py` 和 schema 测试，显式建立九张 v7 配置表、`kpi_v7_task_publication_states` DDL/ORM/bootstrap/DAO、`task_data_purge_jobs` completed-fence DAO、`kpi_v7_idempotency_records`、固定单元幂等初始化、revision/唯一键/外键和台账/设备/观测/规则归属保留资产；CAS 命中后才写入，旧 epoch 延迟写入返回 no-op。 | T001 | 数据库集成 | A |
| T005B | `tests/test_kpi_v7_repository.py`；`"$PYTHON" build.py test` | 仓储跨事务读取 mutable 配置；草稿与确认状态混淆；返回不完整实体；revision 读取错误。 | 只实现 `app/services/kpi_v7/repository.py` 的查询、revision 和实体边界。 | T005A | 单元，集成 | A |
| T006 | `tests/test_kpi_v7_config_core.py`；`"$PYTHON" build.py test` | 部分事务提交；viewer 写入产生审计；失败请求消费幂等键；同键异指纹不冲突；同键同指纹不重用响应；并发双写成功两次；30 天过期错误。 | 只实现 `app/services/kpi_v7/config.py` 和 `imports.py` 的配置写、CSV 导入、颜色、审计、原子 revision 与持久化幂等。 | T005B | 集成，事务 | A |
| T006B | `tests/test_kpi_v7_api_imports.py`；`"$PYTHON" build.py test` | 导入路由缺失或重复注册；失败请求消费 key；viewer 可写；`201 KpiImportResultV7` shape 漂移；`400/409/413/422` 或幂等 Header 不一致；重复执行导入。 | 只实现 `app/api/kpi_v7/imports.py` 的单路由，委托 T006 服务，不复制服务逻辑。 | T006, T017, T001 | 契约，API 集成 | A |
| T007 | `tests/test_scanning_catalog.py`；`"$PYTHON" build.py test` | Catalog build 阶段执行全量 `stat` 或 SHA-256；范围外文件进入 `resolve_verified()`；路径穿越未被拦截。 | 只实现 `app/services/scanning/catalog.py` 两阶段 catalog：build 建立索引，最终 resolve 才安全校验、stat 和 hash。 | T001 | 单元，集成 | B |
| T008A | `tests/test_kpi_v7_selector.py`；`"$PYTHON" build.py test` | selector 读取范围外 CSV；查询 mutable DB；纳入分卷非 0、`1440m` 或错误周期；自行解析 CSV；无匹配不返回 `skip_reason`。 | 只实现 `app/services/kpi_v7/selector.py` 的冻结配置路径选择、周期 `15m → 30m → 60m → 5m` 和业务 skip，不拥有三天窗口。 | T007, T010 | 单元 | B |
| T008B | `tests/test_kpi_v7_discovery.py`；`"$PYTHON" build.py test` | 为发现扫描范围外 CSV；未知测量单元写入 v7 配置；候选覆盖 confirmed；新 CPU 身份未创建为 `no_baseline`；未知指标未先建定义。 | 只实现 `app/services/kpi_v7/discovery.py` 的限域发现、候选和冲突登记，复用 T009 解析接口。 | T005B, T006, T008A, T009 | 集成 | B |
| T009 | `tests/test_kpi_v7_parser.py`、`tests/test_kpi_v7_evaluator.py`；`"$PYTHON" build.py test` | 接受非 `Reliable`、非空 `Cause` 或非法时间；窗口锚点错误；CPU 等于基线被误判；成功率 100% 或失败数 0 被误判；内存进入需处理；`rule_version` 不是 `7.0.0`。 | 只实现 `app/services/kpi_v7/parser.py` 与 `evaluator.py` 的单次完整解析、三天窗口和五类判定接口。 | T001 | 单元 | B |
| T010 | `tests/test_kpi_v7_config_snapshot_core.py`；`"$PYTHON" build.py test` | 快照读取 mutable 配置；内存出现基线；标签颜色未冻结；revision 缺失；任务期间配置变化影响快照；快照哈希不稳定。 | 只实现 `app/services/kpi_v7/config_snapshot.py`，冻结固定单元、confirmed 绑定、标签颜色、基线和 revision。 | T005B, T006 | 单元，集成 | B |
| T011A | `tests/test_kpi_v7_snapshot.py`；`"$PYTHON" build.py test` | publish intent 或 commit 半写仍切 current；失败覆盖旧 current；新旧 generation 混合；shard 越界；publication metadata 缺失；恢复闸门错误。 | 只实现 `result_lock.py`、`snapshot.py` 的锁、分片、staging、rename、fsync、intent/current/commit 和恢复协议。 | T010 | 集成，文件系统 | B |
| T011B | `tests/test_kpi_v7_evidence_store.py`；`"$PYTHON" build.py test` | 首屏预生成 evidence；单请求读取多个 evidence；损坏 evidence 拖垮结果快照；读取预算不可观测。 | 只实现 `app/services/kpi_v7/evidence.py` 的单证据写入与单目标读取边界。 | T011A | 集成，文件系统 | B |
| T012A | `tests/test_executor_kpi_v7.py`、`tests/test_unit_runtime.py`；`"$PYTHON" build.py test` | 完整 CSV 或 evidence 进入 spawn 返回值；worker bundle 越界未拦截；父进程未重开校验 bundle；范围外 CSV 进入 `open/stat/hash/read`。 | 只接入 selector 与五字段 `KpiUnitBundleRef`，补齐 worker 到父进程的受限通道和范围校验。 | T007, T008A, T008B, T009, T010, T011A, T011B | 集成，执行器 | B |
| T012B | `tests/test_executor_kpi_v7.py`、`tests/test_unit_runtime.py`；`"$PYTHON" build.py test` | KPI 私有 prepare 读取或写入通用 marker；依据 owner Python SHA 命中缓存；在线与 CLI 的 `kpi.measurement_units` 路径不同。 | 只禁用 KPI 通用 prepare 缓存并统一 `verify-one --rule kpi.measurement_units` 执行路径。 | T012A | 集成，执行器 | B |
| T013 | `tests/test_kpi_measurement_inspector.py`；`"$PYTHON" build.py test` | 单 CSV 失败中断整个任务；无匹配静默 pass；遗留派生指标；解析结果未接入 snapshot/evidence；`rule_version` 偏离 `7.0.0`。 | 只完成 T009 判定到 T011A/T011B 产物的巡检器接线，单文件错误隔离为业务 skip/error。 | T009, T012B, T011A, T011B | 集成，巡检器 | B |
| T014 | `tests/test_task_terminal_publication.py`；`"$PYTHON" build.py test` 与 CLI 目标路径 | 发布失败仍 completed；首次失败未返回 `409 kpi_result_not_ready`；旧 current 被覆盖；publication metadata 缺失；旧 v6 terminal publication wiring 仍被引用；锁顺序反向；在线与 CLI 终态不同。 | 只清理旧 v6 terminal publication wiring，并实现在线/CLI 统一 v7 终态门禁：要求 `publish-commit` 与 `kpi_v7_task_publication_states` 持久化，写任务级 snapshot schema、publish state 和 last commit marker；增加 import smoke、在线执行和 CLI 执行测试。 | T013, T011A, T011B | 集成，CLI/API 一致性 | B |
| T015A | `tests/test_retention.py`；`"$PYTHON" build.py test` | 删除 `output/<task_id>/` 父目录、`uploads/<task_id>/`、`.kpi-result.lock`、报告、任务元数据或任一 v7 保留资产；原包 SHA-256/size/mtime_ns 变化；旧 `TaskKpi*` model/service 依赖残留；completed fence 未持久化或重跑未覆盖旧 fence；未开始、半清理、重启恢复或重复清理错误；未 completed 却返回 `410 scene_cleaned`。 | 只清理旧 `TaskKpi*` model/service 依赖，并在任务独占锁内删除 `output/<task_id>/kpi/`；保留 output 父目录、uploads、锁文件、报告、任务元数据和 v7 配置/台账/设备/观测/规则归属资产；completed fence 持久化在 `task_data_purge_jobs`，任务重跑必须覆盖/清除旧 completed fence；仅 completed 且 KPI 目录缺失时映射 410。 | T011A、T011B、T014；串行 T014 → T015A | 集成，保留资产 | B |
| T015B | `web/e2e/seed_retention.py`、`web/e2e/retention.spec.ts`、`web/playwright.retention.config.ts`；`"$PYTHON" build.py e2e` | 清理后返回 500；未 completed fence 返回 410；completed 且 KPI 目录缺失未返回 410；原包属性变化；重复清理失败；v7 measurement-history 覆盖缺失；修改公共 launcher、默认 Playwright 配置、`start-backend.sh` 或 package scripts。 | 原地改写/替换 retention seed/spec，保留独立 `playwright.retention.config.ts` 并建立 v7 measurement-history 覆盖，接入 T003A 运行锁；不得迁移或拆分 `seed_kpi_measurement_history.py`，该旧 seed 由 T049A 逐文件退役；Writer C 只编写，MAIN 串行执行 E2E。 | T015A、T004A1；串行 T014 → T015A → T015B | E2E retention | C |
| T016 | `tests/test_kpi_v7_query.py`；`"$PYTHON" build.py test` | summary 读取 root 之外的 evidence；metrics 读取 manifest 或超过 8 个 shard；首屏预生成 evidence；半清理返回 410；清理后 500；错误优先级错误。 | 只实现 `app/services/kpi_v7/query.py` 的 summary、metrics、evidence 只读装配、shard 定位和固定错误优先级。 | T011A, T011B | 集成，读取预算 | MAIN |
| T017 | `tests/test_kpi_v7_api_shell.py`；`"$PYTHON" build.py test` | viewer 可写；错误结构漂移；导入路由包即注册领域端点；权限依赖边界不一致。 | 只建立 `app/api/kpi_v7/__init__.py`、`dependencies.py`、统一错误与 admin/viewer 边界，不注册领域端点。 | T016 | 契约，API shell | MAIN |
| T018A1 | `web/src/api/client.runtime.test.ts`；`( cd web && npm test )` 与 `"$PYTHON" build.py gen-web-api` 后 drift 检查 | 页面手写 v7 路径；生成文件 drift；出现第二份 generated client；运行时漏 operation。 | 只接入 `openapi-fetch` 单源生成式 v7 runtime，保留旧 wrapper；单源文件仅为 `web/src/api/client.ts`。 | T001 | 前端 runtime，生成 | MAIN |
| T018A2 | `web/src/api/client.runtime.test.ts`；`( cd web && npm test )`、`"$PYTHON" build.py gen-web-api`、`git diff --exit-code -- web/src/api/client.ts` | 运行时 v7 operation 集合与静态 OpenAPI 不一致；生成命令产生 drift；任务错误地要求旧 operation 已在 T018A2 清零。 | 只重生成客户端并冻结 v7 operation equality、完整 operation 清单和生成文件零 drift；不承担旧 KPI 字符串清零，旧 operation 清零归 T049C/T050；`InspectorsPage.tsx` v6→v2 由 MAIN 在 T018A2 后纳入 T049A。 | T018A1、T019C；串行 T019C → T018A2 | 前端 runtime，生成 | MAIN |
| T018B | `web/src/App.test.tsx`、`web/src/layouts/MainLayout.test.tsx`、`web/src/pages/TaskDetailPage.test.tsx`；`( cd web && npm test )` 与 `"$PYTHON" build.py web-build` | 旧菜单残留；`/dicts` 与 `/tag-dictionary` 混淆；任务详情出现多个 KPI 入口；四个配置路由不可达。 | 只在 App、MainLayout、TaskDetailPage 接入基础指标菜单、四个配置路由和任务详情唯一 KPI 入口。 | T024, T025, T025B, T030B, T034, T035, T040, T046 | 前端集成，构建 | MAIN |
| T019A | `tests/test_rule_network_assignments_v2.py`；`"$PYTHON" build.py test` | 4 paths 或 4 operations 迁移计数不符；资产表丢失；v7 DTO 污染规则归属迁移；旧操作仍作为迁移结果。 | 只实现 `rule_network_assignments.py`、v2 API 和 OpenAPI 迁移段落，保留四张资产表，不改 router/main。 | T001 | 契约，API 迁移 | MAIN |
| T019B | `tests/test_kpi_v7_route_mount.py`；`"$PYTHON" build.py test` | v7 shell path 未注册；v2 迁移路由不可达；路由包重复注册；错误挂载旧 KPI route。 | 只在 `app/api/router.py` 和 `app/main.py` 挂载 T017 shell 与 T019A v2 路由，保留旧 routes，不断言完整 equality。 | T017, T019A | 路由集成 | MAIN |
| T019C | `tests/test_kpi_v7_route_mount.py`；`"$PYTHON" build.py test` 与 `"$PYTHON" build.py contract` | imports/results/evidence/config/audits/baselines/tags 任一领域路由漏挂或重复挂载；operation 缺失；静态与运行时 schema 深度不一致。 | 只聚合全部领域路由并调用 T003B 深度门禁，冻结 operation manifest 与 equality，不新增业务实现。 | T006B, T022, T028, T033, T033A, T039, T045, T019B, T003B | 契约，路由 runtime | MAIN |
| T020 | 文档链接检查与关键口径扫描；文档变更执行 `"$PYTHON" build.py lint`，相关测试执行 `"$PYTHON" build.py test` | 文档仍描述任务级 KPI 入库、7 日趋势、v6 快照、旧 v6 主入口或非 Pod/Container 范围；链接失效。 | 只更新 `docs/architecture.md`、`docs/data-model.md`、`docs/design/mechanisms.md`、`docs/design/DESIGN.md` 的 v7 数据流、文件快照和退役说明。 | T001 | 文档 | MAIN |
| T021 | `tests/contract/test_kpi_v7_results_api.py`；`"$PYTHON" build.py test` | summary 或 metrics 字段、root/shard 分页、稳定排序、`409 kpi_result_busy`、`410 scene_cleaned`、`409 kpi_result_not_ready` 或空结果状态与 OpenAPI 不一致。 | 本任务只写失败契约并冻结期望；不实现生产端点，GREEN 由 T022 闭合。 | T017 | 契约 | B |
| T022 | `tests/contract/test_kpi_v7_results_api.py`；`"$PYTHON" build.py test` | T021 的结果契约仍红；端点越权；首屏读取 evidence、manifest 或 CSV；返回新旧混合结果。 | 只实现 `app/api/kpi_v7/results.py` 的 summary 与 metrics，委托 `query.py` 冻结接口。 | T021, T017 | API 集成 | B |
| T023 | `tests/test_kpi_v7_api_results.py`；`"$PYTHON" build.py test` | summary 读取非 `current.json + summary.json`；metrics 读取 config-snapshot、evidence、CSV 或原始点；读取超过根索引和页内 shard；超过 8 个 shard；切换视图请求 evidence。 | 只增加读取预算与范围断言并做满足冻结预算所需的窄修正，不新增另一套查询实现。 | T022 | 集成，读取预算 | B |
| T024 | `web/src/pages/TaskKpiResultPage.test.tsx`；`( cd web && npm test )` | 默认视图不是需处理；空状态被当成功；切换视图加载 evidence；已清理或无 v7 snapshot 提示缺失；`TaskKpiResultPage.tsx` 被多人并行改写。 | 只实现结果页容器、三视图默认排序、团队关注筛选和清理/重建状态；冻结 `TaskKpiResultPage.tsx` 串行链 T024 → T025 → T025B → T030B。 | T018A1、T023 | 前端单元 | C |
| T025 | `web/src/components/kpi-v7/KpiResultViews.tsx`、`KpiMetricResultsTable.tsx` 及对应 Vitest；`( cd web && npm test )` | 仅展示指标进入需处理；内存生成失败结论；缺失基线误报；风险排序替代固定排序；趋势、关注原因或基线差异缺失。 | 只实现结果分组、趋势摘要、关注原因、基线差异和固定排序 `当前判定 → 昨日趋势 → 重要级别 → 稳定标识`；不得并行改写结果页容器。 | T024；串行 T024 → T025 → T025B → T030B | 前端组件 | C |
| T025B | `web/src/components/kpi-v7/KpiResultFilters.tsx` 及对应 Vitest；`( cd web && npm test )` | 团队关注写成独立关系；主行为与附加标签混淆；多附加标签未按同时满足；组合筛选改变全局计数。 | 只实现主行为单选、附加标签多选、测量单元和关键字组合筛选及结果页窄接线；不得重写结果容器。 | T025；串行 T024 → T025 → T025B → T030B | 前端组件，集成 | C |
| T026 | `web/e2e/kpi-v7-workbench.spec.ts`；`"$PYTHON" build.py e2e` | 任务详情入口不可达；视图计数错误；首屏出现 evidence 请求；三视图切换破坏筛选。 | 只编写结果页完整入口 E2E 并保留截图和 trace，不改页面实现范围。 | T024, T025, T025B, T018B, T004A1 | E2E | C |
| T027 | `tests/contract/test_kpi_v7_evidence_api.py`；`"$PYTHON" build.py test` | evidence DTO 缺对象、周期、来源或冻结基线；跨对象被允许；证据不可用或清理错误码漂移。 | 本任务只写失败契约并冻结期望；不实现生产端点，GREEN 由 T028 闭合。 | T017 | 契约 | B |
| T028 | `tests/contract/test_kpi_v7_evidence_api.py`；`"$PYTHON" build.py test` | T027 证据契约仍红；读取多个 evidence；跨对象切换；损坏 evidence 返回 500。 | 只实现 `app/api/kpi_v7/evidence.py` 单 evidence 端点并委托 `evidence.py`、`query.py`。 | T027, T011B, T017 | API 集成 | B |
| T029 | `tests/test_kpi_v7_evidence_integration.py`、`tests/test_kpi_v7_api_evidence.py`；`"$PYTHON" build.py test` | 窗口越界；非目标对象进入图表；来源行号错误；冻结基线缺失；evidence 损坏影响 result snapshot；读取计数不可观测。 | 只补齐证据集成、三天窗口、对象边界、来源行号和损坏恢复测试，并做契约内窄修正。 | T028 | 集成 | B |
| T030A | `web/src/components/kpi-v7/KpiEvidenceDrawer.test.tsx`；`( cd web && npm test )` | 页面加载即请求 evidence；关闭后缓存错误对象；加载耗时缺失；失败状态空白。 | 只实现 `KpiEvidenceDrawer.tsx` 的按需打开、耗时、趋势、来源和不可用提示。 | T029, T018A1 | 前端组件 | C |
| T030B | `TaskKpiResultPage.tsx` 窄接线及结果页集成 Vitest；`( cd web && npm test )` | 进入页面即挂载 evidence；点击非目标行打开错误对象；结果排序被改变；抽屉关闭后状态污染。 | 只在表格“查看”动作与结果页做证据抽屉窄接线，不得重写结果视图或筛选组件；保持 T024 → T025 → T025B → T030B 串行。 | T024、T025、T025B、T030A、T029；串行 T024 → T025 → T025B → T030B | 前端集成 | C |
| T031 | `web/e2e/kpi-v7-evidence.spec.ts`；`"$PYTHON" build.py e2e` | 首屏预取 evidence；跨指标读取；损坏 evidence 提示不可见；单目标耗时或请求计数缺失。 | 只编写证据下钻 E2E，断言单目标、首屏计数、损坏提示并保留 trace、请求日志和截图。 | T029, T030A, T030B, T018B, T004A1 | E2E | C |
| T032 | `tests/contract/test_kpi_v7_config_api.py`；`"$PYTHON" build.py test` | `display_name` 缺失；confirmed 身份非三元组；未知测量单元可写；标签颜色非法；确认、忽略和冲突修复 DTO 漂移。 | 本任务只写失败契约并冻结期望；不实现生产端点，GREEN 由 T033 闭合。 | T017 | 契约 | A |
| T033 | `tests/contract/test_kpi_v7_config_api.py`；`"$PYTHON" build.py test` | T032 配置契约仍红；viewer 可写；confirmed 绑定被覆盖；部分写入；revision 未递增。 | 只实现 `app/api/kpi_v7/config.py` 的测量单元、对象、指标和绑定端点，复用服务事务与审计。 | T032, T017 | API 集成，权限 | A |
| T033A | `tests/test_kpi_v7_api_audits.py`；`"$PYTHON" build.py test` | audit 路由 owner 缺失；viewer 可写；敏感快照泄露；分页或筛选与 OpenAPI 不一致；审计可修改。 | 只实现 `GET /api/v7/kpi/audits` 的追加审计只读查询，复用 T006 权限与查询边界。 | T006, T017 | 契约，API 集成 | A |
| T034 | `web/src/pages/MeasurementUnitsPage.test.tsx`；`( cd web && npm test )` | 可创建第三类测量单元；viewer 可编辑；对象 lifecycle 派生错误；discovery 候选或冲突不可见。 | 只实现 `MeasurementUnitsPage.tsx` 固定单元、对象列表、启停和候选/冲突视图。 | T033, T018A1 | 前端页面 | C |
| T035 | `web/src/pages/MetricsLabelsPage.test.tsx` 及抽屉 Vitest；`( cd web && npm test )` | 修改主行为定义；猜测未知指标标签；编辑后当前任务重算；标签颜色展示错误。 | 只实现 `MetricsLabelsPage.tsx` 与私有编辑抽屉的主行为单选、附加标签多选、颜色和绑定确认。 | T033, T018A1 | 前端页面，交互 | C |
| T036 | `tests/test_kpi_v7_discovery_config.py`；`"$PYTHON" build.py test` | 候选覆盖 confirmed；未知指标未先建定义；未知测量单元被写入；范围外 CSV 被发现；正常、冲突和已确认保护场景缺失。 | 只补齐 discovery 正常、冲突和未知边界测试，并对 discovery 做契约内窄修正。 | T008B, T005B, T006 | 服务集成，fixture 映射 | A |
| T037 | `web/e2e/kpi-v7-config.spec.ts`；`"$PYTHON" build.py e2e` | 测量单元或指标标签入口不可达；viewer 可保存；当前任务被重算；候选确认误覆盖其他用户故事。 | 只编写 US3 页面、权限、编辑和候选确认 E2E，不承担完整八入口验收。 | T034, T035, T018B, T004A1 | E2E | C |
| T038 | `tests/contract/test_kpi_v7_baselines_api.py`；`"$PYTHON" build.py test` | DTO 映射错误；清空后 `after_value` 非 `null`；revision 乐观锁失效；错误码不一致。 | 本任务只写失败契约并冻结期望；不实现生产端点，GREEN 由 T039 闭合。 | T017 | 契约 | A |
| T039 | `tests/contract/test_kpi_v7_baselines_api.py`；`"$PYTHON" build.py test` | T038 基线契约仍红；新增或删除基线身份；修改唯一键；内存出现基线；清空未递增 revision；部分写入。 | 只实现 `app/api/kpi_v7/baselines.py` 的只读和值编辑端点，复用原子 revision、修订、编辑人和 `value_change` 审计。 | T038, T017 | API 集成，事务 | A |
| T040 | `web/src/pages/BaselineManagementPage.test.tsx`；`( cd web && npm test )` | 页面允许新增身份或编辑唯一键；内存出现基线；viewer 可编辑；清空后状态错误。 | 只实现 `BaselineManagementPage.tsx` 的筛选、值编辑和清空。 | T039, T018A1 | 前端页面 | C |
| T041 | `tests/test_kpi_v7_baselines_config.py`；`"$PYTHON" build.py test` | `no_baseline`、revision、最近编辑人或审计任一缺失；并发写产生部分提交；清空未同事务。 | 只补齐清空基线、revision 冲突、并发写和审计同事务测试，并做服务契约内窄修正。 | T006, T010, T039 | 服务集成，并发 | A |
| T042 | `tests/test_kpi_v7_config_snapshot_freeze.py`；`"$PYTHON" build.py test` | 修改基线改变已发布结果；当前任务被重算；任务 A/B 冻结值串扰；测试重复断言发布恢复或终态。 | 只实现 A/B 基线冻结隔离测试，不改 T011A 发布协议或 T014 终态语义，不依赖页面。 | T006, T010 | 集成，冻结 | A |
| T043 | `web/e2e/kpi-v7-baseline.spec.ts`；`"$PYTHON" build.py e2e` | 任务 A 发布后改值导致 A 变化；任务 B 未使用新值；清空后误判超基线；viewer 可编辑。 | 只编写任务 A 发布、编辑或清空基线、任务 B 发布的用户路径并保留 trace 与两任务快照。 | T039, T040, T042, T018B, T004A1 | E2E | C |
| T044 | `tests/contract/test_kpi_v7_tags_api.py`；`"$PYTHON" build.py test` | 接受非法颜色；允许删除使用中标签；主行为可新增、删除或改语义；增删改契约漂移。 | 本任务只写失败契约并冻结期望；不实现生产端点，GREEN 由 T045 闭合。 | T017 | 契约 | A |
| T045 | `tests/contract/test_kpi_v7_tags_api.py`；`"$PYTHON" build.py test` | T044 标签契约仍红；团队关注写入独立表；部分写入；viewer 可写；同键异指纹不冲突。 | 只实现 `app/api/kpi_v7/tags.py` 附加标签字典端点，复用 revision、审计和幂等。 | T044, T017 | API 集成，权限 | A |
| T046 | `web/src/pages/TagDictionaryPage.test.tsx`；`( cd web && npm test )` | 可编辑主行为；颜色块错误；使用中删除无提示；创建或编辑抽屉状态错误。 | 只实现 `TagDictionaryPage.tsx` 标签列表、创建/编辑抽屉、色块和使用中删除提示。 | T045, T018A1 | 前端页面，交互 | C |
| T047 | `tests/test_kpi_v7_tags_config.py`；`"$PYTHON" build.py test` | 团队关注写独立表；标签改名丢失身份；删除后孤儿分配；组合筛选错误；审计缺失。 | 只补齐标签分配、组合筛选、使用中约束和审计测试，并做服务契约内窄修正。 | T006, T045, T016 | 服务集成，查询 | A |
| T048 | `web/e2e/kpi-v7-tag-dictionary.spec.ts`；`"$PYTHON" build.py e2e` | 结果页不能按标签命中；删除使用中标签未阻断；主行为被修改；组合筛选计数错误。 | 只编写新增标签、分配指标、结果筛选和删除阻断 E2E，保留 trace 和筛选截图。 | T025B, T044, T045, T046, T047, T018B, T004A1 | E2E | C |
| T049A | `web/e2e/kpi-v7-route-retirement.spec.ts`；`"$PYTHON" build.py e2e`，补充旧 KPI 字符串与 package scripts 扫描 | 未按 `legacy-cleanup-allowlist.json` 逐文件删除；删除整个 `web/e2e/`；误删 T004A1、T015B、T052 新增资产；`e2e:v6` script 悬空或误删其他 scripts；旧前端 KPI 路径字符串非 0；旧 v6 seed 被调用；`InspectorsPage.tsx` 未迁移到 `/api/v2/rule-network-assignments`；越界修改 router、main、OpenAPI 或 `app/api/kpi_v6.py`。 | 只由 MAIN 使用精确旧文件 allowlist 移除旧 KPI 页面、旧前端调用和旧 v6 specs/seed/launcher，并迁移 `InspectorsPage.tsx` v6→v2；`web/package.json` 只移除 exact `e2e:v6` script，保留其他 scripts；后端 route、main、OpenAPI 和 `app/api/kpi_v6.py` 留给 T049B。 | T026、T031、T037、T043、T048、T018A2 | 静态扫描，E2E | MAIN |
| T049B | `tests/test_kpi_v7_route_retirement.py`；`"$PYTHON" build.py test` 与 `"$PYTHON" build.py contract` | operation 集合不是 33 paths 和 38 operations 的精确退役；旧 route 仍注册；`app/api/kpi_v6.py` 未退役；出现兼容层；误删 4 paths 和 4 operations 的 v2 迁移。 | 只在 `app/api/router.py`、`app/main.py`、`app/api/kpi_v6.py`、`docs/api/openapi.yaml` 和退役测试中精确退役 33 paths / 38 operations，保留 4 paths / 4 operations 的 v2 规则归属迁移；明确拥有 `app/api/kpi_v6.py`，不重做 T019A 迁移。 | T001、T017、T019A、T049A；串行 T001 → T019A → T049B | 路由，契约 | MAIN |
| T049C | `tests/test_kpi_v7_route_retirement.py`；`"$PYTHON" build.py gen-web-api` 与 `"$PYTHON" build.py test` | 退役 operation 仍出现在生成客户端；前端字符串仍引用旧 KPI operation；生成客户端存在 drift。 | 只重生成 v7 客户端并断言退役 operation 为 0、operation 集合一致和零 drift；旧 operation 清零由本任务负责，T018A2 不承担。 | T018A2、T049B；串行 T018A2 + T049B → T049C | 生成客户端，静态扫描 | MAIN |
| T050 | `web/e2e/kpi-v7-full-journey.spec.ts`；`"$PYTHON" build.py e2e` | 8 个页面入口任一不可达；错误版本请求；首屏预取 evidence；清理后 500；旧 KPI 请求计数不为 0。 | 只编写完整 8 个页面入口、结果、证据、配置、权限、清理和旧请求计数 E2E，串联 T004A2 与 T018B；旧 KPI 请求清零由本任务封闭。 | T049C、T004A2、T018B；串行 T049C → T050 | E2E 全旅程 | C；Writer C 只编写，MAIN 串行执行。 |
| T051 | `tests/performance/test_kpi_v7_backend_perf.py`；`PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend` | 未设置 `PATROLX_RUN_PERF=1` 仍运行；未持 T003A 运行锁；缺 1 次 warmup 或 5 个正式样本；计数缺失；范围外 CSV 非 0；单 CSV 完整解析超过 1 次；snapshot 超过 30 秒。 | 只实现后端独立性能门禁，最慢正式样本作为 P95 等价值，产出独立数据库、目录、trace/日志和机器可读耗时报告；入口统一持 T003A 锁。 | T003、T003A、T049B | 性能，后端 | B；Writer B 只编写，MAIN 串行执行。 |
| T052 | `web/e2e/kpi-v7-perf.spec.ts`、`web/playwright.perf.config.ts`；`PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web` | 未设置 `PATROLX_RUN_PERF=1` 仍运行；未持 T003A 运行锁；缺 1 次 warmup 或 5 个正式样本；首屏超过 2 秒；证据超过 3 秒；缺计数、trace 或与普通 E2E 混跑；修改公共 launcher、默认配置或 package scripts。 | 只实现独立前端性能配置、首屏读取边界、证据耗时、独立端口/数据库/浏览器上下文和 trace，并接入 T003A 锁；公共 launcher、默认 config 和 package scripts 保持 T004A1 独占。 | T003、T003A、T049C | 性能，前端 E2E | C；Writer C 只编写，MAIN 串行执行。 |
| T053 | `tests/test_kpi_v7_legacy_cleanup.py`；`"$PYTHON" build.py test` | 误删保留资产；二次 `create_all()` 重建旧表；既有迁移记录变化；新增旧表；manifest 不是固定 25 个唯一名称；把 48 个 `deletion_candidates` 当成删除批次；删除未按 allowlist；旧 KPI migration/seed 初始化入口残留；20 条主控确认缺失或未冻结；原包或 v7 配置资产变化；import smoke 失败。 | 只由 MAIN 在 `app/models/db.py`、`app/services/task_db.py`、旧 KPI services/seed/fixture/tests 和旧迁移初始化入口执行固定 25-name manifest（23 个当前旧表 + 2 个 tombstone：`task_kpi_points`、`task_kpi_points_v6`），仅新增 `044_drop_legacy_kpi_tables_v7` 迁移记录；先核验 20 条 `requires_main_confirmation` 均有 owner 且 `decision_status=planning_frozen`；精确保护 `app/services/kpi_v7/**`、`app/inspectors/kpi/measurement.py`、`app/services/retention.py`、`tests/test_retention.py`、`tests/fixtures/make_real_package.py`、`tests/test_kpi_v7_fixture.py`、`task_data_purge_jobs` 和 v7 配置/台账/设备/观测/规则归属资产；禁止动态匹配；完成后执行 `import app.services.tasks`、`import app.services.retention` smoke，并确认 `app.api.kpi_v6` 已删除或 router 不再引用；不修改 `app/api/router.py`、`app/main.py`、`app/api/kpi_v6.py` 或 OpenAPI。 | T005A、T049B、T050、T051、T052；串行 T005A → T053 | 破坏性数据库集成，资产审计 | MAIN |
| T054 | 合入门禁命令组：`"$PYTHON" build.py lock --check`（仅依赖安装锁）、`"$PYTHON" build.py run-lock --check`（仅 T003A 运行锁）、`"$PYTHON" build.py lint`、`"$PYTHON" build.py test`、`"$PYTHON" build.py contract`、`"$PYTHON" build.py gen-web-api`、`"$PYTHON" build.py verify`、`"$PYTHON" build.py verify-one --rule kpi.measurement_units`、`"$PYTHON" build.py web-build`、`"$PYTHON" build.py e2e`、`( cd web && npm test )` | 任一命令失败；混淆依赖安装锁与运行锁；普通 Python 测试绕过 `"$PYTHON" build.py test`；生成客户端 drift；普通测试混入 `tests/performance`；E2E、性能或 verify 并行；运行锁缺失或自锁；quickstart 不是 8 个页面入口 + 9 张 PNG；required 清单缺项。 | 本任务只串行执行并收集证据，不新增功能；`lock --check` 只检查依赖安装锁，`run-lock --check` 只检查 T003A 运行锁；所有重型命令获取 T003A 同一运行锁，顶层 `verify` 持锁、子命令继承令牌/FD；required 四文件为 `tdd-ledger.md`、`sc-coverage-matrix.md`、`fixture-provenance.json`、`legacy-cleanup-allowlist.json`。 | T053、T051（清扫后重跑）、T052（清扫后重跑） | 构建，全量门禁 | MAIN |
| T055 | 仓库外真实包 A/B 验收脚本；quickstart 第 8 至 9 节 | 未持 T003A 运行锁；真实包绝对路径、SHA-256、size、mtime_ns、省份、运营商、产品形态、版本、预期 KPI、失败项或空状态未冻结；当前没有已确认真实包却继续执行；原包任一属性变化；A/B 共用进程、数据库、目录或浏览器上下文；超过 30/2/3 秒；依赖旧 KPI 表；真实数据进入 Git 候选；required 四文件缺失；quickstart 不是 8 个页面入口 + 9 张 PNG。 | 只执行两轮完全隔离的真实包验收，运行前冻结绝对路径（仅运行现场使用）、SHA-256、size、mtime_ns、省份、运营商、产品形态、版本、预期 KPI、失败项和空状态；没有已确认真实包路径时阻塞，禁止合成包替代；记录任务、首屏、证据、读取边界、运行前后指纹和 required 四文件；只读使用真实包，不修改输入。 | T054 | 真实数据审计 | MAIN |
| T056 | `git status --short`、`git diff --cached --name-status`、`git diff --cached --name-only` 与 quickstart 第 11 节审计脚本 | 真实包、解压内容、日志、报告、数据库、截图或无关改动进入索引；required 四文件缺失；未逐项核对 9 张 PNG；验证树不一致。 | 只显式暂存本功能实现文件和 required 四文件；暂存前逐项列出 `assets/00-contact-sheet.png`、`assets/01-kpi-overview.png`、`assets/02-kpi-evidence.png`、`assets/03-measurement-units.png`、`assets/04-metrics-labels.png`、`assets/05-metric-label-edit.png`、`assets/06-baseline-manage.png`、`assets/07-baseline-edit.png`、`assets/08-tag-dictionary.png` 共 9 张 PNG，并复核 8 个页面入口 + 9 张 PNG 口径；按中文 Conventional Commits 拆分提交，不执行主控 fast-forward、推送或远端核验。 | T054、T055 | Git 审计 | MAIN |
