"""cc14 执行事实与下单前闸门（MODEL_SPEC §9.0、§11.7、§16 第 2 条与第 4.5–4.7 条；规格版本从 MODEL_SPEC.md 首行读取）。

只读已存档的原文（data/cc14/raw/web/，由 fetch_sources.py 取回）与仓库内已有研究，不联网。
输出（research/cc14/facts/）：
  gates.csv            名字 × 闸门 G1–G5（长表，每只 × 每条闸门一行）：status ∈ pass/fail/pending/not_applicable、证据、确认人、日期；
                       规格 §9.0 的宽表布局归筛选阶段（research/cc14/screen/gates.csv）由本表透视生成
  tick_classes.csv     14 个期权类别的 Penny Interval Program 归属 → 3 美元上下的最小变动价位，并用 09-25 链报价核对
  prior_evidence.csv   已有研究结论逐条转引（文件:行号 + 原文），未研究过的名字写 no prior research
  event_risks.csv      非财报跳空风险（出口管制、诉讼、并购、指数、解禁、卖空、待决公司行为、政府持股、融资稀释）
  ib_execution.csv     IB 网页端/桌面端/手机端对 Adaptive、DAY 限价、LOO、GTD 的支持，指派通知，半日交易时段
  FACTS.md             以上汇总
  run_manifest.json    输入 sha256、参数、时间
不做任何数量调整；"推论"一栏只给定性含义。
event_risks.csv 与 ib_execution.csv 的引语逐段登记出处（约定见"逐段出处"一节），构建时逐段核对原文，找不到就报错。
用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/facts/build_facts.py
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
import archive as A  # noqa: E402
from sources import FINRA_SI, SOURCES  # noqa: E402
from src.cc14.model import common as C  # noqa: E402

OUT = ROOT / "research" / "cc14" / "facts"
SPEC = ROOT / "research" / "cc14" / "MODEL_SPEC.md"
SCREEN_GATES = ROOT / "research" / "cc14" / "screen" / "gates.csv"
WEB = A.WEB
T14 = C.TICKERS14
STUDIED10 = ["TSM", "INTC", "NVDA", "MU", "NBIS", "CRWV", "LITE", "GOOGL", "CBRS", "HBM"]
NEW8 = [t for t in T14 if t not in STUDIED10]
FINRA_SETTLE = FINRA_SI["body"]["compareFilters"][0]["fieldValue"]   # 卖空量结算日（取自查询条件）
RUN_DATE = "2026-09-28"
INPUTS: dict[str, str] = {}          # 相对路径 → sha256（运行清单）


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def note_input(p: Path) -> Path:
    INPUTS[rel(p)] = A.sha256_file(p)
    return p


# ======================================================================== 原文读取
MAN = A.load_manifest()


def src(sid: str) -> dict:
    """登记表条目 + 存档信息（本地路径、sha256、取回时间）。"""
    if sid == FINRA_SI["id"]:
        s = dict(FINRA_SI)
    else:
        s = dict(SOURCES[sid])
    p = WEB / s["rel"]
    rec = MAN["files"].get(s["rel"], {})
    s["path"] = p
    s["exists"] = p.exists()
    s["sha256"] = A.sha256_file(p) if p.exists() else ""
    s["retrieved"] = (rec.get("retrieved_at_utc") or "")[:10]
    s["error"] = rec.get("error", "")
    fails = [e for e in A.failures(MAN) if e["rel"] == s["rel"]]
    s["failure"] = fails[-1] if fails else None      # 最近一次失败的取回（仅当存档仍不存在）
    if p.exists():
        note_input(p)
    return s


def penny_report_date() -> str:
    """Cboe Penny Tick Type 报告的日期：取自登记表里该报告的文件名（..._YYYYMMDD.csv），不写死。"""
    m = re.search(r"_(\d{8})\.csv$", SOURCES["cboe_penny_20260928"]["rel"])
    if not m:
        raise ValueError(SOURCES["cboe_penny_20260928"]["rel"])
    return f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}"


def fmt_money(x: float) -> str:
    return f"{x:g}" if float(x).is_integer() else f"{x:.2f}"


def tick_values(tk: pd.DataFrame) -> dict:
    """tick_classes.csv 里每类（in_penny_program）唯一的 (下tick, 上tick)，以及唯一的分界价；不唯一即报错。"""
    out = {}
    for inp, sub in tk.groupby("in_penny_program"):
        pairs = sub[["tick_below_3", "tick_at_or_above_3"]].drop_duplicates()
        if len(pairs) != 1:
            raise ValueError(f"in_penny_program={inp} 有多组 tick：{pairs.values.tolist()}")
        out[bool(inp)] = (float(pairs.iloc[0, 0]), float(pairs.iloc[0, 1]))
    b = tk.tick_breakpoint.unique()
    if len(b) != 1:
        raise ValueError(f"分界价不唯一：{b}")
    out["breakpoint"] = float(b[0])
    return out


def failure_text(f: dict) -> str:
    """一次失败取回的说明：全部取自清单 failed_fetches，不写死。"""
    st = f"HTTP {f['http_status']}" if f.get("http_status") else f"请求异常（{f.get('error', '')[:80]}）"
    return f"{f.get('method', 'GET')} {f['url']} → {st}，{f['attempted_at_utc']}，未绕过"


NO_ATTEMPT = "登记表有此来源但清单无取回记录，未尝试取回"


def source_state(what: str, url_pat: str) -> str:
    """某类原文的取回状态，由登记表 sources.py 与存档清单 failed_fetches 判定（不写死）：
    登记表里没有 URL 匹配 url_pat 的来源 → 写明本任务未查找、未尝试取回；有来源且取回失败 → 写失败记录；
    有来源且已存档 → 报错（应直接引原文，不能写成未取到）；有来源但从未取回 → 写明未尝试。"""
    def sp(w: str) -> str:
        return f" {w}" if w[:1].isascii() else w
    reg = [sid for sid, s in SOURCES.items() if re.search(url_pat, s["url"], flags=re.I)]
    if not reg:
        return f"本任务未查找{sp(what)}，未尝试取回（登记表 sources.py 无此来源）"
    got = [sid for sid in reg if (WEB / SOURCES[sid]["rel"]).exists()]
    if got:
        raise ValueError(f"{what}已存档（{got}），应直接引用原文")
    fl = [e for e in A.failures(MAN) if e.get("source_id") in reg]
    if fl:
        return f"{what}未取回（" + "；".join(failure_text(e) for e in fl) + "）"
    return f"{what}{NO_ATTEMPT}"


_TEXT: dict[str, str] = {}


def pdf_text(p: Path) -> str:
    """PDF → 文本：优先用 fetch 阶段派生的 .txt（pdftotext -layout）；没有就现场调用 pdftotext。"""
    txt = p.with_suffix(".txt")
    if not txt.exists():
        subprocess.run(["pdftotext", "-layout", str(p), str(txt)], check=True)
    note_input(txt)
    return txt.read_text(encoding="utf-8", errors="ignore")


def page_text(p: Path) -> str:
    """存档页面 → 规范化纯文本（PDF 用 pdftotext 文本，HTML 去标签），空白合并为单个空格。引语与核对都用它。"""
    p = Path(p)
    if p.suffix == ".pdf":
        return re.sub(r"\s+", " ", pdf_text(p)).strip()
    return A.flat_text(p.read_bytes())


def text(sid: str) -> str:
    if sid not in _TEXT:
        s = src(sid)
        if not s["exists"]:
            raise FileNotFoundError(f"{sid} 未存档：{s['rel']}（{s['error']}）")
        _TEXT[sid] = page_text(s["path"])
    return _TEXT[sid]


ABBR = {"Inc", "Co", "Corp", "Ltd", "No", "Nos", "St", "Mr", "Ms", "Dr", "vs", "Jr", "etc", "approx"}


def _sentence_end(t: str, pos: int) -> int:
    """pos 之后第一个句末句号的位置：跳过缩写（Inc.、U.S.、J.P.、a.m.、N.V. 等）和其后接小写字母的句号。"""
    for m in re.finditer(r"\.(?=\s|$)", t[pos:]):
        k = pos + m.start()
        tok = re.search(r"([A-Za-z.]*)$", t[:k]).group(1)
        core = tok.strip(".")
        if core in ABBR or re.fullmatch(r"[A-Za-z]", core) or re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]", core):
            continue
        nxt = t[k + 1:k + 3].strip()[:1]
        if nxt and nxt.islower():
            continue
        return k
    return len(t) - 1


def quote(sid: str, start: str, n_sent: int = 1, end: str | None = None, maxlen: int = 700) -> str:
    """从原文取引语：从 start（原样子串）开始，到 end 子串结束，或到第 n_sent 个句号为止。找不到就报错。"""
    t = text(sid)
    i = t.find(start)
    if i < 0:
        raise ValueError(f"{sid}：原文里找不到锚点 {start[:80]!r}")
    if end is not None:
        j = t.find(end, i)
        if j < 0:
            raise ValueError(f"{sid}：原文里找不到结束锚点 {end[:80]!r}")
        s = t[i:j + len(end)]
    else:
        j, k = i, 0
        while k < n_sent:
            j = _sentence_end(t, j + 1)
            k += 1
        s = t[i:j + 1]
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= maxlen else s[:maxlen].rstrip() + " …"


def quotes(sid: str, *parts) -> str:
    return " … ".join(quote(sid, *p) if isinstance(p, tuple) else quote(sid, p) for p in parts)


# ======================================================================== 逐段出处
# event_risks.csv 与 ib_execution.csv 的一行可能摘自几份原文。约定：quote 按 " ‖ " 分段；
# quote_kind、source_url、source_doc、archived_file、archived_sha256、date_checked 都用 ";" 连接，与各段一一对齐。
# quote_kind：text = 段内按 " … " 切开的每一片都是该存档页规范化文本的原样子串；
#             json = 段是一个 JSON 对象，存档 JSON 里有一条记录的这些键值完全相同；
#             xlsx_row = 段是存档 xlsx 某一行非空单元格按 " | " 连接的原样结果。
SEG_SEP, LIST_SEP = " ‖ ", ";"
DOC = {"spy_holdings": "SPY 每日持仓（SSGA）", "mdy_holdings": "MDY 每日持仓（SSGA）", "spsm_holdings": "SPSM 每日持仓（SSGA）",
       "qqq_holdings": "QQQ 持仓（Invesco）", "ndx_methodology": "Nasdaq-100 方法论", "spx_methodology": "S&P 美国指数方法论",
       FINRA_SI["id"]: "FINRA consolidatedShortInterest（POST，结算日 2026-09-15）"}


def doc_name(sid: str, s: dict) -> str:
    if sid in DOC:
        return DOC[sid]
    if sid.endswith("_submissions"):
        return f"{s['ticker']} SEC submissions JSON"
    return f"{s.get('ticker', '')} {s.get('form', '')} {s.get('filed', '')}".strip() or sid


def text_pieces(seg: str) -> list[str]:
    """一段引语按 " … "（多处摘引的连接或截断标记）切成若干原样片段。"""
    seg = re.sub(r"\s…$", "", seg.strip())
    return [x.strip() for x in seg.split(" … ") if x.strip()]


def _json_has(obj, want: dict) -> bool:
    """obj（任意嵌套）里是否有一条记录与 want 的键值完全相同；也认 SEC submissions 的平行数组格式。"""
    if isinstance(obj, dict):
        if all(k in obj and not isinstance(obj[k], (list, dict)) and obj[k] == v for k, v in want.items()):
            return True
        arrs = [obj.get(k) for k in want]
        if all(isinstance(a, list) for a in arrs) and len({len(a) for a in arrs}) == 1:
            if any(all(a[i] == v for a, v in zip(arrs, want.values())) for i in range(len(arrs[0]))):
                return True
        return any(_json_has(v, want) for v in obj.values())
    if isinstance(obj, list):
        return any(_json_has(v, want) for v in obj)
    return False


def xlsx_rows(p: Path) -> list[str]:
    d = pd.read_excel(p, header=None)
    return [" | ".join(str(v) for v in r if pd.notna(v)) for r in d.itertuples(index=False)]


def segment_resolves(seg: str, kind: str, path: Path) -> bool:
    """核对一段引语能否在它所列的存档文件里原样找到（构建时与测试共用）。"""
    path = Path(path)
    if not path.exists():
        return False
    if kind == "text":
        t = page_text(path)
        pieces = text_pieces(seg)
        return bool(pieces) and all(x in t for x in pieces)
    if kind == "json":
        return _json_has(json.loads(path.read_text(encoding="utf-8")), json.loads(seg))
    if kind == "xlsx_row":
        return seg in xlsx_rows(path)
    raise ValueError(f"未知 quote_kind：{kind}")


def cite(*segs: tuple) -> dict:
    """segs = (sid, 引语, kind)…；每段各自登记出处，并在构建时核对该段确实出自所列存档。"""
    cols = {k: [] for k in ["quote", "quote_kind", "source_url", "source_doc", "archived_file", "archived_sha256", "date_checked"]}
    for sid, q, kind in segs:
        s = src(sid)
        if LIST_SEP in s["url"]:
            raise ValueError(f"{sid} 的 URL 含分隔符 ';'")
        if SEG_SEP.strip() in q:
            raise ValueError(f"{sid} 的引语含分段符 ‖")
        if not segment_resolves(q, kind, s["path"]):
            raise ValueError(f"{sid}：引语段不在其存档文件里：{q[:80]!r}")
        for k, v in (("quote", q), ("quote_kind", kind), ("source_url", s["url"]), ("source_doc", doc_name(sid, s)),
                     ("archived_file", f"data/cc14/raw/web/{s['rel']}"), ("archived_sha256", s["sha256"]),
                     ("date_checked", s["retrieved"])):
            cols[k].append(v)
    out = {k: LIST_SEP.join(v) for k, v in cols.items() if k != "quote"}
    out["quote"] = SEG_SEP.join(cols["quote"])
    return out


def cite_none(sid: str) -> dict:
    """没有可引原文（未取回或无数据）时的出处：只登记来源，不给引语。"""
    s = src(sid)
    return dict(quote="", quote_kind="", source_url=s["url"], source_doc=doc_name(sid, s),
                archived_file=f"data/cc14/raw/web/{s['rel']}" if s["exists"] else "",
                archived_sha256=s["sha256"],
                date_checked=s["retrieved"] if s["exists"] else ((s["failure"] or {}).get("attempted_at_utc", "")[:10]))


# ======================================================================== 1. 闸门
def read_13f() -> pd.DataFrame:
    p = note_input(ROOT / "data" / "himension_13f_2026Q2_full.csv")
    d = pd.read_csv(p)
    names = {"BE": "BLOOM ENERGY CORP", "TEM": "TEMPUS AI INC", "AXTI": "AXT INC", "FORM": "FORMFACTOR INC",
             "WDC": "WESTERN DIGITAL CORP", "ENTG": "ENTEGRIS INC", "MRVL": "MARVELL TECHNOLOGY INC",
             "MXL": "MAXLINEAR", "MU": "MICRON TECHNOLOGY INC", "HBM": "HUDBAY MINERALS INC", "INTC": "INTEL CORP",
             "NBIS": "NEBIUS GROUP N.V.", "LITE": "LUMENTUM HLDGS INC", "CBRS": "CEREBRAS SYSTEMS INC"}
    rows = []
    for t in T14:
        m = d[d.issuer.str.upper().str.startswith(names[t])]
        fl = (int(m.index[0]) + 2) if len(m) else 0          # CSV 行号含表头
        if fl:
            register_line(p, fl, f"{m.issuer.iloc[0]},{m.cls.iloc[0]},{m.cusip.iloc[0]}")
        rows.append({"ticker": t, "issuer_13f": m.issuer.iloc[0] if len(m) else "",
                     "cusip": m.cusip.iloc[0] if len(m) else "", "shares_13f": int(m.shares.sum()) if len(m) else 0,
                     "n_rows_13f": len(m), "file_line": fl})
    return pd.DataFrame(rows).set_index("ticker")


LINE_CITES: list[dict] = []         # 输出里每个 `文件:行号` 的锚点登记（写入运行清单，测试逐条回查）


def register_line(path: Path, line: int, anchor: str) -> int:
    """登记一个 `文件:行号` 引用及其锚点；锚点必须原样出现在该行，否则报错（防止行号写死后漂移）。"""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not (1 <= line <= len(lines)) or anchor not in lines[line - 1]:
        raise ValueError(f"{rel(path)}:{line} 不含锚点 {anchor[:60]!r}")
    rec = {"file": rel(path), "line": int(line), "anchor": anchor}
    if rec not in LINE_CITES:
        LINE_CITES.append(rec)
    return int(line)


def line_of(path: Path, needle: str) -> int:
    """按锚点文字找行号（首个命中），并登记该引用。"""
    for i, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if needle in ln:
            return register_line(path, i, needle)
    raise ValueError(f"{rel(path)} 中找不到 {needle[:60]!r}")


def g5_evidence() -> tuple[str, str]:
    """G5 证据：按规格原文说明下单时哪些量取自 IB 报价、哪些是模型量，09-25 快照用在哪里。每一处都登记 MODEL_SPEC 行号锚点。"""
    note_input(SPEC)
    ln = {k: line_of(SPEC, a) for k, a in (
        ("g5", "- G5 数据源：下单所用报价来自 IB 界面"),
        ("chain", "期权链（全部代表 09-25 收盘）"),
        ("filt", "- 过滤：bid ≥ 0.05；价差 ≤ 15%；OI > 0"),
        ("pmin", "- **底价函数** p_min(S') = (C(μ_base; S')"),
        ("lookup", "下单时按实时 S 查表，按最小变动价位**向上**取整"),
        ("freeze", "1. **冻结**：入场时把 σ_P、J、μ_base、r 写入决策卡"),
        ("bmax", "格内是买回上限 B_max = C(μ_base | S, τ)·e^{−rτ} − f − h"),
        ("ask", "执行人每天只看标的现价和该合约的 ask"),
        ("band", "实时 S 超出底价表 ±6% 时，当天不下单"),
        ("legal", "8. 法务确认每日数据源之前，一律用阈值表"))}
    f = "research/cc14/MODEL_SPEC.md"
    ev = (f"规格 G5 要求下单所用报价来自 IB 界面（`{f}:{ln['g5']}`）。"
          f"下单时直接取自 IB 实时报价的是：标的现价 S、所卖合约的 bid/ask/mid（改价起点与下限）、所买回合约的 ask。"
          f"p_floor 与 B_max 不来自任何报价快照：底价 p_floor = p_min(S) 由模型参数 σ_P、J、μ_base（入场决策日的值）与 r、f、c_R1 算出，"
          f"预先按 S' = S × 0.94…1.06 列表（`:{ln['pmin']}`），下单时按 IB 实时 S 查表并向上取整到最小变动价位（`:{ln['lookup']}`）；"
          f"买回上限 B_max = C(μ_base | S, τ)·e^(−rτ) − f − h 用入场冻结的 σ_P、J、μ_base、r（`:{ln['freeze']}`、`:{ln['bmax']}`），"
          f"执行人只拿 IB 上的标的现价和合约 ask 去对表（`:{ln['ask']}`）；实时 S 超出底价表 ±6% 当天不下单（`:{ln['band']}`）。"
          f"09-25 收盘的期权链快照（部分为 Cboe 公开延迟数据）只用于研究阶段的筛选与选约（bid ≥ 0.05、价差、OI、容量过滤与 E[X] 计算，"
          f"`:{ln['chain']}`、`:{ln['filt']}`），不进入 p_floor、B_max，也不作下单报价。"
          f"【推论】§11.2 回差 h 中的\"入场价差\"规格未写来源，按 G5 应取入场下单时 IB 报价的价差")
    src_ = f"{f}:{ln['g5']}、:{ln['pmin']}、:{ln['bmax']}（§9.0、§7、§11.2、§11.7）"
    return ev, src_


def build_gates(h13: pd.DataFrame) -> pd.DataFrame:
    strat = note_input(ROOT / "research" / "STRATEGY_OPTION_SELLING.md")
    ccf = note_input(ROOT / "research" / "cc_overvalued" / "FACTS.md")
    lock = note_input(ROOT / "research" / "cc_overvalued" / "facts_cbrs_lockup_check.csv")
    lk = pd.read_csv(lock)
    lk_row = lk[lk["item"].str.contains("锁定是否限制卖出期权")].iloc[0]
    lk_end = lk[lk["item"].str.contains("锁定期结束")].iloc[0]
    # 锁定期结束日：招股书日期 + 180 天（含第 180 天），与 cc_overvalued 的推算逐字核对，不一致就报错
    prosp = pd.Timestamp("2026-05-13")
    lk_last = prosp + pd.Timedelta(days=180)
    lk_first_free = C.next_session(lk_last + pd.Timedelta(days=1))
    if str(lk_last.date()) not in lk_end["computed"] or str(lk_first_free.date()) not in lk_end["computed"]:
        raise ValueError(f"CBRS 锁定期推算与 facts_cbrs_lockup_check.csv 不一致：{lk_last.date()} / {lk_first_free.date()}")
    lock_end_txt = (f"招股书日期 {prosp.date()} + 180 天 = {lk_last.date()}（含第 180 天），{lk_first_free.date()} 起可卖；"
                    f"Q3 财报后第 2 个交易日若更早则提前")
    l_1162 = line_of(strat, "2. 核对股份来源与锁定：CBRS")
    l_13f = line_of(ccf, "【事实】13F 只显示 06-30 持有")
    l_src = line_of(ccf, "用 13F 前后对比也分不出股份来源")
    l_51a = line_of(ccf, "【推论】若这些股份是 IPO 配售或二级市场买入")
    hbm_q = quote("HBM_6K_ascu", "Toronto, Ontario, June 24, 2026 - Hudbay Minerals Inc.", end="(TSX, NYSE: HBM)")
    g5_ev, g5_src = g5_evidence()
    gate_desc = {"G1": "执行账户实时股数 ≥ 100 × 张数（13F 股数只用于研究）",
                 "G2": "CBRS：合规书面确认基金股份不受 424B4 锁定协议约束",
                 "G3": "HBM：股份记在 NYSE 线（美元），且 IB 把卖出的 call 识别为备兑",
                 "G4": "MXL：13F 无持仓，除非用户告知执行账户持有",
                 "G5": "下单所用报价来自 IB 界面，不用未经法务确认的抓取数据"}
    rows = []
    for t in T14:
        r = h13.loc[t]
        sh = int(r.shares_13f)
        c20, c30 = sh * 20 // 100 // 100, sh * 30 // 100 // 100
        # G1
        if sh > 0:
            ev = (f"13F（2026-06-30）{r.issuer_13f} {sh:,} 股（data/himension_13f_2026Q2_full.csv:{int(r.file_line)}），"
                  f"覆盖 20%/30% 需 {c20:,}/{c30:,} 张；13F 是管理人层面申报，不是执行账户实时持仓")
            st, note = "pending", "13F 申报主体是否即执行账户未确认（CLAUDE.md §2 第 1 条）；股票须未出借、未质押、未另挂卖单"
        else:
            ev = "13F（2026-06-30）无 MaxLinear 持仓（data/himension_13f_2026Q2_full.csv 无该发行人）"
            st, note = "fail", "13F 无持仓；即使执行账户另有持仓也须先确认股数"
        rows.append(dict(ticker=t, gate="G1", gate_desc=gate_desc["G1"], status=st, evidence=ev,
                         source="data/himension_13f_2026Q2_full.csv；MODEL_SPEC §9.0", confirm_by="交易台（IB 账户实时持仓）；用户确认 13F 主体与执行账户的关系",
                         date_checked=RUN_DATE, blocks_execution=st != "pass", note=note))
        # G2
        if t == "CBRS":
            ev = (f"锁定协议禁止锁定人卖出期权（\"sell any option or contract to purchase\"），例外 (vii)：本次发行中或发行后公开市场买入的股份不受限"
                  f"（research/cc_overvalued/facts_cbrs_lockup_check.csv：{lk_row['result']}）；13F 只显示 06-30 持有 {int(r.shares_13f):,} 股，"
                  f"03-31 季末尚未上市，用 13F 前后对比分不出股份来源（research/cc_overvalued/FACTS.md:{l_13f}、:{l_src}）；"
                  f"IPO 配售或二级市场买入的股份不受锁定、上市前股份锁定期内不能卖 call，须合规按来源确认（research/cc_overvalued/FACTS.md:{l_51a}）；"
                  f"锁定期结束：{lock_end_txt}（{lk_end['result']}）")
            rows.append(dict(ticker=t, gate="G2", gate_desc=gate_desc["G2"], status="pending", evidence=ev,
                             source=f"research/cc_overvalued/FACTS.md:{l_13f}、:{l_src}、:{l_51a}；research/cc_overvalued/facts_cbrs_lockup_check.csv；research/STRATEGY_OPTION_SELLING.md:{l_1162}；424B4 {SOURCES['CBRS_424B4']['url']}",
                             confirm_by="合规（书面）", date_checked=RUN_DATE, blocks_execution=True,
                             note="确认前不可执行；锁定期结束（推算 11-09 为最后一天、11-10 起，或 Q3 财报后第 2 个交易日较早者）后本闸门只剩 Rule 144 等一般核查，日期仍须合规确认"))
        else:
            rows.append(dict(ticker=t, gate="G2", gate_desc=gate_desc["G2"], status="not_applicable", evidence="G2 只针对 CBRS",
                             source="MODEL_SPEC §9.0", confirm_by="", date_checked=RUN_DATE, blocks_execution=False, note=""))
        # G3
        if t == "HBM":
            ev = (f"Hudbay 在 TSX 与 NYSE 两地上市，代码均为 HBM（6-K 附件 99.1，2026-06-24：\"{hbm_q[:160]}…\"）；"
                  f"13F 按 CUSIP {r.cusip} 申报，不区分上市线；IB 是否把卖出的美国 HBM call 识别为由该持仓覆盖，本任务无法核实")
            rows.append(dict(ticker=t, gate="G3", gate_desc=gate_desc["G3"], status="pending", evidence=ev,
                             source=f"{SOURCES['HBM_6K_ascu']['url']}（存档 data/cc14/raw/web/{SOURCES['HBM_6K_ascu']['rel']}）；data/himension_13f_2026Q2_full.csv:{int(r.file_line)}",
                             confirm_by="交易台向 IB 确认（持仓所在交易所/币种；备兑识别与保证金）", date_checked=RUN_DATE,
                             blocks_execution=True, note="若股份在 TSX 线（加元），美国期权不能视为备兑，须按裸卖处理，不可执行"))
        else:
            rows.append(dict(ticker=t, gate="G3", gate_desc=gate_desc["G3"], status="not_applicable", evidence="G3 只针对 HBM",
                             source="MODEL_SPEC §9.0", confirm_by="", date_checked=RUN_DATE, blocks_execution=False, note=""))
        # G4
        if t == "MXL":
            rows.append(dict(ticker=t, gate="G4", gate_desc=gate_desc["G4"], status="fail",
                             evidence="13F（2026-06-30）无 MaxLinear 持仓；用户未告知执行账户持有",
                             source="data/himension_13f_2026Q2_full.csv；MODEL_SPEC §0.1、§9.0", confirm_by="用户",
                             date_checked=RUN_DATE, blocks_execution=True, note="只给每 100 股口径作参考"))
        else:
            rows.append(dict(ticker=t, gate="G4", gate_desc=gate_desc["G4"], status="not_applicable", evidence="G4 只针对 MXL",
                             source="MODEL_SPEC §9.0", confirm_by="", date_checked=RUN_DATE, blocks_execution=False, note=""))
        # G5：只能在下单那一刻确认（报价来源），与数据源法务确认无关；后者只约束 §11.8 的每日重算，另记在 FACTS.md
        rows.append(dict(ticker=t, gate="G5", gate_desc=gate_desc["G5"], status="pending",
                         evidence=g5_ev, source=g5_src, confirm_by="交易台（每张订单记录所用报价来源）",
                         date_checked=RUN_DATE, blocks_execution=True,
                         note=f"只能在下单时逐单确认，故研究阶段一律 pending；数据源法务确认不是本闸门的条件，只决定能否做 §11.8 的每日重算（research/cc14/MODEL_SPEC.md:{line_of(SPEC, '8. 法务确认每日数据源之前，一律用阈值表')}）"))
    return pd.DataFrame(rows)


# ======================================================================== 2. 最小变动价位
def rule_ticks(q: str) -> tuple[float, float, float]:
    """从 Rule 5.4(a) 引语取 (分界价, 分界以下 tick, 分界及以上 tick)。
    引语形如 "... $0.01 Lower than $3.00 ... $0.05 $3.00 and higher"：金额依次为 下tick、分界、上tick、分界。"""
    a = [float(x) for x in re.findall(r"\$(\d+\.\d+)", q)]
    if len(a) != 4 or a[1] != a[3] or "Lower than" not in q or "and higher" not in q:
        raise ValueError(f"Rule 5.4(a) 引语的金额无法解析为 下tick/分界/上tick/分界：{q!r}")
    return a[1], a[0], a[2]


ORDINAL_ZH = {"first": "一", "second": "二", "third": "三", "fourth": "四"}
NUMBER_EN = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12}
MONTH_ZH = {"January": "1 月", "February": "2 月", "March": "3 月", "April": "4 月", "May": "5 月", "June": "6 月", "July": "7 月",
            "August": "8 月", "September": "9 月", "October": "10 月", "November": "11 月", "December": "12 月"}


ORDINAL_N = {"first": 1, "second": 2, "third": 3, "fourth": 4}
MONTH_N = {k: i for i, k in enumerate(MONTH_ZH, 1)}
ZH_COUNT = {1: "一", 2: "两", 3: "三", 4: "四", 5: "五"}
D_START, D_END = "(d) Requirements for Penny Interval Program.", "(6) Delisted or Ineligible Option Classes."


def rule_54d_clauses(t: str) -> dict[str, str]:
    """把 Rule 5.4(d) 切成子条款：{"(d)(1)": 文本, "(d)(2)(A)": …, "(d)(2)(B)": …, "(d)(3)": …}。
    子条款标题形如 "(3) Newly listed Option Classes."（括号数字后接大写字母开头的标题），(2) 再按 "(A) …" "(B) …" 细分。"""
    i = t.find(D_START)
    j = t.find(D_END, i)
    if i < 0 or j < 0:
        raise ValueError("Rule 5.4(d) 的起止标题在原文里找不到")
    d = t[i + len(D_START):j]
    heads = list(re.finditer(r"\((\d)\) ([A-Z][A-Za-z ]+)\. ", d))
    out: dict[str, str] = {}
    for k, h in enumerate(heads):
        body = d[h.start():heads[k + 1].start() if k + 1 < len(heads) else len(d)]
        subs = list(re.finditer(r"\(([A-Z])\) ([A-Z][A-Za-z ]+)\. ", body))
        if subs:
            for q, u in enumerate(subs):
                out[f"(d)({h.group(1)})({u.group(1)})"] = body[u.start():subs[q + 1].start() if q + 1 < len(subs) else len(body)]
        else:
            out[f"(d)({h.group(1)})"] = body
    if [k[:6] for k in out][:1] != ["(d)(1)"]:
        raise ValueError(f"Rule 5.4(d) 子条款切分异常：{list(out)}")
    return out


ADD_CLAUSE = r"will be added (?:to the Penny Program )?on the first trading day"


def rule_54d() -> dict:
    """Rule 5.4(d) 的加入/剔除门槛，从存档规则原文现场解析（找不到即报错），报告不写死。
    新增途径 = (d) 子条款里写有 "will be added … on the first trading day" 的条款；现有原文是 (d)(2)(A) 年度复核、
    (d)(3) 新上市期权类、(d)(4) 活跃度激增三条。途径的条数与编号由原文数出，若与下面逐条解析的三条不一致即报错。
    每条途径的排名、观察窗、价格上限、加入时点与停留期都从它自己的条款里取，不互相借用。"""
    t = text("cboe_c1_rulebook")
    cl = rule_54d_clauses(t)
    adds = [k for k, v in cl.items() if re.search(ADD_CLAUSE, v)]
    key = {"annual": "(d)(2)(A)", "remove": "(d)(2)(B)", "newly": "(d)(3)", "growth": "(d)(4)", "initial": "(d)(1)", "corp": "(d)(5)"}
    if sorted(adds) != sorted([key["annual"], key["newly"], key["growth"]]):
        raise ValueError(f"Rule 5.4(d) 的新增途径与解析器不一致，须人工补充：{adds}")
    pats = {
        "annual": r"any option class not in the Penny Program that is among the (\d+) most actively traded multiply listed option classes "
                  r"overlying securities priced below \$(\d+), or an index at an index level below \$\d+, will be added to the Penny Program "
                  r"on the first trading day of (\w+)",
        "remove": r"any option class in the Penny Program that falls outside the (\d+) most actively traded multiply listed option classes "
                  r"will be removed from the Penny Program on the first trading day of (\w+)",
        "newly": r"\(3\) Newly listed Option Classes\. The Exchange may add to the Penny Program a newly listed option class provided that "
                 r"\(i\) it is among the (\d+) most actively traded multiply listed option classes, as ranked by National Cleared Volume at OCC, "
                 r"in its (\w+) full calendar month of trading and \(ii\) the underlying security is priced below \$(\d+)"
                 r"[^.]*\. Any option class added under this provision will be added on the first trading day of the month after it qualifies "
                 r"and will remain in the Penny Program for (\w+) full calendar year",
        "growth": r"\(4\) Classes with Significant Growth in Activity\. The Exchange may add any option class to the Penny Program, provided that "
                  r"\(i\) it is among the (\d+) most actively traded multiply listed option classes, as ranked by National Cleared Volume at OCC, "
                  r"in the past (\w+) full calendar months of trading and \(ii\) the underlying security is priced below \$(\d+)"
                  r"[^.]*\. Any option class added under this provision will be added on the first trading day of the (\w+) full month "
                  r"after it qualifies and will remain in the Penny Program for the rest of the calendar year",
        "initial": r"\(1\) Initial Selection\. On the first trading day of the \w+ full calendar month after \w+ \d+, (\d{4})",
        "corp": r"\(5\) Corporate Actions\. If a corporate action involves one or more option classes in the Penny Program, "
                r"all adjusted and unadjusted series of the option class will be included",   # 原文此处跨页，页码夹在句中，只匹配到页码之前
    }
    m = {k: re.search(v, cl[key[k]]) for k, v in pats.items()}
    # (d)(2) 的引言（年度复核的排名窗口）在 (A) 之前，rule_54d_clauses 不保留，直接在 (d) 段里找
    d_all = t[t.find(D_START):t.find(D_END)]
    m["review"] = re.search(r"\(2\) Annual Review\. Commencing in December (\d{4}) and each December thereafter, OCC will rank all multiply "
                            r"listed option classes based on National Cleared Volume for the (\w+) full calendar months from (\w+) (\d+) "
                            r"through (\w+) (\d+)", d_all)
    miss = [k for k, v in m.items() if v is None]
    if miss:
        raise ValueError(f"Rule 5.4(d) 原文里找不到：{miss}")
    a, rm, n, g = m["annual"], m["remove"], m["newly"], m["growth"]
    rv = m["review"]
    for w, d in ((a.group(3), MONTH_ZH), (rm.group(2), MONTH_ZH), (n.group(2), ORDINAL_ZH), (n.group(4), NUMBER_EN),
                 (g.group(2), NUMBER_EN), (g.group(4), ORDINAL_ZH), (rv.group(2), NUMBER_EN), (rv.group(3), MONTH_ZH),
                 (rv.group(5), MONTH_ZH)):
        if w not in d:
            raise ValueError(f"Rule 5.4(d) 原文的词 {w!r} 不在对照表里，须人工补充")
    return dict(add_paths=adds, n_add_paths=len(adds),
                add_rank=int(a.group(1)), px_cap=float(a.group(2)), add_month=MONTH_ZH[a.group(3)],
                remove_rank=int(rm.group(1)), remove_month=MONTH_ZH[rm.group(2)],
                newly_rank=int(n.group(1)), newly_window_month=ORDINAL_ZH[n.group(2)], newly_px_cap=float(n.group(3)),
                newly_stay_years=NUMBER_EN[n.group(4)],
                growth_rank=int(g.group(1)), growth_lookback_months=NUMBER_EN[g.group(2)], growth_px_cap=float(g.group(3)),
                growth_added_full_month=ORDINAL_ZH[g.group(4)], growth_added_full_month_n=ORDINAL_N[g.group(4)],
                review_from_month=MONTH_N[rv.group(3)], review_from_day=int(rv.group(4)),
                review_to_month=MONTH_N[rv.group(5)], review_to_day=int(rv.group(6)),
                initial_year=int(m["initial"].group(1)))


def penny_path_sentence(r5: dict, non: list[str], px: pd.Series) -> str:
    """FACTS.md §2 的 Rule 5.4(d) 推论句：途径条数、各途径门槛都取自 rule_54d() 的现场解析，名字判断取自价格与代码元数据。
    价格判断除 ASOF 收盘外，还看 (d)(4) 观察窗起点（或上市日，取较晚者）以来的最低收盘：原文没写价格按哪一天判定，
    窗口内曾低于上限的名字不能只凭 ASOF 价格排除。近一年内 IPO 的名字另说明 (d)(3) 的观察月未核查。"""
    caps = {r5["px_cap"], r5["newly_px_cap"], r5["growth_px_cap"]}
    if len(caps) != 1:
        raise NotImplementedError(f"Rule 5.4(d) 各途径价格上限不同（{sorted(caps)}），须改写本句的分名字判断")
    cap = caps.pop()
    cap_s, n_s = fmt_money(cap), ZH_COUNT[r5["n_add_paths"]]
    asof_s = C.ASOF.strftime("%m-%d")
    meta = C.load_meta()
    close = C.load_prices("close_raw", non)
    close = close[close.index <= C.ASOF]
    win0 = (C.ASOF.to_period("M") - r5["growth_lookback_months"]).start_time
    ipo_cut = C.ASOF - pd.DateOffset(years=r5["newly_stay_years"])
    steady, crossed = [], []
    for t in non:
        if px[t] < cap:
            continue
        fv = meta.loc[t, "first_valid_date"]
        since = f"上市（{fv.date()}）以来" if fv > win0 else f"{win0.date()} 以来"
        lo = float(close.loc[close.index >= max(win0, fv), t].min())
        (steady if lo >= cap else crossed).append((t, since, lo))
    ipo = [t for t in non if meta.loc[t, "first_valid_date"] >= ipo_cut and "IPO" in str(meta.loc[t, "note"])]
    rest = [t for t in non if px[t] < cap]
    # 不在清单、ASOF 股价低于上限的名字：价格是否可能是原因，看最近一次年度复核排名窗口起点（或上市日）以来的最高收盘。
    # 最近一次年度复核加入日是 ASOF 当年 1 月（原文 add_month），其排名窗口在上一年；(d)(4) 窗口起点 win0 更晚，已被覆盖。
    rv0 = pd.Timestamp(C.ASOF.year - 1, r5["review_from_month"], r5["review_from_day"])
    p0 = min(rv0, win0)
    px_out, px_open = [], []
    for t in rest:
        fv = meta.loc[t, "first_valid_date"]
        since = f"上市（{fv.date()}）以来" if fv > p0 else f"{p0.date()} 以来"
        hi = float(close.loc[close.index >= max(p0, fv), t].max())
        (px_out if hi < cap else px_open).append((t, since, hi))
    s = (f"- 【推论】Rule 5.4(d)（存档原文现场解析）新增 penny 类有{n_s}条途径，即 (d) 子条款中写明加入时点的 {'、'.join(r5['add_paths'])}；"
         f"(d)(1) 是 {r5['initial_year']} 年的初选，(d)(5) 只处理已在程序内的类因公司行动产生的调整系列，都不是这些名字的新增途径。"
         f"(d)(2)(A) 年度复核：标的价格低于 {fmt_money(r5['px_cap'])} 美元且成交量排名进入前 {r5['add_rank']}，{r5['add_month']}首个交易日加入。"
         f"(d)(3) 新上市期权类：期权上市后第{r5['newly_window_month']}个完整日历月的成交量排名进入前 {r5['newly_rank']} "
         f"且标的价格低于 {fmt_money(r5['newly_px_cap'])} 美元，交易所可以加入，加入日为符合条件的下一个月首个交易日，"
         f"留满 {r5['newly_stay_years']} 个完整日历年，之后按年度复核处理。"
         f"(d)(4) 活跃度激增：过去 {r5['growth_lookback_months']} 个完整日历月的成交量排名进入前 {r5['growth_rank']} "
         f"且标的价格低于 {fmt_money(r5['growth_px_cap'])} 美元，交易所可以加入，加入日为符合条件后第{r5['growth_added_full_month']}个完整月的首个交易日，"
         f"留到当年年底，之后按年度复核处理。排名落到前 {r5['remove_rank']} 之外的在 {r5['remove_month']}首个交易日剔除。"
         f"{n_s}条途径的价格上限都是 {cap_s} 美元。")
    if steady:
        s += ("、".join(f"{t} {since}最低收盘 {lo:.2f} 美元" for t, since, lo in steady)
              + f"，一直不低于上限，按价格{n_s}条途径都不符合。")
    for t, since, lo in crossed:
        s += (f"{t} {asof_s} 收盘 {px[t]:.2f} 美元不低于上限，按这一价格{n_s}条途径都不符合；但{since}最低收盘 {lo:.2f} 美元，曾低于上限，"
              f"原文没写价格按哪一天判定，不能只凭 {asof_s} 的价格排除。")
    for t in ipo:
        s += (f"{t} 于 {meta.loc[t, 'first_valid_date'].date()} 上市，(d)(3) 看的是其期权上市后第{r5['newly_window_month']}个完整日历月，"
              f"该月是哪个月、当月排名与当时股价本任务未核查。")
    k_m = r5["growth_added_full_month_n"]
    # 在 Q 月符合条件 → 第 k_m 个完整月（Q + k_m 月）首个交易日加入；Q ≥ ASOF 月 − k_m + 1 的还没加入
    q0 = C.ASOF.to_period("M") - k_m + 1
    pending = (f"也可能已按 (d)(4) 符合条件、但还没到加入日（(d)(4) 在符合条件后第{r5['growth_added_full_month']}个完整月的首个交易日才加入，"
               f"{q0.year} 年 {q0.month} 月及以后才符合条件的名字最早 {(q0 + k_m).year} 年 {(q0 + k_m).month} 月才加入，此时还不在清单）")
    rv_txt = (f"区间从最近一次年度复核（{C.ASOF.year} 年 {r5['add_month']}加入）的排名窗口起点 {rv0.date()} 算起"
              f"（窗口至 {pd.Timestamp(C.ASOF.year - 1, r5['review_to_month'], r5['review_to_day']).date()}），"
              f"已含 (d)(4) 的 {r5['growth_lookback_months']} 个月观察窗")
    if px_out:
        s += ("、".join(t for t, _, _ in px_out) + f" 股价低于上限但不在清单。按价格数据，" + "、".join(f"{t} {since}最高收盘 {hi:.2f} 美元" for t, since, hi in px_out)
              + f"，都低于上限（{rv_txt}），价格不是原因；"
              f"可能是成交量排名未达标（年度复核要进入前 {r5['add_rank']}，(d)(4) 要进入前 {r5['growth_rank']}），{pending}。")
    if px_open:
        s += ("、".join(t for t, _, _ in px_open) + " 股价低于上限但不在清单；" + "、".join(f"{t} {since}最高收盘 {hi:.2f} 美元" for t, since, hi in px_open)
              + f"，曾不低于上限。可能是成交量排名未达标，也可能复核时股价不低于上限，{pending}。")
    return s + "下单前按最新报告复核。"


def build_ticks() -> pd.DataFrame:
    cur, asof, old = src("cboe_penny_20260928"), src("cboe_penny_20260925"), src("cboe_penny_20260901")
    rule_q = quote("cboe_c1_rulebook", "Class Participating in Penny Interval $0.01", end="$3.00 and higher", maxlen=200)
    rule_q2 = quote("cboe_c1_rulebook", "Class Not Participating in Penny Interval $0.05", end="$3.00 and higher", maxlen=200)
    tick_pen, tick_non = rule_ticks(rule_q), rule_ticks(rule_q2)
    if tick_pen[0] != tick_non[0]:
        raise ValueError(f"Rule 5.4(a) 两类的分界价不同：{tick_pen} / {tick_non}")
    brk = tick_pen[0]
    d_cur = pd.read_csv(cur["path"]).set_index("OSI Root")
    d_asof = pd.read_csv(asof["path"]).set_index("OSI Root")
    d_old = pd.read_csv(old["path"]).set_index("OSI Root")
    rows = []
    for t in T14:
        inp = t in d_cur.index
        tt = d_cur.loc[t, "Tick Type"] if inp else ""
        desc = d_cur.loc[t, "Underlying Description"] if inp else ""
        adj = sorted(r for r in d_cur.index if re.fullmatch(rf"\d{t}", str(r)))
        _, lo, hi = tick_pen if inp else tick_non
        # 用 09-25 链核对：每类全部报价应是本类 lo（<分界）与 hi（≥分界）的整数倍；
        # penny 类分界价以下还应有不是非 penny 类同段 tick 整数倍的报价（区别于非 penny 类）
        n_lo = n_hi = 0
        off5_lo = off10_hi = off5_hi = own_lo = own_hi = np.nan
        chain_path = C.CHAIN_PATHS.get(t)
        if chain_path is not None and chain_path.exists():
            note_input(chain_path)
            c = pd.read_parquet(chain_path)
            c = c[c["option_type"].astype(str).str.lower().str.startswith("c")] if "option_type" in c else c
            q = pd.concat([c["bid"], c["ask"]]).astype(float)
            q = q[q > 0]
            ql, qh = q[q < brk], q[q >= brk]

            def off(s, inc):
                return float((np.abs(np.round(s / inc) - s / inc) > 1e-6).mean()) if len(s) else np.nan
            n_lo, n_hi = len(ql), len(qh)
            off5_lo, off5_hi, off10_hi = off(ql, tick_non[1]), off(qh, tick_non[1]), off(qh, tick_non[2])
            own_lo, own_hi = off(ql, lo), off(qh, hi)
        on_grid = (n_lo == 0 or own_lo == 0) and (n_hi == 0 or own_hi == 0)
        if n_lo + n_hi == 0:
            consistent = "无链数据"
        elif inp:
            consistent = "一致" if on_grid and (n_lo == 0 or off5_lo > 0) else "不一致"
        else:
            consistent = "一致" if on_grid else "不一致"
        rows.append(dict(
            ticker=t, osi_root=t, in_penny_program=inp, cboe_tick_type=tt if inp else "不在清单（非 penny 类）",
            underlying_description=desc, adjusted_roots_in_list=";".join(adj),
            tick_breakpoint=brk, tick_below_3=lo, tick_at_or_above_3=hi,
            same_on_2026_09_25=(t in d_asof.index) == inp, same_on_2026_09_01=(t in d_old.index) == inp,
            chain_file=rel(chain_path) if chain_path is not None and chain_path.exists() else "",
            chain_quotes_below3=n_lo, chain_frac_below3_not_nickel=off5_lo,
            chain_quotes_at_or_above3=n_hi, chain_frac_above3_not_nickel=off5_hi, chain_frac_above3_not_dime=off10_hi,
            chain_check=consistent,
            list_source=cur["url"], list_file=f"data/cc14/raw/web/{cur['rel']}", list_sha256=cur["sha256"],
            rule_source=f"Cboe Options (C1) Rule 5.4(a)：{rule_q} ‖ {rule_q2}",
            rule_file=f"data/cc14/raw/web/{SOURCES['cboe_c1_rulebook']['rel']}", date_checked=cur["retrieved"]))
    return pd.DataFrame(rows)


# ======================================================================== 3. 已有研究结论
# (适用名字, 文件, 行内锚点, 章节, 研究, 结论要点, 证据等级)
PRIOR = [
    # ---- 组合层（十只研究组合；新名字只能类推）
    ("PORTFOLIO", "research/STRATEGY_OPTION_SELLING.md", "**默认不卖 call。减仓用股票订单", "§0.1", "策略文档 v5 草案",
     "默认不卖 call；减仓用 GTD、LOC 或算法卖出；建议不保留备兑 call 替代", "策略结论（未签字）"),
    ("PORTFOLIO", "research/STRATEGY_OPTION_SELLING.md", "1. 不以增厚收益为目的卖 call（模式 2 晋级之前）", "§0.3", "策略文档 v5 草案",
     "不以增厚收益为目的卖 call，除非新规则先在前推数据上通过预注册检验", "策略结论（未签字）"),
    ("PORTFOLIO", "research/STRATEGY_OPTION_SELLING.md", "| 跨财报 | 待检验变量 |", "§0.7", "执行研究",
     "跨财报时 call 相对限价单 6/6 更差；财报前后卖 call 均为负或约 0", "真实 bid 回测"),
    ("PORTFOLIO", "research/STRATEGY_OPTION_SELLING.md", "- ② 跨财报时五只等权 call − 限价单为", "§6.4 依据②", "执行研究",
     "跨财报时五只（NVDA GOOGL MU INTC LITE）等权 call − 限价单 −0.05% 到 −0.55%，6/6 为负", "真实 bid 回测"),
    ("PORTFOLIO", "research/RESEARCH_FINDINGS.md", "13. **全研究的结论**", "§2 第 13 条", "全研究",
     "在可检验的全部名字上，'期权贵时卖备兑 call'不能提高总回报；无条件卖同样为负（同业 10/11）", "真实 bid 回测 + 预注册检验"),
    ("PORTFOLIO", "research/BRIEFING.md", "结论：没有证据表明卖备兑 call 能让总回报高于持仓不动。", "开场", "汇报讲稿",
     "没有证据表明卖备兑 call 能让总回报高于持仓不动；建议默认不卖", "汇报结论（未签字）"),
    ("PORTFOLIO", "research/STRATEGY_OPTION_SELLING.md", "2. **卖 call 在到期时就已跑输持有。**", "§0.6 事实 2", "B-1 真实 bid 回测",
     "x = 10%、约 30 天，到期时每笔相对持有 GOOGL −0.41% 到 LITE −3.08%，五只等权 −1.81%", "真实 bid 回测"),
    # ---- INTC
    ("INTC", "research/STRATEGY_OPTION_SELLING.md", "| ③ 不是 INTC | INTC 一律用股票订单。", "§6.4 条件③", "策略文档 v5 草案",
     "INTC 一律用股票订单（限价单 6/6 占优）", "策略结论（未签字）"),
    ("INTC", "research/STRATEGY_OPTION_SELLING.md", "- ③ INTC 6 个组合 call − 限价单全为负", "§6.4 依据③", "执行研究",
     "INTC 6 个组合 call − 限价单全为负（−0.59% 到 −1.56%），非重叠多相位 6/6 为负", "真实 bid 回测"),
    ("INTC", "research/STRATEGY_OPTION_SELLING.md", "| INTC | 11.66% | 否：条件③", "§4.2", "策略文档 v5 草案",
     "INTC 不得用备兑 call 替代（条件③）；B-2 未通过", "策略结论（未签字）"),
    ("INTC", "research/STRATEGY_OPTION_SELLING.md", "4. **唯一的候选 INTC 在预注册严格检验中四条标准全部未满足（0/4）。**", "§0.6 事实 4", "B-2 预注册检验",
     "B-2 0/4：顺序模拟全期跑输持有 34.27%，SPA p = 0.453，同业 1/11 为正", "预注册检验"),
    ("INTC", "research/phaseB2/PHASE_B2_SUMMARY.md", "**INTC 未通过 B-2：预注册 C1–C4 四条全部不满足。", "§1", "B-2 预注册检验",
     "INTC 未通过 B-2；期权定价线在全部可检验名字上关闭，不启动纸面交易", "预注册检验"),
    ("INTC", "research/phaseB2/PREREGISTRATION.md", "# Phase B-2 预注册：INTC 条件性备兑 call 的严格检验", "标题", "B-2 预注册（只读）",
     "B-2 判定标准在任何新计算前写定（C1–C4 须全部满足）", "预注册检验"),
    ("INTC", "research/RESEARCH_FINDINGS.md", "| C1 | 全期 slice 超额总回报 > 0", "§10.1", "B-2 预注册检验",
     "C1：H1 全期 −34.27% V0，年化 −3.00 pp；22 笔被行权 7 笔", "预注册检验"),
    ("INTC", "research/RESEARCH_FINDINGS.md", "- 按预注册 §7：期权定价线在全部可检验名字上关闭", "§10.6", "B-2 预注册检验",
     "按预注册 §7，重启只能写新预注册并只用 2026-09-25 之后的新数据", "预注册检验"),
    ("INTC", "research/RESEARCH_FINDINGS.md", "| INTC | **有条件通过，唯一候选** | 不通过 |", "§9.8", "B-1 真实 bid 回测",
     "B-1 时 INTC 为 R0 有条件候选（R1 不通过），后被 B-2 否定", "真实 bid 回测（已被 B-2 取代）"),
    ("INTC", "research/RESEARCH_FINDINGS.md", "| INTC | 950 | 22% | 1.25% |", "§9.2", "B-1 真实 bid 回测",
     "无条件 x = 10%、30 天：R0 每期 −5.19%，R1 −0.87%（CI 跨 0）", "真实 bid 回测"),
    ("INTC", "research/RESEARCH_FINDINGS.md", "| INTC | 35 | 8.1% | 19.0% |", "§4.5", "Phase A 财报跳空",
     "INTC 财报 |反应| 中位 8.1%、p95 19.0%；财报日 |反应| 中位 = 非财报日日 σ 的 2.9 倍（列'财报日中位 / 普通日 σ'：中位 |反应| ÷ 普通日日收益 σ，不是财报日 σ 与普通日 σ 之比）", "价格统计"),
    ("INTC", "research/BRIEFING.md", "2. **INTC 预注册检验 0/4**", "四、第 2 条", "汇报讲稿", "INTC 预注册检验 0/4", "预注册检验"),
    ("INTC", "research/STRATEGY_OPTION_SELLING.md", "| INTC | 123.00 | 10-22（估算）", "§12.2", "09-25 快照",
     "现在不能用 call（条件②③）；下一次财报 10-22（估算）", "单日快照"),
    ("INTC", "research/cc_overvalued/options/SCREEN.md", "- 〔推论〕基准：无合约通过。σ_P = 72.1%", "§4.1", "cc_overvalued 筛选",
     "09-25 报价、默认口径（σ_P）下 INTC 0 张通过", "单日快照 + 模型"),
    ("INTC", "research/cc_overvalued/gate/GATE_TEST.md", "4. 【事实】按用户选约规则回放", "§0 第 4 条", "cc_overvalued 估值门控检验",
     "门控开启且'更划算'时按用户规则卖，每张到期超额 INTC −5.1%、LITE −5.9%，差于不设门控", "真实 bid 回测（样本不足）"),
    ("INTC", "research/cc_overvalued/gate/GATE_TEST.md", "7. 【推论】历史数据不支持", "§0 第 7 条", "cc_overvalued 估值门控检验",
     "历史数据不支持'高估时卖 call 会更好'；差距来自 2025–26", "真实 bid 回测（样本不足）"),
    # ---- 四只高估名字共用（cc_overvalued）
    ("INTC,NBIS,LITE,CBRS", "research/cc_overvalued/options/SCREEN.md", "1. 〔推论〕按统一定义的基准判定，四只都没有", "§0 第 1 条", "cc_overvalued 筛选",
     "09-25 报价下默认口径 0 张通过；按用户规则现在四只都不卖", "单日快照 + 模型"),
    ("INTC,NBIS,LITE,CBRS", "research/STRATEGY_CC_OVERVALUED.md", "1. 〔推论〕D1 决定之前按 σ_P 判定", "§0.2 第 1 条", "cc_overvalued 策略草案",
     "D1 决定前按 σ_P 判定：四只都不卖", "模型"),
    ("INTC,NBIS,LITE,CBRS", "research/STRATEGY_CC_OVERVALUED.md", "6. 〔推论〕改用行权价自身的 IV", "§0.2 第 6 条", "cc_overvalued 策略草案",
     "改用行权价自身 IV（IVk）后 14 张里通过 0 张；现有通过全部来自把平值波动率用于虚值行权价", "模型"),
    # ---- MU
    ("MU", "research/STRATEGY_OPTION_SELLING.md", "| MU | 3.03% | 条件满足时可", "§4.2", "策略文档 v5 草案",
     "MU 仅在保留 call 替代且七条件全满足时可用 call，决定单须注明证据依赖 2025–26", "策略结论（未签字）"),
    ("MU", "research/STRATEGY_OPTION_SELLING.md", "| ⑤ 名字 | NVDA；MU（合格区优势全部来自 2025–26", "§6.4 条件⑤", "执行研究",
     "MU 合格区优势全部来自 2025–26，剔除后约 −0.03%", "真实 bid 回测"),
    ("MU", "research/STRATEGY_OPTION_SELLING.md", "合格区按市场阶段拆分", "§6.4", "执行研究",
     "MU 全样本 +1.45%，剔除 2025 年以后 −0.03%，2022 年 −3.01%（60 天，call − 限价单，不跨财报）", "真实 bid 回测"),
    ("MU", "research/STRATEGY_OPTION_SELLING.md", "| MU | 694 | +11.92%", "§6.3", "执行研究",
     "有条件减仓时 LOC 相对 call 均值 MU +11.92%（CI 不含 0）：LOC 更优", "真实 bid 回测"),
    ("MU", "research/RESEARCH_FINDINGS.md", "| MU | 955 | 33% | 1.65% |", "§9.2", "B-1 真实 bid 回测",
     "无条件 x = 10%、30 天：R0 每期 −46.25%，R1 −8.22%", "真实 bid 回测"),
    ("MU", "research/RESEARCH_FINDINGS.md", "| MU | 不通过，无可执行触发 | 不通过 |", "§9.8", "B-1 真实 bid 回测",
     "MU 不通过；IV 百分位触发反而挑中抛物线段", "真实 bid 回测"),
    ("MU", "research/RESEARCH_FINDINGS.md", "| MU | 21 | 29.6% |", "§4.2.1", "Phase A 价格统计",
     "x = 10%、T = 21：BE 月化 23.09%，BS 参考 2.39%，不可达", "价格统计"),
    ("MU", "research/RESEARCH_FINDINGS.md", "| MU | 34 | 5.6% | 15.1% |", "§4.5", "Phase A 财报跳空",
     "MU 财报 |反应| 中位 5.6%、p95 15.1%；≥+8% 跳空后 21 日 8 次中 3 次为正", "价格统计"),
    ("MU", "research/STRATEGY_OPTION_SELLING.md", "| MU | 1082.28 | 09-30（已确认）", "§12.2", "09-25 快照",
     "现在不能用 call（条件②）；09-30 财报已确认", "单日快照"),
    # ---- LITE
    ("LITE", "research/STRATEGY_OPTION_SELLING.md", "| LITE | 0.92% | 否：条件⑤", "§4.2", "策略文档 v5 草案",
     "LITE 不得用备兑 call 替代（条件⑤；按合规合约单日上限 1–2 张）", "策略结论（未签字）"),
    ("LITE,NBIS,CBRS,HBM", "research/STRATEGY_OPTION_SELLING.md", "| 对 TSM、LITE、CRWV、NBIS、CBRS、HBM 用 call |", "§8", "策略文档 v5 草案",
     "明确禁止对 TSM、LITE、CRWV、NBIS、CBRS、HBM 用 call", "策略结论（未签字）"),
    ("LITE", "research/RESEARCH_FINDINGS.md", "| LITE | 876 | 34% | 1.81% |", "§9.2", "B-1 真实 bid 回测",
     "无条件 x = 10%、30 天：R0 每期 −93.47%，R1 −18.33%", "真实 bid 回测"),
    ("LITE", "research/RESEARCH_FINDINGS.md", "| LITE | 不通过，无可执行触发 | 不通过 |", "§9.8", "B-1 真实 bid 回测",
     "LITE 不通过；触发把被行权率从 35% 抬到 51%", "真实 bid 回测"),
    ("LITE", "research/RESEARCH_FINDINGS.md", "| LITE | 21 | 31.1% |", "§4.2.1", "Phase A 价格统计",
     "x = 10%、T = 21：BE 月化 50.14%，BS 参考 2.92%，不可达", "价格统计"),
    ("LITE", "research/RESEARCH_FINDINGS.md", "| LITE | 35 | 6.9% | 21.6% |", "§4.5", "Phase A 财报跳空",
     "LITE 财报 |反应| 中位 6.9%、p95 21.6%，≥+12% 比例 17%", "价格统计"),
    ("LITE", "research/cc_overvalued/options/SCREEN.md", "- 〔推论〕基准：无合约通过。σ_P = 86.3%", "§4.3", "cc_overvalued 筛选",
     "09-25 报价、默认口径下 LITE 0 张通过", "单日快照 + 模型"),
    ("LITE", "research/cc_overvalued/gate/GATE_TEST.md", "5. 【事实】差距来自 2025 至 2026 年。", "§0 第 5 条", "cc_overvalued 估值门控检验",
     "2025–26 门控开启日到期超额 INTC −7.1%、LITE −7.9%，被行权率 40%、56%", "真实 bid 回测"),
    ("LITE", "research/STRATEGY_OPTION_SELLING.md", "| LITE | 941.65 | 11-05（估算", "§12.2", "09-25 快照",
     "现在不能用 call（条件②⑤）；下一次财报 11-05（估算）", "单日快照"),
    # ---- NBIS
    ("NBIS", "research/STRATEGY_OPTION_SELLING.md", "| NBIS | 2.89% | 否：条件⑤（无历史证据）", "§4.2", "策略文档 v5 草案",
     "NBIS 不得用备兑 call 替代（无历史证据）", "策略结论（未签字）"),
    ("NBIS", "research/RESEARCH_FINDINGS.md", "| NBIS | 21 | 50.6% |", "§4.2.1", "Phase A 价格统计",
     "单一路径：T = 21 被行权概率 50.6%，BE 月化 250.56%，不可外推", "价格统计（单一路径）"),
    ("NBIS", "research/RESEARCH_FINDINGS.md", "| NBIS | 7 | 7.0% | 29.5% |", "§4.5", "Phase A 财报跳空",
     "NBIS 财报 7 次，|反应| 中位 7.0%、p95 29.5%，≥+12% 比例 43%", "价格统计（样本小）"),
    ("NBIS", "research/cc_overvalued/options/SCREEN.md", "- 〔推论〕基准：无合约通过。σ_P = 93.2%", "§4.2", "cc_overvalued 筛选",
     "09-25 报价、默认口径下 NBIS 0 张通过", "单日快照 + 模型"),
    ("NBIS", "research/STRATEGY_CC_OVERVALUED.md", "4. 〔推论〕但 NBIS K380 在 09-25 只成交 9 张", "§0.2 第 4 条", "cc_overvalued 策略草案",
     "唯一在 IVd 下通过的 NBIS K380 每天只能卖 1 张，期望超额低于最小经济规模，不开仓", "模型 + 容量"),
    ("NBIS,CBRS", "research/cc_overvalued/gate/GATE_TEST.md", "9. 【事实】NBIS、CBRS 无法检验", "§0 第 9 条", "cc_overvalued 估值门控检验",
     "NBIS、CBRS 无期权报价历史，代理门控也构造不了", "无法检验"),
    ("NBIS", "research/STRATEGY_OPTION_SELLING.md", "| NBIS | 237.33 | 11-10（估算）", "§12.2", "09-25 快照",
     "现在不能用 call（条件②⑤）；下一次财报 11-10（估算）", "单日快照"),
    # ---- CBRS
    ("CBRS", "research/STRATEGY_OPTION_SELLING.md", "| CBRS | 0.29% | 否：条件⑤", "§4.2", "策略文档 v5 草案",
     "CBRS 不得用备兑 call 替代；价差为中间价 16.6%；解禁期内须合规核对锁定协议", "策略结论（未签字）"),
    ("CBRS", "research/STRATEGY_OPTION_SELLING.md", "2. 核对股份来源与锁定：CBRS", "§11.6 第 2 条", "策略文档 v5 草案",
     "若持有上市前股份且受锁定协议约束，通常禁止卖出期权，合规确认前不下单", "合规要求（待确认）"),
    ("CBRS", "research/cc_overvalued/FACTS.md", "【推论】若这些股份是 IPO 配售或二级市场买入", "§5.1", "cc_overvalued 事实",
     "股份来源决定锁定期内能否卖 call，须合规按来源确认", "事实 + 推论"),
    ("CBRS", "research/RESEARCH_FINDINGS.md", "| CBRS | 2 | 15.7% | 19.2% |", "§4.5", "Phase A 财报跳空",
     "CBRS 只有 2 次财报，|反应| 中位 15.7%", "价格统计（样本极小）"),
    ("CBRS", "research/cc_overvalued/options/SCREEN.md", "- 〔推论〕CBRS 跳空改用同业池", "§4.4", "cc_overvalued 筛选",
     "CBRS 跳空改用同业池后 0 张通过", "模型"),
    ("CBRS", "research/cc_overvalued/options/SCREEN.md", "- 〔事实〕CBRS 通过过滤的合约都在 11-20 到期，跨越全部解禁", "§4.4", "cc_overvalued 筛选",
     "CBRS 通过过滤的合约都在 11-20 到期，跨越 4 个解禁日", "事实"),
    ("CBRS", "research/STRATEGY_OPTION_SELLING.md", "| CBRS | 206.75 | 11-10（估算", "§12.2", "09-25 快照",
     "现在不能用 call（条件②⑤）；下一次财报 11-10（估算）", "单日快照"),
    # ---- HBM
    ("HBM", "research/STRATEGY_OPTION_SELLING.md", "| HBM | 0.19% | 否：条件⑤；期权流动性差", "§4.2", "策略文档 v5 草案",
     "HBM 不得用备兑 call 替代（期权流动性差）", "策略结论（未签字）"),
    ("HBM", "research/STRATEGY_OPTION_SELLING.md", "资格：NVDA、GOOGL、MU、INTC、LITE 可做回测与前推", "§7.2", "策略文档 v5 草案",
     "模式 2 候选池：HBM 不做", "策略结论（未签字）"),
    ("HBM", "research/RESEARCH_FINDINGS.md", "HBM 不做期权覆盖（流动性差、与 AI 因子低相关）", "§1.3", "研究范围",
     "HBM 不做期权覆盖（流动性差、与 AI 因子低相关）", "研究设计"),
    ("HBM", "research/RESEARCH_FINDINGS.md", "LITE/CRWV/NBIS/CBRS 作前瞻性估算不做回测；HBM 不做", "§6", "研究范围",
     "Phase B 标的不含 HBM", "研究设计"),
    ("HBM", "research/BRIEFING.md", "- **证据只覆盖五只**", "五", "汇报讲稿",
     "证据只覆盖五只；三只新股与 HBM 没有真实期权历史", "汇报结论"),
    ("HBM", "research/STRATEGY_OPTION_SELLING.md", "| HBM | 56.3%（低质量）", "§12.1", "09-25 快照",
     "HBM IV30 56.3%（yfinance，低质量），IV/RV63 0.96，无历史百分位", "单日快照（低质量）"),
    ("HBM", "research/STRATEGY_OPTION_SELLING.md", "| HBM | 26.63 | 10-29（估算）", "§12.2", "09-25 快照",
     "现在不能用 call（条件②⑤）；下一次财报 10-29（估算）", "单日快照"),
    # ---- MRVL（只作 B-2 同业）
    ("MRVL", "research/phaseB2/C_peers_data.md", "1. **可检验同业 = 11 只**。不可检验：MRVL", "§1", "B-2 同业外推",
     "MRVL 列入 B-2 预注册同业，但 DoltHub IV 历史仅 2026-07-01 起 60 个观测，按预注册记为无数据、不替换", "无数据"),
    ("MRVL", "research/RESEARCH_FINDINGS.md", "| C4 | 同业至少一半超额 > 0 且中位 > 0 |", "§10.1", "B-2 同业外推",
     "C4：11 只可检验同业（MRVL 无数据）只有 1/11 为正", "预注册检验"),
    ("MRVL", "research/phaseB2/PREREGISTRATION.md", "预注册同业（大市值半导体，期权流动）：AMD、QCOM、TXN、AVGO、MRVL", "§ 同业", "B-2 预注册（只读）",
     "MRVL 在预注册同业名单内", "预注册检验"),
]

NO_PRIOR_NAMES = {"BE": ["Bloom Energy"], "TEM": ["Tempus"], "AXTI": ["AXT Inc", "AXT,"],
                  "FORM": ["FormFactor"], "WDC": ["Western Digital"], "ENTG": ["Entegris"], "MXL": ["MaxLinear"]}


def research_files() -> list[Path]:
    """"已有研究"= research/ 下的 .md/.csv，去掉 cc14 自己的输出：research/cc14/ 整个目录，以及放在 research/ 顶层、
    由 src/cc14/doc/build_doc.py 生成的 STRATEGY_CC14.md（文件名含 cc14）。否则本研究的文档会被当成"已有研究"命中。"""
    fs = []
    for p in (ROOT / "research").rglob("*"):
        if p.is_file() and p.suffix in (".md", ".csv") and "cc14" not in p.parts and "cc14" not in p.name.lower():
            fs.append(p)
    return sorted(fs)


def build_prior() -> pd.DataFrame:
    rows = []
    cache: dict[str, list[str]] = {}
    for names, f, anchor, sec, study, concl, level in PRIOR:
        p = ROOT / f
        if f not in cache:
            note_input(p)
            cache[f] = p.read_text(encoding="utf-8").splitlines()
        hits = [i for i, ln in enumerate(cache[f], 1) if anchor in ln]
        if not hits:
            raise ValueError(f"{f} 中找不到锚点 {anchor[:60]!r}")
        ln = register_line(p, hits[0], anchor)
        q = re.sub(r"\s+", " ", cache[f][ln - 1]).strip()
        q = q if len(q) <= 320 else q[:320] + " …"
        if names == "PORTFOLIO":
            targets = [(t, "组合层（本名在已研究十只之内）" if t in STUDIED10 else "组合层类推（本名不在已研究十只之内）") for t in T14]
        else:
            targets = [(t, "本名") for t in names.split(",")]
        for t, scope in targets:
            rows.append(dict(ticker=t, scope=scope, study=study, conclusion=concl, evidence_level=level,
                             source_file=f, line=ln, section=sec, locator=f"{f}:{ln}", quote=q))
    # 无已有研究的名字：全文检索证据
    files = research_files()
    blob = {p: p.read_text(encoding="utf-8", errors="ignore") for p in files}
    for t in NEW8:
        n_tk = sum(len(re.findall(rf"(?<![A-Za-z0-9_]){t}(?![A-Za-z0-9_])", s)) for s in blob.values())
        n_nm = sum(sum(s.count(nm) for nm in NO_PRIOR_NAMES.get(t, [])) for s in blob.values())
        if t == "MRVL":
            continue
        why = (f"research/ 下 {len(files)} 个 .md/.csv（不含 cc14）中公司名命中 {n_nm} 次；代码 {t} 按词命中 {n_tk} 次"
               + ("（BE 的命中是'盈亏平衡 break-even'缩写，不是 Bloom Energy）" if t == "BE" else "")
               + ("（FORM 的命中不是 FormFactor，而是英文单词/表单名）" if t == "FORM" and n_tk else ""))
        rows.append(dict(ticker=t, scope="本名", study="no prior research", conclusion="已有研究未涉及该名字（不在原十只持仓，也不在 B-2 同业）",
                         evidence_level="无", source_file="research/（全文检索）", line=None, section="",
                         locator="research/**/*.md, *.csv（不含 research/cc14）", quote=why))
    df = pd.DataFrame(rows)
    df["line"] = df["line"].astype("Int64")
    return df


# ======================================================================== 4. 非财报跳空风险
def ev(ticker, category, event, status, key_date, sid, q, note="", extra=()):
    """一行事件：主引语 (sid, q) 为 text 段；extra 为另外几段 (sid, 引语, kind)，各自登记出处。"""
    return dict(ticker=ticker, category=category, event=event, status=status, key_date=key_date,
                **cite((sid, q, "text"), *extra), note=note)


COVER = {  # 最新定期报告封面的流通股数（用于卖空量占比；原文锚点）
    "BE": ("BE_10Q", "The number of shares of the registrant’s com", "shar es"),
    "TEM": ("TEM_10Q", "As of July 24, 2026, there were", "outstanding."),
    "AXTI": ("AXTI_10Q", "As of August 3, 2026, 65,573,212 shares", "outstanding."),
    "FORM": ("FORM_10Q", "As of July 29, 2026, 78,120,725 shares", "outstanding."),
    "WDC": ("WDC_10K", "There were 360,540,944 shares of common stock", "August 7, 2026."),
    "ENTG": ("ENTG_10Q", "As of July 31, 2026, there were 152.8 million shares", "outstanding."),
    "MRVL": ("MRVL_10Q", "The number of shares of common stock of the registrant outstanding as of August 21, 2026", "876.9 million."),
    "MXL": ("MXL_10Q", "As of July 16, 2026, the registrant had 90,693,191 shares", "outstanding."),
    "MU": ("MU_10Q", "The number of outstanding shares of the registrant’s common stock as of June 17, 2026", "1,129,393,151 ."),
    "INTC": ("INTC_424B5", "Number of Shares of Our Common Stock to be Outstanding Immediately After This Offering", "exercised in full)."),
    "LITE": ("LITE_10K", "As of August 14, 2026, the Registrant had 89.7 million shares", "outstanding."),
    "CBRS": ("CBRS_10Q", "As of August 5, 2026, the registrant had outstanding 112,247,109 shares of Class A", "shares of Class A common stock,"),
}


def cover_shares(t: str) -> tuple[float | None, str, str]:
    """返回 (股数, 引语, 口径)。只取可交易类别（CBRS、TEM 为 A 类）。"""
    if t not in COVER:
        return None, "", ""
    sid, a, b = COVER[t]
    q = quote(sid, a, end=b, maxlen=400)
    qq = q.replace(" ", "")
    if t == "INTC":
        m = re.search(r"or([\d,]+)sharesiftheunderwriters", qq)
        return float(m.group(1).replace(",", "")), q, "424B5 所列增发后股数（超额配售已全部行使）"
    if t in ("ENTG", "MRVL", "LITE"):
        m = re.search(r"([\d.]+)million", qq)
        return float(m.group(1)) * 1e6, q, "封面"
    if t == "TEM":
        m = re.search(r"were([\d,]+)sharesofClassA", qq)
        return float(m.group(1).replace(",", "")), q, "封面 A 类"
    if t == "CBRS":
        return 112_247_109.0, q, "封面 A 类（B、N 类不在 Nasdaq 交易）"
    m = re.findall(r"(\d{1,3}(?:,\d{3}){2,})", qq)
    return float(m[-1].replace(",", "")), q, "封面"


def intc_lockup() -> dict:
    """INTC 424B5 公司锁定期：取规则两端 (1) 招股补充书日期 + 90 天、(2) 公布该季度财报之日 中较早者为 key_date。
    (1) 的起算日与 (2) 的季度都从 424B5 原文解析；(2) 的日期取 data/cc14/earnings_dates.csv 中季末之后的第一次公布。"""
    rule_q = quote("INTC_424B5", "for a period ending on the earlier of (1) 90 days after the date of this prospectus supplement",
                   end="September 26, 2026", maxlen=300)
    date_q = quote("INTC_424B5", "The date of this prospectus supplement is", 1)
    ps = pd.Timestamp(datetime.strptime(re.search(r"is (\w+ \d{1,2}, \d{4})", date_q).group(1), "%B %d, %Y"))
    qend = pd.Timestamp(datetime.strptime(re.search(r"quarter ending (\w+ \d{1,2}, \d{4})", rule_q).group(1), "%B %d, %Y"))
    d90 = ps + pd.Timedelta(days=90)
    e = C.load_earnings()
    note_input(C.CC / "earnings_dates.csv")
    nxt = e[(e.ticker == "INTC") & (e.date > qend)].sort_values("date")
    if nxt.empty:
        return dict(rule_q=rule_q, date_q=date_q, qend=str(qend.date()), binding=str(d90.date()),
                    note=f"(1) {ps.date()} + 90 天 = {d90.date()}；(2) 该季财报日期 earnings_dates.csv 无记录，暂以 (1) 为准")
    r = nxt.iloc[0]
    ed = pd.Timestamp(r.date)
    tag = "已确认" if bool(r.confirmed) else f"未确认；来源：{r.source}"
    binding = min(d90, ed)
    which = "(2) 财报公布日" if ed < d90 else "(1) 90 天"
    note = (f"(1) 招股补充书日期 {ps.date()} + 90 天 = {d90.date()}；(2) {qend.date()} 季度财报公布日 {ed.date()} {r.timing}（{tag}，"
            f"data/cc14/earnings_dates.csv）；较早者为 {which}，key_date = {binding.date()}。"
            + (f"若实际公布日晚于 {d90.date()}，则以 {d90.date()} 为准。" if ed < d90 else "")
            + "公司锁定到期后可再融资（推论）")
    return dict(rule_q=rule_q, date_q=date_q, qend=str(qend.date()), binding=str(binding.date()), note=note)


def spx_row(t: str) -> dict:
    """S&P 美国指数资格（非美国注册/总部）：外国所在地引 SEC submissions；S&P 方法论若未取回，出处只登记失败的取回（URL、状态、时间取自清单）。"""
    sub = json.loads(src(f"{t}_submissions")["path"].read_text())
    if sub.get("stateOfIncorporationDescription"):
        seg = {"name": sub["name"], "stateOfIncorporationDescription": sub["stateOfIncorporationDescription"]}
        where = f"注册地 {sub['stateOfIncorporationDescription']}"
    else:
        b = sub["addresses"]["business"]
        seg = {"city": b["city"], "country": b["country"], "isForeignLocation": b["isForeignLocation"]}
        where = f"SEC 登记的营业地址在 {b['country']}（submissions 未填注册地）"
    m = src("spx_methodology")
    segs = [(f"{t}_submissions", json.dumps(seg, ensure_ascii=False), "json")]
    if m["exists"]:
        return dict(ticker=t, category="index", event=f"S&P 美国指数资格：{where}；方法论已存档，资格未由本任务判定",
                    status="not_verified", key_date="", **cite(*segs), note="")
    f = m["failure"]
    miss = f"S&P DJI 方法论未取回（{failure_text(f)}）" if f else f"S&P DJI 方法论{NO_ATTEMPT}"
    ev_miss = (f"资格规则原文（{f['url']}）未取回（{'HTTP ' + str(f['http_status']) if f.get('http_status') else '请求异常'}），未核实" if f
               else f"资格规则原文{NO_ATTEMPT}，未核实")
    return dict(ticker=t, category="index", event=f"S&P 美国指数资格：{where}；{ev_miss}",
                status="not_verified", key_date="", **cite(*segs),
                note=(f"{miss}；方法论 URL {m['url']}，未存档，失败记录见 data/cc14/raw/web/_manifest.json 的 failed_fetches" if f
                      else f"{miss}；方法论 URL {m['url']}"))


def build_events(h13: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    R = []
    # ---- AXTI
    R.append(ev("AXTI", "export_control", "中国对磷化铟（InP）等衬底实施出口许可；Tongmei 三类产品出口均须商务部许可，InP 许可是公司所称最大挑战",
                "ongoing", "", "AXTI_10Q", quote("AXTI_10Q", "On February 4, 2025, China added indium phosphide substrates", 3),
                "许可批复或收紧都可能造成跳空；时点不可预知"))
    R.append(ev("AXTI", "corporate_action", "Tongmei 撤回上交所科创板 IPO，改为申请港交所上市；撤回触发 Tongmei 投资人按原价回售权（约 4,900 万美元）",
                "pending", "2026-07-08", "AXTI_10Q",
                quotes("AXTI_10Q", ("On July 8, 2026, the STAR Market accepted Tongmei's withdrawal", 2),
                       ("The aggregate redemption amount is approximately $ 49 million", 1)),
                "港股上市进度与回售结果未定"))
    R.append(ev("AXTI", "financing_dilution", "2026-04 公司增发 8,560,311 股（每股 64.25 美元），另有 30 天超额配售权",
                "completed", "2026-04-22", "AXTI_8K_offering",
                quote("AXTI_8K_offering", "The Underwriting Agreement provides for the offer and sale by the Company", 1), "已完成，列作背景"))
    # ---- MXL
    R.append(ev("MXL", "litigation", "Silicon Motion 在新加坡国际仲裁中心就终止合并索赔（终止费及额外损害赔偿），仲裁保密",
                "pending", "", "MXL_10Q",
                quote("MXL_10Q", "Silicon Motion seeks payment of the termination fee", 2), "裁决时点与金额未披露；裁决公布可能造成跳空"))
    R.append(ev("MXL", "litigation", "Silicon Motion 股东集团诉讼：一审驳回（with prejudice），原告已上诉至第九巡回法院",
                "pending", "", "MXL_10Q",
                quote("MXL_10Q", "On August 8, 2025, the plaintiffs filed a Notice of Appeal", 3), ""))
    # ---- INTC
    R.append(ev("INTC", "government_stake", "美国政府（商务部）协议：托管股份按 Secure Enclave 拨款分批释放；另有 2.41 亿股、每股 20 美元的认股权证（代工业务持股低于 51% 时可行使）",
                "ongoing", "2025-08-22", "INTC_10Q",
                quotes("INTC_10Q", ("Per the terms of our previously-disclosed U.S. Government Agreement", 1),
                       ("Of the 143 million Escrowed Shares not yet released as of June 27, 2026", 1),
                       ("We also issued warrants to the DOC to purchase up to 241 million shares", 1)),
                "政府持股变动、代工业务分拆或出售相关消息都可能造成跳空"))
    R.append(ev("INTC", "financing_dilution", "2026-08 增发 210,526,315 股（每股 95 美元），超额配售 31,578,947 股已全部行使",
                "completed", "2026-08-11", "INTC_8K_offering",
                quotes("INTC_8K_offering", ("On August 10, 2026, Intel Corporation", 1), ("On August 11, 2026, the Underwriters exercised the option in full.", 1)), ""))
    lk_i = intc_lockup()
    R.append(ev("INTC", "lockup", f"增发的公司锁定期：90 天或 {lk_i['qend']} 季度财报公布，取较早者；董事与高管锁定 30 天",
                "ongoing", lk_i["binding"], "INTC_424B5", lk_i["rule_q"], lk_i["note"],
                extra=[("INTC_424B5", lk_i["date_q"], "text")]))
    # ---- MU
    R.append(ev("MU", "export_control", "中国网信办（CAC）2023 年认定关键信息基础设施运营者不得采购美光产品；进一步行动可能影响收入",
                "ongoing", "2023-05", "MU_10Q", quote("MU_10Q", "Following the May 2023 decision of its cybersecurity review", 2), ""))
    # ---- MRVL
    R.append(ev("MRVL", "financing_dilution", "向 Google 发行认股权证：最多 58,970,907 股、行权价 206.58 美元；大部分按 Google 采购额分批归属（至 FY2033）",
                "ongoing", "2026-08-18", "MRVL_8K_google",
                quotes("MRVL_8K_google", ("In connection with this collaboration, on August 18, 2026", 1),
                       ("The remaining Warrant Shares vest based on discretionary purchases", 1)), ""))
    R.append(ev("MRVL", "export_control", "对华出口管制与关税曾经并可能继续限制对中国客户销售（风险因素）",
                "ongoing", "", "MRVL_10Q",
                quote("MRVL_10Q", "Regulatory activity, such as tariffs, export controls, economic sanctions, and related laws", 1), "一般性风险"))
    # ---- TEM
    subs = json.loads(src("TEM_submissions")["path"].read_text())["filings"]["recent"]
    s4 = [(subs["filingDate"][i], subs["form"][i], subs["accessionNumber"][i]) for i in range(len(subs["form"])) if subs["form"][i] in ("S-4", "S-4/A")]
    tem_s4 = [("TEM_submissions", json.dumps({"form": f, "filingDate": d, "accessionNumber": a}, ensure_ascii=False), "json") for d, f, a in s4]
    R.append(ev("TEM", "m&a", "Tempus 收购 Personalis（换股，可选现金至多 50%，每股现金 16.25 美元）；S-4 已于 2026-08-31 提交，待 Personalis 股东批准与交割",
                "pending", "", "TEM_8K_merger",
                quote("TEM_8K_merger", "On July 20, 2026, Tempus AI, Inc., a Nevada corporation", end="(the “ Surviving Company ”).", maxlen=900),
                "Tempus 为收购方；交割、审批消息可能影响股价" + ("" if s4 else "；SEC 申报记录未见 S-4"), extra=tem_s4))
    R.append(ev("TEM", "financing_dilution", "2026-05 发行 4.6 亿美元 0% 可转债（2032 到期）；2026-09-30 之后的季度起满足股价条件即可转换",
                "ongoing", "2026-09-30", "TEM_8K_converts",
                quotes("TEM_8K_converts", ("On May 12, 2026, Tempus AI, Inc.", 1), ("The Notes are convertible at the option of the holders", 1)), ""))
    # ---- WDC
    R.append(ev("WDC", "corporate_action", "赎回全部 2028 年可转债，赎回日 2026-11-16（之前持有人可转股）",
                "pending", "2026-11-16", "WDC_8K_redeem",
                quote("WDC_8K_redeem", "On September 14, 2026, the Company issued a notice", 1), "转股交付与对冲平仓可能带来交易量"))
    R.append(ev("WDC", "corporate_action", "已不再持有 Sandisk 股份（分拆后保留部分已全部处置）",
                "completed", "2026-07-03", "WDC_10K", quote("WDC_10K", "As of July 3, 2026, we no longer held shares of Sandisk common stock.", 1), "无剩余处置压力"))
    # ---- BE
    R.append(ev("BE", "financing_dilution", "Oracle 认股权证（3,531,073 股、行权价 113.28 美元）已于 2026-05-01 无现金行使",
                "completed", "2026-05-01", "BE_10Q",
                quote("BE_10Q", "On May 1, 2026 (the “Exercise Date”), Oracle completed a cashless exercise of the Warrant", 1), "不再构成待决稀释"))
    # ---- NBIS
    R.append(ev("NBIS", "financing_dilution", "2026-08 发行 50 亿美元可转债（2030、2034 两期），同时以约 1,580 万股 A 类股换回部分旧可转债；换股持有人可能卖股或调整对冲",
                "completed", "2026-08-24", "NBIS_6K_converts",
                quotes("NBIS_6K_converts", ("Amsterdam, August 19, 2026", 1),
                       ("Holders of the Existing Notes that participated in such exchanges may sell the Class A shares", 1)), ""))
    # ---- LITE
    R.append(ev("LITE", "financing_dilution", "2026-04 以约 570 万股换回 2026、2029 年可转债（交割约 04-13）",
                "completed", "2026-04-13", "LITE_8K_exchange_apr",
                quote("LITE_8K_exchange_apr", "On April 7, 2026, Lumentum Holdings Inc.", 1), ""))
    R.append(ev("LITE", "financing_dilution", "2026-06 以约 500 万股换回 2028 年可转债；该期剩约 1.722 亿美元未转换",
                "completed", "2026-06-04", "LITE_8K_exchange",
                quotes("LITE_8K_exchange", ("On May 29, 2026, Lumentum Holdings Inc.", 1), ("Following the closing of the Exchange Transactions", 1)),
                "剩余可转债转股或再次交换会带来少量增发"))
    R.append(ev("LITE", "export_control", "关税与关键零部件出口管制可能抬高成本（风险因素）", "ongoing", "", "LITE_10K",
                quote("LITE_10K", "The imposition of tariffs on certain imported goods and materials and export controls on critical components", 1), "一般性风险"))
    # ---- FORM / ENTG
    R.append(ev("FORM", "export_control", "最新 10-Q 只在前瞻陈述中一般性提及出口管制；本任务未找到名字特有的待决事件",
                "ongoing", "", "FORM_10Q", quote("FORM_10Q", "the interpretation and impacts of changes in export controls", end="trade barriers", maxlen=200), "一般性风险"))
    R.append(ev("ENTG", "export_control", "外国政府对原材料的出口管制或许可要求可能扰乱供应链（风险因素）", "ongoing", "", "ENTG_10Q",
                quote("ENTG_10Q", "Foreign governments have also imposed, and may further impose, export controls", 1), "一般性风险"))
    # ---- HBM
    R.append(ev("HBM", "m&a", "完成收购 Arizona Sonoran（2026-06-24），发行 46,794,082 股", "completed", "2026-06-24", "HBM_6K_ascu_mcr",
                quote("HBM_6K_ascu_mcr", "In aggregate, Hudbay issued 46,794,082 Hudbay Shares", 1), ""))
    R.append(ev("HBM", "corporate_action", "Copper World 项目投资决策（sanctioning）预计 2026 年底", "pending", "2026 年底", "HBM_6K_q2_mda",
                quote("HBM_6K_q2_mda", "The Copper World definitive feasibility study", 1), "决策公布可能造成跳空"))
    R.append(ev("HBM", "operations", "秘鲁社会动荡曾导致停产 9 天（2025 年三季度）", "precedent", "2025-Q3", "HBM_6K_q2_mda",
                quote("HBM_6K_q2_mda", "This was primarily due to the temporary suspension of operations in Manitoba", 1), "非 AI 因子风险：铜价、秘鲁与马尼托巴运营"))
    R.append(ev("HBM", "listing", "TSX 与 NYSE 两地上市（代码均为 HBM）；见闸门 G3", "ongoing", "", "HBM_6K_ascu",
                quote("HBM_6K_ascu", "Toronto, Ontario, June 24, 2026 - Hudbay Minerals Inc.", end="(TSX, NYSE: HBM)"), ""))
    # ---- CBRS
    lk = quotes("CBRS_424B4", ("6:00 a.m. Eastern Time on September 30, 2026. An aggregate", 2),
                ("6:00 a.m. Eastern Time on October 14, 2026. An aggregate", 2),
                ("6:00 a.m. Eastern Time on October 28, 2026. An aggregate", 2))
    R.append(ev("CBRS", "lockup", "锁定期内提前解禁：09-30、10-14、10-28 各约 1,940 万股（6:00 a.m. ET）", "pending",
                "2026-09-30;2026-10-14;2026-10-28", "CBRS_424B4", lk, "日期与 data/cc14/event_calendar.csv 一致性见 FACTS.md §4"))
    R.append(ev("CBRS", "lockup", "锁定期结束：招股书日期后 180 天，或 Q3 财报后第 2 个交易日，取较早者", "pending", "2026-11-10",
                "CBRS_424B4", quote("CBRS_424B4", "180 days after the date of this prospectus (the “Lock-up Period”)", 1),
                "11-10 为推算（research/cc_overvalued/facts_cbrs_lockup_check.csv）"))
    R.append(ev("CBRS", "customer_concentration", "收入高度集中：2026 年上半年客户 A 占 49%、客户 B 占 20%", "ongoing", "", "CBRS_10Q",
                quote("CBRS_10Q", "Customers that each accounted for 10% or more of our total revenues were as follows:", end="Customer D (1) * 18 % 10 % 41 %", maxlen=300),
                "大客户合同变动可能造成跳空"))
    R.append(ev("CBRS", "export_control", "产品受美国出口管制，出境须许可或许可例外", "ongoing", "", "CBRS_10Q",
                quote("CBRS_10Q", "Our offerings are subject to U.S. export controls and may be exported outside the United States only with the required export license", 2), ""))

    # ---- 指数成分与 Nasdaq-100 候选资格
    spy, mdy, spsm = (pd.read_excel(src(k)["path"], header=None) for k in ("spy_holdings", "mdy_holdings", "spsm_holdings"))
    qqq = json.loads(src("qqq_holdings")["path"].read_text())
    mem = {}
    for name, d in (("S&P 500", spy), ("S&P MidCap 400", mdy), ("S&P SmallCap 600", spsm)):
        mem[name] = (set(d.iloc[5:, 1].astype(str)), str(d.iloc[2, 1]))
    mem["Nasdaq-100"] = ({h["ticker"] for h in qqq["holdings"]}, f"As of {qqq['effectiveBusinessDate']}")
    xl = {"spy_holdings": spy, "mdy_holdings": mdy, "spsm_holdings": spsm}

    def member_segs(k: str, sid: str, t: str) -> list[tuple]:
        """成分证据：ETF 持仓文件的截止日期行 + 该代码所在行（xlsx 原样行；QQQ 为 JSON 记录）。"""
        if sid == "qqq_holdings":
            h = next(h for h in qqq["holdings"] if h["ticker"] == t)
            keep = {kk: h[kk] for kk in h if not isinstance(h[kk], (list, dict))}
            keep = {kk: keep[kk] for kk in list(keep)[:6]}
            return [(sid, json.dumps({"effectiveBusinessDate": qqq["effectiveBusinessDate"]}, ensure_ascii=False), "json"),
                    (sid, json.dumps(keep, ensure_ascii=False), "json")]
        d = xl[sid]
        rows = [" | ".join(str(v) for v in r if pd.notna(v)) for r in d.itertuples(index=False)]
        i = int(np.flatnonzero(d.iloc[:, 1].astype(str).values == t)[0])
        return [(sid, rows[2], "xlsx_row"), (sid, rows[i], "xlsx_row")]
    ss = C.sessions()
    ndx_ref = ss[(ss.year == 2026) & (ss.month == 11)].max()
    dec = pd.date_range("2026-12-01", "2026-12-31", freq="W-FRI")
    ndx_eff = ss[ss > dec[2]].min()
    ndx_ann = ss[ss < ndx_eff][-6]
    ndx_dates = f"{ndx_ref.date()};{ndx_ann.date()};{ndx_eff.date()}"
    ndx_q = quote("ndx_methodology", "An Annual Reconstitution & Rebalance is conducted in December", 1)
    seas_q = quote("ndx_methodology", "To be considered for inclusion at the annual December Reconstitution", 1)
    list_q = quote("ndx_methodology", "A company must be primarily listed on a U.S. Nasdaq-affiliated exchange.", 1)
    idx_rows = []
    other = ROOT / "data" / "cc14" / "index_membership.csv"
    other_df = pd.read_csv(note_input(other)) if other.exists() else None
    for t in T14:
        ex = json.loads(src(f"{t}_submissions")["path"].read_text()).get("exchanges", [])
        ins = [k for k, (s, _) in mem.items() if t in s]
        for k, (s, asof) in mem.items():
            idx_rows.append(dict(ticker=t, index=k, member=t in s, as_of=asof, listing=";".join(ex)))
        sid_map = {"S&P 500": "spy_holdings", "S&P MidCap 400": "mdy_holdings", "S&P SmallCap 600": "spsm_holdings", "Nasdaq-100": "qqq_holdings"}
        for k in ins:
            R.append(dict(ticker=t, category="index", event=f"现为 {k} 成分（ETF 官方持仓，{mem[k][1]}）", status="member", key_date="",
                          **cite(*member_segs(k, sid_map[k], t)),
                          note="成分股的风险是被剔除或权重变化，本任务不预测"))
        if "Nasdaq" in ex and t not in mem["Nasdaq-100"][0]:
            R.append(dict(ticker=t, category="index", event="Nasdaq 上市、非 Nasdaq-100 成分：12 月年度重构按全市值排名选入（参考日 11 月最后一个交易日），是否入选未计算",
                          status="candidate_by_rule", key_date=ndx_dates,
                          **cite(("ndx_methodology", " … ".join([list_q, ndx_q, seas_q]), "text")),
                          note=("CBRS 2026-05-14 上市，满足'8 月最后一个交易日前上市'的季节性要求（推论）" if t == "CBRS" else "")
                          + "；市值排名与入选概率未计算，不作数量调整"))
        if t in ("NBIS", "HBM"):
            R.append(spx_row(t))
    idx = pd.DataFrame(idx_rows)
    idx.attrs["ndx_dates"] = ndx_dates
    if other_df is not None:
        o = other_df[other_df["index"].isin(mem.keys())].copy()
        o["member_other"] = o["member"].astype(str).str.lower().eq("true")
        m = idx.merge(o[["ticker", "index", "member_other"]], on=["ticker", "index"], how="left")
        idx["agree_with_data_cc14_index_membership"] = (m["member"] == m["member_other"]).where(m["member_other"].notna(), None)

    # ---- 卖空量（FINRA，结算日 2026-09-15）
    fs = src(FINRA_SI["id"])
    si_raw = json.loads(fs["path"].read_text())
    si = pd.DataFrame(si_raw)
    for t in T14:
        r = si[si.symbolCode == t]
        if r.empty:
            R.append(dict(ticker=t, category="short_interest", event="FINRA 无该代码数据", status="not_applicable", key_date=FINRA_SETTLE,
                          **cite_none(FINRA_SI["id"]), note=""))
            continue
        r = r.iloc[0]
        raw = next(x for x in si_raw if x["symbolCode"] == t)
        sh, cq, basis = cover_shares(t)
        pct = (f"；约占流通股 {float(r.currentShortPositionQuantity) / sh * 100:.1f}%（分母：{basis}）" if sh
               else "；外国私人发行人（无季度 10-Q 封面），本任务未取流通股数，不算占比")
        R.append(dict(ticker=t, category="short_interest",
                      event=(f"卖空 {int(r.currentShortPositionQuantity):,} 股（上期 {int(r.previousShortPositionQuantity):,}，变动 {r.changePercent:+.2f}%），"
                             f"日均成交 {int(r.averageDailyVolumeQuantity):,} 股，回补天数 {r.daysToCoverQuantity:.2f}{pct}"),
                      status="snapshot", key_date=FINRA_SETTLE,
                      **cite((FINRA_SI["id"], json.dumps({k: raw[k] for k in ["symbolCode", "settlementDate", "currentShortPositionQuantity",
                                                                              "previousShortPositionQuantity", "changePercent",
                                                                              "averageDailyVolumeQuantity", "daysToCoverQuantity"]}, ensure_ascii=False), "json"),
                             *([(COVER[t][0], cq, "text")] if cq else [])),
                      note="卖空量高本身不是方向信号；空头回补可放大上涨跳空（推论）" + ("；流通股引语见第 2 段" if cq else "")))
    df = pd.DataFrame(R)
    cols = ["ticker", "category", "event", "status", "key_date", "quote", "quote_kind", "source_url", "source_doc", "archived_file", "archived_sha256", "date_checked", "note"]
    return df[cols].sort_values(["ticker", "category"], key=lambda s: s.map({t: i for i, t in enumerate(T14)}) if s.name == "ticker" else s, kind="stable").reset_index(drop=True), idx


# ======================================================================== 5. IB 执行事实
def listing_exchanges() -> dict[str, list[str]]:
    """各名字的美国上市交易所：SEC submissions JSON 的 exchanges 字段。"""
    return {t: list(json.loads(src(f"{t}_submissions")["path"].read_text()).get("exchanges", [])) for t in T14}


# 用来判定"本任务是否查找过"某类原文的登记表 URL 模式（source_state 用；测试独立复核）
MOBILE_GUIDE_URL = r"ibkrguides\.com/(ibkr)?mobile|ibkr-?mobile"
NYSE_AUCTION_URL = r"nyse\.com/.*(auction|rule)"
IB_HOURS_URL = r"(interactivebrokers|ibkrguides)\.com/.*(hour|holiday)"


def build_ib() -> pd.DataFrame:
    def row(item, platform, finding, status, segs, implication):
        """segs = [(sid, 引语), …]：每段各自登记出处（见 cite）。"""
        return dict(item=item, platform=platform, finding=finding, status=status,
                    **cite(*[(sid, q, "text") for sid, q in segs]), implication=implication)
    ada = quote("ib_ordertypes_adaptive", "Adaptive Algo Products:", end="Routing: IB Algo", maxlen=200)
    loo = quote("ib_ordertypes_loo", "Limit on Open Products:", end="Routing: Directed, Lite", maxlen=200)
    loo_n = quote("ib_ordertypes_loo", "Nasdaq LOO (and MOO) orders generally must be submitted prior to 09:28 ET.", 4, maxlen=900)
    lmt = quote("ib_ordertypes_limit", "Order Type Limit Products:", end="Routing: Smart, Directed, Lite", maxlen=220)
    gtd = quote("ib_ordertypes_limit", "Good Til Date/Time (GTD) Products:", end="Routing: Smart, Directed", maxlen=220)
    loc = quote("ib_ordertypes_limit", "Limit on Close Products:", end="may not be canceled or modified after 15:50 EST.", maxlen=600)
    dsk_algo = quote("ib_desktop_algos", "You are here: Algorithmic Trading Available in", 1)
    dsk_ada = quote("ib_desktop_algos", "Adaptive Algo - This algo can be used with a limit or market order", 1)
    dsk_tif = quote("ib_desktop_ticket", "Time in Force The time period during which your order will remain active.", end="GTD (order remains working until the date/time specified in the End Time field below.)", maxlen=500)
    dsk_sel = quote("ib_desktop_ticket", "Select Algorithm Choose an IB Algo:", end="VWAP", maxlen=250)
    cp_tk = quote("ib_cp_order_ticket", "Choose the order type.", end="Modify time-in-force if needed.", maxlen=200)
    fyi = quote("ib_cp_fyi", "You cannot configure FYI notifications in Portal.", 2)
    alert = quote("ib_cp_alerts", "Alert Notifications let you select your default alerting methods.", 2)
    camp = quote("ib_campus_exercise", "When an option is exercised, the option holders trading or brokerage firm notifies their clearing firm", 2)
    prot = quote("ib_delivery_exercise", "Expiration Exercise and Activity Notice", 3)
    cboe_h = quote("cboe_options_hours", "Thanksgiving Early Close November 27", end="Christmas Early Close December 24 09:30:00 - 13:00:00", maxlen=400)
    nyse_h = quote("nyse_hours", "Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options) on Friday, November 27, 2026", 1)
    nyse_h2 = quote("nyse_hours", "Each market will close early at 1:00 p.m. (1:15 p.m. for eligible options) on Thursday, December 24, 2026", 1)
    lst = listing_exchanges()
    nas = [t for t in T14 if lst[t] == ["Nasdaq"]]
    nys = [t for t in T14 if lst[t] == ["NYSE"]]
    odd = [t for t in T14 if t not in nas + nys]
    if odd:
        raise ValueError(f"上市地不是单一 Nasdaq 或 NYSE，须人工处理：{odd}")
    R = [
        row("Adaptive 算法（期权）", "Client Portal",
            "两处 IB 页面矛盾：订单类型页的 Adaptive 平台列表只有 TWS、IBKR Desktop、IBKR Mobile，不含 Client Portal；"
            "IB 指南'Algorithmic Trading'页（ibkrguides.com/ibkrdesktop 目录下）页首写'Available in : Client Portal'，并列出 Adaptive Algo",
            "矛盾（须在账户里实测）",
            [("ib_ordertypes_adaptive", ada), ("ib_desktop_algos", dsk_algo), ("ib_desktop_algos", dsk_ada)],
            "若执行账户的 Client Portal 下单票可选 Adaptive：按 §11.7 把限价设为 p_floor 由 Adaptive 寻价；否则按 §11.7 手动改价"
            "（10:00 挂 mid，每 30 分钟降一档）；上线前在账户里实测并截图留痕"),
        row("Adaptive 算法（期权）", "IBKR Desktop", "订单类型页列 IBKR Desktop；Desktop 用户指南的完整下单票'IB Algorithmic Trading'可选 Adaptive", "支持（两处 IB 页面一致）",
            [("ib_ordertypes_adaptive", ada), ("ib_desktop_ticket", dsk_sel)], "有 IBKR Desktop 时可按 §11.7 把限价设为 p_floor 由 Adaptive 寻价"),
        row("Adaptive 算法（期权）", "IBKR Mobile", f"订单类型页列 IBKR Mobile；{source_state('IBKR Mobile 用户指南原文', MOBILE_GUIDE_URL)}",
            "支持（仅订单类型页一处，未与手机端指南对照）", [("ib_ordertypes_adaptive", ada)],
            "手机端可作备用，但无法同时盯多个行权价"),
        row("DAY 限价单（股票）", "全部四端", "限价单列出 TWS、IBKR Desktop、IBKR Mobile、Client Portal；Desktop 的 TIF 明列 DAY；Client Portal 下单票写'Modify time-in-force if needed'（未逐项列 TIF）",
            "支持（Client Portal 的 DAY 选项未见逐项原文）",
            [("ib_ordertypes_limit", lmt), ("ib_cp_order_ticket", cp_tk), ("ib_desktop_ticket", dsk_tif)],
            "§11.5、§11.7 的 DAY 限价买回单可在网页端下"),
        row("开盘限价单 LOO（股票）", "Client Portal", "LOO 平台列表：TWS、Client Portal", "支持", [("ib_ordertypes_loo", loo)],
            "§11.5 被行权后 R1-open 开盘限价买回可在网页端下"),
        row("开盘限价单 LOO（股票）", "IBKR Desktop / IBKR Mobile", "LOO 平台列表不含 Desktop、Mobile；但 Desktop 下单票的 TIF 含 OPG（开盘市价或限价）", "矛盾或不支持（须实测）",
            [("ib_ordertypes_loo", loo), ("ib_desktop_ticket", dsk_tif)], "R1-open 买回默认用 Client Portal 下"),
        row("开盘限价单 LOO（股票）", f"Nasdaq 上市：{'、'.join(nas)}",
            "IB 订单类型页的 LOO 说明只写 Nasdaq：LOO 一般须在 09:28 ET 前提交；09:25 公布失衡信息后不得撤改"
            f"（上市地取自 SEC submissions JSON 的 exchanges 字段，data/cc14/raw/web/sec/<代码>_submissions.json）", "规则（IB 页面，仅 Nasdaq）",
            [("ib_ordertypes_loo", loo_n)],
            "这些名字的 R1-open 买回须在 09:25 ET（新加坡时间夏令时 21:25、冬令时 22:25）前挂好；09:25 后不能撤改"),
        row("开盘限价单 LOO（股票）", f"NYSE 上市：{'、'.join(nys)}",
            "IB 订单类型页的 LOO 说明只写 Nasdaq 的提交与撤改截止时间，没有写 NYSE 开盘集合竞价的截止时间；" + source_state("NYSE 开盘竞价规则原文", NYSE_AUCTION_URL),
            "未核实（IB 页面未写 NYSE）", [("ib_ordertypes_loo", loo_n)],
            "上面 Nasdaq 的 09:28 / 09:25 截止不能直接套用到这些名字；上线前向 IB 确认 NYSE 开盘单的截止与撤改时点，"
            "未确认前按不晚于 09:25 ET 挂好、挂后不撤改执行（推论，偏保守）"),
        row("GTD 时效（股票/期权）", "TWS / IBKR Desktop", "GTD 只列 TWS、IBKR Desktop；不含 Client Portal、Mobile", "仅 TWS/Desktop", [("ib_ordertypes_limit", gtd)],
            "只有网页端时不能挂 GTD；STRATEGY_OPTION_SELLING 的 GTD 减仓单须用 Desktop 或改为每日 DAY 单"),
        row("收盘限价单 LOC（股票）", "全部四端", "LOC 列出四端；Nasdaq（Island）须在 15:58 前送达，15:50 后不得撤改", "支持", [("ib_ordertypes_limit", loc)], "供 STRATEGY_OPTION_SELLING 的 LOC 腿参考"),
        row("被指派通知", "全部", "IB 页面未写明指派的通知渠道与时点；学堂课程只描述 OCC → 清算会员 → 券商的通知链", "未核实（须向 IB 确认）", [("ib_campus_exercise", camp)],
            "§11.5：到期后下一交易日开盘前须主动查看持仓与活动报表，不能依赖推送"),
        row("被指派通知", "Client Portal", "FYI 通知不能在 Client Portal 配置，须登录 TWS；Client Portal 只能设默认提醒邮箱", "部分（无 TWS 时 FYI 不可配置）",
            [("ib_cp_fyi", fyi), ("ib_cp_alerts", alert)], "用户没有 TWS：FYI 类提醒（含除息提前行权提示）无法设置"),
        row("到期保护性处置", "全部", "IB 在到期前模拟交割，保证金不足的账户可能被强平到期头寸或标的", "事实", [("ib_delivery_exercise", prot)],
            "备兑 call 股票足额时一般不触发；股票被出借或另挂卖单时有风险（STRATEGY 附录 F.2 库存公式）"),
        row("半日交易期权时段", "交易所（未查 IB 页面）",
            "Cboe：11-27、12-24 常规时段 09:30–13:00 ET；NYSE：股票 13:00 收盘，合格期权 13:15；" + source_state("IB 交易时段或假日页面", IB_HOURS_URL),
            "事实（交易所页面）",
            [("cboe_options_hours", cboe_h), ("nyse_hours", nyse_h), ("nyse_hours", nyse_h2)],
            "§11.7 的 10:00–15:45 窗口在半日交易日改为 10:00–12:45（个股期权按 13:00 收盘计，13:15 只适用'合格期权'）"),
    ]
    cols = ["item", "platform", "finding", "status", "quote", "quote_kind", "source_url", "source_doc", "archived_file",
            "archived_sha256", "date_checked", "implication"]
    return pd.DataFrame(R)[cols]


# ======================================================================== 6. FACTS.md

# ---------------------------------------------------------------- 报告文字由数据生成（不写死状态、名字、日期、数字）
GATE_STATUS_ORDER = ["fail", "pending", "pass", "not_applicable"]
EVENT_NOT_JUMP = {"index", "short_interest", "listing"}   # 指数、卖空量单列；上市线见闸门 G3
CAT_ZH = {"export_control": "出口管制", "government_stake": "政府持股", "customer_concentration": "客户集中",
          "financing_dilution": "融资/稀释", "corporate_action": "公司行动", "m&a": "并购", "litigation": "诉讼",
          "lockup": "锁定/解禁", "operations": "运营"}
# §3 每名要点从 prior_evidence.csv 的本名结论里按前缀选取（选哪几条是编辑判断；文字与数字都来自该 CSV）
PRIOR_KEY_ROWS = {
    "INTC": ["B-2 0/4", "INTC 一律用股票订单", "09-25 报价、默认口径（σ_P）下 INTC 0 张通过", "历史数据不支持"],
    "MU": ["MU 不通过", "MU 合格区优势全部来自 2025–26", "有条件减仓时 LOC 相对 call"],
    "LITE": ["LITE 不通过", "LITE 不得用备兑 call 替代", "09-25 报价、默认口径下 LITE 0 张通过"],
    "NBIS": ["单一路径", "NBIS 不得用备兑 call 替代", "09-25 报价、默认口径下 NBIS 0 张通过", "唯一在 IVd 下通过的 NBIS"],
    "CBRS": ["CBRS 不得用备兑 call 替代", "若持有上市前股份", "CBRS 跳空改用同业池后 0 张通过"],
    "HBM": ["HBM 不做期权覆盖", "HBM 不得用备兑 call 替代", "HBM IV30"],
    "MRVL": ["MRVL 列入 B-2 预注册同业"],
}
# §0 第 3 条与 §3 的组合层转引：(文件, 该行原文锚点)
PRIOR_HEADLINE = (("research/STRATEGY_OPTION_SELLING.md", "**默认不卖 call。减仓用股票订单"),
                  ("research/STRATEGY_OPTION_SELLING.md", "| ③ 不是 INTC | INTC 一律用股票订单。"),
                  ("research/STRATEGY_OPTION_SELLING.md", "- ② 跨财报时五只等权 call − 限价单为"),
                  ("research/phaseB2/PHASE_B2_SUMMARY.md", "**INTC 未通过 B-2：预注册 C1–C4 四条全部不满足。"),
                  ("research/cc_overvalued/options/SCREEN.md", "1. 〔推论〕按统一定义的基准判定，四只都没有"))


def strip_file_refs(t: str) -> str:
    """证据文字去掉括注里的文件出处（报告要点只留结论，出处在 CSV）。"""
    return re.sub(r"（data/[^）]*）", "", str(t)).strip()


def gate_label(g: pd.DataFrame, gate: str) -> str:
    return re.sub(r"（[^（）]*）$", "", str(g[g.gate == gate].gate_desc.iloc[0]).strip())


def gate_groups(g: pd.DataFrame, gate: str) -> list[tuple[str, list[str]]]:
    sub = g[g.gate == gate]
    return [(st, [t for t in T14 if t in set(sub[sub.status == st].ticker)]) for st in GATE_STATUS_ORDER if (sub.status == st).any()]


def gate_status_text(g: pd.DataFrame, gate: str, only: tuple[str, ...] = tuple(GATE_STATUS_ORDER)) -> str:
    """例：'fail 1 只（MXL），pending 13 只（除 MXL）'。多数派写'除 …'，全部写'全部'，少数派逐个列名。"""
    n = int((g.gate == gate).sum())
    out = []
    for st, ts in gate_groups(g, gate):
        if st not in only:
            continue
        if len(ts) == n:
            d = "全部"
        elif len(ts) * 2 > n:
            d = "除 " + "、".join(t for t in T14 if t in set(g[g.gate == gate].ticker) and t not in ts)
        else:
            d = "、".join(ts)
        out.append(f"{st} {len(ts)} 只（{d}）")
    return "，".join(out)


def prior_headline(pe: pd.DataFrame) -> list[pd.Series]:
    rows = []
    for f, a in PRIOR_HEADLINE:
        hit = pe[(pe.source_file == f) & (pe.quote.str.contains(re.escape(a[:20])))]
        if hit.empty:
            raise ValueError(f"prior_evidence 中找不到 {f} 的锚点 {a[:40]!r}")
        rows.append(hit.iloc[0])
    return rows


def prior_key(pe: pd.DataFrame, t: str) -> str:
    own = pe[(pe.ticker == t) & (pe.scope == "本名")]
    if (own.study == "no prior research").all():
        return "no prior research；组合层结论只能类推"
    sels = PRIOR_KEY_ROWS.get(t)
    if not sels:
        return "；".join(dict.fromkeys(own.conclusion))
    out = []
    for sel in sels:
        hit = own[own.conclusion.str.startswith(sel)]
        if hit.empty:
            raise ValueError(f"prior_evidence 中 {t} 没有以 {sel!r} 开头的本名结论")
        out.append(hit.conclusion.iloc[0])
    return "；".join(dict.fromkeys(out))


def _dates(k) -> list[pd.Timestamp]:
    return [d for d in (pd.to_datetime(x, errors="coerce") for x in str(k or "").split(LIST_SEP)) if not pd.isna(d)]


def event_groups(er: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """非财报跳空风险按 event_risks.csv 的 status 与 key_date 归类（不含指数、卖空量、上市线）：
    pending = 待决；upcoming = 进行中且关键日期在 as-of 之后；background = 其余进行中（无 as-of 之后的关键日期）。"""
    e = er[~er.category.isin(EVENT_NOT_JUMP)]
    fut = e.key_date.map(lambda k: any(d > C.ASOF for d in _dates(k)))
    return {"pending": e[e.status == "pending"], "upcoming": e[(e.status == "ongoing") & fut],
            "background": e[(e.status == "ongoing") & ~fut]}


def event_short(ev_text: str) -> str:
    return re.split(r"[（；]", str(ev_text))[0].strip()


def event_item(r) -> str:
    k = str(r.key_date or "").strip()
    return f"{event_short(r.event)}（关键日期 {'、'.join(k.split(LIST_SEP))}）" if k else f"{event_short(r.event)}（无确定日期）"


def events_by_ticker(df: pd.DataFrame, fmt) -> str:
    return "；".join(f"{t}：" + " 与 ".join(fmt(r) for _, r in df[df.ticker == t].iterrows()) for t in T14 if (df.ticker == t).any())

def md_table(df: pd.DataFrame, cols: list[str], heads: list[str]) -> str:
    out = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            v = "" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v)
            cells.append(v.replace("|", "／").replace("\n", " "))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def screen_gates_note(g: pd.DataFrame, k: int) -> str:
    """第 6 节末条：本表（长表）与规格 §9.0 宽表的分工；若筛选输出已存在，据实核对其布局（只读，不改）。"""
    base = (f"{k}. 闸门表布局：本任务的 `research/cc14/facts/gates.csv` 是长表（每只 × 每条闸门一行，共 {len(g)} 行）；"
            "规格 §9.0 的宽表（名字、G1–G5、证据、确认人、日期）归筛选阶段由本表透视生成，写在 `research/cc14/screen/gates.csv`。")
    if not SCREEN_GATES.exists():
        return base + "构建时该文件尚不存在。"
    sg = pd.read_csv(note_input(SCREEN_GATES))
    wide = {"G1", "G2", "G3", "G4", "G5"} <= set(sg.columns)
    return base + (f"构建时核对：该文件为宽表（{len(sg)} 行）。" if wide else
                   f"构建时核对：该文件目前仍是长表（{len(sg)} 行，有 gate 列、无 G1–G5 列），宽表尚未由筛选阶段生成（归筛选阶段处理）。")


def write_md(g, tk, pe, er, idx, ib, h13) -> str:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    L = []
    L.append("# cc14 执行事实与下单前闸门（十四只）")
    L.append("")
    L.append(f"生成：`src/cc14/facts/build_facts.py`（{now}）。外部原文由 `src/cc14/facts/fetch_sources.py` 取回，存档在 `data/cc14/raw/web/`，清单 `data/cc14/raw/web/_manifest.json`。")
    spec_ver = re.search(r"v\d+\.\d+", SPEC.read_text(encoding="utf-8").splitlines()[0]).group(0)
    L.append(f"对应规格：`research/cc14/MODEL_SPEC.md` {spec_ver} §9.0（闸门）、§11.7（下单规程）、§16 第 2 条（已有结论并列）与第 4.5–4.7 条（跨财报、事件日历、历史证据）。")
    L.append("本文件只整理事实与已有证据，不判断该不该卖，不做任何数量调整。")
    L.append("")
    L.append("标注：【事实】来自存档原文或数据文件；【转引】原样摘自已有研究；【推论】由事实推出，须人复核。出处写 `文件:行号`（CSV 行号含表头）或 URL + 存档路径。")
    L.append("")
    # ---------------- 0 要点
    blk = g[g.blocks_execution].groupby("ticker")["gate"].apply(lambda s: "、".join(s))
    L.append("## 0. 要点")
    L.append("")
    blocked = [t for t in T14 if t in set(blk.index)]
    fails = g[g.status == "fail"]
    concl = ("结论一律写\"不可执行（闸门未过）\"" if len(blocked) == len(T14)
             else f"{'、'.join(blocked)} 的结论写\"不可执行（闸门未过）\"")
    L.append(f"1. 【事实】闸门（`gates.csv` 按 gate × status 计数）：{len(blocked)}/{len(T14)} 只至少有一条闸门卡住执行。"
             + "；".join(f"{gt}（{gate_label(g, gt)}）：{gate_status_text(g, gt)}" for gt in sorted(g.gate.unique())) + "。"
             + ("fail 的依据：" + "；".join(f"{r.ticker} {r.gate}——{strip_file_refs(r.evidence)}" for _, r in fails.iterrows()) + "。" if len(fails) else "")
             + f"按 §9.0，{concl}，模型数字照常输出。")
    pen = tk[tk.in_penny_program]
    tv = tick_values(tk)
    brk_txt = fmt_money(tv["breakpoint"])
    lo_p, hi_p = tv[True] if True in tv else (None, None)
    lo_n, hi_n = tv[False] if False in tv else (None, None)
    L.append(f"2. 【事实】最小变动价位：Cboe {penny_report_date()} 的 Penny Tick Type 清单里，{len(pen)} 只属于 Penny Interval Program（{'、'.join(pen.ticker)}）"
             + (f"，{brk_txt} 美元以下 {lo_p:.2f}、以上 {hi_p:.2f}" if len(pen) else "")
             + f"；其余 {len(tk) - len(pen)} 只（{'、'.join(tk[~tk.in_penny_program].ticker)}）"
             + (f"为 {lo_n:.2f} / {hi_n:.2f}（分界同为 {brk_txt} 美元）" if len(tk) > len(pen) else "")
             + f"。{C.ASOF.strftime('%m-%d')} 链报价逐只核对：{int((tk.chain_check == '一致').sum())}/{len(tk)} 一致。")
    heads = prior_headline(pe)
    own_new = pe[pe.ticker.isin(NEW8) & (pe.scope == "本名")]
    seen = [t for t in NEW8 if (own_new[own_new.ticker == t].study != "no prior research").any()]
    unseen = [t for t in NEW8 if t not in seen]
    L.append("3. 【转引】已有研究（出处见 §3）：" + "；".join(r.conclusion for r in heads) + "。"
             + f"不在已研究十只之内的 {len(NEW8)} 只中，"
             + ("、".join(f"{t}（{own_new[own_new.ticker == t].conclusion.iloc[0]}）" for t in seen) + " 在已有研究里出现过，" if seen else "")
             + f"其余 {len(unseen)} 只（{'、'.join(unseen)}）no prior research。")
    eg = event_groups(er)
    bg = eg["background"]
    L.append(f"4. 【事实】非财报跳空风险（`event_risks.csv`，不含指数、卖空量与上市线；按 status 与 key_date 归类）："
             f"待决（status = pending）{len(eg['pending'])} 条——{events_by_ticker(eg['pending'], event_item)}。"
             f"进行中且关键日期在 {C.ASOF.date()} 之后 {len(eg['upcoming'])} 条——{events_by_ticker(eg['upcoming'], event_item)}。"
             f"另有进行中、无 {C.ASOF.date()} 之后关键日期的 {len(bg)} 条（"
             + "；".join(f"{t}（{'、'.join(dict.fromkeys(CAT_ZH.get(c, c) for c in bg[bg.ticker == t].category))}）" for t in T14 if (bg.ticker == t).any())
             + "），时点不可预知，见 §4 表。")
    att = ib[~ib.status.str.match(r"^(支持|事实)")]
    L.append(f"5. 【事实】IB 执行（`ib_execution.csv` {len(ib)} 条）：状态不是\"支持\"或\"事实\"的 {len(att)} 条——"
             + "；".join(f"{r['item']}／{r.platform}：{r.status}" for _, r in att.iterrows())
             + f"。其余 {len(ib) - len(att)} 条为支持或事实。发现原文与对规程的含义见 §5。")
    L.append("")
    # ---------------- 1 闸门
    L.append("## 1. 闸门 G1–G5（§9.0）")
    L.append("")
    L.append(f"明细在 `gates.csv`，是长表：每只 × 每条闸门一行（{g.ticker.nunique()} 只 × {g.gate.nunique()} 条 = {len(g)} 行），列为 {'、'.join(g.columns)}。"
             "状态：pass 已过；fail 未过；pending 待确认；not_applicable 该闸门不适用于该名字。"
             "规格 §9.0 的宽表布局（每只一行：名字、G1–G5、证据、确认人、日期）由筛选阶段从本长表透视生成，写在 `research/cc14/screen/gates.csv`；本任务不生成宽表。下表是本长表按状态的透视。")
    L.append("")
    w = g.pivot(index="ticker", columns="gate", values="status").reindex(T14)
    w["13F 股数"] = [f"{int(h13.loc[t, 'shares_13f']):,}" for t in w.index]
    w["20% 覆盖张数（13F）"] = [f"{int(h13.loc[t, 'shares_13f']) * 20 // 100 // 100:,}" for t in w.index]
    w["卡住执行的闸门"] = [blk.get(t, "") for t in w.index]
    w = w.reset_index()
    L.append(md_table(w, ["ticker", "13F 股数", "20% 覆盖张数（13F）", "G1", "G2", "G3", "G4", "G5", "卡住执行的闸门"],
                      ["名字", "13F 股数", "20% 覆盖张数（13F）", "G1", "G2", "G3", "G4", "G5", "卡住执行的闸门"]))
    L.append("")
    # 适用于全部名字的闸门（没有 not_applicable 行）单独汇总；其余闸门逐行列出未过的名字
    univ = [gt for gt in sorted(g.gate.unique()) if not (g[g.gate == gt].status == "not_applicable").any()]
    for _, r in g[~g.gate.isin(univ) & ~g.status.isin(["pass", "not_applicable"])].iterrows():
        L.append(f"- 【事实】{r.ticker} {r.gate}（{r.status}）：{r.evidence}。确认人：{r.confirm_by}。{r.note}")
    for gt in [x for x in univ if x != "G1"]:
        sub = g[g.gate == gt]
        if sub[["evidence", "confirm_by", "note"]].nunique().max() != 1:
            raise ValueError(f"{gt} 各名字的证据不一致，须逐只列出")
        r = sub.iloc[0]
        L.append(f"- {gt}：{gate_status_text(g, gt)}。【事实】{r.evidence}。确认人：{r.confirm_by}。{r.note}。")
    strat = ROOT / "research" / "STRATEGY_OPTION_SELLING.md"
    l_cb = line_of(strat, '- **Cboe**：网站数据条款为"个人非商业使用')
    l_dh = line_of(strat, "许可有效性无法核实")
    l_yf = line_of(strat, "- **yfinance**：Yahoo 条款限个人使用")
    L.append(f"- 【事实】数据源法务确认（不是闸门，对应 MODEL_SPEC §11.8）：Cboe 网站条款为个人非商业使用（`research/STRATEGY_OPTION_SELLING.md:{l_cb}`）、"
             f"DoltHub 许可有效性无法核实（`:{l_dh}`）、yfinance 限个人使用（`:{l_yf}`），均待法务确认。"
             "确认前按 §11.8 一律用入场时的阈值表管理持仓，不做每日重算，也不设每日自动抓取；它不阻止按阈值表与 IB 实时报价下单。")
    g1 = g[g.gate == "G1"].set_index("ticker")
    has13 = [t for t in T14 if int(h13.loc[t, "shares_13f"]) > 0]
    g1p = [t for t in T14 if g1.loc[t, "status"] == "pending"]
    g1f = [t for t in T14 if g1.loc[t, "status"] == "fail"]
    s = (f"有 13F 持仓的 {len(has13)} 只全部为 pending" if g1p == has13 else
         f"pending {len(g1p)} 只（{'、'.join(g1p)}）；有 13F 持仓的 {len(has13)} 只（{'、'.join(has13)}）")
    s += "，因为 13F 是管理人层面的季末申报，不是执行账户的实时持仓，而且 13F 主体是否即执行账户仍待用户确认（CLAUDE.md §2 第 1 条）"
    if g1f:
        s += "；" + "；".join(f"{t} 为 fail（{g1.loc[t, 'note'] or strip_file_refs(g1.loc[t, 'evidence'])}）" for t in g1f)
    L.append(f"- 【推论】G1：{s}。")
    L.append("")
    # ---------------- 2 ticks
    L.append("## 2. 最小变动价位（§11.7）")
    L.append("")
    L.append(f"来源：Cboe Options（C1）Penny Tick Type 报告 {SOURCES['cboe_penny_20260928']['url']}（存档 `data/cc14/raw/web/{SOURCES['cboe_penny_20260928']['rel']}`）；规则原文 Cboe C1 Rule 5.4(a)（{SOURCES['cboe_c1_rulebook']['url']}，存档 `data/cc14/raw/web/{SOURCES['cboe_c1_rulebook']['rel']}`）。")
    L.append("")
    tk2 = tk.copy()
    tk2["penny"] = tk2.in_penny_program.map({True: "是", False: "否"})
    tk2["tick_below_3"] = tk2.tick_below_3.map(lambda v: f"{v:.2f}")
    tk2["tick_at_or_above_3"] = tk2.tick_at_or_above_3.map(lambda v: f"{v:.2f}")
    tk2["稳定"] = [("是" if a and b else "否") for a, b in zip(tk2.same_on_2026_09_25, tk2.same_on_2026_09_01)]
    for c in ["chain_frac_below3_not_nickel", "chain_frac_above3_not_dime"]:
        tk2[c] = tk2[c].map(lambda v: "" if pd.isna(v) else f"{v:.0%}")
    same_dates = "、".join(pd.Timestamp(re.search(r"_(\d{8})\.csv$", SOURCES[k]["rel"]).group(1)).strftime("%m-%d")
                           for k in ("cboe_penny_20260901", "cboe_penny_20260925"))
    b_, tl_p, th_p = brk_txt, *tv.get(True, (np.nan, np.nan))
    tl_n, th_n = tv.get(False, (np.nan, np.nan))
    L.append(md_table(tk2, ["ticker", "penny", "cboe_tick_type", "tick_below_3", "tick_at_or_above_3", "稳定", "chain_quotes_below3", "chain_frac_below3_not_nickel", "chain_frac_above3_not_dime", "chain_check"],
                      ["名字", "Penny 类", "Cboe 标注", f"< {b_} 美元", f"≥ {b_} 美元", f"{same_dates} 同", f"链上 <{b_} 报价数",
                       f"其中非 {tl_n:.2f} 倍数", f"≥{b_} 报价非 {th_n:.2f} 倍数", "链核对"]))
    L.append("")
    L.append(f"- 【事实】核对方法：每类报价都应是本类 tick 的整数倍，即 penny 类 {b_} 美元以下全部是 {tl_p:.2f} 的倍数、以上全部是 {th_p:.2f} 的倍数，"
             f"非 penny 类 {b_} 美元以下全部是 {tl_n:.2f} 的倍数、以上全部是 {th_n:.2f} 的倍数；此外 penny 类 {b_} 美元以下还应出现不是 {tl_n:.2f}"
             f"（非 penny 类同段 tick）整数倍的报价，以区别于非 penny 类（tick 与分界价由 Rule 5.4(a) 引语解析，见 `tick_classes.csv` 的 rule_source 列）。链文件见 `tick_classes.csv` 的 chain_file 列"
             + "".join(f"（{r.ticker} 链来自 `{Path(r.chain_file).parent}/`）" for _, r in tk[tk.chain_file.str.startswith("data/forward")].iterrows()) + "。")
    px = C.load_prices("close_raw", T14)
    px = px[px.index <= C.ASOF].iloc[-1]
    non = tk[~tk.in_penny_program].ticker.tolist()
    r5 = rule_54d()
    L.append(f"- 【事实】{C.ASOF.strftime('%m-%d')} 未复权收盘（`data/cc14/prices_daily.csv`）：" + "、".join(f"{t} {px[t]:.2f}" for t in non) + "。")
    L.append(penny_path_sentence(r5, non, px))
    adj = [x for v in tk.adjusted_roots_in_list.fillna("") for x in str(v).split(";") if x]
    L.append(f"- 【事实】清单里另有带数字前缀的代码（本研究名字对应的有 {'、'.join(adj)}），标注为\"Pennies all\"。前缀的含义本任务未核实；本研究所用合约为标准代码，其报价口径已由链数据核对（上表）。")
    L.append("")
    # ---------------- 3 prior
    L.append("## 3. 已有研究结论（§16 第 2 条要求并列；逐条出处见 `prior_evidence.csv`）")
    L.append("")
    cnt = pe.groupby("ticker").size().reindex(T14).fillna(0).astype(int)
    own = pe[pe.scope == "本名"].groupby("ticker").size().reindex(T14).fillna(0).astype(int)
    L.append("| 名字 | 条目（含组合层） | 本名条目 | 要点 |")
    L.append("|---|---|---|---|")
    for t in T14:
        L.append(f"| {t} | {cnt[t]} | {own[t]} | {prior_key(pe, t).replace('|', '／')} |")
    L.append("")
    L.append("要点列摘自 `prior_evidence.csv` 该名字的本名结论（按前缀选取，见 `build_facts.py` 的 PRIOR_KEY_ROWS）。")
    L.append("")
    for r in heads:
        L.append(f"- 【转引】{r.conclusion}（`{r.locator}`）")
    xr = next(r for r in heads if "跨财报" in r.conclusion)
    xn = re.search(r"（([A-Z][A-Z ]+)）", xr.conclusion).group(1).split()
    L.append(f"- 【推论】跨财报（§16 第 4.5 条）：已有研究只在 {'、'.join(xn)} 上检验过跨财报（`{xr.locator}`）；"
             f"本研究的 {len(T14)} 只中，{'、'.join(t for t in T14 if t not in xn)} 没有对应证据，只能类推。")
    L.append("")
    # ---------------- 4 events
    L.append("## 4. 非财报跳空风险（§16 第 4.6 条；明细 `event_risks.csv`）")
    L.append("")
    L.append("每行附公开来源 URL、存档路径、sha256 与核对日期。一行摘自几份原文时，quote 按 \" ‖ \" 分段，quote_kind、source_url、source_doc、archived_file、archived_sha256、date_checked 按 \";\" 与各段一一对齐（`ib_execution.csv` 同此约定）；每段在构建时与测试中都核对为所列存档的原样内容。财报、除息、FOMC、假日、月度到期与指数调整日期见 `data/cc14/event_calendar.csv`（数据代理产出），本表不重复。")
    L.append("")
    er2 = er[er.category != "short_interest"].copy()
    er2["来源"] = [ "；".join(dict.fromkeys(f"{d}（{f.replace('data/cc14/raw/web/', '')}）" for d, f in zip(str(ds).split(LIST_SEP), str(fs).split(LIST_SEP))))
                   for ds, fs in zip(er2.source_doc.fillna(""), er2.archived_file.fillna(""))]
    L.append(md_table(er2, ["ticker", "category", "event", "status", "key_date", "来源"], ["名字", "类别", "事件", "状态", "关键日期", "来源（存档于 data/cc14/raw/web/）"]))
    L.append("")
    L.append(f"卖空量（FINRA 合并卖空量，结算日 {FINRA_SETTLE}）：")
    L.append("")
    si = er[er.category == "short_interest"]
    L.append(md_table(si, ["ticker", "event"], ["名字", "卖空量"]))
    L.append("")
    if "agree_with_data_cc14_index_membership" in idx:
        a = idx["agree_with_data_cc14_index_membership"].dropna()
        L.append(f"- 【事实】指数成分：本任务按 ETF 官方持仓（SPY、MDY、SPSM、QQQ）独立判定，与 `data/cc14/index_membership.csv` 逐格核对 {int(a.sum())}/{len(a)} 一致。")
    L.append("- 【事实】Nasdaq-100 年度重构的参考日是 11 月最后一个交易日，生效日是 12 月第三个周五之后首个交易日开盘，公告在生效日前第六个交易日盘后（Nasdaq-100 方法论，存档 `data/cc14/raw/web/index/Methodology_NDX.pdf`）。非成分的 Nasdaq 上市名字（" + "、".join(t for t in T14 if ((er.ticker == t) & (er.status == "candidate_by_rule")).any()) + "）都在规则上可被考虑，本任务没有计算市值排名。")
    m = src("spx_methodology")
    if not m["exists"]:
        f = m["failure"]
        L.append((f"- 【事实】S&P DJI 方法论未取回（{failure_text(f)}；清单 `data/cc14/raw/web/_manifest.json` 的 failed_fetches）；" if f
                  else f"- 【事实】S&P DJI 方法论{NO_ATTEMPT}；")
                 + f"S&P 指数的调整日期与 {'、'.join(t for t in T14 if ((er.ticker == t) & (er.category == 'index') & (er.status == 'not_verified')).any())} 的资格未由本任务核实。")
    ecp = ROOT / "data" / "cc14" / "event_calendar.csv"
    if ecp.exists():
        ec = pd.read_csv(note_input(ecp))
        cal = sorted(ec[(ec.ticker == "CBRS") & (ec.type == "lockup_release")].date.astype(str))
        mine = sorted(d for k in er[(er.ticker == "CBRS") & (er.category == "lockup")].key_date for d in str(k).split(";"))
        L.append(f"- 【事实】CBRS 解禁日期：本表 {'、'.join(mine)}；`data/cc14/event_calendar.csv` 的 lockup_release 行 {'、'.join(cal)}；" + ("一致。" if mine == cal else "不一致，须核对。"))
    nd = idx.attrs.get("ndx_dates", "").split(";")
    if len(nd) == 3:
        L.append(f"- 【计算】按 `data/cc14/trading_calendar.csv` 推得 2026 年 Nasdaq-100 年度重构：参考日 {nd[0]}，公告 {nd[1]} 盘后，生效 {nd[2]} 开盘。")
    L.append("")
    # ---------------- 5 IB
    L.append("## 5. IB 执行事实（§11.7；明细 `ib_execution.csv`）")
    L.append("")
    L.append(md_table(ib, ["item", "platform", "finding", "status", "implication"], ["项目", "平台", "发现", "状态", "对规程的含义"]))
    L.append("")
    L.append("- 【推论】用户没有 TWS。若只用 Client Portal：先在执行账户里实测下单票能否选 Adaptive——能，则按 §11.7 把限价设为 p_floor 由 Adaptive 寻价；不能，则按 §11.7 手动改价（10:00 挂 mid，每 30 分钟降一档）。R1-open 的开盘限价买回可以在 Client Portal 下；GTD 不能下。若加装 IBKR Desktop：有 Adaptive 与 GTD，LOO 是否可用两处 IB 页面说法不一，须在账户里实测。")
    L.append("- 【推论】指派通知渠道未核实。执行人须在到期后下一交易日开盘前主动查看 IB 持仓与活动报表（STRATEGY_OPTION_SELLING 附录 F 的核对流程），并向 IB 确认是否有邮件或推送。")
    L.append("")
    # ---------------- 6 待确认
    L.append("## 6. 未核实与待确认")
    L.append("")
    k = 0
    for gt in sorted(g.gate.unique()):
        ss = g[(g.gate == gt) & ~g.status.isin(["pass", "not_applicable"])]
        if ss.empty:
            continue
        k += 1
        who = "；".join(dict.fromkeys(ss.confirm_by))
        L.append(f"{k}. {gt}（{gate_label(g, gt)}）：{gate_status_text(g, gt, ('fail', 'pending'))}；确认人 {who}。"
                     + ("数据源（Cboe、DoltHub、yfinance、FINRA、ETF 持仓等）条款待法务确认，只决定能否做 §11.8 的每日重算与每日自动抓取，不是本闸门的条件。" if gt == "G5" else ""))
    k += 1
    L.append(f"{k}. IB：" + "；".join(f"{r['item']}／{r.platform}：{r.status}" for _, r in att.iterrows()) + "。")
    fl = A.failures(MAN)
    k += 1
    if fl:
        L.append(f"{k}. 未取回的外部原文 {len({x['rel'] for x in fl})} 份、失败取回 {len(fl)} 次（全部登记在 `data/cc14/raw/web/_manifest.json` 的 failed_fetches，均未绕过）：" +
                 "；".join(f"{DOC.get(x['source_id'], x['source_id'] or x['rel'])}：{failure_text(x)}" for x in fl) + "。")
    else:
        L.append(f"{k}. 清单 failed_fetches 中没有仍未取回的原文。")
    L.append(screen_gates_note(g, k + 1))
    L.append("")
    L.append("## 7. 复算")
    L.append("")
    L.append("```")
    L.append('PY="/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore"')
    L.append("$PY src/cc14/facts/fetch_sources.py            # 外部原文；已存档的不重取（--offline 只核对）")
    L.append("$PY src/cc14/facts/build_facts.py              # 本文件与五张 CSV、run_manifest.json")
    L.append("$PY -m unittest discover -s src/cc14/facts/tests -v")
    L.append("```")
    L.append("")
    L.append("SEC 请求的 User-Agent 含联系邮箱，邮箱只由 `src/cc_overvalued/options/sec_client.py` 从 `config/sec_contact.local` 读取，不写入任何输出；清单里记为 redacted。")
    L.append("")
    return "\n".join(L)


def note_common_inputs() -> None:
    """common.py 读取的价格、日历、代码元数据：先记 sha256，再触发 common 的缓存读取，读后复核未变（数据代理可能正在改写）。"""
    files = [C.CC / "prices_daily.csv", C.CC / "trading_calendar.csv", C.CC / "ticker_meta.csv"]
    before = {f: A.sha256_file(f) for f in files}
    C._prices_long(), C.load_meta(), C.sessions(), C.early_closes()
    for f in files:
        if A.sha256_file(f) != before[f]:
            raise RuntimeError(f"{rel(f)} 在读取期间被改写，请重跑")
        note_input(f)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    note_common_inputs()
    note_input(A.MANIFEST)
    h13 = read_13f()
    g = build_gates(h13)
    tk = build_ticks()
    pe = build_prior()
    er, idx = build_events(h13)
    ib = build_ib()
    g.to_csv(OUT / "gates.csv", index=False)
    tk.to_csv(OUT / "tick_classes.csv", index=False)
    pe.to_csv(OUT / "prior_evidence.csv", index=False)
    er.to_csv(OUT / "event_risks.csv", index=False)
    ib.to_csv(OUT / "ib_execution.csv", index=False)
    (OUT / "FACTS.md").write_text(write_md(g, tk, pe, er, idx, ib, h13), encoding="utf-8")
    outs = {f: A.sha256_file(OUT / f) for f in ["gates.csv", "tick_classes.csv", "prior_evidence.csv", "event_risks.csv", "ib_execution.csv", "FACTS.md"]}
    man = {"script": "src/cc14/facts/build_facts.py", "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "parameters": {"asof": str(C.ASOF.date()), "run_date": RUN_DATE, "tickers": T14, "finra_settlement": FINRA_SETTLE,
                          "penny_report": Path(SOURCES["cboe_penny_20260928"]["rel"]).name},
           "inputs_sha256": dict(sorted(INPUTS.items())), "outputs_sha256": outs,
           "line_citations": sorted(LINE_CITES, key=lambda d: (d["file"], d["line"], d["anchor"])),
           "counts": {"gates": len(g), "tick_classes": len(tk), "prior_evidence": len(pe), "event_risks": len(er), "ib_execution": len(ib)}}
    (OUT / "run_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(man["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
