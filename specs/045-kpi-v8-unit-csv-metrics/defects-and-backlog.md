# KPI 基础指标：缺陷清单与需求待办

**创建日期**：2026-12-02
**来源**：对 044（基础指标管理与结果工作台）实现与近一周修复提交的只读审阅
**状态**：已全部并入 045（2026-12-02 用户决定“都一起”）；本文档仅作缺陷登记与追溯，需求以 045 `spec.md` 为准
**关联规格**：[spec.md](spec.md)、[../044-kpi-base-management/spec.md](../044-kpi-base-management/spec.md)

本文档只做问题登记与追溯，不替代 `spec.md` / `plan.md` / `tasks.md`。“建议归属”列记录并入了 045 的哪个用户故事/FR。

## 1. 总体判断

当前基础指标在真实包上“几乎不可用”，根因不是功能数量，而是三条链路级问题：

1. **零配置走不通**：新装环境只有测量单元和标签，没有 confirmed 绑定；选择器要求 confirmed 绑定才选文件，发现只在已选文件上跑，因此永远没有候选。产品路径不存在，E2E 靠 seed 脚本直接写库绕过。
2. **对象级绑定身份让真实包不产出结果**：绑定唯一键含 `object_key`，新对象 × 指标全部变成 candidate，不进评估；呼叫单元对象键写死一个 Service Name。
3. **格式假设硬编码，靠补丁适配真实包**：近一周的 fix 全是解析层补丁（厂商前缀、列别名、容器名拆分、元数据头、绑定模式），下一个厂商版本大概率再破。

## 2. 缺陷清单

严重度：CRITICAL = 真实包基础路径不可用；HIGH = 影响结果可信度或可维护性；MEDIUM = 功能缺口；LOW = 文档/一致性。

| ID | 严重度 | 现象 | 证据 | 影响 | 建议归属 |
|---|---|---|---|---|---|
| D1 | CRITICAL | 开箱无 confirmed 绑定；无 UI 或导入路径创建绑定；形成“无绑定→不选文件→不发现→无候选”死锁 | `app/models/db.py:236`（只种单元/标签）、`app/services/kpi_v7/selector.py:96`（无 confirmed 绑定即跳过）、`app/services/kpi_v7/discovery.py:270`（候选只能由发现产生）、`app/services/kpi_v7/imports.py`（导入不建绑定）、`web/e2e/seed_kpi_v7_config.py`（E2E 直写 DB） | Pod/Container 在真实环境零产出；测试通过不代表产品可用 | 045：文件选择不再依赖已确认绑定（FR-011），绑定由任务 CSV 表头派生（FR-022），零配置路径见 US1/SC-010 |
| D2 | CRITICAL | 绑定身份含 `object_key`；新对象 × 指标全部 candidate、不评估；呼叫单元 `CALL_OBJECT_KEY` 写死 | `discovery.py:258`、`call_metrics.py:22`、`config_snapshot.py:249` | 每个新任务产生大量待确认项，真实包结果页为空或大量 pending | 045（绑定身份改为 `unit + source_column_key`，且不再逐条确认，只允许忽略） |
| D3 | HIGH | 格式假设硬编码：`{"POD": "Pod Name"}` 别名 dict、容器名 `rpartition("_")`、元数据行只跳过 ASCII 冒号、三个单元写进正则 | `parser.py:253-290`、`selector.py:27`、`discovery.py:44` | 每个厂商/版本差异都要发版修代码；容器名含下划线时对象身份可能错 | 045（发现阶段重做）+ F10 |
| D4 | HIGH | 单元固定 3 个：DB CHECK 约束、正则、前端文案三处硬编码；加一个单元要重建表 | `db.py:687-700`、`db.py:289-326`（重建表逻辑）、`MeasurementUnitsPage.tsx:499` | 单元扩展成本高，与 045“动态单元”目标冲突 | 045 |
| D5 | HIGH | 判定口径写死且过粗：成功率 <100% 即需处理、失败数 >0 即需处理；仅 CPU 有基线；无阈值、无持续时长、无严重级 | `evaluator.py:1-13`、`evaluator.py:206-212`、`evaluator.py:330-360` | 真实包要么刷屏，要么全是 `no_baseline` | 新 spec（F2） |
| D6 | MEDIUM | 代码按列名猜主行为（含 "cpu" → cpu_guard），UI 却声明“不会根据名称相似度猜测”；新发现 CPU 列直接 `no_baseline` | `discovery.py:92-101`、`MetricsLabelsPage.tsx:277` | 文案与行为不一致；discovered 指标状态不可预期 | 045（FR-019 默认 display_only）+ 删除名称猜测 |
| D7 | MEDIUM | 只有 1440m 的包被 `no_supported_period` 跳过；只读分卷 0 | `config_snapshot.py:37-39`、`selector.py:131` | 日粒度导出的包无法巡检 | 新 spec（F7） |
| D8 | MEDIUM | 只认 `utf-8-sig`，GBK 中文包整文件 `invalid_encoding` | `parser.py:238` | 中文导出包整体不可读 | 045 / F10 |
| D9 | MEDIUM | 业务预置写在 Python（32 个呼叫列、4 个标签），升级需发版；`deploy/config` 无 KPI 预置文件 | `call_metrics.py`、`db.py:245` | 新局点/新列不能靠配置解决 | 新 spec（F4），可与 045 资源目录合并 |
| D10 | MEDIUM | KPI 结果不进 HTML 报告，也无导出 | `app/reports/*`、`app/services/report.py` 无 kpi 引用 | 离线巡检交付物缺 KPI 章节 | 新 spec（F8） |
| D11 | LOW | 文档状态漂移：025/026 标“已实现”，044 已退役旧 KPI 链路 | `specs/025-kpi-cross-task-trend/spec.md`、`specs/026-kpi-device-version-compare/spec.md`、`044/legacy-cleanup-allowlist.json` | 读者误判能力现状 | 小改动（文档） |
| D12 | HIGH（流程） | 自动化全部基于合成 fixture；真实包验证无脚本、无记录、无 SHA 前后核对 | 全部 `tests/test_kpi_v7_*`、`tests/fixtures/make_real_package.py` | 无法证明“真实包可用”；AGENTS 的 SHA 要求没有工具支撑 | 小改动 / 工装（F1） |

## 3. 需求待办

| ID | 需求 | 解决的缺陷 | 验收口径 |
|---|---|---|---|
| F1 | 真实包验收工装：隔离输入/输出/DB → 记录包 SHA-256 → 跑 `verify` → 导出结果摘要（单元/指标/对象/需处理/跳过原因/耗时）→ 与黄金期望 diff → 复核 SHA | D12 | 脚本对任一真实包可重复运行；运行前后 SHA 一致；摘要可直接贴进验收记录；真实数据不进 Git |
| F2 | 可配置阈值与严重级：按单元/指标（可选对象模式）配置成功率阈值、失败数阈值、连续 N 点 / 持续 M 分钟、`warn`/`fail` 两级，映射规则 pass/warn/fail | D5 | 真实包上“需处理”数量可由配置控制；每条结果带阈值来源与判定窗口；默认值不改变现有 CPU 行为 |
| F3 | 基线扩展到成功率/失败数/内存，并支持“从最近 N 个任务 P95/P99 建议基线值”一键采纳 | D5 | 非_cpu 行为有基线状态；建议值可追溯到来源任务；采纳走审计 |
| F4 | 预置配置外置到 `deploy/config/kpi_presets.yaml`（单元/指标/标签/阈值，**不含**单元—指标关系），启动幂等加载 | D9、D4 | 改配置不发版即可新增单元/指标；加载幂等；与资源目录导入不冲突 |
| F5 | 对象聚合 / Top N 视图：按 namespace / 服务 / 节点聚合，默认只看最差 N 个对象，再下钻 | 044 结果页平铺 | 首屏行数有上限；排序稳定；下钻到对象明细 |
| F6 | 数据质量面板：按单元汇总无效值、非 Reliable、非空 Cause、无效时间、缺失列 | 044 已算未展示 | 任务级质量表可见；计数与 `data_quality` 一致 |
| F7 | 周期与分卷自适应：支持仅 1440m 的日粒度包（降级并标注）、多分卷合并策略可配置 | D7 | 仅 1440m 的包产出结果并标注降级；策略变更进配置快照 |
| F8 | KPI 章节进 HTML 报告 + 结果 CSV/Excel 导出 | D10 | 报告含需处理摘要与证据链接；导出与页面一致 |
| F9 | 轻量跨任务对比：基于 v7 文件快照做“同对象同指标最近 N 个任务对比”，不回 DB | 025/026 退役后的能力缺口 | 不新增长期表；任务清理后对比入口返回一致状态 |
| F10 | 解析鲁棒性：GB18030 回退、表头按列名定位、元数据行支持全角冒号与中文键名、去掉容器名 `rpartition` | D3、D8 | 合成样例覆盖中文导出与全角冒号；编码回退有稳定状态 |

## 4. 与 045 的关系（已并入）

- 2026-12-02 用户决定：本清单（D1–D12、F1–F10）全部并入 045 `spec.md`，不新开 spec。
- 并入后的 045 以“资源只描述资源本身、单元—指标关系由任务 CSV 表头派生、文件选择不依赖已确认绑定”为核心模型，见 045 的“对 044 的变更”表与 FR-011/FR-022/FR-023。
- 045 中以 Assumptions 形式给出的默认值（基线模型、导入原子性与预览、v7 配置不迁移但可导出、读范围、片段派生）仍需在 clarify 阶段确认；资源 ID 前缀已由用户确认为真实导出格式 `MU_` / `ME_` / `UNIT_`（单下划线，如 `ME_211`）。

## 5. 建议顺序（供 plan/tasks 排序参考）

1. F1 真实包验收工装 —— 没有它，045 做完也无法证明“能用了”。
2. 045（先补 C1–C5）—— 解决 D1、D2、D4 三个根因。
3. F4 + F2 —— 配置与阈值不再写死，真实包不再刷屏。
4. F3、F6、F10 随 045 或紧随其后；F5、F7、F8、F9 按业务优先级排。
