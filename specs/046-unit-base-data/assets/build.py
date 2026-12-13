"""生成 046 效果图（合成数据）。运行：python3 build.py && node shoot.mjs"""
from pathlib import Path

D = Path(__file__).parent
NAV = [
    ("工作台", [("巡检任务", "task"), ("设备台账", None)]),
    ("配置管理", [("测量单元", "unit"), ("标签管理", "tag"), ("规则管理", None), ("数据字典", None)]),
]


def shell(title, active, crumbs, body, right="管理员", extra=""):
    nav = ""
    for cap, items in NAV:
        nav += f'<div class="ng"><div class="nc">{cap}</div>'
        for name, key in items:
            on = " on" if key == active else ""
            nav += f'<div class="ni{on}"><i></i>{name}</div>'
        nav += "</div>"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8"><title>{title}</title>
<link rel="stylesheet" href="./mockup.css"></head><body><div class="artboard">
<aside class="sidebar"><div class="brand"><i></i>PatrolX</div>{nav}
<div class="sb"><b>管</b><div>管理员<span>维护写权限</span></div></div></aside>
<section class="main"><header class="topbar"><div>{crumbs}</div><div class="r"><span>2026-12-14</span><b>{right}</b></div></header>
<div class="content">{body}</div></section>{extra}</div></body></html>"""


def crumb(*parts):
    out = []
    for i, p in enumerate(parts):
        if i == len(parts) - 1:
            out.append(f"<b>{p}</b>" if i else p)
        else:
            out.append(p + ' <span style="color:#c4cad4">/</span> ')
    return "".join(out)


def ph(title, tags, sub, acts):
    t = "".join(tags)
    return f'<div class="ph"><div><h1>{title}{t}</h1><div class="sub">{sub}</div></div><div class="acts">{acts}</div></div>'


def st(kind, text, dot=True):
    return f'<span class="tag {kind}">{"<i></i>" if dot else ""}{text}</span>'


PASS, WARN, FAIL, SKIP = st("s", "通过"), st("w", "告警"), st("f", "失败"), st("k", "跳过")
NA = st("n", "未判定", False)
UNREL = st("o", "数据不可靠", False)
NEW = '<span class="tag n" style="color:#0958d9;border-color:#91caff;background:#e6f4ff">新</span>'


def table(cols, rows, selected=None, foot=""):
    cg = "".join(f'<col style="width:{w}px">' if w else "<col>" for _, w, _c in cols)
    th = "".join(f'<th class="{c}">{l}</th>' for l, _w, c in cols)
    body = ""
    for i, r in enumerate(rows):
        cls = ' class="cur"' if i == selected else ""
        body += f"<tr{cls}>" + "".join(f'<td class="{cols[j][2]}">{c}</td>' for j, c in enumerate(r)) + "</tr>"
    f = f'<div class="tf">{foot}</div>' if foot else ""
    return f'<table class="tbl"><colgroup>{cg}</colgroup><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>{f}'


def label(name, color):
    return f'<span class="lg" style="background:{color}1a;color:{color};border-color:{color}55"><i style="background:{color}"></i>{name}</span>'


CORE, MEDIA, TEAM, ONCALL = label("核心指标", "#722ED1"), label("媒体", "#13C2C2"), label("团队关注", "#1677FF"), label("值班关注", "#FA8C16")
pages = {}

# ---------- 01 首次执行：没有已确认单元 ----------
units_seen = [
    ("Pod Metric Unit", "2", "5 分钟、1440 分钟"), ("Container Metric Unit", "3", "5 分钟、1440 分钟"),
    ("Node Metric Unit", "2", "5 分钟"), ("Call Session API Statistics", "4", "5 分钟、30 分钟"),
    ("Media Capability API Statistics", "4", "5 分钟、30 分钟"), ("QoS Statistics Management", "2", "30 分钟"),
    ("Container Ports", "2", "5 分钟"), ("Container Process Metric Unit", "2", "5 分钟"),
    ("Node Partition Disk", "2", "5 分钟"),
]
rows = [(f"<b>{n}</b>", st("n", "待确认", False), f'<span class="num">{c}</span>', p,
         '<span class="mono m3">UMF_20261214093000</span>') for n, c, p in units_seen]
body = ph("KPI 巡检结果", [SKIP], "网元类型 UMF <span>·</span> 执行时间 2026-12-14 09:32:10",
          '<button class="btn">查看任务报告</button>')
body += """<div class="strip">
<div class="m"><span class="l">已匹配测量单元</span><span class="v num">0</span><span class="n">没有已确认的单元</span></div>
<div class="m"><span class="l">新识别到测量单元</span><span class="v num">24</span><span class="n">待管理员确认</span></div>
<div class="m"><span class="l">待确认单元的文件</span><span class="v num">73</span><span class="n">共 73 个 KPI 文件</span></div>
<div class="m"><span class="l">不在本网元范围</span><span class="v num">0</span><span class="n">已确认但未归属 UMF</span></div>
<div class="m"><span class="l">格式错误</span><span class="v num">0</span><span class="n">表头无法解析</span></div>
<div class="m"><span class="l">网元类型不匹配</span><span class="v num">0</span><span class="n">与任务所选类型不一致</span></div></div>"""
body += f"""<div class="card" style="flex:0 0 auto"><div class="ch"><h2>{SKIP} KPI 指标巡检 <span class="mono m3">kpi.measurement</span></h2></div>
<div style="padding:14px 16px;display:flex;align-items:center;gap:16px">
<div style="flex:1"><div>当前网元类型（UMF）下没有已确认的测量单元，本次未执行指标判定。</div>
<div class="m3" style="margin-top:4px">已识别 24 个测量单元候选。确认后，之后新建的任务即可开始判定。</div></div>
<button class="btn p">去确认测量单元 →</button></div></div>"""
body += f"""<div class="card"><div class="ch"><h2>识别到的测量单元</h2><span class="m3">按文件中的测量单元名称去重</span></div>
{table([("测量单元名称", 380, ""), ("状态", 110, ""), ("文件数", 90, "nu"), ("可用周期", 240, ""), ("首次识别任务", 0, "")], rows,
       foot='<span>共 24 个测量单元</span><span class="r">在「测量单元 › 待确认候选」中查看全部</span>')}</div>"""
pages["01-kpi-results-first-run"] = shell("01 首次执行的 KPI 结果", "task", crumb("巡检任务", "UMF_20261214093000", "KPI 巡检结果"), body)

# ---------- 02 候选列表 ----------
pend = [("Container Metric Unit", "UMF", "3"), ("Container Ports", "UMF", "2"), ("Container Process Metric Unit", "UMF", "2"),
        ("Media Capability API Statistics", "UMF", "4"), ("Media Service Statistics", "UMF", "4"),
        ("Concurrent Media Processing Statistics", "UMF", "4"), ("Third-Party Media Capability Platform API Statistics", "UMF", "4"),
        ("Node Partition Disk", "UMF", "2"), ("License Resource Usage Measurement", "UMF", "4")]
ops = '<button class="btn t">确认为新单元</button><button class="btn t">归入已有</button><button class="btn d">忽略</button>'
rows = [(f"<b>{n}</b>", f'<span class="tag n">{ne}</span>', f'<span class="num">{c}</span>',
         '<span class="m2">2026-12-14 09:32</span>', '<span class="m2">2026-12-14 10:20</span>', ops) for n, ne, c in pend]
body = ph("测量单元候选", [], "来自任务文件中的测量单元名称，按名称自动去重，重复识别不会新增记录",
          '<button class="btn">导入资源目录</button>')
body += """<div class="tabs"><span class="tab on">待确认<em>18</em></span><span class="tab">已确认<em>5</em></span><span class="tab">已忽略<em>1</em></span></div>"""
body += """<div class="note"><i></i><span>测量单元是全局基础数据。确认时选择它归属的网元类型；之后可在「测量单元」中随时修改归属。</span></div>"""
body += f"""<div class="card"><div class="ch"><h2>待确认候选</h2><div class="tools"><span class="inp">搜索测量单元名称</span><span class="sel">全部网元类型</span></div></div>
{table([("测量单元名称", 330, ""), ("来源网元类型", 120, ""), ("出现文件数", 100, "nu"), ("首次识别", 150, ""), ("最近识别", 150, ""), ("操作", 0, "")], rows, selected=0,
       foot='<span>共 18 个待确认候选</span><span class="r">每页 10 条</span>')}</div>"""
pages["02-unit-candidates"] = shell("02 测量单元候选", "unit", crumb("配置管理", "测量单元", "待确认候选"), body)

# ---------- 03 确认抽屉 ----------
drawer = """<div class="scrim"></div><div class="drawer"><div class="dh"><h2>确认测量单元<span>✕</span></h2>
<div class="s">来源任务 UMF_20261214093000<br>kpi/ne331_Container_Metric_Unit_5_0_20261214092800.csv</div></div>
<div class="db">
<div class="opt on"><i></i><div><b>新建测量单元</b><span>系统中还没有这个测量单元</span></div></div>
<div class="opt"><i></i><div><b>归入已有测量单元</b><span>该名称是某个已有单元的另一种写法，作为别名</span></div></div>
<div style="height:14px"></div>
<div class="f"><label>单元编码<em>*</em></label><div class="ctl mono">container_metric_unit</div><div class="h">根据名称自动给出，可修改</div></div>
<div class="f"><label>中文名</label><div class="ctl ph">选填，例如：容器指标单元</div></div>
<div class="f"><label>英文名<em>*</em></label><div class="ctl">Container Metric Unit</div></div>
<div class="f"><label>归属网元类型<em>*</em></label><div class="chips"><span class="chip on">UMF</span><span class="chip">CSP</span><span class="chip">IMS</span><span class="chip">PCRF</span></div>
<div class="h">可选择多个；任务只使用与其网元类型相符的测量单元</div></div>
<div class="note" style="flex:0 0 auto"><i></i><span>确认并启用后，该单元可用于 UMF 网元类型的新任务。</span></div>
</div><div class="df"><button class="btn">取消</button><button class="btn p">确认并启用</button></div></div>"""
pages["03-unit-confirm"] = shell("03 确认测量单元", "unit", crumb("配置管理", "测量单元", "待确认候选"), body, extra=drawer)

# ---------- 04 测量单元列表 ----------
units = [
    ("pod_metric_unit", "Pod Metric Unit", "Pod 指标单元", "17", "3", "v3", "2026-12-14 10:02"),
    ("container_metric_unit", "Container Metric Unit", "容器指标单元", "17", "2", "v1", "2026-12-14 10:06"),
    ("node_metric_unit", "Node Metric Unit", "节点指标单元", "7", "1", "v1", "2026-12-14 10:09"),
    ("call_session_api_statistics", "Call Session API Statistics", "呼叫会话 API 统计", "38", "4", "v2", "2026-12-14 10:15"),
    ("qos_statistics_management", "QoS Statistics Management", "QoS 统计管理", "33", "0", "v1", "2026-12-14 10:18"),
]
rows = [(f'<span class="mono m2">{c}</span>', f"<b>{en}</b><div class=\"m3\">{zh}</div>", '<span class="tag n">UMF</span>',
         f'<span class="num">{m} 个</span> <span class="m3">判定 {j}</span>', '<span class="sw on"></span>', f'<span class="m2">{v}</span>',
         '<span class="m2">识别确认</span>', f'<span class="m2 num">{t}</span>') for c, en, zh, m, j, v, t in units]
body = ph("测量单元", [], "全局基础数据，可归属多个网元类型；任务只使用已确认、已启用且归属相符的单元", '<button class="btn">导入资源目录</button>')
body += """<div class="strip"><div class="m"><span class="l">已确认测量单元</span><span class="v num">5</span><span class="n">来源：识别确认或导入</span></div>
<div class="m"><span class="l">已启用</span><span class="v num">5</span><span class="n">停用的单元不参与新任务</span></div>
<div class="m"><span class="l">待确认候选</span><span class="v num">18</span><span class="n">重复识别不新增记录</span></div>
<div class="m"><span class="l">归属 UMF</span><span class="v num">5</span><span class="n">当前环境只接入 UMF</span></div></div>"""
body += f"""<div class="card"><div class="ch"><h2>全部测量单元</h2><div class="tools"><span class="inp">搜索编码或名称</span><span class="sel">全部网元类型</span><span class="sel">全部状态</span></div></div>
{table([("单元编码", 210, ""), ("名称", 250, ""), ("归属网元类型", 120, ""), ("指标", 120, ""), ("启用", 70, ""), ("版本", 60, ""), ("来源", 100, ""), ("最近更新", 0, "")], rows, selected=0,
       foot='<span>共 5 个测量单元</span><span class="r">每页 10 条</span>')}</div>"""
pages["04-measurement-units"] = shell("04 测量单元", "unit", crumb("配置管理", "测量单元"), body)

# ---------- 05 单元下的指标 ----------
def metric(en, sub, u, tags, thr, last, isnew=False):
    n = f" {NEW}" if isnew else ""
    return (f"<b>{en}</b>{n}<div class=\"m3 mono\">{sub}</div>", f'<span class="m2">{u}</span>', tags, thr, last,
            '<button class="btn t">配置阈值</button>')
rows = [
    metric("CPU Usage(%)", "ME_10382 · CPU 使用率", "%", CORE, '<span class="m2">高于 <b class="num">90</b> 告警 · 高于 <b class="num">95</b> 失败</span>', WARN),
    metric("Physical Memory Usage(%)", "ME_10391 · 物理内存使用率", "%", CORE, '<span class="m2">高于 <b class="num">85</b> 告警 · 高于 <b class="num">90</b> 失败</span>', PASS),
    metric("CPU Max Usage(%)", "ME_10383", "%", "—", '<span class="m2">高于 <b class="num">95</b> 告警</span>', PASS),
    metric("Used Physical Memory(MB)", "ME_10388", "MB", "—", '<span class="m3">未配置</span>', NA),
    metric("Total Physical Memory(MB)", "ME_10387", "MB", "—", '<span class="m3">未配置</span>', NA),
    metric("Used CPU Cores(core)", "ME_10385", "core", "—", '<span class="m3">未配置</span>', NA),
    metric("Total CPU Cores(core)", "ME_10384", "core", "—", '<span class="m3">未配置</span>', NA),
    metric("Data Receive Rate(byte/s)", "ME_10402", "byte/s", "—", '<span class="m3">未配置</span>', UNREL),
    metric("Data Send Rate(byte/s)", "ME_10403", "byte/s", "—", '<span class="m3">未配置</span>', NA),
    metric("Number of Restart Times(times)", "自动登记 · 未匹配名称对照表", "times", "—", '<span class="m3">未配置</span>', NA, True),
]
body = ph("Pod Metric Unit", ['<span class="tag n">UMF</span>', st("s", "启用"), '<span class="tag n">v3</span>'],
          "单元编码 <span class='mono'>pod_metric_unit</span> <span>·</span> 中文名 Pod 指标单元 <span>·</span> 归属网元类型 UMF",
          '<button class="btn">编辑单元</button>')
body += """<div class="note"><i></i><span>最近一次任务新登记 <b>1</b> 个指标，默认仅展示，不参与判定。</span><a>查看新指标 →</a></div>"""
body += """<div class="tabs"><span class="tab on">全部<em>17</em></span><span class="tab">判定中<em>3</em></span><span class="tab">仅展示<em>14</em></span></div>"""
body += f"""<div class="card"><div class="ch"><h2>指标</h2><div class="tools"><span class="inp">搜索指标名称</span><span class="sel">全部标签</span></div></div>
{table([("指标", 420, ""), ("计量单位", 90, ""), ("标签", 150, ""), ("阈值", 270, ""), ("最近任务", 120, ""), ("操作", 0, "")], rows,
       foot='<span>共 17 个指标 · 配置阈值后才会参与判定</span><span class="r">每页 20 条</span>')}</div>"""
pages["05-unit-metrics"] = shell("05 单元下的指标", "unit", crumb("配置管理", "测量单元", "Pod Metric Unit"), body)

# ---------- 06 阈值抽屉 ----------
drawer = """<div class="scrim"></div><div class="drawer"><div class="dh"><h2>配置阈值<span>✕</span></h2>
<div class="s">Pod Metric Unit · CPU Usage(%)</div></div><div class="db">
<div class="f"><label>比较方向<em>*</em></label><div class="ctl" style="justify-content:space-between">高于<span style="color:#8b95a5">▾</span></div></div>
<div style="display:flex;gap:12px"><div class="f" style="flex:1"><label>告警值</label><div class="ctl"><span class="num">90</span><span class="m3" style="margin-left:auto">%</span></div></div>
<div class="f" style="flex:1"><label>失败值</label><div class="ctl"><span class="num">95</span><span class="m3" style="margin-left:auto">%</span></div></div></div>
<div class="f" style="margin-top:-4px"><div class="h">告警值和失败值至少填写一项</div></div>
<div class="prev">判定规则：数值高于 <b>90</b> → <span class="w">告警</span>；高于 <b>95</b> → <span class="f">失败</span>；其余 → 通过。<br>
每个采样点独立判定；对象的状态取最差的采样点。</div>
<div style="height:14px"></div>
<div class="note" style="flex:0 0 auto"><i></i><span>保存后对之后启动的任务生效；正在执行的任务沿用原阈值。</span></div>
</div><div class="df"><button class="btn d" style="margin-right:auto">清除阈值</button><button class="btn">取消</button><button class="btn p">保存</button></div></div>"""
pages["06-threshold"] = shell("06 配置阈值", "unit", crumb("配置管理", "测量单元", "Pod Metric Unit"), body, extra=drawer)

# ---------- 07 标签 ----------
tags = [("团队关注", "#1677FF", "预置", "12", "10"), ("媒体", "#13C2C2", "预置", "8", "20"),
        ("核心指标", "#722ED1", "预置", "6", "30"), ("值班关注", "#FA8C16", "预置", "4", "40"),
        ("接入质量", None, "自定义", "2", "50")]
rows = []
for n, c, src, cnt, so in tags:
    lg = label(n, c) if c else f'<span class="lg" style="border-color:#d9d9d9;color:rgba(0,0,0,.65)"><i style="background:#d9d9d9"></i>{n}</span>'
    rows.append((lg, f'<span class="m2">{src}</span>', f'<span class="num">{cnt}</span>', f'<span class="num">{so}</span>',
                 '<span class="tag s"><i></i>启用</span>', '<button class="btn t">编辑</button><button class="btn t">停用</button>'))
body = ph("标签管理", [], "标签只用于筛选和分组，不参与异常判定", '<button class="btn p">新建标签</button>')
body += f"""<div style="flex:1;min-height:0;display:flex;gap:12px">
<div class="card" style="flex:1"><div class="ch"><h2>全部标签</h2><div class="tools"><span class="inp" style="width:200px">搜索标签</span></div></div>
{table([("标签", 220, ""), ("来源", 100, ""), ("已打标指标", 120, "nu"), ("排序", 90, "nu"), ("状态", 110, ""), ("操作", 0, "")], rows, selected=2,
       foot='<span>共 5 个标签</span><span class="r">预置标签可修改、停用，不能删除</span>')}</div>
<div class="card" style="flex:0 0 400px"><div class="ch"><h2>编辑标签</h2></div>
<div style="padding:16px 20px">
<div class="f"><label>名称<em>*</em></label><div class="ctl">核心指标</div></div>
<div class="f"><label>颜色</label><div style="display:flex;gap:10px;align-items:center"><span style="width:34px;height:34px;border-radius:6px;background:#722ED1"></span><div class="ctl" style="flex:1"><span class="mono">#722ED1</span></div></div><div class="h">可以留空；填写时使用 #RRGGBB 格式</div></div>
<div class="f"><label>排序</label><div class="ctl" style="width:120px"><span class="num">30</span></div></div>
<div class="f"><label>预览</label><div>{CORE} {label("媒体", "#13C2C2")} <span class="lg" style="border-color:#d9d9d9;color:rgba(0,0,0,.65)"><i style="background:#d9d9d9"></i>无颜色</span></div></div>
<div class="note" style="flex:0 0 auto"><i></i><span>修改后，结果页按最新名称和颜色显示。</span></div>
</div><div class="df" style="margin-top:auto"><button class="btn">取消</button><button class="btn p">保存</button></div></div></div>"""
pages["07-tags"] = shell("07 标签管理", "tag", crumb("配置管理", "标签管理"), body)

# ---------- 08 配置后的结果 ----------
def v(val, kind=None):
    if kind == "u":
        return UNREL
    color = {"f": "var(--fail-t)", "w": "var(--warn-t)"}.get(kind, "var(--t1)")
    return f'<span class="num" style="color:{color};font-weight:{"600" if kind else "400"}">{val}</span>'
pods = [
    ("umf-core-7d9f-xk2qv", v("96.4", "f"), v("62.1"), v("0"), FAIL),
    ("umf-core-7d9f-4lz8t", v("91.2", "w"), v("58.7"), v("0"), WARN),
    ("umf-voice-5c6b-p4x7r", v("38.9"), v("", "u"), v("0"), PASS),
    ("umf-voice-5c6b-f9q2w", v("43.0"), v("71.3"), v("0"), PASS),
    ("umf-voice-5c6b-k8mn3", v("41.6"), v("66.8"), v("1"), PASS),
    ("umf-media-2r7q-w5ce1", v("55.2"), v("64.0"), v("0"), PASS),
    ("umf-media-2r7q-h3vb9", v("52.8"), v("61.4"), v("0"), PASS),
    ("umf-signaling-9t4m-q1az6", v("47.3"), v("59.9"), v("0"), PASS),
    ("umf-signaling-9t4m-n7xs2", v("45.9"), v("57.6"), v("0"), PASS),
]
rows = [(f'<span class="mono">{n}</span>', a, b, c, s) for n, a, b, c, s in pods]
ul = [("Pod Metric Unit", "w", "17 个指标"), ("Container Metric Unit", "f", "17 个指标"), ("Node Metric Unit", "s", "7 个指标"),
      ("Call Session API Statistics", "s", "38 个指标"), ("QoS Statistics Management", "s", "33 个指标")]
ulh = "".join(f'<div class="row{" on" if i == 0 else ""}"><span class="st" style="background:var(--{"warn" if k=="w" else "fail" if k=="f" else "pass"})"></span><span class="nm">{n}</span><span class="c">{c}</span></div>' for i, (n, k, c) in enumerate(ul))
body = ph("KPI 巡检结果", [WARN], "网元类型 UMF <span>·</span> 执行时间 2026-12-14 10:21:03 <span>·</span> 各单元选中的周期见单元列表", '<button class="btn">查看任务报告</button>')
body += """<div class="strip"><div class="m"><span class="l">已匹配测量单元</span><span class="v num">5<small>失败 1 · 告警 1 · 通过 3</small></span><span class="n">共 5 个已启用的单元</span></div>
<div class="m"><span class="l">参与判定的指标</span><span class="v num">10<small>失败 2 项 · 告警 3 项</small></span><span class="n">已配置阈值</span></div>
<div class="m"><span class="l">仅展示的指标</span><span class="v num">102</span><span class="n">未判定</span></div>
<div class="m"><span class="l">数据不可靠</span><span class="v num">187<small>行</small></span><span class="n">保留并标记，不参与判定</span></div>
<div class="m"><span class="l">未纳入的文件</span><span class="v num">60</span><span class="n">属于待确认的 18 个单元</span></div></div>"""
body += f"""<div class="split"><div class="card ul"><div class="ch"><h2>测量单元</h2></div><div class="list">{ulh}</div></div>
<div class="card ur"><div class="ch"><h2>Pod Metric Unit</h2><span class="m3">周期 5 分钟 · 分卷 0</span><div class="tools"><span class="legend"><i style="background:var(--fail)"></i>失败<i style="background:var(--warn)"></i>告警<i style="background:var(--pass)"></i>通过</span><span class="sel">全部对象 25</span></div></div>
{table([("对象", 210, ""), ("CPU Usage(%)", 140, "nu"), ("Physical Memory Usage(%)", 160, "nu"), ("Number of Restart Times(times)", 190, "nu"), ("状态", 90, "")], rows, selected=2,
       foot='<span>数值为该对象最差采样点的值 · 共 25 个对象</span><span class="r">未判定的 14 个指标已收起</span>')}</div></div>"""
pages["08-kpi-results"] = shell("08 配置后的 KPI 结果", "task", crumb("巡检任务", "UMF_20261214093000", "KPI 巡检结果"), body)

for name, html in pages.items():
    (D / f"{name}.html").write_text(html, encoding="utf-8")

# ---------- 00 总览 ----------
names = list(pages)
cap = {"01": "首次执行：没有已确认的单元，规则跳过", "02": "测量单元候选：待确认 / 已确认 / 已忽略", "03": "确认候选：新建单元或归入已有单元",
       "04": "测量单元：全局基础数据，归属网元类型", "05": "单元下的指标：仅展示 / 判定中 / 数据不可靠", "06": "配置阈值：方向 + 告警值 + 失败值",
       "07": "标签管理：预置标签与编辑", "08": "配置后的 KPI 巡检结果"}
cells = "".join(f'<figure><img src="./{n}.png"><figcaption>{cap[n[:2]]}</figcaption></figure>' for n in names)
sheet = f"""<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8"><link rel="stylesheet" href="./mockup.css">
<style>body{{width:1464px;height:auto;background:#e9ecf1;padding:20px 12px 16px}}
h1{{font-size:18px;margin:0 0 4px 12px}}p{{font-size:12px;color:rgba(0,0,0,.45);margin:0 0 12px 12px}}
.g{{display:grid;grid-template-columns:repeat(3,472px);gap:16px}}
figure{{margin:0;background:#fff;border-radius:8px;padding:8px;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
img{{width:456px;display:block;border:1px solid #f0f0f0;border-radius:4px}}
figcaption{{font-size:12px;color:rgba(0,0,0,.65);padding:6px 2px 0}}</style></head><body>
<h1>通用网元巡检平台 · KPI 基础数据与判定 · 效果图（合成数据）</h1>
<p>PatrolX · specs/046-unit-base-data · 2026-12-14 · 页面按使用顺序排列：首次执行 → 确认单元 → 维护单元 → 配置指标与阈值 → 标签 → 判定结果</p>
<div class="g">{cells}</div></body></html>"""
(D / "00-contact-sheet.html").write_text(sheet, encoding="utf-8")
print("built", len(pages) + 1)
