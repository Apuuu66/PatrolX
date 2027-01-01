"""构造贴近真实 App Problem Scene 的样例压缩包。

真实结构参考 docs/example/zip.txt；所有成员使用固定时间戳，保证重复生成内容稳定。
样例覆盖 UMF/CSP 两类网元、多服务多节点日志、多严重级告警和多实例 KPI，用于展示巡检效果。
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
import struct
import tarfile
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

CALL_METRIC_COLUMNS: tuple[str, ...] = (
    "Number of Media Resource Creation Requests(times)",
    "Number of Success Responses to Media Resource Creation Requests(times)",
    "Number of Failure Responses to Media Resource Creation Requests(times)",
    "Number of Media Resource Modification Requests(times)",
    "Number of Success Responses to Media Resource Modification Requests(times)",
    "Number of Failure Responses to Media Resource Modification Requests(times)",
    "Number of Media Resource Deletion Requests(times)",
    "Number of Success Responses to Media Resource Deletion Requests(times)",
    "Number of Failure Responses to Media Resource Deletion Requests(times)",
    "Number of Audio/Video Termination Resource Update Requests(times)",
    "Number of Success Responses to Audio/Video Termination Resource Update Requests(times)",
    "Number of Failure Responses to Audio/Video Termination Resource Update Requests(times)",
    "Number of Requests for Setting Associations Between Audio and Video Stream Resources(times)",
    "Number of Success Responses to Requests for Setting Associations Between Audio and Video Stream Resources(times)",
    "Number of Failure Responses to Requests for Setting Associations Between Audio and Video Stream Resources(times)",
    "Number of Data Channel Resource Update Requests(times)",
    "Number of Success Responses to Data Channel Resource Update Requests(times)",
    "Number of Failure Responses to Data Channel Resource Update Requests(times)",
    "Number of Requests for Querying Media Resource Status(times)",
    "Number of Success Responses to Requests for Querying Media Resource Status(times)",
    "Number of Failure Responses to Requests for Querying Media Resource Status(times)",
    "Number of DC Channel Creation Requests(times)",
    "Number of Success Responses to DC Channel Creation Requests(times)",
    "Number of Failure Responses to DC Channel Creation Requests(times)",
    "Number of BDC Stream Creation Requests(times)",
    "Number of Success Responses to BDC Stream Creation Requests(times)",
    "Number of Failure Responses to BDC Stream Creation Requests(times)",
    "Number of ADC Stream Creation Requests(times)",
    "Number of Success Responses to ADC Stream Creation Requests(times)",
    "Number of Failure Responses to ADC Stream Creation Requests(times)",
    "Media Resource Creation Success Rate(%)",
    "DC Resource Update Success Rate(%)",
)


PACKAGE_NAME = "ZZapp01BCN_app_Problem_scene_333.zip"
NO_KPI_PACKAGE_NAME = "ZZapp01BCN_app_Problem_scene_333_without_kpi.zip"
REPRESENTATIVE_KPI_PACKAGE_NAME = "ZZapp01BCN_app_Problem_scene_333_representative_kpi.zip"
BASE = "ZZapp01BCN_app Problem scene_333/333/app Problem scene"
UMF_SCENE_ROOT = "Outer Device/Problem 038/wrapper/UMF Problem Scene"
FIXED_DATE = (2026, 9, 18, 9, 0, 0)

# 网元类型取值来自 product 字典 code；台账筛选会先把上传值和清单值统一转为大写。
NETWORK_ELEMENT_TYPE_UMF = "umf"
NETWORK_ELEMENT_TYPE_CSP = "csp"

LST_ME_EXECUTION_TIME = "2026-09-01  10:00:00"

LST_ME_TXT = (
    f"+++    CSP/*xx*/     {LST_ME_EXECUTION_TIME}\n"
    "%%LST ME:;%%\n"
    "RETCODE = 0  操作成功\n"
    "\n"
    "查询结果\n"
    "--------\n"
    "网元名称: UMF-SZ-01\n"
    f"网元类型: {NETWORK_ELEMENT_TYPE_UMF}\n"
    "软件版本: UMF V100R003C10SPC200\n"
    "\n"
    "网元名称: CSP-SZ-01\n"
    f"网元类型: {NETWORK_ELEMENT_TYPE_CSP}\n"
    "软件版本: CSP V200R001C10SPC100\n"
    "\n"
    "网元名称: CSP-SZ-02\n"
    f"网元类型: {NETWORK_ELEMENT_TYPE_CSP}\n"
    "\n"
    "(结果个数 = 3)\n"
    "---    END\n"
    "\n"
    "Domain ID  Subnet ID  ME ID  ME name       ME type  ME version  ME vendor  ME user-defined state  "
    "Location name  ME lock status  ME Country(Region) Code  ME Interface ID  ME Language  ME patch version  "
    "ME mode          Architecture Type\n"
    "1          0          0      TABLE-CSP-01  CSP      27.0.0      HUAWEI     Normal                 "
    "null           Unlocked        NULL                     CSPEdge27.0.0.13  ENG          27.0.0.13         "
    "All-in-one mode  ARM\n"
    "1          0          1      TABLE-UMF-01  umf      27.0.0      HUAWEI     Normal                 "
    "null           Unlocked        NULL                     UMF27.0.0.16      ENG          null              "
    "All-in-one mode  ARM\n"
    "(Number of results = 2)\n"
    "---    END\n"
)

# 告警 CSV 表头与真实 App Problem Scene 导出一致（《告警流水号》12 列）：
# 告警流水号、应用ID、应用名称、告警ID、告警名称、告警级别、
# 发生时间、清除时间、清除类型、事件类型、告警重复次数、定位信息。
# 告警级别为中文口径（紧急/严重/重要/次要），解析侧归一化为 CRITICAL/HIGH/MEDIUM/LOW。
ALARM_CSV_001 = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
    "1001,9001,CSP核心服务,1001,数据库连接池耗尽,紧急,2026-09-01 10:00:01,,,通信告警,1,paas-192.168.2.2\n"
    "1002,9002,UMF核心服务,1002,SCTP链路中断,严重,2026-09-01 10:00:04,2026-09-01 10:00:30,自动清除,通信告警,1,"
    "umf-node-01\n"
    "1003,9002,UMF核心服务,1003,CPU使用率偏高,重要,2026-09-01 10:02:11,,,性能告警,1,pod-umf-1\n"
    "1004,9002,UMF核心服务,1004,认证失败次数激增,严重,2026-09-01 10:03:21,2026-09-01 10:12:00,手动清除,安全告警,1,"
    "umf-node-01\n"
    "1005,9002,UMF核心服务,1005,磁盘使用率偏高,次要,2026-09-01 10:04:35,,,性能告警,1,pod-umf-2\n"
    "1006,9001,CSP核心服务,1006,服务不可用,紧急,2026-09-01 10:05:02,2026-09-01 10:20:00,手动清除,业务告警,1,"
    "csp-node-01\n"
    "1007,9002,UMF核心服务,1007,内存使用率偏高,重要,2026-09-01 10:06:47,,,性能告警,1,csp-node-01\n"
)
ALARM_CSV_002 = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
    "1008,9001,CSP核心服务,1008,SCTP链路中断,严重,2026-09-01 10:09:12,,,通信告警,1,csp-node-01\n"
    "1009,9001,CSP核心服务,1009,容器重启次数偏高,严重,2026-09-01 10:11:33,2026-09-01 10:24:10,自动清除,进程告警,1,"
    "pod-csp-1\n"
    "1010,9001,CSP核心服务,1010,文件句柄使用率偏高,次要,2026-09-01 10:13:20,2026-09-01 10:31:05,自动清除,性能告警,"
    "1,pod-csp-2\n"
    "1011,9002,UMF核心服务,1011,数据库连接池耗尽,紧急,2026-09-01 10:15:08,,,通信告警,1,umf-node-02\n"
    "1012,9002,UMF核心服务,1012,许可证即将过期,严重,2026-09-01 10:17:41,,,许可告警,1,umf-node-02\n"
    "1013,9002,UMF核心服务,1013,消息队列积压,重要,2026-09-01 10:19:55,,,性能告警,1,pod-umf-3\n"
)

# 030 告警闪断样例：未清除反复、已清除反复、操作窗跨界的窗口外再现、观察窗不足与稳定恢复。
# 行序固定：1050×2（文件行 2–3）、1051×3（行 4–6）、1052×3（行 7–9）、1053×1（行 10）。
ALARM_CSV_003 = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
    "2001,9002,UMF核心服务,1050,操作窗内出现后窗口外再现,重要,2026-09-02 00:30:00,2026-09-02 00:45:00,自动清除,"
    "性能告警,2,pod-umf-9\n"
    "2002,9002,UMF核心服务,1050,操作窗内出现后窗口外再现,重要,2026-09-02 02:30:00,2026-09-02 02:40:00,自动清除,"
    "性能告警,2,pod-umf-9\n"
    "2003,9002,UMF核心服务,1051,未清除且反复,紧急,2026-09-02 00:10:00,,,通信告警,3,pod-umf-9\n"
    "2004,9002,UMF核心服务,1051,未清除且反复,紧急,2026-09-02 00:40:00,,,通信告警,3,pod-umf-9\n"
    "2005,9002,UMF核心服务,1051,未清除且反复,紧急,2026-09-02 01:00:00,,,通信告警,3,pod-umf-9\n"
    "2006,9002,UMF核心服务,1052,清除后反复闪断,严重,2026-09-02 11:00:00,2026-09-02 11:10:00,自动清除,通信告警,3,"
    "pod-umf-9\n"
    "2007,9002,UMF核心服务,1052,清除后反复闪断,严重,2026-09-02 11:30:00,2026-09-02 11:40:00,自动清除,通信告警,3,"
    "pod-umf-9\n"
    "2008,9002,UMF核心服务,1052,清除后反复闪断,严重,2026-09-02 11:50:00,2026-09-02 12:00:00,自动清除,通信告警,3,"
    "pod-umf-9\n"
    "2009,9002,UMF核心服务,1053,清除后观察窗不足,重要,2026-09-02 12:00:00,2026-09-02 12:05:30,自动清除,通信告警,1,"
    "pod-umf-9\n"
)

# 039 中英文、混合表头、重复、坏记录和编码失败样例。全部使用固定时间戳。
ALARM_ENGLISH_CSV = (
    "Serial No.,App Name,Alarm ID,Alarm Name,Alarm Severity,Raised Time,Cleared Time,"
    "Whether Cleared,Repeat Times,Location Info,Additional Information\n"
    "4001,CSP Core,7001,Active database pool exhausted,Critical,2026-09-18 09:00:00,,Not Cleared,9,"
    "Pod Name=pod-active; Located Device=node-a,Service Name=db\n"
    "4002,CSP Core,7002,Short network reset,Major,2026-09-18 09:05:00,2026-09-18 09:07:00,"
    "Normal Cleared,0,Located Device=node-b,\n"
    "4003,CSP Core,7003,Repeated authentication failure,High,2026-09-18 09:10:00,,"
    "Not Cleared,5,Pod Name=pod-active,\n"
    "4003,CSP Core,7003,Repeated authentication failure,High,2026-09-18 09:10:00,,"
    "Not Cleared,5,Pod Name=pod-active,\n"
    "4004,CSP Core,7004,Reset without stable recovery,Medium,2026-09-18 09:20:00,2026-09-18 09:21:00,"
    "Reset Cleared,1,,\n"
    "4005,CSP Core,7005,Bad raised time,Minor,not-a-time,,Not Cleared,0,Located Device=node-c,\n"
)

ALARM_CHINESE_CSV = (
    "告警流水号,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,告警重复次数,定位信息,附加信息\n"
    "4101,核心服务,7101,活动数据库连接池耗尽,紧急,2026-09-18 09:00:00,,未清除,9,"
    "Pod Name=pod-active,\n"
    "4102,核心服务,7102,短时链路闪断,严重,2026-09-18 09:05:00,2026-09-18 09:07:00,正常清除,0,节点B,\n"
    "4103,核心服务,7103,多次认证失败,重要,2026-09-18 09:10:00,,未清除,5,Pod Name=pod-active,\n"
    "4104,核心服务,7104,重置后未稳定恢复,次要,2026-09-18 09:20:00,2026-09-18 09:21:00,重置清除,1,,\n"
)

ALARM_MIXED_CSV = (
    "Serial No.,应用名称,Alarm ID,告警名称,Alarm Severity,发生时间,Cleared Time,Whether Cleared,"
    "Repeat Times,定位信息,Additional Information\n"
    "4201,混合应用,7201,混合严重告警,严重,2026-09-18T09:00:00Z,2026-09-18T09:01:00Z,"
    "Normal Cleared,2,定位设备=node-mixed,\n"
    "4202,混合应用,7202,混合未知级别,提示,2026-09-18 09:02:00,,未清除,0,Located Device=node-mixed,\n"
)

ALARM_BAD_ENCODING_BYTES = b"\xff\xfe\x00broken alarm fixture"

# 90 天统计窗口样例：数据末刻在 2026-09-18，窗口起点约 2026-06-20。
# 7301 横跨窗口内外（窗口外 1 条只计数、窗口内 1 条参与分析），7302 整体在窗口外。
ALARM_LOOKBACK_CSV = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
    "4301,9002,UMF核心服务,7301,窗口内外横跨告警,严重,2026-06-01 08:00:00,2026-06-01 08:05:00,重置清除,通信告警,3,"
    "pod-umf-window\n"
    "4302,9002,UMF核心服务,7301,窗口内外横跨告警,严重,2026-09-10 08:00:00,,未清除,通信告警,1,pod-umf-window\n"
    "4303,9002,UMF核心服务,7302,窗口外陈年告警,重要,2026-06-10 08:00:00,2026-06-10 08:30:00,自动清除,性能告警,9,"
    "pod-umf-window\n"
)

# US2 告警边界样例使用固定内容，便于后续断言生效路线、空文件/零记录保留和局部损坏隔离。
UMF_ALARM_HEADER = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
)
UMF_ALARM_BOUNDARY_CSV = UMF_ALARM_HEADER + (
    "3001,9002,UMF核心服务,3001,UMF目录边界告警,重要,2026-09-18 09:00:00,,,通信告警,1,pod-umf-boundary\n"
)
CSP_ALARM_PRIMARY_CSV = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
    "3101,9001,CSP核心服务,3101,CSP目录告警,紧急,2026-09-18 09:01:00,,,通信告警,1,pod-csp-primary\n"
)
CSP_ALARM_WITHOUT_PROBLEMS_CSV = (
    "告警流水号,应用ID,应用名称,告警ID,告警名称,告警级别,发生时间,清除时间,清除类型,事件类型,告警重复次数,定位信息\n"
)

KPI_HEADER = (
    "服务名,实例,测量开始时间,测量结束时间,周期(分钟),"
    "呼叫请求次数,呼叫请求成功次数,呼叫请求失败次数,呼叫成功率,呼叫失败率,统计峰值,最大并发"
)
KPI_HEADER_EN = (
    "Service Name,Instance,Reliability,Cause,StarTime,EndTime,Period(Minute),"
    "Call Requests,Successful Call Requests,Failed Call Requests,Call Success Rate,"
    "Call Failure Rate,Peak Value,Max Concurrency,"
    "Number of Media Resource Creation Requests(times),"
    "Number of Data Channel Resource Update Requests(times),"
    "Media Resource Creation Success Rate(%),DC Resource Update Success Rate(%),"
    "Media Resource Creation Requests Success Rate(%),"
    "Data Channel Resource Update Requests Success Rate(%)"
)

# 服务 / 实例组合：UMF 与 CSP 各一台主用节点，外加一台 UMF 备用接入节点。
CALL_INSTANCES = [
    ("UMF-Core", "umf-node-01", 1.00, 1.05),
    ("UMF-Access", "umf-node-02", 1.22, 0.82),
    ("CSP-Core", "csp-node-01", 0.86, 0.70),
]

CONTAINER_INSTANCES = [
    ("UMF-Core", "umf-node-01", "86.40,92.10,91.20,94.80"),
    ("UMF-Access", "umf-node-02", "42.10,55.30,48.60,62.40"),
    ("CSP-Core", "csp-node-01", "88.90,95.60,87.30,91.50"),
]


KPI_DAILY_HEALTH_PACKAGE_NAME = "KPI_Daily_Health_20_Metrics_20261105.zip"
KPI_DAILY_HEALTH_FIXED_DATE = (2026, 11, 5, 10, 0, 0)
KPI_V6_WORKBENCH_PACKAGE_NAMES = {
    "UMF": "KPI_V6_Workbench_20_Base_UMF_20261105.zip",
    "CSP": "KPI_V6_Workbench_20_Base_CSP_20261105.zip",
}
KPI_V6_LOG_SUPPLEMENT_PACKAGE_NAME = "KPI_V6_Log_Supplement_20261105.zip"
KPI_V6_WORKBENCH_MANIFEST_PATH = "KPI/v6-workbench-fixture-manifest.json"
KPI_V8_BOUNDARY_PACKAGE_NAME = "KPI_V8_Boundary_20261203.zip"
KPI_046_UNIT_BASE_PACKAGE_NAME = "KPI_046_Unit_Base_UMF_20261214.zip"
KPI_046_UNIT_BASE_ZH_PACKAGE_NAME = "KPI_046_Unit_Base_UMF_zh_20261214.zip"
KPI_046_UNIT_BASE_DATE = (2026, 12, 14)
KPI_047_TASK_RESULT_PACKAGE_NAME = "KPI_047_Task_Result_Tab_UMF_20261226.zip"
KPI_047_TASK_RESULT_DATE = (2026, 12, 26)


def _kpi_046_unit_base_members(*, zh: bool = False) -> dict[str, bytes]:
    """生成 046 测量单元识别与判定的代表性合成 KPI 包。"""
    start = "2026-12-14 09:00:00"
    end = "2026-12-14 09:15:00"
    timestamp = "202612140900"

    def name(stem: str, period: int, fragment: int) -> str:
        return f"ne333_{stem}_{period}_{fragment}_{timestamp}.csv"

    if zh:
        unit_line = "测量单元名称：{unit}"
        ne_line = "网元类型：{ne}"
        period_header = "周期(分钟)"
        reliability = "可靠性"
        cause = "原因"
    else:
        unit_line = 'Measurement Unit Name:"{unit}"'
        ne_line = "NE Type:{ne}"
        period_header = "Period(Minute)"
        reliability = "Reliability"
        cause = "Cause"

    def meta(unit: str, ne: str = "UMF") -> str:
        lines = []
        if ne:
            lines.append(ne_line.format(ne=ne))
        lines.append(unit_line.format(unit=unit))
        return "\n".join(lines) + "\n"

    call_header = (
        f"Service,Instance,StarTime,EndTime,{period_header},{reliability},{cause},Call Requests,Call Success Rate(%)"
    )
    call_row = "service-a,inst-a," + start + "," + end + ",15,Reliable,,1200,99.90"
    pod_header = (
        f"Pod Name,Node Name,StarTime,EndTime,{period_header},{reliability},{cause},"
        "CPU Usage(%),Physical Memory Usage(%)"
    )
    pod_rows = "\n".join(
        [
            "pod-a,node-a," + start + "," + end + ",15,Reliable,,70.00,65.00",
            "pod-b,node-a," + start + "," + end + ",15,Reliable,,94.80,66.00",
            "pod-c,node-a," + start + "," + end + ",15,Reliable,,95.60,67.00",
            "pod-unreliable,node-a," + start + "," + end + ",15,Unreliable,timeout,88.00,61.00",
            ",,            " + start + "," + end + ",15,Reliable,,74.00,63.00",
        ]
    )
    container_header = f"Container Name,Pod Name,StarTime,EndTime,{period_header},{reliability},{cause},Memory Usage(%)"
    container_row = "container-a,pod-a," + start + "," + end + ",5,Reliable,,80.00"
    media_header = f"Channel Name,StarTime,EndTime,{period_header},{reliability},{cause},Media Success Rate(%)"
    media_row = "media-a," + start + "," + end + ",1440,Reliable,,98.00"

    members = {
        name("Call_Session_5_0", 15, 0): (meta("Call Session 5 0") + call_header + "\n" + call_row + "\n").encode(
            "utf-8"
        ),
        name("Call_Session_5_1", 15, 1): (meta("Call Session 5 0") + call_header + "\n" + call_row + "\n").encode(
            "utf-8"
        ),
        name("Pod_Metric_Unit", 15, 0): (meta("Pod Metric Unit") + pod_header + "\n" + pod_rows + "\n").encode("utf-8"),
        name("Pod_Metric_Unit", 15, 1): (meta("Pod Metric Unit") + pod_header + "\n" + pod_rows + "\n").encode("utf-8"),
        name("Pod_Metric_Unit", 5, 0): (meta("Pod Metric Unit") + pod_header + "\n" + pod_rows + "\n").encode("utf-8"),
        name("Container_Metric_Unit", 5, 0): (
            meta("Container Metric Unit") + container_header + "\n" + container_row + "\n"
        ).encode("utf-8"),
        name("Media_Metric_Unit", 1440, 0): (meta("Media Metric Unit") + media_header + "\n" + media_row + "\n").encode(
            "utf-8"
        ),
        name("Format_Error_Unit", 15, 0): (meta("Format Error Unit") + "Pod Name,CPU Usage(%)\npod-a,70.00\n").encode(
            "utf-8"
        ),
        name("Ne_Type_Mismatch_Unit", 15, 0): (
            meta("Ne Type Mismatch Unit", "CSP") + pod_header + "\n" + pod_rows + "\n"
        ).encode("utf-8"),
    }
    if zh:
        for path, content in list(members.items()):
            members[path] = content.replace(b"StarTime", "测量开始时间".encode()).replace(
                b"EndTime", "测量结束时间".encode()
            )
    return members


def build_kpi_046_unit_base_fixture(directory: Path, *, zh: bool = False) -> Path:
    """生成幂等的 046 合成样例包；既有样例只增不减。"""
    directory.mkdir(parents=True, exist_ok=True)
    package_name = KPI_046_UNIT_BASE_ZH_PACKAGE_NAME if zh else KPI_046_UNIT_BASE_PACKAGE_NAME
    output = directory / package_name
    performance_date = (*KPI_046_UNIT_BASE_DATE, 9, 0, 0)
    performance = _zip_bytes(_kpi_046_unit_base_members(zh=zh), performance_date)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            f"{UMF_SCENE_ROOT}/Performance Measurement Results/PerfResult_20261214090000.zip",
            performance,
            performance_date,
        )
    return output


KPI_047_CALL_START = "2026-12-11 00:00:00"
KPI_047_CALL_END = "2026-12-21 00:00:00"


def _kpi_047_call_rows() -> list[str]:
    """生成 10 天 × 15 分钟的判定窗口样例；特殊周期显式覆盖。"""
    start = datetime.strptime(KPI_047_CALL_START, "%Y-%m-%d %H:%M:%S")
    end = datetime.strptime(KPI_047_CALL_END, "%Y-%m-%d %H:%M:%S")
    special_unreliable = {
        "2026-12-11 00:00:00",
        "2026-12-19 00:00:00",
        "2026-12-20 13:45:00",
    }
    causes = {
        "2026-12-11 00:00:00": "export_error",
        "2026-12-19 00:00:00": "timeout",
        "2026-12-20 13:45:00": "parse_error",
    }
    failure_times = {"2026-12-15 09:00:00", "2026-12-20 09:00:00"}
    warning_time = "2026-12-20 09:00:00"
    rows: list[str] = []
    current = start
    while current < end:
        start_text = current.strftime("%Y-%m-%d %H:%M:%S")
        end_text = (current + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
        reliability = "Unreliable" if start_text in special_unreliable else "Reliable"
        cause = causes.get(start_text, "")
        call_requests = 1200 if start_text in failure_times else 720
        success_rate = 99.50 if start_text == warning_time else 99.95
        failure_responses = 1 if start_text == warning_time else 0
        memory_usage = 5120 + (rows.__len__() % 10)
        rows.append(
            "service-a,inst-a,"
            f"{start_text},{end_text},15,{reliability},{cause},"
            f"{call_requests},{success_rate:.2f},{failure_responses},0,70.00,{memory_usage}"
        )
        current += timedelta(minutes=15)
    return rows


def _kpi_047_call_csv() -> bytes:
    header = (
        "Service Name,Instance,StarTime,EndTime,Period(Minute),Reliability,Cause,"
        "Call Requests(times),Call Success Rate(%),Call Failure Responses(times),"
        "Unused DC Requests(times),CPU Usage(%),Memory Usage(MB)"
    )
    body = "\n".join(_kpi_047_call_rows())
    return ('NE Type:UMF\nMeasurement Unit Name:"Call Session 5 0"\n' + header + "\n" + body + "\n").encode("utf-8")


def _kpi_047_media_csv() -> bytes:
    header = "Channel Name,StarTime,EndTime,Period(Minute),Reliability,Cause,Media Success Rate(%)"
    values = (99.50, 99.50, 98.50)
    rows = [
        f"media-a,2026-12-{day:02d} 00:00:00,2026-12-{day + 1:02d} 00:00:00,1440,Reliable,,{value:.2f}"
        for day, value in zip((18, 19, 20), values, strict=True)
    ]
    return ('NE Type:UMF\nMeasurement Unit Name:"Media Metric Unit"\n' + header + "\n" + "\n".join(rows) + "\n").encode(
        "utf-8"
    )


def _kpi_047_task_result_members() -> dict[str, bytes]:
    """生成 047 任务结果页签专用的两单元代表样例。"""
    timestamp = "202612260900"
    return {
        f"ne331_Call_Session_5_0_15_0_{timestamp}.csv": _kpi_047_call_csv(),
        f"ne333_Media_Metric_Unit_1440_0_{timestamp}.csv": _kpi_047_media_csv(),
    }


def build_kpi_047_fixture(directory: Path) -> Path:
    """生成幂等的 047 KPI 结果页签样例包；既有样例只增不减。"""
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / KPI_047_TASK_RESULT_PACKAGE_NAME
    performance_date = (*KPI_047_TASK_RESULT_DATE, 9, 0, 0)
    performance = _zip_bytes(_kpi_047_task_result_members(), performance_date)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            f"{UMF_SCENE_ROOT}/Performance Measurement Results/PerfResult_20261226090000.zip",
            performance,
            performance_date,
        )
    return output


KPI_V8_BOUNDARY_MANIFEST_PATH = "KPI/v8-boundary-fixture-manifest.json"
KPI_V8_BOUNDARY_PERF_MEMBER = (
    "Outer Device/Problem 038/wrapper/UMF Problem Scene/Performance Measurement Results/PerfResult.zip"
)
KPI_V8_BOUNDARY_DATE = (2026, 12, 3, 10, 0, 0)
KPI_V8_BOUNDARY_SCENARIOS = (
    "multi-period-header-union",
    "only-1440m",
    "filename-unit-name-mismatch",
    "fragment-ambiguity",
    "duplicate-and-normalization-collision",
    "empty-dimension-value",
    "gbk-fullwidth-colon",
    "resource-import-conflict",
    "same-key-multiple-hits",
    "kpi-directory-non-kpi-file",
    "missing-reliability-column",
)
KPI_V6_WORKBENCH_MEASUREMENT_UNIT_ID = "MU_MEDIA_DATA_CHANNEL_CALL"
KPI_V6_WORKBENCH_MEASUREMENT_UNIT_NAME = "媒体与数据通道呼叫统计"
KPI_DAILY_HEALTH_UNITS = (
    ("MU_CALL", "Call_Statistics", "呼叫统计"),
    ("MU_HEALTH_CALL", "Health_Call", "健康呼叫统计"),
    ("MU_HEALTH_SIGNAL", "Health_Signal", "健康信令统计"),
    ("MU_HEALTH_MEDIA", "Health_Media", "健康媒体统计"),
)
KPI_DAILY_HEALTH_DISABLED_UNIT = ("MU_DISABLED_E2E", "Disabled_E2E", "停用测量单元 E2E")
KPI_DAILY_HEALTH_CURRENT_STATUSES = (
    "normal",
    "warn",
    "fail",
    "pending_config",
    "unable_to_judge",
    "not_applicable",
)
KPI_DAILY_HEALTH_TREND_STATUSES = ("improved", "stable", "worsened", "observe", "no_baseline")

# measurement_unit_id, metric_id, name_zh, direction, warning, critical, importance,
# expected_current_status, expected_trend_status, 最近 7 日值。
_KPI_DAILY_HEALTH_BASE_METRICS = (
    (
        "MU_CALL",
        "ME_CALL",
        "呼叫请求次数",
        "higher_better",
        90.0,
        80.0,
        "P1",
        "normal",
        "stable",
        (100, 100, 100, 100, 100, 100, 100),
    ),
    (
        "MU_CALL",
        "ME_MAX_USERS",
        "最大注册用户数",
        "higher_better",
        90.0,
        80.0,
        "P1",
        "normal",
        "improved",
        (100, 100, 100, 100, 100, 100, 110),
    ),
    (
        "MU_CALL",
        "ME_HEALTH_CALL_VOLUME",
        "呼叫业务量",
        "neutral",
        None,
        None,
        "normal",
        "pending_config",
        "observe",
        (100, 100, 100, 100, 100, 100, 120),
    ),
    (
        "MU_CALL",
        "ME_HEALTH_REGISTERED_USERS",
        "登记用户规模",
        "higher_better",
        90.0,
        80.0,
        "normal",
        "unable_to_judge",
        "no_baseline",
        (),
    ),
    (
        "MU_CALL",
        "ME_HEALTH_RESOURCE_POOL",
        "资源池占用",
        "lower_better",
        10.0,
        20.0,
        "normal",
        "normal",
        "improved",
        (10, 10, 10, 10, 10, 10, 9),
    ),
    (
        "MU_CALL",
        "ME_HEALTH_ALARM_COUNT",
        "告警数量",
        "lower_better",
        10.0,
        20.0,
        "P2",
        "unable_to_judge",
        "no_baseline",
        (),
    ),
    (
        "MU_HEALTH_CALL",
        "ME_HEALTH_CALL_LATENCY",
        "呼叫建立时延",
        "lower_better",
        60.0,
        80.0,
        "P1",
        "normal",
        "improved",
        (62, 62, 62, 62, 62, 62, 50),
    ),
    (
        "MU_HEALTH_CALL",
        "ME_HEALTH_CALL_ERRORS",
        "呼叫错误次数",
        "lower_better",
        10.0,
        20.0,
        "P1",
        "warn",
        "worsened",
        (12, 12, 12, 12, 12, 12, 15),
    ),
    (
        "MU_HEALTH_CALL",
        "ME_HEALTH_CALL_CONCURRENCY",
        "呼叫并发数",
        "higher_better",
        85.0,
        75.0,
        "normal",
        "normal",
        "stable",
        (96, 96, 96, 96, 96, 96, 96),
    ),
    (
        "MU_HEALTH_CALL",
        "ME_HEALTH_CALL_RECOVERY",
        "呼叫恢复次数",
        "higher_better",
        85.0,
        75.0,
        "P2",
        "normal",
        "worsened",
        (105, 105, 105, 105, 105, 105, 91),
    ),
    (
        "MU_HEALTH_CALL",
        "ME_HEALTH_CALL_QUALITY",
        "呼叫质量样本",
        "higher_better",
        95.0,
        85.0,
        "normal",
        "pending_config",
        "stable",
        (0, 0, 0, 0, 0, 0, 0),
    ),
    (
        "MU_HEALTH_SIGNAL",
        "ME_HEALTH_SIGNAL_DROPS",
        "信令丢弃次数",
        "lower_better",
        10.0,
        20.0,
        "P1",
        "normal",
        "improved",
        (7, 7, 7, 7, 7, 7, 5),
    ),
    (
        "MU_HEALTH_SIGNAL",
        "ME_HEALTH_SIGNAL_LOAD",
        "信令负载",
        "neutral",
        None,
        None,
        "normal",
        "pending_config",
        "observe",
        (70, 70, 70, 70, 70, 70, 80),
    ),
    (
        "MU_HEALTH_SIGNAL",
        "ME_HEALTH_SIGNAL_LATENCY",
        "信令处理时延",
        "lower_better",
        30.0,
        50.0,
        "normal",
        "normal",
        "stable",
        (25, 25, 25, 25, 25, 25, 25),
    ),
    (
        "MU_HEALTH_MEDIA",
        "ME_HEALTH_MEDIA_LATENCY",
        "媒体处理时延",
        "lower_better",
        30.0,
        50.0,
        "normal",
        "normal",
        "stable",
        (20, 20, 20, 20, 20, 20, 20),
    ),
    (
        "MU_HEALTH_MEDIA",
        "ME_HEALTH_MEDIA_QUEUE",
        "媒体队列深度",
        "lower_better",
        100.0,
        200.0,
        "P2",
        "normal",
        "improved",
        (90, 90, 90, 90, 90, 90, 80),
    ),
)

# measurement_unit_id, metric_id, name_zh, warning, critical,
# expected_current_status, expected_trend_status,
# 最近 7 日分子/分母/原始成功率。
_KPI_DAILY_HEALTH_RATE_METRICS = (
    (
        "MU_HEALTH_CALL",
        "ME_HEALTH_RATE_1",
        "媒体资源创建成功率",
        80.0,
        70.0,
        "fail",
        "worsened",
        (122, 132, 140, 128, 145, 150, 129),
        (200, 200, 200, 200, 200, 200, 200),
        (61.0, 66.0, 70.0, 64.0, 72.5, 75.0, 63.7),
    ),
    (
        "MU_HEALTH_SIGNAL",
        "ME_HEALTH_RATE_2",
        "媒体资源创建请求成功率",
        90.0,
        80.0,
        "not_applicable",
        "no_baseline",
        (0, 0, 0, 0, 0, 0, 0),
        (0, 0, 0, 0, 0, 0, 0),
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    ),
    (
        "MU_HEALTH_MEDIA",
        "ME_HEALTH_RATE_3",
        "DC 资源更新成功率",
        85.0,
        75.0,
        "normal",
        "improved",
        (88, 88, 88, 88, 88, 88, 90),
        (100, 100, 100, 100, 100, 100, 100),
        (88.0, 88.0, 88.0, 88.0, 88.0, 88.0, 90.0),
    ),
    (
        "MU_HEALTH_MEDIA",
        "ME_HEALTH_RATE_4",
        "数据通道资源更新请求成功率",
        75.0,
        60.0,
        "warn",
        "improved",
        (65, 65, 65, 65, 65, 65, 70),
        (100, 100, 100, 100, 100, 100, 100),
        (65.0, 65.0, 65.0, 65.0, 65.0, 65.0, 70.0),
    ),
)


_KPI_V6_WORKBENCH_CREATION_RATE_ALIASES = (
    "Media Resource Creation Success Rate(%)",
    "Media Resource Creation Requests Success Rate(%)",
)
_KPI_V6_WORKBENCH_DATA_CHANNEL_RATE_ALIASES = (
    "DC Resource Update Success Rate(%)",
    "Data Channel Resource Update Requests Success Rate(%)",
)

# 真实呼叫 KPI 的 20 个逻辑身份；成功率均为源包直接提供的 base 指标。
_KPI_V6_WORKBENCH_METRICS = (
    {
        "metric_resource_id": "ME_MEDIA_CREATION_REQUESTS",
        "metric_group": "media_resource_creation",
        "name_zh": "媒体资源创建请求次数",
        "raw_source_names": ["Number of Media Resource Creation Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "warning",
        "direction": "lower_better",
        "warning_threshold": 100.0,
        "critical_threshold": 150.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_CREATION_SUCCESS_RESPONSES",
        "metric_group": "media_resource_creation",
        "name_zh": "媒体资源创建成功响应次数",
        "raw_source_names": ["Number of Success Responses to Media Resource Creation Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "trend_degraded",
        "direction": "higher_better",
        "warning_threshold": 120.0,
        "critical_threshold": 100.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_CREATION_FAILURE_RESPONSES",
        "metric_group": "media_resource_creation",
        "name_zh": "媒体资源创建失败响应次数",
        "raw_source_names": ["Number of Failure Responses to Media Resource Creation Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "failure",
        "direction": "lower_better",
        "warning_threshold": 20.0,
        "critical_threshold": 50.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_CREATION_SUCCESS_RATE",
        "metric_group": "media_resource_creation",
        "name_zh": "媒体资源创建成功率",
        "raw_source_names": list(_KPI_V6_WORKBENCH_CREATION_RATE_ALIASES),
        "team_focus": True,
        "expected_needs_attention_group": "failure",
        "direction": "higher_better",
        "warning_threshold": 80.0,
        "critical_threshold": 70.0,
        "is_percentage": True,
    },
    {
        "metric_resource_id": "ME_MEDIA_MODIFICATION_REQUESTS",
        "metric_group": "media_resource_modification",
        "name_zh": "媒体资源修改请求次数",
        "raw_source_names": ["Number of Media Resource Modification Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "needs_config",
        "direction": None,
        "warning_threshold": None,
        "critical_threshold": None,
    },
    {
        "metric_resource_id": "ME_MEDIA_MODIFICATION_SUCCESS_RESPONSES",
        "metric_group": "media_resource_modification",
        "name_zh": "媒体资源修改成功响应次数",
        "raw_source_names": ["Number of Success Responses to Media Resource Modification Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "warning",
        "direction": "higher_better",
        "warning_threshold": 100.0,
        "critical_threshold": 80.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_MODIFICATION_FAILURE_RESPONSES",
        "metric_group": "media_resource_modification",
        "name_zh": "媒体资源修改失败响应次数",
        "raw_source_names": ["Number of Failure Responses to Media Resource Modification Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "trend_degraded",
        "direction": "lower_better",
        "warning_threshold": 10.0,
        "critical_threshold": 30.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_DELETION_REQUESTS",
        "metric_group": "media_resource_deletion",
        "name_zh": "媒体资源删除请求次数",
        "raw_source_names": ["Number of Media Resource Deletion Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "unjudgeable",
        "direction": "higher_better",
        "warning_threshold": 10.0,
        "critical_threshold": 5.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_DELETION_SUCCESS_RESPONSES",
        "metric_group": "media_resource_deletion",
        "name_zh": "媒体资源删除成功响应次数",
        "raw_source_names": ["Number of Success Responses to Media Resource Deletion Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "trend_degraded",
        "direction": "higher_better",
        "warning_threshold": 10.0,
        "critical_threshold": 5.0,
    },
    {
        "metric_resource_id": "ME_MEDIA_DELETION_FAILURE_RESPONSES",
        "metric_group": "media_resource_deletion",
        "name_zh": "媒体资源删除失败响应次数",
        "raw_source_names": ["Number of Failure Responses to Media Resource Deletion Requests(times)"],
        "team_focus": True,
        "expected_needs_attention_group": "failure",
        "direction": "lower_better",
        "warning_threshold": 10.0,
        "critical_threshold": 20.0,
    },
    {
        "metric_resource_id": "ME_AV_TERMINATION_UPDATE_REQUESTS",
        "metric_group": "audio_video_termination_resource_update",
        "name_zh": "音视频终止资源更新请求次数",
        "raw_source_names": ["Number of Audio/Video Termination Resource Update Requests(times)"],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 20.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_AV_TERMINATION_UPDATE_SUCCESS_RESPONSES",
        "metric_group": "audio_video_termination_resource_update",
        "name_zh": "音视频终止资源更新成功响应次数",
        "raw_source_names": ["Number of Success Responses to Audio/Video Termination Resource Update Requests(times)"],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 20.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_AV_TERMINATION_UPDATE_FAILURE_RESPONSES",
        "metric_group": "audio_video_termination_resource_update",
        "name_zh": "音视频终止资源更新失败响应次数",
        "raw_source_names": ["Number of Failure Responses to Audio/Video Termination Resource Update Requests(times)"],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "lower_better",
        "warning_threshold": 5.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_AV_STREAM_ASSOCIATION_REQUESTS",
        "metric_group": "audio_video_stream_association",
        "name_zh": "音视频流关联设置请求次数",
        "raw_source_names": [
            "Number of Requests for Setting Associations Between Audio and Video Stream Resources(times)"
        ],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 20.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_AV_STREAM_ASSOCIATION_SUCCESS_RESPONSES",
        "metric_group": "audio_video_stream_association",
        "name_zh": "音视频流关联设置成功响应次数",
        "raw_source_names": [
            "Number of Success Responses to Requests for Setting Associations Between "
            "Audio and Video Stream Resources(times)"
        ],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 20.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_AV_STREAM_ASSOCIATION_FAILURE_RESPONSES",
        "metric_group": "audio_video_stream_association",
        "name_zh": "音视频流关联设置失败响应次数",
        "raw_source_names": [
            "Number of Failure Responses to Requests for Setting Associations Between "
            "Audio and Video Stream Resources(times)"
        ],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "lower_better",
        "warning_threshold": 5.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_DATA_CHANNEL_UPDATE_REQUESTS",
        "metric_group": "data_channel_resource_update",
        "name_zh": "数据通道资源更新请求次数",
        "raw_source_names": ["Number of Data Channel Resource Update Requests(times)"],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 20.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_DATA_CHANNEL_UPDATE_SUCCESS_RESPONSES",
        "metric_group": "data_channel_resource_update",
        "name_zh": "数据通道资源更新成功响应次数",
        "raw_source_names": ["Number of Success Responses to Data Channel Resource Update Requests(times)"],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 20.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_DATA_CHANNEL_UPDATE_FAILURE_RESPONSES",
        "metric_group": "data_channel_resource_update",
        "name_zh": "数据通道资源更新失败响应次数",
        "raw_source_names": ["Number of Failure Responses to Data Channel Resource Update Requests(times)"],
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "lower_better",
        "warning_threshold": 5.0,
        "critical_threshold": 10.0,
    },
    {
        "metric_resource_id": "ME_DATA_CHANNEL_UPDATE_SUCCESS_RATE",
        "metric_group": "data_channel_resource_update",
        "name_zh": "数据通道资源更新成功率",
        "raw_source_names": list(_KPI_V6_WORKBENCH_DATA_CHANNEL_RATE_ALIASES),
        "team_focus": False,
        "expected_needs_attention_group": None,
        "direction": "higher_better",
        "warning_threshold": 85.0,
        "critical_threshold": 75.0,
        "is_percentage": True,
    },
)


def _call_kpi(period: int) -> str:
    """生成 3 天多周期呼叫 KPI 序列，保留明确的日周期波动。"""
    slots = 3 * 24 * 60 // period
    lines = [
        "设备类型：XXX",
        "测量单元名称：呼叫会话统计",
        KPI_HEADER,
    ]
    for slot in range(slots):
        start = datetime(2026, 9, 2) + timedelta(minutes=slot * period)
        end = start + timedelta(minutes=period)
        minute_of_day = slot * period % 1440
        for service_idx, (service, instance, load_factor, quality_factor) in enumerate(CALL_INSTANCES):
            requests = int(
                1180
                + 520 * math.sin(2 * math.pi * (minute_of_day - 490) / 1440) * load_factor
                + 48 * math.sin(2 * math.pi * slot / 37)
                + service_idx * 180
            )
            requests = max(240, requests)

            # 失败率保留明显波动但低于阈值，样例用于观察趋势而非制造告警。
            failure_rate = 0.0012 + 0.0042 * abs(math.sin(2 * math.pi * minute_of_day / 173))
            failures = min(requests, max(1, round(requests * failure_rate * quality_factor)))
            successes = requests - failures
            success_rate = round(successes / requests * 100, 2)
            actual_failure_rate = round(failures / requests * 100, 2)
            peak = int(120 + 72 * math.sin(2 * math.pi * (minute_of_day - 495) / 1440) * load_factor + service_idx * 22)
            concurrency = int(
                82 + 48 * math.sin(2 * math.pi * (minute_of_day - 513) / 1440) * load_factor + service_idx * 14
            )
            lines.append(
                f"{service},{instance},{start:%Y-%m-%d %H:%M:%S},{end:%Y-%m-%d %H:%M:%S},{period},"
                f"{requests},{successes},{failures},{success_rate:.2f},{actual_failure_rate:.2f},"
                f"{peak},{concurrency}"
            )
    return "\n".join(lines) + "\n"


def _english_call_kpi() -> str:
    """生成英文表头 KPI 样例，覆盖真实 App Problem Scene 的导出格式。"""
    start = datetime(2026, 9, 2)
    end = start + timedelta(minutes=15)
    lines = [
        "NE Type:UMF",
        "Measurement Unit Name:Call Session API Statistics",
        KPI_HEADER_EN,
    ]
    for index, (service, instance, _load_factor, _quality_factor) in enumerate(CALL_INSTANCES):
        resource_requests = 0 if index < 2 else 1
        resource_rates = ",,," if resource_requests == 0 else ",100.00,100.00,100.00,100.00"
        lines.append(
            f"{service},{instance},ok,,{start:%Y-%m-%d %H:%M:%S},{end:%Y-%m-%d %H:%M:%S},15,"
            f"1500,1498,2,99.87,0.13,220,110,{resource_requests},{resource_requests}{resource_rates}"
        )
    return "\n".join(lines) + "\n"


def _container_resource(period: int) -> str:
    start = datetime(2026, 9, 2)
    end = start + timedelta(minutes=period)
    lines = [
        "设备类型：XXX",
        "测量单元名称：容器指标单元",
        "服务名,实例,测量开始时间,测量结束时间,周期(分钟),"
        "容器CPU使用率,容器CPU使用率峰值,容器内存使用率,容器内存使用率峰值",
    ]
    for service, instance, metrics in CONTAINER_INSTANCES:
        lines.append(f"{service},{instance},{start:%Y-%m-%d %H:%M:%S},{end:%Y-%m-%d %H:%M:%S},{period},{metrics}")
    return "\n".join(lines) + "\n"


UMF_LOG = (
    "2026-09-01T10:00:00Z INFO  umf service started\n"
    "2026-09-01T10:05:00Z ERROR umf auth failure count 3\n"
    "2026-09-01T10:05:01Z ERROR umf auth failure count 4\n"
    "2026-09-01T10:05:02Z ERROR umf auth failure count 5\n"
    "2026-09-01T10:05:03Z WARN  umf retry timer exceeded\n"
)
UMF_LOG_STANDBY = (
    "2026-09-01T10:00:02Z INFO  umf service started on standby node\n"
    "2026-09-01T10:06:10Z WARN  umf retry timer exceeded\n"
    "2026-09-01T10:06:11Z ERROR umf auth failure count 6\n"
    "2026-09-01T10:06:12Z ERROR umf auth failure count 7\n"
    "2026-09-01T10:06:13Z ERROR umf auth failure count 8\n"
)
UMF_HISTORY = "2026-09-01T10:07:00Z ERROR umf history cached failure\n"
UMFACC_LOG = (
    "2026-09-01T10:00:00Z INFO  umf acc service started\n"
    "2026-09-01T10:00:01Z ERROR umf acc db connection pool exhausted retry=1\n"
    "2026-09-01T10:00:02Z ERROR umf acc db connection pool exhausted retry=2\n"
    "2026-09-01T10:00:03Z ERROR umf acc sctp link down\n"
    "2026-09-01T10:00:04Z ERROR umf acc sctp reconnect failed\n"
)
UMFACC_LOG_STANDBY = (
    "2026-09-01T10:00:02Z INFO  umf acc service started on standby node\n"
    "2026-09-01T10:01:10Z ERROR umf acc connection timeout to database\n"
    "2026-09-01T10:01:12Z ERROR umf acc sctp link down standby\n"
)
UMFACC_HISTORY = "2026-09-01T10:08:00Z ERROR umf acc history connection timeout\n"
CSP_LOG = (
    "2026-09-01T10:00:00Z INFO  csp service started\n"
    "2026-09-01T10:02:30Z WARN  csp policy reload slower than expected\n"
    "2026-09-01T10:03:00Z ERROR csp out of memory while loading policy cache\n"
)
CSP_LOG_STANDBY = (
    "2026-09-01T10:00:01Z INFO  csp service started on standby node\n"
    "2026-09-01T10:04:20Z ERROR csp connection timeout to config service\n"
)
CSP_HISTORY = "2026-09-01T10:09:00Z WARN  csp history policy reload retried\n"


def _add_bytes(
    zf: zipfile.ZipFile,
    name: str,
    content: bytes,
    date_time: tuple[int, int, int, int, int, int] = FIXED_DATE,
) -> None:
    info = zipfile.ZipInfo(name, date_time=date_time)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    zf.writestr(info, content)


def _gzip_bytes(text: str) -> bytes:
    """压缩历史日志；固定 mtime 保证重复生成内容稳定。"""
    return gzip.compress(text.encode("utf-8"), mtime=0)


def _zip_bytes(
    members: dict[str, bytes],
    date_time: tuple[int, int, int, int, int, int] = FIXED_DATE,
) -> bytes:
    """生成成员时间戳固定的 ZIP，供分类边界夹具复用。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            _add_bytes(archive, name, content, date_time)
    return buffer.getvalue()


def _tar_gz_bytes(members: dict[str, bytes]) -> bytes:
    """生成成员与 GZIP 头时间戳固定的 TAR.GZ，供主机日志夹具复用。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mtime = 0
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(content))
    return gzip.compress(buffer.getvalue(), mtime=0)


def _us3_service_log_members() -> dict[str, bytes]:
    """构造 13 个入选原始日志、85 个轮转 GZIP 和全部排除项。"""
    members: dict[str, bytes] = {}
    selected_direct = (
        ("UMFAcc", "UMFAcc.log", 3),
        ("UmfService", "UmfService.log", 3),
        ("CacheService", "CacheService.log", 4),
        ("ResourceManageService", "ResourceManageService.log", 3),
    )
    for service, filename, count in selected_direct:
        for index in range(1, count + 1):
            member = f"{service}/logs/node-{index:02d}/pod-01/{filename}"
            members[member] = f"2026-09-18T09:00:00Z INFO {service} node-{index:02d} direct\n".encode()

    for service, prefix, count in (("UMFAcc", "UMFAcc", 42), ("UmfService", "UmfService", 43)):
        for index in range(1, count + 1):
            node = (index - 1) % 7 + 1
            pod = (index - 1) // 7 + 1
            filename = f"{prefix}_{20260918000000000 + index}.log.gz"
            member = f"{service}/logs/node-{node:02d}/pod-{pod:02d}/{filename}"
            members[member] = _gzip_bytes(f"2026-09-18T09:00:00Z INFO {service} node-{node:02d} rotated-{index:02d}\n")

    excluded = {
        "UMFAcc/logs/node-01/proxy/UMFAcc.log": b"proxy\n",
        "UMFAcc/logs/node-01/RScheck/script.sh": b"# check script\n",
        "UMFAcc/logs/node-01/rscheck_20260918.gz": b"not selected\n",
        "UMFAcc/logs/node-01/dblog.tar.gz": b"not selected\n",
        "UMFAcc/logs/node-01/UFP_other.log": b"ufp\n",
        "UMFAcc/logs/node-01/UFP_MSS_2_0.zip": b"not selected\n",
        "UMFAcc/logs/node-01/monitor_detect.log": b"monitor\n",
        "UmfService/logs/node-02/UmfService_monitor.log": b"monitor\n",
        "UmfService/logs/node-02/start/boot.log": b"start\n",
        "UmfService/logs/node-02/proxy/request.log": b"proxy\n",
        "CacheService/logs/node-03/bbox.dat.txt": b"bbox\n",
        "LocalLogReport.csv": b"report\n",
        "Unmatched/notes.txt": b"notes\n",
    }
    members.update(excluded)
    return members


def _us3_chr_members() -> dict[str, bytes]:
    """构造 3 个 CHR GZIP、报告排除项和未选成员。"""
    return {
        "nodes/paas-01/health.bil.gz": _gzip_bytes("bil paas-01\n"),
        "nodes/paas-02/health_2.bil.gz": _gzip_bytes("bil paas-02\n"),
        "nodes/paas-03/health_3.bil.gz": _gzip_bytes("bil paas-03\n"),
        "nodes/paas-01/LocalLogReport.csv": b"report\n",
        "nodes/paas-01/notes.txt": b"notes\n",
    }


def _corrupt_zip_member_crc(payload: bytes, member_name: str) -> bytes:
    """修改指定 ZIP 成员的中央目录 CRC，保留其他成员可读且输出稳定。"""
    corrupted = bytearray(payload)
    eocd_offset = payload.rfind(b"PK\x05\x06")
    if eocd_offset < 0:
        raise ValueError("ZIP 缺少中央目录结束记录")
    entry_count = struct.unpack_from("<H", payload, eocd_offset + 10)[0]
    central_offset = struct.unpack_from("<I", payload, eocd_offset + 16)[0]
    target_name = member_name.encode()

    for _ in range(entry_count):
        if payload[central_offset : central_offset + 4] != b"PK\x01\x02":
            raise ValueError("ZIP 中央目录结构无效")
        name_length = struct.unpack_from("<H", payload, central_offset + 28)[0]
        extra_length = struct.unpack_from("<H", payload, central_offset + 30)[0]
        comment_length = struct.unpack_from("<H", payload, central_offset + 32)[0]
        name_start = central_offset + 46
        if payload[name_start : name_start + name_length] == target_name:
            crc = struct.unpack_from("<I", payload, central_offset + 16)[0]
            struct.pack_into("<I", corrupted, central_offset + 16, crc ^ 1)
            return bytes(corrupted)
        central_offset += 46 + name_length + extra_length + comment_length

    raise ValueError(f"未找到 ZIP 成员: {member_name}")


def _kpi_daily_health_metric_entries() -> list[dict[str, object]]:
    metrics: list[dict[str, object]] = []
    for (
        unit_id,
        metric_id,
        name_zh,
        direction,
        warning_threshold,
        critical_threshold,
        importance,
        expected_current_status,
        expected_trend_status,
        _values,
    ) in _KPI_DAILY_HEALTH_BASE_METRICS:
        metrics.append(
            {
                "measurement_unit_id": unit_id,
                "metric_resource_id": metric_id,
                "name_zh": name_zh,
                "role": "base",
                "raw_columns": [name_zh],
                "direction": direction,
                "warning_threshold": warning_threshold,
                "critical_threshold": critical_threshold,
                "importance": importance,
                "expected_current_status": expected_current_status,
                "expected_trend_status": expected_trend_status,
            }
        )
    for (
        unit_id,
        metric_id,
        name_zh,
        warning_threshold,
        critical_threshold,
        expected_current_status,
        expected_trend_status,
        _numerator_values,
        _denominator_values,
        _raw_values,
    ) in _KPI_DAILY_HEALTH_RATE_METRICS:
        metrics.append(
            {
                "measurement_unit_id": unit_id,
                "metric_resource_id": metric_id,
                "name_zh": name_zh,
                "role": "base",
                "raw_columns": [name_zh],
                "direction": "higher_better",
                "warning_threshold": warning_threshold,
                "critical_threshold": critical_threshold,
                "importance": "P1",
                "expected_current_status": expected_current_status,
                "expected_trend_status": expected_trend_status,
            }
        )
    return metrics


def _kpi_daily_health_source_file(unit_id: str) -> str:
    fragment = next(fragment for candidate, fragment, _name in KPI_DAILY_HEALTH_UNITS if candidate == unit_id)
    return f"ne333_{fragment}_15_0_20261105000000.csv"


def _kpi_daily_health_related_counter_name(metric_id: str, suffix: str) -> str:
    topic = {
        "ME_HEALTH_RATE_1": "媒体资源创建",
        "ME_HEALTH_RATE_2": "媒体资源创建请求",
        "ME_HEALTH_RATE_3": "DC 资源更新",
        "ME_HEALTH_RATE_4": "数据通道资源更新请求",
    }[metric_id]
    return f"{topic}{suffix}"


def _kpi_daily_health_csv(unit_id: str) -> str:
    base_metrics = [item for item in _KPI_DAILY_HEALTH_BASE_METRICS if item[0] == unit_id]
    rate_metrics = [item for item in _KPI_DAILY_HEALTH_RATE_METRICS if item[0] == unit_id]
    fieldnames = ["container", "测量开始时间", "测量结束时间", "周期(分钟)"]
    fieldnames.extend(str(item[2]) for item in base_metrics)
    for item in rate_metrics:
        name_zh = str(item[2])
        fieldnames.extend(
            [
                _kpi_daily_health_related_counter_name(str(item[1]), "请求次数"),
                _kpi_daily_health_related_counter_name(str(item[1]), "成功响应次数"),
                _kpi_daily_health_related_counter_name(str(item[1]), "失败响应次数"),
                name_zh,
            ]
        )

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    start = datetime(*KPI_DAILY_HEALTH_FIXED_DATE)
    for index, offset in enumerate(range(6, -1, -1)):
        measured_at = start - timedelta(days=offset)
        row: dict[str, object] = {
            "container": "pod-health-a",
            "测量开始时间": measured_at.strftime("%Y-%m-%d %H:%M:%S"),
            "测量结束时间": (measured_at + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S"),
            "周期(分钟)": 15,
        }
        for item in base_metrics:
            values = item[9]
            if values:
                row[str(item[2])] = values[index]
        for item in rate_metrics:
            name_zh = str(item[2])
            numerator_values = item[7]
            denominator_values = item[8]
            raw_values = item[9]
            request_count = denominator_values[index]
            success_count = numerator_values[index]
            row[_kpi_daily_health_related_counter_name(str(item[1]), "请求次数")] = request_count
            row[_kpi_daily_health_related_counter_name(str(item[1]), "成功响应次数")] = success_count
            row[_kpi_daily_health_related_counter_name(str(item[1]), "失败响应次数")] = request_count - success_count
            row[name_zh] = raw_values[index]
        writer.writerow(row)
    return buffer.getvalue()


def _kpi_daily_health_manifest() -> dict[str, object]:
    metrics = _kpi_daily_health_metric_entries()
    current_counts = Counter(str(item["expected_current_status"]) for item in metrics)
    trend_counts = Counter(str(item["expected_trend_status"]) for item in metrics)
    disabled_filename = "ne333_Disabled_E2E_15_0_20261105000000.csv"
    return {
        "schema_version": 1,
        "package_kind": "kpi_daily_health",
        "data_date": "2026-11-05",
        "timezone": "Asia/Shanghai",
        "enabled_measurement_unit_ids": [item[0] for item in KPI_DAILY_HEALTH_UNITS],
        "disabled_measurement_unit_ids": [KPI_DAILY_HEALTH_DISABLED_UNIT[0]],
        "metric_count": len(metrics),
        "metrics": metrics,
        "expected_current_counts": {status: current_counts[status] for status in KPI_DAILY_HEALTH_CURRENT_STATUSES},
        "expected_trend_counts": {status: trend_counts[status] for status in KPI_DAILY_HEALTH_TREND_STATUSES},
        "boundaries": {
            "all_zero_success_rate_metric_ids": ["ME_HEALTH_RATE_2"],
            "no_data_metric_ids": ["ME_HEALTH_REGISTERED_USERS", "ME_HEALTH_ALARM_COUNT"],
            "all_zero_unknown_metric_ids": ["ME_HEALTH_CALL_QUALITY"],
            "success_rate_evidence": {
                "metric_resource_id": "ME_HEALTH_RATE_1",
                "raw_source_name": "媒体资源创建成功率",
                "expected_value": 63.7,
                "related_source_columns": [
                    "媒体资源创建请求次数",
                    "媒体资源创建成功响应次数",
                    "媒体资源创建失败响应次数",
                ],
                "computed_by_patrolx": False,
            },
            "disabled_measurement_unit_ids": [KPI_DAILY_HEALTH_DISABLED_UNIT[0]],
            "out_of_scope_files": [disabled_filename],
            "legacy_task_without_daily_health": True,
        },
    }


def build_kpi_daily_health_fixture(directory: Path) -> Path:
    """生成固定、幂等的 20 指标日健康样例包，覆盖当前判定与趋势关键边界。"""
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / KPI_DAILY_HEALTH_PACKAGE_NAME
    performance_buffer = io.BytesIO()
    with zipfile.ZipFile(performance_buffer, "w", zipfile.ZIP_DEFLATED) as performance:
        for unit_id, _fragment, _name_zh in KPI_DAILY_HEALTH_UNITS:
            _add_bytes(
                performance,
                _kpi_daily_health_source_file(unit_id),
                _kpi_daily_health_csv(unit_id).encode("utf-8"),
            )
        _add_bytes(
            performance,
            "ne333_Disabled_E2E_15_0_20261105000000.csv",
            (
                "container,测量开始时间,测量结束时间,周期(分钟),停用单元指标\n"
                "pod-health-a,2026-11-05 10:00:00,2026-11-05 10:15:00,15,1\n"
            ).encode(),
        )

    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            f"{UMF_SCENE_ROOT}/Performance Measurement Results/PerfResult_20261105000000.zip",
            performance_buffer.getvalue(),
        )
        _add_bytes(
            archive,
            "KPI/daily-health-fixture-manifest.json",
            json.dumps(_kpi_daily_health_manifest(), ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"),
        )
    return output


KPI_V7_FIXTURE_PACKAGE_NAME = "KPI_V7_Representative_20260918.zip"
KPI_V7_FIXTURE_MANIFEST_PATH = "KPI/v7-fixture-manifest.json"
KPI_V7_FIXTURE_PERF_RESULT_NAME = "PerfResult_20260918.zip"
KPI_V7_FIXTURE_ID = "kpi_v7_fixture_20260918"
KPI_V7_FIXTURE_DATE = FIXED_DATE
KPI_V7_FIXTURE_DATA_DATE = "2026-09-18"
KPI_V7_FIXTURE_WINDOW_START = "2026-09-16"
KPI_V7_FIXTURE_WINDOW_END = "2026-09-18"
KPI_V7_FIXTURE_ANCHOR_TIME = "2026-09-18 09:00:00"
KPI_V7_FIXTURE_MISSING_FILE = "pod_metric_unit_15_0_missing_202609180000.csv"
KPI_V7_CALL_OBJECT_KEY = "UMF_Basic_KPI(Basic service indicators for new calling)"
KPI_V7_CALL_SELECTED_FILE = "ne333_Call_Session_API_Statistics_15_0_202609180000.csv"

KPI_V7_CSV_COLUMNS = (
    "Namespace",
    "Pod Name",
    "Container Name",
    "StarTime",
    "EndTime",
    "Period(Minute)",
    "Reliability",
    "Cause",
    "CPU Max Usage(%)",
    "Physical Memory Usage(%)",
    "Success Rate(%)",
    "Failure Count",
    "Session Count",
    "Custom Unknown Metric",
)

# 与 specs/044-kpi-base-management/fixture-provenance.json 的 26 个场景一一对应，
# 另外显式声明 CPU 未超基线的正常对象，避免“未超”只能被间接推断。
KPI_V7_FIXTURE_SCENARIOS = (
    "boundary-1440m-excluded",
    "boundary-cause-nonempty-excluded",
    "boundary-container-ports-excluded",
    "boundary-container-process-metric-unit-excluded",
    "boundary-corrupted-evidence",
    "boundary-display-only",
    "boundary-invalid-time",
    "boundary-no-matching-files",
    "boundary-node-metric-unit-excluded",
    "boundary-period-priority",
    "boundary-reliability-excluded",
    "boundary-volume-0-included",
    "boundary-volume-1-excluded",
    "boundary-volume-2-excluded",
    "boundary-window-inside",
    "boundary-window-outside",
    "scenario-cpu-normal",
    "scenario-cpu-over-baseline",
    "scenario-failure-count-gt-zero",
    "scenario-memory-trend",
    "scenario-missing-file",
    "scenario-multiple-periods",
    "scenario-no-baseline",
    "scenario-no-valid-points",
    "scenario-normal-path",
    "scenario-success-rate-below-100",
    "scenario-unknown-metric",
)

# name, measurement_unit_id, period, volume, role, present
_KPI_V7_FILES: tuple[tuple[str, str, int, int, str, bool], ...] = (
    ("pod_metric_unit_15_0_202609180000.csv", "pod_metric_unit", 15, 0, "selected", True),
    ("container_metric_unit_15_0_202609180000.csv", "container_metric_unit", 15, 0, "selected", True),
    (KPI_V7_CALL_SELECTED_FILE, "call_session_api_statistics", 15, 0, "selected", True),
    ("pod_metric_unit_30_0_202609180000.csv", "pod_metric_unit", 30, 0, "period_candidate", True),
    ("pod_metric_unit_60_0_202609180000.csv", "pod_metric_unit", 60, 0, "period_candidate", True),
    ("pod_metric_unit_5_0_202609180000.csv", "pod_metric_unit", 5, 0, "period_candidate", True),
    ("container_metric_unit_30_0_202609180000.csv", "container_metric_unit", 30, 0, "period_candidate", True),
    ("pod_metric_unit_1440_0_202609180000.csv", "pod_metric_unit", 1440, 0, "excluded_period", True),
    ("container_metric_unit_1440_0_202609180000.csv", "container_metric_unit", 1440, 0, "excluded_period", True),
    ("pod_metric_unit_15_1_202609180000.csv", "pod_metric_unit", 15, 1, "excluded_volume", True),
    ("pod_metric_unit_15_2_202609180000.csv", "pod_metric_unit", 15, 2, "excluded_volume", True),
    ("container_metric_unit_15_1_202609180000.csv", "container_metric_unit", 15, 1, "excluded_volume", True),
    ("container_metric_unit_15_2_202609180000.csv", "container_metric_unit", 15, 2, "excluded_volume", True),
    ("node_metric_unit_15_0_202609180000.csv", "node_metric_unit", 15, 0, "out_of_scope", True),
    (
        "container_process_metric_unit_15_0_202609180000.csv",
        "container_process_metric_unit",
        15,
        0,
        "out_of_scope",
        True,
    ),
    ("container_ports_15_0_202609180000.csv", "container_ports", 15, 0, "out_of_scope", True),
    (KPI_V7_FIXTURE_MISSING_FILE, "pod_metric_unit", 15, 0, "missing", False),
)

_KPI_V7_DAY_TIMES: tuple[tuple[str, tuple[str, str, str]], ...] = (
    ("2026-09-16", ("01:00:00", "08:00:00", "16:00:00")),
    ("2026-09-17", ("01:00:00", "08:00:00", "16:00:00")),
    ("2026-09-18", ("01:00:00", "06:00:00", "09:00:00")),
)


@dataclass(frozen=True)
class _KpiV7ObjectSpec:
    pod: str
    container: str = ""
    cpu: tuple[tuple[float, ...], ...] = ()
    memory: tuple[tuple[float, ...], ...] = ()
    success_rate: tuple[tuple[float, ...], ...] = ()
    failure_count: tuple[tuple[int, ...], ...] = ()
    session_count: tuple[tuple[int, ...], ...] = ()
    unknown_metric: tuple[tuple[str, ...], ...] = ()
    baseline: float | None = None
    expected_status: str = "normal"
    expected_reasons: tuple[str, ...] = ()
    source_pattern: str | None = None
    extra_rows: tuple[list[str], ...] = ()


def _kpi_v7_days(*values: float) -> tuple[tuple[float, float, float], ...]:
    """把三个日值展开为每天三个采样点，保持趋势可断言。"""
    return tuple((value, value, value) for value in values)


def _kpi_v7_value(value: object) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _kpi_v7_row(
    *,
    pod: str,
    container: str = "",
    start: str,
    period: int = 15,
    reliability: str = "Reliable",
    cause: str = "",
    cpu: object = "",
    memory: object = "",
    success_rate: object = "",
    failure_count: object = "",
    session_count: object = "",
    unknown_metric: object = "",
) -> list[str]:
    try:
        parsed = datetime.fromisoformat(start)
    except ValueError:
        parsed = None
    end = (parsed + timedelta(minutes=period)).strftime("%Y-%m-%d %H:%M:%S") if parsed else ""
    return [
        "default",
        pod,
        container,
        start,
        end,
        str(period),
        reliability,
        cause,
        _kpi_v7_value(cpu),
        _kpi_v7_value(memory),
        _kpi_v7_value(success_rate),
        _kpi_v7_value(failure_count),
        _kpi_v7_value(session_count),
        _kpi_v7_value(unknown_metric),
    ]


def _kpi_v7_object_key(spec: _KpiV7ObjectSpec) -> str:
    return f"default/{spec.pod}/{spec.container}" if spec.container else f"default/{spec.pod}"


_KPI_V7_POD_SPECS: tuple[_KpiV7ObjectSpec, ...] = (
    _KpiV7ObjectSpec(
        pod="pod-cpu-high",
        cpu=_kpi_v7_days(70.0, 85.0, 92.5),
        memory=_kpi_v7_days(40.0, 44.0, 48.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(10, 11, 12),
        baseline=80.0,
        expected_status="attention",
        expected_reasons=("cpu_above_baseline",),
        extra_rows=(
            _kpi_v7_row(
                pod="pod-cpu-high",
                start="2026-09-15 23:00:00",
                cpu=99.9,
                memory=50.0,
                success_rate=100.0,
                failure_count=0,
                session_count=1,
            ),
            _kpi_v7_row(
                pod="pod-cpu-high",
                start="2026-09-18 07:00:00",
                reliability="Unreliable",
                cpu=99.9,
                memory=50.0,
                success_rate=100.0,
                failure_count=0,
                session_count=1,
            ),
            _kpi_v7_row(
                pod="pod-cpu-high",
                start="2026-09-18 07:30:00",
                cause="SensorFault",
                cpu=99.9,
                memory=50.0,
                success_rate=100.0,
                failure_count=0,
                session_count=1,
            ),
            _kpi_v7_row(
                pod="pod-cpu-high",
                start="not-a-valid-time",
                cpu=99.9,
                memory=50.0,
                success_rate=100.0,
                failure_count=0,
                session_count=1,
            ),
        ),
    ),
    _KpiV7ObjectSpec(
        pod="pod-cpu-normal",
        cpu=_kpi_v7_days(60.0, 65.0, 75.0),
        memory=_kpi_v7_days(41.0, 42.0, 43.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(20, 21, 22),
        baseline=80.0,
        expected_status="normal",
        extra_rows=(
            _kpi_v7_row(
                pod="pod-cpu-normal",
                start="2026-09-17 08:00:00",
                cpu=65.0,
                memory=42.0,
                success_rate=100.0,
                failure_count=0,
                session_count=21,
            ),
        ),
    ),
    _KpiV7ObjectSpec(
        pod="pod-no-baseline",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(45.0, 46.0, 47.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(30, 31, 32),
        expected_status="no_baseline",
    ),
    _KpiV7ObjectSpec(
        pod="pod-success-low",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(45.0, 46.0, 47.0),
        success_rate=_kpi_v7_days(99.5, 99.0, 98.5),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(40, 41, 42),
        expected_status="attention",
        expected_reasons=("success_rate_below_100",),
    ),
    _KpiV7ObjectSpec(
        pod="pod-failures",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(45.0, 46.0, 47.0),
        success_rate=_kpi_v7_days(99.8, 99.7, 99.6),
        failure_count=_kpi_v7_days(1, 2, 4),
        session_count=_kpi_v7_days(50, 51, 52),
        expected_status="attention",
        expected_reasons=("failure_count_positive",),
    ),
    _KpiV7ObjectSpec(
        pod="pod-memory",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(55.0, 62.0, 78.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(60, 61, 62),
        expected_status="observe",
        expected_reasons=("memory_trend_display_only",),
    ),
    _KpiV7ObjectSpec(
        pod="pod-no-points",
        expected_status="unjudgeable",
        expected_reasons=("no_effective_points",),
        extra_rows=(
            _kpi_v7_row(pod="pod-no-points", start="2026-09-18 08:00:00", reliability="Unreliable", cpu=88.8),
            _kpi_v7_row(pod="pod-no-points", start="2026-09-18 08:15:00", cause="SensorFault", cpu=77.7),
            _kpi_v7_row(pod="pod-no-points", start="not-a-valid-time", cpu=66.6),
        ),
    ),
    _KpiV7ObjectSpec(
        pod="pod-display-only",
        cpu=_kpi_v7_days(10.0, 10.0, 10.0),
        memory=_kpi_v7_days(20.0, 21.0, 22.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(42, 43, 44),
        unknown_metric=(("7.5", "7.5", "7.5"), ("8.5", "8.5", "8.5"), ("9.5", "9.5", "9.5")),
        expected_status="display_only",
        expected_reasons=("display_only",),
        extra_rows=(
            _kpi_v7_row(pod="pod-display-only", start="2026-09-18 08:30:00", cpu="", memory=22.0, session_count=45),
        ),
    ),
    _KpiV7ObjectSpec(
        pod="pod-missing",
        expected_status="skip",
        expected_reasons=("source_file_missing",),
        source_pattern=f"^kpi/{KPI_V7_FIXTURE_MISSING_FILE}$",
    ),
)

_KPI_V7_CONTAINER_SPECS: tuple[_KpiV7ObjectSpec, ...] = (
    _KpiV7ObjectSpec(
        pod="pod-container",
        container="container-cpu-high",
        cpu=_kpi_v7_days(80.0, 85.0, 91.0),
        memory=_kpi_v7_days(50.0, 55.0, 60.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(10, 11, 12),
        baseline=75.0,
        expected_status="attention",
        expected_reasons=("cpu_above_baseline",),
        extra_rows=(
            _kpi_v7_row(
                pod="pod-container",
                container="container-cpu-high",
                start="2026-09-18 07:30:00",
                cause="SensorFault",
                cpu=99.9,
            ),
        ),
    ),
    _KpiV7ObjectSpec(
        pod="pod-container",
        container="container-cpu-normal",
        cpu=_kpi_v7_days(60.0, 65.0, 70.0),
        memory=_kpi_v7_days(51.0, 52.0, 53.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(20, 21, 22),
        baseline=75.0,
        expected_status="normal",
    ),
    _KpiV7ObjectSpec(
        pod="pod-container",
        container="container-no-baseline",
        cpu=_kpi_v7_days(40.0, 45.0, 50.0),
        memory=_kpi_v7_days(52.0, 53.0, 54.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(30, 31, 32),
        expected_status="no_baseline",
    ),
    _KpiV7ObjectSpec(
        pod="pod-container",
        container="container-memory",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(60.0, 68.0, 80.0),
        success_rate=_kpi_v7_days(100.0, 100.0, 100.0),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(40, 41, 42),
        expected_status="observe",
        expected_reasons=("memory_trend_display_only",),
    ),
    _KpiV7ObjectSpec(
        pod="pod-container",
        container="container-success-low",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(53.0, 54.0, 55.0),
        success_rate=_kpi_v7_days(99.0, 98.0, 97.5),
        failure_count=_kpi_v7_days(0, 0, 0),
        session_count=_kpi_v7_days(50, 51, 52),
        expected_status="attention",
        expected_reasons=("success_rate_below_100",),
    ),
    _KpiV7ObjectSpec(
        pod="pod-container",
        container="container-failures",
        cpu=_kpi_v7_days(50.0, 55.0, 60.0),
        memory=_kpi_v7_days(54.0, 55.0, 56.0),
        success_rate=_kpi_v7_days(99.8, 99.7, 99.6),
        failure_count=_kpi_v7_days(1, 2, 3),
        session_count=_kpi_v7_days(60, 61, 62),
        expected_status="attention",
        expected_reasons=("failure_count_positive",),
    ),
)


def _kpi_v7_object_rows(spec: _KpiV7ObjectSpec) -> list[list[str]]:
    rows: list[list[str]] = []
    if spec.cpu or spec.memory or spec.success_rate or spec.failure_count or spec.session_count:
        for day_index, (day, clocks) in enumerate(_KPI_V7_DAY_TIMES):
            for point_index, clock in enumerate(clocks):
                rows.append(
                    _kpi_v7_row(
                        pod=spec.pod,
                        container=spec.container,
                        start=f"{day} {clock}",
                        cpu=spec.cpu[day_index][point_index] if spec.cpu else "",
                        memory=spec.memory[day_index][point_index] if spec.memory else "",
                        success_rate=spec.success_rate[day_index][point_index] if spec.success_rate else "",
                        failure_count=spec.failure_count[day_index][point_index] if spec.failure_count else "",
                        session_count=spec.session_count[day_index][point_index] if spec.session_count else "",
                        unknown_metric=spec.unknown_metric[day_index][point_index] if spec.unknown_metric else "",
                    )
                )
    rows.extend(spec.extra_rows)
    return rows


def _kpi_v7_csv(rows: list[list[str]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(KPI_V7_CSV_COLUMNS)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _kpi_v7_single_point_rows(*, pod: str, container: str = "", cpu: float) -> list[list[str]]:
    return [
        _kpi_v7_row(
            pod=pod,
            container=container,
            start=KPI_V7_FIXTURE_ANCHOR_TIME,
            cpu=cpu,
            memory=50.0,
            success_rate=100.0,
            failure_count=0,
            session_count=1,
        )
    ]


def _kpi_v7_object_entries(specs: tuple[_KpiV7ObjectSpec, ...], unit_id: str) -> list[dict[str, object]]:
    return [
        {
            "object_key": _kpi_v7_object_key(spec),
            "measurement_unit_id": unit_id,
            "namespace": "default",
            "pod_name": spec.pod,
            "container_name": spec.container,
            "expected_status": spec.expected_status,
            "expected_reasons": list(spec.expected_reasons),
        }
        for spec in specs
    ]


def _kpi_v7_binding_entries(specs: tuple[_KpiV7ObjectSpec, ...], unit_id: str) -> list[dict[str, object]]:
    return [
        {
            "object_key": _kpi_v7_object_key(spec),
            "measurement_unit_id": unit_id,
            "metric_ids": [
                "cpu_max_usage",
                "success_rate",
                "failure_count",
                "physical_memory_usage",
                "session_count",
            ],
            "source_path_patterns": [spec.source_pattern or f"^kpi/{unit_id}_[^/]+_0_[^/]+\\.csv$"],
            "expected_status": spec.expected_status,
            "expected_reasons": list(spec.expected_reasons),
        }
        for spec in specs
    ]


def _kpi_v7_manifest() -> dict[str, object]:
    all_specs = (*_KPI_V7_POD_SPECS, *_KPI_V7_CONTAINER_SPECS)
    return {
        "schema_version": 1,
        "package_kind": "kpi_v7_representative",
        "fixture_id": KPI_V7_FIXTURE_ID,
        "package_name": KPI_V7_FIXTURE_PACKAGE_NAME,
        "synthetic": True,
        "git_allowed": False,
        "real_data": False,
        "call_session_metric_count": len(CALL_METRIC_COLUMNS),
        "call_session_team_focus_count": len(CALL_METRIC_COLUMNS),
        "data_date": KPI_V7_FIXTURE_DATA_DATE,
        "window": {
            "start_date": KPI_V7_FIXTURE_WINDOW_START,
            "end_date": KPI_V7_FIXTURE_WINDOW_END,
            "timezone": "Asia/Shanghai",
            "anchor_start_time": KPI_V7_FIXTURE_ANCHOR_TIME,
        },
        "measurement_units": [
            {
                "measurement_unit_id": "pod_metric_unit",
                "measurement_unit_type": "POD",
                "display_name": "Pod 指标测量单元",
                "source_patterns": ["^kpi/pod_metric_unit_[^/]+_0_[^/]+\\.csv$"],
            },
            {
                "measurement_unit_id": "container_metric_unit",
                "measurement_unit_type": "CONTAINER",
                "display_name": "Container 指标测量单元",
                "source_patterns": ["^kpi/container_metric_unit_[^/]+_0_[^/]+\\.csv$"],
            },
        ],
        "metric_definitions": [
            {
                "metric_id": "cpu_max_usage",
                "source_column": "CPU Max Usage(%)",
                "behavior": "cpu_guard",
                "aggregation": "daily_max",
                "unit": "%",
                "uses_baseline": True,
            },
            {
                "metric_id": "success_rate",
                "source_column": "Success Rate(%)",
                "behavior": "success_rate",
                "aggregation": "daily_min",
                "unit": "%",
                "uses_baseline": False,
            },
            {
                "metric_id": "failure_count",
                "source_column": "Failure Count",
                "behavior": "failure_count",
                "aggregation": "daily_sum",
                "unit": "count",
                "uses_baseline": False,
            },
            {
                "metric_id": "physical_memory_usage",
                "source_column": "Physical Memory Usage(%)",
                "behavior": "display_only",
                "aggregation": "trend",
                "unit": "%",
                "uses_baseline": False,
            },
            {
                "metric_id": "session_count",
                "source_column": "Session Count",
                "behavior": "display_only",
                "aggregation": "trend",
                "unit": "count",
                "uses_baseline": False,
            },
        ],
        "unknown_metrics": [
            {
                "source_column": "Custom Unknown Metric",
                "behavior": "unknown_display_only",
                "pending_confirmation": True,
            }
        ],
        "objects": [
            *_kpi_v7_object_entries(_KPI_V7_POD_SPECS, "pod_metric_unit"),
            *_kpi_v7_object_entries(_KPI_V7_CONTAINER_SPECS, "container_metric_unit"),
        ],
        "bindings": [
            *_kpi_v7_binding_entries(_KPI_V7_POD_SPECS, "pod_metric_unit"),
            *_kpi_v7_binding_entries(_KPI_V7_CONTAINER_SPECS, "container_metric_unit"),
        ],
        "baselines": [
            {
                "object_key": _kpi_v7_object_key(spec),
                "metric_id": "cpu_max_usage",
                "value": spec.baseline,
                "unit": "%",
                "revision": 1,
            }
            for spec in all_specs
            if spec.baseline is not None
        ],
        "expected": {
            "cpu_over_baseline": [
                {
                    "object_key": _kpi_v7_object_key(spec),
                    "today_max": max(spec.cpu[2]),
                    "baseline": spec.baseline,
                }
                for spec in all_specs
                if "cpu_above_baseline" in spec.expected_reasons
            ],
            "cpu_within_baseline": [
                {
                    "object_key": _kpi_v7_object_key(spec),
                    "today_max": max(spec.cpu[2]),
                    "baseline": spec.baseline,
                }
                for spec in all_specs
                if spec.baseline is not None and spec.expected_status == "normal"
            ],
            "success_rate_below_100": [
                {
                    "object_key": _kpi_v7_object_key(spec),
                    "today_min": min(spec.success_rate[2]),
                }
                for spec in all_specs
                if "success_rate_below_100" in spec.expected_reasons
            ],
            "failure_count_positive": [
                {
                    "object_key": _kpi_v7_object_key(spec),
                    "today_sum": sum(spec.failure_count[2]),
                }
                for spec in all_specs
                if "failure_count_positive" in spec.expected_reasons
            ],
            "memory_trend": [
                {
                    "object_key": _kpi_v7_object_key(spec),
                    "daily_max": [max(day) for day in spec.memory],
                }
                for spec in all_specs
                if "memory_trend_display_only" in spec.expected_reasons
            ],
            "no_baseline_objects": [
                _kpi_v7_object_key(spec) for spec in all_specs if spec.expected_status == "no_baseline"
            ],
            "no_effective_points_objects": [
                _kpi_v7_object_key(spec) for spec in all_specs if spec.expected_status == "unjudgeable"
            ],
            "display_only_objects": [
                _kpi_v7_object_key(spec) for spec in all_specs if spec.expected_status == "display_only"
            ],
            "missing_file_objects": [_kpi_v7_object_key(spec) for spec in all_specs if spec.expected_status == "skip"],
            "invalid_metric_values": [
                {
                    "object_key": "default/pod-display-only",
                    "source_column": "CPU Max Usage(%)",
                    "start_time": "2026-09-18 08:30:00",
                }
            ],
        },
        "files": [
            {
                "name": name,
                "measurement_unit_id": unit_id,
                "period_minutes": period,
                "volume": volume,
                "role": role,
                "present": present,
            }
            for name, unit_id, period, volume, role, present in _KPI_V7_FILES
        ],
        "scenarios": list(KPI_V7_FIXTURE_SCENARIOS),
        "duplicate_points": {
            "object_key": "default/pod-cpu-normal",
            "start_time": "2026-09-17 08:00:00",
            "count": 2,
        },
        "derived_probes": {
            "boundary-no-matching-files": (
                "在隔离临时任务中删除或排除全部 pod/container 分卷 0 CSV 后重跑，断言返回 skip 与明确 skip_reason。"
            ),
            "boundary-corrupted-evidence": (
                "在隔离临时任务中损坏单个 evidence 文件后读取，断言结果快照仍可用且下钻返回稳定不可用状态。"
            ),
        },
    }


def _kpi_v7_member_content(name: str, unit_id: str, role: str) -> bytes:
    if name == "pod_metric_unit_15_0_202609180000.csv":
        return _kpi_v7_csv([row for spec in _KPI_V7_POD_SPECS for row in _kpi_v7_object_rows(spec)])
    if name == "container_metric_unit_15_0_202609180000.csv":
        return _kpi_v7_csv([row for spec in _KPI_V7_CONTAINER_SPECS for row in _kpi_v7_object_rows(spec)])
    if name == KPI_V7_CALL_SELECTED_FILE:
        return _kpi_v7_call_csv()

    container = "container-cpu-high" if unit_id == "container_metric_unit" else ""
    pod = "pod-container" if container else "pod-cpu-high"
    cpu = 10.0 if role == "period_candidate" else 99.9
    return _kpi_v7_csv(_kpi_v7_single_point_rows(pod=pod, container=container, cpu=cpu))


def build_kpi_v7_fixture(directory: Path) -> Path:
    """生成固定、幂等的 KPI v7 代表性合成包，覆盖 SC-012 与关键排除边界。"""
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / KPI_V7_FIXTURE_PACKAGE_NAME
    members = {
        name: _kpi_v7_member_content(name, unit_id, role)
        for name, unit_id, _period, _volume, role, present in _KPI_V7_FILES
        if present
    }
    performance = _zip_bytes(members)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            f"{UMF_SCENE_ROOT}/Performance Measurement Results/{KPI_V7_FIXTURE_PERF_RESULT_NAME}",
            performance,
        )
        _add_bytes(
            archive,
            KPI_V7_FIXTURE_MANIFEST_PATH,
            json.dumps(_kpi_v7_manifest(), ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"),
        )
    return output


def _kpi_v7_call_csv() -> bytes:
    """生成覆盖 32 个系统呼叫指标的固定样例；全部指标属于团队关注标签。"""
    fieldnames = [
        "Service Name",
        "Reliability",
        "Cause",
        "StarTime",
        "EndTime",
        "Period(Minute)",
        *CALL_METRIC_COLUMNS,
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for day_offset in (0, 1, 2):
        start = datetime(2026, 9, 16 + day_offset, 8, 0, 0)
        end = start + timedelta(minutes=15)
        row: dict[str, str] = {
            "Service Name": KPI_V7_CALL_OBJECT_KEY,
            "Reliability": "Reliable",
            "Cause": "",
            "StarTime": start.strftime("%Y-%m-%d %H:%M:%S"),
            "EndTime": end.strftime("%Y-%m-%d %H:%M:%S"),
            "Period(Minute)": "15",
        }
        for column in CALL_METRIC_COLUMNS:
            row[column] = "100.000" if "(%)" in column else "0"
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8")


def _kpi_v6_workbench_source_file(network_element_type: str) -> str:
    return f"ne333_Call_Media_{network_element_type.upper()}_15_0_20261105000000.csv"


def _kpi_v6_workbench_csv(network_element_type: str) -> str:
    metric_columns = list(
        dict.fromkeys(raw_name for metric in _KPI_V6_WORKBENCH_METRICS for raw_name in metric["raw_source_names"])
    )
    fieldnames = ["container", "测量开始时间", "测量结束时间", "周期(分钟)", *metric_columns]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    start = datetime(2026, 11, 5, 10, 0, 0)
    source_values = {
        "Number of Media Resource Creation Requests(times)": ("180", "200"),
        "Number of Success Responses to Media Resource Creation Requests(times)": ("150", "129"),
        "Number of Failure Responses to Media Resource Creation Requests(times)": ("30", "71"),
        "Number of Media Resource Modification Requests(times)": ("40", "42"),
        "Number of Success Responses to Media Resource Modification Requests(times)": ("36", "35"),
        "Number of Failure Responses to Media Resource Modification Requests(times)": ("4", "7"),
        "Number of Media Resource Deletion Requests(times)": ("", ""),
        "Number of Success Responses to Media Resource Deletion Requests(times)": ("12", "8"),
        "Number of Failure Responses to Media Resource Deletion Requests(times)": ("1", "6"),
        "Number of Audio/Video Termination Resource Update Requests(times)": ("26", "24"),
        "Number of Success Responses to Audio/Video Termination Resource Update Requests(times)": ("24", "22"),
        "Number of Failure Responses to Audio/Video Termination Resource Update Requests(times)": ("2", "2"),
        "Number of Requests for Setting Associations Between Audio and Video Stream Resources(times)": ("33", "31"),
        "Number of Success Responses to Requests for Setting Associations Between "
        "Audio and Video Stream Resources(times)": (
            "31",
            "29",
        ),
        "Number of Failure Responses to Requests for Setting Associations Between "
        "Audio and Video Stream Resources(times)": (
            "2",
            "2",
        ),
        "Number of Data Channel Resource Update Requests(times)": ("70", "75"),
        "Number of Success Responses to Data Channel Resource Update Requests(times)": ("64", "70"),
        "Number of Failure Responses to Data Channel Resource Update Requests(times)": ("6", "5"),
        _KPI_V6_WORKBENCH_CREATION_RATE_ALIASES[0]: ("75.0", "63.7"),
        _KPI_V6_WORKBENCH_CREATION_RATE_ALIASES[1]: ("", ""),
        _KPI_V6_WORKBENCH_DATA_CHANNEL_RATE_ALIASES[0]: ("91.4", "93.3"),
        _KPI_V6_WORKBENCH_DATA_CHANNEL_RATE_ALIASES[1]: ("", ""),
    }
    if network_element_type == "CSP":
        source_values[_KPI_V6_WORKBENCH_CREATION_RATE_ALIASES[0]] = ("", "")
        source_values[_KPI_V6_WORKBENCH_DATA_CHANNEL_RATE_ALIASES[0]] = ("74.0", "78.0")

    for index, day_offset in enumerate(range(6, -1, -1)):
        measured_at = start - timedelta(days=day_offset)
        row: dict[str, object] = {
            "container": "pod-call-media-a",
            "测量开始时间": measured_at.strftime("%Y-%m-%d %H:%M:%S"),
            "测量结束时间": (measured_at + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S"),
            "周期(分钟)": 15,
        }
        for column in metric_columns:
            yesterday, today = source_values[column]
            row[column] = (yesterday, yesterday, yesterday, yesterday, yesterday, yesterday, today)[index]
        writer.writerow(row)
    return (
        f"设备类型：{network_element_type}\n测量单元名称：{KPI_V6_WORKBENCH_MEASUREMENT_UNIT_NAME}\n{buffer.getvalue()}"
    )


def _kpi_v6_workbench_manifest(network_element_type: str) -> dict[str, object]:
    metrics = [
        {
            "measurement_unit_id": KPI_V6_WORKBENCH_MEASUREMENT_UNIT_ID,
            "measurement_unit_name": KPI_V6_WORKBENCH_MEASUREMENT_UNIT_NAME,
            **metric,
            "role": "base",
            "is_percentage": bool(metric.get("is_percentage", False)),
        }
        for metric in _KPI_V6_WORKBENCH_METRICS
    ]
    if network_element_type == "CSP":
        creation_success_rate = next(
            metric for metric in metrics if metric["metric_resource_id"] == "ME_MEDIA_CREATION_SUCCESS_RATE"
        )
        creation_success_rate["expected_needs_attention_group"] = "unjudgeable"
    focus_metric_ids = [str(metric["metric_resource_id"]) for metric in metrics if metric["team_focus"]]
    manifest: dict[str, object] = {
        "schema_version": 1,
        "package_kind": "kpi_v6_workbench",
        "network_element_type": network_element_type,
        "measurement_unit_id": KPI_V6_WORKBENCH_MEASUREMENT_UNIT_ID,
        "measurement_unit_name": KPI_V6_WORKBENCH_MEASUREMENT_UNIT_NAME,
        "source_file": _kpi_v6_workbench_source_file(network_element_type),
        "data_date": "2026-11-05",
        "metric_count": len(metrics),
        "team_focus_count": len(focus_metric_ids),
        "team_focus_metric_resource_ids": focus_metric_ids,
        "team_focus_scope": {
            "network_element_type": network_element_type,
            "shared_across_tasks": True,
            "contains_device_dimension": False,
        },
        "same_metric_ids_across_network_types": True,
        "historical_recovery": [
            {
                "object_kind": "metric",
                "metric_resource_id": "ME_MEDIA_MODIFICATION_REQUESTS",
                "legacy_enabled": False,
                "expects_recovery_audit": True,
                "inspection_effect": "none",
            },
            {
                "object_kind": "binding",
                "metric_resource_id": "ME_MEDIA_CREATION_SUCCESS_RATE",
                "raw_source_name": _KPI_V6_WORKBENCH_CREATION_RATE_ALIASES[0],
                "legacy_enabled": False,
                "expects_recovery_audit": True,
                "inspection_effect": "none",
            },
            {
                "object_kind": "derived",
                "metric_resource_id": "ME_DERIVED_MEDIA_CREATION_QUALITY",
                "legacy_enabled": False,
                "expects_recovery_audit": True,
                "inspection_effect": "none",
            },
        ],
        "rule_assignments": [
            {
                "rule_code": "kpi.media.call_quality",
                "network_element_types": ["CSP", "UMF"],
            },
            {
                "rule_code": "kpi.media.umf_only",
                "network_element_types": ["UMF"],
            },
            {
                "rule_code": "kpi.media.unassigned",
                "network_element_types": [],
            },
        ],
        "log_supplement": {
            "package_name": KPI_V6_LOG_SUPPLEMENT_PACKAGE_NAME,
            "default_rule_network_element_type": None,
            "allowed_rule_network_element_types": ["UMF", "CSP"],
        },
        "success_rate_alias_groups": {
            "ME_MEDIA_CREATION_SUCCESS_RATE": list(_KPI_V6_WORKBENCH_CREATION_RATE_ALIASES),
            "ME_DATA_CHANNEL_UPDATE_SUCCESS_RATE": list(_KPI_V6_WORKBENCH_DATA_CHANNEL_RATE_ALIASES),
        },
        "metrics": metrics,
    }
    if network_element_type == "CSP":
        manifest["missing_success_rate_source"] = {
            "metric_resource_id": "ME_MEDIA_CREATION_SUCCESS_RATE",
            "raw_source_name": _KPI_V6_WORKBENCH_CREATION_RATE_ALIASES[0],
            "expected_value": None,
            "related_evidence_is_non_calculation_input": True,
        }
    return manifest


def build_kpi_v6_workbench_fixture(directory: Path, *, network_element_type: str = "UMF") -> Path:
    """生成固定、幂等的 KPI v6 20 指标夹具；成功率仅读取源列，不做重算。"""
    normalized_scope = network_element_type.upper()
    if normalized_scope not in KPI_V6_WORKBENCH_PACKAGE_NAMES:
        raise ValueError(f"不支持的网元类型: {network_element_type}")

    directory.mkdir(parents=True, exist_ok=True)
    output = directory / KPI_V6_WORKBENCH_PACKAGE_NAMES[normalized_scope]
    performance_buffer = io.BytesIO()
    with zipfile.ZipFile(performance_buffer, "w", zipfile.ZIP_DEFLATED) as performance:
        _add_bytes(
            performance,
            _kpi_v6_workbench_source_file(normalized_scope),
            _kpi_v6_workbench_csv(normalized_scope).encode("utf-8"),
        )

    scene_root = UMF_SCENE_ROOT.replace("UMF", normalized_scope)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            f"{scene_root}/Performance Measurement Results/PerfResult_20261105000000.zip",
            performance_buffer.getvalue(),
        )
        _add_bytes(
            archive,
            KPI_V6_WORKBENCH_MANIFEST_PATH,
            json.dumps(
                _kpi_v6_workbench_manifest(normalized_scope),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ).encode("utf-8"),
        )
    return output


def build_kpi_v6_log_supplement_fixture(directory: Path) -> Path:
    """生成固定、幂等的日志补充包；规则适用网元类型只在任务元数据中选择。"""
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / KPI_V6_LOG_SUPPLEMENT_PACKAGE_NAME
    log_source = "CspService/logs/paas-192.168.2.2/CspService.log"
    manifest = {
        "schema_version": 1,
        "package_kind": "log_supplement",
        "package_name": KPI_V6_LOG_SUPPLEMENT_PACKAGE_NAME,
        "rule_network_element_type": None,
        "allowed_rule_network_element_types": ["UMF", "CSP"],
        "log_source_files": [log_source],
        "product": None,
        "classification_profile": "GENERIC",
    }
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            log_source,
            b"2026-11-05T10:00:00Z INFO synthetic log supplement\n",
        )
        _add_bytes(
            archive,
            KPI_V6_WORKBENCH_MANIFEST_PATH,
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"),
        )
    return output


def _kpi_v8_boundary_members() -> dict[str, bytes]:
    """构造覆盖发现、结构、编码和资源导入冲突的 v8 边界成员。"""
    common_time = "2026-12-03 09:00:00,2026-12-03 09:15:00,15,"
    members = {
        "pod_metric_unit_5_0_202612030000.csv": (
            "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Max Usage(%)\n"
            "pod-a,pod-a," + common_time + "Reliable,,71.20\n"
        ).encode("utf-8"),
        "pod_metric_unit_15_0_202612030000.csv": (
            "Pod Metric Unit,Namespace,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
            "CPU Max Usage(%),Physical Memory Usage(%)\n"
            "Pod Metric Unit,ns-a,pod-a," + common_time + "Reliable,,88.40,72.10\n"
        ).encode("utf-8"),
        "pod_metric_unit_30_0_202612030000.csv": (
            "Pod Metric Unit,Pod Name,Container Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
            "CPU Max Usage(%)\n"
            "Pod Metric Unit,pod-a,container-a," + common_time + "Reliable,,83.10\n"
        ).encode("utf-8"),
        "pod_metric_unit_60_0_202612030000.csv": (
            "Pod Metric Unit,Pod Name,Node Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
            "CPU Max Usage(%),Session Count\n"
            "Pod Metric Unit,pod-a,node-a," + common_time + "Reliable,,92.70,123\n"
        ).encode("utf-8"),
        "node_metric_unit_1440_0_202612030000.csv": (
            b"Node Metric Unit,Node Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Max Usage(%)\n"
            b"Node Metric Unit,node-a,2026-12-03 00:00:00,2026-12-03 23:59:59,1440,Reliable,,78.00\n"
        ),
        "runtime_export_15_0_202612030000.csv": (
            "Measurement Unit Name,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Max Usage(%)\n"
            "Pod Metric Unit,pod-a," + common_time + "Reliable,,70.00\n"
        ).encode("utf-8"),
        "collector_pod_metric_unit_15_0_202612030000.csv": (
            "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,CPU Max Usage(%)\n"
            "Pod Metric Unit,collector-pod," + common_time + "Reliable,,55.00\n"
        ).encode("utf-8"),
        "pod_metric_unit_export_15_0_202612030000.csv": (
            "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,Physical Memory Usage(%)\n"
            "Pod Metric Unit,export-pod," + common_time + "Reliable,,65.00\n"
        ).encode("utf-8"),
        "pod_metric_unit_15_1_202612030000.csv": (
            "Pod Metric Unit,Namespace,Pod Name,StarTime,EndTime,Period(Minute),Reliability,Cause,"
            "CPU Max Usage(%),CPU Max Usage(%),CPU Usage（%）\n"
            "Pod Metric Unit,,pod-a," + common_time + "Reliable,,80.00,81.00,82.00\n"
        ).encode("utf-8"),
        "call_session_15_0_202612030000.csv": (
            "Pod Metric Unit,Pod Name,StarTime,EndTime,Period(Minute),Cause,Call Requests,Call Success Rate(%)\n"
            "Pod Metric Unit,pod-a," + common_time + ",1200,99.90\n"
        ).encode("utf-8"),
        "KPI/README.md": b"# KPI fixture\nThis file is intentionally not CSV.\n",
        "KPI/resource_import/conflicts.csv": (
            "resource_type,resource_code,name_en,name_zh,metric_key\n"
            "MU,mu__pod_metric_unit,Pod Metric Unit,Pod 指标单元,\n"
            "ME,ME__211,Success Rate(%),成功率,cpu_usage\n"
            "ME,ME_211,CPU Usage(%),CPU使用率,cpu_usage\n"
            "ME,XX_UNKNOWN_211,Unknown Metric,未知指标,cpu_usage\n"
        ).encode(),
    }
    members["gbk_unit_15_0_202612030000.csv"] = (
        "测量单元名称：Pod Metric Unit\n"
        "服务名,Pod Name,测量开始时间,测量结束时间,周期(分钟),可靠性,原因,CPU最大使用率(%)\n"
        "Pod Metric Unit,gdk-pod,2026-12-03 09:00:00,2026-12-03 09:15:00,15,Reliable,,68.00\n"
    ).encode("gbk")
    return members


def build_kpi_v8_boundary_fixture(directory: Path) -> Path:
    """生成幂等的 KPI v8 边界夹具包；真实数据保护约束下只包含合成内容。"""
    perf_buffer = _zip_bytes(_kpi_v8_boundary_members(), KPI_V8_BOUNDARY_DATE)
    manifest = {
        "fixture_id": "kpi_v8_boundary_fixture_20261203",
        "schema_version": "patrolx.fixture.kpi_v8_boundary/1",
        "package_name": KPI_V8_BOUNDARY_PACKAGE_NAME,
        "performance_member": KPI_V8_BOUNDARY_PERF_MEMBER,
        "scenarios": list(KPI_V8_BOUNDARY_SCENARIOS),
    }
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / KPI_V8_BOUNDARY_PACKAGE_NAME
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        _add_bytes(
            archive,
            KPI_V8_BOUNDARY_PERF_MEMBER,
            perf_buffer,
            KPI_V8_BOUNDARY_DATE,
        )
        _add_bytes(
            archive,
            KPI_V8_BOUNDARY_MANIFEST_PATH,
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"),
            KPI_V8_BOUNDARY_DATE,
        )
    return output


def build_real_package(
    directory: Path,
    *,
    include_kpi: bool = True,
    representative_kpi: bool = False,
) -> Path:
    """生成固定内容的真实结构样例包。

    ``include_kpi=False`` 生成 KPI 缺失边界包；``representative_kpi=True``
    只裁剪 UMF 场景中重复的 KPI 点文件，保留规则解析所需的中英文输入。
    """
    alarm_buffer = io.BytesIO()
    with zipfile.ZipFile(alarm_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        _add_bytes(zf, "alarm_history_202609010101137101_001.csv", ALARM_CSV_001.encode("utf-8"))
        _add_bytes(zf, "alarm_history_202609010101137101_002.csv", ALARM_CSV_002.encode("utf-8"))
        _add_bytes(zf, "alarm_history_202609010101137101_003.csv", ALARM_CSV_003.encode("utf-8"))
        _add_bytes(zf, "alarm_english_039.csv", ALARM_ENGLISH_CSV.encode("utf-8"))
        _add_bytes(zf, "alarm_chinese_039.csv", ALARM_CHINESE_CSV.encode("utf-8"))
        _add_bytes(zf, "alarm_mixed_039.csv", ALARM_MIXED_CSV.encode("utf-8"))
        _add_bytes(zf, "alarm_lookback_039.csv", ALARM_LOOKBACK_CSV.encode("utf-8"))
        _add_bytes(zf, "alarm_bad_encoding_039.csv", ALARM_BAD_ENCODING_BYTES)

    perf_buffer = io.BytesIO()
    with zipfile.ZipFile(perf_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for period in (5, 15, 30, 60):
            _add_bytes(
                zf,
                f"ne333_Call_Session_API_Statistics_{period}_0_202609020000.csv",
                _call_kpi(period).encode("utf-8"),
            )
        for period in (5, 15):
            _add_bytes(
                zf,
                f"ne333_Container_Metric_Unit_{period}_0_202609020000.csv",
                _container_resource(period).encode("utf-8"),
            )

    service_buffer = io.BytesIO()
    with zipfile.ZipFile(service_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        _add_bytes(
            zf,
            "CspService/logs/paas-192.168.2.2/CspService.log",
            CSP_LOG.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "CspService/logs/paas-192.168.2.2/CspService_20260901011314.log.gz",
            _gzip_bytes(CSP_HISTORY),
        )
        _add_bytes(
            zf,
            "CspService/logs/paas-192.168.2.3/CspService.log",
            CSP_LOG_STANDBY.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "UmfService/logs/paas-192.168.2.2/UmfService.log",
            UMF_LOG.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "UmfService/logs/paas-192.168.2.2/UmfService_20260901011314.log.gz",
            _gzip_bytes(UMF_HISTORY),
        )
        _add_bytes(
            zf,
            "UmfService/logs/paas-192.168.2.3/UmfService.log",
            UMF_LOG_STANDBY.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "UMFAcc/logs/paas-192.168.2.2/UMFAcc.log",
            UMFACC_LOG.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "UMFAcc/logs/paas-192.168.2.2/UMFAcc_20260901011314.log.gz",
            _gzip_bytes(UMFACC_HISTORY),
        )
        _add_bytes(
            zf,
            "UMFAcc/logs/paas-192.168.2.3/UMFAcc.log",
            UMFACC_LOG_STANDBY.encode("utf-8"),
        )

    umf_base = "Outer Device/Problem 038/wrapper/UMF Problem Scene"
    repeated_call_kpi = _call_kpi(15).encode("utf-8")
    umf_kpi_members = {
        f"ne333_Call_Session_API_Statistics_15_{index:02d}_202609180000.csv": repeated_call_kpi for index in range(73)
    }
    umf_kpi_members["ne333_Call_Session_API_Statistics_15_73_202609180000.csv"] = _english_call_kpi().encode("utf-8")
    if representative_kpi:
        umf_kpi_members = {
            "ne333_Call_Session_API_Statistics_15_00_202609180000.csv": repeated_call_kpi,
            "ne333_Call_Session_API_Statistics_15_73_202609180000.csv": umf_kpi_members[
                "ne333_Call_Session_API_Statistics_15_73_202609180000.csv"
            ],
        }
    umf_kpi_buffer = _zip_bytes(umf_kpi_members)
    mesh_metrics_buffer = _zip_bytes(
        {
            f"mesh-metric-{index:02d}.csv": (
                f"采集时间,指标名称,指标值\n2026-09-18 09:{index:02d}:00Z,mesh_connections,{100 + index}\n"
            ).encode()
            for index in range(14)
        }
    )
    mml_buffer = _zip_bytes(
        {
            "Config/Fragment.txt": b"ADD UMF:UNIT=1;\n",
            "Config/Parameters.cfg": b"parameter=value\n",
        }
    )
    unknown_buffer = _zip_bytes(
        {
            "PerfResult_should_not_route.csv": b"not,a,classified,kpi\nfixture,only\n",
        }
    )
    unsafe_alarm_buffer = _zip_bytes(
        {
            "../escape.csv": b"must,not,escape,classification,task,directory\n",
        }
    )
    corrupt_alarm_buffer = _corrupt_zip_member_crc(
        _zip_bytes(
            {
                "archive/valid_alarm.csv": CSP_ALARM_WITHOUT_PROBLEMS_CSV.encode("utf-8"),
                "archive/corrupted_alarm.csv": b"corrupted alarm member\n",
            }
        ),
        "archive/corrupted_alarm.csv",
    )

    directory.mkdir(parents=True, exist_ok=True)
    if not include_kpi:
        package_name = NO_KPI_PACKAGE_NAME
    elif representative_kpi:
        package_name = REPRESENTATIVE_KPI_PACKAGE_NAME
    else:
        package_name = PACKAGE_NAME
    output = directory / package_name
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as zf:
        _add_bytes(
            zf,
            f"{BASE}/Alarm Information/alarm_history_202609010101137101.zip",
            alarm_buffer.getvalue(),
        )
        _add_bytes(
            zf,
            f"{BASE}/Basic Information/LST ME.txt",
            LST_ME_TXT.encode("utf-8"),
        )
        _add_bytes(
            zf,
            f"{BASE}/Basic Information/system_info.ini",
            b"[app]\nname=app\nlog_level=INFO\n\n[system]\nnode_id=app-node-01\nregion=gd\ncollect_time=2026-09-01T10:00:00Z\n",
        )
        _add_bytes(
            zf,
            f"{BASE}/Basic Information/version.ini",
            b"[version]\nproduct=app\nrelease=R24.1\npatch=SP03\nbuild=20260901.01\n",
        )
        if include_kpi:
            _add_bytes(
                zf,
                f"{BASE}/KPI/PerfResult_202609010101137101.zip",
                perf_buffer.getvalue(),
            )
        _add_bytes(
            zf,
            f"{BASE}/Service Logs (Problem)/ServiceLog_20260901011314.zip",
            service_buffer.getvalue(),
        )
        _add_bytes(
            zf,
            f"{umf_base}/Basic Information About the UMF/Nested/config.ini",
            b"[umf]\nname=UMF Problem Scene\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/debugging commands/Diagnostic.JSON",
            b'{"status":"synthetic","node":"umf-01"}\n',
        )
        _add_bytes(
            zf,
            f"{umf_base}/Equipment Status/equipment.csv",
            b"slot,board,status\n1,UMF-BOARD-01,normal\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/MESH Information (Problem)/mesh.txt",
            b"mesh peer umf-02 state=normal\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/System Resources/resources.txt",
            b"cpu=32% memory=41%\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/operation logs/OPERATIONLOG_HISTORY_20260918.CSV",
            b"time,user,operation\n2026-09-18T09:00:00Z,admin,query\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/MML Configurations/EXP MML.txt",
            b"LST UMF:;\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/MML Configurations/EXPMML_20260918.zip",
            mml_buffer,
        )
        if include_kpi:
            _add_bytes(
                zf,
                f"{umf_base}/Performance Measurement Results/PerfResult_20260918.zip",
                umf_kpi_buffer,
            )
        _add_bytes(
            zf,
            f"{umf_base}/MESH Application Metrics/CollectExport_20260918.zip",
            mesh_metrics_buffer,
        )
        _add_bytes(
            zf,
            f"{umf_base}/Service Logs (Problem)/ServiceLogs_20260918.zip",
            _zip_bytes(_us3_service_log_members()),
        )
        _add_bytes(
            zf,
            f"{umf_base}/CHR Information/ServiceLogs_20260918.zip",
            _zip_bytes(_us3_chr_members()),
        )
        _add_bytes(
            zf,
            f"{umf_base}/Host Debugging Logs/DEBUG.tar.gz",
            _tar_gz_bytes(
                {
                    "nodes/paas-01/DEBUG.log.gz": _gzip_bytes("debug paas-01\n"),
                    "nodes/paas-01/README.txt": b"debug readme\n",
                    "nodes/paas-02/DEBUG.log.gz": _gzip_bytes("debug paas-02\n"),
                }
            ),
        )
        _add_bytes(
            zf,
            f"{umf_base}/Host System Logs/OS.tar.gz",
            _tar_gz_bytes(
                {
                    "nodes/paas-01/OS.log.gz": _gzip_bytes("system paas-01\n"),
                    "nodes/paas-01/uptime.txt": b"up 1 day\n",
                    "nodes/paas-02/OS.log.gz": _gzip_bytes("system paas-02\n"),
                }
            ),
        )
        _add_bytes(
            zf,
            f"{umf_base}/collectandcheck.ini",
            b"[collect]\ncheck=all\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/Unlisted/custom.dat",
            b"synthetic unknown file\n",
        )
        _add_bytes(
            zf,
            f"{umf_base}/Unlisted/UnknownBundle.ZIP",
            unknown_buffer,
        )
        _add_bytes(
            zf,
            "csp-device/0/Problems/Inventory/inventory.csv",
            b"device,type\ncsp-01,CSP\n",
        )
        _add_bytes(
            zf,
            f"{BASE}/Alarm Information/boundary/umf_alarm_boundary.csv",
            UMF_ALARM_BOUNDARY_CSV.encode("utf-8"),
        )
        _add_bytes(
            zf,
            f"{BASE}/Alarm Information/boundary/umf_alarm_empty.csv",
            b"",
        )
        _add_bytes(
            zf,
            f"{BASE}/Alarm Information/boundary/umf_alarm_header_only.csv",
            UMF_ALARM_HEADER.encode("utf-8"),
        )
        _add_bytes(
            zf,
            f"{BASE}/Alarm Information/boundary/umf_alarm_zero_records.csv",
            f"{UMF_ALARM_HEADER}\n".encode(),
        )
        _add_bytes(
            zf,
            "csp-device/0/Problems/Alarm Data/current/csp_alarm_primary.csv",
            CSP_ALARM_PRIMARY_CSV.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "csp-device/0/Alarm Data/current/csp_alarm_without_problems.csv",
            CSP_ALARM_WITHOUT_PROBLEMS_CSV.encode("utf-8"),
        )
        _add_bytes(
            zf,
            "csp-device/0/Problems/Inventory/runtime-inventory.csv",
            b"component,state\ncsp-core,running\n",
        )
        _add_bytes(
            zf,
            "csp-device/configuration/service.ini",
            b"[service]\nname=csp\nmode=synthetic\n",
        )
        _add_bytes(
            zf,
            "csp-device/0/Problems/Alarm Data/archive/alarm_corrupt_member.zip",
            corrupt_alarm_buffer,
        )
        _add_bytes(
            zf,
            "csp-device/0/Alarm Data/path-security/alarms.zip",
            unsafe_alarm_buffer,
        )
    return output


def isolate_umf_scene(source: Path, target: Path) -> Path:
    """只保留一个 UMF 场景，避免多个独立场景按契约共同回退到证据根。"""
    with zipfile.ZipFile(source) as source_archive, zipfile.ZipFile(target, "w") as target_archive:
        for info in source_archive.infolist():
            if info.filename == UMF_SCENE_ROOT or info.filename.startswith(f"{UMF_SCENE_ROOT}/"):
                target_archive.writestr(info, source_archive.read(info))
    return target


if __name__ == "__main__":
    import sys

    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd() / "uploads"
    uploads_path = build_real_package(target)
    print(f"已生成上传样例: {uploads_path} ({uploads_path.stat().st_size} bytes)")
    v7_path = build_kpi_v7_fixture(target)
    print(f"已生成 KPI v7 合成样例: {v7_path} ({v7_path.stat().st_size} bytes)")
