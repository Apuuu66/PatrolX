# PatrolX 真实样例结构基准

本文档记录 `App Problem Scene` 真实样例的结构、分类落位和规则适配基准。原始示例见 `docs/example/zip.txt`。

## 基准包

- 主包：`ZZapp01BCN_app_Problem_scene_333.zip`
- 仓库内测试夹具：`tests/fixtures/sample/sample.zip`
- 本地运行输入：生成到临时目录，或复制到已忽略的 `uploads/` 后上传；运行时输入不得入库
- 生成器：`tests/fixtures/make_real_package.py`

## 原始主包结构

```text
ZZapp01BCN_app_Problem_scene_333.zip
└── ZZapp01BCN_app Problem scene_333/
    └── 333/
        └── app Problem scene/
            ├── Alarm Information/
            │   └── alarm_history_202609010101137101.zip
            ├── Basic Information/
            │   ├── LST ME.txt
            │   ├── system_info.ini
            │   └── version.ini
            ├── KPI/
            │   └── PerfResult_202609010101137101.zip
            └── Service Logs (Problem)/
                └── ServiceLog_20260901011314.zip
```

`alarm_history_*.zip` 内部只有多个告警 CSV，没有 `alarm_summary.json`。`PerfResult_*.zip` 内部都是测量单元 CSV；
展开时按压缩包成员归组统一进入 `kpi/`。当前活动普通规则为 `alarm.active_state`、`alarm.recurrence` 与
`kpi.measurement_units`：只有 `alarm/` 直属 CSV 触发两条告警规则，配置、日志、资源和话统文件仍会安全分类保留，
但不会触发对应业务的普通规则。

`Basic Information/LST ME.txt` 是网元清单，样例同时保留键值记录和真实导出的表头加数据行格式。键值记录包含 `UMF-SZ-01`、`CSP-SZ-01`（含软件版本）和 `CSP-SZ-02`（缺软件版本）；表格式记录追加 `TABLE-CSP-01`（使用补丁版本）和 `TABLE-UMF-01`（补丁版本为 `null`，回退基础版本）。文件中的网元类型可使用 `umf` / `csp` 或 `UMF` / `CSP`，解析器会把上传 `product` 与清单值统一转为大写后比较，上传值始终是唯一筛选依据。

文件头部在第一条网元记录之前携带一行执行时间，行尾格式为 `YYYY-MM-DD  HH:MM:SS`：

```text
+++    CSP/*xx*/     2026-09-01  10:00:00
```

样例生成器使用固定时间戳 `2026-09-01  10:00:00`。解析器只扫描第一条设备记录之前的头部区域，取首个行尾匹配行；该行不参与设备记录解析，文件内全部设备共用这一执行时间。时间按北京时间（UTC+8）解释并存为 UTC。

## UMF 真实目录分类基准

合成样例在既有主包内容之外加入以下 UMF 目录，用于验证配置驱动的按需分类。外层设备名、问题编号和包装目录只作为不稳定的包装层存在，不进入分类目标：

```text
Outer Device/
└── Problem 038/
    └── wrapper/
        └── UMF Problem Scene/
            ├── Basic Information About the UMF/Nested/config.ini
            ├── debugging commands/Diagnostic.JSON
            ├── Equipment Status/equipment.csv
            ├── MESH Information (Problem)/mesh.txt
            ├── System Resources/resources.txt
            ├── operation logs/OPERATIONLOG_HISTORY_20260918.CSV
            ├── MML Configurations/
            │   ├── EXP MML.txt
            │   └── EXPMML_20260918.zip
            ├── Performance Measurement Results/PerfResult_20260918.zip
            ├── MESH Application Metrics/CollectExport_20260918.zip
            ├── Service Logs (Problem)/ServiceLogs_20260918.zip
            ├── CHR Information/ServiceLogs_20260918.zip
            ├── Host Debugging Logs/DEBUG.tar.gz
            ├── Host System Logs/OS.tar.gz
            ├── collectandcheck.ini
            └── Unlisted/
                ├── custom.dat
                └── UnknownBundle.ZIP
```

### 场景根与目录匹配

`deploy/config/classify_rules.yaml` 为 UMF profile 声明 13 个场景 anchor，包括 `Basic Information About the UMF`、`Operation Logs`、`MML Configurations` 和 `Performance Measurement Results` 等。分类器扫描 `.main/` 中命中 anchor 的完整目录段，先按 anchor 父目录精确聚类，再优先选择覆盖 anchor 种类最多、命中次数最多且路径最具体的目录作为 scene root。因此即使包中只有 `Operation Logs` 和 `MML Configurations`，也能剥离设备名、问题编号和包装层。

目录段和文件名 glob 匹配不区分大小写，落位时保留来源原始大小写。`capture_root` 使用命中路径中最右侧的完整同名目录段，`{suffix}` 从该段之后开始。例如重复出现 `Basic Information About the UMF/.../basic information about the umf/Sub/Config.TXT` 时，目标为 `basic/Sub/Config.TXT`。

### UMF 目标映射

| route | 来源（scene 相对） | 动作 | category | target |
| --- | --- | --- | --- | --- |
| `umf.basic` | `Basic Information About the UMF/**` / `*` | copy | `config` | `basic/{suffix}` |
| `umf.debug` | `Debugging Commands/**` / `*` | copy | `status` | `debug/{suffix}` |
| `umf.equipment-status` | `Equipment Status/**` / `*` | copy | `status` | `status/{suffix}` |
| `umf.mesh-status` | `MESH Information (Problem)/**` / `*` | copy | `status` | `status/{suffix}` |
| `umf.system-resources` | `System Resources/**` / `*` | copy | `status` | `status/{suffix}` |
| `umf.operation-log` | `Operation Logs` / `operationlog_history_*.csv` | copy | `operation` | `operation-log/{suffix}` |
| `umf.mml-file` | `MML Configurations` / `EXP MML.txt` | copy | `config` | `mml/{suffix}` |
| `umf.mml-archive` | `MML Configurations` / `EXPMML_*.zip` | expand | `config` | `mml/{member}` |
| `umf.kpi` | `Performance Measurement Results` / `PerfResult_*.zip` | expand | `kpi` | `kpi/{member}` |
| `umf.mesh-metrics` | `MESH Application Metrics` / `CollectExport*.zip` | expand | `other` | `other/MESH Application Metrics/{archive_stem}/{member}` |
| `umf.service-logs` | `Service Logs (Problem)` / `ServiceLogs_*.zip` | select_and_decompress | `log` | `logs/{service}/{node_path}/{name_without_gz}` |
| `umf.chr` | `CHR Information` / `ServiceLogs_*.zip` | select_and_decompress | `chr` | `chr/{member}` |
| `umf.host-debug` | `Host Debugging Logs` / `DEBUG.tar.gz` | expand | `log` | `host-debug/{member}` |
| `umf.host-system` | `Host System Logs` / `OS.tar.gz` | expand | `log` | `host-system/{member}` |
| `umf.other` | `**` / `*` | fallback | `other` | `other/{suffix}` |
| `umf.ignore-outside-scene` | evidence / `**` / `*` | ignore | — | 仅写忽略审计 |

`PerfResult_*.zip` 的全部成员直接进入 `kpi/`，不按成员文件名或扩展名二次分类；真实基准为 73 个成员，合成夹具为覆盖中英文表头增加至 74 个。`CollectExport*.zip` 的 14 个 CSV 进入以归档 stem 命名的 `other/MESH Application Metrics/<archive_stem>/` 命名空间。MML ZIP 同样按单一 `expand` 路线进入 `mml/`。

Service Logs 归档使用 include/exclude 选择：13 个业务主日志和 85 个轮转 `.log.gz` 共生成 98 个 `.log`；RScheck、dblog、UFP、monitor、start/proxy、bbox 和 `LocalLogReport.csv` 均只写 ignored。CHR 归档选择 3 个 `**/*.bil.gz` 并去除一层 `.gz`，`LocalLogReport.csv` 与其他成员只写 ignored。Host Debug/System 归档展开后，把其中的 `**/*.log.gz` 解压为 `.log`，同包非日志成员仍按成员路径保留。

未声明的 `UnknownBundle.ZIP` 按 `umf.other` 原样复制，不读取或推断其成员；场景内 `collectandcheck.ini` 和未命中普通文件也按 `umf.other` 保留场景相对路径。场景根之外的 `collectandcheck.ini` 等文件命中 `umf.ignore-outside-scene`，只写忽略审计。CSP 非告警内容命中 `csp.ignore-non-alarm`，只写忽略审计，不进入工作分类现场。

这些目录后缀、文件模式和目标模板均位于部署配置中；调整真实目录时只需修改配置，不在分类器中新增 UMF 目录分支。

## 嵌套子包结构

### 告警包

```text
alarm_history_202609010101137101.zip
├── alarm_history_202609010101137101_001.csv
├── alarm_history_202609010101137101_002.csv
└── alarm_history_202609010101137101_003.csv
```

真实导出可能使用中文或英文表头；典型中文 12 列表头如下：

```text
告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息
```

列语义与现行解析映射：

| 真实列 | 解析用途 |
| --- | --- |
| `告警流水号` | 记录标识，参与跨文件重复行判定 |
| `告警ID`、`应用名称` | 生命周期的告警类型键；活动规则还会结合对象分组 |
| `应用名称` | 告警应用，不直接等同于对象 |
| `告警名称` | 展示用描述 |
| `告警级别` | 中文口径，归一化为 `CRITICAL` / `HIGH` / `MEDIUM` / `LOW` |
| `发生时间` / `清除时间` | 生命周期起止与持续时长；无时区时间按 UTC+8 解释后转 UTC |
| `清除类型`（或英文状态列 `Whether Cleared`） | 活动判据，归一化为 `Not Cleared` / `Normal Cleared` / `Reset Cleared`；未知状态审计后排除 |
| `告警重复次数` | 原始 `Repeat Times`，用于 `Σ Repeat Times` 与估算 `Σ(1 + Repeat Times)` 两个独立口径 |
| `定位信息` / `附加信息` | 按 Pod、设备、服务优先级提取对象，缺失时保留原文或标记对象未识别 |
| `事件类型`、`应用ID`、告警流水号 | 记录上下文、去重与来源追溯 |

表头、状态、严重级和对象键的中英文别名集中在 `app/inspectors/alarm/common.py`。当前已知中英文口径直接映射，
未知表头或术语进入质量统计，供后续补充权威映射；不会静默把未知值当成已知状态。

`alarm.active_state` 只以状态列 `Not Cleared` 识别活动告警，按严重级、重复量和持续时长排序；
`alarm.recurrence` 汇总全部生命周期、对象、短告警、快速复发、重复上报和 Reset 证据。两条规则都只分析
`alarm/[^/]+\.csv`，彼此独立，不读取操作日志，也不判断操作时间/非操作时间。`coverage.end_at` 是最大有效告警时间，
不是恢复时刻；`Reset Cleared` 不代表稳定恢复。

`_003.csv` 原有告警 1050–1053 继续作为固定夹具保留。合成 UMF 包还包含纯英文、纯中文、混合同任务、完全重复记录和
坏编码告警文件，用于验证两条现行规则的中英文解析、跨文件去重、单文件失败隔离和质量审计。`alarm.stat` 与
`alarm.flapping` 已下线，不再从当前包执行；静态历史夹具只用于验证既有结果的只读展示。

### 性能包

`PerfResult_*.zip` 解压落位后，`kpi/<直属文件>.csv` 由 `kpi.measurement_units` 处理。CSV 允许表头前存在元数据行；
元数据行、周期列、时间列和质量列必须按 `deploy/config/kpi_formats.yaml` 定位，不使用固定下标。
`Period(Minute)` 之后的全部列都是测量指标，列名与顺序可变化。

当前 046 代表包由 `tests/fixtures/make_real_package.py` 生成：

```text
KPI_046_Unit_Base_UMF_20261214.zip
└── kpi/
    ├── ne333_Call_Session_5_0_15_0_202612140900.csv
    ├── ne333_Call_Session_5_1_15_1_202612140900.csv
    ├── ne333_Pod_Metric_Unit_15_0_202612140900.csv
    ├── ne333_Pod_Metric_Unit_15_1_202612140900.csv
    ├── ne333_Pod_Metric_Unit_5_0_202612140900.csv
    ├── ne333_Container_Metric_Unit_5_0_202612140900.csv
    ├── ne333_Media_Metric_Unit_1440_0_202612140900.csv
    ├── ne333_Format_Error_Unit_15_0_202612140900.csv
    └── ne333_Ne_Type_Mismatch_Unit_15_0_202612140900.csv
```

空库首轮产生 4 个候选：`Call Session 5 0`、`Pod Metric Unit`、`Container Metric Unit` 和
`Media Metric Unit`。人工确认后重跑的固定验收计数是：

| 计数 | 值 | 说明 |
| --- | --- | --- |
| files_matched | 7 | Call 15/0、Pod 15/0、Pod 5/0、Container 5/0、Media 1440/0，以及 two fragment 0 文件 |
| files_other_fragment | 2 | Call 15/1、Pod 15/1 |
| files_other_period | 1 | Pod 5/0 |
| files_format_error | 1 | 缺少周期表头 |
| files_ne_type_mismatch | 1 | 文件内 NE Type 为 CSP |
| units | 4 | 四个确认后的单元 |

Pod 文件覆盖 CPU `pass/warn/fail/unreliable`、空身份对象聚合为 `__all__`，以及未配置阈值的
`Physical Memory Usage(%)` 显示 `not_judged`。中英文双语包 `KPI_046_Unit_Base_UMF_zh_20261214.zip`
保留中文元数据和时间列样例；中文表头对照当前为空，用于后续按网元类型配置。

### 日志包

以下通用 `ServiceLog_*.zip` 保留了历史样例和多节点结构。038 的 UMF 选择规则匹配的是 `Service Logs (Problem)/ServiceLogs_*.zip`，并使用上一节声明的 selection。

```text
ServiceLog_20260901011314.zip
├── CspService/
│   └── logs/
│       ├── paas-192.168.2.2/
│       │   ├── CspService.log
│       │   └── CspService_20260901011314.log.gz
│       └── paas-192.168.2.3/
│           └── CspService.log
├── UmfService/
│   └── logs/
│       ├── paas-192.168.2.2/
│       │   ├── UmfService.log
│       │   └── UmfService_20260901011314.log.gz
│       └── paas-192.168.2.3/
│           └── UmfService.log
└── UMFAcc/
    └── logs/
        ├── paas-192.168.2.2/
        │   ├── UMFAcc.log
        │   └── UMFAcc_20260901011314.log.gz
        └── paas-192.168.2.3/
            └── UMFAcc.log
```

同一服务的主备节点日志并存，用于展示多节点证据聚合。

`*.log.gz` 展开后为同名 `*.log`。

### UMF Service Logs 选择包

```text
Service Logs (Problem)/ServiceLogs_20260918.zip
├── UMFAcc/logs/node-01..07/pod-01..07/UMFAcc.log | UMFAcc_*.log.gz
├── UmfService/logs/node-01..07/pod-01..07/UmfService.log | UmfService_*.log.gz
├── CacheService/logs/node-03/pod-01/CacheService.log
├── ResourceManageService/logs/node-01..03/pod-01/ResourceManageService.log
├── UMFAcc/logs/node-01/{proxy,RScheck}/...
├── UMFAcc/logs/node-01/{rscheck_*.gz,dblog.tar.gz,UFP_*.log,UFP_MSS_2_0.zip,monitor_detect.log}
├── UmfService/logs/node-02/{UmfService_monitor.log,start/boot.log,proxy/request.log}
├── CacheService/logs/node-03/bbox.dat.txt
└── LocalLogReport.csv
```

选择后必须恰好得到：

```text
logs/UMFACC/<node_path>/<name>.log       # 42 个轮转 + 3 个主日志
logs/UMFSERVICE/<node_path>/<name>.log    # 43 个轮转 + 3 个主日志
logs/CACHESERVICE/<node_path>/CacheService.log
logs/RESOURCEMANAGESERVICE/<node_path>/ResourceManageService.log
```

总计 98 个业务主日志，其中 85 个来源为 `.log.gz`。exclude 优先于 include；未命中 include 的成员写 `member_not_selected`，带明确 exclude 的成员写稳定 reason，二者均不进入 catalog。

### CHR 与 Host 日志包

```text
CHR Information/ServiceLogs_20260918.zip
├── nodes/paas-01/health.bil.gz
├── nodes/paas-02/health_2.bil.gz
├── nodes/paas-03/health_3.bil.gz
├── nodes/paas-01/LocalLogReport.csv
└── nodes/paas-01/notes.txt

Host Debugging Logs/DEBUG.tar.gz
├── nodes/paas-01/DEBUG.log.gz
├── nodes/paas-01/README.txt
└── nodes/paas-02/DEBUG.log.gz

Host System Logs/OS.tar.gz
├── nodes/paas-01/OS.log.gz
├── nodes/paas-01/uptime.txt
└── nodes/paas-02/OS.log.gz
```

CHR 产生 3 个可读取的 `chr/*.bil`；Host Debug/System 的 4 个 `.log.gz` 分别产生 `host-debug/*.log` 和 `host-system/*.log`。Host 包中的 README/uptime 不属于 selection，但仍作为普通展开成员进入对应 host 根；如后续只关注日志，应在配置中显式改为 selection，而不是在代码内按扩展名猜测。

## PatrolX 工作现场

`.main/` 保留主包完整证据现场；`manifest.json` v5 是分类工作现场的唯一发布凭据，`catalog[]` 只列出成功落位的终态普通文件。下例只展示代表性路径：

```text
manifest.json
basic/Nested/config.ini
debug/Diagnostic.JSON
status/equipment.csv
status/mesh.txt
status/resources.txt
operation-log/OPERATIONLOG_HISTORY_20260918.CSV
mml/Config/Fragment.txt
mml/Config/Parameters.cfg
other/MESH Application Metrics/CollectExport_20260918/<14 CSV>
logs/UMFACC/<node_path>/<98 中对应日志>
chr/nodes/paas-01/health.bil
host-debug/nodes/paas-01/DEBUG.log
host-system/nodes/paas-01/OS.log
alarm/alarm_history_202609010101137101_001.csv
alarm/alarm_history_202609010101137101_002.csv
kpi/ne333_Call_Session_API_Statistics_5_0_202609020000.csv
kpi/ne333_Call_Session_API_Statistics_15_0_202609020000.csv
kpi/ne333_Call_Session_API_Statistics_30_0_202609020000.csv
kpi/ne333_Call_Session_API_Statistics_60_0_202609020000.csv
kpi/ne333_Container_Metric_Unit_5_0_202609020000.csv
kpi/ne333_Container_Metric_Unit_15_0_202609020000.csv
other/...
```

上例中的 `kpi/*` 使用真实包基准名称；合成 UMF 包使用 `PerfResult_20260918.zip` 的 74 个成员。实际 task 只会命中一个可识别场景，路径以 manifest 为准。所有 ignored、conflicts 和 failures 必须能在 manifest 中逐项追溯；目录存在但未进入 catalog 的文件不得被规则读取。

## 规则适配

| 文件 | 类别 | 当前处理 |
| --- | --- | --- |
| `alarm_history_*.csv`、`alarm/*.csv` | `alarm` | `alarm.active_state`、`alarm.recurrence`（仅直属 CSV） |
| `system_info.ini`、`version.ini` | `config` | 安全保留，不触发普通规则 |
| `LST ME.txt` | `config` | 台账解析（`site_device_lst_me`），不属于普通巡检规则 |
| `Call_Session_API_Statistics_*` | `kpi` | `kpi.measurement_units` |
| `PerfResult_*` 内 `*_Metric_Unit_*`、`Call_Session_*` | `kpi` | `kpi.measurement_units`；按单元名与格式配置识别 |
| `UmfService/*.log`、`UMFAcc/*.log`、`CspService/*.log` | `log` | 安全保留，不触发普通规则 |

台账基准（`product` 取字典 code，比较时统一转为大写）：

| 上传 `product` | 命中记录 | 归档结果 |
| --- | --- | --- |
| `umf` | `UMF-SZ-01`、`TABLE-UMF-01` | 归档 2 台设备（表格式设备回退使用 `27.0.0`） |
| `csp` | `CSP-SZ-01`、`CSP-SZ-02`、`TABLE-CSP-01` | 归档 3 台设备（`CSP-SZ-02` 版本缺失，表格式设备使用 `27.0.0.13`） |
| 其他 | 无 | `not_archived`，原因 `network_element_type_no_match` |

## 046 验收结构补充

046 合成代表性包覆盖空库候选、确认后重跑、片段/周期淘汰、格式错误、NE 不匹配、不可靠样本、空身份对象和
未配置阈值。所有路径固定时间戳、幂等生成，真实数据不进入 Git。
