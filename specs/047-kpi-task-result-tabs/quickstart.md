# 047 快速验证手册

**目标**：用合成样例包走完「配置基础数据（阈值 / 关键 / 忽略）→ 运行 → 任务详情 KPI 规则详情 → 概览 → 趋势 → 刷新保持」，逐条核对 SC-001 ~ SC-012。所有数据均为合成数据，由 `tests/fixtures/make_real_package.py` 生成，不使用真实包。

## 0. 前置

```bash
python build.py install
python build.py contract          # OpenAPI 校验/导出（含 047 新路径）
python build.py gen-web-api       # 生成前端客户端
```

本功能新增一份样例包（追加进生成器，既有样例不动）：

- `KPI_047_Task_Result_Tab_UMF_20261226.zip`：UMF 网元，`kpi/` 下两个单元文件：
  - `ne331_Call_Session_5_0_15_0_202612260900.csv`：15 分钟周期，2026-12-11 00:00 → 12-20 23:45 共 960 行；含 6 个指标列（3 个待配阈值、1 个待忽略的全 0 列、2 个仅展示列）、窗口内 2 行不可靠（原因不同）、窗口外 1 行不可靠、5 天前 1 个失败周期。
  - `ne333_Media_Metric_Unit_1440_0_202612260900.csv`：1440 分钟周期，3 行，其中 1 行失败。

## 1. 准备基础数据（API 或页面）

```bash
# 1) 首次运行登记候选与指标
POST /api/v1/tasks   # 上传样例包，网元类型 UMF；等待完成（此时 KPI 规则 skip）
# 2) 确认两个候选（页面：测量单元 → 候选；或 API）
POST /api/v1/kpi/candidates/<name_norm>/confirm  {"mode":"create","unit_code":"call_session","name_en":"Call Session 5 0","network_element_types":["UMF"]}
POST /api/v1/kpi/candidates/<name_norm>/confirm  {"mode":"create","unit_code":"media_metric_unit","name_en":"Media Metric Unit","network_element_types":["UMF"]}
# 3) 重跑任务登记指标后，在「测量单元 → 指标」中：
#    Call Requests(times)        高于 800 告警 / 1000 失败，并「标记关键」
#    Call Success Rate(%)        低于 99.9 告警 / 99 失败，并「标记关键」
#    Call Failure Responses(times) 高于 0 失败
#    Unused DC Requests(times)   「忽略」
#    Media Success Rate(%)       低于 99 失败
```

忽略一个关键指标：先对 `Call Requests` 点「忽略」再「标记关键」应被拒绝（提示先恢复）；对已忽略指标点「标记关键」返回 400。

## 2. 运行并打开 KPI 规则详情

重跑任务（任务详情 → 更多操作 → 重跑全部，或 `POST /api/v1/tasks/{task_id}/rerun`）。打开任务详情：

| 检查点 | 期望 |
| --- | --- |
| 导航 | 任务详情为「统一规则结论 + 全部规则」，只有执行日志 / 设备台账 / 报告预览辅助页签；KPI 是规则列表中的 `kpi.measurement_units`，侧边栏没有 KPI 结果入口 |
| 地址栏 | 在统一规则结果点击 KPI 规则详情后 URL 为 `/tasks/{id}/rules/kpi.measurement_units`；刷新仍停留在该详情 |
| 结论条 | 第一行：整体状态 `fail`、“2 个指标失败、1 个指标告警”（Call Requests 与 Media Success Rate 失败，Call Success Rate 告警）、`失败 2 / 判定 4`、`告警 1 / 判定 4`、`判定 4 / 6`（6 = 未忽略总数）、`不可靠 2 / 192`；第二行灰字：判定范围 `2026-12-19 00:00 – 2026-12-20 23:45`、文件识别摘要 |
| 单元切换行 | 两项：Call Session（失败 1 / 告警 1）、Media Metric Unit（失败 1）；默认选中更差的单元 |
| 失败与告警 | 置顶，列出 3 条，含最差值、阈值、发生时间、所属单元；点「趋势」进入趋势并选中该指标与单元 |
| 关键指标 | 2 张卡片（Call Requests、Call Success Rate），含最近值、状态、迷你走势、最差值与时间、阈值 |
| 全部判定指标 | 4 行，默认按严重度排序；标题旁灰字“已忽略 1 个指标”；表中没有 `Unused DC Requests` |
| 仅展示指标 | 默认折叠，展开后 2 行（CPU、Memory），显示最近值 |
| 采样概况 | 默认折叠；展开后数据时间 `2026-12-19 00:00 – 2026-12-20 23:45`、周期 15、采样 192、不可靠 2（原因 2 项）；时间线 192 格，其中 2 格标为不可靠；列出 0 个不可靠判定指标 |

Media Metric Unit：判定范围为全部 3 条（不足 8 个周期时取到 8，文件只有 3 条），趋势粒度只有「原始周期」。

## 3. 趋势

| 操作 | 期望 |
| --- | --- |
| 切到「趋势」 | URL 含 `kpiView=trend`；单元与指标默认为概览中选中的单元及其最差指标 |
| 粒度 | 默认「小时」；切换「原始周期」后点数为 192；图中无数据的小时不画点（样例为连续数据，应用真实包验证空洞） |
| 聚合 | Call Requests 默认「最大值」、Call Success Rate 默认「最小值」、CPU Usage(%) 默认「最小值」、Memory Usage(MB) 默认「求和」；平均可手动选择 |
| 统计行 | 峰值、均值、最低值；判定指标显示“超出阈值 1 个周期” |
| 日健康度 | 跟随指标；Call Requests 的小时格出现 1 个红色；悬停显示该小时周期统计 |
| 按天汇总 | 两行（12-19、12-20），不随指标变化；12-20 的失败周期数为 1 |
| 说明行 | “趋势只覆盖本单元本次判定范围……” |
| 返回概览 | 单元保持；刷新页面停留在趋势视图 |

## 4. 判定窗口与重跑

- 5 天前（12-15）的 Call Requests 失败周期不在判定范围内：失败周期数为 1 而不是 2，日健康度的 12-15 没有红色。
- 在测量单元页「恢复」`Unused DC Requests` 并重跑：判定指标数仍为 4，未忽略总数变为 7，表中出现该指标（仅展示）。
- 重跑后再次打开趋势：缓存不返回旧版本（可在 `output/<task_id>/kpi/cache/` 观察文件被重建）。
- 删除任务（或触发留存清理）后打开 KPI 规则详情：显示“任务数据已清理”，不报错。

## 5. 自动化与门禁

```bash
python build.py lint
python build.py test            # 评估器窗口、去对象、关键 / 忽略、序列、API
python build.py contract && python build.py gen-web-api
python build.py e2e             # kpi-046（基础数据路径）+ kpi-047（规则详情 → 概览 → 趋势）
python build.py web-build
python build.py verify          # 本地 CLI 全流程
```

| 成功标准 | 验证方式 |
| --- | --- |
| SC-001 / SC-007 / SC-012 | E2E：任务列表 → 详情 → KPI 规则详情，断言结论条、失败与告警置顶且首屏可见 |
| SC-002 / SC-005 | 集成测试：时间线计数与直接统计源文件一致；不可靠周期标出；趋势不剔除 |
| SC-003 / SC-009 | 集成测试：10 天样例只判最近两天；3 行日文件判定范围为全部 |
| SC-004 / SC-028 | 单元测试：各聚合方式的桶值与手工汇总一致；无数据桶不出现 |
| SC-006 | 集成测试：首次计算与缓存命中的耗时断言（宽松上限） |
| SC-008 | E2E：全程 URL 断言与刷新 |
| SC-010 | 集成测试：忽略 → 判定指标数与总数减 1、趋势下拉不含；恢复后一致 |
| SC-011 | E2E：关键卡片可见且数值与判定一致 |

## 6. 真实包验收（可选，仅本地）

```bash
python tools/verify_real_package.py --package <真实包路径> --network-element-type UMF
```

运行前后核对包 SHA-256 一致；核对 `Call Session API Statistics` 的判定范围为最近两天（5 分钟周期约 576 个周期）、不可靠周期数与源文件一致。真实包及其派生数据不得进入 Git。
