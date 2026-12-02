# KPI v8 前端 Mockups（合成数据）

本目录只保存用于 T065 审阅的合成效果图，不包含真实包数据或真实运行派生物。

| 文件 | 覆盖范围 | 关键设计口径 |
| --- | --- | --- |
| [01-measurement-units.svg](01-measurement-units.svg) | 动态测量单元、启停、识别片段、影响提示 | 资源目录只描述资源本身；不建立单元与指标关系 |
| [02-task-kpi-results.svg](02-task-kpi-results.svg) | 任务 KPI 结果、TopN 聚合、下钻、证据 | 对象/指标范围来自任务快照；缺失与冲突必须可见 |
| [03-threshold-baseline.svg](03-threshold-baseline.svg) | 阈值、基线、建议、审计与草稿状态 | 无基线时按阈值判定；已发布任务不回写 |
| [04-pending-metric-governance.svg](04-pending-metric-governance.svg) | 未识别单元、新增指标、冲突与非 KPI 文件 | 任务发现不自动新增长期单元或指标绑定 |
| [05-cross-task-comparison.svg](05-cross-task-comparison.svg) | 最近 N 任务值/状态对比、清理态 | 只读保留快照；清理后返回一致清理态 |
| [06-report-kpi.svg](06-report-kpi.svg) | 报告 KPI 摘要、单元状态、证据与导出 | 报告/导出/页面行数与状态口径一致 |

## 确认记录

- 2026-12-03：已产出 6 张合成效果图。
- 2026-12-03：用户确认通过，确认回复为“继续”；确认后进入 T066/T067/T069 前端实现。
