# 046 效果图（合成数据）

管理界面的 8 页效果图与总览，仅使用合成数据，不含任何真实数据包内容。
对应规格见 [`../spec.md`](../spec.md) 的“设计参照”。

| 文件 | 页面 |
| --- | --- |
| `00-contact-sheet.png` | 总览 |
| `01-kpi-results-first-run.png` | 首次执行：没有已确认的单元，KPI 规则跳过并引导确认 |
| `02-unit-candidates.png` | 测量单元候选：待确认 / 已确认 / 已忽略 |
| `03-unit-confirm.png` | 确认候选：新建单元或归入已有单元，选择归属网元类型 |
| `04-measurement-units.png` | 测量单元列表（全局基础数据） |
| `05-unit-metrics.png` | 单元下的指标：仅展示 / 判定中 / 数据不可靠 |
| `06-threshold.png` | 配置阈值：方向 + 告警值 + 失败值 |
| `07-tags.png` | 标签管理 |
| `08-kpi-results.png` | 配置阈值后的 KPI 巡检结果 |

重新生成：

```bash
python3 specs/046-unit-base-data/assets/build.py      # 生成 HTML
cd web && node ../specs/046-unit-base-data/assets/shoot.mjs   # 渲染 PNG，并报告内容溢出
```

`build.py`、`shoot.mjs`、`mockup.css` 和各页 HTML 只服务于效果图，不属于产品代码。
