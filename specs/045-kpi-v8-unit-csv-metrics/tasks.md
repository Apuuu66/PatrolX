# 任务清单：KPI 基础指标可用性重构

**规格**：[spec.md](./spec.md) | **计划**：[plan.md](./plan.md) | **约定**：先写失败测试再实现；`[P]` 可并行；每项标注失败测试与证据；判定逻辑变更递增 `rule_version`。

## 里程碑 M1：零配置可用 + 真实包工装（P1）

### 契约与夹具

- [x] T001 更新 `docs/api/openapi.yaml` 新增 `/api/v8/kpi/*`（resources import preview/commit、resources、measurement-units、discovered metrics、ignore、task result、evidence、thresholds、baselines+suggestions、pending），新增 `app/models/kpi_v8.py` DTO 与 `tests/contract/test_kpi_v8_contract.py`；失败测试：schema/错误码/分页/202+Location 不符时失败；证据：`build.py contract` 通过。阻塞全部 v8 实现任务。
- [x] T002 [P] 扩展 `tests/fixtures/make_real_package.py`：多周期表头并集、仅 1440m、文件名与单元名不一致、片段歧义、重复列与规范化碰撞、维度值为空、GBK+全角冒号、资源导入冲突（含 `ME__211` 变体与未知前缀）、同键多命中、`kpi/` 非 KPI 结构文件、缺 `Reliability` 文件；固定时间戳幂等；失败测试：产物非确定性或边界缺失时失败；证据：fixture 测试通过。
- [x] T003 [P] 在 `tests/performance/kpi_v8_probe.py` 接入范围外 CSV open/stat/hash/read 与单 CSV 解析次数探针（复用 044 探针模式）；失败测试：漏计 fail-closed；证据：探针单测通过。

### 预置与资源导入（US1）

- [x] T010 新增 `deploy/config/kpi_presets.yaml`（`MU_/ME_/UNIT_` 资源、标签、默认阈值/基线声明，**无单元—指标关系**）与 `app/services/kpi_v8/presets.py` 幂等加载；失败测试：重复启动不重复插入、管理员修改不被覆盖、代码内业务预置残留检测；证据：集成测试 + SC-013。
- [x] T011 新增 `kpi_v8_resource` / `kpi_v8_unit_fragment` / `kpi_v8_metric_alias` / `kpi_v8_import_event` / `kpi_v8_audit` / `kpi_v8_setting` 表与仓储（追加式，不动 v7 表）；失败测试：v7 表结构/查询回归不破坏；证据：迁移与回归测试通过。
- [x] T012 实现 `app/services/kpi_v8/resources.py` 导入：三前缀归一化（大小写/双下划线变体→`MU_POD_METRIC_UNIT` 式）、`ME_` 纯数字编码校验、未知前缀整批拒绝、整批原子 + 行级错误全量返回 + 预览模式、同文件幂等、不删除既有资源、指标语义键=规范化英文名；失败测试：FR-001..006 逐条违反时失败；证据：服务级测试。
- [x] T013 实现 `POST /api/v8/kpi/resources/import`（preview/commit）与 `GET /api/v8/kpi/resources`；失败测试：viewer 写入 403、预览写入副作用、错误码漂移；证据：API 契约/集成测试。

### 发现与快照（US2/US3）

- [x] T020 实现 `app/services/kpi_v8/discovery.py`：片段词边界匹配 + CSV 内单元名交叉校验（不一致→冲突、缺失→标注）、周期/时间列结构特征判定（非 KPI→忽略清单）、全部候选表头并集、规范化碰撞/重复列冲突、资源匹配（英文名→中文→别名，0 命中→发现指标、多命中→冲突）、`Reliability` 维度定位与缺列错误、对象发现与冻结、数据质量计数、GB18030 回退与编码标注、评估文件选择含 1440m 降级判定（T022 只负责状态标注）；失败测试：US2/US3 验收场景 + 边界情况逐条失败；证据：单元测试全覆盖。
- [x] T021 实现 `app/services/kpi_v8/snapshot.py` 快照发布（复用 044 staging→fsync→rename 协议）：`snapshot.json` 冻结配置版本/列/对象/绑定(含忽略)/冲突/pending；失败测试：发布中断不留半成品、重跑幂等；证据：发布协议测试。
- [x] T022 实现 `app/services/kpi_v8/evaluator.py`：有效点 `Reliability=="Reliable"&&Cause==""`、阈值/持续条件/严重级、默认预置（99.9%/5/3 点）、数据状态枚举（含"评估周期内无数据"）、分卷合并策略可配置并进配置快照（FR-037）、逐列×对象结果；失败测试：SC-011 判定矩阵、持续条件、状态枚举违反时失败；证据：判定/快照单测通过，全量 `build.py test` 通过。
- [x] T023 重写 `app/inspectors/kpi/measurement.py` 为 v8 语义（PREPARE=发现、INSPECT=评估、rule_version 升级、单文件失败不中断）；`kpi.call_metrics` 服务层退役不再被调度；失败测试：并行编排/verify-one 串行重跑/摘要更新回归；证据：`build.py verify` + `verify-one` 通过。
- [x] T024 扩展 CLI 与任务摘要：`kpi_v8/summary.json` 聚合进任务摘要与 API；失败测试：摘要与 snapshot 计数不一致时失败（SC-014）；证据：集成测试通过，`lint + test + verify + verify-one` 通过。

### 真实包工装（US9）

- [x] T030 新增 `tools/verify_real_package.py` + `app/services/kpi_v8/harness.py`：仓库外隔离输入/输出/DB、运行锁、SHA-256 前后核对、摘要导出（单元/指标/对象/需处理/跳过原因/耗时/**每单元目录命中率与未命中列**）、黄金期望 diff 非零退出；失败测试：真实数据落仓检测、SHA 不一致、摘要两次运行不一致时失败；证据：harness 单测 + SC-018/SC-021。

**M1 出口**：`lint + test + verify` 绿；合成包零配置产出 Pod/Container/呼叫三单元结果（SC-010）；harness 对任一真实包可重复运行。

## 里程碑 M2：治理与判定配置（P2，前端需效果图确认）

- [x] T040 [P] [US4] 冲突确认沉淀：`POST /api/v8/kpi/pending/{item_id}/resolve` 将 column_key→资源写入 `kpi_v8_metric_alias`，后续任务复用；失败测试：不沉淀则下任务再弹冲突、自动选择被禁止；证据：服务+API 测试（FR-026）。
- [x] T041 [P] [US4] `kpi_v8_discovered_metric` 治理 API：列表/筛选长期未出现/标记忽略/配阈值或主行为后脱离 display_only；失败测试：FR-023/027 违反时失败；证据：API 测试。
- [x] T042 [P] `kpi_v8_column_ignore` 服务与 API（按单元忽略列、恢复、进快照与统计）；失败测试：忽略列不参与判定但保留发现记录；证据：集成测试（FR-023）。
- [x] T043 [US5] `GET/PATCH /api/v8/kpi/measurement-units`：动态单元列表（预置/导入/人工）、片段覆盖与影响提示（最近任务匹配文件数）、启停、管理员显式新增 + 待处理预填；失败测试：片段覆盖被英文名改写、viewer 可写时失败；证据：API 测试（FR-003/008/043）。
- [x] T044 [US5] 前端测量单元管理页改造（动态单元、观测指标列、忽略、片段编辑、待处理项）＋ `TaskKpiResultPage` 切换 v8 数据源（聚合 TopN、下钻、质量/缺失/冲突）；**实现前先更新 `specs/045/design/mockups/` 并获用户确认**；失败测试：Vitest 组件测试 + E2E 完整入口；证据：前端测试通过（FR-032/033/034）。
- [x] T045 [US6] 阈值/基线 API 与前端配置页：CRUD、基线建议（最近 N 任务 P95/P99 + 来源任务 + 采纳审计）、最具体对象选择器匹配；失败测试：FR-028..031 违反时失败；证据：服务/契约/组件测试。
- [x] T046 [P] 权限边界统一（viewer 只读 / admin 写）+ 审计全覆盖；失败测试：越权写入 403、缺审计记录时失败；证据：API 测试（FR-043）。

**M2 出口**：`lint + test + contract + gen-web-api` 绿；真实命中→冲突→确认→复用闭环可演示。

## 里程碑 M3：报告、对比与退役（P3）

- [x] T060 [US7] HTML 报告 KPI 章节（需处理摘要/单元状态/证据链接）+ 结果 CSV/Excel 导出与页面一致；失败测试：SC-016 行数/状态不一致时失败；证据：报告渲染测试。
- [x] T061 [US8] 跨任务对比 API + 前端（读保留快照、不建长期表、清理态一致）；失败测试：清理后入口报错时失败；证据：集成测试（FR-036）。
- [x] T061A [FR-045] 任务派生数据级联清理：任务删除时级联清理 `output/<task_id>/kpi_v8/`（snapshot/results/evidence/summary）并保证对比/报告入口返回一致清理态；复用 034 清单机制；失败测试：残留目录或入口不一致时失败；证据：集成回归测试。依赖 T021、T061。
- [x] T062 [US10] v7 兼容收尾：v7 端点冻结标注、升级一次性提示（`kpi_v8_setting`）、旧任务只读路径回归；失败测试：提示重复出现、旧契约字段漂移时失败；证据：契约回归（FR-041/042）。
- [x] T063 [P] 文档同步：architecture/data-model/mechanisms/real-package-structure/roadmap + 已退役规格（025/026）状态标注（FR-047）。
- [x] T064 全量门禁：`lint + test + verify + contract + gen-web-api` + E2E + 性能探针 + 真实包 harness 验收记录；证据：全部通过输出。

## 依赖链（关键）

T001 → 全部实现；T011 → T010/T012；T012 → T013/T020；T020 → T021 → T022 → T023 → T024 → T030；T040..T046 依赖 T021/T024；T044 依赖效果图确认；T060..T063 依赖 T024（M1）与 T044/T045（结果页/配置页）；T064 最后。

## 测试去重声明

- 判定逻辑/匹配规则 → 单元测试（权威）；编排/发布/清理 → 集成测试；DTO/错误码 → 契约测试；入口到结果 → 每个 UI 故事一条 E2E。不重复断言同一行为。

## Phase 4: Convergence

- [x] T065 [P] 补齐 `specs/045-kpi-v8-unit-csv-metrics/design/mockups/` 合成效果图：测量单元/任务 KPI 结果、阈值基线、待处理与指标治理、跨任务对比、报告 KPI 章节；实现 UI 前获得用户确认并记录确认位置。
- [x] T066 前端测量单元管理页改造（动态单元、观测指标列、忽略/恢复、片段编辑与影响提示、待处理项）＋ `TaskKpiResultPage` 切换 v8 数据源（聚合 TopN、下钻、质量/缺失/冲突）；Vitest 组件测试 + E2E 完整入口；证据：前端测试通过（FR-032/033/034）。
- [x] T067 前端阈值/基线配置页：CRUD、基线建议与采纳、最具体对象选择器匹配提示；Vitest 组件测试；证据：FR-028..031 可用。
- [x] T068 [P] HTML 报告 KPI 章节 + 任务 KPI 结果 CSV/Excel 导出：报告摘要/单元状态/需处理项与证据路径，导出行数、状态与页面/结果一致；报告渲染与契约测试；证据：SC-016。
- [x] T069 [P] 跨任务对比 API + 前端：按对象/指标读取保留任务快照，支持最近 N 任务值/状态对比；清理任务返回一致清理态；集成测试；证据：FR-036。
- [x] T070 [P] 任务派生数据级联清理：删除任务时清理 `output/<task_id>/kpi_v8/` 并让 KPI 结果、报告导出和对比入口返回一致清理态；集成回归测试；证据：FR-045。
- [x] T071 [P] v7 兼容收尾：v7 端点冻结标注、一次性 v8 升级提示（`kpi_v8_setting`）、旧任务只读路径回归；契约/集成测试；证据：FR-041/042。
- [x] T072 [P] 文档与退役规格同步：architecture、data-model、mechanisms、real-package-structure、roadmap，以及 025/026 状态标注；证据：文档一致性检查。
- [x] T073 最终收敛验收：全量 lint/test/verify/contract/gen-web-api、E2E、性能探针、代表性包 harness 验收记录与 Git 数据保护检查；证据：全部通过输出。
