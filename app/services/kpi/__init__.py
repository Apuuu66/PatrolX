"""KPI 测量单元基础数据领域模块。

模块按设计模式组织（research D16）：

- ``normalization``：名称/列名归一化与编码建议（纯函数）。
- ``formats``：表头与元数据对照配置的加载与校验（策略配置对象）。
- ``files``：文件名解析与文件归属状态机（``FileOutcome`` + ``excluded_reason``）。
- ``snapshot`` / ``evaluator``：prepare 冻结与 INSPECT 判定（两段式）。
- ``units`` / ``candidates`` / ``metrics`` / ``thresholds`` / ``tags`` / ``imports``：资产仓储与用例服务。
"""

from __future__ import annotations
