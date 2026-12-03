"""cc14-sell 复核 · 倍数与聚焦同业（ENTG、FORM，2026-10-02 收盘）。

回答三个问题（研究用途，不下单）：
  1. 现在的 EV/Sales、EV/EBITDA、P/E（TTM 与 NTM）、P/FCF、PEG 是多少；
  2. 这些倍数在本股过去 5 年、10 年时点一致的历史里处于什么位置（分位、中位数、2021 年周期高点）；
  3. 与真正相似的公司比（FORM：探针卡与测试、过程控制；ENTG：半导体材料、流体与过程子系统、前道设备），
     溢价或折价多少，按增长调整后又如何；今天的倍数是不是“周期高位盈利上的高倍数”或“周期低位盈利上的高倍数”。

口径
  - 时点一致：历史每周（W-FRI，最后一个交易日收盘）只用申报日 ≤ 取样日的 SEC 数据（与 src/cc14/sell/valuation.py 的 V1 同法，
    复用其 shares_asof 与 fundamentals.ttm_asof / debt_asof / instant_asof）。股数按申报日之后、取样日之前的拆股换算。
  - EV = 市值 + 债务 − 现金 − 短期投资 + 少数股东权益（不含经营租赁；长期投资不扣）。
  - EBITDA（GAAP）= TTM 营业利润 + TTM 折旧摊销。折旧摊销取“DepreciationDepletionAndAmortization 类标签”与
    “Depreciation + AmortizationOfIntangibleAssets”两者的较大者（ENTG 自 2024 年起用前一标签只报折旧，漏掉约每年 1.8 亿美元
    的无形资产摊销；两者相等的公司不受影响）。另列 yfinance 的 Normalized EBITDA（剔除一次性项目）作对照。
  - P/E（TTM，GAAP）= 市值 ÷ TTM 净利润；P/E（TTM，调整后）= 股价 ÷ 最近四季调整后 EPS（yfinance earnings_dates 的
    Reported EPS，按公布时间点一致）；P/E（NTM）= 股价 ÷ NTM 一致预期 EPS（yfinance，调整后口径，NTM 混合同 fundamentals.ntm_blend）。
  - P/FCF = 市值 ÷ TTM（经营现金流 − 资本开支）。
  - PEG = NTM P/E ÷（两年 EPS 复合增速 × 100），增速 =（下一财年一致预期 EPS ÷ 上一完整财年实际调整后 EPS）^(1/2) − 1。
  - NTM 倍数没有免费的时点一致历史（历史一致预期需付费数据），历史部分只给 TTM 倍数；另给“事后实现的前瞻 P/E”
    （股价 ÷ 其后四季实际公布的调整后 EPS，含后见之明，只作 NTM P/E 的参照，不作时点一致的判定）。

输入（只读）
  data/cc14/valuation/fundamentals_long.csv          ENTG、FORM、AMAT、LRCX、KLAC 的 SEC 长表（fundamentals.py 产出）
  data/cc14/valuation/snapshot.csv                   ENTG、FORM 的 10-02 快照（对账）
  research/cc14/sell/valuation/lenses.csv            V1 的数字（对账）
  data/cc14/refresh/<ASOF>/prices_daily.csv      close_raw（与 yfinance 价格对账）
  data/cc14/valuation/raw/yf/20261003T121652Z/       10-03 抓取的一致预期（与本次抓取对账）
  data/cc14/valuation/recheck/raw/multiples/         本脚本抓取的存档：sec/（新增同业的 companyfacts、submissions、
                                                     必要时的 XBRL 实例）与 yf/<UTC>/（全部 16 只的日线、财报日与调整后 EPS、
                                                     一致预期、报表、info）

产出（research/cc14/sell/recheck/multiples/）
  peers.csv                 同业名单、所属组、选入理由、数据来源与是否进入历史
  current_multiples.csv     16 只 10-02 的全部输入与倍数
  peer_compare.csv          ENTG、FORM 对各自聚焦同业中位数的溢价（原始与增长调整）
  history_weekly.csv        有季度 SEC 数据的 13 只的周度时点一致倍数与利润率
  history_stats.csv         ENTG、FORM 各倍数在 5 年、10 年窗口的分位、中位数、20/80 分位、2021 年高点
  relative_history.csv      ENTG、FORM 相对同业中位数的周度比值；relative_stats.csv 其统计
  cycle.csv                 利润率的周期位置与按正常化利润率重算的倍数
  spec_variants.csv         对原规格的变体：V1 改窗口或 P/E 口径、V2 改聚焦同业时的综合结论
  peer_history_position.csv 有历史的同业各自当前倍数在本身历史中的分位
  cycle_quarterly.csv       ENTG、FORM 季度 TTM 利润率与调整后 EPS（最新版本数据）
  checks.csv                对账：snapshot / lenses / yfinance / 价格 / 一致预期两次抓取 / 营业利润推导 / 周期注记
  peer_fundamentals_long.csv  新增同业的 SEC 长表（审计用）
  REPORT.md                 报告（文字由数据生成）
  run_manifest.json         输入、代码、产出的 sha256、参数、时间

用法（项目根目录）
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/multiples.py fetch
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc14/sell/recheck/multiples.py build
  fetch：联网，SEC 与 yfinance 存档（已存在的文件不重取；yfinance 已有完整存档目录时不再抓）。build：离线，只读存档。
  SEC User-Agent 的邮箱只从 config/sec_contact.local 读取（src/cc_overvalued/options/sec_client.py），不写进任何输出。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from cc14.sell import fundamentals as F  # noqa: E402
from cc14.sell import valuation as V  # noqa: E402

ASOF = F.SD.ASOF
ASOF_D, ASOF_S = str(ASOF.date()), F.SD.d()
RAW = ROOT / "data" / "cc14" / "valuation" / "recheck" / "raw" / "multiples"
RAW_SEC = RAW / "sec"
RAW_YF = RAW / "yf"
OUT = ROOT / "research" / "cc14" / "sell" / "recheck" / "multiples"
VAL = ROOT / "data" / "cc14" / "valuation"
PROJECT_YF = F.SD.project_yf_dir()      # 本期 fundamentals.py 的一致预期存档
LENSES = ROOT / "research" / "cc14" / "sell" / "valuation" / "lenses.csv"
REFRESH_PRICES = ROOT / "data" / "cc14" / "refresh" / f"{ASOF_D}" / "prices_daily.csv"

TARGETS = ["ENTG", "FORM"]
GROUPS = {
    "FORM": ["TER", "COHU", "ONTO", "CAMT", "NVMI", "KLAC", "AEHR"],
    "ENTG": ["Q", "MKSI", "UCTT", "ICHR", "PLAB", "AMAT", "LRCX", "KLAC"],
}
PEER_INFO = {
    "TER": ("Teradyne", "FORM", "自动测试设备（ATE）龙头；与 FORM 同在晶圆与封装测试环节，SoC 与存储测试客户重叠，测试支出周期一致"),
    "COHU": ("Cohu", "FORM", "测试分选机、测试座与接触器；与探针卡同属测试接触类，耗材比重高、周期相近"),
    "ONTO": ("Onto Innovation", "FORM", "量测、检测与先进封装光刻；与 FORM 的系统业务（量测、低温探针台）相近，同受先进封装与 HBM 驱动"),
    "CAMT": ("Camtek", "FORM", "检测与量测，先进封装与 HBM 敞口高；20-F 申报人（季度数据取 yfinance）"),
    "NVMI": ("Nova", "FORM", "光学与材料量测，过程控制；20-F 申报人（季度数据取 yfinance）"),
    "KLAC": ("KLA", "FORM,ENTG", "过程控制（检测、量测）龙头，良率与测试支出的代表；也是 ENTG 的前道设备参照"),
    "AEHR": ("Aehr Test Systems", "FORM", "晶圆级与封装级老化测试（burn-in），与 FORM 同为晶圆级测试接触；体量小、盈利波动大"),
    "Q": ("Qnity Electronics", "ENTG", "杜邦电子材料分拆（2025-11 上市）：CMP 抛光垫与抛光液、光刻与封装材料，与 ENTG 的材料业务"
          "（原 CMC Materials 的抛光液）直接竞争；上市不足一年，只作当前比较"),
    "MKSI": ("MKS", "ENTG", "真空、流量与电源子系统 + 电镀化学品（Atotech）；兼有过程子系统与特种化学品，业务结构与 ENTG 最接近之一"),
    "UCTT": ("Ultra Clean", "ENTG", "气体与流体输送子系统、零部件清洗；随设备出货与晶圆厂运行消耗"),
    "ICHR": ("Ichor", "ENTG", "流体输送子系统（气体、化学液）；与 ENTG 的流体处理、过滤同在设备内部流路"),
    "PLAB": ("Photronics", "ENTG", "光掩模；晶圆厂制程耗材，随设计投片与开工量消耗，与 ENTG 的耗材属性相近"),
    "AMAT": ("Applied Materials", "ENTG", "前道设备龙头；ENTG 的另一半收入随设备出货与新建产能"),
    "LRCX": ("Lam Research", "ENTG", "刻蚀与沉积设备；与 ENTG 的先进沉积材料、过滤同受制程层数与新建产能驱动"),
}
PROJECT_LONG = ["ENTG", "FORM", "AMAT", "LRCX", "KLAC"]       # 已在 data/cc14/valuation/fundamentals_long.csv
FOREIGN = {"CAMT": "20-F", "NVMI": "20-F"}
PEERS = sorted({p for g in GROUPS.values() for p in g})
ALL = TARGETS + PEERS
NEW = [t for t in ALL if t not in PROJECT_LONG]
NO_HISTORY = {"Q": "2025-11 分拆上市，不足两年", "CAMT": "20-F 申报人，SEC XBRL 只有全年数，季度 TTM 无法时点一致重建",
              "NVMI": "20-F 申报人，SEC XBRL 只有全年数，季度 TTM 无法时点一致重建"}
HIST_START = {"ONTO": ("2020-11-01", "2019-10-25 Nanometrics 与 Rudolph 合并，满一年后 TTM 才全部为合并后口径")}

P = {
    "hist_years": 10, "short_years": 5, "freq": "W-FRI",
    "stale_q_days": 200, "stale_fy_days": 460,          # 与 valuation.P 的 V1 同值
    "min_points": 104,
    "peak_year": 2021,
    "peer_min_n": 3,                                     # 周度同业中位数至少 3 家有效
    "hist_rule_pct": 80.0,                               # 本报告的“高位”：≥ 10 年 80 分位且 ≥ 5 年 80 分位
    "peer_premium": 0.25,                                # 本报告的“明显溢价”：高于聚焦同业中位数 25% 以上
    "adj_eps_span_max_days": 330,                        # 四季调整后 EPS 的首尾公布日跨度上限（正常约 270 天；缺一季约 365 天）
    "debt_carry_days": 400,                              # 本期无债务标签时，沿用最近一期有标签债务的最长间隔
    "debt_gap_window_days": 800,                         # 按 0 计的期末前后各 800 天内都有正债务标签：视为标签缺口
    "base_peak_lag_days": 100,                           # 上一财年第四季在财年结束后 100 天内公布，此前最高 TTM 调整后 EPS 截至那时
    "yf_history_start": "2015-06-01", "yf_history_end": str((ASOF + pd.Timedelta(days=1)).date()), "yf_earnings_limit": 100,
}
METRICS = ["ev_sales", "ev_ebitda", "pe_gaap", "pe_adj", "p_fcf"]
MLAB = {"ev_sales": "EV/Sales（TTM）", "ev_ebitda": "EV/EBITDA（TTM，GAAP）", "pe_gaap": "P/E（TTM，GAAP）",
        "pe_adj": "P/E（TTM，调整后）", "p_fcf": "P/FCF（TTM）", "pe_fwd_realized": "事后实现的前瞻 P/E（后见之明）",
        "ev_sales_ntm": "EV/Sales（NTM）", "ev_ebitda_norm_yf": "EV/EBITDA（TTM，yfinance Normalized）",
        "pe_ntm": "P/E（NTM，调整后）", "peg": "PEG（NTM P/E ÷ 两年 EPS 增速）",
        "ev_sales_ntm_per_g": "EV/NTM 营收 ÷ NTM 营收增速"}
NLAB = {"pe_gaap_at_median_net_margin": "P/E（GAAP），按 10 年中位净利率", "pe_gaap_at_peak_net_margin": "P/E（GAAP），按 10 年最高净利率",
        "ev_ebitda_at_median_margin": "EV/EBITDA，按 10 年中位 EBITDA 利润率", "ev_ebitda_at_peak_margin": "EV/EBITDA，按 10 年最高 EBITDA 利润率",
        "p_fcf_at_median_margin": "P/FCF，按 10 年中位 FCF 利润率", "pe_adj_at_prior_peak_eps": "调整后 P/E，按此前最高 TTM 调整后 EPS",
        "pe_ntm_vs_fwd_realized": "NTM P/E（对照事后实现的前瞻 P/E）"}
MARGINS = ["gross_margin", "op_margin", "ebitda_margin", "net_margin", "fcf_margin"]
GLAB = {"gross_margin": "毛利率", "op_margin": "营业利润率", "ebitda_margin": "EBITDA 利润率", "net_margin": "净利率",
        "fcf_margin": "FCF 利润率"}

YF_ITEMS = ["info", "revenue_estimate", "earnings_estimate", "growth_estimates", "analyst_price_targets",
            "quarterly_income_stmt", "quarterly_cashflow", "quarterly_balance_sheet", "income_stmt", "cashflow",
            "balance_sheet", "history", "earnings_dates"]
YF_NOTE = ("yfinance 库默认会话（yfinance 1.x 以 curl_cffi 浏览器指纹访问 Yahoo 非官方接口），本脚本未另设 User-Agent；"
           "公开数据，无登录、无付费")


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256(p: Path) -> str:
    return sha256_bytes(Path(p).read_bytes())


def rel(p: Path) -> str:
    return str(Path(p).resolve().relative_to(ROOT))


def patch_paths() -> None:
    """把 fundamentals 的 SEC 与 yfinance 存档目录在本进程内指向本复核的存档（不改原文件）。"""
    F.RAW_SEC = RAW_SEC
    F.SEC_SNAP = RAW_SEC / F.SEC_SNAP_REL if F.SEC_SNAP_REL else RAW_SEC
    F.RAW_YF = RAW_YF


# ================================================================== 抓取
def yf_dir(complete_only: bool = True) -> Path | None:
    if not RAW_YF.exists():
        return None
    for d in sorted([p for p in RAW_YF.iterdir() if p.is_dir()], reverse=True):
        m = d / "_manifest.json"
        if m.exists():
            man = json.loads(m.read_text(encoding="utf-8"))
            if (man.get("asof", str(ASOF.date())) == str(ASOF.date()) and F.SD.stamp_ok(d.name)
                    and (man.get("complete") or not complete_only)):
                return d
    return None


def fetch_yf(tickers=ALL) -> Path:
    """全部 16 只：日线（2015-06 起，含拆股）、财报日与调整后 EPS、一致预期、报表、info。已有完整存档时不再抓。"""
    import yfinance as yf
    done = yf_dir(True)
    if done is not None:
        print(f"[yf] 已有完整存档 {rel(done)}，不再抓")
        return done
    d = yf_dir(False)
    if d is not None:
        man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    else:
        d = RAW_YF / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        d.mkdir(parents=True, exist_ok=False)
        man = {"schema": "cc14-recheck-multiples-yf/1", "source": "Yahoo Finance 非官方接口，经 yfinance 库",
               "yfinance_version": yf.__version__, "http_client_note": YF_NOTE, "started_at_utc": now_utc(),
               "files": {}, "complete": False, "asof": str(ASOF.date())}
    for t in tickers:
        tk = yf.Ticker(t)
        for it in YF_ITEMS:
            key = f"{t}_{it}"
            if F.yf_item_ok(d, man, key):
                continue
            if key in man["files"]:
                man.setdefault("previous_attempts", {}).setdefault(key, []).append(man["files"][key])
            err = ""
            for attempt in range(3):
                try:
                    if it == "info":
                        b, ext = json.dumps(tk.info, default=str, ensure_ascii=False, indent=1).encode(), "json"
                    elif it == "analyst_price_targets":
                        b, ext = json.dumps(tk.analyst_price_targets, default=str, indent=1).encode(), "json"
                    elif it == "history":
                        h = tk.history(start=P["yf_history_start"], end=P["yf_history_end"], auto_adjust=False, actions=True)
                        h.index = pd.to_datetime(h.index).tz_localize(None).normalize()
                        b, ext = h.to_csv(float_format="%.6f").encode(), "csv"
                    elif it == "earnings_dates":
                        e = tk.get_earnings_dates(limit=P["yf_earnings_limit"])
                        e = e.reset_index()
                        e.columns = [str(c) for c in e.columns]
                        b, ext = e.to_csv(index=False).encode(), "csv"
                    else:
                        df = getattr(tk, it)
                        b = (df.to_csv() if isinstance(df, pd.DataFrame) else json.dumps(df, default=str)).encode()
                        ext = "csv"
                    break
                except Exception as ex:  # noqa: BLE001
                    err = f"{type(ex).__name__}: {ex}"
                    time.sleep(2 + 3 * attempt)
            else:
                b, ext = json.dumps({"error": err}).encode(), "err.json"
            fp = d / f"{key}.{ext}"
            if fp.exists():
                fp = d / f"{key}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}.{ext}"
            fp.write_bytes(b)
            man["files"][key] = {"file": fp.name, "fetched_at_utc": now_utc(), "bytes": len(b), "sha256": sha256_bytes(b)}
            (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
            time.sleep(0.3)
        print(f"[yf] {t} 完成")
    man["complete"] = all(F.yf_item_ok(d, man, f"{t}_{it}") for t in tickers for it in YF_ITEMS)
    man["finished_at_utc"] = now_utc()
    (d / "_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def fetch_sec() -> None:
    """新增同业的 companyfacts 与 submissions；再试建一次长表，让 companyfacts 未收录的最新定期报告 XBRL 实例落入存档。"""
    patch_paths()
    RAW_SEC.mkdir(parents=True, exist_ok=True)
    F.fetch_sec(NEW)
    for t in NEW:
        try:
            F.build_long(t)
        except Exception as ex:  # noqa: BLE001
            print(f"[sec] {t} 建表试运行失败：{type(ex).__name__}: {ex}")
    # ONTO 资产负债表日后的 8-K（Rigaku 股权收购、可转债），用来核对股数与现金（报告 §8）
    sub = pd.DataFrame(json.loads((RAW_SEC / F.SEC_SNAP_REL / "ONTO_submissions.json").read_text(encoding="utf-8"))["filings"]["recent"])
    for r in sub[(sub["form"] == "8-K") & (sub["filingDate"] >= "2026-05-15") & (sub["filingDate"] <= str(ASOF.date()))].itertuples():
        F.fetch_sec_doc("ONTO", r.accessionNumber, r.primaryDocument)
    # 清单里不留邮箱（sec_client 只写 UA_REDACTED，这里再核一遍）
    m = F.SEC_SNAP / "_manifest.json"
    if m.exists() and "@" in json.dumps(json.loads(m.read_text(encoding="utf-8")).get("user_agent", "")).replace(
            "<email from config/sec_contact.local, redacted>", ""):
        raise SystemExit("SEC 清单里出现邮箱，停止")



# ================================================================== 读入
def load_yfd() -> Path:
    d = yf_dir(True)
    if d is None:
        raise SystemExit("缺 yfinance 完整存档：先运行 fetch")
    return d


def yf_csv(d: Path, t: str, it: str, **kw) -> pd.DataFrame | None:
    man = json.loads((d / "_manifest.json").read_text(encoding="utf-8"))
    key = f"{t}_{it}"
    if not F.yf_item_ok(d, man, key):
        return None
    return pd.read_csv(d / man["files"][key]["file"], **kw)


def yf_json(d: Path, t: str, it: str) -> dict:
    result = F.yf_load(d, t, it)
    return result if isinstance(result, dict) else {}


_PX: dict = {}


def price_hist(d: Path, t: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """yfinance 日线：Close 为拆股调整价；close_raw = Close × Π（该日之后的拆股比例）为当日实际成交价。返回（日线，拆股表）。"""
    if t in _PX:
        return _PX[t]
    h = pd.read_csv(d / f"{t}_history.csv", parse_dates=["Date"]).set_index("Date").sort_index()
    h = h[~h.index.duplicated(keep="last")]
    s = h["Stock Splits"].fillna(0.0)
    sp = pd.DataFrame({"ex_date": s[s > 0].index, "ratio": s[s > 0].values})
    sp["is_integer"] = [(abs(r - round(r)) <= 0.02 * r) or (abs(1 / r - round(1 / r)) <= 0.02 / r) for r in sp["ratio"]]
    fac = pd.Series(1.0, index=h.index)
    for r in sp.itertuples(index=False):
        fac[h.index < r.ex_date] *= r.ratio
    h["close_raw"] = h["Close"] * fac
    _PX[t] = (h, sp)
    return h, sp


def split_factor(sp: pd.DataFrame, filed, at) -> float:
    """申报日 filed 的股数换算到 at 股本口径：Π ratio（filed < ex_date ≤ at）。与 fundamentals.split_factor 同义。"""
    if sp.empty or filed is None or pd.isna(filed):
        return 1.0
    m = (sp["ex_date"] > pd.Timestamp(filed)) & (sp["ex_date"] <= pd.Timestamp(at))
    return float(np.prod(sp.loc[m, "ratio"])) if m.any() else 1.0


_EARN: dict = {}


def earn_table(d: Path, t: str) -> pd.DataFrame:
    """yfinance earnings_dates：每次公布的调整后 EPS（Reported EPS）与可见日（美东 16:00 前公布当日可见，否则次一交易日）。"""
    if t in _EARN:
        return _EARN[t]
    e = pd.read_csv(d / f"{t}_earnings_dates.csv")
    e["ts"] = pd.to_datetime(e["Earnings Date"], utc=True).dt.tz_convert("America/New_York")
    e["day"] = e["ts"].dt.tz_localize(None).dt.normalize()
    e["visible"] = np.where(e["ts"].dt.hour < 16, e["day"], e["day"] + pd.offsets.BDay(1))
    e["visible"] = pd.to_datetime(e["visible"])
    e = e.rename(columns={"Reported EPS": "eps", "EPS Estimate": "eps_est"})
    e = e.sort_values(["day", "eps"]).drop_duplicates("day", keep="first")   # 同日重复条目：保留有 EPS 的一条
    e = e[e["eps"].notna()].sort_values("day").reset_index(drop=True)
    _EARN[t] = e
    return e


def adj_eps_ttm(e: pd.DataFrame, at) -> tuple[float, object]:
    """at 时点可见的最近四次公布的调整后 EPS 之和；四次的公布日跨度超过 400 天（缺季）时为 NaN。"""
    x = e[e["visible"] <= pd.Timestamp(at)].tail(4)
    if len(x) < 4 or (x["day"].iloc[-1] - x["day"].iloc[0]).days > P["adj_eps_span_max_days"]:
        return np.nan, None
    return float(x["eps"].sum()), x["day"].iloc[-1]


def adj_eps_next4(e: pd.DataFrame, at, last=ASOF) -> float:
    """at 之后公布的四次调整后 EPS 之和（后见之明）：第一次在 at 后 120 天内，第四次在 last 之前可见。"""
    x = e[e["visible"] > pd.Timestamp(at)].head(4)
    if len(x) < 4 or (x["day"].iloc[0] - pd.Timestamp(at)).days > 120 or x["visible"].iloc[-1] > pd.Timestamp(last) \
            or (x["day"].iloc[-1] - x["day"].iloc[0]).days > P["adj_eps_span_max_days"]:
        return np.nan
    return float(x["eps"].sum())


def eps_prior_peak(e: pd.DataFrame, base_end) -> tuple[float, object]:
    """截至上一完整财年第四季公布（财年结束后 base_peak_lag_days 天内可见），10 年内最高的 TTM 调整后 EPS 与其可见日。"""
    if base_end is None or pd.isna(base_end):
        return np.nan, None
    lim = pd.Timestamp(base_end) + pd.Timedelta(days=P["base_peak_lag_days"])
    best = (np.nan, None)
    for v in e["visible"]:
        if ASOF - pd.DateOffset(years=P["hist_years"]) <= v <= lim:
            x, _ = adj_eps_ttm(e, v)
            if np.isfinite(x) and not (np.isfinite(best[0]) and best[0] >= x):
                best = (x, v)
    return best


def earn_filed(d: Path, t: str, end: pd.Timestamp) -> pd.Timestamp | None:
    e = earn_table(d, t)
    x = e[(e["day"] > end) & (e["day"] <= end + pd.Timedelta(days=80))]
    return x["day"].min() if len(x) else None


def build_long_all(yfd: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """ENTG、FORM、AMAT、LRCX、KLAC 用项目长表；其余同业用本复核存档的 SEC companyfacts 现场建表（fundamentals.build_long，
    同一套标签与拆季规则），再补折旧摊销、毛利与 yfinance 缺项（fill_da、fill_gp、yf_fill）。20-F 申报人另并入 yfinance 季度三表，
    申报日取期末后首个财报日（本复核存档的 earnings_dates）。"""
    patch_paths()
    proj = pd.read_csv(VAL / "fundamentals_long.csv", parse_dates=["start", "end", "filed"])
    proj = proj[proj["ticker"].isin(PROJECT_LONG)]
    parts, notes = [], {}
    for t in NEW:
        if t in FOREIGN:
            f, s = F.yf_quarterly(t, yfd)
            for x in (f, s):
                fd = [earn_filed(yfd, t, e) for e in x["end"]]
                x["filed"] = [a if a is not None else b for a, b in zip(fd, x["filed"])]
                x["source"] = x["source"].str.replace("期末后首个财报日", "期末后首个财报日（本复核 earnings_dates）", regex=False)
            parts.append(F.build_long(t, f, s))
            notes[t] = "SEC 全年 + yfinance 季度三表"
        else:
            parts.append(F.build_long(t))
    new = F.fill_gp(F.fill_da(pd.concat(parts, ignore_index=True)))
    for t in NEW:
        if t in FOREIGN:
            continue
        new, n = F.yf_fill(new, t)
        if n:
            notes[t] = "yfinance 补缺：" + "、".join(n)
    for c in ["start", "end", "filed"]:
        new[c] = pd.to_datetime(new[c])
    long = pd.concat([proj, new], ignore_index=True)
    long, dn = derive_op_income(long)
    notes.update(dn)
    return long, new, notes


def _flow_q(cf: dict, tag: str) -> pd.DataFrame:
    f = F._facts(cf, "us-gaap", tag, "USD")
    if f.empty or "start" not in f:
        return pd.DataFrame()
    f = f.dropna(subset=["start"]).copy()
    f["days"] = (f["end"] - f["start"]).dt.days + 1
    f = f[f["days"] >= 60].sort_values(["start", "end", "filed"]).drop_duplicates(["start", "end", "accn"])
    f["source"] = "SEC companyfacts (us-gaap)"
    q = F.quarterize(f[["start", "end", "days", "val", "filed", "form", "accn", "tag", "source"]].reset_index(drop=True))
    return q[q["vintage"] == "first"] if len(q) else q


DERIVE_CHECK: dict = {}


def derive_op_income(long: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """季度营业利润标签缺失过半的公司（KLAC 自 2015 年起利润表没有营业利润一行，10-Q 也不标毛利）：
    营业利润 = 营收 − 营业成本 − 研发 − 销售及管理费用，各项取首次可见的版本，申报日取四者的较晚者；只补没有营业利润的季度。"""
    add, notes = [], {}
    for t in [x for x in ALL if x not in NO_HISTORY]:
        g = long[(long["ticker"] == t) & (long["period"] == "Q")]
        rq = g[g["item"] == "revenue"].drop_duplicates("end")
        have = set(g[g["item"] == "op_income"]["end"])
        rq = rq[rq["end"] >= ASOF - pd.DateOffset(years=P["hist_years"] + 1)]
        if len(rq) == 0 or rq["end"].isin(have).mean() >= 0.5:
            continue
        src = (VAL / "raw" / "sec" if t in PROJECT_LONG else RAW_SEC) / F.SEC_SNAP_REL / f"{t}_companyfacts.json"
        cf = json.loads(src.read_text(encoding="utf-8"))
        rd, sga = _flow_q(cf, "ResearchAndDevelopmentExpense"), _flow_q(cf, "SellingGeneralAndAdministrativeExpense")
        first = lambda it: g[g["item"] == it].sort_values("filed").drop_duplicates(["start", "end"], keep="first")  # noqa: E731
        rv, co = first("revenue"), first("cost_of_revenue")

        def parts(r):
            a = rd[(rd["end"] == r.end) & ((rd["start"] - r.start).dt.days.abs() <= 3)]
            b = sga[(sga["end"] == r.end) & ((sga["start"] - r.start).dt.days.abs() <= 3)]
            c = co[(co["end"] == r.end) & ((co["start"] - r.start).dt.days.abs() <= 3)]
            if a.empty or b.empty or c.empty:
                return None
            return (float(r.val - c["val"].iloc[0] - a["val"].iloc[0] - b["val"].iloc[0]),
                    max(r.filed, c["filed"].iloc[0], a["filed"].iloc[0], b["filed"].iloc[0]))

        # 验证：已有营业利润的季度，同一公式与申报值（或 yfinance 补缺值）之差
        diffs = []
        for r in rv[rv["end"].isin(have)].itertuples(index=False):
            x = parts(r)
            o = g[(g["item"] == "op_income") & (g["end"] == r.end)]["val"]
            if x is not None and len(o) and o.iloc[0]:
                diffs.append(x[0] / o.iloc[0] - 1)
        DERIVE_CHECK[t] = (len(diffs), float(np.max(np.abs(diffs))) if diffs else np.nan)
        n = 0
        for r in rv.itertuples(index=False):
            if r.end in have:
                continue
            x = parts(r)
            if x is None:
                continue
            add.append(dict(ticker=t, item="op_income", period="Q", start=r.start, end=r.end, val=x[0], currency="USD",
                            filed=x[1], form=r.form, accn=r.accn,
                            tag="Revenue−CostOfRevenue−ResearchAndDevelopmentExpense−SellingGeneralAndAdministrativeExpense",
                            source="SEC companyfacts (us-gaap)", derived="营收 − 营业成本 − 研发 − 销售及管理费用", vintage="first"))
            n += 1
        if n:
            notes[t] = f"营业利润由营收 − 营业成本 − 研发 − 销售及管理费用推出 {n} 个季度"
    if not add:
        return long, notes
    return pd.concat([long, pd.DataFrame(add)], ignore_index=True), notes


# ================================================================== 时点取数
FLOW = ["gross_profit", "op_income", "net_income", "da", "depreciation", "amortization_intangibles", "ocf", "capex"]


def ttm_pack(sub: pd.DataFrame, t: str, at, end_cap=None, min_filed=None) -> dict:
    """at 时点可见的 TTM 营收与各流量项（期末须与营收相同），折旧摊销按 max(DDA 标签, 折旧 + 无形资产摊销)。"""
    rv = F.ttm_asof(sub, t, "revenue", at, end_cap=end_cap, min_filed=min_filed)
    o = {"rev": rv["val"], "ttm_end": rv["end"], "ttm_method": rv["method"]}
    for it in FLOW:
        x = F.ttm_asof(sub, t, it, at, end_cap=end_cap, min_filed=min_filed)
        o[it] = x["val"] if (rv["end"] is not None and x["end"] == rv["end"]) else np.nan
    dep, am, da = o["depreciation"], o["amortization_intangibles"], o["da"]
    alt = dep + (am if pd.notna(am) else 0.0) if pd.notna(dep) else np.nan
    if pd.notna(da) and pd.notna(alt):
        o["da_used"], o["da_src"] = (alt, "折旧 + 无形资产摊销（高于 DDA 标签）") if alt > da * 1.005 else (da, "DDA 标签")
    elif pd.notna(da):
        o["da_used"], o["da_src"] = da, "DDA 标签"
    elif pd.notna(alt):
        o["da_used"], o["da_src"] = alt, "折旧 + 无形资产摊销"
    else:
        o["da_used"], o["da_src"] = np.nan, "无"
    o["ebitda"] = o["op_income"] + o["da_used"] if pd.notna(o["op_income"]) and pd.notna(o["da_used"]) else np.nan
    o["fcf"] = o["ocf"] - o["capex"] if pd.notna(o["ocf"]) and pd.notna(o["capex"]) else np.nan
    return o


def bs_pack(sub: pd.DataFrame, t: str, at, min_filed=None, yfd: Path | None = None) -> dict:
    """at 时点可见的股数（valuation.shares_asof）与最近一期资产负债表的债务、现金、短期投资、少数股东权益。

    该期末没有可见的债务标签（fundamentals.debt_asof 返回 NaN）时：先取 yfinance 同一期末的非租赁债务（Long Term Debt +
    Current Debt），仍没有则按 0 计；method 注明（TER、AEHR 的近期申报只剩租赁负债）。"""
    sh, ssrc, sfiled = V.shares_asof(sub, at)
    o = {"shares": sh, "shares_src": ssrc, "shares_filed": sfiled}
    g = sub[(sub["item"] == "cash") & (sub["period"] == "I") & (sub["filed"] <= at)]
    if min_filed is not None:
        g = g[g["filed"] >= pd.Timestamp(min_filed)]
    if g.empty:
        o.update(bs_end=None, debt=np.nan, debt_method="", cash=np.nan, sti=np.nan, nci=np.nan)
        return o
    e = g["end"].max()
    z = lambda x: 0.0 if pd.isna(x) else float(x)  # noqa: E731
    db = F.debt_asof(sub, t, at, e)
    debt, meth = float(db["val"]), db["method"]
    if pd.isna(debt):
        yd = F.yf_debt(yfd, t, e) if yfd is not None else np.nan
        if pd.notna(yd):
            debt, meth = yd, f"{meth}；取 yfinance 同期非租赁债务"
        else:   # 季报常用自定义债务标签（UCTT 等）：沿用 400 天内最近一期有标签的债务，仍没有则按 0 计
            prev = sorted({x for x in g["end"] if x < e and (e - x).days <= P["debt_carry_days"]}, reverse=True)
            for pe in prev:
                d2 = F.debt_asof(sub, t, at, pe)
                if pd.notna(d2["val"]):
                    debt, meth = float(d2["val"]), f"{meth}；沿用 {pe.date()} 的债务"
                    break
            else:
                debt, meth = 0.0, f"{meth}；按 0 计"
    o.update(bs_end=e, debt=debt, debt_method=meth,
             cash=z(F.instant_asof(sub, t, "cash", at, e)["val"]),
             sti=z(F.instant_asof(sub, t, "st_investments", at, e)["val"]),
             nci=z(F.instant_asof(sub, t, "nci", at, e)["val"]))
    return o


def multiples_from(px: float, px_adj: float, mc: float, ev: float, f: dict, eps_adj: float) -> dict:
    pos = lambda x: pd.notna(x) and x > 0  # noqa: E731
    r = f["rev"]
    return {
        "ev_sales": ev / r if pos(r) else np.nan,
        "ev_ebitda": ev / f["ebitda"] if pos(f["ebitda"]) else np.nan,
        "pe_gaap": mc / f["net_income"] if pos(f["net_income"]) else np.nan,
        "pe_adj": px_adj / eps_adj if pos(eps_adj) else np.nan,
        "p_fcf": mc / f["fcf"] if pos(f["fcf"]) else np.nan,
        "gross_margin": f["gross_profit"] / r if pos(r) else np.nan,
        "op_margin": f["op_income"] / r if pos(r) else np.nan,
        "ebitda_margin": f["ebitda"] / r if pos(r) else np.nan,
        "net_margin": f["net_income"] / r if pos(r) else np.nan,
        "fcf_margin": f["fcf"] / r if pos(r) else np.nan,
    }


# ================================================================== 当前（10-02）
def sub_of(long: pd.DataFrame, t: str) -> pd.DataFrame:
    return long[(long["ticker"] == t) & (long["currency"].isin(["USD", "USD/share", "shares"]))]


def current_row(t: str, long: pd.DataFrame, yfd: Path) -> dict:
    sub = sub_of(long, t)
    h, sp = price_hist(yfd, t)
    info = yf_json(yfd, t, "info")
    px = float(h.loc[ASOF, "close_raw"])
    px_adj = float(h.loc[ASOF, "Close"])
    f = ttm_pack(sub, t, ASOF)
    fb = []
    if t in FOREIGN:
        # 旧财年不能补进另一期间的 TTM；缺同期现金流就排除该项倍数，不制造混合期间 EBITDA/FCF。
        for it in ("da_used", "ocf", "capex"):
            if pd.notna(f[it]):
                continue
            src = "da" if it == "da_used" else it
            g = sub[(sub["item"] == src) & (sub["period"] == "FY") & (sub["filed"] <= ASOF)
                    & (sub["end"] == f["ttm_end"])].sort_values("filed")
            if len(g):
                f[it] = float(g["val"].iloc[-1])
                fb.append(f"{it} 用同期 20-F 全年数")
            else:
                fb.append(f"{it} 缺同期值；不使用旧财年替代，对应倍数排除")
        f["ebitda"] = f["op_income"] + f["da_used"] if pd.notna(f["op_income"]) and pd.notna(f["da_used"]) else np.nan
        f["fcf"] = f["ocf"] - f["capex"] if pd.notna(f["ocf"]) and pd.notna(f["capex"]) else np.nan
    b = bs_pack(sub, t, ASOF, yfd=yfd)
    if t in FOREIGN:   # 20-F 封面股数一年一次，取 yfinance 当前流通股数
        b.update(shares=float(info.get("sharesOutstanding", np.nan)), shares_src="yfinance info sharesOutstanding",
                 shares_filed=ASOF)
    sf = split_factor(sp, b["shares_filed"], ASOF)
    mc = px * b["shares"] * sf
    ev = mc + b["debt"] - b["cash"] - b["sti"] + b["nci"]
    e = earn_table(yfd, t)
    eps_adj, eps_last = adj_eps_ttm(e, ASOF)
    r = {"ticker": t, "group": "目标" if t in TARGETS else PEER_INFO[t][1], "price": px, "shares": b["shares"],
         "shares_src": b["shares_src"], "shares_filed": b["shares_filed"], "split_factor": sf, "mktcap": mc,
         "debt": b["debt"], "debt_method": b["debt_method"], "cash": b["cash"], "st_investments": b["sti"], "nci": b["nci"],
         "bs_end": b["bs_end"], "ev": ev, **{k: f[k] for k in ["ttm_end", "ttm_method", "rev", "gross_profit", "op_income",
                                                              "net_income", "da", "depreciation", "amortization_intangibles",
                                                              "da_used", "da_src", "ebitda", "ocf", "capex", "fcf"]},
         "eps_adj_ttm": eps_adj, "eps_adj_last_report": eps_last, "fallback_note": "；".join(fb)}
    r.update(multiples_from(px, px_adj, mc, ev, f, eps_adj))
    # 一致预期（yfinance，调整后口径）
    ee = yf_csv(yfd, t, "earnings_estimate", index_col=0)
    re_ = yf_csv(yfd, t, "revenue_estimate", index_col=0)
    fy0_end = pd.Timestamp(datetime.fromtimestamp(info["nextFiscalYearEnd"], tz=timezone.utc).date()) \
        if info.get("nextFiscalYearEnd") else None
    ep = F.ntm_blend(ee, fy0_end, ASOF)
    rv = F.ntm_blend(re_, fy0_end, ASOF)
    eps_prev = float(ee.loc["0y", "yearAgoEps"]) if ee is not None and "0y" in ee.index else np.nan
    cagr = (ep["fy1"] / eps_prev) ** 0.5 - 1 if pd.notna(eps_prev) and eps_prev > 0 and ep["fy1"] > 0 else np.nan
    pk, pkv = eps_prior_peak(e, fy0_end - pd.DateOffset(years=1) if fy0_end is not None else None)
    r.update(eps_prior_peak=pk, eps_prior_peak_visible=pkv,
             eps_base_vs_peak=eps_prev / pk if pd.notna(eps_prev) and np.isfinite(pk) and pk > 0 else np.nan)
    r.update(fy0_end=fy0_end, w_fy0=ep["w"], eps_prev_fy=eps_prev, eps_fy0=ep["fy0"], eps_fy1=ep["fy1"], eps_ntm=ep["ntm"],
             eps_n_analysts=ep["n_fy1"], rev_fy0=rv["fy0"], rev_fy1=rv["fy1"], rev_ntm=rv["ntm"],
             eps_cagr_2y=cagr, rev_growth_ntm=rv["ntm"] / f["rev"] - 1 if f["rev"] else np.nan,
             eps_growth_ntm_vs_ttm_adj=ep["ntm"] / eps_adj - 1 if pd.notna(eps_adj) and eps_adj > 0 else np.nan)
    r["ev_sales_ntm"] = ev / rv["ntm"] if pd.notna(rv["ntm"]) and rv["ntm"] > 0 else np.nan
    r["pe_ntm"] = px / ep["ntm"] if pd.notna(ep["ntm"]) and ep["ntm"] > 0 else np.nan
    r["peg"] = r["pe_ntm"] / (100 * cagr) if pd.notna(cagr) and cagr > 0 and pd.notna(r["pe_ntm"]) else np.nan
    g = r["rev_growth_ntm"]
    r["ev_sales_ntm_per_g"] = r["ev_sales_ntm"] / (100 * g) if pd.notna(g) and g > 0 else np.nan
    # yfinance info 对照（不参与计算）
    for k in ["marketCap", "enterpriseValue", "trailingPE", "forwardPE", "enterpriseToRevenue", "enterpriseToEbitda",
              "ebitda", "trailingPegRatio", "sharesOutstanding"]:
        r[f"yf_{k}"] = info.get(k, np.nan)
    pt = yf_json(yfd, t, "analyst_price_targets")
    r["pt_mean"] = pt.get("mean", np.nan)
    return r


# ================================================================== 历史（周度，时点一致）
def history(t: str, long: pd.DataFrame, yfd: Path, fwd: bool = False) -> pd.DataFrame:
    sub = sub_of(long, t)
    h, sp = price_hist(yfd, t)
    start = ASOF - pd.DateOffset(years=P["hist_years"])
    if t in HIST_START:
        start = max(start, pd.Timestamp(HIST_START[t][0]))
    px = h[(h.index >= start) & (h.index <= ASOF)]
    wk = px["close_raw"].resample(P["freq"]).last().dropna()
    days = [px.index[px.index <= i].max() for i in wk.index]
    e = earn_table(yfd, t)
    filed = sorted({f for f in sub["filed"] if start < f <= ASOF})
    change = [start] + filed
    cache, rows = {}, []
    for wkend, d in zip(wk.index, days):
        cd = max(c for c in change if c <= d)
        if cd not in cache:
            cache[cd] = (ttm_pack(sub, t, cd), bs_pack(sub, t, cd, yfd=yfd))
        f, b = cache[cd]
        H_BS.setdefault(t, {})[d] = b["bs_end"]
        p, p_adj = float(px.loc[d, "close_raw"]), float(px.loc[d, "Close"])
        ok = pd.notna(f["rev"]) and f["rev"] > 0 and f["ttm_end"] is not None
        stale = (d - f["ttm_end"]).days if ok else None
        lim = P["stale_fy_days"] if ok and str(f["ttm_method"]).startswith("fy") else P["stale_q_days"]
        valid = bool(ok and stale <= lim and pd.notna(b["shares"]) and b["bs_end"] is not None and pd.notna(b["debt"]))
        sf = split_factor(sp, b["shares_filed"], d) if valid else np.nan
        mc = p * b["shares"] * sf if valid else np.nan
        ev = mc + b["debt"] - b["cash"] - b["sti"] + b["nci"] if valid else np.nan
        eps_adj, _ = adj_eps_ttm(e, d)
        row = {"ticker": t, "week": wkend, "date": d, "price": p, "price_adj": p_adj, "shares": b["shares"],
               "shares_src": b["shares_src"], "split_factor": sf, "ttm_end": f["ttm_end"], "ttm_method": f["ttm_method"],
               "rev": f["rev"], "op_income": f["op_income"], "net_income": f["net_income"], "da_used": f["da_used"],
               "ebitda": f["ebitda"], "fcf": f["fcf"], "debt": b["debt"], "cash": b["cash"], "sti": b["sti"],
               "nci": b["nci"], "debt_method": b.get("debt_method", ""), "mktcap": mc, "ev": ev, "eps_adj_ttm": eps_adj,
               "valid": valid}
        m = multiples_from(p, p_adj, mc, ev, f, eps_adj) if valid else {k: np.nan for k in METRICS + MARGINS}
        if not valid:   # 调整后 P/E 不依赖 SEC 数据
            m["pe_adj"] = p_adj / eps_adj if pd.notna(eps_adj) and eps_adj > 0 else np.nan
        row.update(m)
        if fwd:
            nx = adj_eps_next4(e, d)
            row["pe_fwd_realized"] = p_adj / nx if pd.notna(nx) and nx > 0 else np.nan
        rows.append(row)
    out = pd.DataFrame(rows)
    # 债务“按 0 计”但前后都有正的债务标签（标签缺口，不是真的无债）：EV 类倍数记缺失
    pos = sorted(set(sub[(sub["item"].isin(F.DEBT_ITEMS)) & (sub["period"] == "I") & (sub["val"] > 0)]["end"]))
    gap = out["debt_method"].astype(str).str.contains("按 0 计") & out["valid"]
    if pos and gap.any():
        bs = H_BS.get(t, {})
        ends = out["date"].map(lambda d: bs.get(d))
        w = P["debt_gap_window_days"]
        br = [bool(e is not None and any(0 < (e - p).days <= w for p in pos) and any(0 < (p - e).days <= w for p in pos))
              for e in ends]
        out["debt_gap"] = gap & pd.Series(br, index=out.index)
    else:
        out["debt_gap"] = False
    out.loc[out["debt_gap"], ["ev", "ev_sales", "ev_ebitda"]] = np.nan
    return out


H_BS: dict = {}


def wstats(s: pd.Series, dates: pd.Series, cur: float, years: int) -> dict:
    """[ASOF − years, ASOF) 窗口：样本数、现值分位（≤ 现值的比例）、中位数、20/80 分位、最小、最大、现值 ÷ 中位数 − 1。"""
    lo = ASOF - pd.DateOffset(years=years)
    x = pd.Series(s.values, index=pd.to_datetime(dates.values))
    x = x[(x.index >= lo) & (x.index < ASOF)].dropna()
    n_all = int(((pd.to_datetime(dates) >= lo) & (pd.to_datetime(dates) < ASOF)).sum())
    if len(x) < P["min_points"] or not np.isfinite(cur):
        return {"n": len(x), "n_weeks": n_all, "pct": np.nan, "median": float(x.median()) if len(x) else np.nan,
                "p20": np.nan, "p80": np.nan, "min": np.nan, "max": np.nan, "vs_median": np.nan,
                "first": x.index.min() if len(x) else None}
    med = float(x.median())
    return {"n": len(x), "n_weeks": n_all, "pct": float((x <= cur).mean() * 100), "median": med,
            "p20": float(x.quantile(0.2)), "p80": float(x.quantile(0.8)), "min": float(x.min()), "max": float(x.max()),
            "vs_median": cur / med - 1, "first": x.index.min()}


def peak_year(s: pd.Series, dates: pd.Series, year: int) -> tuple[float, object]:
    x = pd.Series(s.values, index=pd.to_datetime(dates.values))
    x = x[x.index.year == year].dropna()
    return (float(x.max()), x.idxmax()) if len(x) else (np.nan, None)



# ================================================================== 同业比较、相对历史、周期
COMPARE = ["ev_sales", "ev_sales_ntm", "ev_ebitda", "pe_gaap", "pe_adj", "pe_ntm", "p_fcf", "peg", "ev_sales_ntm_per_g"]
CONTEXT = ["rev_growth_ntm", "eps_cagr_2y", "gross_margin", "op_margin", "ebitda_margin", "fcf_margin"]
CORE = {"FORM": ["TER", "COHU", "ONTO", "CAMT", "NVMI", "AEHR"], "ENTG": ["Q", "MKSI", "UCTT", "ICHR", "PLAB"]}
CLOSEST = {"ENTG": "Q"}   # 业务最接近（CMP 抛光材料直接竞争，见 PEER_INFO），只作逐家对照
CORE_LAB = {"FORM": "去掉 KLAC（只留测试与中型过程控制）", "ENTG": "去掉 AMAT、LRCX、KLAC（只留材料与子系统）"}


# 盈利低谷的同业：TTM 倍数或增速口径会被低基数扭曲，任一条成立即剔除（“去低谷”口径）
TROUGH_PE = 100.0     # (a) TTM 调整后 P/E 超过 100 倍（盈利收益率不到 1%）或无
TROUGH_CAGR = 1.0     # (b) 两年 EPS 复合增速超过 100%（PEG 的分母来自低基数反弹，不是可持续增长）
TROUGH_BASE = 0.5     # (c) 上一完整财年调整后 EPS 不到此前最高 TTM 调整后 EPS 的一半（含 ≤ 0）
TROUGH_RULE = (f"TTM 调整后 P/E 超过 {TROUGH_PE:.0f} 倍或无；或两年 EPS 增速超过 {TROUGH_CAGR:.0%}；"
               f"或上一完整财年调整后 EPS 不到此前最高 TTM 调整后 EPS 的 {TROUGH_BASE:.0%}")


def _num(x: pd.Series, k: str) -> float:
    try:
        v = float(x[k]) if k in x.index else np.nan
    except (TypeError, ValueError):
        return np.nan
    return v


def trough_reasons(C: pd.DataFrame, peers: list[str]) -> dict[str, list[str]]:
    c = C.set_index("ticker")
    out = {}
    for p in peers:
        x, why = c.loc[p], []
        pe, cg, eb, bp = _num(x, "pe_adj"), _num(x, "eps_cagr_2y"), _num(x, "eps_prev_fy"), _num(x, "eps_base_vs_peak")
        if not (np.isfinite(pe) and pe <= TROUGH_PE):
            why.append("TTM 调整后 P/E " + (f"{pe:,.0f} 倍" if np.isfinite(pe) else "无"))
        if np.isfinite(cg) and cg > TROUGH_CAGR:
            why.append(f"两年 EPS 增速 {cg * 100:+.0f}%")
        if np.isfinite(bp) and bp < TROUGH_BASE:
            why.append(f"上一财年 EPS 为此前最高的 {bp * 100:.0f}%")
        elif not np.isfinite(bp) and np.isfinite(eb) and eb <= 0:
            why.append("上一财年 EPS ≤ 0")
        if why:
            out[p] = why
    return out


def trough_peers(C: pd.DataFrame, peers: list[str]) -> list[str]:
    return list(trough_reasons(C, peers))


def trough_text(C: pd.DataFrame, peers: list[str]) -> str:
    return "；".join(f"{p}（{'，'.join(w)}）" for p, w in trough_reasons(C, peers).items()) or "无"


def variant_peers(C: pd.DataFrame, t: str) -> dict[str, list[str]]:
    tr = trough_peers(C, GROUPS[t])
    return {"全组": GROUPS[t], "核心": CORE[t], "去低谷": [p for p in GROUPS[t] if p not in tr],
            "核心去低谷": [p for p in CORE[t] if p not in tr]}


def peer_compare(C: pd.DataFrame) -> pd.DataFrame:
    c = C.set_index("ticker")
    rows = []
    for t in GROUPS:
        for variant, pl in variant_peers(C, t).items():
            for m in COMPARE + CONTEXT:
                v = c.loc[pl, m].astype(float)
                ok = v[np.isfinite(v)]
                med = float(ok.median()) if len(ok) else np.nan
                tv = float(c.loc[t, m])
                rows.append({"target": t, "variant": variant, "metric": m, "target_value": tv, "peer_median": med,
                             "peer_n": len(ok), "peer_min": float(ok.min()) if len(ok) else np.nan,
                             "peer_max": float(ok.max()) if len(ok) else np.nan,
                             "premium": tv / med - 1 if np.isfinite(tv) and np.isfinite(med) and med > 0 and m not in CONTEXT
                             else np.nan,
                             "diff_pp": (tv - med) * 100 if m in CONTEXT and np.isfinite(tv) and np.isfinite(med) else np.nan,
                             "n_peers_higher": int((ok > tv).sum()) if np.isfinite(tv) else np.nan,
                             "peers_valid": " ".join(ok.index), "peers_missing": " ".join(sorted(set(pl) - set(ok.index)))})
    return pd.DataFrame(rows)


def history_stats(H: pd.DataFrame, C: pd.DataFrame) -> pd.DataFrame:
    c = C.set_index("ticker")
    rows = []
    for t in TARGETS:
        h = H[H["ticker"] == t]
        for m in METRICS + MARGINS + ["pe_fwd_realized"]:
            cur = float(c.loc[t, m]) if m in c.columns else (float(c.loc[t, "pe_ntm"]) if m == "pe_fwd_realized" else np.nan)
            pk, pkd = peak_year(h[m], h["date"], P["peak_year"])
            r = {"ticker": t, "metric": m, "current": cur,
                 "current_basis": "NTM P/E（一致预期）与事后实现的前瞻 P/E 历史比较" if m == "pe_fwd_realized" else f"{ASOF_S} 当前值",
                 "peak2021": pk, "peak2021_date": pkd, "cur_vs_peak2021": cur / pk - 1 if np.isfinite(cur) and np.isfinite(pk) else np.nan,
                 "valid_share_10y": float(h.loc[h["date"] >= ASOF - pd.DateOffset(years=10), m].notna().mean())}
            for y in (P["short_years"], P["hist_years"]):
                w = wstats(h[m], h["date"], cur, y)
                r.update({f"{k}_{y}y": v for k, v in w.items()})
            rows.append(r)
    return pd.DataFrame(rows)


def peer_positions(H: pd.DataFrame, C: pd.DataFrame) -> pd.DataFrame:
    """有历史的同业：各自当前倍数在本身 5 年、10 年历史中的分位（判断“同业是否也在高位”）。"""
    c = C.set_index("ticker")
    rows = []
    for t in sorted(H["ticker"].unique()):
        if t in TARGETS:
            continue
        h = H[H["ticker"] == t]
        for m in ["ev_sales", "ev_ebitda", "pe_adj"]:
            cur = float(c.loc[t, m])
            r = {"ticker": t, "groups": PEER_INFO[t][1], "metric": m, "current": cur}
            for y in (P["short_years"], P["hist_years"]):
                w = wstats(h[m], h["date"], cur, y)
                r.update({f"pct_{y}y": w["pct"], f"median_{y}y": w["median"], f"n_{y}y": w["n"]})
            rows.append(r)
    return pd.DataFrame(rows)


def relative_history(H: pd.DataFrame, C: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    c = C.set_index("ticker")
    rel_rows, st_rows = [], []
    todo = []
    for t in TARGETS:
        vp = variant_peers(C, t)
        todo += [(t, vp["全组"], "有历史的全部同业"), (t, vp["核心"], "核心组"), (t, vp["去低谷"], "去低谷")]
    todo.append(("ENTG", [x for x in GROUPS["ENTG"] if x != "UCTT"], "去掉 UCTT（债务标签缺口多）"))
    for t, peers, var in todo:
        hp = [p for p in peers if p not in NO_HISTORY]
        if len(hp) < P["peer_min_n"]:
            continue
        ht = H[H["ticker"] == t].set_index("week")
        for m in ["ev_sales", "ev_ebitda", "pe_gaap", "pe_adj", "p_fcf"]:
            piv = H[H["ticker"].isin(hp)].pivot(index="week", columns="ticker", values=m).reindex(ht.index)
            n = piv.notna().sum(axis=1)
            med = piv.median(axis=1, skipna=True).where(n >= P["peer_min_n"])
            rel = ht[m] / med
            for wk in ht.index:
                rel_rows.append({"target": t, "variant": var, "metric": m, "week": wk, "date": ht.loc[wk, "date"], "target_value": ht.loc[wk, m],
                                 "peer_median": med.loc[wk], "peer_n": int(n.loc[wk]), "ratio": rel.loc[wk]})
            cur_peer = c.loc[hp, m].astype(float)
            cur_peer = cur_peer[np.isfinite(cur_peer)]
            cur_med = float(cur_peer.median()) if len(cur_peer) >= P["peer_min_n"] else np.nan
            cur = float(c.loc[t, m]) / cur_med if np.isfinite(cur_med) and cur_med > 0 else np.nan
            r = {"target": t, "variant": var, "metric": m, "peers_history": " ".join(hp), "current_peer_median": cur_med,
                 "current_peer_n": len(cur_peer), "current_ratio": cur}
            for y in (P["short_years"], P["hist_years"]):
                w = wstats(rel, pd.Series(ht["date"].values), cur, y)
                r.update({f"{k}_{y}y": v for k, v in w.items()})
            pk, pkd = peak_year(rel, pd.Series(ht["date"].values), P["peak_year"])
            r.update(peak2021=pk, peak2021_date=pkd)
            st_rows.append(r)
    return pd.DataFrame(rel_rows), pd.DataFrame(st_rows)


def cycle(long: pd.DataFrame, C: pd.DataFrame, HS: pd.DataFrame, yfd: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """利润率与盈利的周期位置（季度 TTM，用最新版本数据），及按正常化利润率重算的倍数。"""
    c = C.set_index("ticker")
    qrows, rows = [], []
    for t in TARGETS:
        sub = sub_of(long, t)
        ends = sorted(set(sub[(sub["item"] == "revenue") & (sub["period"].isin(["Q", "FY"]))]["end"]))
        ends = [e for e in ends if ASOF - pd.DateOffset(years=P["hist_years"]) <= e <= ASOF]
        e_tab = earn_table(yfd, t)
        for e in ends:
            f = ttm_pack(sub, t, ASOF, end_cap=e)
            if f["ttm_end"] is None or f["ttm_end"] != e or not str(f["ttm_method"]).startswith(("sum4q", "ltm", "fy")):
                continue
            r = f["rev"]
            rep = e_tab[(e_tab["day"] > e) & (e_tab["day"] <= e + pd.Timedelta(days=80))]
            eps_adj = adj_eps_ttm(e_tab, rep["visible"].iloc[0])[0] if len(rep) else np.nan
            qrows.append({"ticker": t, "ttm_end": e, "ttm_method": f["ttm_method"], "rev": r, "op_income": f["op_income"],
                          "net_income": f["net_income"], "ebitda": f["ebitda"], "fcf": f["fcf"], "da_src": f["da_src"],
                          "gross_margin": f["gross_profit"] / r, "op_margin": f["op_income"] / r, "ebitda_margin": f["ebitda"] / r,
                          "net_margin": f["net_income"] / r, "fcf_margin": f["fcf"] / r, "eps_adj_ttm": eps_adj})
    Q = pd.DataFrame(qrows).drop_duplicates(["ticker", "ttm_end"], keep="last").sort_values(["ticker", "ttm_end"])
    for t in TARGETS:
        q = Q[Q["ticker"] == t].reset_index(drop=True)
        cur = q.iloc[-1]
        prior = q.iloc[:-1]
        for m in MARGINS + ["rev", "eps_adj_ttm"]:
            x = q[m].astype(float)
            px_ = prior[m].astype(float)
            pk = q[(q["ttm_end"].dt.year >= 2021) & (q["ttm_end"].dt.year <= 2022)]
            rows.append({"ticker": t, "item": m, "current": float(cur[m]), "current_end": cur["ttm_end"], "n_quarters": int(x.notna().sum()),
                         "pct_10y": float((x.dropna() <= cur[m]).mean() * 100), "median_10y": float(x.median()),
                         "max_10y": float(x.max()), "max_end": q.loc[x.idxmax(), "ttm_end"],
                         "prior_max": float(px_.max()), "prior_max_end": prior.loc[px_.idxmax(), "ttm_end"],
                         "cur_vs_prior_max": float(cur[m]) / float(px_.max()) - 1 if m in ("rev", "eps_adj_ttm") else np.nan,
                         "peak_2021_22": float(pk[m].max()), "peak_2021_22_end": pk.loc[pk[m].astype(float).idxmax(), "ttm_end"]
                         if pk[m].notna().any() else None})
        # 正常化倍数
        cc = c.loc[t]
        R = {r["item"]: r for r in rows if r["ticker"] == t}
        hs = HS[HS["ticker"] == t].set_index("metric")
        norm = [
            ("pe_gaap_at_median_net_margin", cc["mktcap"] / (cc["rev"] * R["net_margin"]["median_10y"]), "pe_gaap",
             "市值 ÷（TTM 营收 × 10 年中位净利率）"),
            ("pe_gaap_at_peak_net_margin", cc["mktcap"] / (cc["rev"] * R["net_margin"]["max_10y"]), "pe_gaap",
             "市值 ÷（TTM 营收 × 10 年最高净利率）"),
            ("ev_ebitda_at_median_margin", cc["ev"] / (cc["rev"] * R["ebitda_margin"]["median_10y"]), "ev_ebitda",
             "EV ÷（TTM 营收 × 10 年中位 EBITDA 利润率）"),
            ("ev_ebitda_at_peak_margin", cc["ev"] / (cc["rev"] * R["ebitda_margin"]["max_10y"]), "ev_ebitda",
             "EV ÷（TTM 营收 × 10 年最高 EBITDA 利润率）"),
            ("p_fcf_at_median_margin", cc["mktcap"] / (cc["rev"] * R["fcf_margin"]["median_10y"]), "p_fcf",
             "市值 ÷（TTM 营收 × 10 年中位 FCF 利润率）"),
            ("pe_adj_at_prior_peak_eps", cc["price"] / R["eps_adj_ttm"]["prior_max"], "pe_adj",
             "股价 ÷ 此前最高的 TTM 调整后 EPS"),
            ("pe_ntm_vs_fwd_realized", cc["pe_ntm"], "pe_fwd_realized", "NTM P/E 与事后实现的前瞻 P/E 历史比较"),
        ]
        for k, v, base, how in norm:
            b = hs.loc[base]
            rows.append({"ticker": t, "item": k, "current": float(v), "how": how, "compare_metric": base,
                         "compare_median_10y": b["median_10y"], "compare_median_5y": b["median_5y"],
                         "vs_median_10y": float(v) / b["median_10y"] - 1, "vs_median_5y": float(v) / b["median_5y"] - 1,
                         "pct_in_10y_hist": float((H_CACHE[t][base].dropna() <= v).mean() * 100)
                         if base in H_CACHE[t] else np.nan})
    return Q, pd.DataFrame(rows)


H_CACHE: dict = {}


# ================================================================== 判读（本报告自定，非 SPEC 规则）
GA = ["peg", "ev_sales_ntm_per_g"]
REL_VARIANTS = ["有历史的全部同业", "核心组", "去低谷"]
REL_METRICS = ["ev_sales", "ev_ebitda", "pe_adj"]


def _verdict(n_high: int, g: dict, norm_hi: bool) -> str:
    prem = any(v > P["peer_premium"] for v in g.values() if np.isfinite(v))
    disc = all(v <= 0 for v in g.values() if np.isfinite(v))
    if n_high >= 2 and prem and norm_hi:
        return "支持偏贵"
    if n_high <= 1 or disc:
        return "不支持偏贵"
    return "部分支持"


def _peer_label(g: dict) -> str:
    if all(np.isfinite(v) and v > P["peer_premium"] for v in g.values()):
        return "贵"
    if all(np.isfinite(v) and v < -P["peer_premium"] for v in g.values()):
        return "便宜"
    return "不一致或持平"


def _join(full: str, dt: str) -> str:
    return full if full == dt else f"{full}（全组），{dt}（去低谷同业）"


def reading(t: str, HS: pd.DataFrame, PC: pd.DataFrame, CY: pd.DataFrame, RS: pd.DataFrame | None = None) -> dict:
    hs = HS[HS["ticker"] == t].set_index("metric")
    core = ["ev_sales", "ev_ebitda", "pe_adj", "p_fcf"]
    high = [m for m in core if hs.loc[m, "pct_10y"] >= P["hist_rule_pct"] and hs.loc[m, "pct_5y"] >= P["hist_rule_pct"]]
    g = {}
    for var in ("全组", "核心", "去低谷", "核心去低谷"):
        pc = PC[(PC["target"] == t) & (PC["variant"] == var)].set_index("metric")
        g[var] = {m: float(pc.loc[m, "premium"]) for m in GA}
    cy = CY[CY["ticker"] == t].set_index("item")
    # 周期调整后仍高：按此前最高的 TTM 调整后 EPS 算的 P/E、按 10 年最高 EBITDA 利润率算的 EV/EBITDA，都高于本股 10 年中位数
    # （GAAP 净利率受 ENTG 2022 年并购 CMC 后的摊销与利息影响，不用它做这一条）
    norm_hi = bool(cy.loc["pe_adj_at_prior_peak_eps", "vs_median_10y"] > 0 and cy.loc["ev_ebitda_at_peak_margin", "vs_median_10y"] > 0)
    norm_hi_gaap = bool(cy.loc["pe_gaap_at_median_net_margin", "vs_median_10y"] > 0)   # 起初的写法（GAAP 中位净利率），对照用
    own = "贵" if len(high) >= 2 and norm_hi else "不贵"
    v_full, v_dt = _verdict(len(high), g["全组"], norm_hi), _verdict(len(high), g["去低谷"], norm_hi)
    p_full, p_dt = _peer_label(g["全组"]), _peer_label(g["去低谷"])
    drivers = {var: [m for m in GA if np.isfinite(g[var][m]) and g[var][m] > P["peer_premium"]] for var in g}
    # 相对同业溢价的历史位置（§5）：每个同业口径下，EV/Sales、EV/EBITDA、调整后 P/E 三个比值中有几个低于本股 10 年中位比值
    rel = {}
    if RS is not None:
        for var in REL_VARIANTS:
            x = RS[(RS["target"] == t) & (RS["variant"] == var)].set_index("metric")
            if len(x):
                rel[var] = {m: {"ratio": float(x.loc[m, "current_ratio"]), "median_10y": float(x.loc[m, "median_10y"]),
                                "pct_10y": float(x.loc[m, "pct_10y"])} for m in REL_METRICS}
    n_below = {var: sum(1 for m in REL_METRICS if v[m]["ratio"] < v[m]["median_10y"]) for var, v in rel.items()}
    n_hi80 = {var: sum(1 for m in REL_METRICS if v[m]["pct_10y"] >= P["hist_rule_pct"]) for var, v in rel.items()}
    if rel and all(n >= 2 for n in n_below.values()):
        rel_hist = "低于往常"
    elif rel and all(n >= 2 for n in n_hi80.values()):
        rel_hist = "处在历史高位"
    else:
        rel_hist = "与往常相当或口径间不一致"
    return {"ticker": t, "hist_high": high, "n_hist_high": len(high), "g_adj": g["全组"], "g_adj_core": g["核心"],
            "g_adj_detrough": g["去低谷"], "g_adj_core_detrough": g["核心去低谷"], "drivers": drivers,
            "norm_hi": norm_hi, "norm_hi_gaap": norm_hi_gaap, "own": own,
            "verdict_full": v_full, "verdict_detrough": v_dt, "verdict": _join(v_full, v_dt),
            "peer_full": p_full, "peer_detrough": p_dt, "peer": _join(p_full, p_dt),
            "rel_hist": rel_hist, "rel_hist_detail": rel, "rel_n_below_median": n_below}


# ================================================================== 对账
def checks(C: pd.DataFrame, H: pd.DataFrame, HS: pd.DataFrame, yfd: Path) -> pd.DataFrame:
    rows = []
    add = lambda **k: rows.append(k)  # noqa: E731
    snap = pd.read_csv(VAL / "snapshot.csv").set_index("ticker")
    c = C.set_index("ticker")
    for t in TARGETS:
        for mine, theirs in [("price", "price"), ("mktcap", "mktcap_local"), ("ev", "ev_local"), ("rev", "ttm_revenue"),
                             ("net_income", "ttm_net_income"), ("op_income", "ttm_op_income"), ("fcf", "ttm_fcf"),
                             ("ev_sales", "ev_sales_ttm_local"), ("pe_gaap", "pe_ttm_local"), ("pe_ntm", "pe_ntm_local"),
                             ("ev_sales_ntm", "ev_ntm_sales_local"), ("ebitda", "ttm_ebitda")]:
            a, b = float(c.loc[t, mine]), float(snap.loc[t, theirs])
            add(check="对 snapshot.csv", ticker=t, item=mine, mine=a, other=b, rel_diff=a / b - 1,
                note="EBITDA 本复核按 max(DDA 标签, 折旧 + 摊销)，snapshot 只用 DDA 标签" if mine == "ebitda" else "")
    L = pd.read_csv(LENSES).set_index("ticker")
    for t in TARGETS:
        h = H[H["ticker"] == t]
        for m, col_pct, col_med in [("ev_sales", "v1_evs_pct", "v1_evs_median"), ("pe_gaap", "v1_pe_pct", "v1_pe_median")]:
            w = wstats(h[m], h["date"], float(c.loc[t, m]), 5)
            add(check="5 年分位对 lenses.csv（V1 同法复算）", ticker=t, item=f"{m} 分位", mine=w["pct"], other=float(L.loc[t, col_pct]),
                rel_diff=w["pct"] - float(L.loc[t, col_pct]), note="差为分位点")
            add(check="5 年中位数对 lenses.csv（V1 同法复算）", ticker=t, item=f"{m} 中位数", mine=w["median"],
                other=float(L.loc[t, col_med]), rel_diff=w["median"] / float(L.loc[t, col_med]) - 1, note="")
    pr = pd.read_csv(REFRESH_PRICES, usecols=["date", "ticker", "close_raw"], parse_dates=["date"])
    for t in PROJECT_LONG:
        h, _ = price_hist(yfd, t)
        x = pr[pr["ticker"] == t].set_index("date")["close_raw"]
        j = pd.concat([h["close_raw"], x], axis=1, keys=["yf", "proj"]).dropna()
        j = j[j.index >= ASOF - pd.DateOffset(years=P["hist_years"])]
        d = (j["yf"] / j["proj"] - 1).abs()
        add(check="日线 close_raw 对刷新目录", ticker=t, item="最大相对差", mine=float(d.max()), other=np.nan, rel_diff=float(d.max()),
            note=f"{len(j)} 个交易日；最大差在 {d.idxmax().date()}")
    for t in ALL:
        r = c.loc[t]
        for mine, yk in [("mktcap", "yf_marketCap"), ("ev", "yf_enterpriseValue"), ("pe_gaap", "yf_trailingPE")]:
            a, b = float(r[mine]), float(r[yk]) if pd.notna(r[yk]) else np.nan
            add(check="对 yfinance info", ticker=t, item=mine, mine=a, other=b, rel_diff=a / b - 1 if np.isfinite(b) and b else np.nan,
                note="yfinance 的 EV 含租赁负债等口径差" if mine == "ev" else "")
        add(check="对 yfinance info", ticker=t, item="ev_ebitda", mine=float(r["ev_ebitda"]), other=float(r["yf_enterpriseToEbitda"]),
            rel_diff=float(r["ev_ebitda"]) / float(r["yf_enterpriseToEbitda"]) - 1
            if pd.notna(r["yf_enterpriseToEbitda"]) and r["yf_enterpriseToEbitda"] > 0 and pd.notna(r["ev_ebitda"]) else np.nan,
            note="yfinance 的 EBITDA 剔除部分一次性项目，本复核为 GAAP 营业利润 + 折旧摊销")
    for t, (n, mx) in DERIVE_CHECK.items():
        add(check="营业利润推导公式验证", ticker=t, item="营收 − 营业成本 − 研发 − 销售及管理费用 对 已有营业利润", mine=mx, other=n, rel_diff=mx,
            note=f"{n} 个两者都有的季度，最大相对差")
    # 一致预期两次抓取（10-03 与本次）
    for t in [x for x in ALL if (PROJECT_YF / f"{x}_earnings_estimate.csv").exists()]:
        a = pd.read_csv(PROJECT_YF / f"{t}_earnings_estimate.csv", index_col=0)
        b = yf_csv(yfd, t, "earnings_estimate", index_col=0)
        for per in ("0y", "+1y"):
            add(check="一致预期 EPS：10-03 存档对本次抓取", ticker=t, item=per, mine=float(b.loc[per, "avg"]), other=float(a.loc[per, "avg"]),
                rel_diff=float(b.loc[per, "avg"]) / float(a.loc[per, "avg"]) - 1, note="")
    # 债务按 0 计的周数、拆股
    for t in sorted(H["ticker"].unique()):
        h = H[H["ticker"] == t]
        n0 = int(h["debt_method"].astype(str).str.contains("按 0 计").sum())
        ny = int(h["debt_method"].astype(str).str.contains("yfinance").sum())
        nc = int(h["debt_method"].astype(str).str.contains("沿用").sum())
        ng = int(h["debt_gap"].sum())
        add(check="历史周度：债务无标签的周", ticker=t, item="按 0 计 / 取 yfinance / 沿用上期", mine=n0, other=ny, rel_diff=nc,
            note=f"共 {len(h)} 周；其中前后都有正债务标签、EV 类倍数记缺失 {ng} 周")
        _, sp = price_hist(yfd, t)
        if len(sp):
            add(check="拆股（yfinance 日线 Stock Splits）", ticker=t, item="；".join(f"{r.ex_date.date()} ×{r.ratio:g}" for r in sp.itertuples()),
                mine=float(np.prod(sp["ratio"])), other=np.nan, rel_diff=np.nan,
                note="全部为整数拆股" if sp["is_integer"].all() else "含非整数调整，需核对")
    for t, tag in [("ENTG", "ProceedsFromDivestitureOfBusinessesNetOfCashDivested"), ("FORM", "GainLossOnDispositionOfAssets1")]:
        cf = json.loads((F.SD.SEC_SNAP / f"{t}_companyfacts.json").read_text(encoding="utf-8"))
        u = list(cf["facts"]["us-gaap"].get(tag, {}).get("units", {}).values())
        fy = sorted({(f["end"], f["val"]) for f in (u[0] if u else []) if f.get("form") == "10-K" and "start" in f
                     and (pd.Timestamp(f["end"]) - pd.Timestamp(f["start"])).days > 300 and f["end"] >= "2022-01-01"})
        for e, v in fy:
            rows.append({"check": "周期注记（SEC companyfacts）", "ticker": t, "item": f"{tag} 财年 {e}", "mine": float(v), "other": np.nan,
                         "rel_diff": np.nan, "note": "出售业务所得现金（营收高点含其后剥离的业务）" if t == "ENTG" else "处置资产收益（计入营业利润）"})
    return pd.DataFrame(rows)


# ================================================================== 对原规格（SPEC v0.2 §2）的变体
def v1_rule(pct: float, vs: float) -> str:
    """V1 单项规则（valuation.v1_metric）：分位 ≥ 80 且高于中位数 50% 以上记“贵”。"""
    if not np.isfinite(pct):
        return V.NA
    return V.EXP if pct >= V.P["v1_pct_hi"] and vs >= V.P["v1_over_median"] else V.NEU


def spec_variants(HS: pd.DataFrame, PC: pd.DataFrame) -> pd.DataFrame:
    comp = pd.read_csv(ROOT / "research" / "cc14" / "sell" / "valuation" / "composite.csv").set_index("ticker")
    rows = []
    for t in TARGETS:
        hs = HS[HS["ticker"] == t].set_index("metric")
        v1s = {}
        for lab, y, pe in [("原表：5 年，GAAP P/E", 5, "pe_gaap"), ("10 年，GAAP P/E", 10, "pe_gaap"),
                           ("5 年，调整后 P/E", 5, "pe_adj"), ("10 年，调整后 P/E", 10, "pe_adj")]:
            a = v1_rule(hs.loc["ev_sales", f"pct_{y}y"], hs.loc["ev_sales", f"vs_median_{y}y"])
            b = v1_rule(hs.loc[pe, f"pct_{y}y"], hs.loc[pe, f"vs_median_{y}y"])
            if pe == "pe_gaap" and hs.loc[pe, "valid_share_10y"] < V.P["v1_pe_min_pos_share"]:
                b = V.NA
            v1s[lab] = (V.v1_combine([a, b]), a, b, y, pe)
        pc = PC[(PC["target"] == t) & (PC["metric"] == "ev_sales_ntm")].set_index("variant")
        v2s = {"原表：29 只回归残差": (comp.loc[t, "V2"], np.nan)}
        for var in ("全组", "核心", "去低谷"):
            d = float(np.log(1 + pc.loc[var, "premium"]))
            v2s[f"聚焦同业（{var}）：ln(EV/NTM 营收 ÷ 同业中位数)"] = (V.verdict_v2(d), d)
        for l1, (v1, a, b, y, pe) in v1s.items():
            for l2, (v2, d) in v2s.items():
                lens = [v1, v2, comp.loc[t, "V3"], comp.loc[t, "V4"]]
                verdict, ne, nc, na = V.composite(lens, comp.loc[t, "V5"])
                rows.append({"ticker": t, "v1_variant": l1, "v1_evs": a, "v1_pe": b, "V1": v1, "v2_variant": l2, "v2_stat": d,
                             "V2": v2, "V3": comp.loc[t, "V3"], "V4": comp.loc[t, "V4"], "V5": comp.loc[t, "V5"],
                             "n_exp": ne, "verdict": verdict, "is_original": l1.startswith("原表") and l2.startswith("原表"),
                             "original_verdict": comp.loc[t, "verdict"]})
    return pd.DataFrame(rows)


# ================================================================== ONTO 8-K（报告 §8 的注记，数字取自存档原文）
def _html_text(p: Path) -> str:
    import html as _h
    import re as _re
    t = _h.unescape(_re.sub(r"<[^>]+>", " ", p.read_text(encoding="utf-8", errors="ignore")))
    return _re.sub(r"\s+", " ", t)


def onto_8k_facts() -> dict:
    """从存档的 ONTO 8-K 抽取可转债发行与 Rigaku 股权收购的条款；找不到的项为 None。"""
    import re as _re
    num = lambda x: float(x.replace(",", ""))  # noqa: E731
    out = {}
    for f in sorted((RAW_SEC / "filings").glob("ONTO_*8k.htm")):
        t = _html_text(f)
        m = _re.search(r"On (\w+ \d+, \d{4}), Onto Innovation Inc\. \(the .Company.\) issued \$([\d,]+) aggregate principal amount of "
                       r"([\d.]+)% Convertible Senior Notes due (\d{4})", t)
        if m:
            out.update(cb_file=f.name, cb_date=str(pd.Timestamp(m.group(1)).date()), cb_principal=num(m.group(2)),
                       cb_coupon=float(m.group(3)), cb_due=m.group(4))
            o = _re.search(r"exercised this option in full and the Notes issued on [\w ,]+ include the additional \$([\d,]+)", t)
            out["cb_option_included"] = num(o.group(1)) if o else None
            b = _re.search(r"used \$([\d,.]+) of the net proceeds from the offering to repurchase ([\d,]+) shares .{0,200}?"
                           r"price per share equal to \$([\d,.]+)", t)
            if b:
                out.update(bb_amount=num(b.group(1)), bb_shares=num(b.group(2)), bb_price=num(b.group(3)))
        m = _re.search(r"On (\w+ \d+, \d{4}) \(Tokyo time\), Onto Innovation Inc\. .{0,40}?completed the previously announced acquisition of "
                       r"([\d,]+) shares \((\d+)% of the issued and outstanding shares\) of the common stock of Rigaku", t)
        if m:
            out.update(rg_file=f.name, rg_date=str(pd.Timestamp(m.group(1)).date()), rg_shares=num(m.group(2)), rg_pct=float(m.group(3)))
            q = _re.search(r"aggregate purchase price of approximately \$([\d,.]+) (million|billion)", t)
            out["rg_price"] = num(q.group(1)) * (1e6 if q.group(2) == "million" else 1e9) if q else None
    return out


# ================================================================== 组装
def compute() -> dict:
    yfd = load_yfd()
    long, new, notes = build_long_all(yfd)
    C = pd.DataFrame([current_row(t, long, yfd) for t in ALL])
    hist_t = [t for t in ALL if t not in NO_HISTORY]
    H = pd.concat([history(t, long, yfd, fwd=t in TARGETS) for t in hist_t], ignore_index=True)
    H_CACHE.clear()
    for t in hist_t:
        H_CACHE[t] = H[H["ticker"] == t]
    HS = history_stats(H, C)
    PC = peer_compare(C)
    RH, RS = relative_history(H, C)
    PP = peer_positions(H, C)
    Q, CY = cycle(long, C, HS, yfd)
    CK = checks(C, H, HS, yfd)
    R = {t: reading(t, HS, PC, CY, RS) for t in TARGETS}
    SV = spec_variants(HS, PC)
    peers = pd.DataFrame([{"ticker": t, "name": PEER_INFO[t][0], "groups": PEER_INFO[t][1], "reason": PEER_INFO[t][2],
                           "sec_source": "项目长表 data/cc14/valuation/fundamentals_long.csv" if t in PROJECT_LONG
                           else f"本复核存档 SEC companyfacts（{rel(RAW_SEC)}）",
                           "filer": FOREIGN.get(t, "10-K/10-Q"), "fill_notes": notes.get(t, ""),
                           "in_history": t not in NO_HISTORY, "history_note": NO_HISTORY.get(t, HIST_START.get(t, ("", ""))[1]),
                           "core_FORM": t in CORE["FORM"], "core_ENTG": t in CORE["ENTG"]} for t in PEERS])
    return dict(onto=onto_8k_facts(), yfd=yfd, long=long, new=new, notes=notes, C=C, H=H, HS=HS, PC=PC, RH=RH, RS=RS, Q=Q, CY=CY, CK=CK, R=R, SV=SV, PP=PP,
                peers=peers)



# ================================================================== 报告
def fx(x, nd=1) -> str:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return "无"
    if np.isfinite(x) and round(x, nd) == 0:
        x = 0.0                                   # 不写“-0”
    return f"{x:,.{nd}f}" if np.isfinite(x) else "无"


def fp(x, nd=0, sign=True) -> str:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return "无"
    if not np.isfinite(x):
        return "无"
    return f"{x * 100:+.{nd}f}%" if sign else f"{x * 100:.{nd}f}%"


def fd(x) -> str:
    return "无" if x is None or (not isinstance(x, str) and pd.isna(x)) else str(pd.Timestamp(x).date())


def word(x: float, hi="高于", lo="低于") -> str:
    return hi if x >= 0 else lo


def peer_high_text(PP: pd.DataFrame) -> str:
    parts = []
    for m in ["ev_sales", "ev_ebitda", "pe_adj"]:
        x = PP[(PP["metric"] == m) & PP["pct_10y"].notna()]
        n_hi = int((x["pct_10y"] >= P["hist_rule_pct"]).sum())
        parts.append(f"{MLAB[m]} {n_hi}/{len(x)} 家")
    return (f"有 10 年历史的 {PP['ticker'].nunique()} 家同业中，当前倍数处在各自 10 年 {P['hist_rule_pct']:.0f} 分位以上的："
            + "，".join(parts) + "（明细见 peer_history_position.csv 与 §5）。")


def render(r: dict) -> str:
    C, HS, PC, RS, CY, CK, R, SV, peers = (r[k] for k in ["C", "HS", "PC", "RS", "CY", "CK", "R", "SV", "peers"])
    c = C.set_index("ticker")
    L = []
    a = L.append
    a(f"# ENTG、FORM 倍数与聚焦同业复核（{ASOF_D} 收盘）")
    a("")
    a("由 `src/cc14/sell/recheck/multiples.py` 生成，数字全部来自脚本与同目录 CSV。研究用途，不下单。"
      "原判定见 `research/cc14/sell/valuation/VALUATION.md`（SPEC v0.2 §2：两只都是“合理”，FORM 在边界名单上）。")
    a("")
    a("## 0. 结论")
    a("")
    for t in TARGETS:
        rr, hs = R[t], HS[HS["ticker"] == t].set_index("metric")
        cy = CY[CY["ticker"] == t].set_index("item")
        pc = PC[(PC["target"] == t) & (PC["variant"] == "全组")].set_index("metric")
        pcc = PC[(PC["target"] == t) & (PC["variant"] == "核心")].set_index("metric")
        pct = PC[(PC["target"] == t) & (PC["variant"] == "去低谷")].set_index("metric")
        rs = RS[(RS["target"] == t) & (RS["variant"] == "有历史的全部同业")].set_index("metric")
        sv = SV[SV["ticker"] == t]
        a(f"**{t}：倍数视角{rr['verdict']}**（相对自身历史：{rr['own']}；相对聚焦同业的增长调整：{rr['peer']}；"
          f"今天对同业的溢价与本股 10 年常态相比：{rr['rel_hist']}）。")
        a("")
        hi = "、".join(MLAB[m] for m in rr["hist_high"]) or "无"
        a(f"- 自身历史：EV/Sales、EV/EBITDA、调整后 P/E、P/FCF 四项中，{rr['n_hist_high']} 项同时处在 5 年与 10 年的 80 分位以上（{hi}）。"
          + "；".join(f"{MLAB[m]} {fx(hs.loc[m, 'current'])}，10 年 {fx(hs.loc[m, 'pct_10y'], 0)} 分位、中位数 {fx(hs.loc[m, 'median_10y'])}，"
                     f"2021 年高点 {fx(hs.loc[m, 'peak2021'])}（现值{word(hs.loc[m, 'cur_vs_peak2021'])}高点 {fp(abs(hs.loc[m, 'cur_vs_peak2021']), sign=False)}）"
                     for m in ["ev_sales", "ev_ebitda", "pe_adj", "p_fcf"]) + "。")
        fw = hs.loc["pe_fwd_realized"]
        a(f"- NTM P/E {fx(c.loc[t, 'pe_ntm'])}；同一只股票过去 10 年“事后实现的前瞻 P/E”（股价 ÷ 其后四季实际调整后 EPS）中位数 {fx(fw['median_10y'])}，"
          f"现值处 {fx(fw['pct_10y'], 0)} 分位，5 年中位数 {fx(fw['median_5y'])}，2021 年高点 {fx(fw['peak2021'])}。")
        om, eps = cy.loc["op_margin"], cy.loc["eps_adj_ttm"]
        rv = cy.loc["rev"]
        a(f"- 周期位置：TTM 营业利润率 {fp(om['current'], 1, False)}，处 10 年 {fx(om['pct_10y'], 0)} 分位（中位数 {fp(om['median_10y'], 1, False)}，"
          f"最高 {fp(om['max_10y'], 1, False)}，{fd(om['max_end'])}）；TTM 调整后 EPS {fx(eps['current'], 2)}，"
          f"{word(eps['cur_vs_prior_max'])}此前最高 {fx(eps['prior_max'], 2)}（{fd(eps['prior_max_end'])}）{fp(abs(eps['cur_vs_prior_max']), sign=False)}；"
          f"TTM 营收{word(rv['cur_vs_prior_max'])}此前最高 {fp(abs(rv['cur_vs_prior_max']), sign=False)}。"
          + ("今天的高倍数建立在创纪录的盈利上，不是低谷盈利把倍数抬高。" if eps["cur_vs_prior_max"] > 0 else
             "盈利还在上一轮高点之下，倍数有一部分是盈利未复原造成的；按此前最高盈利重算，"
             f"调整后 P/E 为 {fx(cy.loc['pe_adj_at_prior_peak_eps', 'current'])}，仍{word(cy.loc['pe_adj_at_prior_peak_eps', 'vs_median_10y'])}"
             f" 10 年中位数 {fp(abs(cy.loc['pe_adj_at_prior_peak_eps', 'vs_median_10y']), sign=False)}。"))
        g_base = c.loc[t, "eps_prev_fy"] / eps["prior_max"] - 1
        a(f"- 增速的起点：两年 EPS 增速 {fp(c.loc[t, 'eps_cagr_2y'])} 从上一完整财年的调整后 EPS {fx(c.loc[t, 'eps_prev_fy'], 2)} 算起，"
          f"该值{word(g_base)}此前最高的 TTM 调整后 EPS（{fx(eps['prior_max'], 2)}）{fp(abs(g_base), sign=False)}；"
          f"NTM 调整后 EPS {fx(c.loc[t, 'eps_ntm'], 2)}，{word(c.loc[t, 'eps_ntm'] / eps['prior_max'] - 1)}此前最高 "
          f"{fp(abs(c.loc[t, 'eps_ntm'] / eps['prior_max'] - 1), sign=False)}。低基数抬高了两年增速，PEG 因此被压低。" if g_base < -0.15 else
          f"- 增速的起点：两年 EPS 增速 {fp(c.loc[t, 'eps_cagr_2y'])} 从上一完整财年的调整后 EPS {fx(c.loc[t, 'eps_prev_fy'], 2)} 算起，"
          f"该值{word(g_base)}此前最高的 TTM 调整后 EPS（{fx(eps['prior_max'], 2)}）{fp(abs(g_base), sign=False)}；NTM 调整后 EPS {fx(c.loc[t, 'eps_ntm'], 2)}。")
        pdt = PC[(PC["target"] == t) & (PC["variant"] == "核心去低谷")].set_index("metric")
        vp = variant_peers(C, t)
        near = lambda g: "".join(f"{MLAB[m]}的溢价 {fp(v)} 距 {P['peer_premium']:.0%} 的门槛不到 5 个百分点。"  # noqa: E731
                                 for m, v in g.items() if np.isfinite(v) and abs(v - P["peer_premium"]) < 0.05)
        a(f"- 聚焦同业（全组 {len(GROUPS[t])} 家：{' '.join(GROUPS[t])}）：NTM P/E {fp(pc.loc['pe_ntm', 'premium'])}，"
          f"EV/NTM 营收 {fp(pc.loc['ev_sales_ntm', 'premium'])}，EV/EBITDA {fp(pc.loc['ev_ebitda', 'premium'])}，P/FCF {fp(pc.loc['p_fcf', 'premium'])}；"
          f"增长调整后 PEG {fp(pc.loc['peg', 'premium'])}，EV/NTM 营收 ÷ 营收增速 {fp(pc.loc['ev_sales_ntm_per_g', 'premium'])}"
          f"（正数为溢价）。{near(rr['g_adj'])}")
        a(f"- 去掉盈利处在低谷的同业（{trough_text(C, GROUPS[t])}）后，余下 {len(vp['去低谷'])} 家（{' '.join(vp['去低谷'])}）："
          f"NTM P/E {fp(pct.loc['pe_ntm', 'premium'])}，PEG {fp(pct.loc['peg', 'premium'])}，"
          f"EV/NTM 营收 ÷ 营收增速 {fp(pct.loc['ev_sales_ntm_per_g', 'premium'])}。{near(rr['g_adj_detrough'])}"
          f"{CORE_LAB[t]}并去掉低谷同业，余下 {len(vp['核心去低谷'])} 家（{' '.join(vp['核心去低谷'])}）：NTM P/E {fp(pdt.loc['pe_ntm', 'premium'])}，"
          f"PEG {fp(pdt.loc['peg', 'premium'])}，EV/NTM 营收 ÷ 营收增速 {fp(pdt.loc['ev_sales_ntm_per_g', 'premium'])}。"
          "未去低谷的核心组含低基数反弹的同业，其增长调整中位数失真，只在 §4 列示，不作结论依据。")
        drv = rr["drivers"]
        dtxt = "；".join(f"{lab}：{('、'.join(MLAB[m] for m in drv[var]) or '无')}"
                        for var, lab in [("全组", "全组"), ("去低谷", "去低谷"), ("核心去低谷", "核心去低谷")])
        g_line = (f"- 增长调整溢价超过 {P['peer_premium']:.0%} 的指标，{dtxt}。")
        if drv["去低谷"] == ["ev_sales_ntm_per_g"]:
            peers_g = "，".join(f"{p} {fp(c.loc[p, 'rev_growth_ntm'], 0, False)}" for p in vp["去低谷"])
            eq = [p for p in vp["去低谷"] if c.loc[p, "rev_growth_ntm"] >= 2 * c.loc[t, "rev_growth_ntm"]]
            g_line += (f"去掉低谷同业后只剩“EV/NTM 营收 ÷ 营收增速”一项；它以一年营收增速作分母，{t} 为 {fp(c.loc[t, 'rev_growth_ntm'], 0, False)}，"
                       f"去低谷同业为 {peers_g}" + (f"，其中 {' '.join(eq)} 的增速是 {t} 的两倍以上，处在周期上行段，这一项的溢价有一部分是分母的周期差"
                                                  if eq else "") + "。")
        a(g_line)
        if t in CLOSEST:
            q = CLOSEST[t]
            a(f"- 业务最接近的同业 {q}（{PEER_INFO[q][0]}）：NTM 营收增速 {fp(c.loc[q, 'rev_growth_ntm'], 1, False)}（{t} {fp(c.loc[t, 'rev_growth_ntm'], 1, False)}），"
              f"毛利率 {fp(c.loc[q, 'gross_margin'], 1, False)}（{t} {fp(c.loc[t, 'gross_margin'], 1, False)}）；{t} 对它的 NTM P/E 溢价 {fp(c.loc[t, 'pe_ntm'] / c.loc[q, 'pe_ntm'] - 1)}，"
              f"PEG 溢价 {fp(c.loc[t, 'peg'] / c.loc[q, 'peg'] - 1)}，EV/NTM 营收 ÷ 营收增速溢价 {fp(c.loc[t, 'ev_sales_ntm_per_g'] / c.loc[q, 'ev_sales_ntm_per_g'] - 1)}。"
              f"PEG 接近是因为两年 EPS 增速 {t} {fp(c.loc[t, 'eps_cagr_2y'])}（起点为此前最高的 {fp(c.loc[t, 'eps_base_vs_peak'], 0, False)}）高于 {q} {fp(c.loc[q, 'eps_cagr_2y'])}；"
              f"按营收看，两者增速相近而 {t} 的 EV/NTM 营收高 {fp(c.loc[t, 'ev_sales_ntm'] / c.loc[q, 'ev_sales_ntm'] - 1, sign=False)}"
              f"（{q} 上市不足一年，没有历史可比）。")
        rh = rr["rel_hist_detail"]
        a(f"- 相对同业溢价的历史（§5，本股倍数 ÷ 有历史同业的中位数，10 年周度）：" + "；".join(
            f"{var}（{RS[(RS['target'] == t) & (RS['variant'] == var)]['peers_history'].iloc[0]}）"
            + "，".join(f"{MLAB[m]} 现 {fx(v[m]['ratio'], 2)}，10 年中位 {fx(v[m]['median_10y'], 2)}，{fx(v[m]['pct_10y'], 0)} 分位" for m in REL_METRICS)
            for var, v in rh.items()) + "。"
          + {"低于往常": "每个同业口径下，三个比值中至少两个低于本股 10 年中位比值：今天对同业的溢价低于往常。",
             "处在历史高位": "每个同业口径下，三个比值中至少两个处在 10 年 80 分位以上：今天对同业的溢价也处在历史高位。"}.get(
              rr["rel_hist"], "各口径之间不一致，或与往常相当。"))
        orig = sv[sv["is_original"]].iloc[0]
        flips = sv[(sv["verdict"] != orig["verdict"])]
        single = flips[(flips["v2_variant"].str.startswith("原表")) | (flips["v1_variant"].str.startswith("原表"))]
        txt = f"- 对原判定：SPEC 原规则下仍为“{orig['verdict']}”（V1 至 V4 中贵 {int(orig['n_exp'])} 项）。"
        if len(single):
            txt += ("只改一处就变为“" + single["verdict"].iloc[0] + "”的改法："
                    + "；".join(sorted({(x.v1_variant if not x.v1_variant.startswith('原表') else x.v2_variant) for x in single.itertuples()})) + "。")
        else:
            txt += "单改 V1（窗口或 P/E 口径）或单改 V2（聚焦同业）都不改变结论。"
        if len(flips) > len(single):
            txt += f"V1 与 V2 同时改时，{len(flips) - len(single)} 个组合变为“{flips['verdict'].iloc[0]}”。"
        a(txt + f"全部 {len(sv) - 1} 个变体组合见 §7。")
        a("")
    own_hi = [t for t in TARGETS if R[t]["own"] == "贵"]
    a("对“ENTG、FORM 也偏贵”这一判断：" + (
        f"相对各自过去 5 年与 10 年的倍数，{('、'.join(own_hi))} 都处在高位，按此前最好的盈利重算后仍高于 10 年中位数，高倍数不能用低谷盈利解释，这一层面上判断成立。" if own_hi else
        "相对各自历史，倍数没有处在高位，这一层面上判断不成立。")
      + "相对聚焦同业：" + "；".join(f"{t} 增长调整结论为“{R[t]['peer']}”，今天对同业的溢价与本股 10 年常态相比{R[t]['rel_hist']}" for t in TARGETS)
      + "。" + "".join(
          f"{t} 的倍数视角标签取决于是否保留低谷同业：全组“{R[t]['verdict_full']}”，去低谷“{R[t]['verdict_detrough']}”"
          f"（全组下条件 (2) 只靠“{('、'.join(MLAB[m] for m in R[t]['drivers']['全组']) or '无')}”成立）。"
          for t in TARGETS if R[t]["verdict_full"] != R[t]["verdict_detrough"])
      + "".join(
          f"{t} 在全组与去低谷两种口径下都是“{R[t]['verdict_full']}”，但同业层面的“贵”在去低谷后只剩"
          f"“{('、'.join(MLAB[m] for m in R[t]['drivers']['去低谷']) or '无')}”一项，且今天对同业的溢价{R[t]['rel_hist']}，同业证据弱于自身历史证据。"
          for t in TARGETS if R[t]["verdict_full"] == R[t]["verdict_detrough"] and R[t]["peer_full"] != R[t]["peer_detrough"])
      + peer_high_text(r["PP"]) + "“相对同业不贵”不能当作“绝对不贵”的证据。")
    a("")
    same = all(R[t]["norm_hi"] == R[t]["norm_hi_gaap"] for t in TARGETS)
    a("判读规则（本报告自定，不是 SPEC 规则；在看到各项汇总之前写定，条件 (3) 起初用“按 10 年中位 GAAP 净利率重算的 P/E”，"
      "因 ENTG 的 GAAP 净利率受 2022 年并购 CMC 后的摊销与利息压低，改为下述口径，"
      + ("两种口径下条件 (3) 的结果相同" if same else "两种口径下条件 (3) 的结果不同，见 run_manifest.json 的 readings") + "）：倍数视角“支持偏贵”须同时满足三条：(1) EV/Sales、EV/EBITDA、调整后 P/E、P/FCF 中至少两项"
      f"同时 ≥ 5 年与 10 年的 {P['hist_rule_pct']:.0f} 分位；(2) 对聚焦同业中位数，PEG 或“EV/NTM 营收 ÷ 营收增速”至少一项溢价超过 {P['peer_premium']:.0%}；"
      "(3) 按此前最高的调整后 EPS 重算的 P/E、按 10 年最高 EBITDA 利润率重算的 EV/EBITDA，都高于本股 10 年中位数（排除“低谷盈利抬高倍数”）。"
      "(1) 不满足或两项增长调整溢价都 ≤ 0 时记“不支持偏贵”，其余“部分支持”。“相对自身历史”看 (1) 与 (3)；“相对聚焦同业”要两项增长调整指标同向超过 ±25% 才记贵或便宜。"
      f"条件 (2) 与同业结论分别按全组与去低谷两种同业口径计算，两者不同时并列写出，不合并成一个标签。低谷同业的定义：{TROUGH_RULE}。")
    a("")
    if ASOF_D == "2026-10-02":      # 10-02 那一期的修订说明；其后各期见 git 历史
      a("复核修订（2026-10-04，评审意见）：前一版只按全组判条件 (2)，低谷同业只按 TTM 调整后 P/E 剔除（漏掉 UCTT 这类两年 EPS 增速极高、"
      "PEG 被低基数压低的同业），并把未去低谷的核心组 PEG 溢价写进结论；本版改为上述两口径并列，加入按增速与基数的低谷判别，"
      "并在结论里写出对同业溢价的历史位置。前一版标签为 ENTG“支持偏贵”（同业：贵）、FORM“支持偏贵”（同业：不一致或持平）。")
      a("")
    # §1
    a("## 1. 口径与同业")
    a("")
    a(f"- 时点 {ASOF_D} 收盘；价格与 {ASOF_S} 期权链同源（ENTG {F.SD.close_raw('ENTG'):.2f}、FORM {F.SD.close_raw('FORM'):.2f}，与 snapshot.csv 一致）。EV = 市值 + 债务 − 现金 − 短期投资 + 少数股东权益，"
      "不含经营租赁，长期投资不扣。历史每周取样（W-FRI），只用申报日不晚于取样日的 SEC 数据，与 V1 同法（§8 对账：5 年分位与 lenses.csv 完全一致）。")
    a("- EBITDA 为 GAAP 营业利润加折旧摊销。ENTG 自 2024 年起在 DepreciationDepletionAndAmortization 标签下只报折旧，本复核改取“折旧 + 无形资产摊销”，"
      f"TTM EBITDA {fx(c.loc['ENTG', 'ebitda'] / 1e6, 0)} 百万美元，比 snapshot.csv 的 ttm_ebitda 高 "
      f"{fp(CK[(CK['check'] == '对 snapshot.csv') & (CK['ticker'] == 'ENTG') & (CK['item'] == 'ebitda')]['rel_diff'].iloc[0], sign=False)}"
      "（原估值的 V2 用毛利率、V3 用 FCF 利润率，不受影响）。")
    a("- 调整后 EPS 取 yfinance earnings_dates 的 Reported EPS（各公司公布的非 GAAP 口径），按公布时间点一致；NTM EPS 与营收为 yfinance 一致预期，"
      "按当前财年剩余天数混合两个财年（与 fundamentals.ntm_blend 同法）。PEG = NTM P/E ÷（两年 EPS 复合增速 × 100），增速由上一完整财年实际 EPS 到下一财年预期。")
    a("- NTM 倍数没有免费的时点一致历史，历史部分只比较 TTM 倍数；“事后实现的前瞻 P/E”含后见之明，只作 NTM P/E 的参照。")
    a("")
    a("| 代码 | 公司 | 组 | 选入理由 | 进入历史 |")
    a("|---|---|---|---|---|")
    for x in peers.itertuples():
        a(f"| {x.ticker} | {x.name} | {x.groups.replace(',', '、')} | {x.reason} | {'是' if x.in_history else '否：' + x.history_note}"
          f"{'（' + x.history_note + '）' if x.in_history and x.history_note else ''} |")
    a("")
    a("未选入：ASML、TEL、Advantest、Technoprobe、Merck KGaA、Resonac 等非美国上市或无 SEC 申报的公司（探针卡同业 Technoprobe、MJC 都不在美国上市）；"
      "AEIS、ACLS、VECO、KLIC 等设备与子系统公司与两只的业务重合度低于上表。")
    a("")
    # §2
    a(f"## 2. 当前倍数（{ASOF_D}）")
    a("")
    cols = ["ev_sales", "ev_sales_ntm", "ev_ebitda", "pe_gaap", "pe_adj", "pe_ntm", "p_fcf", "peg", "rev_growth_ntm", "eps_cagr_2y", "op_margin"]
    a("| 代码 | 组 | 市值（十亿） | EV/Sales TTM | EV/Sales NTM | EV/EBITDA | P/E GAAP | P/E 调整后 | P/E NTM | P/FCF | PEG | NTM 营收增速 | 两年 EPS 增速 | 营业利润率 |")
    a("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    order = ["FORM"] + GROUPS["FORM"] + ["ENTG"] + [p for p in GROUPS["ENTG"] if p != "KLAC"]
    for t in order:
        x = c.loc[t]
        grp = "目标" if t in TARGETS else ("FORM 组" if t in GROUPS["FORM"] and t not in GROUPS["ENTG"] else
                                           "ENTG 组" if t not in GROUPS["FORM"] else "两组")
        a(f"| {'**' + t + '**' if t in TARGETS else t} | {grp} | {fx(x['mktcap'] / 1e9, 1)} | "
          + " | ".join(fx(x[k]) if k not in ("rev_growth_ntm", "eps_cagr_2y", "op_margin") else fp(x[k], 0, k != "op_margin") for k in cols) + " |")
        if t in ("AEHR",):
            pass
    for t in TARGETS:
        for var in ("全组", "核心"):
            pc = PC[(PC["target"] == t) & (PC["variant"] == var)].set_index("metric")
            a(f"| {t} 同业中位数（{var}） |  |  | " + " | ".join(
                fx(pc.loc[k, "peer_median"]) if k not in ("rev_growth_ntm", "eps_cagr_2y", "op_margin") else fp(pc.loc[k, "peer_median"], 0, k != "op_margin")
                for k in cols) + " |")
    a("")
    a("“无”：分母（盈利、FCF 或增速）不为正。" + "；".join(f"{t}：{c.loc[t, 'fallback_note']}" for t in ALL if c.loc[t, "fallback_note"]) + "。"
      + f"盈利处在低谷的同业（{TROUGH_RULE}）："
      + "；".join(f"{t} 组 {trough_text(C, GROUPS[t])}" for t in TARGETS)
      + "。它们的 TTM 倍数与增速（低基数）没有比较意义，§4 另列去掉它们的中位数。"
      + "此前最高 TTM 调整后 EPS 截至上一完整财年第四季公布，逐家见 current_multiples.csv 的 eps_prior_peak 与 eps_base_vs_peak。")
    a("")
    # §3
    a("## 3. 本股历史（时点一致，周度）")
    a("")
    for t in TARGETS:
        hs = HS[HS["ticker"] == t].set_index("metric")
        a(f"### {t}")
        a("")
        a("| 指标 | 现值 | 5 年分位 | 5 年中位数 | 10 年分位 | 10 年中位数 | 10 年 80 分位 | 10 年最高 | 2021 年高点（日期） | 现值相对 2021 高点 |")
        a("|---|---|---|---|---|---|---|---|---|---|")
        for m in METRICS + ["pe_fwd_realized"] + MARGINS:
            x = hs.loc[m]
            isg = m in MARGINS
            f_ = (lambda v: fp(v, 1, False)) if isg else fx
            a(f"| {GLAB.get(m, MLAB.get(m))} | {f_(x['current'])} | {fx(x['pct_5y'], 0)} | {f_(x['median_5y'])} | {fx(x['pct_10y'], 0)} | "
              f"{f_(x['median_10y'])} | {f_(x['p80_10y'])} | {f_(x['max_10y'])} | {f_(x['peak2021'])}（{fd(x['peak2021_date'])}） | {fp(x['cur_vs_peak2021'])} |")
        a("")
        a(f"10 年窗口首个有效周：EV/Sales {fd(hs.loc['ev_sales', 'first_10y'])}；P/E（GAAP）有效周占比 {fp(hs.loc['pe_gaap', 'valid_share_10y'], 0, False)}"
          f"（其余为 TTM 净利润 ≤ 0 或数据缺失）。事后实现的前瞻 P/E 的“现值”是 NTM P/E（一致预期），其历史只到约一年前。")
        a("")
    # §4
    a("## 4. 聚焦同业的溢价")
    a("")
    for t in TARGETS:
        a(f"### {t}")
        a("")
        vp = variant_peers(C, t)
        a(f"核心组：{CORE_LAB[t]}，{' '.join(CORE[t])}；去低谷：全组去掉 {' '.join(trough_peers(C, GROUPS[t])) or '无'}；"
          f"核心去低谷：{' '.join(vp['核心去低谷'])}。核心组含低谷同业，其增长调整中位数被低基数压低，只作列示。")
        a("")
        a("| 指标 | 本股 | 全组中位数（家数） | 溢价 | 更高的同业家数 | 核心组中位数（家数） | 溢价 | 去低谷中位数（家数） | 溢价 | 核心去低谷中位数（家数） | 溢价 |")
        a("|---|---|---|---|---|---|---|---|---|---|---|")
        for m in COMPARE:
            x = PC[(PC["target"] == t) & (PC["variant"] == "全组") & (PC["metric"] == m)].iloc[0]
            y = PC[(PC["target"] == t) & (PC["variant"] == "核心") & (PC["metric"] == m)].iloc[0]
            z = PC[(PC["target"] == t) & (PC["variant"] == "去低谷") & (PC["metric"] == m)].iloc[0]
            w = PC[(PC["target"] == t) & (PC["variant"] == "核心去低谷") & (PC["metric"] == m)].iloc[0]
            nd = 2 if m in ("peg", "ev_sales_ntm_per_g") else 1
            a(f"| {MLAB[m]} | {fx(x['target_value'], 2 if m in ('peg', 'ev_sales_ntm_per_g') else 1)} | "
              f"{fx(x['peer_median'], 2 if m in ('peg', 'ev_sales_ntm_per_g') else 1)}（{x['peer_n']}） | {fp(x['premium'])} | {x['n_peers_higher']} / {x['peer_n']} | "
              f"{fx(y['peer_median'], nd)}（{y['peer_n']}） | {fp(y['premium'])} | {fx(z['peer_median'], nd)}（{z['peer_n']}） | {fp(z['premium'])} | "
              f"{fx(w['peer_median'], nd)}（{w['peer_n']}） | {fp(w['premium'])} |")
        for m in CONTEXT:
            x = PC[(PC["target"] == t) & (PC["variant"] == "全组") & (PC["metric"] == m)].iloc[0]
            y = PC[(PC["target"] == t) & (PC["variant"] == "核心") & (PC["metric"] == m)].iloc[0]
            z = PC[(PC["target"] == t) & (PC["variant"] == "去低谷") & (PC["metric"] == m)].iloc[0]
            w = PC[(PC["target"] == t) & (PC["variant"] == "核心去低谷") & (PC["metric"] == m)].iloc[0]
            lab = {"rev_growth_ntm": "NTM 营收增速", "eps_cagr_2y": "两年 EPS 增速", **GLAB}[m]
            a(f"| {lab} | {fp(x['target_value'], 0, False)} | {fp(x['peer_median'], 0, False)}（{x['peer_n']}） | {fx(x['diff_pp'], 0)} 个百分点 | "
              f"{x['n_peers_higher']} / {x['peer_n']} | {fp(y['peer_median'], 0, False)}（{y['peer_n']}） | {fx(y['diff_pp'], 0)} 个百分点 | "
              f"{fp(z['peer_median'], 0, False)}（{z['peer_n']}） | {fx(z['diff_pp'], 0)} 个百分点 | "
              f"{fp(w['peer_median'], 0, False)}（{w['peer_n']}） | {fx(w['diff_pp'], 0)} 个百分点 |")
        a("")
    # §5
    a("## 5. 相对同业溢价的历史")
    a("")
    a("每周：本股倍数 ÷ 有历史的同业（至少 3 家有效）的中位数。比值的分位低，说明相对溢价比往常小。")
    a("")
    a("| 代码 | 同业口径 | 指标 | 同业（有历史） | 现值比 | 5 年分位 | 5 年中位数 | 10 年分位 | 10 年中位数 | 2021 年最高 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for x in RS.itertuples():
        a(f"| {x.target} | {x.variant} | {MLAB[x.metric]} | {x.peers_history} | {fx(x.current_ratio, 2)} | {fx(x.pct_5y, 0)} | {fx(x.median_5y, 2)} | "
          f"{fx(x.pct_10y, 0)} | {fx(x.median_10y, 2)} | {fx(x.peak2021, 2)} |")
    a("")
    # §6
    a("## 6. 周期位置与正常化倍数")
    a("")
    a("季度 TTM（最新版本数据），10 年约 40 个季度。")
    a("")
    a("| 代码 | 项目 | 现值 | 10 年分位 | 10 年中位数 | 10 年最高（期末） | 2021 至 2022 最高（期末） | 现值相对此前最高 |")
    a("|---|---|---|---|---|---|---|---|")
    for x in CY[CY["item"].isin(MARGINS + ["rev", "eps_adj_ttm"])].itertuples():
        f_ = (lambda v: fp(v, 1, False)) if x.item in MARGINS else ((lambda v: fx(v / 1e9, 2)) if x.item == "rev" else (lambda v: fx(v, 2)))
        lab = GLAB.get(x.item, {"rev": "TTM 营收（十亿美元）", "eps_adj_ttm": "TTM 调整后 EPS"}.get(x.item))
        a(f"| {x.ticker} | {lab} | {f_(x.current)} | {fx(x.pct_10y, 0)} | {f_(x.median_10y)} | {f_(x.max_10y)}（{fd(x.max_end)}） | "
          f"{f_(x.peak_2021_22)}（{fd(x.peak_2021_22_end)}） | {fp(x.cur_vs_prior_max)} |")
    a("")
    cn = CK[CK["check"].str.startswith("周期注记")]
    ent = cn[(cn["ticker"] == "ENTG") & (cn["mine"] > 0)]
    frm = cn[(cn["ticker"] == "FORM") & (cn["mine"].abs() > 1e7)]
    a("注：ENTG 的营收高点（2023 年年中）含其后出售的业务，SEC 现金流量表的出售业务所得（扣除转出现金）："
      + "；".join(f"{x.item.split('财年 ')[1][:4]} 财年 {fx(x.mine / 1e6, 0)} 百万美元" for x in ent.itertuples())
      + "，所以“营收低于此前最高”不全是周期下行。FORM 的处置资产收益计入营业利润："
      + "；".join(f"{x.item.split('财年 ')[1][:4]} 财年 {fx(x.mine / 1e6, 1)} 百万美元" for x in frm.itertuples())
      + "，它抬高了 2024 年前后的 TTM 营业利润率与 EBITDA 利润率最高值，按最高利润率正常化的 FORM 倍数因此偏低（结论方向不变）。")
    a("")
    a("| 代码 | 正常化倍数 | 算法 | 数值 | 对照：本股 10 年中位数 | 相对 10 年中位数 | 在 10 年历史中的分位 |")
    a("|---|---|---|---|---|---|---|")
    for x in CY[CY["how"].notna()].itertuples():
        a(f"| {x.ticker} | {NLAB[x.item]} | {x.how} | {fx(x.current)} | {fx(x.compare_median_10y)}（{MLAB[x.compare_metric]}） | {fp(x.vs_median_10y)} | {fx(x.pct_in_10y_hist, 0)} |")
    a("")
    # §7
    a("## 7. 对原估值判定的含义（变体，不是 SPEC 规则）")
    a("")
    a("V1 按 SPEC 的单项规则（分位 ≥ 80 且高于中位数 50% 以上，两项都满足才“贵”）只改窗口或 P/E 口径；V2 改为对聚焦同业中位数的 ln(EV/NTM 营收) 差，阈值仍为 ±0.30；"
      "V3、V4、V5 取原表（composite.csv）。")
    a("")
    a("| 代码 | V1 变体 | V1（EV/Sales，P/E） | V2 变体 | V2（统计量） | V3 | V4 | V5 | 贵的项数 | 综合 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for x in SV.itertuples():
        a(f"| {x.ticker} | {x.v1_variant} | {x.V1}（{x.v1_evs}，{x.v1_pe}） | {x.v2_variant} | {x.V2}（{fx(x.v2_stat, 2)}） | {x.V3} | {x.V4} | {x.V5} | {x.n_exp} | "
          f"{'**' + x.verdict + '**' if x.verdict != x.original_verdict else x.verdict} |")
    a("")
    # §8
    a("## 8. 对账与数据说明")
    a("")
    s_ = CK[CK["check"] == "对 snapshot.csv"]
    s_ = s_[s_["item"] != "ebitda"]
    a(f"- 对 snapshot.csv（ENTG、FORM 的价格、市值、EV、TTM 营收、净利润、营业利润、FCF、EV/Sales、P/E、NTM 倍数）：最大相对差 {fp(s_['rel_diff'].abs().max(), 4, False)}。")
    l_ = CK[CK["check"].str.contains("lenses")]
    a(f"- 5 年窗口按 V1 同法复算的 EV/Sales 与 P/E 分位、中位数：与 lenses.csv 的最大差 {fx(l_['rel_diff'].abs().max(), 6)}（分位点或相对差）。")
    p_ = CK[CK["check"] == "日线 close_raw 对刷新目录"]
    a(f"- 本次 yfinance 日线换算的实际成交价与刷新目录 close_raw（ENTG、FORM、AMAT、LRCX、KLAC，10 年）：最大相对差 {fp(p_['rel_diff'].max(), 4, False)}。")
    e_ = CK[CK["check"].str.startswith("一致预期")]
    a(f"- 一致预期 EPS：本次抓取与 10-03 存档（{len(e_['ticker'].unique())} 只）的最大相对差 {fp(e_['rel_diff'].abs().max(), 2, False)}。")
    o = r["onto"]
    y_ = CK[(CK["check"] == "对 yfinance info") & (CK["item"] == "mktcap")]
    big = y_[y_["rel_diff"].abs() > 0.02]
    a(f"- 市值对 yfinance info：{len(y_)} 只中 {len(y_) - len(big)} 只相差不到 2%。" + "".join(
        f"{x.ticker} 相差 {fp(x.rel_diff, 1)}" for x in big.itertuples())
      + (f"：yfinance 的 sharesOutstanding（{c.loc['ONTO', 'yf_sharesOutstanding']:,.0f}）"
         + (f"恰好等于 ONTO {o['rg_date']} 8-K 所述购入的 Rigaku 股数，是 Yahoo 的数据错误；"
            if o.get("rg_shares") == float(c.loc["ONTO", "yf_sharesOutstanding"]) else "与 SEC 封面股数不符；")
         + f"本复核用 SEC 10-Q 封面股数 {c.loc['ONTO', 'shares']:,.0f}（申报日 {fd(c.loc['ONTO', 'shares_filed'])}）。"
         if "ONTO" in set(big["ticker"]) else ""))
    if o.get("cb_principal") and o.get("rg_price"):
        a(f"- ONTO 在资产负债表日之后（{o['rg_date']}）完成购入 Rigaku {o['rg_pct']:.0f}% 股权（{o['rg_shares']:,.0f} 股，总价约 {fx(o['rg_price'] / 1e8, 1)} 亿美元；"
          f"权益法投资，不并表）。6 月 30 日的现金含 {o['cb_date']} 发行的可转债募集款：本金 {fx(o['cb_principal'] / 1e8, 1)} 亿美元、票息 {o['cb_coupon']:.2f}%、"
          f"{o['cb_due']} 年到期" + (f"（已含初始购买人全额行使的 {fx(o['cb_option_included'] / 1e8, 1)} 亿美元追加额度）" if o.get("cb_option_included") else "")
          + (f"，同时用募集款中 {fx(o['bb_amount'] / 1e8, 2)} 亿美元按每股 {o['bb_price']:.2f} 美元回购 {o['bb_shares']:,.0f} 股" if o.get("bb_amount") else "")
          + f"（{o['cb_file']}；资产负债表上的债务账面值 {fx(c.loc['ONTO', 'debt'] / 1e8, 2)} 亿美元）。"
          "本复核的 EV 按 6 月 30 日资产负债表，相当于把其后用于 Rigaku 股权的现金当作现金扣除。")
    z_ = CK[CK["check"] == "历史周度：债务无标签的周"]
    zz = z_[(z_["mine"] > 0) | (z_["other"] > 0) | (z_["rel_diff"] > 0)]
    a("- 历史周度中某期末没有标准债务标签的周（季报常用自定义标签）：" + ("；".join(
        f"{x.ticker} 沿用 400 天内上一期债务 {int(x.rel_diff)} 周、按 0 计 {int(x.mine)} 周、取 yfinance {int(x.other)} 周（{x.note}）" for x in zz.itertuples())
                                    if len(zz) else "无") + "。")
    sp_ = CK[CK["check"].str.startswith("拆股")]
    a("- 拆股（yfinance 日线）：" + ("；".join(f"{x.ticker} {x.item}" for x in sp_.itertuples()) if len(sp_) else "无") + "。")
    dv = CK[CK["check"] == "营业利润推导公式验证"]
    if len(dv):
        a("- 营业利润推导（季度营业利润标签缺失过半的公司）：" + "；".join(
            f"{x.ticker} {r['notes'].get(x.ticker, '')}，同一公式在 {int(x.other)} 个已有营业利润的季度与申报值最大相对差 {fp(x.mine, 3, False)}"
            for x in dv.itertuples()) + "。")
    a("- 新增同业的 SEC 数据：" + "；".join(f"{x.ticker} {x.fill_notes}" for x in peers.itertuples() if x.fill_notes) + "。")
    a("")
    a("## 9. 局限")
    a("")
    a(f"- 同业样本小（FORM 组 {len(GROUPS['FORM'])} 家、ENTG 组 {len(GROUPS['ENTG'])} 家），中位数会被一两家的周期位置左右"
      f"（处在盈利低谷的：{'、'.join(trough_peers(C, GROUPS['FORM']) + [x for x in trough_peers(C, GROUPS['ENTG']) if x not in GROUPS['FORM']])}）；"
      "去低谷后 FORM 组只剩 " + f"{len(variant_peers(C, 'FORM')['去低谷'])} 家，ENTG 核心去低谷只剩 {len(variant_peers(C, 'ENTG')['核心去低谷'])} 家。")
    a("- 没有时点一致的 NTM 一致预期历史；NTM P/E 只能与事后实现的前瞻 P/E 比，后者假设投资者当时完全预见了其后一年的盈利。")
    a("- 调整后 EPS 是各公司自定的非 GAAP 口径，不同公司剔除的项目不同；GAAP 口径另列。")
    a("- 倍数视角只回答“贵不贵”，不回答“会不会跌”：同业整体倍数处于高位时，相对同业不贵不等于绝对不贵。")
    a("")
    return "\n".join(L)


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (np.floating, float)):
        return float(x) if np.isfinite(x) else None
    if isinstance(x, np.bool_):
        return bool(x)
    return x


def write_manifest(paths: dict, started: str, r: dict) -> None:
    yfd = r["yfd"]
    ins = [VAL / "fundamentals_long.csv", VAL / "snapshot.csv", LENSES, ROOT / "research/cc14/sell/valuation/composite.csv",
           REFRESH_PRICES] + sorted(p for p in PROJECT_YF.glob("*_earnings_estimate.csv") if p.name.split("_")[0] in ALL) \
        + sorted(p for p in yfd.iterdir() if p.is_file()) + sorted(p for p in RAW_SEC.rglob("*") if p.is_file())
    code = [Path(__file__).resolve(), ROOT / "src/cc14/sell/fundamentals.py", ROOT / "src/cc14/sell/valuation.py",
            ROOT / "src/cc14/sell/data.py", ROOT / "src/cc_overvalued/options/sec_client.py"]
    m = {"schema": "cc14-recheck-multiples-manifest/1", "script": "src/cc14/sell/recheck/multiples.py", "asof": str(ASOF.date()),
         "started_at_utc": started, "finished_at_utc": now_utc(), "python": sys.version.split()[0], "pandas": pd.__version__,
         "numpy": np.__version__, "targets": TARGETS, "groups": GROUPS, "core": CORE, "no_history": NO_HISTORY,
         "hist_start": {k: v[0] for k, v in HIST_START.items()}, "parameters": P, "yf_archive": rel(yfd),
         "sec_archive": rel(RAW_SEC), "yf_http_note": YF_NOTE,
         "sec_user_agent": "OptionsTradingStrategies research <email from config/sec_contact.local, redacted>",
         "readings": {t: _plain(r["R"][t]) for t in TARGETS}, "onto_8k": r["onto"],
         "trough_rule": TROUGH_RULE, "trough_peers": {t: trough_reasons(r["C"], GROUPS[t]) for t in TARGETS},
         "code": {rel(p): sha256(p) for p in code},
         "inputs": {rel(p): sha256(p) for p in ins if p.exists()},
         "outputs": {rel(p): sha256(p) for p in paths.values()}}
    (OUT / "run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def build() -> dict:
    started = now_utc()
    r = compute()
    OUT.mkdir(parents=True, exist_ok=True)
    paths = {k: OUT / f for k, f in [("peers", "peers.csv"), ("C", "current_multiples.csv"), ("PC", "peer_compare.csv"),
                                       ("H", "history_weekly.csv"), ("HS", "history_stats.csv"), ("RH", "relative_history.csv"),
                                       ("RS", "relative_stats.csv"), ("Q", "cycle_quarterly.csv"), ("CY", "cycle.csv"),
                                       ("SV", "spec_variants.csv"), ("PP", "peer_history_position.csv"), ("CK", "checks.csv"), ("new", "peer_fundamentals_long.csv")]}
    for k, p in paths.items():
        r[k].to_csv(p, index=False, float_format="%.10g")
    rep = OUT / "REPORT.md"
    rep.write_text(render(r), encoding="utf-8")
    paths["report"] = rep
    write_manifest(paths, started, r)
    for t in TARGETS:
        print(t, r["R"][t]["verdict"], r["R"][t]["own"], r["R"][t]["peer"])
    return r


# ================================================================== 入口
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "build"])
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        fetch_sec()
        fetch_yf()
        return 0
    build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
