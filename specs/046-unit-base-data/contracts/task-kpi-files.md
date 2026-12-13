# 046 任务产物文件契约

**依据**：[data-model.md §10](../data-model.md)、[research.md](../research.md) D6/D7/D11

## 目录

```text
output/<task_id>/
├── prepared/kpi.measurement_units/
│   └── snapshot.json          # prepare 写入；冻结定义/阈值/选中周期与文件/文件归属/候选与指标登记计数
└── kpi/
    ├── summary.json           # INSPECT 写入；单元级汇总（结果页首屏、任务摘要、报告）
    └── results/<unit_code>.json  # INSPECT 写入；对象 × 指标判定，证据内嵌 worst_sample
```

## 写入与读取责任

| 阶段 | 写入者 | 写入内容 | 读取者 |
| --- | --- | --- | --- |
| PREPARE | 规则私有 prepare（worker） | `prepared/kpi.measurement_units/snapshot.json`；同时 upsert 候选、登记指标（SQLite） | INSPECT、`verify-one` 缓存校验 |
| INSPECT | 规则执行体（worker） | `kpi/results/*.json`、`kpi/summary.json`；回传 `RuleResult`（状态、指标计数、紧凑 counts） | 父进程写规则 JSON、`attach_task_summary`、报告 |
| 收尾 | 父进程 | 规则 JSON、任务摘要（挂载 `metadata.kpi_summary`）、HTML 报告 | 前端任务页、报告 |

- prepare 缓存：以规则 Python 文件内容 SHA-256 为键；命中则复用快照（= 冻结定义沿用，FR-026），不重新 upsert 候选；未命中重新冻结并刷新候选/指标登记。
- 任务重建删除整个 `output/<task_id>/`，下次执行以最新定义重新冻结。
- 任务派生数据删除路径级联删除 `prepared/kpi.measurement_units/` 与 `kpi/`，之后结果接口返回 `TASK_DATA_PURGED`。

## 解析与容错

- 文件范围：分类规则 `umf.kpi` 落到 `kpi/` 的文件，规则 `source_refs=["kpi_all"]`，`run_on_no_match=True`。
- 每个文件在快照 `files[]` 中恰有一条 `outcome`（枚举见 data-model §10）；解析异常（编码、缺周期列、列数不一致）记为 `format_error` 并写结构化日志，不中断任务。
- 读取：统一解码入口（UTF-8 / GB18030），标准库 `csv` 单次顺序读取；对象维度 = `Period(Minute)` 之前的列减去时间列与质量列；全部为空 → `__all__`。
- 周期选择：分卷 0 中按 15 → 5 → 30 → 1440 取第一个存在的周期；同周期多个文件全部读取并按采样时间合并。
- `summary.json` 必须与 `results/*.json` 同时写入；写入使用临时文件 + 原子替换，避免半截文件。
