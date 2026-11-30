# KPI v7 SC 覆盖矩阵

## 冻结范围

- `spec.md` 实际包含 `SC-001` 至 `SC-018` 共 18 个成功标准；本矩阵逐项覆盖且不合并、不改号。
- 每个 SC 的权威证据必须可重复执行并落到仓库外文件。缺少计数、测试 runner skip、xfail、无测试收集、trace 缺失或探针无法观测，均按 fail-closed 判失败。
- Python 普通测试的唯一权威入口是 `"$PYTHON" build.py test`，不得直接调用测试框架或其他未冻结入口代替普通测试口径。前端组件测试入口是 `( cd web && npm test )`，功能 E2E 入口是 `"$PYTHON" build.py e2e`，契约门禁入口是 `"$PYTHON" build.py contract`，生成客户端入口是 `"$PYTHON" build.py gen-web-api`。
- 后端性能只运行 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend`。前端性能只运行 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`。性能测试不得混入普通测试或普通 E2E。
- `T003A` 冻结仓库外、非阻塞、fail-closed 的进程级运行锁；普通 E2E、性能、`verify`、`verify-one` 和真实包 A/B 都必须获取该锁，顶层 `verify` 持锁，子命令只继承并校验令牌/FD，禁止自锁。锁不复用依赖安装锁。
- 证据根固定为仓库外 `PATROLX_EVIDENCE_ROOT`。本矩阵中的报告、trace、截图、数据库摘录、请求清单和真实包指纹均在该根下保存，任何一项不得加入 Git。
- required 清单固定包含 `tdd-ledger.md`、`sc-coverage-matrix.md`、`fixture-provenance.json`、`legacy-cleanup-allowlist.json`。
- quickstart 口径固定为 8 个页面入口 + 9 张 PNG；`00-contact-sheet.png` 只是总览，不计作第 9 个入口，其余 8 张 PNG 与 8 个入口一一对应。

## SC-001 至 SC-018 覆盖矩阵

| SC ID | 可验证结果 | 权威测试层 | 任务 ID | fixture / 场景 | 证据文件或命令 | 最终运行 owner |
| --- | --- | --- | --- | --- | --- | --- |
| SC-001 | 代表性合成任务从启动到 snapshot 发布并完成 fsync 的后端耗时不超过 30 秒；每个门禁执行 1 次 warmup 加 5 个正式样本，5 个正式样本中最慢者作为实际 P95 等价值。 | 后端独立性能，真实包隔离验收 | T003、T003A、T051、T055 | 固定时间戳 `KPI_V7_` 合成包；每个样本独立 uploads、output、SQLite、run_id、端口和服务进程；另有真实包 A/B 两轮。 | `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend`；`$PATROLX_EVIDENCE_ROOT/backend/perf-report.json`；`$PATROLX_EVIDENCE_ROOT/real-package/a.json` 与 `b.json`；运行锁令牌/FD 记录。 | MAIN |
| SC-002 | 典型任务结果页首屏关键内容不超过 2 秒，单指标证据下钻不超过 3 秒；每个门禁执行 1 次 warmup 加 5 个正式样本，5 个正式样本中最慢者作为实际 P95 等价值。 | 前端独立性能，真实包隔离验收 | T003、T003A、T052、T055 | 已发布代表性任务；独立浏览器上下文、服务进程、数据库、端口和 trace；首屏与单次查看分别计时。 | `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`；`$PATROLX_EVIDENCE_ROOT/frontend-perf/` 下的 trace、请求清单和 timing-report.json；运行锁令牌/FD 记录。 | MAIN |
| SC-003 | 执行读取的 CSV 集合与启用测量单元已映射指标所需文件集合完全 equality；范围外 CSV 的 `open`、`stat`、`hash`、`read` 分别计数且均为 0；单 CSV 完整解析次数不超过 1。 | 单元、集成、后端独立性能 | T003、T003A、T007、T008A、T012A、T051、T055 | 含 Pod 和 Container 已映射 CSV、Node、Container Process Unit、Container Ports、分卷 1/2、`1440m`、无匹配文件和损坏包的合成目录树。 | `"$PYTHON" build.py test`；`PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend`；`$PATROLX_EVIDENCE_ROOT/backend/csv-access.json` 和 `parse-counts.json`。 | MAIN |
| SC-004 | 结果页首屏原始点读取数为 0、CSV 解析次数为 0、evidence 读取数为 0、evidence HTTP 请求数为 0；只有用户打开单条下钻后读取目标 evidence。 | 集成、前端独立性能、E2E | T003、T003A、T016、T023、T031、T052 | 结果页三视图切换一次，再选择单指标点击“查看”；对原始点、CSV、manifest、config-snapshot 和 evidence 分别埋点。 | `"$PYTHON" build.py test`；`"$PYTHON" build.py e2e`；`PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`；`$PATROLX_EVIDENCE_ROOT/frontend-perf/first-screen-counts.json` 与 evidence trace。 | MAIN |
| SC-005 | 代表性任务完成后，长期配置数据库中任务级 KPI 结果、日聚合、原始点和 evidence 记录均为 0；旧 KPI 结果与日聚合表及 ORM 结构不存在。 | 数据库契约、集成、破坏性清理 | T005A、T011A、T053、T054 | 完成一个代表性 v7 任务后检查 SQLite schema、表计数、ORM metadata 和旧表 allowlist；再执行二次初始化。 | `"$PYTHON" build.py test`；`$PATROLX_EVIDENCE_ROOT/db/schema-after-task.json`；`$PATROLX_EVIDENCE_ROOT/db/legacy-cleanup.json`。 | MAIN |
| SC-006 | 清理 100% 的测试任务后，其 KPI 结果、证据和孤儿引用均为 0；台账、任务元数据、上传原包、报告和 v7 配置资产的业务主键集合与摘要保持不变；T015A 只删除 `output/<task_id>/kpi/`。 | retention 集成与 E2E，保留资产审计，运行锁门禁 | T003A、T014、T015A、T015B、T053 | 覆盖未开始清理、半清理、重启恢复、重复清理和已完成 fence；保留 `output/<task_id>/` 父目录、`uploads/<task_id>/`、`.kpi-result.lock`、报告、任务元数据及 v7 配置/台账/设备/观测/规则归属；`task_data_purge_jobs` 持久化 completed fence；未 completed 不得返回 `410 scene_cleaned`。 | `"$PYTHON" build.py test`；`"$PYTHON" build.py e2e`；`$PATROLX_EVIDENCE_ROOT/retention/before-after.json`、`fence-events.json` 和 Playwright trace；运行锁令牌/FD 记录；清理前后记录原包 SHA-256、size、mtime_ns 及保留资产摘要。 | MAIN |
| SC-007 | CPU 超基线、成功率低于 100%、失败数大于 0、内存只展示、仅展示五类场景的判定正确率为 100%，无基线与无有效点不误报正常或需处理。 | 单元、fixture、组件 | T002、T004、T009、T025、T036 | `KPI_V7_` 代表性合成包同时包含五类主行为和两个不可判定边界；结果页再验证排序、关注原因和空状态。 | `"$PYTHON" build.py test`；`( cd web && npm test )`；`$PATROLX_EVIDENCE_ROOT/sc/sc-007-results.json`。 | MAIN |
| SC-008 | 3 天窗口外、分卷非 0、`1440m`、非 `Reliable`、非空 `Cause`、非法时间六类反例全部进入正确排除或异常路径，正确率为 100%。 | 单元、fixture、selector/evaluator 集成 | T002、T004、T008A、T009 | 同一合成包内放置六类反例及对应正常对照；断言允许集合、周期选择、统计窗口和可观测错误或 skip_reason。 | `"$PYTHON" build.py test`；`$PATROLX_EVIDENCE_ROOT/sc/sc-008-exclusions.json`。 | MAIN |
| SC-009 | 修改或清空基线后，已发布任务 A 的冻结信息和结果 100% 不变；任务 B 使用新基线值或进入 `no_baseline`，不重算当前任务。 | 契约、事务集成、E2E | T003A、T010、T038、T039、T040、T041、T042、T043 | 任务 A 发布，编辑和清空基线，再发布任务 B；比较 A 和新任务 B 的 config snapshot、result 和证据。 | `"$PYTHON" build.py test`；`"$PYTHON" build.py e2e`；`$PATROLX_EVIDENCE_ROOT/baseline/task-a-before.json`、`task-a-after.json` 和 `task-b.json`；运行锁令牌/FD 记录。 | MAIN |
| SC-010 | 系统不存在独立团队关注关系；团队关注视图、计数和筛选结果 100% 只由普通附加标签推导，多个附加标签筛选按同时满足并通过组合样例。 | 数据库契约、服务查询、组件、E2E | T003A、T005A、T025B、T032、T033、T044、T045、T047、T048 | 两个指标分别带`团队关注`、`媒体`、`核心指标`、`值班关注`的组合；执行主行为、附加标签、测量单元和关键字组合筛选。 | `"$PYTHON" build.py test`；`( cd web && npm test )`；`"$PYTHON" build.py e2e`；`$PATROLX_EVIDENCE_ROOT/sc/sc-010-filter-results.json`；运行锁令牌/FD 记录。 | MAIN |
| SC-011 | 8 个页面入口均可通过完整用户路径到达；结果页、证据下钻、测量单元、指标标签、基线管理和标签字典均有自动化覆盖；9 张 PNG 中 00 只作总览。 | 前端组件、功能 E2E、全旅程 E2E | T003A、T024、T025、T025B、T030A、T030B、T034、T035、T040、T046、T050 | 任务详情进入 KPI 结果；同页打开证据抽屉、指标标签编辑和基线编辑；四个基础指标配置入口；`/dicts` 与 `/tag-dictionary` 分离；核对 8 个入口和 9 张 PNG。 | `( cd web && npm test )`；`"$PYTHON" build.py e2e`；`$PATROLX_EVIDENCE_ROOT/e2e/kpi-v7-full-journey/` 下的 trace、请求清单、8 张入口运行截图和 9 张设计 PNG 清单；运行锁令牌/FD 记录。 | MAIN |
| SC-012 | 代表性样例包同时覆盖 CPU 超基线、成功率低于 100%、失败数大于 0、内存上升、无基线、无有效点、未知指标、缺失文件和多个周期的正常与关键边界。 | fixture 单测、判定集成、独立性能 | T002、T003A、T004、T009、T036、T051、T055 | `tests/fixtures/make_real_package.py` 生成的 `KPI_V7_` 包；固定时间戳、固定 ID、重复生成字节级一致，并在 API、文件结果或界面真实可见。 | `"$PYTHON" build.py test`；`PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend`；`$PATROLX_EVIDENCE_ROOT/sc/sc-012-fixture-manifest.json` 和重复生成哈希清单；运行锁令牌/FD 记录。 | MAIN |
| SC-013 | 新前端所有 KPI 请求只命中 `/api/v7/kpi/...` 或迁移后的 `/api/v2/rule-network-assignments`；旧 KPI 管理和结果接口调用数为 0。`T018A2` 只验证 v7 operation equality 和零 drift，不得要求旧 operation 在 `T018A2` 清零；旧 operation 清零归 `T049C`/`T050`。 | 前端 runtime、静态扫描、全旅程 E2E | T003A、T018A1、T018A2、T049A、T049B、T049C、T050 | 浏览器完整旅程记录全部网络请求；生成客户端 operation 清单；按逐文件 allowlist 扫描旧 KPI 页面、v6 seed 和旧 operation 字符串。 | `( cd web && npm test )`；`"$PYTHON" build.py gen-web-api`；`"$PYTHON" build.py e2e`；`$PATROLX_EVIDENCE_ROOT/e2e/network-manifest.json`；运行锁令牌/FD 记录。 | MAIN |
| SC-014 | 真实压缩包验收前后 SHA-256 完全一致；size 和 mtime_ns 不变；省份、运营商、产品形态、版本、预期 KPI、失败项和空状态在运行前已冻结；原始包、解压数据、日志、报告、截图和运行数据库均未进入 Git。 | 真实数据审计、Git 审计、运行锁门禁 | T003A、T055、T056 | 仓库外真实包 A/B 隔离现场；运行前冻结路径和完整元数据；运行前后记录原包指纹；检查 `git status --short`、暂存路径和禁入后缀。 | quickstart 第 8、9、11 节流程；`git status --short`；`git diff --cached --name-status`；`$PATROLX_EVIDENCE_ROOT/real-package/fingerprints.json` 和 `git-audit.txt`；运行锁令牌/FD 记录。 | MAIN |
| SC-015 | 使用真实包执行两次，任务均成功完成或在运行前冻结的预期业务空状态结束；两次结果结构和关键判定一致；任一运行都不依赖旧 KPI 表。 | 真实包 A/B 集成验收、运行锁门禁 | T003A、T053、T055 | 真实包 A/B 各自独立输入、output、SQLite、端口、服务进程、浏览器上下文和 run_id；运行前冻结预期 KPI、失败项和空状态，两轮比较结构、关键判定和旧表访问。 | quickstart 第 8 至 9 节流程；`$PATROLX_EVIDENCE_ROOT/real-package/a-summary.json`、`b-summary.json` 和 comparison.json；运行锁令牌/FD 记录。 | MAIN |
| SC-016 | 旧 KPI API 精确清点为 37 paths 和 42 operations；4 paths 和 4 operations 迁移到 `/api/v2/rule-network-assignments`；剩余退役范围为 33 paths 和 38 operations。 | OpenAPI 契约、路由集成、生成客户端 | T019A、T049B、T049C | 冻结旧 operation manifest、v2 迁移 manifest、退役 manifest 和路由快照；迁移前后计数及 operationId equality。 | `"$PYTHON" build.py test`；`"$PYTHON" build.py contract`；`"$PYTHON" build.py gen-web-api`；`$PATROLX_EVIDENCE_ROOT/api/legacy-operation-manifest.json`。 | MAIN |
| SC-017 | 对象 DTO 的 `display_name` 均非空；`lifecycle_state` 派生优先级为 `conflict > pending > confirmed > ignored`；`last_seen_at` 映射为 `latest_seen_at`；标签颜色贯通配置快照、TagRef 和 API；绑定指标身份非空；基线清空原子。 | OpenAPI 契约、服务集成、UI 组件 | T001、T005A、T006、T032、T033、T038、T039、T044、T045、T047 | 覆盖 status 优先级、nullable 颜色、无绑定、多个 revision、清空基线前后、配置快照到结果 TagRef 的 DTO corpus。 | `"$PYTHON" build.py test`；`"$PYTHON" build.py contract`；`$PATROLX_EVIDENCE_ROOT/sc/sc-017-dto-results.json`。 | MAIN |
| SC-018 | 同键同指纹复用响应且归一化写次数为 1；同键异指纹分别返回 `kpi_idempotency_conflict` 或 `kpi_import_conflict`；失败请求和权限拒绝产生的审计与幂等缓存数均为 0。 | 服务事务、API 契约、并发集成 | T001、T006、T006B、T044、T045、T047 | 同一 actor、operation、key 的相同指纹和不同指纹；viewer 写拒绝；强制事务失败；并发双写；30 天过期边界。 | `"$PYTHON" build.py test`；`$PATROLX_EVIDENCE_ROOT/sc/sc-018-idempotency.json` 和 audit-counts.json。 | MAIN |

## 8 个页面入口

8 个“入口”不等于 8 个独立路由。证据抽屉、指标标签编辑和基线编辑均在同一页面内通过 Drawer 或 Dialog 进入。

| 入口序号 | 页面入口 | 路由与交互 | 对应 PNG | 覆盖任务 |
| --- | --- | --- | --- | --- |
| 1 | KPI 结果总览 | `/tasks/:taskId/kpi`，默认打开需处理视图，可切换团队关注和全部指标 | `specs/044-kpi-base-management/assets/01-kpi-overview.png` | T024、T025、T025B、T026、T050 |
| 2 | KPI 证据抽屉 | `/tasks/:taskId/kpi` 同页点击“查看”打开 Drawer，按需加载单指标证据 | `specs/044-kpi-base-management/assets/02-kpi-evidence.png` | T030A、T030B、T031、T050 |
| 3 | 测量单元 | `/measurement-units`，固定 Pod/Container 单元、对象、启停和 discovery 候选/冲突 | `specs/044-kpi-base-management/assets/03-measurement-units.png` | T034、T037、T050 |
| 4 | 指标与标签 | `/metrics-labels`，主行为单选、附加标签多选、颜色和绑定确认 | `specs/044-kpi-base-management/assets/04-metrics-labels.png` | T035、T037、T050 |
| 5 | 指标标签编辑 | `/metrics-labels` 同页 Drawer 或 Dialog，不新增路由 | `specs/044-kpi-base-management/assets/05-metric-label-edit.png` | T035、T037、T050 |
| 6 | 基线管理 | `/baselines`，按版本、测量单元、对象、指标筛选并编辑或清空基线值 | `specs/044-kpi-base-management/assets/06-baseline-manage.png` | T040、T043、T050 |
| 7 | 基线编辑 | `/baselines` 同页 Drawer 或 Dialog，不新增路由 | `specs/044-kpi-base-management/assets/07-baseline-edit.png` | T040、T043、T050 |
| 8 | 标签字典 | `/tag-dictionary`，维护附加标签、色块和使用中删除提示；`/dicts` 保持普通数据字典 | `specs/044-kpi-base-management/assets/08-tag-dictionary.png` | T046、T048、T050 |

## 9 张 PNG

| PNG | 类型 | 对应入口或用途 |
| --- | --- | --- |
| `specs/044-kpi-base-management/assets/00-contact-sheet.png` | 总览拼图 | 仅展示其余 8 张效果图，不对应第 9 个路由或页面入口。 |
| `specs/044-kpi-base-management/assets/01-kpi-overview.png` | 页面效果图 | 入口 1，KPI 结果总览。 |
| `specs/044-kpi-base-management/assets/02-kpi-evidence.png` | 页面效果图 | 入口 2，KPI 证据抽屉。 |
| `specs/044-kpi-base-management/assets/03-measurement-units.png` | 页面效果图 | 入口 3，测量单元。 |
| `specs/044-kpi-base-management/assets/04-metrics-labels.png` | 页面效果图 | 入口 4，指标与标签。 |
| `specs/044-kpi-base-management/assets/05-metric-label-edit.png` | 页面效果图 | 入口 5，指标标签编辑。 |
| `specs/044-kpi-base-management/assets/06-baseline-manage.png` | 页面效果图 | 入口 6，基线管理。 |
| `specs/044-kpi-base-management/assets/07-baseline-edit.png` | 页面效果图 | 入口 7，基线编辑。 |
| `specs/044-kpi-base-management/assets/08-tag-dictionary.png` | 页面效果图 | 入口 8，标签字典。 |

## 性能帧与 fail-closed 协议

| 门禁 | 固定样本协议 | 阈值 | 隔离要求 | 失败条件 |
| --- | --- | --- | --- | --- |
| 后端 snapshot | 每次先执行 1 次 warmup，再执行 5 个正式样本；取 5 个正式样本中最慢者作为实际 P95 等价值。 | 任务启动到 snapshot 发布并完成 fsync 不超过 30 秒。 | 每个样本独立创建 uploads、output、SQLite、run_id、端口和服务进程。 | 缺 `PATROLX_RUN_PERF=1`、未持 T003A 运行锁、缺计数、探针缺失、skip、xfail、无法观测或最慢样本超过 30 秒均失败。 |
| 结果页首屏 | 每次先执行 1 次 warmup，再执行 5 个正式样本；取 5 个正式样本中最慢者作为实际 P95 等价值。 | 请求开始到关键内容可见不超过 2 秒。 | 每个样本独立浏览器上下文、trace、服务进程、数据库和端口；功能与性能配置互相排除。 | 未持 T003A 运行锁、缺计数、缺 trace、skip、xfail、无法观测或最慢样本超过 2 秒均失败。 |
| 单指标证据 | 每次先执行 1 次 warmup，再执行 5 个正式样本；取 5 个正式样本中最慢者作为实际 P95 等价值。 | 点击“查看”到目标证据可见不超过 3 秒。 | 每个样本独立浏览器上下文、trace、服务进程、数据库和端口；只读取目标指标 evidence。 | 未持 T003A 运行锁、缺计数、跨指标读取、skip、xfail、无法观测或最慢样本超过 3 秒均失败。 |

- 首屏 CSV 读取数、原始点读取数、evidence 读取数和对应的 evidence HTTP 请求数必须均为 0；范围外 CSV 的 `open`、`stat`、`hash`、`read` 必须分别为 0；单 CSV 完整解析次数必须不超过 1。
- 后端和前端性能命令必须各自显式设置 `PATROLX_RUN_PERF=1`。普通 Python 测试统一执行 `"$PYTHON" build.py test`，且该入口显式排除 `tests/performance`；普通 E2E 统一执行 `"$PYTHON" build.py e2e`，不得混入性能配置。
- 每组证据必须记录正式样本数 `n=5`、warmup 数 `1`、每个样本耗时、最慢样本 ID、实际 P95 等价值、服务进程、数据库、端口、浏览器上下文、trace、请求清单和计数探针结果；同时记录 T003A 运行锁令牌/FD。
- T053 只执行固定 25-name cleanup manifest（23 个当前可能存在的旧表 + 2 个 tombstone），48 个 `deletion_candidates` 不是删除批次；开始前 20 条 `requires_main_confirmation` 均须有 owner 且 `decision_status=planning_frozen`；完成后执行 `import app.services.tasks`、`import app.services.retention`，并确认 `app.api.kpi_v6` 已删除或 router 不再引用。
- T051/T052 由 Writer B/C 分别编写，MAIN 持 T003A 同一运行锁串行执行；T053 执行完成后必须重跑 T051 和 T052，重跑通过前不得执行 T054，也不得把 T053 前的性能证据当作最终证据。
- T054 的 `lock --check` 只检查依赖安装锁，`run-lock --check` 只检查 T003A 运行锁；T055 当前没有已确认真实包路径时必须阻塞，禁止用合成包替代。
- T054、T055、T056 必须核对 required 四文件、8 个页面入口 + 9 张 PNG 口径，并在暂存前显式列出 9 张 PNG；`00-contact-sheet.png` 始终只是总览。
