# 任务：046 测量单元基础数据

**输入**：来自 `/specs/046-unit-base-data/` 的设计文档

**前置条件**：plan.md（必须）、spec.md（用户故事必须）、research.md、data-model.md、contracts/、quickstart.md

**测试**：宪法要求每个功能必须具备自动化测试、代表性样例包与前端 E2E，因此各故事均含测试任务，且先写测试确认失败再实现。

**实现环境**：全部实现任务在 worktree `.worktrees/feature-046-unit-base-data`（分支 `feature/046-unit-base-data`）中执行；Speckit 产物在 `main` 提交后创建。

## 格式：`[ID] [P?] [故事] 描述`

- **[P]**：可并行执行（不同文件，无依赖）
- **[故事]**：该任务所属的用户故事（US1–US9，对应 spec.md 中的 9 个用户故事）

## 路径约定

- 后端：`app/`、`tests/`、`deploy/config/`、`docs/api/openapi.yaml`
- 前端：`web/src/`、`web/e2e/`

---

## 阶段 1：设置

- [ ] T001 确认 Speckit 产物已在 `main` 提交，创建 worktree `.worktrees/feature-046-unit-base-data`（分支 `feature/046-unit-base-data`），在 worktree 内执行本清单
- [ ] T002 在 `docs/api/openapi.yaml` 中新增 tag `Kpi` 与 `/api/v1/kpi/*` 全部路径及 Schema（按 `specs/046-unit-base-data/contracts/kpi-v1-api.md`：units、candidates、imports、import-events、name-lookup、metrics、thresholds、threshold-audits、tags、tags/options、tasks result），先于实现
- [ ] T003 [P] 在 `tests/fixtures/make_real_package.py` 中新增 046 样例包生成函数骨架：`KPI_046_Unit_Base_UMF_20261214.zip`（英文，固定时间戳 2026-12-14）与 `KPI_046_Unit_Base_UMF_zh_20261214.zip`（中文表头），场景清单见 quickstart.md §0；本任务只落盘数据结构与目录，不接线测试

---

## 阶段 2：基础层（阻塞前置条件）

**⚠️ 关键**：本阶段完成前不得开始任何用户故事工作

- [ ] T004 [P] 在 `app/models/kpi.py` 创建 Pydantic 契约模型：枚举（`UnitSource`、`CandidateStatus`、`FileOutcome`、`ThresholdComparison`、`MetricStatus`、`TaskKpiStatus`）、单元/候选/指标/阈值/标签/导入事件/任务结果的请求与响应模型，字段与 data-model.md §1–§10、contracts/kpi-v1-api.md 一致
- [ ] T005 [P] 在 `app/models/db.py` 创建 SQLAlchemy 长期表 `kpi_units`、`kpi_unit_aliases`、`kpi_unit_audits`、`kpi_unit_candidates`、`kpi_metrics`、`kpi_metric_thresholds`、`kpi_threshold_audits`、`kpi_tags`、`kpi_metric_tags`、`kpi_metric_name_lookup`、`kpi_import_events`（列定义与约束按 data-model.md §1–§9；`name_norm` 全局唯一、`(unit_id, column_norm)` 联合唯一、`preset_key` 唯一），并实现幂等的预置标签种子（`team_focus`/`media`/`core_metric`/`on_call`，只补缺失不覆盖修改）
- [ ] T006 [P] 在 `app/services/kpi/normalization.py` 实现名称归一化（NFC → 去成对引号 → 全角转半角 → 合并空白 → `casefold`）与 `unit_code` 建议/校验（`^[a-z0-9][a-z0-9_]{0,63}$`、冲突追加 `_2`/`_3`）、列名归一化（去计量单位括号与标点、小写），配套 `tests/test_kpi_normalization.py`
- [ ] T007 [P] 创建 `deploy/config/kpi_formats.yaml`（`defaults` + `profiles` 覆盖；`en` 完整、`zh` 空列表占位；字段：measurement_unit_name_lines、ne_type_line、period_columns、time_columns、quality_columns、file_format）并在 `app/services/kpi/formats.py` 实现严格加载（Pydantic `extra="forbid"`、未知 profile/字段报错、拒绝 `long`、按内容 SHA 缓存），配套 `tests/test_kpi_formats.py`
- [ ] T008 [P] 在 `app/services/kpi/files.py` 实现文件解析：文件名正则 `_(?P<period>\d+)_(?P<fragment>\d+)_(?P<ts>\d{8,14})\.csv$`、分卷 0 + 周期优先级 15→5→30→1440 选择、文件内 `Measurement Unit Name` 与 `NE Type` 读取、`FileOutcome` 判定（`ne_type_mismatch` 最优先）与单元归属（文件内名称 → 别名 → 文件名推导），配套 `tests/test_kpi_files.py`
- [ ] T009 [P] 在 `app/models/kpi.py` 与 `app/api/kpi.py` 中接入统一错误码（`KPI_UNIT_NOT_FOUND`、`KPI_NAME_CONFLICT`、`KPI_UNIT_CODE_CONFLICT`、`KPI_NE_TYPE_UNKNOWN`、`KPI_CANDIDATE_NOT_FOUND`、`KPI_CANDIDATE_STATE_INVALID`、`KPI_IMPORT_INVALID`、`KPI_IMPORT_CONFLICT`、`KPI_METRIC_NOT_FOUND`、`KPI_THRESHOLD_INVALID`、`KPI_TAG_INVALID`、`KPI_TAG_NAME_CONFLICT`、`KPI_TAG_PRESET_UNDELETABLE`、`TASK_DATA_PURGED`），错误体 `{code,message,detail}`

**检查点**：模型、配置加载、文件解析可用；`python build.py lint && python build.py test` 通过。

---

## 阶段 3：用户故事 1 - 全新环境识别测量单元（P1）🎯 MVP

**目标**：空库跑真实结构样例包，所有 KPI 文件有归属结果，候选去重登记，规则返回 `skip` 而非 `pass`。

**独立测试**：`python build.py verify`（或 API 建任务）执行 046 样例包 → KPI 规则 `skip` + 4 条候选 + 文件计数齐全；连跑 5 次候选仍 4 条（SC-001/002/004）。

### 用户故事 1 的测试

- [ ] T010 [P] [US1] 在 `tests/test_kpi_unit_discovery.py` 写集成测试：空库执行样例包，断言规则 `skip`、`skip_reason` 非空、候选 4 条（Call Session 的 5_0/5_1 同名合并）、`occurrence_count` 累计、每个文件恰有一个 outcome（先写，确认失败）
- [ ] T011 [P] [US1] 在 `tests/test_kpi_candidate_upsert.py` 写单元测试：同名称重复识别只更新 `display_name/last_seen_at/occurrence_count/example_path/last_task_id`，状态不被覆盖（先写，确认失败）

### 用户故事 1 的实现

- [ ] T012 [US1] 在 `app/services/kpi/candidates.py` 实现候选 upsert（按 `name_norm` 去重、状态迁移、来源网元类型去重）
- [ ] T013 [US1] 在 `app/services/kpi/snapshot.py` 实现私有 prepare：读取网元类型对应格式配置、解析全部 `kpi/` 文件、生成 `output/<task_id>/prepared/kpi.measurement_units/snapshot.json`（冻结结构按 data-model.md §10）、调用候选 upsert；prepare 缓存键为规则代码文件 SHA-256
- [ ] T014 [US1] 重写 `app/inspectors/kpi/measurement.py`：声明完整元数据与 `rule_version="9.0.0"`、`source_refs=["kpi_all"]`、`run_on_no_match=True`；prepare 阶段执行 T013；无可用单元时返回 `skip` + 原因；INSPECT 阶段在本故事先返回占位结果且状态不得为 `pass`（状态聚合语义见 research D15）
- [ ] T015 [US1] 在 `app/services/executor.py` 删除 KPI 专属 selector/`KpiUnitBundleRef` 分支，让 KPI 规则按普通规则执行；同步更新 `tests/test_executor_kpi.py`（替代 `test_executor_kpi_v7.py` 的独立失败模式：KPI 规则不再走特殊文件收窄）
- [ ] T016 [US1] 在 `app/services/kpi/task_summary.py` 实现 `attach_task_summary`（读取 `kpi/summary.json` 挂载紧凑计数），并在 `app/services/store.py` 接入；`skip` 场景摘要为 counts + skip_reason
- [ ] T017 [US1] 跑通 `python build.py verify-one --rule kpi.measurement_units` 与样例包任务，确认 T010/T011 通过

**检查点**：用户故事 1 完整可用（识别 + 候选 + skip）。

---

## 阶段 4：用户故事 2 - 人工确认候选（P1）

**目标**：候选可确认新建/归入/忽略/恢复；确认后重跑同包 100% 匹配并产出结果目录骨架。

**独立测试**：确认 4 条候选后重建任务 → 每个单元 `matched`、周期 15/15/5/1440、文件计数 `other_fragment`/`other_period` 正确（SC-003/005）；API 与 CLI 结果一致。

### 用户故事 2 的测试

- [ ] T018 [P] [US2] 在 `tests/test_kpi_candidates_api.py` 写 API 测试：confirm 创建（建议编码、编码冲突、名称冲突）、merge 别名、ignore/restore 状态机（先写，确认失败）
- [ ] T019 [P] [US2] 扩展 `tests/test_kpi_unit_discovery.py`：确认后重建任务，断言文件归属与 `results/`、`summary.json` 生成（先写，确认失败）

### 用户故事 2 的实现

- [ ] T020 [US2] 在 `app/services/kpi/units.py` 实现确认新建单元（`source=confirm`、建议编码、别名写入、审计）与 `unit_code` 唯一性校验
- [ ] T021 [US2] 在 `app/api/kpi.py` 实现候选接口：`GET /units` 前的 `GET /candidates`、`GET /candidates/{name_norm}/suggested-code`、`POST confirm|ignore|restore`
- [ ] T022 [US2] 扩展 `app/services/kpi/snapshot.py`：matched 单元按 `unit_code` 生成 `results/<unit_code>.json` 占位对象（本故事先落对象维度骨架），并写 `summary.json`；规则状态按 research D15 聚合（全部未判定 → `skip` + 原因）
- [ ] T023 [US2] 在 `web/e2e/kpi-046-units-result.spec.ts` 建立 E2E：上传样例包 → 打开测量单元页 → 候选页签确认新建（≤3 步）→ 单元出现在列表（覆盖 SC-005 完整入口）
- [ ] T024 [US2] 在 `web/src/pages/MeasurementUnitsPage.tsx` 重写候选页签（列表、筛选、确认/归入/忽略/恢复，使用生成客户端），并更新 `web/src/App.tsx` 移除 `/metrics-labels` 路由

**检查点**：确认候选 → 重跑 → 文件全部匹配。

---

## 阶段 5：用户故事 3 - 资源目录导入（P2）

**目标**：单元目录与名称对照表 CSV 可预览/原子提交，事件可查；冲突整批拒绝（SC-007）。

**独立测试**：含冲突行的 CSV preview → 无写入；commit → 400 且行级原因；合法 CSV commit → 202 + 事件 ok，重复提交幂等（FR-011~013）。

### 用户故事 3 的测试

- [ ] T025 [P] [US3] 在 `tests/test_kpi_imports_api.py` 写 API 测试：单元目录 preview 明细、commit 原子性（同码不同名 / 不同码同名 / 未知网元类型）、重复导入幂等、name-lookup 全量替换与冲突回滚（先写，确认失败）

### 用户故事 3 的实现

- [ ] T026 [US3] 在 `app/services/kpi/imports.py` 实现单元目录 CSV（`unit_code,name_en,network_element_types` + 可选 `name_zh,aliases`，`|` 分隔，表头中英文别名）与名称对照表 CSV（`metric_id,name_zh,name_en`，全量替换）的解析、预览、冲突检测、原子提交与 `kpi_import_events` 记录
- [ ] T027 [US3] 在 `app/api/kpi.py` 实现 `POST /imports/units`、`POST /imports/name-lookup`（preview 200 / commit 202 + Location / 冲突 400）与 `GET /import-events`、`GET /import-events/{event_id}`
- [ ] T028 [P] [US3] 在 `tests/test_kpi_imports_csv.py` 用 GB18030 编码 CSV 验证统一解码入口兼容（编码失败返回结构化错误且不中断）
- [ ] T029 [US3] 在 `web/src/pages/MeasurementUnitsPage.tsx` 增加导入对话框（预览明细表 + 提交 + 事件结果展示），接入生成客户端

**检查点**：批量导入可用且具备原子性。

---

## 阶段 6：用户故事 4 - 测量单元日常维护（P2）

**目标**：单元列表/详情/修改/启停可用，修改递增版本并留审计；停用后新任务计 `unit_disabled`、历史不变（US4 场景 1–3）。

**独立测试**：修改归属网元类型 + 停用另一单元后重建任务，匹配范围变化且历史任务结果不变。

### 用户故事 4 的测试

- [ ] T030 [P] [US4] 在 `tests/test_kpi_units_api.py` 写 API 测试：列表筛选（keyword/网元类型/启停）、PATCH 名称/别名/网元类型（整体替换、名称冲突）、enable/disable、revision 递增与审计查询（先写，确认失败）
- [ ] T031 [P] [US4] 扩展 `tests/test_kpi_unit_discovery.py`：停用单元后新任务该单元文件计 `unit_disabled`、重建任务用最新定义、旧任务 `results/*.json` 字节不变（先写，确认失败）

### 用户故事 4 的实现

- [ ] T032 [US4] 扩展 `app/services/kpi/units.py`：列表查询、详情（含别名与指标计数）、更新（归一化名称冲突检查、审计 JSON）、启停；扩展 `app/services/kpi/snapshot.py` 按 `enabled` + 网元类型判定文件 outcome
- [ ] T033 [US4] 在 `app/api/kpi.py` 实现 `GET /units`、`GET /units/{unit_id}`、`PATCH /units/{unit_id}`、`POST /units/{unit_id}/enable|disable` 与 `GET /name-lookup`
- [ ] T034 [US4] 在 `web/src/pages/MeasurementUnitsPage.tsx` 实现单元列表/详情（筛选、编辑表单、启停开关、版本与审计展示），对接生成客户端

**检查点**：单元维护闭环可用。

---

## 阶段 7：用户故事 5 - 按网元类型解析不同格式（P2）

**目标**：英文对照正确、中文对照填写后即可识别；配置错误启动失败并给出字段路径；NE 不匹配与格式错误文件正确计数（SC-006、US5 场景 1–5）。

**独立测试**：英文包与合成中文包分别执行，识别结果一致；篡改配置（未知字段/profile）启动报错。

### 用户故事 5 的测试

- [ ] T035 [P] [US5] 扩展 `tests/test_kpi_formats.py`：defaults + profiles 覆盖合并、`zh` 列表生效、`extra=forbid`、未知 profile、`long` 拒绝、错误路径报文（先写，确认失败）
- [ ] T036 [P] [US5] 扩展 `tests/test_kpi_unit_discovery.py`：中文样例包 + `zh` 对照 → 4 条候选与英文包一致；`NE Type=CSP` 文件计 `ne_type_mismatch`；无 `Period(Minute)` 文件计 `format_error` 且任务不中断（先写，确认失败）

### 用户故事 5 的实现

- [ ] T037 [US5] 扩展 `app/services/kpi/formats.py`：`en ∪ zh(非空)` 生效集合、加载失败阻止服务启动（`app/services/bootstrap.py` 调用）
- [ ] T038 [US5] 扩展 `app/services/kpi/files.py` 与 `snapshot.py`：按网元类型取配置解析元数据行与表头；统一解码入口（UTF-8/GB18030）；编码失败记 `format_error` 并写结构化日志，不影响其他文件
- [ ] T039 [P] [US5] 在 `docs/design/mechanisms.md` 的 KPI 章节补充 `kpi_formats.yaml` 字段说明与中文对照填写步骤

**检查点**：新增网元类型只需加配置与样例，不改核心代码。

---

## 阶段 8：用户故事 6 - 指标自动登记（P1）

**目标**：选中文件表头列自动登记、去重、忽略、名称对照补全；报告显示新登记数量（SC-008、FR-032~041）。

**独立测试**：重跑同包指标数不变；新列名出现时新增且不影响旧阈值；忽略列不再登记。

### 用户故事 6 的测试

- [ ] T040 [P] [US6] 在 `tests/test_kpi_metrics.py` 写单元测试：`(unit_id, column_norm)` 去重、`unit_text` 提取、`lookup_metric_id`/`name_zh` 补全、ignored 列过滤、`last_seen_*` 更新（先写，确认失败）
- [ ] T041 [P] [US6] 扩展 `tests/test_kpi_unit_discovery.py`：结果页 `new_metrics` 计数等于表头新列数；忽略后再跑不再登记（先写，确认失败）

### 用户故事 6 的实现

- [ ] T042 [US6] 在 `app/services/kpi/metrics.py` 实现指标登记与名称对照匹配（按 `name_norm`），prepare 快照中记录每单元 `metrics` 与 `registered_new_metric_count`
- [ ] T043 [US6] 在 `app/api/kpi.py` 实现 `GET /units/{unit_id}/metrics`、`GET /metrics`、`PATCH /metrics/{metric_id}`（`ignored`、`display_name`）
- [ ] T044 [US6] 在 `web/src/pages/MeasurementUnitsPage.tsx` 单元详情实现指标表（列名、中文名、单位、阈值状态、忽略开关、标签）

**检查点**：指标库随任务自动生长，无需人工确认。

---

## 阶段 9：用户故事 7 - 阈值配置（P1）

**目标**：直接阈值设置/清除 + 审计；任务冻结启动时阈值（US7 场景 1–6、FR-042~049）。

**独立测试**：设置 `CPU Usage(%)` 高于 90 告警/95 失败后重跑开始判定；只填一项可保存；清除恢复仅展示；执行中修改不影响进行中任务。

### 用户故事 7 的测试

- [ ] T045 [P] [US7] 在 `tests/test_kpi_thresholds.py` 写单元测试：方向校验（above `warn<fail`、below `warn>fail`）、至少一项非空、清除写 `after=null` 审计、revision 递增（先写，确认失败）
- [ ] T046 [P] [US7] 扩展 `tests/test_kpi_unit_discovery.py`：阈值冻结进 `snapshot.json`；执行中修改阈值不改变本次结果、重建任务生效（先写，确认失败）

### 用户故事 7 的实现

- [ ] T047 [US7] 在 `app/services/kpi/thresholds.py` 实现设置/清除/审计查询；`app/api/kpi.py` 增加 `PUT/DELETE /metrics/{metric_id}/threshold`、`GET /metrics/{metric_id}/threshold-audits`
- [ ] T048 [US7] 扩展 `app/services/kpi/snapshot.py`：prepare 时把当前阈值冻结进快照 `metrics[].threshold`（FR-047）
- [ ] T049 [US7] 在 `web/src/pages/MeasurementUnitsPage.tsx` 指标表实现阈值编辑（方向/告警/失败、校验错误提示、清除按钮、审计抽屉）

**检查点**：仅展示 → 判定的唯一开关可用。

---

## 阶段 10：用户故事 8 - 查看判定结果（P1）

**目标**：逐采样点判定、对象/单元最差聚合、不可靠/未判定/缺失区分、证据可追溯（SC-010、US8 场景 1–5、FR-043~048）。

**独立测试**：含通过/告警/失败/未判定/不可靠/缺失数据的样例包，结果页与 API 状态正确；失败条目可看到文件/对象/时间/数值/阈值。

### 用户故事 8 的测试

- [ ] T050 [P] [US8] 在 `tests/test_kpi_evaluator.py` 写单元测试：逐采样点判定（above/below、单项阈值）、不可靠行保留不计判定、全不可靠 → `unreliable`、无阈值 → `not_judged`、无数据 → `no_data`、对象/单元最差聚合、`worst_sample` 证据字段完整（先写，确认失败）
- [ ] T051 [P] [US8] 扩展 `tests/test_kpi_unit_discovery.py`：`summary.json` 状态与 `results/*.json` 一致；对象键 `__all__` 场景（先写，确认失败）

### 用户故事 8 的实现

- [ ] T052 [US8] 在 `app/services/kpi/evaluator.py` 实现读取快照文件（标准库 `csv`、统一解码）、对象维度推导（`Period(Minute)` 之前减时间/质量列，全空 → `__all__`）、逐采样判定与聚合，原子写 `kpi/results/<unit_code>.json` 与 `kpi/summary.json`；单文件解析失败记 `format_error` 不中断
- [ ] T053 [US8] 更新 `app/inspectors/kpi/measurement.py` INSPECT：调用 evaluator 并生成 `RuleResult`（状态按 research D15 聚合：fail > warn > pass；全部未判定 → `skip` + 原因、指标计数、紧凑 counts）；`app/services/report.py` 的 `kpi_report_context` 改读 `kpi/summary.json` + `results/`，删除 v8 引用
- [ ] T054 [US8] 在 `app/api/kpi.py` 实现 `GET /tasks/{task_id}/result`、`GET /tasks/{task_id}/result/units/{unit_code}`（对象分页 + tag/状态/关键字过滤）、`GET /tasks/{task_id}/result/files`；任务派生数据清理后返回 410 `TASK_DATA_PURGED`，扩展 `tests/test_kpi_results_api.py`（含 skip 任务与已清理任务两个边界）
- [ ] T055 [US8] 在 `web/src/pages/TaskKpiResultPage.tsx` 重写结果页：首屏 counts、单元卡片、对象表（状态色 pass 绿/warn 黄/fail 红/not_judged/unreliable/no_data 区分）、证据抽屉；无「重跑」「修改归属」入口（FR-028）
- [ ] T056 [US8] 扩展 `web/e2e/kpi-046-units-result.spec.ts`：确认候选 → 设置阈值 → 结果页出现 warn/fail/未判定/不可靠状态且证据可打开
- [ ] T057 [US8] 扩展 `app/services/retention.py`、`app/services/task_db.py`：任务派生数据删除级联清理 `kpi/` 与 `prepared/kpi.measurement_units/`，删除 `kpi_v7` 专属 fence/发布函数；`tests/test_kpi_retention.py` 断言清理后接口返回 `TASK_DATA_PURGED`

**检查点**：结果页可信、可追溯、状态语义正确。

---

## 阶段 11：用户故事 9 - 标签筛选（P2）

**目标**：预置标签、标签 CRUD、指标打标、结果页按标签筛选（SC-011、US9 场景 1–6）。

**独立测试**：全新库可见 4 个预置标签；打标后结果页筛选只显示对应指标；停用标签不出现在入口。

### 用户故事 9 的测试

- [ ] T058 [P] [US9] 在 `tests/test_kpi_tags.py` 写单元/API 测试：预置标签种子（名称/颜色/顺序）、创建/修改/停用/删除（预置 409 `KPI_TAG_PRESET_UNDELETABLE`）、打标替换、颜色校验（先写，确认失败）
- [ ] T059 [P] [US9] 扩展 `tests/test_kpi_results_api.py`：`tag_id` 过滤只返回打了该标签的指标且状态保留（先写，确认失败）

### 用户故事 9 的实现

- [ ] T060 [US9] 在 `app/services/kpi/tags.py` 实现标签 CRUD 与打标；`app/api/kpi.py` 增加 tags 全部端点与 `GET /tags/options`
- [ ] T061 [US9] 在 `web/src/pages/TagDictionaryPage.tsx` 重写标签管理（预置标签无删除按钮）；在 `TaskKpiResultPage` 与单元详情指标表接入标签筛选/打标
- [ ] T062 [US9] 扩展 `web/e2e/kpi-046-units-result.spec.ts`：新建标签 → 打标 → 结果页筛选

**检查点**：标签分组可用且不参与判定。

---

## 阶段 12：收尾与横切关注点

- [ ] T063 退役旧实现（零兼容，research D16：不做迁移/别名/开关，只保留固定表名 drop）：删除 `app/services/kpi_v7/`、`kpi_v8/`、`kpi_measurement_units.py`、`app/api/kpi_v7/`、`kpi_v8/`、`app/models/kpi_v6.py|kpi_v7.py|kpi_v8.py`、`app/services/kpi_measurement_units.py`、`deploy/config/kpi_presets.yaml`、`app/contract/export.py` 的 pending 运行时文件逻辑、`build.py` 的 v7 perf 入口；`app/models/db.py` 删除 `ensure_kpi_v7_schema` 与 v7 标签种子、把 v7/v8 表名加入 `_LEGACY_KPI_DROP_GROUPS`
- [ ] T064 删除旧测试与前端（不保留任何 v7/v8 兼容别名或重定向）：`tests/test_kpi_v7_*`、`test_kpi_v8_*`、`tests/contract/test_kpi_v7|v8_*`、`tests/kpi_v7_*` 辅助、`web/src/api/kpiV7.ts|kpiV8.ts`、`web/src/components/kpi-v7/`、`MetricsLabelsPage`、`BaselineManagementPage`、`KpiMetricMaintenancePanel`、`web/e2e/kpi-v7-*` 与 v8 夹具清单；全仓 `rg "kpi_v7|kpi_v8|kpi_v6|KpiV7|KpiV8"` 无业务引用
- [ ] T065 在 `docs/api/openapi.yaml` 删除 `/api/v7/kpi`、`/api/v8/kpi` 全部路径与仅被其引用的 Schema（直接删除，不加 deprecated 标记或兼容路由），运行 `python build.py contract && python build.py gen-web-api`
- [ ] T066 改造 `tools/verify_real_package.py`：调用 `app/services/kpi/` 完成发现与判定汇总输出（候选数、各类归属文件数、每单元周期与指标登记数、判定汇总），保持真实包只读与 SHA-256 前后核对、隔离运行目录
- [ ] T067 收敛 `tests/fixtures/make_real_package.py`：内联 `CALL_METRIC_COLUMNS` 等原 v7 常量，既有样例包保持可生成（`test_kpi_v7_fixture` 对应新名 `test_kpi_fixtures.py`），046 两个样例包进入看护测试（固定时间戳、幂等）
- [ ] T068 [P] 更新文档：`docs/architecture.md`、`docs/data-model.md`、`docs/design/mechanisms.md`、`docs/roadmap.md`、`docs/example/real-package-structure.md`、`.specify/memory/constitution.md` 不需改；`AGENTS.md` 权威文档索引如涉及
- [ ] T069 [P] 在 `tests/contract/test_kpi_v1_contract.py` 校验 OpenAPI 与 Pydantic Schema 一致（分页默认 10、错误体结构、202+Location）
- [ ] T070 运行完整门禁：`python build.py lint && python build.py test && python build.py contract && python build.py gen-web-api && python build.py e2e && python build.py web-build && python build.py verify`，并按 quickstart.md §1–§7 逐条人工复核 SC-001~SC-011

---

## 依赖与执行顺序

### 阶段依赖

- **设置（阶段 1）**：T001 → T002/T003 可并行；T002 先于任何 API 实现
- **基础层（阶段 2）**：依赖 T002；T004–T009 可并行；完成前禁止用户故事
- **US1（阶段 3）**：依赖阶段 2；T012→T013→T014→T015→T016 串行
- **US2（阶段 4）**：依赖 US1（候选与快照存在）
- **US3（阶段 5）**：依赖 US2（单元已可创建）
- **US4（阶段 6）**：依赖 US2
- **US5（阶段 7）**：依赖阶段 2（formats/files），可与 US3/US4 并行，但最终集成测试依赖 US1 样例包
- **US6（阶段 8）**：依赖 US2（matched 单元与快照）
- **US7（阶段 9）**：依赖 US6（指标已登记）
- **US8（阶段 10）**：依赖 US7（判定需要阈值）；T057 依赖 US1 的产物目录
- **US9（阶段 11）**：依赖 US6（打标对象是指标）与 US8（结果页筛选）
- **收尾（阶段 12）**：依赖全部用户故事；T063/T064 必须在 T065 之前；T070 最后

### 每个用户故事内部

- 测试任务（先写、确认失败）→ service → API → 前端 → 集成验证
- 不得把判定逻辑写进核心调度器；所有解析/判定在 `app/services/kpi/`

### 并行机会

- 阶段 2 的 T004–T009 全部 [P]
- T018/T019、T030/T031、T035/T036、T040/T041、T045/T046、T050/T051、T058/T059 成对 [P]
- 文档任务 T039、T068 与实现并行
- E2E（T023、T056、T062）在对应故事完成后串行扩展同一文件

---

## 实现策略

### MVP 优先（US1）

1. 完成阶段 1–3：空库 → skip + 候选识别
2. `python build.py verify` + `verify-one` 独立验证
3. 再进入 US2 逐步点亮确认 → 匹配 → 指标 → 阈值 → 结果 → 标签

### 增量交付

每个故事完成即提交（Conventional Commits，中文描述），检查点运行对应测试；US8 完成后系统已可对确认过单元的包产出完整巡检结果。

## 注意事项

- T063/T064 是破坏性清理：执行前确认当前分支为实现 worktree，且 `.worktrees/` 保留在 `.gitignore`
- 真实数据保护：任何真实包只做本地只读验收，绝不进入暂存区
- 每次巡检逻辑变更检查 `rule_version`：本功能固定为 `9.0.0`，实现过程中不再变动
