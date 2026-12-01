# 任务：KPI 基础指标管理与结果工作台重构

**输入**：来自 `/specs/044-kpi-base-management/` 的规格、计划、数据模型、契约与快速验收文档

**前置条件**：`spec.md`、`plan.md`、`research.md`、`data-model.md`、`contracts/kpi-v7-api.md`、`contracts/task-result-files.md`、`quickstart.md`

**测试策略**：本项目强制 TDD。每个功能任务必须先写并确认目标测试失败，再实现；同一行为只保留一个权威测试层。

**执行原则**：任务按依赖顺序执行；标记 `[P]` 只表示写集互斥且无未完成依赖。共享热点、破坏性删除、Git、E2E、性能测试和真实包验收只能由主控执行。带 A/B 后缀的任务是同一功能边界内的独立验收单元，不允许由两个代理同时修改同一共享热点。

**解释器口径**：所有规划、实现和门禁命令先设置 `PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"`，再执行 `"$PYTHON" build.py ...`；禁止使用裸 `python3`。`build.py lock --check` 只检查依赖安装锁，`build.py run-lock --check` 只检查 T003A 仓库外非阻塞运行锁。

---

## 阶段 1：设置（共享契约与可重复夹具）

**目的**：先冻结 API、DTO、结果文件和合成数据协议，阻塞后续所有业务实现。

- [x] T001 先更新 `docs/api/openapi.yaml` 并实现 `app/models/kpi_v7.py`、`tests/contract/test_kpi_v7_contract.py` 的 OpenAPI、DTO、错误码、导入、标签颜色、审计、幂等和结果端点契约；同时按 `contracts/task-result-files.md` §10.4 冻结 `KpiUnitBundleRef` 五字段、路径与预算校验，并新增 `tests/contract/pending_kpi_v7_runtime.json`，从冻结后的静态 OpenAPI 精确列出 T003B 可暂时豁免的 v7 operationId 与 component schema；清单必须无重复、无未知项、无通配符，并且只能由 T019C 清空。失败测试：v7 operation、nullable `color`、非空绑定指标、`409 kpi_result_not_ready`、`409 kpi_result_busy`、`KpiUnitBundleRef` 额外字段或错误路径、pending 清单重复/未知项/通配符时失败；证据：YAML 可解析、契约测试通过、在仓库外临时生成器输出中类型包含全部 v7 operation。T001 不生成或修改仓库内 `web/src/api/client.ts`；首次正式生成由 T018A1 负责。
- [x] T002 [P] 扩展 `tests/fixtures/make_real_package.py` 生成确定性 KPI v7 合成包，覆盖 CPU 超基线、成功率低于 100%、失败数大于 0、内存趋势、无基线、无有效点、未知指标、缺失文件和多个周期；失败测试：固定时间戳、固定 ID、重复生成非字节级一致或边界场景缺失时失败；证据：`tests/test_kpi_v7_fixture.py` 通过且产物为合成数据。
- [x] T003 [P] 在 `tests/performance/conftest.py` 和 `tests/performance/kpi_v7_probe.py` 建立范围外 CSV `open/stat/hash/read`、首屏证据读取和单 CSV 完整解析次数的可观测探针；失败测试：计数缺失时 fail-closed、范围外访问被漏计或探针使用真实数据时失败；证据：探针单测通过并输出机器可读计数。
- [x] T003A [P] 扩展 `build.py`、`tests/build/test_build_quality.py`，新增 `app/core/run_lock.py`、`tests/build/test_run_lock.py`：锁文件必须位于仓库外，采用非阻塞、fail-closed 的进程级独占锁，不复用依赖安装锁，第二实例立即非零失败。普通 E2E、性能、`verify`、`verify-one` 和真实包 A/B 都必须获取该锁；顶层 `verify` 持锁，子命令只继承并校验已获取的令牌/FD，禁止再次建锁形成自锁。普通 Python 测试唯一入口固定为 `"$PYTHON" build.py test`，默认显式排除 `tests/performance`，并支持 `"$PYTHON" build.py test -- tests/test_xxx.py` 定向运行；不得新增另一套普通测试入口。失败测试：锁文件落入仓库、阻塞等待、获取失败仍继续、第二实例未失败、子命令自锁、令牌/FD 未校验、复用依赖安装锁、重型入口绕过锁、默认混入性能目录或定向测试参数丢失时失败；证据：锁单测、build 质量测试、第二实例非零退出、默认/定向测试命令矩阵和继承令牌矩阵通过。T003A → T003B → T004A1。
- [x] T003B 修改 `app/contract/export.py`、`tests/test_contract.py`、`build.py`、`tests/build/test_build_quality.py`，把 OpenAPI 门禁扩展为完整深度比较：request/response schema、required、nullable、enum、错误响应、security、parameters、路径/operationId 和完整 `$ref` 闭包。T003B 只允许按 `tests/contract/pending_kpi_v7_runtime.json` 中 T001 冻结的精确 operationId/component schema 豁免当前尚未挂载的 v7 条目；清单外缺失、重复、未知、过期或未消费项必须失败，禁止前缀、通配或按版本整体豁免。失败测试：任一 schema 或引用差异、运行时缺少 operation、错误响应或安全声明不一致、pending 清单越权/未知/过期、运行锁令牌未被门禁子命令继承时失败；证据：静态与运行时 OpenAPI 深度 equality 测试通过。T003B 依赖 T001、T003A；必须按 T003A → T003B 串行执行，T019C 必须清空 pending 清单并恢复完整 equality。
- [x] T004 在 `tests/test_kpi_v7_fixture.py` 接入 T002 的合成包并校验 SC-012 场景集合、固定时间戳和幂等生成；失败测试：少任一业务边界、生成两次哈希不同或真实数据路径被引用时失败；证据：目标测试与合成包哈希清单。
- [x] T004A1 作为 MAIN 独占的公共 harness 冻结点，在 `web/e2e/start-backend.sh`、v7 专用默认 launcher、公共 Playwright 默认配置、fixture manifest schema、`web/package.json`、`web/package-lock.json` 和 `build.py` 中建立可重复的 v7 E2E 基础 harness；必须使用独立 database/port/uploads/output，禁止手写 `current.json`，禁止调用旧 v6 seed；manifest 不得预固定 result/evidence ID，必须从 `current.json`/manifest/API 派生；默认 v7 E2E 配置显式 `testMatch` 只运行 v7 specs，旧 v6 specs/seed 由 `web/playwright.v6-local.config.ts` 的旧 spec allowlist 承载并提供显式 legacy script；所有数据库、端口、uploads、output、trace、test-results 必须写入仓库外且 fail-closed 校验的 `$PATROLX_EVIDENCE_ROOT`，禁止 `.tmp`、仓库内目录或硬编码旧路径；Playwright 固定 `workers: 1`、`fullyParallel: false`、`reuseExistingServer: false`、`trace: "on"`，成功也保留 trace；`web/e2e/v7-harness.test.ts` 必须进入 Vitest include，并提供受 T003A 运行锁保护的 `npm e2e` 与 `"$PYTHON" build.py e2e` 显式集成；失败测试：隔离目录串扰、固定随机 ID、旧 seed 被调用、测试配置并行、成功不保留 trace、evidence root 位于仓库内、testMatch/allowlist 未生效、运行锁缺失或被 package script 绕过时失败；证据：独立端口/数据库启动、配置校验、launcher 单测和运行锁继承测试通过。T004A1 依赖 T001、T002、T003A、T003B；T003A → T003B → T004A1 为硬串行链。
- [x] T004A2 [P] 在 `web/e2e/` 使用 T004A1、执行链路、v7 API 和前端页面壳完成真实上传 smoke；从 `current.json`/manifest 读取实际 result/evidence ID，验证 manifest 至少记录任务 A/B、result/evidence ID、损坏 evidence、预期计数、baseline revision、配置实体 ID 和 cleaned task；失败测试：真实上传路径不可达、manifest 缺字段、ID 与发布结果不一致或 smoke 成功但未保留 trace 时失败；证据：独立端口/数据库真实上传、manifest 校验和 smoke E2E 通过。T004A2 依赖 T004A1、T014、T019C、T018B；所有运行证据只能写入仓库外的 `$PATROLX_EVIDENCE_ROOT`。

**检查点 1**：OpenAPI/DTO/夹具/探针/v7 harness 冻结；后续代理只能读取这些协议。

---

## 阶段 2：基础层（阻塞所有用户故事）

**目的**：建立 v7 配置资产、执行链、结果发布、API 与前端运行时公共基础。

- [x] T005A 在 `app/models/db.py`、`app/services/task_db.py`、`tests/test_kpi_v7_schema_bootstrap.py` 显式实现并验证 DDL、ORM、bootstrap、DAO 的完整边界：11 张 v7 表（9 张配置表 + `kpi_v7_idempotency_records` + `kpi_v7_task_publication_states`）及 ORM/DAO、`task_data_purge_jobs` completed-fence DAO、固定测量单元幂等初始化、revision/唯一键/外键和保留资产；幂等表至少包含 `actor`、`idempotency_operation`、`idempotency_key`、`request_fingerprint`、`response_status`、`response_snapshot`、`created_at`、`expires_at`，唯一键为 `(actor, idempotency_operation, idempotency_key)`；发布 CAS 的完整匹配键固定为 `task_id + publish_epoch + transaction_id + current_generation_id`，旧 epoch 延迟写入必须返回 no-op 且不得覆盖新 generation，fence 必须以 `task_data_purge_jobs` 的 completed 状态持久化。失败测试：`metric_definition_id` 为空、confirmed 身份非三元组、固定单元重复、幂等唯一键缺失、publication state DDL/ORM/bootstrap/DAO 任一缺失、completed-fence DAO 缺失、CAS 少任一字段、旧 epoch 延迟写入覆盖新状态、外键/唯一键错误或台账/设备/观测/规则归属资产被修改时失败；证据：schema/bootstrap/DAO/CAS/fence 测试通过且保留资产主键与摘要不变。T005A 依赖 T001。
- [x] T005B 在 `app/services/kpi_v7/repository.py`、`tests/test_kpi_v7_repository.py` 实现仓储边界、revision 读取和配置实体查询；失败测试：跨事务读取 mutable 配置、草稿/确认状态混淆或仓储返回不完整对象时失败；证据：仓储测试通过。T005B 依赖 T005A。
- [x] T006 在 `app/services/kpi_v7/config.py`、`app/services/kpi_v7/imports.py`、`tests/test_kpi_v7_config_core.py` 实现配置写服务、预置 CSV 导入、标签颜色校验、成功写审计和持久化幂等作用域 `(actor, idempotency_operation, idempotency_key)`；同键同指纹必须复用 `response_status/response_snapshot`，同键异指纹返回稳定冲突，失败请求不得占用 key，记录 30 天后过期且并发写入只能成功一次；失败测试：部分事务提交、viewer 写审计、失败请求消费幂等、同键异指纹未冲突、并发双写或过期语义错误时失败；证据：事务/导入/幂等/并发测试通过。T006 依赖 T005B。
- [x] T006B [P] 在 `app/api/kpi_v7/imports.py`、`tests/test_kpi_v7_api_imports.py` 实现 `POST /api/v7/kpi/imports`，只调用 T006 的导入服务并完整投影 `201 KpiImportResultV7`、`400/409/413/422` 错误和幂等 Header；失败测试：路由 owner 缺失、失败请求消费 key、viewer 可写、响应 shape 漂移或导入重复执行时失败；证据：导入 API 契约、权限、幂等和事务测试通过。T006B 依赖 T006、T017、T001。
- [x] T007 在 `app/services/scanning/catalog.py` 和 `tests/test_scanning_catalog.py` 实现两阶段 Catalog：build 只读 manifest 建立路径索引，最终 `resolve_verified()` 才做安全校验、`stat`、SHA-256；失败测试：build 全量 hash/stat、范围外文件进入 resolve、路径穿越未拦截时失败；证据：调用计数断言通过且普通扫描回归通过。T007 依赖 T001。
- [x] T008A 在 `app/services/kpi_v7/selector.py`、`tests/test_kpi_v7_selector.py` 实现冻结配置驱动的目标 CSV 路径选择、分卷 0、周期 `15m → 30m → 60m → 5m` 和 `skip + skip_reason`；selector 不解析 CSV、不拥有 3 天窗口；失败测试：读取范围外 CSV、查询 mutable DB、扫描 1440m/非 0 分卷或试图解析文件时失败；证据：selector 测试通过。T008A 依赖 T007 与 T010。
- [x] T008B 在 `app/services/kpi_v7/discovery.py`、`tests/test_kpi_v7_discovery.py` 实现限域 discovery 和未知对象/指标候选登记；新的 CPU 指标身份必须由 discovery 创建为 `no_baseline`，且候选不得覆盖 confirmed 绑定；失败测试：未知测量单元写入配置、候选覆盖 confirmed 绑定、为发现扫描范围外 CSV 或新 CPU 身份未标为 `no_baseline` 时失败；证据：discovery 测试通过。T008B 依赖 T005B、T006、T008A、T009。
- [x] T009 在 `app/services/kpi_v7/parser.py`、`app/services/kpi_v7/evaluator.py`、`tests/test_kpi_v7_parser.py`、`tests/test_kpi_v7_evaluator.py` 实现单次完整解析与 CPU/成功率/失败数/内存/仅展示判定；parser 在完整解析后按最新有效 `StarTime` 的 `Asia/Shanghai` 自然日及前两日确定窗口，并向 T008B/T013 提供冻结的解析与判定接口；失败测试：无效 Reliability、非空 Cause、非法时间、窗口锚点错误、CPU 等于基线、成功率 100%、失败数 0、内存进入需处理时失败；证据：五类判定与六类反例测试通过，`rule_version=7.0.0`。T009 不拥有 `app/inspectors/kpi/measurement.py`。T009 依赖 T001。
- [x] T010 在 `app/services/kpi_v7/config_snapshot.py` 和 `tests/test_kpi_v7_config_snapshot_core.py` 实现任务启动前配置冻结，包含固定单元、已确认绑定、标签颜色、基线值和 revision；完整快照依赖 T006，任何 mutable 配置读取或任务期间配置变化都必须失败；失败测试：模块读取 mutable 配置、内存基线、未冻结标签颜色或任务期间配置变化影响快照时失败；证据：快照 schema/hash 与冻结测试通过。T010 依赖 T005B 与 T006。
- [x] T011A 在 `app/services/kpi_v7/result_lock.py`、`app/services/kpi_v7/snapshot.py`、`tests/test_kpi_v7_snapshot.py` 实现任务级共享读/独占写锁、root index + result row/index shard、staging → 校验 → generation rename/fsync → `publish-intent.json` → `current.json` 原子切换/fsync → `publish-commit.json` 和 GC/purge 恢复闸门；同时冻结任务级 v7 publication metadata（snapshot schema version、publish state、last publish-commit marker），并通过 T005A DAO 以 `task_id + publish_epoch + transaction_id + current_generation_id` 执行发布 CAS，旧 epoch 延迟写入必须 no-op。失败测试：publish-intent/commit 半写、失败覆盖旧 current、混合 generation、shard 越界、发布元数据不一致或 CAS 少字段/旧 epoch 覆盖新 generation 时失败；证据：原子发布、恢复矩阵、publication metadata 和 CAS 测试通过。T011A 依赖 T010。
- [x] T011B 在 `app/services/kpi_v7/evidence.py`、`tests/test_kpi_v7_evidence_store.py` 实现单证据存储和读取边界；失败测试：首屏预生成 evidence、读取多个 evidence、损坏 evidence 拖垮结果快照时失败；证据：单证据读取预算和损坏恢复测试通过。T011B 依赖 T011A。
- [x] T012A 在 `app/services/executor.py`、`app/services/unit_runtime.py`、`tests/test_executor_kpi_v7.py`、`tests/test_unit_runtime.py` 接入 selector 与 T001 冻结的 `KpiUnitBundleRef`，父进程重开/校验 bundle，补充 `KpiUnitBundleRef` 的 worker→父进程通道；失败测试：完整 CSV/evidence 进入 spawn 返回值、范围外 CSV 进入 `open/stat/hash/read` 或 bundle 越界未被拦截时失败；证据：executor/unit_runtime 通道测试通过。T012A 依赖 T007、T008A、T008B、T009、T010、T011A、T011B。
- [x] T012B 在 `app/services/executor.py`、`app/services/unit_runtime.py`、`tests/test_executor_kpi_v7.py` 禁用 KPI 通用 prepare 缓存并统一 `verify-one --rule kpi.measurement_units` 路径；失败测试：KPI 探测 prepare marker、依据 owner Python SHA 命中缓存或在线/CLI 路径不一致时失败；证据：缓存禁用和 verify-one 同路径测试通过。T012B 依赖 T012A。
- [x] T013 在 `app/inspectors/kpi/measurement.py` 和 `tests/test_kpi_measurement_inspector.py` 完成 T009 规则结果到 T011A/T011B snapshot/evidence 的接线，单文件异常只产生 skip/error 且任务继续；失败测试：单 CSV 失败中断任务、无匹配静默 pass、遗留派生指标时失败；证据：巡检器集成与错误隔离测试通过。T013 是 `measurement.py` 唯一 owner，依赖 T009、T012B、T011A/B；执行链固定为 T012A → T012B → T013 → T014，`rule_version=7.0.0`。
- [x] T014 在 `app/services/tasks.py`、`app/cli.py`、`tests/test_task_terminal_publication.py` 清理 `app/services/tasks.py` 中旧 v6 KPI terminal publication wiring，实现在线/CLI 统一终态发布门禁：只有 v7 snapshot 发布成功且 `publish-commit` 持久化后才 completed，并写入任务级 v7 snapshot schema version、publish state、last publish-commit marker，保持任务锁 → DB 状态事务的锁顺序；失败测试：发布失败仍完成、首次失败未返回 `409 kpi_result_not_ready`、旧 current 被覆盖、旧 v6 terminal publication 仍被导入/调用、在线与 CLI 终态不一致、publication metadata 缺失或锁顺序反向时失败；证据：在线与 CLI 终态一致性测试、旧 wiring 不依赖 T053 将删除 service 的导入/运行测试通过。T014 依赖 T013、T011A/B。
- [x] T015A 在 `app/services/retention.py`、`tests/test_retention.py` 清理对旧 `TaskKpi*` model/service 的依赖，实现任务独占锁内 purge，删除根严格且只能是 `output/<task_id>/kpi/`；必须保留 `output/<task_id>/` 父目录、`uploads/<task_id>/`、`.kpi-result.lock`、报告、任务元数据、`task_data_purge_jobs` 以及 v7 配置/台账/设备/观测/规则归属资产。completed fence 必须持久化在 `task_data_purge_jobs`，覆盖未开始、半清理、重启恢复和重复清理；任务重跑时必须明确覆盖或清除旧 completed fence，只有当前 completed fence 成立且 KPI 目录缺失时才可映射 `410 scene_cleaned`，未 completed 不得返回 410。清理前后核对原包 SHA-256、size、`mtime_ns`；失败测试：旧 TaskKpi* import 残留、删除父 output、uploads、锁文件、报告、任务元数据或任一 v7 保留资产、修改原包属性、无 completed fence 返回 cleaned、旧 completed fence 在重跑后误判、半清理误判、重启后重复清理错误或留下孤儿引用时失败；证据：旧依赖扫描、锁、completed fence、半清理恢复、重复清理和保留资产集成测试通过。T015A 依赖 T011A/B、T014；执行顺序固定为 T014 → T015A。
- [x] T015B 原地改写/替换现有 retention 资产（不是新增第二套）：`web/e2e/seed_retention.py`、`web/e2e/retention.spec.ts`、`web/playwright.retention.config.ts`；保留独立 retention config，剥离旧 KPI seed 依赖并建立 v7 measurement-history 覆盖；共享 Playwright 默认配置、默认 launcher、`web/e2e/start-backend.sh` 和 `web/package*.json` 公共 scripts 全部由 T004A1 冻结并独占，本任务不得修改。T049A 禁止删除这三个 retention 资产。失败测试：清理后返回 500、未 completed fence 返回 410、completed 且 KPI 目录缺失未返回 410、原包属性变化、E2E 与普通测试混跑、重复清理失败、改公共 launcher/config/package scripts 或未获取 T003A 运行锁时失败；证据：隔离目录 E2E、原包指纹、fence 状态矩阵和重复清理通过。T015B 依赖 T015A、T004A1；执行顺序固定为 T014 → T015A → T015B。
- [x] T016 在 `app/services/kpi_v7/query.py`、`tests/test_kpi_v7_query.py` 实现 summary/metrics/evidence 只读装配、root/scalar/index shard 定位和稳定 cleaned/not-ready/busy/evidence-unavailable 状态；`410 scene_cleaned` 只有在 `task_data_purge_jobs` 已完成 fence 且 KPI 目录缺失时返回；错误优先级固定为 task not found → scene cleaned → busy → requires rebuild → not ready → publish uncertain；失败测试：summary 读取 root、metrics 读取 manifest、metrics 超过 8 个 shard、首屏预生成 evidence、半清理返回 410、错误优先级错误或清理后返回 500 时失败；证据：文件读取预算、状态映射和清理矩阵测试通过。T016 依赖 T011A/B。
- [x] T017 在 `app/api/kpi_v7/__init__.py`、`app/api/kpi_v7/dependencies.py`、`tests/test_kpi_v7_api_shell.py` 只建立 v7 路由包、共享依赖、admin/viewer 权限和统一错误结构；不得注册 results/evidence/config/imports/audits/baselines/tags 领域端点；失败测试：viewer 可写、错误结构漂移、路由包导入即注册领域端点时失败；证据：API shell 测试通过。T017 依赖 T016，不修改 `app/api/router.py` 或 `app/main.py`。
- [x] T018A1 [P] 在 `web/src/api/client.ts`、`web/src/api/http.ts`、`web/package.json`、`web/package-lock.json` 及 API runtime 测试中只接入 `openapi-fetch` 生成式 v7 runtime；不得删除旧 KPI wrapper，单源生成文件只能是 `web/src/api/client.ts`，不得规划或生成第二份 `generated.ts`；失败测试：页面手写 v7 路径、生成文件漂移、出现双源客户端或运行时遗漏 operation 时失败；证据：客户端生成、web build 和 runtime 测试通过。T018A1 依赖 T001；可在 T019C 前完成并供页面实现消费。
- [x] T018A2 在 `web/src/api/client.ts`、runtime 测试和生成校验中，于 T019C 后重新生成客户端，只验证 v7 operation equality 和生成文件零 drift；不得要求旧 operation 已在 T018A2 清零，旧 operation 清零分别归 T049C 的生成客户端门禁和 T050 的全旅程网络请求门禁。失败测试：运行时 v7 operation 与静态 OpenAPI 不一致或生成命令产生 drift；证据：生成输出、v7 operation 清单和 runtime contract 测试通过。T018A2 依赖 T018A1、T019C。T018A2 通过后，`InspectorsPage.tsx` 的 v6→v2 规则归属迁移由 MAIN 负责并纳入 T049A；不得写成 v7 operation 或由页面手写路径。
- [x] T018B 在 `web/src/App.tsx`、`web/src/layouts/MainLayout.tsx`、`web/src/pages/TaskDetailPage.tsx` 及路由组件测试中接入基础指标菜单、四个配置路由和任务详情唯一 KPI 入口；失败测试：菜单旧入口残留、`/dicts` 与 `/tag-dictionary` 混淆、任务详情出现多个 KPI 入口时失败；证据：路由组件测试和 web build 通过。T018B 依赖 T024、T025、T025B、T030B、T034、T035、T040、T046，并必须在这些页面与结果页窄接线完成后执行。
- [x] T019A 在 `app/services/rule_network_assignments.py`、`app/api/rule_network_assignments_v2.py`、`docs/api/openapi.yaml`、`tests/test_rule_network_assignments_v2.py` 将四个普通规则归属 operation 迁移到 `/api/v2/rule-network-assignments`，保留四张资产表；失败测试：资产丢失、迁移 operation 计数不为 4/4、v7 DTO 污染规则归属时失败；证据：operation 级迁移清单与 API 测试通过。T019A 依赖 T001。
- [x] T019B 在 `app/api/router.py`、`app/main.py`、`tests/test_kpi_v7_route_mount.py` 完成 T017 包壳和 T019A v2 迁移路由的运行时挂载；失败测试：旧 v7 path 未注册、v2 迁移路由不可达或路由包重复注册时失败；证据：路由快照测试通过。T019B 依赖 T017 与 T019A，不删除旧 KPI routes，也不在领域 API 未完成时断言完整运行时 OpenAPI equality。
- [x] T019C 在 `app/api/router.py`、`app/main.py`、`tests/test_kpi_v7_route_mount.py` 聚合 imports/results/evidence/config/audits/baselines/tags 全部领域路由，并使用 T003B 深度门禁验证运行时 operation 集合和静态 OpenAPI 完全一致；失败测试：任一领域路由未挂载、重复挂载、operation 缺失或 schema 深度不一致时失败；证据：运行时 OpenAPI 深度 equality 与 operation manifest 通过。T019C 依赖 T006B、T022、T028、T033、T033A、T039、T045、T019B、T003B。
- [x] T020 [P] 更新 `docs/architecture.md`、`docs/data-model.md`、`docs/design/mechanisms.md`、`docs/design/DESIGN.md` 的 v7 数据流、文件快照和旧结构退役说明；失败测试：文档仍描述任务级 KPI 入库、7 日趋势、v6 快照、旧 v6 主入口或非 Pod/Container 范围时失败；证据：链接检查与关键口径扫描通过。T020 依赖 T001，之后可与其他实现任务并行但必须最终复核。

**检查点 2**：基础层完成；用户故事只能消费冻结的配置、selector、snapshot、API 和前端客户端边界。

---

## 阶段 3：用户故事 1 - 在结果页快速判断哪些指标需要处理（优先级：P1）🎯 MVP

**目标**：任务详情打开 v7 结果页，默认显示需处理，支持团队关注、全部指标和稳定空状态。

**独立测试**：使用 KPI v7 合成任务确认三视图、需处理排序、关注原因、无基线/无有效点状态，且切换视图不读取 evidence、CSV 或原始点。

### 测试与实现

- [x] T021 [P] [US1] 在 `tests/contract/test_kpi_v7_results_api.py` 为 summary 和 metrics 端点编写契约测试；失败测试：读取字段、root/shard 分页、稳定排序、`409 kpi_result_busy`、`410 scene_cleaned`、`409 kpi_result_not_ready` 或空结果状态与 OpenAPI 不一致时失败；证据：契约测试与 coverage 映射。T021 依赖 T017；完成后方可进入 T022。
- [x] T022 [US1] 在 `app/api/kpi_v7/results.py` 实现 summary 和 metrics 端点并只调用 `app/services/kpi_v7/query.py` 冻结接口；失败测试：越权、首屏读取 evidence/manifest/CSV、返回新旧混合结果时失败；证据：API 集成与读取预算测试通过。T022 依赖 T021、T017；执行顺序固定为 T021 → T022。
- [x] T023 [US1] 在 `tests/test_kpi_v7_api_results.py` 验证 summary 只读 `current.json + summary.json`、metrics 只读 `current.json + result.json` 根索引和页读取预算内 shard，并断言范围外读取为 0；失败测试：读取 config-snapshot/evidence/CSV/原始点、超过 8 个 shard 或切换视图发起证据请求时失败；证据：调用计数断言通过。T023 依赖 T022；T022 → T023 → T024。
- [x] T024 [US1] 在 `web/src/pages/TaskKpiResultPage.tsx`、`web/src/pages/TaskKpiResultPage.test.tsx` 实现结果页容器、三视图默认排序、团队关注筛选、任务已清理和无 v7 snapshot 重建提示；失败测试：默认视图错误、空状态被当成功、切换视图加载证据时失败；证据：页面 Vitest 通过。T024 依赖 T018A1、T023；TaskKpiResultPage.tsx 串行链固定为 T024 → T025 → T025B → T030B。
- [x] T025 [US1] 在 `web/src/components/kpi-v7/KpiResultViews.tsx`、`web/src/components/kpi-v7/KpiMetricResultsTable.tsx` 及对应 Vitest 实现结果分组、趋势摘要、关注原因、基线差异和固定排序 `当前判定 → 昨日趋势 → 重要级别 → 稳定标识`；失败测试：仅展示指标进入需处理、内存生成失败结论、缺失基线被误报或使用风险排序时失败；证据：组件测试覆盖五类主行为。T025 依赖 T024；TaskKpiResultPage.tsx 串行链固定为 T024 → T025 → T025B → T030B。
- [x] T025B [US1] 在 `web/src/components/kpi-v7/KpiResultFilters.tsx`、对应 Vitest 及结果页窄接线中实现主行为、附加标签、测量单元和关键字组合筛选；失败测试：团队关注被写成独立关系、主行为和附加标签筛选混淆、组合筛选改变全局计数时失败；证据：筛选组件和结果页集成测试通过。T025B 依赖 T025；TaskKpiResultPage.tsx 串行链固定为 T024 → T025 → T025B → T030B。
- [x] T026 [P] [US1] 在 `web/e2e/kpi-v7-workbench.spec.ts` 编写结果页完整入口 E2E，从任务详情进入并切换需处理/团队关注/全部指标；失败测试：入口不可达、视图计数错误、首屏出现证据请求时失败；证据：Playwright 功能用例通过并附截图/trace。T026 依赖 T024、T025、T025B、T018B 和 T004A1。

**检查点 3**：US1 可独立演示和验收。

---

## 阶段 4：用户故事 2 - 按需下钻定位异常证据（优先级：P1）

**目标**：只有打开单条证据时才读取目标指标最近 3 天文件，证据失败不拖垮结果页。

**独立测试**：结果页首屏无 evidence 请求；打开单条后只读取一个目标 evidence，删除或损坏该文件返回稳定不可用状态。

### 测试与实现

- [x] T027 [P] [US2] 在 `tests/contract/test_kpi_v7_evidence_api.py` 为 evidence 端点、证据不可用、任务已清理和对象边界编写契约测试；失败测试：DTO 缺对象/周期/来源/基线、跨对象切换被允许或错误码漂移时失败；证据：evidence contract 测试通过。T027 依赖 T017；完成后方可进入 T028。
- [x] T028 [US2] 在 `app/api/kpi_v7/evidence.py` 实现单 evidence 端点并调用 `app/services/kpi_v7/evidence.py`、`query.py` 的冻结接口；失败测试：读取多个 evidence、允许跨对象、损坏证据返回 500 时失败；证据：单文件读取预算与错误恢复测试通过。T028 依赖 T027、T011B、T017；执行顺序固定为 T027 → T028。
- [x] T029 [US2] 在 `tests/test_kpi_v7_evidence_integration.py`、`tests/test_kpi_v7_api_evidence.py` 覆盖 3 天窗口、有效点计数、异常对象、来源行号、冻结基线和 evidence 损坏；失败测试：窗口越界、非目标对象进入图表、证据失败影响 result snapshot 时失败；证据：证据契约与读取计数断言通过。T029 依赖 T028；T028 → T029 → T031。
- [x] T030A [US2] 在 `web/src/components/kpi-v7/KpiEvidenceDrawer.tsx`、`web/src/components/kpi-v7/KpiEvidenceDrawer.test.tsx` 实现按需打开、加载耗时、趋势图、来源信息和不可用提示；失败测试：页面加载即请求 evidence、关闭后缓存错误对象、失败状态空白时失败；证据：组件测试通过。
- [x] T030B [US2] 在结果页表格“查看”动作和 `TaskKpiResultPage.tsx` 的窄接线中接入 `KpiEvidenceDrawer`；失败测试：进入页面即挂载 evidence、点击非目标行打开错误对象或结果排序被改变时失败；证据：结果页到抽屉的集成测试通过。T030B 依赖 T024、T025、T025B、T030A，并与结果页 owner 串行，不得重写结果视图组件；TaskKpiResultPage.tsx 串行链固定为 T024 → T025 → T025B → T030B。
- [x] T031 [P] [US2] 在 `web/e2e/kpi-v7-evidence.spec.ts` 编写证据下钻 E2E，验证首屏请求计数、单目标加载和损坏文件提示；失败测试：首屏预取、跨指标读取或错误状态不可见时失败；证据：Playwright trace、请求日志和截图。T031 依赖 T029、T030A、T030B、T018B、T004A1；必须显式依赖 T029 与 T004A1。

**检查点 4**：US2 可独立演示，US1 首屏性能不回归。

---

## 阶段 5：用户故事 3 - 用测量单元和标签维护 KPI 配置（优先级：P1）

**目标**：测量单元、指标与标签页可读取和维护固定 Pod/Container 配置，并展示 discovery 候选/冲突。

**独立测试**：在同一基础指标入口查看/编辑测量单元启停、指标主行为和附加标签，确认未知绑定不覆盖已确认记录。

### 测试与实现

- [x] T032 [P] [US3] 在 `tests/contract/test_kpi_v7_config_api.py` 为测量单元、对象、指标定义、绑定、确认/忽略/冲突修复和 discovery DTO 编写契约测试；失败测试：`display_name` 缺失、confirmed 身份非三元组、未知测量单元可写或标签颜色非法时失败；证据：配置 API contract 测试通过。T032 依赖 T017；完成后方可进入 T033。
- [x] T033 [US3] 在 `app/api/kpi_v7/config.py` 实现测量单元、对象、指标和绑定端点，复用 `config.py`/`repository.py` 的事务与审计接口；失败测试：viewer 可写、已确认绑定被覆盖、部分写入或 revision 未递增时失败；证据：API 集成、权限和事务测试通过。T033 依赖 T032、T017。
- [x] T033A [US3] 在 `app/api/kpi_v7/audits.py`、`tests/test_kpi_v7_api_audits.py` 实现 `GET /api/v7/kpi/audits`，只返回追加审计并复用 T006 的查询与权限边界；失败测试：audit 路由 owner 缺失、viewer 可写、敏感快照泄露或分页/筛选与 OpenAPI 不一致时失败；证据：audit API 契约、权限和只读测试通过。T033A 依赖 T006、T017。
- [x] T034 [US3] 在 `web/src/pages/MeasurementUnitsPage.tsx`、`web/src/pages/MeasurementUnitsPage.test.tsx` 实现固定测量单元、对象列表、启停和 discovery 候选/冲突视图；失败测试：创建第三类测量单元、viewer 可编辑、对象状态派生错误时失败；证据：页面 Vitest 通过。T034 依赖 T033、T018A1。
- [x] T035 [US3] 在 `web/src/pages/MetricsLabelsPage.tsx`、`web/src/pages/MetricsLabelsPage.test.tsx` 及私有编辑抽屉实现指标主行为单选、附加标签多选、标签颜色展示和绑定确认；失败测试：修改主行为定义、猜测未知指标标签、编辑后当前任务重算时失败；证据：页面与交互测试通过。T035 依赖 T033、T018A1。
- [x] T036 [P] [US3] 在 `tests/test_kpi_v7_discovery_config.py` 补充 discovery 正常、冲突、未知指标、未知测量单元和已确认绑定保护场景；失败测试：候选覆盖 confirmed、未知指标未先建定义、范围外 CSV 被发现时失败；证据：服务测试和 fixture 场景映射通过。T036 依赖 T008B、T005B、T006。
- [x] T037 [P] [US3] 在 `web/e2e/kpi-v7-config.spec.ts` 只覆盖 US3 测量单元、指标标签、viewer/admin 权限、指标标签编辑和候选确认页面路径；失败测试：入口不可达、只读用户可保存、当前任务被重算或误覆盖其他用户故事时失败；证据：Playwright trace 与断言截图。T037 依赖 T034、T035、T018B 和 T004A1；完整八入口由 T050 覆盖。

**检查点 5**：US3 可独立维护配置，执行链只消费已确认绑定。

---

## 阶段 6：用户故事 4 - 维护并冻结版本基线（优先级：P2）

**目标**：基线页只能编辑既有基线值；清空基线原子进入 no_baseline；任务冻结后配置变化不影响已发布结果。

**独立测试**：创建任务 A、修改/清空基线、创建任务 B，确认 A 冻结值不变而 B 使用新值或暂无基线。

### 测试与实现

- [x] T038 [P] [US4] 在 `tests/contract/test_kpi_v7_baselines_api.py` 为基线列表、值编辑、清空和 revision 冲突编写契约测试；失败测试：DTO 映射、`after_value=null`、乐观锁或错误码不一致时失败；证据：基线 contract 测试通过。T038 依赖 T017；完成后方可进入 T039。
- [x] T039 [US4] 在 `app/api/kpi_v7/baselines.py` 实现基线只读和值编辑端点，复用 `config.py` 原子 revision、修订、编辑人和 `value_change` 审计；失败测试：创建/删除基线身份、内存基线、清空未递增 revision 或部分写入时失败；证据：API 集成与事务测试通过。T039 依赖 T038、T017。
- [x] T040 [US4] 在 `web/src/pages/BaselineManagementPage.tsx`、`web/src/pages/BaselineManagementPage.test.tsx` 实现按版本/测量单元/对象/指标查看、编辑和清空基线值；失败测试：新增身份、编辑唯一键、内存出现基线、viewer 可编辑时失败；证据：页面 Vitest 通过。T040 依赖 T039、T018A1。
- [x] T041 [P] [US4] 在 `tests/test_kpi_v7_baselines_config.py` 覆盖清空基线、revision 冲突、并发写和审计同事务；失败测试：`no_baseline`、revision、最近编辑人或审计任一缺失时失败；证据：服务层并发/事务测试通过。T041 依赖 T006、T010、T039。
- [x] T042 [P] [US4] 在 `tests/test_kpi_v7_config_snapshot_freeze.py` 覆盖任务 A/B 基线冻结隔离和配置变化不影响已发布快照；发布恢复与在线/CLI 终态分别由 T011A、T014 唯一负责，T042 不重复实现或断言；失败测试：修改基线改变已发布结果、当前任务被重算或依赖页面时失败；证据：A/B 冻结测试通过。T042 依赖 T006、T010，不依赖 T040。
- [x] T043 [P] [US4] 在 `web/e2e/kpi-v7-baseline.spec.ts` 完成任务 A 发布、编辑/清空基线、任务 B 发布的用户路径；失败测试：A 结果变化、B 未使用新值或清空后误判为超基线时失败；证据：Playwright trace 与两任务结果快照。T043 依赖 T039、T040、T042、T018B 和 T004A1。

**检查点 6**：US4 可独立验收，历史任务结果保持可解释。

---

## 阶段 7：用户故事 5 - 用标签字典组织团队协作（优先级：P3）

**目标**：维护附加标签名称、说明和颜色；使用中标签不可删除；团队关注只由普通标签推导。

**独立测试**：新增标签并分配给两个指标，结果页按标签筛选；已使用标签删除被阻止；主行为定义不可编辑。

### 测试与实现

- [x] T044 [P] [US5] 在 `tests/contract/test_kpi_v7_tags_api.py` 为标签字典增删改、颜色校验、使用中删除冲突和主行为只读编写契约测试；失败测试：非法颜色、删除使用中标签、主行为被新增/删除/改语义时失败；证据：标签 contract 测试通过。T044 依赖 T017；完成后方可进入 T045。
- [x] T045 [US5] 在 `app/api/kpi_v7/tags.py` 实现附加标签字典端点并复用 `config.py` 的 revision、审计和幂等；失败测试：团队关注关系写表、部分写入、viewer 可写或同键异指纹未冲突时失败；证据：API 与权限测试通过。T045 依赖 T044、T017。
- [x] T046 [US5] 在 `web/src/pages/TagDictionaryPage.tsx`、`web/src/pages/TagDictionaryPage.test.tsx` 实现标签列表、创建/编辑抽屉、色块和使用中删除提示；失败测试：可编辑主行为、颜色展示错误、删除使用中标签无提示时失败；证据：页面 Vitest 通过。T046 依赖 T045、T018A1。
- [x] T047 [P] [US5] 在 `tests/test_kpi_v7_tags_config.py` 覆盖标签分配、组合筛选、使用中约束和审计；失败测试：团队关注写入独立表、标签改名丢失身份、删除后孤儿分配时失败；证据：标签服务与查询测试通过。T047 依赖 T006、T045、T016。
- [x] T048 [P] [US5] 在 `web/e2e/kpi-v7-tag-dictionary.spec.ts` 覆盖新增标签、分配指标、结果筛选和删除阻断；失败测试：结果页不能按标签命中、删除未阻止或主行为被修改时失败；证据：Playwright trace 与筛选结果截图。T048 依赖 T025B、T044-T047、T046、T018B、T004A1。

**检查点 7**：五个用户故事全部可独立验收。

---

## 阶段 8：收尾、退役与硬门禁

**目的**：完成旧入口精确退役、独立性能门禁、破坏性表删除、全量验证和真实包验收。

- [x] T049A 在 MAIN 独占写集中迁移 `InspectorsPage.tsx` 的 v6→v2 规则归属调用，并使用 `legacy-cleanup-allowlist.json` 的逐文件旧前端 allowlist 精确移除旧 KPI 页面、旧前端调用和旧 v6 specs/seed/launcher；只可删除清单逐项列出的文件，禁止删除整个 `web/e2e/`，不得触碰 T015B、T052 新增的 launcher/config/spec；`web/package.json` 由 T004A1 拥有，但 T049A 必须按 allowlist 只移除 exact `e2e:v6` script 并保留其他 scripts；不得修改 `app/api/router.py`、`app/main.py`、`docs/api/openapi.yaml` 或 `app/api/kpi_v6.py`。失败测试：未按逐文件 allowlist 删除、删除整个 `web/e2e/`、误删新 harness/retention/perf 资产、`e2e:v6` script 悬空或误删其他 scripts、旧前端 KPI 路径字符串非 0、旧 v6 seed 被调用、`InspectorsPage.tsx` 未迁移到 `/api/v2/rule-network-assignments` 或页面仍可导航旧入口时失败；证据：allowlist equality、package scripts snapshot、前端字符串扫描、InspectorsPage runtime 测试和功能 smoke。T049A 依赖全部用户故事产物 T026、T031、T037、T043、T048 以及 T018A2。
- [x] T049B 在 `app/api/router.py`、`app/main.py`、`app/api/kpi_v6.py`、`docs/api/openapi.yaml`、`tests/test_kpi_v7_route_retirement.py` 精确退役 33 paths / 38 operations，并保留 4 paths / 4 operations 的 v2 规则归属迁移；本任务明确拥有 `app/api/kpi_v6.py`。失败测试：operation 集合非 equality、旧 route 仍注册、`kpi_v6.py` 未退役、兼容层出现或误删 4/4 迁移时失败；证据：迁移/退役 operation manifest、route 快照和契约测试。T049B 依赖 T001、T017、T019A、T049A；共享链固定为 T001 → T019A → T049B。T049B 不重做 T019A 迁移，不删除旧表。
- [x] T049C 在 `web/src/api/client.ts`、`web/package.json`、`tests/test_kpi_v7_route_retirement.py` 重新运行 `"$PYTHON" build.py gen-web-api`，断言退役 operation 为 0、生成客户端无 drift 且前端不再引用旧 KPI operation；旧 operation 清零在此任务开始生效。失败测试：退役 operation 仍出现在客户端、前端字符串仍引用旧 KPI operation 或 `gen-web-api` 产生未提交差异时失败；证据：生成输出、operation 计数和前端字符串扫描通过。T049C 依赖 T018A2、T049B；执行链固定为 T018A2 + T049B → T049C → T050。
- [x] T050 在 `web/e2e/kpi-v7-full-journey.spec.ts` 完成 8 个页面入口、9 张 PNG 口径、结果、证据、配置、权限、清理状态和旧 KPI 网络请求数为 0 的功能 E2E；contact sheet 只作为总览，不计作第 9 个入口。失败测试：任一入口不可达、PNG 口径与 quickstart 不一致、错误版本请求、证据首屏预取、清理后 500 或旧 KPI 请求不为 0 时失败；证据：Playwright trace、网络请求清单和 8 个入口对应截图。T050 依赖 T049C、T004A2、T018B，主控串行运行；旧 operation 清零的运行侧证据由本任务与 T049C 共同闭合。
- [x] T051 在 `tests/performance/test_kpi_v7_backend_perf.py` 和独立 `"$PYTHON" build.py perf-backend` 入口实现 1 次 warmup + 5 次测量、最慢样本作为实际 P95 等价值，任务到 snapshot 发布及 fsync 完成 ≤ 30 秒；入口必须获取 T003A 同一运行锁。失败测试：缺 `PATROLX_RUN_PERF=1`、未持运行锁、计数缺失、范围外 CSV 非 0 或单 CSV 解析超过 1 次时 fail-closed；证据：机器可读性能报告、trace/日志和独立数据库/目录指标。T051 依赖 T003、T003A、T049B；T049B 后编写，T053 前运行一次，T053 后必须重跑。
- [x] T052 在独立 `web/playwright.perf.config.ts`、`web/e2e/kpi-v7-perf.spec.ts` 和 `"$PYTHON" build.py perf-web` 入口实现首屏 ≤ 2 秒、证据 ≤ 3 秒和首屏文件读取边界性能门禁；入口必须获取 T003A 同一运行锁；本任务可写独立 perf 配置，但不得修改公共 launcher、默认 Playwright config 或 `web/package*.json` scripts。失败测试：未带 `PATROLX_RUN_PERF=1`、未持运行锁、缺计数、成功不保留 trace、改公共配置或与普通 E2E 混跑时失败；证据：独立端口/数据库运行报告和 trace。T052 依赖 T003、T003A、T049C；可与 T051 并行编写，运行必须独占；T053 前运行一次，T053 后必须重跑。
- [x] T053 在 `app/models/db.py`、`app/services/task_db.py`、旧 KPI services/seed/fixture/tests 和旧 KPI migration/seed 初始化入口按 `legacy-cleanup-allowlist.json` 执行固定 25-name cleanup manifest（23 个当前可能存在的旧表 + 2 个 tombstone：`task_kpi_points`、`task_kpi_points_v6`），并仅新增 `044_drop_legacy_kpi_tables_v7` 迁移记录；必须删除旧 ORM、旧 seed、旧服务、对应 fixture 和所有旧 KPI migration/seed 初始化入口，确保二次 `init_db()`/`create_all()` 不会重建旧表。精确保护 `app/services/kpi_v7/**`、`app/inspectors/kpi/measurement.py`、`app/services/retention.py`、`tests/test_retention.py`、`tests/fixtures/make_real_package.py`、`tests/test_kpi_v7_fixture.py` 和 `task_data_purge_jobs`；禁止动态匹配 `kpi_*`、`%kpi%`、正则或前缀发现。失败测试：误删保留资产、二次初始化/`create_all()` 重建旧表、旧 migration 初始化入口残留、既有迁移记录变化、manifest 非 25 个唯一名称或新增旧表时失败；证据：`tests/test_kpi_v7_legacy_cleanup.py` 的表集合 equality、资产摘要、`PRAGMA foreign_key_check`、二次初始化、migration 幂等和初始化入口扫描。T053 依赖 T005A、T049B、T050，以及 T051/T052 的清扫前运行证据；不修改 `app/api/router.py`、`app/main.py`、`app/api/kpi_v6.py` 或 OpenAPI，也不承担 API 行为切换。T053 只执行固定 25-name manifest 的数据库 DROP 和明确的 allowlist 后端符号/文件清理，不得把 allowlist 中全部 48 个 deletion candidates 无脑删除；完成后必须执行 import smoke：`import app.services.tasks`、`import app.services.retention`，并确认 `app.api.kpi_v6` 已删除或 router 不再引用。
^- [x] T054 在实现 worktree 串行运行 `"$PYTHON" build.py lint`、`"$PYTHON" build.py test`、`"$PYTHON" build.py contract`、`"$PYTHON" build.py gen-web-api`、`"$PYTHON" build.py verify`、`"$PYTHON" build.py verify-one --rule kpi.measurement_units`、`"$PYTHON" build.py web-build`、`"$PYTHON" build.py e2e`、`( cd web && npm test )`；运行前先执行 `"$PYTHON" build.py lock --check` 和 `"$PYTHON" build.py run-lock --check`，所有重型命令按 T003A 获取同一运行锁；删除绕过统一入口的普通 Python 测试命令，普通 Python 测试唯一入口固定为 `"$PYTHON" build.py test`。所有重型命令必须按 T003A 获取运行锁；顶层 verify 持锁，子命令继承令牌/FD。统一 quickstart 口径为 8 个页面入口 + 9 张 PNG，`00-contact-sheet.png` 只是总览；required 清单必须包含 `tdd-ledger.md`、`sc-coverage-matrix.md`、`fixture-provenance.json`、`legacy-cleanup-allowlist.json`。失败测试：任一命令失败、绕过统一入口的普通 Python 测试命令残留、生成客户端未提交差异、普通测试混入性能目录、运行锁缺失/自锁、E2E/性能/verify 并行、`e2e:v6` legacy script 未被 T049A 清除、quickstart 8/9 口径不一致或 required 清单缺项时失败；证据：全部命令输出、退出码、锁令牌记录、package scripts 扫描和 quickstart 口径扫描。T054 依赖 T053 及 T053 后重跑并证据化的 T051、T052。
- [ ] T055 在仓库外隔离 input/output/database/port 连续执行真实包 A/B 两轮，运行前先获取 T003A 运行锁，运行前后核对原始包 SHA-256、size、mtime_ns，并记录任务耗时、首屏、证据和读取边界；A/B 各自独立进程、数据库、目录和浏览器上下文，禁止并行。T055 前必须由维护者提供真实包绝对路径、SHA-256、size、mtime_ns、省份、运营商、产品形态、版本，以及预期 KPI、失败项和空状态；路径不得进入 Git。当前没有已确认真实包路径时 T055 必须阻塞，禁止用合成包替代真实包。运行前同时核对 required 四文件 `tdd-ledger.md`、`sc-coverage-matrix.md`、`fixture-provenance.json`、`legacy-cleanup-allowlist.json`，以及 quickstart 的 8 个页面入口 + 9 张 PNG 口径。失败测试：未持运行锁、原包任一属性变化、依赖旧 KPI 表、超过 30/2/3 秒门禁、真实数据进入 Git 候选、required 清单缺项、8/9 口径不一致或与 E2E/性能并行时失败；证据：两轮独立运行报告、前后文件指纹、required 四文件存在性和 8/9 口径扫描。T055 依赖 T054。
- [ ] T056 在实现 worktree 完成最终 Git 审计并显式暂存本功能实现文件，拆分中文 Conventional Commits；required 审计清单必须包含 `tdd-ledger.md`、`sc-coverage-matrix.md`、`fixture-provenance.json`、`legacy-cleanup-allowlist.json`，暂存前显式列出 `assets/00-contact-sheet.png`、`assets/01-kpi-overview.png`、`assets/02-kpi-evidence.png`、`assets/03-measurement-units.png`、`assets/04-metrics-labels.png`、`assets/05-metric-label-edit.png`、`assets/06-baseline-manage.png`、`assets/07-baseline-edit.png`、`assets/08-tag-dictionary.png` 共 9 张 PNG，并复核 quickstart 的 8 个页面入口 + 9 张 PNG 口径。失败测试：真实数据/日志/报告/数据库进入索引、9 张 PNG 未逐项核对、required 清单缺项、8/9 口径不一致、无关改动混入或验证树不一致时失败；证据：`git status --short`、`git diff --cached --name-status`、9 张 PNG 暂存清单、提交记录。T056 依赖 T054、T055；只负责实现 worktree 内审计与提交，主控负责 fast-forward 合入 `main`、推送 `origin/main` 和合入后核验。

---

## 依赖与执行顺序

### 冻结依赖

```text
T001 -> T003B
T003A -> T003B -> T004A1
T001 + T002 + T003B -> T004A1
T002 -> T004

T001 -> T005A -> T005B -> T006
T007 + T010 -> T008A
T005B + T006 + T008A + T009 -> T008B
T010 -> T011A -> T011B
T009 + T012B + T011A + T011B -> T013
T013 + T011A + T011B -> T014
T011A + T011B + T014 -> T015A -> T015B
T004A1 + T015A -> T015B

T011A + T011B -> T016 -> T017
T001 -> T019A
T017 + T019A -> T019B
T001 -> T020
T017 -> T021 / T027 / T032 / T038 / T044

T021 -> T022 -> T023 -> T024
T024 -> T025 -> T025B -> T030B
T027 -> T028 -> T029 -> T031
T031 另依赖 T004A1
T032 -> T033
T038 -> T039
T044 -> T045

T018A1 -> T034 / T035 / T040 / T046
T033 + T018A1 -> T034 / T035
T039 + T018A1 -> T040
T045 + T018A1 -> T046
T025B + T044 + T045 + T046 + T047 + T018B + T004A1 -> T048
T024 + T025 + T025B + T030B + T034 + T035 + T040 + T046 -> T018B

T019C -> T018A2
T018A2 + T049B -> T049C -> T050
T026 + T031 + T037 + T043 + T048 + T018A2 -> T049A
T001 + T017 + T019A + T049A -> T049B

T003 + T003A + T049B -> T051
T003 + T003A + T049C -> T052
T005A + T049B + T050 + T051（清扫前运行证据） + T052（清扫前运行证据） -> T053
T053 -> 重跑 T051 / T052 -> T054
T054 -> T055
T054 + T055 -> T056
```

固定口径：

- 运行锁共享写链固定为 `T003A → T003B → T004A1`；T004A1 独占公共 launcher、默认 Playwright 配置、`web/e2e/start-backend.sh` 和 `web/package*.json` 公共 scripts。
- retention 固定为 `T014 → T015A → T015B`；T015A 只删除 `output/<task_id>/kpi/`，T015B 只写 retention seed/spec 与独立 retention 配置。
- 结果页固定为 `T024 → T025 → T025B → T030B`；`TaskKpiResultPage.tsx` 不允许多人并行重写。
- API 链固定为 `T021 → T022 → T023`、`T027 → T028 → T029 → T031`、`T032 → T033`、`T038 → T039`、`T044 → T045`。
- `T018A2` 只验证 v7 operation equality/零 drift；`InspectorsPage.tsx` v6→v2 归属迁移由 MAIN 在 T018A2 后纳入 T049A。旧 operation 清零归 T049C/T050。
- `T049A` 只按 `legacy-cleanup-allowlist.json` 逐文件处理旧前端文件，禁止删除整个 `web/e2e/`，不得触碰 T004A1、T015B、T052 新增资产；`T049B` 明确拥有 `app/api/kpi_v6.py`。
- `T005A → T053` 为数据库破坏性清理前置链；T053 使用固定 25-name manifest（23 个旧表 + 2 个 tombstone），禁止动态发现。
- `T051` 只依赖 T003/T003A/T049B；`T052` 只依赖 T003/T003A/T049C；二者可并行编写，但必须通过 T003A 同一运行锁串行执行。T053 前各跑一次，T053 后必须重跑并作为 T054 输入。
- `T055` 真实包 A/B 两轮必须各持同一运行锁且完全隔离；`T056` 依赖 T054/T055。
- 普通 E2E、性能、`verify`、`verify-one` 和真实包 A/B 禁止并行；每次运行独占 CPU、磁盘、端口、数据库和浏览器。

### 阶段依赖

- **阶段 1**：`T003A` 可与 `T001` 并行但不得改 T001 写集；`T003B` 依赖 `T001/T003A`；`T004A1` 依赖 `T001/T002/T003B`。`T004` 依赖 `T002`；`T004A2` 依赖 `T004A1/T014/T019C/T018B`。
- **阶段 2**：`T005A → T005B → T006`；`T010` 依赖 `T005B/T006`；`T008A` 依赖 `T007/T010`；`T008B` 依赖 `T005B/T006/T008A/T009`；`T011B` 依赖 `T011A`；`T012A` 依赖 `T007/T008A/T008B/T009/T010/T011A/T011B`，`T012B` 依赖 `T012A`；`T013` 依赖 `T009/T012B/T011A/T011B`；`T014` 依赖 `T013/T011A/T011B`；`T015A` 依赖 `T014/T011A/T011B`，`T015B` 依赖 `T015A/T004A1`；`T016` 依赖 `T011A/T011B`；`T017` 依赖 `T016`；`T019B` 依赖 `T017/T019A`；`T020` 依赖 `T001` 后可并行但最终复核；`T018A1` 依赖 `T001`。
- **US1**：`T021` 依赖 `T017`；`T022` 依赖 `T021/T017`；`T023` 依赖 `T022`；`T024` 依赖 `T018A1/T023`；`T025` 依赖 `T024`；`T025B` 依赖 `T025`；`T026` 依赖 `T024/T025/T025B/T018B/T004A1`。
- **US2**：`T027` 依赖 `T017`；`T028` 依赖 `T027/T011B/T017`；`T029` 依赖 `T028`；`T030B` 依赖 `T024/T025/T025B/T030A`；`T031` 依赖 `T029/T030A/T030B/T018B/T004A1`。
- **US3**：`T032` 依赖 `T017`；`T033` 依赖 `T032/T017`；`T033A` 依赖 `T006/T017`；`T034/T035` 依赖 `T033/T018A1`；`T036` 依赖 `T008B/T005B/T006`；`T037` 依赖 `T034/T035/T018B/T004A1`。
- **US4**：`T038` 依赖 `T017`；`T039` 依赖 `T038/T017`；`T040` 依赖 `T039/T018A1`；`T041` 依赖 `T006/T010/T039`；`T042` 依赖 `T006/T010`，不依赖 `T040`；`T043` 依赖 `T039/T040/T042/T018B/T004A1`。
- **US5**：`T044` 依赖 `T017`；`T045` 依赖 `T044/T017`；`T046` 依赖 `T045/T018A1`；`T047` 依赖 `T006/T045/T016`；`T048` 依赖 `T025B/T044/T045/T046/T047/T018B/T004A1`。
- **阶段 8**：`T019C` 完成后进入 `T018A2`；`T018A2 + T049B → T049C → T050`。`T049A` 依赖全部用户故事产物 `T026/T031/T037/T043/T048` 且必须在 `T018A2` 后；`T049B` 依赖 `T001/T017/T019A/T049A`。`T051` 依赖 `T003/T003A/T049B`，`T052` 依赖 `T003/T003A/T049C`，编写可并行、运行必须串行持锁。`T053` 依赖 `T005A/T049B/T050` 及 `T051/T052` 清扫前运行证据；T053 后重跑 `T051/T052`，通过后 `T054`。`T055` 依赖 `T054`，`T056` 依赖 `T054/T055`。

### T053 前置确认门禁

`legacy-cleanup-allowlist.json` 的 `requires_main_confirmation` 共 20 条，T053 开始前必须逐条绑定 owner 并确认 `decision_status=planning_frozen`；缺失、冲突或 owner 未确认即停止：

| Owner | 确认项 |
| --- | --- |
| T013 | `mixed-service-kpi-measurement-units`、`test-baseline-consistency-owner`、`test-kpi-measurement-inspector-owner`、`test-kpi-only-rule-library-owner`、`test-sample-guard-owner`、`retained-inspector-path` |
| T014 | `test-task-terminal-publication-owner` |
| T015A | `test-baseline-delete-owner`、`test-delete-race-owner`、`test-retention-owner` |
| T015B | `measurement-history-seed-owner`、`retention-seed-owner`、`retention-spec-owner`、`retention-config-owner` |
| T019A | `rule-network-assignment-test-owner` |
| T049A | `legacy-seed-kpi-v6-workbench` |
| T049B | `test-api-owner`、`test-task-rebuild-v6-owner` |
| T053 | `legacy-kpi-version-compare-fixtures`、`test-task-db-backfill-owner` |

T053 只处理数据库固定 25-name cleanup manifest 和这些已确认的后端符号/文件边界；48 个 `deletion_candidates` 是候选总表，不是整批删除命令。`seed_kpi_measurement_history.py` 由 T049A 逐文件退役，T015B 只在独立 retention harness 中建立 v7 measurement-history 覆盖，不得拆分/迁移旧 seed。

### 用户故事完成顺序

```text
阶段 2 基础层
  ├── US1 结果页
  │     └── US2 证据下钻
  ├── US3 测量单元与指标标签
  │     ├── US4 基线
  │     └── US5 标签字典
  └── 退役、性能、删除、全量验收
```

US4 和 US5 可在 US3 完成后并行；US1/US2 与 US3/US4/US5 在基础层完成后可由不同写代理并行推进，但 API 按 `results.py`、`evidence.py`、`config.py`、`baselines.py`、`tags.py` 拆分，路由包 `__init__.py` 只由 T017 owner 修改。

---

## 写代理与唯一 Owner

### 冻结 Owner 分布

| Owner | 任务数 | 冻结任务清单 |
| --- | ---: | --- |
| MAIN | 20 | T001、T003A、T003B、T004A1、T016、T017、T018A1、T018A2、T018B、T019A、T019B、T019C、T020、T049A、T049B、T049C、T053、T054、T055、T056 |
| Writer A | 15 | T005A、T005B、T006、T006B、T032、T033、T033A、T036、T038、T039、T041、T042、T044、T045、T047 |
| Writer B | 20 | T003、T007、T008A、T008B、T009、T010、T011A、T011B、T012A、T012B、T013、T014、T015A、T021、T022、T023、T027、T028、T029、T051 |
| Writer C | 20 | T002、T004、T004A2、T015B、T024、T025、T025B、T026、T030A、T030B、T031、T034、T035、T037、T040、T043、T046、T048、T050、T052 |

### 唯一写集与禁区

| 写集 Owner | 任务 | 唯一写集 | 并行规则 |
| --- | --- | --- | --- |
| MAIN | T001/T003A/T003B/T004A1/T016-T020/T049A-T049C/T053-T056 | OpenAPI、run lock 与 build 质量门禁、公共 launcher/默认 Playwright 配置/package scripts、API shell 与路由聚合、前端生成 runtime、旧前端逐文件退役、`app/api/kpi_v6.py`、最终删除/验证/Git 审计 | 共享热点只能 MAIN 串行移交；T020 只改文档；`InspectorsPage.tsx` v6→v2 在 T018A2 后纳入 T049A |
| Writer A | T005A/T005B/T006/T006B/T032/T033/T033A/T036/T038/T039/T041/T042/T044/T045/T047 | v7 schema/bootstrap/DAO、配置仓储与导入、config/audits/baselines/tags API、对应契约与事务测试 | 单写数据库与服务边界；不得改 router/main/公共 launcher/config/package scripts |
| Writer B | T003/T007-T014/T015A/T021-T023/T027-T029/T051 | 性能探针、selector/parser/evaluator/snapshot/executor/inspector、retention purge、结果与证据 API、后端性能门禁 | T015A 与 T014 串行；结果/证据 API 按文件单写；不得改公共 E2E launcher/config/package scripts |
| Writer C | T002/T004/T004A2/T015B/T024-T026/T030A/T030B/T031/T034/T035/T037/T040/T043/T046/T048/T050/T052 | fixture、retention seed/spec 与独立 retention config、结果页串行链、证据抽屉、US3/US4/US5 页面与 E2E、全旅程 E2E、独立 perf config | `TaskKpiResultPage.tsx` 严格 T024→T025→T025B→T030B；可写独立 retention/perf 配置，但不得改公共 launcher、默认 config、package scripts |
| 保留资产保护 | T053 | `app/services/kpi_v7/**`、`app/inspectors/kpi/measurement.py`、`app/services/retention.py`、`tests/test_retention.py`、`tests/fixtures/make_real_package.py`、`tests/test_kpi_v7_fixture.py`、`task_data_purge_jobs`、v7 配置/台账/设备/观测/规则归属资产 | 不参与并行重写；T053 禁止删除，且必须移除旧 KPI migration/seed 初始化入口 |

---

## 需求覆盖索引

| 需求组 | 覆盖任务 |
| --- | --- |
| FR-001~FR-004 范围、导航、测量单元启停 | T005A、T007、T008A、T017、T018B、T032-T037 |
| FR-005~FR-010 测量单元、绑定、discovery、文件范围 | T005A、T005B、T006、T007、T008A、T008B、T009、T012A/B、T032-T037 |
| FR-011~FR-019 主行为标签、附加标签、导入、颜色 | T001、T005A、T005B、T006、T009、T032-T037、T044-T048 |
| FR-020~FR-029 基线、任务快照、CPU/成功率/失败数/内存判定 | T009、T010、T011A、T011B、T038-T043 |
| FR-030~FR-040 三天窗口、分卷、周期、结果字段和异常状态 | T002、T008A、T009、T010、T011A、T016、T021-T026 |
| FR-041~FR-046 首屏边界、按需证据、证据字段 | T011A、T011B、T016、T023、T027-T031 |
| FR-047~FR-054 文件化、清理、契约版本、旧接口退役 | T011A、T011B、T015A、T015B、T019A、T019B、T049A、T049B、T053 |
| FR-055~FR-060 性能、可靠性、稳定失败状态 | T003、T003A、T003B、T007、T008A、T008B、T011A、T014、T016、T022、T028、T051、T052 |
| FR-061~FR-067 权限、审计、幂等、prepare 缓存、真实包只读 | T001、T006、T012A/B、T014、T017、T032-T048、T055、T056 |

## 并行执行示例

```text
W0  MAIN: 修正 spec/plan/tasks/DESIGN；analyze + 两份只读 review；提交规划产物；创建实现 worktree

W1  MAIN: T001 -> T003A -> T003B -> T004A1（契约、运行锁、深度门禁、公共 harness 硬串行）
    Writer C: T002 -> T004（T004A1 等待 T003B）
    Writer B: T003（只写性能探针）
    MAIN: T020 仅依赖 T001，可并行起草、最终复核

W2  Writer A: T005A -> T005B -> T006
    Writer B: T007 -> 等 T010/T009 后 T008A -> T008B
    Writer B: T009 parser/evaluator；T010 -> T011A -> T011B
    MAIN: T019A -> T019B（T019B 同时等待 T017）

W3  Writer B: T012A -> T012B -> T013 -> T014
    Writer B: T014 完成后 T015A
    Writer C: T004A1 + T015A 完成后 T015B
    MAIN: T016 -> T017 -> T019B API shell/router
    MAIN: T018A1 生成式客户端/runtime

W4  Writer B: T021 -> T022 -> T023；T027 -> T028 -> T029
    Writer A: T032 -> T033；T038 -> T039；T044 -> T045
    Writer C: T024 -> T025 -> T025B；T034/T035、T040、T046 按 API 完成启动
    Writer C: T030A 可先编，T030B 必须等 T025B

W5  Writer C: T030B；随后 T031（等待 T029/T004A1）
    Writer C: T026/T037/T043/T048 编写，MAIN 串行运行共享 E2E
    MAIN: T018B 汇总页面壳
    MAIN: 领域 API 完成后 T019C -> T018A2

W6  MAIN: T049A（含 InspectorsPage v6→v2）-> T049B -> T049C -> T050
    Writer B: T051 编写（依赖 T049B）
    Writer C: T052 编写（依赖 T049C）
    MAIN: T051/T052 持同一运行锁串行运行，形成 T053 前证据

W7  MAIN: T053 固定 25-name allowlist 删除
    MAIN: T053 后持锁重跑 T051/T052 -> T054
    MAIN: T055 真实包 A/B 隔离现场，逐轮持锁
    MAIN: T056 required 审计、逐项核对 9 张 PNG、提交；随后 fast-forward 合入、推送、核验
```

## 最终完成定义

- [ ] 完成以下 75 个唯一任务 ID（不得用区间或前缀概括）：T001、T002、T003、T003A、T003B、T004、T004A1、T004A2、T005A、T005B、T006、T006B、T007、T008A、T008B、T009、T010、T011A、T011B、T012A、T012B、T013、T014、T015A、T015B、T016、T017、T018A1、T018A2、T018B、T019A、T019B、T019C、T020、T021、T022、T023、T024、T025、T025B、T026、T027、T028、T029、T030A、T030B、T031、T032、T033、T033A、T034、T035、T036、T037、T038、T039、T040、T041、T042、T043、T044、T045、T046、T047、T048、T049A、T049B、T049C、T050、T051、T052、T053、T054、T055、T056。
- [ ] 五个用户故事均通过独立测试和 E2E。
- [ ] 旧 KPI API、表、前端调用和旧 v6 seed 全部精确退役。
- [ ] 所有质量门禁和性能门禁通过，缺失计数或无法观测时 fail-closed。
- [ ] 真实包 A/B 前后指纹一致，真实数据未进入 Git。
- [ ] 实现分支 fast-forward 合入 `main` 并推送 `origin/main`，远端核验通过。
