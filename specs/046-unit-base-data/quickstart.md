# 046 快速验证手册

**目标**：在全新环境（数据库中没有任何测量单元）下，用合成样例包走完「识别候选 → 确认 → 重跑 → 配置阈值 → 查看结果」的完整路径，并逐条核对 SC-001 ~ SC-011。所有数据均为合成数据，由 `tests/fixtures/make_real_package.py` 生成，不使用真实包。

## 0. 前置

```bash
python build.py install
python build.py contract          # OpenAPI 校验/导出
python build.py gen-web-api       # 生成前端客户端
```

本功能需要新增一份样例包（追加进生成器，既有样例不动）：

- `KPI_046_Unit_Base_UMF_20261214.zip`：UMF 网元；`kpi/` 下包含
  - `ne331_Call_Session_5_0_15_0_<ts>.csv`、`ne331_Call_Session_5_1_15_0_<ts>.csv`（5_1 应被忽略）；
  - `ne333_Pod_Metric_Unit_15_0_<ts>.csv` + `_15_1_`（分卷 1 只计数）+ `_5_0_`（应选 15）；
  - `ne333_Container_Metric_Unit_5_0_<ts>.csv`（无 15 → 选 5）；
  - `ne333_Media_Metric_Unit_1440_0_<ts>.csv`；
  - 表头不含 `Period(Minute)` 的格式错误文件一个；
  - 文件内 `NE Type` 为 `CSP` 的文件一个；
  - 一个 `Reliability` 列含不可靠标记、一个对象维度全空的 `__all__` 行。
- 中文变体 `KPI_046_Unit_Base_UMF_zh_20261214.zip`：表头为中文（`周期(分钟)`、`测量单元名称` 等），其余相同；用于 SC-006（先在 `kpi_formats.yaml` 的 `zh` 列表填入中文对照，再执行）。

## 1. 全新环境识别（SC-001、SC-002、SC-004、SC-008）

```bash
rm -rf local_run/046 && mkdir -p local_run/046/uploads
cp <生成的 KPI_046_Unit_Base_UMF_20261214.zip> local_run/046/uploads/
python build.py verify   # 或通过 API：POST /api/v1/tasks（网元类型 UMF）
```

期望：

| 检查点 | 期望 |
| --- | --- |
| KPI 规则状态 | `skip`，`skip_reason` 说明「没有可巡检的测量单元」；绝不出现 `pass` |
| 候选 | `GET /api/v1/kpi/candidates?status=pending` 恰好 4 条：Call Session（5_0 与 5_1 文件名推导到同一单元名 → 同一候选）、Pod Metric Unit、Container Metric Unit、Media Metric Unit |
| 文件归属 | `GET /api/v1/kpi/tasks/{task_id}/result/files` 每个文件恰有一个 `outcome`；`files_ne_type_mismatch=1`、`files_format_error=1`、`files_other_fragment=2`、`files_other_period=1`，总数等于 `kpi/` 下文件数 |
| 同包再跑 4 次 | 候选仍为 4 条，`occurrence_count` 累加，不新增记录 |

## 2. 确认候选（SC-003、SC-005）

在「测量单元 → 候选」页签逐条「确认新建」（接受建议编码），或：

```bash
POST /api/v1/kpi/candidates/<name_norm>/confirm
{"mode":"create","unit_code":"call_session","name_en":"Call Session","network_element_types":["UMF"]}
```

然后重跑任务（任务详情 → 重建，或重新创建任务）。期望：

- 4 个单元全部 `matched`，选中周期分别为 15 / 15 / 5 / 1440（`summary.json` 中 `period_minutes`）；
- `GET /api/v1/kpi/units/<unit_id>/metrics` 中每个单元的指标数 = 其选中文件 `Period(Minute)` 之后的列数（Call Session 只统计 5_0 文件）；结果页显示「本次新登记指标 N 个」；
- 结果页对象列表中没有空对象键；`__all__` 行显示为整体对象。

## 3. 阈值与判定（SC-009、SC-010、FR-043~048）

在单元详情的指标表中，为 `CPU Usage(%)` 设置「高于 90 告警 / 95 失败」，保存后重跑任务。期望：

- 样例中 94.80 的对象为 `warn`，95.60 的对象为 `fail`，单元状态 `fail`；
- 未配置阈值的指标显示数值 +「未判定」，不出现「缺失」；
- 不可靠行被标记且不计入判定；全不可靠的对象显示「数据不可靠」；
- 点开告警可看到来源文件、对象、采样时间、数值与所用阈值；
- `GET /api/v1/kpi/metrics/<metric_id>/threshold-audits` 有 1 条记录；修改阈值后再跑，任务使用新冻结值，而旧任务结果不变。

## 4. 资源目录导入（SC-007、FR-011~013）

准备 CSV：

```csv
unit_code,name_en,name_zh,network_element_types,aliases
pod_metric_unit,Pod Metric Unit,Pod 指标单元,UMF|CSP,Pod Unit
```

- `POST /api/v1/kpi/imports/units?mode=preview` → 200，`counts.updated=1`，数据库未变；
- 追加一行 `other_code,Pod Metric Unit,,UMF`（同码不同名/不同码同名）→ `mode=commit` 返回 400 `KPI_IMPORT_CONFLICT`，`kpi_units` 行数与导入前一致；
- 去掉冲突行后 `commit` → 202 + Location，事件 `status=ok`，单元 `network_element_types=[UMF,CSP]`，`revision+1`，别名生效。

## 5. 标签（SC-011）

- 全新库打开「标签管理」：4 个预置标签，名称/颜色/顺序与 spec 假设一致；预置标签无删除按钮。
- 新建标签、修改颜色、停用/启用；给两个指标打「团队关注」标签，结果页按标签筛选只剩这两个指标；删除自建标签成功，删除预置返回 409。

## 6. 中文包（SC-006）

在 `deploy/config/kpi_formats.yaml` 的 `zh` 列表填入中文列名（如 `周期(分钟)`、`测量单元名称`、`测量开始时间`、`测量结束时间`、`可靠度`），重启服务，执行中文样例包：所有文件识别结果与英文包一致，未修改任何 Python 代码。

## 7. 自动化与门禁

```bash
python build.py lint
python build.py test            # 含单元/集成/契约测试与样例包看护测试
python build.py contract && python build.py gen-web-api
python build.py e2e             # 测量单元页、候选确认、阈值设置、结果页完整路径
python build.py web-build
python build.py verify          # 本地 CLI 全流程，与 API 结果一致
```

| 成功标准 | 验证方式 |
| --- | --- |
| SC-001 / SC-002 | 集成测试：空库跑样例包，断言规则 `skip`、候选 4 条、文件计数；重复 5 次候选不变 |
| SC-003 / SC-008 | 集成测试：确认后重跑，断言每个单元周期与指标登记数 |
| SC-004 | 集成测试：所有结果对象键非空 |
| SC-005 / SC-009 | E2E：候选列表 → 确认 → 单元可用；指标表 → 设置阈值 ≤ 3 步 |
| SC-006 | 集成测试：中文样例包 + 中文对照配置 |
| SC-007 | API 测试：冲突导入不写入 |
| SC-010 | E2E + 集成：结果页状态文案 |
| SC-011 | 前端单元测试 + E2E：预置标签可见 |

## 8. 真实包验收（可选，仅本地）

```bash
python tools/verify_real_package.py --package <真实包路径> --network-element-type <类型>
```

运行前后核对包 SHA-256 一致；输出候选数、各类归属文件数、每单元选中周期与指标登记数、判定汇总。真实包及其任何派生数据不得进入 Git。
