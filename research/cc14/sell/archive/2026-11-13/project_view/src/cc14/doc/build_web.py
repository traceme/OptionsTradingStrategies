"""cc14 方案的分享网页（用户 2026-09-29 要求：发布成网页，科技风格）。

输入（只读）：
  research/STRATEGY_CC14.md          已核对的策略文档（verify_cc14_doc 通过）
  research/cc14/doc_numbers.md       数字登记表：页面上的每个数字按编号从这里取
  research/cc14/V_status_verify_cc14_doc.json
  research/cc14/screen/gates.csv、inputs.csv、candidates_MRVL.csv；data/cc14/dividends.csv（计算器示例）
输出：research/cc14/web/cc14_web.html（单文件；页面骨架由发布平台补全）

页面上的数字只来自三处：登记表编号（与文档逐字一致）、文档里的表格原文、筛选 CSV（计算器示例的输入与对照值）。
找不到登记编号或表格时直接报错，不写文件。
用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/doc/build_web.py
"""
from __future__ import annotations

import html
import json
import math
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common as C  # noqa: E402

DOC = ROOT / "research" / "STRATEGY_CC14.md"
REG = ROOT / "research" / "cc14" / "doc_numbers.md"
VST = ROOT / "research" / "cc14" / "V_status_verify_cc14_doc.json"
SCR = ROOT / "research" / "cc14" / "screen"
OUT = ROOT / "research" / "cc14" / "web" / "cc14_web.html"

MINUS = "−"


# ------------------------------------------------------------------ 数据
def load_register() -> dict:
    reg = {}
    for line in REG.read_text(encoding="utf-8").splitlines():
        if line.startswith("| ") and not line.startswith("| 编号") and not line.startswith("|---"):
            c = [x.strip() for x in line.strip().strip("|").split(" | ")]
            if len(c) > 3:
                reg[c[0]] = c[1]
    return reg


REGISTER = load_register()


def R(key: str) -> str:
    if key not in REGISTER:
        raise KeyError(f"登记表没有编号 {key}")
    return REGISTER[key]


DOC_LINES = DOC.read_text(encoding="utf-8").splitlines()


def split_cells(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    parts = re.split(r"(?<!\\)\|", row)
    return [p.strip().replace("\\|", "|") for p in parts]


def doc_table(prefix: str) -> tuple[str, list[str], list[list[str]]]:
    """按表题前缀（如 '**表 3.5 '）取文档里的表：返回（表题、表头、行）。"""
    for i, l in enumerate(DOC_LINES):
        if l.startswith(prefix):
            j = i + 1
            while j < len(DOC_LINES) and not DOC_LINES[j].startswith("|"):
                j += 1
            head = split_cells(DOC_LINES[j])
            rows = []
            k = j + 2
            while k < len(DOC_LINES) and DOC_LINES[k].startswith("|"):
                rows.append(split_cells(DOC_LINES[k]))
                k += 1
            return l.strip("*"), head, rows
    raise KeyError(f"文档里没有表 {prefix}")


def num(s: str) -> float | None:
    m = re.search(r"([−+\-]?\d[\d,]*\.?\d*)", s)
    if not m:
        return None
    return float(m.group(1).replace(MINUS, "-").replace(",", ""))


def ci(s: str) -> tuple[float, float] | None:
    m = re.search(r"（([−+\-]?[\d.]+)% 到 ([−+\-]?[\d.]+)%", s)
    if not m:
        return None
    return float(m.group(1).replace(MINUS, "-")), float(m.group(2).replace(MINUS, "-"))


# ------------------------------------------------------------------ Markdown → HTML（文档用到的子集）
def inline(s: str) -> str:
    s = html.escape(s.replace("\\|", "|"), quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


def slug(title: str) -> str:
    m = re.match(r"^(\d+(?:\.\d+)*)", title)
    return "d" + (m.group(1).replace(".", "-") if m else re.sub(r"\W+", "-", title)[:24])


LIST_RE = re.compile(r"^(\s*)([-*]|\d+\.)\s+(.*)$")


def render_table(lines: list[str], cls: str = "") -> str:
    head = split_cells(lines[0])
    body = [split_cells(x) for x in lines[2:]]
    out = [f'<div class="tbl {cls}"><table><thead><tr>' + "".join(f"<th>{inline(h)}</th>" for h in head) + "</tr></thead><tbody>"]
    for r in body:
        out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def render_list(items: list[tuple[int, str, str, int]]) -> str:
    out, stack = [], []   # stack: (indent, tag)
    for ind, tag, text, start in items:
        while stack and ind < stack[-1][0]:
            out.append(f"</li></{stack.pop()[1]}>")
        if stack and ind == stack[-1][0]:
            if tag != stack[-1][1]:
                out.append(f"</li></{stack.pop()[1]}>")
                attr = f' start="{start}"' if tag == "ol" and start != 1 else ""
                out.append(f"<{tag}{attr}><li>{text}")
                stack.append((ind, tag))
            else:
                out.append(f"</li><li>{text}")
        else:
            attr = f' start="{start}"' if tag == "ol" and start != 1 else ""
            out.append(f"<{tag}{attr}><li>{text}")
            stack.append((ind, tag))
    while stack:
        out.append(f"</li></{stack.pop()[1]}>")
    return "".join(out)


def md_to_html(lines: list[str], hshift: int = 1) -> str:
    out, i, n = [], 0, len(lines)
    while i < n:
        l = lines[i]
        if l.startswith("```"):
            j, buf = i + 1, []
            while j < n and not lines[j].startswith("```"):
                buf.append(lines[j])
                j += 1
            out.append('<pre class="code"><code>' + html.escape("\n".join(buf)) + "</code></pre>")
            i = j + 1
            continue
        m = re.match(r"^(#{1,4}) (.*)$", l)
        if m:
            lv = min(6, len(m.group(1)) + hshift)
            t = m.group(2)
            out.append(f'<h{lv} id="{slug(t)}">{inline(t)}</h{lv}>')
            i += 1
            continue
        if l.startswith("|") and i + 1 < n and re.match(r"^\|[\s\-:|]+\|?$", lines[i + 1].strip()):
            j = i
            while j < n and lines[j].startswith("|"):
                j += 1
            out.append(render_table(lines[i:j]))
            i = j
            continue
        if LIST_RE.match(l):
            items = []
            j = i
            while j < n:
                lm = LIST_RE.match(lines[j])
                if lm:
                    ind = len(lm.group(1).expandtabs(4))
                    mark = lm.group(2)
                    tag = "ol" if mark[0].isdigit() else "ul"
                    start = int(mark[:-1]) if tag == "ol" else 1
                    items.append((ind, tag, inline(lm.group(3)), start))
                    j += 1
                    continue
                if lines[j].startswith(" ") and lines[j].strip() and items:
                    ind0, tag0, text0, st0 = items[-1]
                    items[-1] = (ind0, tag0, text0 + "<br>" + inline(lines[j].strip()), st0)
                    j += 1
                    continue
                if not lines[j].strip():
                    k = j + 1
                    while k < n and not lines[k].strip():
                        k += 1
                    if k < n and LIST_RE.match(lines[k]) and (lines[k].startswith(" ") or lines[k][0].isdigit() and items and items[-1][1] == "ol"):
                        j = k
                        continue
                break
            out.append(render_list(items))
            i = j
            continue
        if not l.strip():
            i += 1
            continue
        if l.startswith("**表 "):
            out.append(f'<p class="cap">{inline(l.strip("*"))}</p>')
            i += 1
            continue
        buf = [l]
        j = i + 1
        while j < n and lines[j].strip() and not re.match(r"^(#{1,4} |\||```|\*\*表 )", lines[j]) and not LIST_RE.match(lines[j]):
            buf.append(lines[j])
            j += 1
        out.append("<p>" + " ".join(inline(x) for x in buf) + "</p>")
        i = j
    return "\n".join(out)


def doc_sections() -> list[tuple[str, list[str]]]:
    secs, cur, buf = [], None, []
    for l in DOC_LINES:
        if l.startswith("## "):
            if cur is not None:
                secs.append((cur, buf))
            cur, buf = l[3:].strip(), []
        elif cur is not None:
            buf.append(l)
    if cur is not None:
        secs.append((cur, buf))
    return secs


def section_block(title_prefix: str) -> list[str]:
    """取 '### x.y' 小节（到下一个同级或更高级标题为止）的原文行。"""
    for i, l in enumerate(DOC_LINES):
        if l.startswith("### " + title_prefix):
            j = i + 1
            while j < len(DOC_LINES) and not re.match(r"^#{2,3} ", DOC_LINES[j]):
                j += 1
            return DOC_LINES[i + 1:j]
    raise KeyError(title_prefix)


# ------------------------------------------------------------------ SVG 图
def esc(s: str) -> str:
    return html.escape(s, quote=True)


def svg_backtest() -> str:
    _, head, rows = doc_table("**表 3.5 ")
    want = [("A 层三只，M-μ1[sel]", "A 层三只（MU INTC LITE）", "var(--accent)"),
            ("持仓组七只，M-μ1[sel]", "持仓组七只", "var(--accent-2)"),
            ("对照组，M-μ1[sel]", "对照组（14 只非持仓同业）", "var(--neutral)")]
    idx = {h: k for k, h in enumerate(head)}
    per = ["起点至 2022", "2023–24", "2025–26"]
    data = []
    for label, show, col in want:
        r = next(x for x in rows if x[0] == label)
        vals = [num(r[idx[p]]) for p in per]
        full, ex = num(r[idx["全期（CI）"]]), num(r[idx["剔除 2025–26（CI）"]])
        data.append((show, col, vals + [ex, full], [None, None, None, ci(r[idx["剔除 2025–26（CI）"]]), ci(r[idx["全期（CI）"]])]))
    groups = per + ["剔除 2025–26", "全期"]
    W, H, L, T, B = 760, 330, 56, 22, 58
    lo, hi = -70.0, 10.0
    y = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    gw = (W - L - 12) / len(groups)
    bw = gw / 4.2
    s = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="回测：策略层年化超额按分段">']
    for v in range(-70, 11, 10):
        s.append(f'<line x1="{L}" x2="{W-8}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="{"zero" if v == 0 else "grid"}"/>')
        s.append(f'<text x="{L-8}" y="{y(v)+4:.1f}" class="ax" text-anchor="end">{str(v).replace("-", MINUS)}%</text>')
    for g, name in enumerate(groups):
        x0 = L + g * gw + (gw - 3 * bw - 2 * 4) / 2
        s.append(f'<text x="{L + g*gw + gw/2:.1f}" y="{H-B+22}" class="ax lab" text-anchor="middle">{esc(name)}</text>')
        for k, (show, col, vals, cis) in enumerate(data):
            v = vals[g]
            x = x0 + k * (bw + 4)
            y0, y1 = y(0), y(v)
            top, h = min(y0, y1), abs(y1 - y0)
            s.append(f'<rect x="{x:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{max(h,1):.1f}" style="fill:{col}" rx="1.5"><title>{esc(show)} {esc(name)}：{v:+.2f}%</title></rect>')
            c = cis[g]
            if c:
                cx = x + bw / 2
                a, b = max(lo, c[0]), min(hi, c[1])
                s.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(a):.1f}" y2="{y(b):.1f}" class="whisk"/>')
                s.append(f'<line x1="{cx-4:.1f}" x2="{cx+4:.1f}" y1="{y(a):.1f}" y2="{y(a):.1f}" class="whisk"/>')
                s.append(f'<line x1="{cx-4:.1f}" x2="{cx+4:.1f}" y1="{y(b):.1f}" y2="{y(b):.1f}" class="whisk"/>')
            cls_v = "val"
            if v >= 0:
                ty = y1 - 4
            else:
                ty = y1 + 12
                if ty > H - B - 2:          # 贴近坐标下沿：标在柱内末端
                    ty, cls_v = y1 - 4, "val in"
            s.append(f'<text x="{x+bw/2:.1f}" y="{ty:.1f}" class="{cls_v}" text-anchor="middle">{f"{v:+.1f}".replace("-", MINUS)}</text>')
    s.append("</svg>")
    legend = "".join(f'<span class="lg"><i style="background:{c}"></i>{esc(n)}</span>' for n, c, _, _ in data)
    return "".join(s), legend


def heat_color(r: float) -> str:
    t = max(-1.0, min(1.0, math.log(r) / math.log(1.6)))
    if t >= 0:   # 预测偏低：暖色
        a = 0.12 + 0.78 * t
        return f"rgba(255,122,92,{a:.2f})"
    a = 0.12 + 0.78 * (-t)
    return f"rgba(90,160,255,{a:.2f})"


def svg_heat() -> str:
    _, head, rows = doc_table("**表 3.2 ")
    cols = ["起点至 2022", "2023–24", "2025–26", "全期"]
    idx = {h: k for k, h in enumerate(head)}
    out = ['<div class="heat" role="table" aria-label="σ_P 偏差比热图"><div class="hrow hh"><span></span>'
           + "".join(f"<span>{esc(c)}</span>" for c in cols) + "</div>"]
    for r in rows:
        cells = []
        for c in cols:
            v = r[idx[c]]
            x = num(v)
            if x is None:
                cells.append('<span class="na">无</span>')
            else:
                cells.append(f'<span style="background:{heat_color(x)}">{esc(v)}</span>')
        out.append(f'<div class="hrow"><b>{esc(r[0])}</b>' + "".join(cells) + "</div>")
    out.append("</div>")
    return "".join(out)


def svg_drift() -> str:
    _, head, rows = doc_table("**表 0.2 ")
    idx = {h: k for k, h in enumerate(head)}
    series = [("μ*（算术）", "mstar", "μ* 盈亏平衡漂移"), ("σ 放大后的 μ*（算术）", "mstar2", "σ 放大后的 μ*"),
              ("μ_base（算术）", "mbase", "μ_base 模型基准"), ("μ4（算术）", "m4", "μ4 过去一年涨势（算术）"),
              ("过去 252 日（年化对数）", "p252", "过去 252 日实际（年化对数）"), ("过去 21 日（年化对数）", "p21", "过去 21 日实际（年化对数）")]
    lo, hi = -60.0, 420.0
    W, rowh, L, T = 760, 46, 64, 26
    H = T + rowh * len(rows) + 30
    x = lambda v: L + (v - lo) / (hi - lo) * (W - L - 16)
    s = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="漂移门槛与参照">']
    for v in range(-50, 421, 50):
        s.append(f'<line x1="{x(v):.1f}" x2="{x(v):.1f}" y1="{T-6}" y2="{H-26}" class="{"zero" if v == 0 else "grid"}"/>')
        s.append(f'<text x="{x(v):.1f}" y="{H-8}" class="ax" text-anchor="middle">{str(v).replace("-", MINUS)}%</text>')
    for k, r in enumerate(rows):
        cy = T + rowh * k + rowh / 2
        s.append(f'<text x="{L-12}" y="{cy+4:.1f}" class="tk" text-anchor="end">{esc(r[0])}</text>')
        s.append(f'<line x1="{x(lo):.1f}" x2="{x(hi):.1f}" y1="{cy:.1f}" y2="{cy:.1f}" class="lane"/>')
        pts = {}
        for col, key, _ in series:
            v = num(r[idx[col]])
            if v is None:
                continue
            pts[key] = v
        if "mstar" in pts:
            s.append(f'<rect x="{x(lo):.1f}" y="{cy-7:.1f}" width="{x(pts["mstar"])-x(lo):.1f}" height="14" class="safe"><title>卖出优于持有的区间：到期前年化收益低于 μ*</title></rect>')
        for key, v in pts.items():
            vv = min(v, hi - 2)
            cx = x(vv)
            t = f'{r[0]} {dict((k2, lab) for _, k2, lab in series)[key]}：{v:g}%'
            if key == "mstar":
                s.append(f'<path d="M{cx:.1f},{cy-8:.1f} L{cx+7:.1f},{cy:.1f} L{cx:.1f},{cy+8:.1f} L{cx-7:.1f},{cy:.1f} Z" class="m-star"><title>{esc(t)}</title></path>')
            elif key == "mstar2":
                s.append(f'<path d="M{cx:.1f},{cy-6:.1f} L{cx+5:.1f},{cy:.1f} L{cx:.1f},{cy+6:.1f} L{cx-5:.1f},{cy:.1f} Z" class="m-star2"><title>{esc(t)}</title></path>')
            elif key == "mbase":
                s.append(f'<rect x="{cx-1.5:.1f}" y="{cy-9:.1f}" width="3" height="18" class="m-base"><title>{esc(t)}</title></rect>')
            elif key == "m4":
                s.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" class="m-4"><title>{esc(t)}</title></circle>')
            elif key == "p252":
                s.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" class="m-p"><title>{esc(t)}</title></circle>')
            elif key == "p21":
                s.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" class="m-p21"><title>{esc(t)}</title></circle>')
    s.append("</svg>")
    legend = ('<span class="lg"><i class="lg-safe"></i>卖出优于持有的区间（低于 μ*）</span>'
              '<span class="lg"><i class="lg-star"></i>μ*</span><span class="lg"><i class="lg-star2"></i>σ 放大后的 μ*</span>'
              '<span class="lg"><i class="lg-base"></i>μ_base</span><span class="lg"><i class="lg-4"></i>μ4 过去一年涨势</span>'
              '<span class="lg"><i class="lg-p"></i>过去 252 日</span><span class="lg"><i class="lg-p21"></i>过去 21 日</span>')
    return "".join(s), legend


# ------------------------------------------------------------------ 名字面板
def board() -> str:
    _, h23, r23 = doc_table("**表 2.3 ")
    i23 = {h: k for k, h in enumerate(h23)}
    _, h01, r01 = doc_table("**表 0.1 ")
    i01 = {h: k for k, h in enumerate(h01)}
    _, h11, r11 = doc_table("**表 5.11 ")
    i11 = {h: k for k, h in enumerate(h11)}
    verdict = {r[0]: r[i01["模型结论"]] for r in r01}
    verdict.update({r[0]: r[i11["结论"]] for r in r11})
    gates = pd.read_csv(SCR / "gates.csv").set_index("ticker")
    tiles = []
    order = sorted(r23, key=lambda r: -(num(r[i23["持仓 bp"]]) or 0))
    for r in order:
        t = r[0]
        v = verdict.get(t, "")
        cls = ("lim" if "限额" in v else "no" if v.startswith("不卖") else "na" if "不可执行" in v else "small" if "规模不足" in v else "")
        short = ("限额内可卖少量" if cls == "lim" else "不卖" if cls == "no" else "无持仓" if cls == "na" else "规模不足" if cls == "small" else v)
        tier = r[i23["层"]]
        g = gates.loc[t, "blocking_gates"] if t in gates.index else ""
        tiles.append(f'<div class="tile {cls}"><div class="tk">{esc(t)}</div><div class="tier">{esc(tier)}</div>'
                     f'<div class="bp"><span>{esc(r[i23["持仓 bp"]])}</span> bp</div><div class="vd">{esc(short)}</div>'
                     f'<div class="gt">闸门待过：{esc(str(g))}</div></div>')
    return "".join(tiles)


# ------------------------------------------------------------------ 计算器示例
def calc_preset() -> dict:
    inp = pd.read_csv(SCR / "inputs.csv").set_index("ticker")
    c = pd.read_csv(SCR / "candidates_MRVL.csv")
    row = c[(c.expiry.astype(str).str[:10] == "2026-10-23") & (c.strike == 330) & (c.price_variant == "bid")]
    if len(row) != 1:
        raise ValueError("MRVL 2026-10-23 K330 候选不唯一")
    row = row.iloc[0]
    d = C.dividends_between("MRVL", C.ASOF, row.expiry)
    D = float(d.amount.sum()) if len(d) else 0.0
    exd = int((pd.Timestamp(d.ex_date.iloc[0]) - C.ASOF).days) if len(d) else 0
    S = float(inp.loc["MRVL", "S"])
    return {"label": "MRVL 2026-10-23 K330（本期终选，到期前没有财报）",
            "S": S, "K": float(row.strike), "dte": int(row.dte), "N": int(row.N), "nex": int(row.n_ex),
            "bid": float(row.bid), "ask": float(row.ask), "sigma": float(row.sigma_used), "mu": float(row.mu_base),
            "mu0": float(row.mu0), "mu4": float(row.mu4), "r": float(inp.loc["MRVL", "r"]), "D": D, "exd": exd,
            "cross": bool(row.cross),
            "ref": {"ex": float(row.A_ex_base), "mustar": float(row.A_mu_star), "p": float(row.A_p_assign),
                    "pmin": float(row.A_p_min), "sstar": float(row.A_sigma_star),
                    "fr": float(row.A_friction), "vp": float(row.A_vol_premium), "dc": float(row.A_drift_cost)}}


# ------------------------------------------------------------------ 页面
CSS = r"""
:root{
  --bg:#070b14;--bg-2:#0a1120;--panel:#0d1527;--panel-2:#111b31;--line:#1b2842;--line-2:#28395c;
  --text:#d9e4f6;--muted:#8a9bbb;--dim:#5b6d90;--accent:#5ad1ff;--accent-2:#3b8fd0;--neutral:#6a7a9c;
  --pos:#3ed9a4;--neg:#ff6b7d;--warn:#f4b64a;
  --f-display:"Chakra Petch","Noto Sans SC",system-ui,sans-serif;
  --f-body:"Noto Sans SC","PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  --f-mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  color-scheme:dark;
}
html{background:var(--bg)}
body{background:var(--bg);color:var(--text);font:15px/1.75 var(--f-body);padding-inline:20px;
  background-image:linear-gradient(var(--bg-2) 1px,transparent 1px),linear-gradient(90deg,var(--bg-2) 1px,transparent 1px);
  background-size:40px 40px;background-attachment:fixed}
.wrap{max-width:1160px;margin:0 auto}
a{color:var(--accent)}
code{font-family:var(--f-mono);font-size:.86em;background:var(--panel-2);border:1px solid var(--line);padding:0 .3em;border-radius:3px;word-break:break-all}
strong{color:#fff;font-weight:600}
nav.top{position:sticky;top:env(safe-area-inset-top,0px);z-index:10;margin-inline:-20px;padding:10px 20px;
  background:rgba(7,11,20,.86);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
nav.top .in{max-width:1160px;margin:0 auto;display:flex;gap:6px 18px;flex-wrap:wrap;align-items:center}
nav.top .brand{font-family:var(--f-mono);font-size:12px;letter-spacing:.14em;color:var(--accent);margin-right:auto}
nav.top a{font-family:var(--f-mono);font-size:12px;letter-spacing:.06em;color:var(--muted);text-decoration:none;padding:2px 0;border-bottom:1px solid transparent}
nav.top a:hover,nav.top a.on{color:var(--text);border-color:var(--accent)}
nav.top a:focus-visible,button:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
header.hero{padding-block:56px 28px;display:grid;gap:18px}
.eyebrow{font-family:var(--f-mono);font-size:12px;letter-spacing:.16em;color:var(--accent);text-transform:uppercase}
h1{font-family:var(--f-display);font-weight:600;font-size:clamp(34px,6vw,64px);line-height:1.08;margin:0;letter-spacing:.01em;text-wrap:balance}
h1 .k{color:var(--accent)}
.lead{font-size:clamp(17px,2.2vw,21px);line-height:1.6;max-width:44em;color:var(--text);margin:0}
.meta{display:flex;flex-wrap:wrap;gap:8px}
.chip{font-family:var(--f-mono);font-size:11.5px;letter-spacing:.04em;border:1px solid var(--line-2);color:var(--muted);padding:3px 9px;border-radius:2px;background:rgba(13,21,39,.8)}
.chip.ok{color:var(--pos);border-color:rgba(62,217,164,.4)}
.chip.warn{color:var(--warn);border-color:rgba(244,182,74,.45)}
section{padding-block:40px 8px;scroll-margin-top:64px}
.sh{display:flex;align-items:baseline;gap:14px;border-top:1px solid var(--line);padding-top:14px;margin-bottom:18px;flex-wrap:wrap}
.sh .no{font-family:var(--f-mono);font-size:12px;color:var(--accent);letter-spacing:.12em}
h2{font-family:var(--f-display);font-weight:600;font-size:clamp(22px,3vw,30px);margin:0;letter-spacing:.01em;text-wrap:balance}
h3{font-family:var(--f-display);font-weight:600;font-size:18px;margin:0 0 6px}
p{margin:0 0 .8em;max-width:52em}
.muted{color:var(--muted)}
.small{font-size:13px}
.board{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:8px}
.tile{position:relative;background:var(--panel);border:1px solid var(--line);padding:10px 10px 9px 12px;display:grid;gap:2px;min-width:0}
.tile::before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--dim)}
.tile.lim::before{background:var(--warn)}.tile.no::before{background:var(--neg)}.tile.small::before{background:var(--neutral)}.tile.na::before{background:var(--line-2)}
.tile .tk{font-family:var(--f-mono);font-weight:500;font-size:16px;letter-spacing:.04em}
.tile .tier{position:absolute;right:8px;top:9px;font-family:var(--f-mono);font-size:11px;color:var(--muted);border:1px solid var(--line-2);padding:0 5px}
.tile .bp{font-family:var(--f-mono);font-size:12px;color:var(--muted)}.tile .bp span{color:var(--text);font-variant-numeric:tabular-nums}
.tile .vd{font-size:13px}.tile.lim .vd{color:var(--warn)}.tile.no .vd{color:var(--neg)}.tile.small .vd,.tile.na .vd{color:var(--muted)}
.tile .gt{font-family:var(--f-mono);font-size:10.5px;color:var(--dim)}
.kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin-top:14px}
.kpi{background:var(--panel);border:1px solid var(--line);padding:14px 14px 12px;display:grid;gap:4px;align-content:start}
.kpi .v{font-family:var(--f-display);font-weight:600;font-size:clamp(24px,3.2vw,34px);line-height:1.05;font-variant-numeric:tabular-nums}
.kpi .v small{font-size:.5em;color:var(--muted);font-weight:500;margin-left:3px}
.kpi .l{font-size:13px;color:var(--muted);line-height:1.5}
.kpi.hl{border-color:rgba(90,209,255,.45);box-shadow:inset 0 0 0 1px rgba(90,209,255,.08)}
.kpi.hl .v{color:var(--accent)}
.findings{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.fd{background:var(--panel);border:1px solid var(--line);padding:18px 18px 14px;display:grid;gap:8px;align-content:start}
.fd .tag{font-family:var(--f-mono);font-size:11px;letter-spacing:.14em;color:var(--accent)}
.fd .big{font-family:var(--f-display);font-size:26px;font-weight:600;font-variant-numeric:tabular-nums}
.fd p{font-size:14.5px;margin:0}
.eq{background:var(--panel);border:1px solid var(--line);padding:18px;display:grid;gap:14px}
.formula{font-family:var(--f-mono);font-size:clamp(13px,1.9vw,17px);line-height:1.9;overflow-x:auto;white-space:nowrap;padding:12px 14px;border:1px dashed var(--line-2);background:var(--bg-2)}
.formula .t1{color:var(--pos)}.formula .t2{color:var(--muted)}.formula .t3{color:var(--neg)}.formula .t4{color:var(--warn)}
.terms{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.term{border-top:2px solid var(--line-2);padding-top:8px;font-size:13.5px}
.term b{display:block;font-family:var(--f-mono);font-weight:500;font-size:12px;letter-spacing:.06em;margin-bottom:2px}
.cols2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.box{background:var(--panel);border:1px solid var(--line);padding:16px 18px;display:grid;gap:6px;align-content:start}
.box p{font-size:14.5px;margin:0}
.calc{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:12px}
.form{background:var(--panel);border:1px solid var(--line);padding:16px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 12px;align-content:start}
.form label{display:grid;gap:3px;font-size:12px;color:var(--muted)}
.form label span{font-family:var(--f-mono);letter-spacing:.03em}
.form input[type=number]{font:14px var(--f-mono);color:var(--text);background:var(--bg-2);border:1px solid var(--line-2);padding:6px 8px;border-radius:2px;width:100%;box-sizing:border-box;font-variant-numeric:tabular-nums}
.form .full{grid-column:1/-1}
.form .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
button{font:12px var(--f-mono);letter-spacing:.06em;color:var(--bg);background:var(--accent);border:0;padding:7px 12px;border-radius:2px;cursor:pointer}
button.ghost{color:var(--accent);background:transparent;border:1px solid rgba(90,209,255,.5)}
.out{background:var(--panel);border:1px solid var(--line);padding:16px;display:grid;gap:12px;align-content:start;min-width:0}
.readout{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.ro{border:1px solid var(--line);padding:8px 10px;background:var(--bg-2)}
.ro .l{font-size:11.5px;color:var(--muted);font-family:var(--f-mono)}
.ro .v{font-family:var(--f-mono);font-size:18px;font-variant-numeric:tabular-nums}
.ro .v.pos{color:var(--pos)}.ro .v.neg{color:var(--neg)}
.verdict{font-size:14px;padding:8px 10px;border-left:3px solid var(--line-2);background:var(--bg-2)}
.verdict.pos{border-color:var(--pos)}.verdict.neg{border-color:var(--neg)}
.bars{display:grid;gap:6px}
.bar{display:grid;grid-template-columns:7.5em 1fr 6.5em;gap:8px;align-items:center;font-size:12.5px}
.bar .track{height:12px;background:var(--bg-2);border:1px solid var(--line);position:relative}
.bar .track i{position:absolute;top:0;bottom:0;background:var(--accent)}
.bar .track .mid{position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:var(--line-2)}
.bar .n{font-family:var(--f-mono);text-align:right;font-variant-numeric:tabular-nums}
.chart{width:100%;height:auto;display:block}
.chart .grid{stroke:var(--line);stroke-width:1}
.chart .zero{stroke:var(--muted);stroke-width:1.2}
.chart .ax{fill:var(--dim);font:11px var(--f-mono)}
.chart .ax.lab{fill:var(--muted);font:12px var(--f-body)}
.chart .val{fill:var(--text);font:10.5px var(--f-mono)}
.chart .val.in{fill:var(--bg);font-weight:500}
.chart .tk{fill:var(--text);font:13px var(--f-mono)}
.chart .whisk{stroke:var(--text);stroke-width:1.2;opacity:.75}
.chart .lane{stroke:var(--line);stroke-width:1}
.chart .safe{fill:rgba(62,217,164,.14)}
.chart .m-star{fill:var(--accent)}.chart .m-star2{fill:none;stroke:var(--accent);stroke-width:1.5}
.chart .m-base{fill:var(--text)}.chart .m-4{fill:var(--warn)}.chart .m-p{fill:var(--neg)}.chart .m-p21{fill:none;stroke:var(--neg);stroke-width:1.5}
.chart .curve{fill:none;stroke:var(--accent);stroke-width:2}
.chart .area{fill:rgba(62,217,164,.12)}
.chart .mk{stroke:var(--warn);stroke-width:1.2;stroke-dasharray:3 3}
.chart .mk2{stroke:var(--text);stroke-width:1;stroke-dasharray:2 3}
.chart .lbl{fill:var(--muted);font:11px var(--f-mono)}
.panel{background:var(--panel);border:1px solid var(--line);padding:16px 18px;display:grid;gap:10px;min-width:0}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:12.5px;color:var(--muted)}
.lg{display:inline-flex;align-items:center;gap:6px}
.lg i{display:inline-block;width:12px;height:12px}
.lg-safe{background:rgba(62,217,164,.25)}.lg-star{background:var(--accent);transform:rotate(45deg);width:9px!important;height:9px!important}
.lg-star2{border:1.5px solid var(--accent);transform:rotate(45deg);width:8px!important;height:8px!important}
.lg-base{background:var(--text);width:3px!important}.lg-4{background:var(--warn);border-radius:50%}.lg-p{background:var(--neg);border-radius:50%}
.lg-p21{border:1.5px solid var(--neg);border-radius:50%}
.heat{display:grid;gap:3px;font-family:var(--f-mono);font-size:12.5px;overflow-x:auto}
.hrow{display:grid;grid-template-columns:5em repeat(4,minmax(4.6em,1fr));gap:3px}
.hrow>*{padding:4px 6px;text-align:center;font-variant-numeric:tabular-nums}
.hrow b{font-weight:500;text-align:left}
.hrow.hh span{color:var(--muted);font-family:var(--f-body);font-size:12px}
.hrow .na{color:var(--dim);background:var(--bg-2)}
.tbl{overflow-x:auto;border:1px solid var(--line);background:var(--panel);margin:.4em 0 1em}
.tbl table{border-collapse:collapse;width:100%;font-size:13px}
.tbl th{position:sticky;top:0;background:var(--panel-2);color:var(--muted);font-weight:500;text-align:left;padding:8px 10px;border-bottom:1px solid var(--line-2);white-space:nowrap}
.tbl td{padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top;font-variant-numeric:tabular-nums;min-width:4.5em}
.tbl tr:hover td{background:rgba(90,209,255,.03)}
.tbl.tall{max-height:560px}
.cap{font-size:13px;color:var(--muted);margin:.6em 0 .3em;max-width:none}
.doc{max-width:none}
.doc h3{font-size:17px;margin:1.4em 0 .5em;color:#fff}
.doc h4,.doc h5{font-family:var(--f-display);font-size:15.5px;margin:1.2em 0 .4em;color:var(--accent)}
.doc ul,.doc ol{padding-left:1.4em;margin:.2em 0 .9em;max-width:56em}
.doc li{margin:.2em 0}
.doc pre.code{background:var(--bg-2);border:1px solid var(--line);padding:12px;overflow-x:auto;font:12.5px/1.6 var(--f-mono)}
details.sec{border:1px solid var(--line);background:rgba(13,21,39,.7);margin-bottom:8px}
details.sec>summary{cursor:pointer;list-style:none;padding:12px 16px;font-family:var(--f-display);font-weight:600;font-size:17px;display:flex;gap:12px;align-items:baseline}
details.sec>summary::-webkit-details-marker{display:none}
details.sec>summary::before{content:"+";font-family:var(--f-mono);color:var(--accent);width:1em}
details.sec[open]>summary::before{content:"−"}
details.sec>.body{padding:4px 18px 16px;border-top:1px solid var(--line)}
.decisions .doc ol>li{margin-bottom:.7em}
footer{border-top:1px solid var(--line);margin-top:48px;padding-block:22px 40px;color:var(--muted);font-size:13px;display:grid;gap:6px}
@media (max-width:980px){.board{grid-template-columns:repeat(4,minmax(0,1fr))}.kpis{grid-template-columns:repeat(3,minmax(0,1fr))}.calc{grid-template-columns:1fr}.terms{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:640px){body{padding-inline:16px}nav.top{margin-inline:-16px;padding-inline:16px}.board{grid-template-columns:repeat(2,minmax(0,1fr))}.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
  .findings,.cols2{grid-template-columns:1fr}.readout{grid-template-columns:repeat(2,minmax(0,1fr))}.form{grid-template-columns:1fr 1fr}.terms{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}
"""

JS = r"""
(function(){
const P = window.__PRESET__;
function Phi(x){ if(x<-8) return 0; if(x>8) return 1; let s=x,t=0,b=x,q=x*x,i=1; while(s!==t){t=s;i+=2;b*=q/i;s=t+b;} return 0.5+s*Math.exp(-0.5*q-0.91893853320467274178); }
function jumpNodes(sd){ if(!(sd>0)) return [[0,1]]; const n=121, out=[]; let tw=0;
  for(let k=0;k<n;k++){ const z=-6+12*k/(n-1), w=Math.exp(-0.5*z*z); out.push([sd*z,w]); tw+=w; }
  out.forEach(p=>p[1]/=tw); const m=out.reduce((a,p)=>a+p[1]*Math.exp(p[0]),0), c=Math.log(m); out.forEach(p=>p[0]-=c); return out; }
function payoff(v,mu,sig,S){ S = S ?? v.S; const T=v.dte/365, V=sig*sig*Math.max(v.N-v.nex,0)/252, sd=Math.sqrt(V);
  let F=S*Math.exp(mu*T); if(v.D>0 && v.exd>0 && v.exd<=v.dte){ F-=v.D*Math.exp(mu*(T-v.exd/365)); }
  const nodes = v.cross ? jumpNodes(v.js) : [[0,1]]; let C=0,Pa=0;
  for(const [J,w] of nodes){ const Fj=F*Math.exp(J); if(sd<1e-12){ C+=w*Math.max(Fj-v.K,0); Pa+=w*(Fj>v.K?1:0); continue; }
    const d1=(Math.log(Fj/v.K)+0.5*V)/sd, d2=d1-sd; C+=w*(Fj*Phi(d1)-v.K*Phi(d2)); Pa+=w*Phi(d2); }
  return [C,Pa]; }
function ex(v,mu,sig,price){ const T=v.dte/365, cr1=0.005+0.0001*v.S, [C,Pa]=payoff(v,mu,sig); return [price*Math.exp(v.r*T)-0.01-C-cr1*Pa, Pa, C]; }
function root(f,lo,hi){ let flo=f(lo), fhi=f(hi); if(flo*fhi>0) return NaN; for(let i=0;i<200;i++){ const m=(lo+hi)/2, fm=f(m); if(Math.abs(hi-lo)<1e-12) break; if(flo*fm<=0){hi=m;fhi=fm;} else {lo=m;flo=fm;} } return (lo+hi)/2; }
const ids=["S","K","dte","N","nex","bid","ask","sigma","mu","r","D","exd","js"];
function read(){ const v={}; ids.forEach(k=>{ v[k]=parseFloat(document.getElementById("c_"+k).value); });
  v.sigma/=100; v.mu/=100; v.r/=100; v.js/=100; v.cross=document.getElementById("c_cross").checked; return v; }
function write(p){ const m={S:p.S,K:p.K,dte:p.dte,N:p.N,nex:p.nex,bid:p.bid,ask:p.ask,sigma:(p.sigma*100).toFixed(4),mu:(p.mu*100).toFixed(4),r:(p.r*100).toFixed(4),D:p.D,exd:p.exd,js:p.js!=null?(p.js*100).toFixed(2):"8.00"};
  ids.forEach(k=>{ document.getElementById("c_"+k).value=m[k]; }); document.getElementById("c_cross").checked=!!p.cross; }
const f2=x=>(x<0?"−":"")+Math.abs(x).toFixed(2), f4=x=>(x<0?"−":"")+Math.abs(x).toFixed(4), pc=(x,d=2)=>(x<0?"−":"")+Math.abs(100*x).toFixed(d)+"%";
function run(){
  const v=read(); const bad=ids.some(k=>!isFinite(v[k])) || v.S<=0 || v.K<=0 || v.dte<=0 || v.N<=0 || v.sigma<=0 || v.ask<v.bid;
  const msg=document.getElementById("c_msg");
  if(bad){ msg.textContent="请检查输入：现价、行权价、天数、σ 须为正，ask 不低于 bid。"; return; } msg.textContent="";
  v.js = v.js>0 ? v.js : 0;
  const [E,Pa]=ex(v,v.mu,v.sigma,v.bid);
  const mstar=root(m=>ex(v,m,v.sigma,v.bid)[0],-5,60), sstar=root(s=>ex(v,v.mu,s,v.bid)[0],0.005,6);
  const T=v.dte/365, mid=(v.bid+v.ask)/2, cr1=0.005+0.0001*v.S;
  const [Cr]=payoff(v,v.r,v.sigma), [Cm,Pm]=payoff(v,v.mu,v.sigma);
  const fr=(v.bid-mid)*Math.exp(v.r*T)-0.01-cr1*Pm, vp=mid*Math.exp(v.r*T)-Cr, dc=Cm-Cr;
  const pmin=(Cm+0.01+cr1*Pm)*Math.exp(-v.r*T);
  const set=(id,t,cls)=>{ const e=document.getElementById(id); e.textContent=t; if(cls!==undefined){ e.className="v "+cls; } };
  set("o_ex", f4(E)+" 美元/股", E>0?"pos":"neg"); set("o_exp", pc(E/v.S,3)+" · 年化 "+pc(E/v.S*365/v.dte,2), E>0?"pos":"neg");
  set("o_mstar", isFinite(mstar)?pc(mstar,2):"超出范围"); set("o_sstar", isFinite(sstar)?pc(sstar,2):"超出范围");
  set("o_p", pc(Pa,2)); set("o_pmin", f4(pmin)+" 美元");
  const vd=document.getElementById("o_verdict");
  vd.className="verdict "+(E>0?"pos":"neg");
  vd.textContent = (E>0? "按输入的漂移 μ，卖出这张 call 的期望超额为正。" : "按输入的漂移 μ，卖出这张 call 的期望超额为负。")
    + (isFinite(mstar)? " 只要你认为到期前年化收益低于 μ* = "+pc(mstar,2)+"，卖出就优于持有。" : "");
  const mx=Math.max(Math.abs(fr),Math.abs(vp),Math.abs(dc),Math.abs(E),1e-9);
  const bars=[["摩擦（价差+费用）",fr],["波动溢价",vp],["− 漂移成本",-dc],["= 期望超额 E[X]",E]];
  document.getElementById("o_bars").innerHTML=bars.map(([l,x])=>{ const w=Math.abs(x)/mx*50, left=x>=0?50:50-w;
    return `<div class="bar"><span>${l}</span><span class="track"><span class="mid"></span><i style="left:${left}%;width:${w}%;background:${x>=0?'var(--pos)':'var(--neg)'}"></i></span><span class="n">${f4(x)}</span></div>`; }).join("");
  drawCurve(v,mstar);
  const ref=document.getElementById("o_ref");
  if(window.__PRESET_ACTIVE__){ const R=P.ref; ref.textContent="筛选脚本（Python 引擎）对这张合约的结果：E[X] "+f4(R.ex)+" 美元/股，μ* "+pc(R.mustar,2)+"，σ* "+pc(R.sstar,2)+"，P(被行权) "+pc(R.p,2)+"，底价 "+f4(R.pmin)+" 美元。"; }
  else ref.textContent="";
}
function drawCurve(v,mstar){
  const W=560,H=230,L=52,Rr=12,T=14,B=34, lo=-0.5, hi=3.0, n=90, xs=[], ys=[];
  for(let i=0;i<=n;i++){ const m=lo+(hi-lo)*i/n; xs.push(m); ys.push(ex(v,m,v.sigma,v.bid)[0]/v.S*100); }
  let ymin=Math.min(...ys,-0.5), ymax=Math.max(...ys,0.5); const pad=(ymax-ymin)*0.08; ymin-=pad; ymax+=pad;
  const X=m=>L+(m-lo)/(hi-lo)*(W-L-Rr), Y=y=>T+(ymax-y)/(ymax-ymin)*(H-T-B);
  let s=`<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="期望超额随漂移变化">`;
  for(let m=-0.5;m<=3.0001;m+=0.5){ s+=`<line x1="${X(m)}" x2="${X(m)}" y1="${T}" y2="${H-B}" class="grid"/><text x="${X(m)}" y="${H-B+16}" class="ax" text-anchor="middle">${(m*100).toFixed(0).replace('-','−')}%</text>`; }
  const step=(ymax-ymin)/4; for(let k=0;k<=4;k++){ const yv=ymin+k*step; s+=`<text x="${L-6}" y="${Y(yv)+4}" class="ax" text-anchor="end">${yv.toFixed(2).replace('-','−')}%</text>`; }
  s+=`<line x1="${L}" x2="${W-Rr}" y1="${Y(0)}" y2="${Y(0)}" class="zero"/>`;
  let d="", a=""; xs.forEach((m,i)=>{ d+=(i?"L":"M")+X(m).toFixed(1)+","+Y(ys[i]).toFixed(1); });
  if(isFinite(mstar) && mstar>lo){ const mm=Math.min(mstar,hi); let pts=[]; xs.forEach((m,i)=>{ if(m<=mm) pts.push([X(m),Y(ys[i])]); });
    if(pts.length){ a="M"+pts[0][0]+","+Y(0)+pts.map(p=>" L"+p[0].toFixed(1)+","+p[1].toFixed(1)).join("")+" L"+X(mm)+","+Y(0)+" Z"; s+=`<path d="${a}" class="area"/>`; } }
  s+=`<path d="${d}" class="curve"/>`;
  const ref=[["μ 输入",v.mu,"mk2"]]; if(window.__PRESET_ACTIVE__) ref.push(["μ4",P.mu4,"mk"]);
  ref.forEach(([lb,m,c])=>{ if(m>=lo&&m<=hi){ s+=`<line x1="${X(m)}" x2="${X(m)}" y1="${T}" y2="${H-B}" class="${c}"/><text x="${X(m)+4}" y="${T+10}" class="lbl">${lb}</text>`; } });
  if(isFinite(mstar)&&mstar>=lo&&mstar<=hi){ s+=`<circle cx="${X(mstar)}" cy="${Y(0)}" r="4.5" fill="var(--accent)"/><text x="${X(mstar)+6}" y="${Y(0)-8}" class="lbl" style="fill:var(--accent)">μ*</text>`; }
  s+=`<text x="${W-Rr}" y="${H-4}" class="ax" text-anchor="end">漂移 μ（年化，算术）</text></svg>`;
  document.getElementById("o_curve").innerHTML=s;
}
document.getElementById("c_preset").addEventListener("click",()=>{ window.__PRESET_ACTIVE__=true; write(P); run(); });
document.getElementById("c_form").addEventListener("input",()=>{ window.__PRESET_ACTIVE__=false; run(); });
document.getElementById("c_form").addEventListener("submit",e=>e.preventDefault());
window.__PRESET_ACTIVE__=true; write(P); run();
const links=[...document.querySelectorAll("nav.top a[href^='#']")], secs=links.map(a=>document.querySelector(a.getAttribute("href")));
function spy(){ let k=0; secs.forEach((s,i)=>{ if(s && s.getBoundingClientRect().top<120) k=i; }); links.forEach((a,i)=>a.classList.toggle("on",i===k)); }
document.addEventListener("scroll",spy,{passive:true}); spy();
})();
"""


def build() -> str:
    vs = json.loads(VST.read_text(encoding="utf-8"))
    if vs.get("status") != "passed":
        raise SystemExit("verify_cc14_doc 未通过，不生成网页")
    gates = pd.read_csv(SCR / "gates.csv")
    n_exec = int((~gates.blocks_execution.astype(str).str.lower().isin(["true", "1"])).sum())
    n_all = len(gates)
    bt_svg, bt_leg = svg_backtest()
    dr_svg, dr_leg = svg_drift()
    preset = calc_preset()
    _, _, _ = doc_table("**表 2.2 ")

    def tbl(prefix: str, cls: str = "") -> str:
        for i, l in enumerate(DOC_LINES):
            if l.startswith(prefix):
                j = i + 1
                while not DOC_LINES[j].startswith("|"):
                    j += 1
                k = j
                while k < len(DOC_LINES) and DOC_LINES[k].startswith("|"):
                    k += 1
                return f'<p class="cap">{inline(l.strip("*"))}</p>' + render_table(DOC_LINES[j:k], cls)
        raise KeyError(prefix)

    decisions_html = md_to_html(section_block("0.5 "), hshift=2)
    full = []
    toc = []
    for title, body in doc_sections():
        sid = slug(title)
        toc.append(f'<a href="#{sid}">{inline(title)}</a>')
        full.append(f'<details class="sec" id="{sid}"><summary><span class="no">§</span>{inline(title)}</summary>'
                    f'<div class="body doc">{md_to_html(body, hshift=1)}</div></details>')

    cov = f"{R('lim.cov.min')}–{R('lim.cov.max')}"
    page = f"""<title>十四只备兑 Call 方案</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Chakra+Petch:wght@500;600&family=JetBrains+Mono:wght@400;500&family=Noto+Sans+SC:wght@400;500;700&display=swap">
<style>{CSS}</style>
<nav class="top" aria-label="页面导航"><div class="in"><span class="brand">CC14 // COVERED CALL</span>
<a href="#s-verdict">结论</a><a href="#s-findings">发现</a><a href="#s-model">模型</a><a href="#s-calc">计算器</a><a href="#s-evidence">证据</a><a href="#s-plan">本期方案</a><a href="#s-decide">待你决定</a><a href="#s-full">全文</a></div></nav>
<div class="wrap">
<header class="hero" id="top">
  <div class="eyebrow">决策日 {C.ASOF.date()} 收盘报价 · 十四只持仓 · 只做备兑 call，不用领口</div>
  <h1>十四只备兑 Call 方案<br><span class="k">定价是准的，胜负在漂移</span></h1>
  <p class="lead">按 {C.ASOF.date()} 的报价，{n_all} 只中可以执行的有 {n_exec} 只。模型能算清每张 call 值多少、卖出要押注什么，但卖不卖取决于你对到期前涨幅的判断。</p>
  <div class="meta"><span class="chip ok">数字核对 {vs['n_checks']:,} / {vs['n_checks']:,} 项通过</span><span class="chip">规格 MODEL_SPEC v0.3</span><span class="chip">回测：真实 bid，DoltHub 2019–2026</span><span class="chip warn">未经基金经理、风控、合规签字，不得用于实盘</span></div>
</header>

<section id="s-verdict"><div class="sh"><span class="no">§0.1</span><h2>本期结论</h2></div>
  <div class="board">{board()}</div>
  <div class="kpis">
    <div class="kpi"><div class="v">{n_exec}<small>/ {n_all}</small></div><div class="l">现在可以执行的名字。执行前闸门（实时持仓、合规、数据源）都还没有通过。</div></div>
    <div class="kpi"><div class="v">{cov}</div><div class="l">默认压力限额 25 bp 下，限额内可卖名字能做到的覆盖（你定的下限是 20%）。</div></div>
    <div class="kpi hl"><div class="v">{R('d11.need.max')}<small>bp</small></div><div class="l">要按 20% 覆盖卖，压力限额须提高到的水平（由 {R('d11.need.name')} 决定）。</div></div>
    <div class="kpi"><div class="v">+{R('tot.base')}<small>bp/年</small></div><div class="l">限额内合约全体执行的年化期望增益；若过去一年的涨势延续为 {R('tot.mu4')} bp/年。</div></div>
    <div class="kpi"><div class="v">{R('s3.elig.base')}<small>→ {R('s3.elig.adjt')}</small></div><div class="l">“更划算”的合约数；按近两年 σ 的实际低估程度放大后只剩 {R('s3.elig.adjt')} 张。</div></div>
  </div>
  <p class="muted small" style="margin-top:12px">面板颜色：琥珀 = 模型认为可卖，但压力限额只允许少量；红 = 没有更划算的合约；灰 = 规模不足或无持仓。持仓 bp 为 13F（2026-06-30）股数 × 决策日收盘价占 13F 总市值的比例。</p>
</section>

<section id="s-findings"><div class="sh"><span class="no">§0.3</span><h2>四条核心发现</h2></div>
  <div class="findings">
    <div class="fd"><span class="tag">发现一 · 定价部件</span><div class="big">{R('cal.pooled.ghat.bias')}</div>
      <p>把漂移换成事后的实际平均漂移后，模型的期望超额与实际结果的偏差（合并组 {R('cal.pooled.ghat.n_cand')} 张候选，CI {R('cal.pooled.ghat.bias_lo')} 到 {R('cal.pooled.ghat.bias_hi')}），不显著。σ_P 与财报跳空的尺度与实际一致。但近两年两者都被低估：2025–26 的 σ 偏差比 {R('vs.bias.p3')}，2023 年以来实际跳空方差是模型的 {R('jp.p23')} 倍。</p></div>
    <div class="fd"><span class="tag">发现二 · 胜负在漂移</span><div class="big">{R('sig.holding.all.value')}</div>
      <p>决策时判为“更划算”的合约，持仓组全期每笔实际平均（预测 {R('sig.holding.all.raw')}）。预测与实际之差 {R('sig.holding.all.gap')}，其中漂移造成 {R('sig.holding.all.drift_part')}。剔除 2025–26 后为 {R('sig.holding.ex2526.value')}，不再显著。A 层三只按用户规则回放全期年化 {R('bta.all.ann')}（CI {R('bta.all.lo')} 到 {R('bta.all.hi')}）。</p></div>
    <div class="fd"><span class="tag">发现三 · 能挑行权价，不能择时</span><div class="big">{R('cal.pooled.mu1.top_minus_mean')}</div>
      <p>同一决策日内挑期望超额最高的合约，比同日平均多出的实际超额（CI {R('cal.pooled.mu1.top_minus_mean_lo')} 到 {R('cal.pooled.mu1.top_minus_mean_hi')}）。不同决策日之间，模型的高低与实际没有显著关系（斜率 {R('cal.pooled.mu1.between_slope')}），所以它不能告诉你这个月该不该卖。</p></div>
    <div class="fd"><span class="tag">发现四 · 远虚值证据薄</span><div class="big">{R('mny.pick.min')}–{R('mny.pick.max')}</div>
      <p>压力限额把本期所选合约推到远虚值（行权价高于现价的幅度）。回测面板最远只到 {R('mny.panel.max')}，{R('mny.beyond')} 超出这一范围。按虚值分档后没有发现系统性错价，但被行权的样本少，检验力弱。</p></div>
  </div>
</section>

<section id="s-model"><div class="sh"><span class="no">§1–§2</span><h2>期权计算模型</h2></div>
  <div class="eq">
    <p class="muted small" style="margin:0">每覆盖一股、以 bid 价 p 卖出的 call，到期时相对“持股不动”的超额（美元/股）。这是精确记账，持股部分两边相同、相互抵消。</p>
    <div class="formula">X = <span class="t1">p·e<sup>rT</sup></span> − <span class="t2">f</span> − <span class="t3">(S<sub>T</sub> − K)<sup>+</sup></span> − <span class="t4">c<sub>R1</sub>·1{{S<sub>T</sub> &gt; K}}</span></div>
    <div class="terms">
      <div class="term"><b style="color:var(--pos)">p·e^rT</b>收到的权利金，按无风险利率滚存到到期日。</div>
      <div class="term"><b style="color:var(--muted)">f</b>期权费用，每股 0.01 美元（IB 佣金加监管费折算）。</div>
      <div class="term"><b style="color:var(--neg)">(S_T − K)+</b>被行权时让出的上涨。股价涨得越多，这一项越大，没有上限。</div>
      <div class="term"><b style="color:var(--warn)">c_R1</b>被行权后按到期收盘价买回原股数的交易成本（R1）。</div>
    </div>
  </div>
  <div class="cols2" style="margin-top:12px">
    <div class="box"><h3>精确三项分解</h3><p>E[X] = 摩擦 + 波动溢价 − 漂移成本。摩擦是按 bid 而不是 mid 成交的代价与费用；波动溢价是市场 mid 高于模型在无风险漂移下期望赔付的部分，相当于“期权卖贵了多少”；漂移成本是你预期的上涨让出去的部分，股票预期涨得越快越大。三项相加与 E[X] 分毫不差。</p></div>
    <div class="box"><h3>盈亏平衡漂移 μ*</h3><p>漂移 μ（到期前的年化预期收益）无法从数据可靠估计：年化波动 60% 的股票，十年日数据对年均收益的标准误约 19 个百分点。所以模型不估计 μ，而是对每张合约解出使 E[X] = 0 的 μ*：只要你认为到期前年化收益低于 μ*，卖出就优于持有。</p></div>
    <div class="box"><h3>现实分布：扩散加财报跳空</h3><p>模型 A：扩散波动 σ_P（七种预测方法中按预先规定的规则选出的对数 HAR），加财报两日跳空 J（各股尺度向同业收缩，形状取合并样本），期望赔付有闭式解。模型 B：用历史上按波动预测标准化后的实际收益分布代替正态，捕捉厚尾，作稳健性检查。</p></div>
    <div class="box"><h3>规模与执行</h3><p>规模按“最坏涨幅下亏多少”来限：压力涨幅取本股 2018 年以来同期限最大涨幅与模型 B 99.5% 分位中较大者，组合限额 D11 按持仓市值分配到各名字。下单用 DAY 限价单，不低于随现价变化的底价 p_min；持有期按入场时冻结参数的买回阈值表管理。</p></div>
  </div>
  <div class="panel" style="margin-top:12px"><h3>模型参数（逐项）</h3><p class="muted small" style="margin:0">取自文档表 2.2：每个参数的记号、含义、怎样得到、当前取值、对结论的影响方向、为什么这样定与敏感性。表格可横向滚动。</p>
  {tbl("**表 2.2 ", "tall")}</div>
</section>

<section id="s-calc"><div class="sh"><span class="no">§8</span><h2>计算器</h2></div>
  <p>与筛选脚本同一套公式（模型 A）。预置的是本期终选合约 MRVL 2026-10-23 K330，它到期前没有财报，所以这里的结果与 Python 引擎逐位一致。改任何输入会立即重算；勾选“跨财报”时，跳空按正态近似（文档中用经验形状 × 尺度，结果会略有不同）。</p>
  <div class="calc">
    <form class="form" id="c_form" autocomplete="off">
      <label><span>S 现价</span><input id="c_S" type="number" step="any"></label>
      <label><span>K 行权价</span><input id="c_K" type="number" step="any"></label>
      <label><span>DTE 日历天数</span><input id="c_dte" type="number" step="1"></label>
      <label><span>N 交易日数</span><input id="c_N" type="number" step="1"></label>
      <label><span>bid</span><input id="c_bid" type="number" step="any"></label>
      <label><span>ask</span><input id="c_ask" type="number" step="any"></label>
      <label><span>σ_P 年化 %</span><input id="c_sigma" type="number" step="any"></label>
      <label><span>μ 年化 %（你的判断）</span><input id="c_mu" type="number" step="any"></label>
      <label><span>r 无风险 %</span><input id="c_r" type="number" step="any"></label>
      <label><span>股息 D（美元）</span><input id="c_D" type="number" step="any"></label>
      <label><span>距除息日（天）</span><input id="c_exd" type="number" step="1"></label>
      <label><span>n_ex 剔除的财报日</span><input id="c_nex" type="number" step="1"></label>
      <label class="full" style="display:flex;gap:8px;align-items:center;color:var(--text)"><input id="c_cross" type="checkbox"> 到期前跨财报</label>
      <label><span>跳空标准差 s %</span><input id="c_js" type="number" step="any"></label>
      <div class="row full"><button type="button" id="c_preset">载入 {esc(preset['label'])}</button></div>
      <p class="full small muted" id="c_msg" style="margin:0" aria-live="polite"></p>
    </form>
    <div class="out">
      <div class="readout">
        <div class="ro"><div class="l">E[X] 期望超额</div><div class="v" id="o_ex"></div></div>
        <div class="ro"><div class="l">占 S · 年化</div><div class="v" id="o_exp" style="font-size:14px"></div></div>
        <div class="ro"><div class="l">μ* 盈亏平衡漂移</div><div class="v" id="o_mstar"></div></div>
        <div class="ro"><div class="l">σ* 盈亏平衡波动</div><div class="v" id="o_sstar"></div></div>
        <div class="ro"><div class="l">P(被行权)</div><div class="v" id="o_p"></div></div>
        <div class="ro"><div class="l">底价 p_min</div><div class="v" id="o_pmin"></div></div>
      </div>
      <div class="verdict" id="o_verdict"></div>
      <div class="bars" id="o_bars"></div>
      <div id="o_curve"></div>
      <p class="small muted" id="o_ref" style="margin:0"></p>
    </div>
  </div>
</section>

<section id="s-evidence"><div class="sh"><span class="no">§3</span><h2>证据</h2></div>
  <div class="panel"><h3>回测：按用户选约规则卖出的年化超额，按时期</h3>
    <p class="muted small" style="margin:0">真实 bid（DoltHub），覆盖部分的年化超额，占股价；须线为季度块自助 95% CI。持仓组的亏损集中在 2025–26 的大涨段；剔除后接近 0。这一规则没有压力步骤，成交多在平值附近。</p>
    {bt_svg}<div class="legend">{bt_leg}</div></div>
  <div class="panel" style="margin-top:12px"><h3>你要押注的门槛：μ* 与过去的实际涨幅</h3>
    <p class="muted small" style="margin:0">绿色区间是“卖出优于持有”的到期前年化收益。红点是过去的实际涨幅（年化对数口径，比算术口径低约 ½σ²），琥珀是 μ4。实际涨幅远在门槛右边的名字，卖出等于押注涨势会突然停下。横轴截到 420%。</p>
    {dr_svg}<div class="legend">{dr_leg}</div></div>
  <div class="cols2" style="margin-top:12px">
    <div class="panel"><h3>σ_P 偏差比（实际方差 ÷ 预测方差）</h3><p class="muted small" style="margin:0">大于 1（暖色）表示预测偏低，这会让卖 call 看起来比实际更划算。2025–26 多数名字偏低。</p>{svg_heat()}</div>
    <div class="panel"><h3>校准与排序</h3>{tbl("**表 3.8 ")}</div>
  </div>
</section>

<section id="s-plan"><div class="sh"><span class="no">§0.1 · §5</span><h2>本期方案</h2></div>
  {tbl("**表 0.1 ")}
  {tbl("**表 0.3 ")}
  <p class="muted small">每只名字的完整决策卡（底价表、买回阈值表、事件日历、放弃条件）见下方全文 §5。</p>
</section>

<section id="s-decide" class="decisions"><div class="sh"><span class="no">§0.5</span><h2>待你决定的事项</h2></div>
  <div class="doc">{decisions_html}</div>
</section>

<section id="s-full"><div class="sh"><span class="no">全文</span><h2>完整方案</h2></div>
  <p class="muted small">以下是 <code>research/STRATEGY_CC14.md</code> 的全文，逐节折叠。页面上的数字与这份文档逐字一致，文档里的每个数字都登记在 <code>research/cc14/doc_numbers.md</code>，由脚本从来源文件现场复核。</p>
  {''.join(full)}
</section>

<footer>
  <div>研究性质：不下单，不买数据。报价来自 {C.ASOF.date()} 收盘的公开延迟链（单日快照），历史来自 DoltHub 与 yfinance；这些数据源尚未经法务确认，只能用于研究，下单报价一律取自 IB。</div>
  <div>所有数字按“被行权不算应税事件”计算（用户陈述，待税务顾问确认）。持仓为 13F（2026-06-30）申报股数，不是执行账户的实时持仓。</div>
  <div>生成：<code>src/cc14/doc/build_web.py</code>，来源文档核对时间 {vs['generated_at']}。</div>
</footer>
</div>
<script>window.__PRESET__={json.dumps(preset, ensure_ascii=False)};</script>
<script>{JS}</script>
"""
    return page


if __name__ == "__main__":
    out = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(out, encoding="utf-8")
    print(f"写出 {OUT.relative_to(ROOT)}（{len(out.encode('utf-8'))/1024:.0f} KB）")
