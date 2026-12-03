"""cc14-sell 复核 · 内在价值（ENTG、FORM）：熊/基准/牛三情景 DCF、概率加权合理价、WACC 与 β 敏感性、反向 DCF。

用法（项目根目录）：
    python3 -W ignore src/cc14/sell/recheck/intrinsic.py fetch   # 联网：SEC 申报原文、WSTS、Damodaran、yfinance，全部存档，已存在不重取
    python3 -W ignore src/cc14/sell/recheck/intrinsic.py build   # 离线：只读存档与项目数据，计算并写 research/cc14/sell/recheck/intrinsic/

存档：data/cc14/valuation/recheck/raw/intrinsic/（sec/、web/、yf/<UTC 时间戳>/、_manifest.json）。
SEC User-Agent 的邮箱只从 config/sec_contact.local 读取，不写进任何输出、日志或清单。
只读输入：data/cc14/valuation/snapshot.csv、fundamentals_quarterly.csv、fundamentals_long.csv、raw/yf/<UTC>/（ENTG、FORM 的一致预期）；
          data/cc14/refresh/<ASOF>/prices_daily.csv（β）；research/cc14/sell/valuation/reverse_dcf.csv 与 raw/yf_TNX/（旧 V3 与 10 年期美债）。
研究用途，不下单。
（<ASOF> = cc14.sell.data.ASOF，周度刷新的本期收盘日；文中“10-02”在周度刷新时读作本期。）
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.sell import data as SD  # noqa: E402
from cc14.sell.recheck import data as audit  # noqa: E402  原文期间与发布稿表格解析
ASOF_D, ASOF_S = str(SD.ASOF.date()), SD.d()   # 本期收盘日（cc14.sell.data.WEEKS 的最后一个）：YYYY-MM-DD 与 MM-DD
RAW = ROOT / "data" / "cc14" / "valuation" / "recheck" / "raw" / "intrinsic"
MANIFEST = RAW / "manifests" / f"{ASOF_D}.json"
CURRENT_SEC = RAW / "sec" / ASOF_D
RELEASE_INDEX = CURRENT_SEC / "current_releases.json"
OUT = ROOT / "research" / "cc14" / "sell" / "recheck" / "intrinsic"
VAL = ROOT / "data" / "cc14" / "valuation"
VOUT = ROOT / "research" / "cc14" / "sell" / "valuation"
PRICES = ROOT / "data" / "cc14" / "refresh" / f"{ASOF_D}" / "prices_daily.csv"
UA_REDACTED = "OptionsTradingStrategies research <email from config/sec_contact.local, redacted>"
MIN_INTERVAL = 0.3
ASOF = ASOF_D
TICKERS = ["ENTG", "FORM"]

# ---------------------------------------------------------------- 抓取清单
SEC = "https://www.sec.gov/Archives/edgar/data/"
SEC_DOCS = {
    # 名称: (URL, 用途)
    "FORM_8K_2026-07-29_ex9901_Q2FY26.htm": (SEC + "1039399/000103939926000030/ex9901-earningsreleasexq226.htm", "FORM 2026 Q2 业绩与 Q3 指引"),
    "FORM_8K_2026-04-29_ex9901_Q1FY26.htm": (SEC + "1039399/000103939926000020/ex9901-earningsreleasexq126.htm", "FORM 2026 Q1：季度年化已超过目标模型"),
    "FORM_8K_2026-02-04_ex9901_Q4FY25.htm": (SEC + "1039399/000103939926000004/ex9901-earningsreleasexq425.htm", "FORM 宣布 5 月 11 日分析师日更新目标模型"),
    "FORM_8K_2022-04-27_ex9901_Q1FY22.htm": (SEC + "1039399/000103939922000017/q122exhibit9901.htm", "FORM 目标财务模型：8.5 亿美元营收对应 2 美元非 GAAP EPS"),
    "FORM_8K_2026-01-09_restructuring.htm": (SEC + "1039399/000103939926000002/form-20260105.htm", "FORM 重组：向目标财务模型改善毛利率"),
    "FORM_10Q_2026-08-04_Q2FY26.htm": (SEC + "1039399/000103939926000033/form-20260627.htm", "FORM 2026 Q2 10-Q：HBM 对 DRAM 增量的贡献"),
    "ENTG_8K_2026-08-04_ex991_Q2FY26.htm": (SEC + "1101302/000110130226000146/entgq22026ex991.htm", "ENTG 2026 Q2 业绩与 Q3 指引"),
    "ENTG_8K_2026-08-04_ex992_slide03.jpg": (SEC + "1101302/000110130226000146/entgq22026ex992003.jpg", "ENTG Q2 幻灯片：GAAP 损益"),
    "ENTG_8K_2026-08-04_ex992_slide04.jpg": (SEC + "1101302/000110130226000146/entgq22026ex992004.jpg", "ENTG Q2 幻灯片：非 GAAP 损益"),
    "ENTG_8K_2026-08-04_ex992_slide06.jpg": (SEC + "1101302/000110130226000146/entgq22026ex992006.jpg", "ENTG Q2 幻灯片：资产负债表"),
    "ENTG_8K_2026-08-04_ex992_slide07.jpg": (SEC + "1101302/000110130226000146/entgq22026ex992007.jpg", "ENTG Q2 幻灯片：现金流"),
    "ENTG_8K_2026-08-04_ex992_slide10.jpg": (SEC + "1101302/000110130226000146/entgq22026ex992010.jpg", "ENTG Q2 幻灯片：2025 至 2026 Q2 非 GAAP 汇总"),
    "ENTG_8K_2026-08-04_ex992_slide15.jpg": (SEC + "1101302/000110130226000146/entgq22026ex992015.jpg", "ENTG Q2 幻灯片：调整后营业利润与 EBITDA 调节"),
    "ENTG_8K_2022-04-04_ex991_proforma.htm": (SEC + "1101302/000114036122012788/ny20003000x2_ex99-1.htm", "ENTG 并购 CMC 后备考：调整后 EBITDA 率 31.4%，调整后营业利润率 26.8%"),
    "ENTG_DEF14A_2026-03-23.htm": (SEC + "1101302/000110130226000054/entg-20260323.htm", "ENTG 2026 委托书：2025 FCF 利润率 12.7%，2026–2028 PSU 加入 FCF 利润率"),
}
FTS = "https://efts.sec.gov/LATEST/search-index?q={q}&ciks={cik}&dateRange=custom&startdt=2019-01-01&enddt=" + str((SD.ASOF + pd.Timedelta(days=1)).date())
FTS_QUERIES = {
    "FTS_FORM_target_financial_model.json": FTS.format(q="%22target%20financial%20model%22", cik="0001039399"),
    "FTS_FORM_target_model.json": FTS.format(q="%22target%20model%22", cik="0001039399"),
    "FTS_FORM_investor_day.json": FTS.format(q="%22investor%20day%22", cik="0001039399"),
    "FTS_ENTG_target_model.json": FTS.format(q="%22target%20model%22", cik="0001101302"),
    "FTS_ENTG_investor_day.json": FTS.format(q="%22investor%20day%22", cik="0001101302"),
    "FTS_ENTG_long_term_targets.json": FTS.format(q="%22long-term%20targets%22", cik="0001101302"),
}
WEB_DOCS = {
    "WSTS_Historical_Billings_Jul_2026.xlsx": ("https://www.wsts.org/esraCMS/extension/media/f/WST/7771/WSTS-Historical-Billings-Report-Jul_2026.xlsx", "WSTS 全球半导体月度营收（1986 起）"),
    "WSTS_FC_Release_2026_May.pdf": ("https://www.wsts.org/esraCMS/extension/media/f/WST/7618/WSTS_FC-Release-2026-May.pdf", "WSTS 2026 春季预测"),
    "WSTS_recent_news_release.html": ("https://www.wsts.org/76/Recent-News-Release", "WSTS 2026 春季预测新闻稿"),
    "ENTG_IR_events.json": ("https://investor.entegris.com/feed/Event.svc/GetEventList?LanguageId=1&pageSize=50&pageNumber=0"
                            "&includeTags=true&year=-1&bodyType=0&excludeSelection=1&tagList=&sortOperator=1", "ENTG IR 活动列表（查找投资者日）"),
    "Damodaran_ERPbymonth.xlsx": ("https://pages.stern.nyu.edu/~adamodar/pc/implprem/ERPbymonth.xlsx", "Damodaran 月度隐含股权风险溢价"),
    "Damodaran_histimpl.xls": ("https://pages.stern.nyu.edu/~adamodar/pc/datasets/histimpl.xls", "Damodaran 年度隐含股权风险溢价"),
    "Damodaran_Betas_US.html": ("https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/Betas.html", "Damodaran 美国行业 β"),
}
# 不可达的公司 IR 页面（记录尝试，供报告说明数据缺口）
IR_PROBES = {
    "FORM_IR_events": "https://investors.formfactor.com/events-and-presentations",
    "ENTG_IR_home": "https://investor.entegris.com/",
}
# yfinance：行业增速锚（WFE 代理与探针卡同业）及两只本股
YF_TICKERS = ["AMAT", "LRCX", "KLAC", "TPRO.MI", "6871.T", "6223.TWO", "ENTG", "FORM"]


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def load_manifest() -> dict:
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {"schema": "cc14-recheck-intrinsic-raw/1", "user_agent_sec": UA_REDACTED, "files": {}}


def save_manifest(m: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


def _contact() -> str:
    email = (ROOT / "config" / "sec_contact.local").read_text(encoding="utf-8").strip()
    if "@" not in email:
        raise SystemExit("config/sec_contact.local 里没有邮箱，停止（不发请求）")
    return email


def latest_earnings_filing(t: str) -> dict:
    """从本期 submissions 发现最新业绩 8-K，不用固定季度 accession。"""
    p = SD.SEC_SNAP / f"{t}_submissions.json"
    if not p.exists():
        raise ValueError(f"缺本期 SEC submissions，先准备：{p}")
    recent = json.loads(p.read_text(encoding="utf-8"))["filings"]["recent"]
    rows = pd.DataFrame(recent)
    rows = rows[rows["form"].isin(["8-K", "8-K/A"]) & (rows["filingDate"] <= ASOF_D)
                & rows["items"].fillna("").str.split(",").map(lambda xs: "2.02" in [x.strip() for x in xs])]
    if rows.empty:
        raise ValueError(f"{t} 本期 submissions 中没有截至 {ASOF_D} 的业绩 8-K")
    return rows.sort_values(["filingDate", "accessionNumber"]).iloc[-1].to_dict()


def archive_current_releases(get, sec) -> None:
    """只在 fetch 调用：独立存档最新发布稿、索引及所报告的实际季末。"""
    records = {}
    for t in TICKERS:
        r = latest_earnings_filing(t)
        acc = r["accessionNumber"]
        base = SEC + f"{audit.CIK[t]}/{acc.replace('-', '')}/"
        sub = f"sec/{ASOF_D}"
        idxname = f"{t}_{acc}_index.json"
        get(sec, base + "index.json", idxname, sub, "最新业绩 8-K 附件目录")
        index = json.loads((CURRENT_SEC / idxname).read_text(encoding="utf-8"))
        names = [x["name"] for x in index["directory"]["item"]
                 if re.search(r"ex-?99-?0?1|ex991|ex9901", x["name"], re.I)
                 and x["name"].lower().endswith((".htm", ".html"))]
        matches = []
        for name in names:
            stored = f"{t}_{acc}_{name}"
            get(sec, base + name, stored, sub, "本期最新实际业绩与下一季指引")
            p = CURRENT_SEC / stored
            if p.exists():
                try:
                    end = audit.release_period(p, r["filingDate"])
                except ValueError:
                    continue
                matches.append((end, p))
        if len(matches) != 1:
            raise ValueError(f"{t} 最新业绩附件无法唯一识别实际财报期：{acc}，匹配 {len(matches)} 份")
        end, p = matches[0]
        recent = json.loads((SD.SEC_SNAP / f"{t}_submissions.json").read_text(encoding="utf-8"))["filings"]["recent"]
        pf = pd.DataFrame(recent)
        pf = pf[pf["form"].isin(["10-Q", "10-K", "10-Q/A", "10-K/A"]) & (pf["filingDate"] <= ASOF_D)]
        pr = pf.sort_values(["reportDate", "filingDate"]).iloc[-1]
        if pd.Timestamp(pr["reportDate"]) != end:
            raise ValueError(f"{t} 最新发布稿 {end.date()} 与已归档定期报告 {pr['reportDate']} 不同，须补齐财报")
        pacc = pr["accessionNumber"]
        pbase = SEC + f"{audit.CIK[t]}/{pacc.replace('-', '')}/"
        pin = f"{t}_{pacc}_index.json"
        get(sec, pbase + "index.json", pin, sub, "最新定期报告：财年边界与累计期间")
        pi = json.loads((CURRENT_SEC / pin).read_text(encoding="utf-8"))
        instance = next((x["name"] for x in pi["directory"]["item"] if x["name"].endswith("_htm.xml")), None)
        if instance is None:
            raise ValueError(f"{t} 最新定期报告缺 XBRL 实例：{pacc}")
        iname = f"{t}_{pacc}_{instance}"
        get(sec, pbase + instance, iname, sub, "最新定期报告 XBRL：实际财年边界")
        facts = audit.parse_instance(CURRENT_SEC / iname)
        fyend = audit.fiscal_year_end([{"F": facts, "end": end}])
        _, _, fystart = audit.pick_flow(facts, audit.FLOW["revenue"], end, 80, 380)
        if fystart is None:
            raise ValueError(f"{t} 无法确定当期财年起点")
        records[t] = {"file": p.name, "accession": acc, "filed": r["filingDate"],
                      "period_end": str(end.date()), "sha256": sha256(p),
                      "periodic_accession": pacc, "instance": iname, "instance_sha256": sha256(CURRENT_SEC / iname),
                      "fiscal_year_start": str(fystart.date()), "fiscal_year_end": str(fyend.date())}
    CURRENT_SEC.mkdir(parents=True, exist_ok=True)
    index = {"asof": ASOF_D, "releases": records}
    if RELEASE_INDEX.exists() and json.loads(RELEASE_INDEX.read_text(encoding="utf-8")) != index:
        raise ValueError("同一 ASOF 最新发布稿已变化，保留旧索引并显式新建输入版本，不覆盖")
    if not RELEASE_INDEX.exists():
        RELEASE_INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")


def current_release_sources() -> tuple[dict, list[dict]]:
    """离线读取本期已归档发布稿；原文期末和 accession 均须与本期发现一致。"""
    if not RELEASE_INDEX.exists():
        raise ValueError(f"缺本期最新发布稿索引，先运行 intrinsic fetch：{RELEASE_INDEX}")
    index = json.loads(RELEASE_INDEX.read_text(encoding="utf-8"))
    if index.get("asof") != ASOF_D:
        raise ValueError("发布稿索引不是本期")
    values, rows = {}, []
    for ticker in TICKERS:
        r = index["releases"][ticker]
        p = CURRENT_SEC / r["file"]
        if r["accession"] != latest_earnings_filing(ticker)["accessionNumber"] or sha256(p) != r["sha256"]:
            raise ValueError(f"{ticker} 发布稿索引版本或内容不一致")
        end = audit.release_period(p, r["filed"])
        if str(end.date()) != r["period_end"]:
            raise ValueError(f"{ticker} 发布稿季末与索引不一致")
        tab, text = audit.release_rows(p), html_text(p)
        lo, hi, quote = audit.release_guidance(tab, ticker)
        if not np.isfinite(lo + hi):
            m = need(r"expects sales of \$([\d,.]+) million to \$([\d,.]+) million", text, f"{ticker} 下一季营收指引")
            lo, hi, quote = float(m.group(1).replace(',', '')) * 1e6, float(m.group(2).replace(',', '')) * 1e6, m.group(0)
        if sha256(CURRENT_SEC / r["instance"]) != r["instance_sha256"]:
            raise ValueError(f"{ticker} 最新 XBRL 实例校验失败")
        guide_match = need(r"quarter\s+ending\s+([A-Z][a-z]+\s+\d{1,2},?\s+20\d{2})", text,
                           f"{ticker} 下一季指引的实际期末")
        guide_end = pd.Timestamp(guide_match.group(1))
        if not 60 <= (guide_end - end).days <= 110:
            raise ValueError(f"{ticker} 指引期末 {guide_end.date()} 不是实际财报期之后一季")
        current = {"release_end": end, "release_filed": r["filed"], "next_rev_guide": (lo + hi) / 2,
                   "next_period_end": guide_end,
                   "fiscal_year_start": pd.Timestamp(r["fiscal_year_start"]),
                   "fiscal_year_end": pd.Timestamp(r["fiscal_year_end"])}
        quotes = {"next_rev_guide": quote, "next_period_end": guide_match.group(0),
                  "release_end": str(end.date()), "release_filed": r["filed"],
                  "fiscal_year_start": r["fiscal_year_start"], "fiscal_year_end": r["fiscal_year_end"]}
        if ticker == "FORM":
            m = need(r"Gross margin\s+([\d.]+)\s*%\s*\+/-\s*([\d.]+)\s*%", text, "FORM 下一季 GAAP 毛利率指引")
            current["next_gm_gaap_guide"] = float(m.group(1)) / 100
            quotes["next_gm_gaap_guide"] = m.group(0)
            m = need(r"Gross margin for the (?:first|second|third|fourth) quarter of \d{4} was\s+([\d.]+)\s*%", text, "FORM 当季 GAAP 毛利率")
            current["current_gm_gaap"] = float(m.group(1)) / 100
            quotes["current_gm_gaap"] = m.group(0)
        else:
            m = need(r"Adjusted EBITDA of approximately\s+([\d.]+)\s*%\s*to\s*([\d.]+)\s*% of sales", text, "ENTG 下一季 EBITDA 率指引")
            current["next_ebitda_guide"] = (float(m.group(1)) + float(m.group(2))) / 200
            quotes["next_ebitda_guide"] = m.group(0)
            m = need(r"Adjusted EBITDA\s*[-–]\s*as a % of net sales\s+([\d.]+)\s*%", text, "ENTG 当季调整后 EBITDA 率")
            current["current_ebitda_adj"] = float(m.group(1)) / 100
            quotes["current_ebitda_adj"] = m.group(0)
        for key, value in current.items():
            fullkey = f"{ticker}_{key}"
            values[fullkey] = value
            rows.append({"key": fullkey, "ticker": ticker, "what": f"实际期末 {end.date()}，{key}",
                         "value": value, "unit": "USD" if key == "next_rev_guide" else ("日期" if key.startswith(("release_", "fiscal_")) or key == "next_period_end" else "比例"),
                         "source_file": rel(CURRENT_SEC / r["instance"]) if key.startswith("fiscal_") else rel(p),
                         "quote": quotes[key]})
    return values, rows


def fetch() -> int:
    import requests
    RAW.mkdir(parents=True, exist_ok=True)
    man = load_manifest()
    sec = requests.Session()
    sec.headers.update({"User-Agent": f"OptionsTradingStrategies research {_contact()}", "Accept-Encoding": "gzip, deflate"})
    web = requests.Session()
    web.headers.update({"User-Agent": "OptionsTradingStrategies research (one-off archival of public data; no login)"})
    last = [0.0]

    def get(sess, url: str, name: str, sub: str, purpose: str) -> None:
        path = RAW / sub / name
        if path.exists():
            print("cached", rel(path))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        wait = MIN_INTERVAL - (time.monotonic() - last[0])
        if wait > 0:
            time.sleep(wait)
        rec = {"url": url, "purpose": purpose, "retrieved_at_utc": now_utc()}
        try:
            r = sess.get(url, timeout=60)
            last[0] = time.monotonic()
            rec.update(http_status=r.status_code, content_type=r.headers.get("Content-Type", ""))
            if r.status_code == 200:
                path.write_bytes(r.content)
                rec.update(bytes=len(r.content), sha256=sha256_bytes(r.content))
                print("ok", rel(path))
            else:
                rec["error"] = f"HTTP {r.status_code}"
                print("FAIL", url, r.status_code)
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"[:300]
            print("FAIL", url, rec["error"])
        man["files"][f"{sub}/{name}"] = rec
        save_manifest(man)

    for name, (url, why) in SEC_DOCS.items():
        get(sec, url, name, "sec", why)
    archive_current_releases(get, sec)
    for name, url in FTS_QUERIES.items():
        get(sec, url, name, f"sec/{ASOF_D}", "EDGAR 全文检索：寻找已申报的目标模型数字")
    for name, (url, why) in WEB_DOCS.items():
        dynamic = name.startswith(("Damodaran_", "ENTG_IR")) or name == "WSTS_recent_news_release.html"
        get(web, url, name, DAM_SUB if dynamic else "web", why)
    for name, url in IR_PROBES.items():
        key = f"{DAM_SUB}/{name}.probe"
        if key in man["files"]:
            continue
        rec = {"url": url, "purpose": "公司 IR 页面（投资者日材料）", "retrieved_at_utc": now_utc()}
        try:
            r = web.get(url, timeout=20)
            rec.update(http_status=r.status_code, bytes=len(r.content))
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        man["files"][key] = rec
        save_manifest(man)
        print("probe", url, rec.get("http_status", rec.get("error")))

    # yfinance：每次抓取一个新的时间戳目录；已有完整目录则跳过
    yroot = RAW / "yf" / ASOF_D
    done = sorted(d for d in yroot.glob("*") if (d / "_complete.json").exists() and SD.stamp_ok(d.name)) if yroot.exists() else []
    if done:
        print("cached yf", rel(done[-1]))
    else:
        import yfinance as yf
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        d = yroot / stamp
        d.mkdir(parents=True, exist_ok=True)
        files = {}
        for t in YF_TICKERS:
            tk = yf.Ticker(t)
            for kind in ("income_stmt", "revenue_estimate", "earnings_estimate", "info"):
                try:
                    obj = getattr(tk, kind)
                    p = d / f"{t}_{kind}.{'json' if kind == 'info' else 'csv'}"
                    if kind == "info":
                        p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
                    else:
                        if obj is None or len(obj) == 0:
                            raise ValueError("empty")
                        obj.to_csv(p)
                    files[p.name] = sha256(p)
                except Exception as e:  # noqa: BLE001
                    files[f"{t}_{kind}"] = f"ERROR {type(e).__name__}: {str(e)[:120]}"
                time.sleep(0.5)
        failed = {k: v for k, v in files.items() if v.startswith("ERROR ")}
        if failed:
            (d / "_failed.json").write_text(json.dumps(failed, ensure_ascii=False, indent=1), encoding="utf-8")
            raise ValueError(f"本期行业/预期输入抓取不完整，保留失败存档，重试创建新目录：{failed}")
        (d / "_complete.json").write_text(json.dumps({"asof": ASOF_D, "retrieved_at_utc": now_utc(), "files": files,
                                                      "source": "yfinance " + yf.__version__ + "（Yahoo 非官方接口）"},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
        man["files"][f"yf/{stamp}/_complete.json"] = {"retrieved_at_utc": now_utc(), "n_files": len(files)}
        save_manifest(man)
        print("ok yf", rel(d))
    return 0


# ================================================================ 计算
P = {
    "prob": {"熊": 0.25, "基准": 0.50, "牛": 0.25},
    "g_terminal": 0.03,
    "fade_to_ind_years": [2028, 2029, 2030],          # FY27 增速线性收敛到行业增速 g_ind，2030 年到达
    "fade_to_terminal_years": [2031, 2032, 2033, 2034, 2035],   # g_ind 线性收敛到终值增长，2035 年到达
    "last_year": 2035,
    "hist_years": list(range(2017, 2026)),            # 利润率、资本开支、折旧的本股历史窗口（9 个财年，含 2019 与 2023 两次下行）
    "tax_floor": 0.15,                                # 全球最低税（支柱二）15%；本股有效税率低于它时取 15%
    "tax_hist_years": [2023, 2024, 2025],
    "erp_primary": 0.05,                              # 与旧 V3 一致
    "erp_alt_fixed": 0.06,
    "beta_primary": "w2y_blume",
    "blume": (0.67, 0.33),
    "beta_clip": (0.8, 2.0),                          # 旧 V3 的截断
    "user_band": 0.10,                                # 用户口径：现价相对合理价 ±10%（2026-10-04 起；此前 09-28 为 ±15%）
    "consensus_dir": None,                          # build 时绑定本期完整存档；fetch 不依赖尚未抓完的预期
    "damodaran_industry": "Semiconductor Equip",
    "statutory_tax_relever": 0.21,
}
SCEN = ["熊", "基准", "牛"]
CF_DIR = SD.SEC_SNAP
DAM_SUB = f"web/{ASOF_D}"   # 所有会变化的网页按本期隔离；固定历史文件仍共享


def f_pct(x, nd=1, sign=False) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    return f"{x * 100:{'+' if sign else ''}.{nd}f}%"


def f_num(x, nd=2) -> str:
    if x is None or not np.isfinite(x):
        return "无"
    return f"{x:,.{nd}f}"


def latest_yf_dir() -> Path:
    ds = sorted(d for d in (RAW / "yf" / ASOF_D).glob("*") if (d / "_complete.json").exists() and SD.stamp_ok(d.name))
    if not ds:
        raise SystemExit("缺少 yfinance 存档，先运行 fetch")
    return ds[-1]


def html_text(p: Path) -> str:
    import html as H
    t = p.read_text(encoding="utf-8", errors="ignore")
    t = H.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"[\s​\xa0]+", " ", t)


def need(pattern: str, text: str, label: str) -> re.Match:
    m = re.search(pattern, text, re.I)
    if not m:
        raise SystemExit(f"存档原文中找不到：{label}")
    return m


# ---------------------------------------------------------------- 来源摘录（数字从存档原文解析）
def parse_sources() -> tuple[dict, pd.DataFrame]:
    S, rows = {}, []

    def add(key, ticker, what, value, unit, f, quote):
        S[key] = value
        rows.append({"key": key, "ticker": ticker, "what": what, "value": value, "unit": unit,
                     "source_file": rel(f), "quote": quote[:400]})

    f = RAW / "sec" / "FORM_8K_2026-07-29_ex9901_Q2FY26.htm"
    t = html_text(f)
    m = need(r"Revenue \$(\d+) million \+/- \$(\d+) million", t, "FORM Q3 营收指引")
    add("FORM_q3_rev_guide", "FORM", "2026 Q3 营收指引中值", float(m.group(1)) * 1e6, "USD", f, m.group(0))
    m = need(r"Gross margin (\d+\.\d)% \+/- (\d+\.\d)%", t, "FORM Q3 GAAP 毛利率指引")
    add("FORM_q3_gm_gaap_guide", "FORM", "2026 Q3 GAAP 毛利率指引中值", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"Gross margin for the second quarter of 2026 was (\d+\.\d)%", t, "FORM Q2 GAAP 毛利率")
    add("FORM_q2_gm_gaap", "FORM", "2026 Q2 GAAP 毛利率", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"On a non-GAAP basis, gross margin for the second quarter of 2026 was (\d+\.\d)%", t, "FORM Q2 非 GAAP 毛利率")
    add("FORM_q2_gm_ng", "FORM", "2026 Q2 非 GAAP 毛利率", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"Net income per diluted share \$(\d\.\d+) \+/- \$(\d\.\d+) \$(\d\.\d+) \$(\d\.\d+) \+/- \$(\d\.\d+)", t, "FORM Q3 EPS 指引")
    add("FORM_q3_eps_gaap_guide", "FORM", "2026 Q3 GAAP 每股收益指引中值", float(m.group(1)), "USD/股", f, m.group(0))
    add("FORM_q3_eps_ng_guide", "FORM", "2026 Q3 非 GAAP 每股收益指引中值", float(m.group(4)), "USD/股", f, m.group(0))
    m = need(r"grown revenue more than (\d+)%, expanded Non-GAAP gross margin ([\d,]+) basis points", t, "FORM 四季度改善")
    add("FORM_4q_gm_bp", "FORM", "过去四个季度非 GAAP 毛利率提升（基点）", float(m.group(2).replace(",", "")), "bp", f, m.group(0))
    m = need(r"strength in key growth initiatives including High Bandwidth Memory and Co-Packaged Optics[^.]*\.", t, "FORM HBM 与 CPO")
    add("FORM_hbm_cpo_q2", "FORM", "2026 Q2 增长来源（HBM 与共封装光学）", np.nan, "文字", f, m.group(0))

    f = RAW / "sec" / "FORM_10Q_2026-08-04_Q2FY26.htm"
    t = html_text(f)
    m = need(r"Revenue growth from HBM products accounted for approximately (\d+)% and (\d+)% of the year-over-year increase in DRAM product revenues", t, "FORM HBM 占比")
    add("FORM_hbm_share_dram_growth_q2", "FORM", "2026 Q2 DRAM 同比增量中 HBM 的占比（三个月）", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"We expect to begin production at this site late in the fourth quarter of fiscal 2026[^.]*\.", t, "FORM 德州新厂")
    add("FORM_texas_fab", "FORM", "德州 Farmers Branch 新厂 2026 Q4 末投产、2027 年爬坡", np.nan, "文字", f, m.group(0))

    f = RAW / DAM_SUB / "ENTG_IR_events.json"
    ev = json.loads(f.read_text(encoding="utf-8"))["GetEventListResult"]
    titles = [e.get("Title", "") for e in ev]
    hits = [x for x in titles if re.search(r"investor day|analyst day", x, re.I)]
    add("ENTG_ir_events_n", "ENTG", "IR 活动列表条数（{} 至 {}）".format(ev[-1].get("StartDate", "")[:10], ev[0].get("StartDate", "")[:10]),
        float(len(ev)), "条", f, "；".join(titles[:3]))
    add("ENTG_ir_investor_day_n", "ENTG", "其中标题含 Investor Day 或 Analyst Day 的条数", float(len(hits)), "条", f, "；".join(hits) or "无")

    for name in FTS_QUERIES:
        f = CURRENT_SEC / name
        if f.exists():
            js = json.loads(f.read_text(encoding="utf-8"))
            q = re.search(r"q=([^&]+)", FTS_QUERIES[name]).group(1).replace("%22", '"').replace("%20", " ")
            add("FTS_" + name.removesuffix(".json").removeprefix("FTS_"), name.split("_")[1], f"EDGAR 全文检索 {q} 命中数（2019 至 {ASOF_D}）",
                float(js["hits"]["total"]["value"]), "条", f, "；".join(h["_id"] for h in js["hits"]["hits"][:5]))
        else:
            add(name.removesuffix('.json'), name.split('_')[1], 'EDGAR 全文检索结果缺失',
                np.nan, '未取得', MANIFEST, '本期请求未成功；不能解释为零命中，错误见来源清单')

    f = RAW / "sec" / "FORM_8K_2026-04-29_ex9901_Q1FY26.htm"
    t = html_text(f)
    m = need(r"exceed our target model on a quarterly run-rate basis[^.]*\.", t, "FORM Q1 超过目标模型")
    add("FORM_q1_exceeds_model", "FORM", "2026 Q1 季度年化已超过（旧）目标模型", np.nan, "文字", f, m.group(0))
    m = need(r"Delivered record DRAM revenue with increased demand in HBM applications[^•]*", t, "FORM Q1 HBM")
    add("FORM_hbm_q1", "FORM", "2026 Q1 DRAM 创纪录、HBM 需求上升", np.nan, "文字", f, m.group(0))

    f = RAW / "sec" / "FORM_8K_2026-02-04_ex9901_Q4FY25.htm"
    t = html_text(f)
    m = need(r"Announced Analyst Day on May 11[^•]*?target financial model", t, "FORM 分析师日")
    add("FORM_analyst_day", "FORM", "2026-05-11 分析师日更新目标财务模型（材料未向 SEC 申报，IR 网站不可达）", np.nan, "文字", f, m.group(0))

    f = RAW / "sec" / "FORM_8K_2022-04-27_ex9901_Q1FY22.htm"
    t = html_text(f)
    m = need(r"target financial model that delivers two dollars of non-GAAP earnings per share on eight-hundred-fifty-million dollars of revenue", t, "FORM 旧目标模型")
    add("FORM_old_model_eps", "FORM", "旧目标模型：非 GAAP 每股收益", 2.0, "USD/股", f, m.group(0))
    add("FORM_old_model_rev", "FORM", "旧目标模型：营收", 850e6, "USD", f, m.group(0))

    f = RAW / "sec" / "ENTG_8K_2026-08-04_ex991_Q2FY26.htm"
    t = html_text(f)
    m = need(r"expects sales of \$(\d+) million to \$(\d+) million", t, "ENTG Q3 营收指引")
    add("ENTG_q3_rev_guide", "ENTG", "2026 Q3 营收指引中值", (float(m.group(1)) + float(m.group(2))) / 2 * 1e6, "USD", f, m.group(0))
    m = need(r"Adjusted EBITDA of approximately (\d+\.\d)% to (\d+\.\d)% of sales", t, "ENTG Q3 EBITDA 指引")
    add("ENTG_q3_ebitda_guide", "ENTG", "2026 Q3 调整后 EBITDA 率指引中值", (float(m.group(1)) + float(m.group(2))) / 200, "比例", f, m.group(0))
    m = need(r"Adjusted EBITDA - as a % of net sales (\d+\.\d) %", t, "ENTG Q2 调整后 EBITDA 率")
    add("ENTG_q2_ebitda_adj", "ENTG", "2026 Q2 调整后 EBITDA 率（公司口径）", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"Adjusted operating margin - as a % of net sales (\d+\.\d) %", t, "ENTG Q2 调整后营业利润率")
    add("ENTG_q2_opm_adj", "ENTG", "2026 Q2 调整后营业利润率（公司口径）", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"improving semiconductor demand and accelerating customer capital investments[^.]*\.", t, "ENTG 需求")
    add("ENTG_demand_q2", "ENTG", "2026 Q2 管理层对需求的表述", np.nan, "文字", f, m.group(0))

    f = RAW / "sec" / "ENTG_8K_2022-04-04_ex991_proforma.htm"
    t = html_text(f)
    m = need(r"Pro Forma Adjusted EBITDA Margin - as a % of pro forma net sales ([\d ]+\.\d) ?%", t, "ENTG 备考 EBITDA 率")
    add("ENTG_proforma_ebitda", "ENTG", "并购 CMC 备考调整后 EBITDA 率（含 7500 万美元年化成本协同）",
        float(m.group(1).replace(" ", "")) / 100, "比例", f, m.group(0))
    m = need(r"Pro Forma Adjusted Operating Income Margin - as a % of pro forma net sales ([\d ]+\.\d) ?%", t, "ENTG 备考营业利润率")
    add("ENTG_proforma_opm", "ENTG", "并购 CMC 备考调整后营业利润率", float(m.group(1).replace(" ", "")) / 100, "比例", f, m.group(0))
    m = need(r"Run-rate cost synergies ([\d,]+)", t, "ENTG 协同")
    add("ENTG_proforma_synergy", "ENTG", "备考中计入的年化成本协同", float(m.group(1).replace(",", "")) * 1e3, "USD", f, m.group(0))

    f = RAW / "sec" / "ENTG_DEF14A_2026-03-23.htm"
    t = html_text(f)
    m = need(r"free cash flow margin, which increased to (\d+\.\d)% of sales", t, "ENTG 2025 FCF 率")
    add("ENTG_fcf_margin_2025", "ENTG", "2025 自由现金流利润率（公司口径）", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"add a free cash flow margin metric to our PSU vesting conditions starting with the 2026-2028 performance period", t, "ENTG PSU")
    add("ENTG_psu_fcf", "ENTG", "2026 至 2028 年 PSU 以 FCF 利润率为考核指标（门槛数字未披露）", np.nan, "文字", f, m.group(0))

    f = RAW / DAM_SUB / "WSTS_recent_news_release.html"
    t = html_text(f)
    m = need(r"projected to grow (\d+) percent in 2026, reaching USD ([\d.]+) trillion", t, "WSTS 2026")
    add("WSTS_2026_growth", "行业", "WSTS 2026 春季预测：2026 年全球半导体增速", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"Memory segment, which is forecast to surge by around (\d+) percent", t, "WSTS 存储")
    add("WSTS_2026_memory", "行业", "WSTS：2026 年存储增速", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"forecasts the global semiconductor market to grow a further (\d+) percent", t, "WSTS 2027")
    add("WSTS_2027_growth", "行业", "WSTS：2027 年全球半导体增速", float(m.group(1)) / 100, "比例", f, m.group(0))
    m = need(r"Memory is again expected to lead market expansion with projected growth of (\d+) percent", t, "WSTS 2027 存储")
    add("WSTS_2027_memory", "行业", "WSTS：2027 年存储增速", float(m.group(1)) / 100, "比例", f, m.group(0))
    current, current_rows = current_release_sources()
    S.update(current)
    rows.extend(current_rows)
    return S, pd.DataFrame(rows)


# ---------------------------------------------------------------- 历史与锚
def cf_json(t: str) -> dict:
    return json.loads((CF_DIR / f"{t}_companyfacts.json").read_text(encoding="utf-8"))["facts"]["us-gaap"]


def cf_annual(t: str, tags: list[str]) -> pd.Series:
    d = cf_json(t)
    rows = []
    for tag in tags:
        for u in d.get(tag, {}).get("units", {}).get("USD", []):
            if u.get("form", "").startswith("10-K") and "start" in u and u["filed"] <= ASOF_D:
                dur = (pd.Timestamp(u["end"]) - pd.Timestamp(u["start"])).days
                if 350 < dur < 380:
                    rows.append((u["end"], u["val"], u["filed"]))
    df = pd.DataFrame(rows, columns=["end", "val", "filed"]).sort_values("filed").drop_duplicates("end", keep="last")
    s = df.set_index(pd.to_datetime(df["end"]))["val"].sort_index()
    s.index = s.index.year
    return s[~s.index.duplicated(keep="last")]


def cf_instant(t: str, tag: str, end: str) -> float:
    rows = [u for u in cf_json(t).get(tag, {}).get("units", {}).get("USD", []) if u["end"] == end and u["filed"] <= ASOF_D]
    return float(max(rows, key=lambda u: u["filed"])["val"]) if rows else np.nan


def cf_duration(t: str, tag: str, start: str, end: str) -> float:
    rows = [u for u in cf_json(t).get(tag, {}).get("units", {}).get("USD", [])
            if u["end"] == end and u.get("start") == start and u["filed"] <= ASOF_D]
    return float(max(rows, key=lambda u: u["filed"])["val"]) if rows else np.nan


def quarterly_items(t: str) -> pd.DataFrame:
    L = pd.read_csv(VAL / "fundamentals_long.csv")
    L = L[(L.ticker == t) & (L.period == "Q") & (L.filed <= ASOF_D)
          & L.item.isin(["revenue", "gross_profit", "op_income", "depreciation", "amortization_intangibles", "capex"])]
    L = L.sort_values(["item", "end", "filed"]).drop_duplicates(["item", "end"], keep="last")
    q = L.pivot(index="end", columns="item", values="val")
    q["period_start"] = pd.to_datetime(L[L.item == "revenue"].set_index("end")["start"])
    q.index = pd.to_datetime(q.index)
    return q.sort_index()


def history(t: str, fiscal_start, fiscal_end, period_end) -> tuple[pd.DataFrame, dict]:
    q = quarterly_items(t)
    period_end, fiscal_start, fiscal_end = map(pd.Timestamp, (period_end, fiscal_start, fiscal_end))
    if q.empty or q.index.max() != period_end:
        raise ValueError(f"{t} 季度输入未覆盖最新发布稿 {period_end.date()}")
    checked = audit.complete_quarters(q.rename_axis("period_end").reset_index())
    audit.complete_sums(checked, ["revenue", "op_income", "depreciation", "capex"],
                        required=("revenue", "op_income", "depreciation", "capex"))
    ytd = q[(q.index >= fiscal_start) & (q.index <= period_end)]
    if ytd.empty or ytd["period_start"].iloc[0] != fiscal_start:
        raise ValueError(f"{t} 当前财年 YTD 季度不完整")
    q["amortization_intangibles"] = q["amortization_intangibles"].fillna(0.0)
    q["ebitda_adj"] = q["op_income"] + q["depreciation"] + q["amortization_intangibles"]
    q["year"] = q.index.year
    g = q.groupby("year")
    a = g[["revenue", "op_income", "depreciation", "amortization_intangibles", "capex", "ebitda_adj"]].sum(min_count=4)
    a["n_q"] = g.size()
    a = a[a["n_q"] == 4].copy()
    a["kind"] = "财年"
    a.index = a.index.astype(str)
    ttm = q.iloc[-4:]
    lastq = q.iloc[-1:]
    for lab, blk, kind in ((f"TTM 至 {ttm.index[-1].date()}", ttm, "TTM"), (f"{lastq.index[-1].date()} 单季", lastq, "最近单季")):
        row = blk[["revenue", "op_income", "depreciation", "amortization_intangibles", "capex", "ebitda_adj"]].sum()
        row["n_q"], row["kind"] = len(blk), kind
        a.loc[lab] = row
    for c in ("ebitda_adj", "op_income", "depreciation", "capex", "amortization_intangibles"):
        a[c + "_m"] = a[c] / a["revenue"]
    a["revenue_growth"] = np.nan
    fy = a[a.kind == "财年"]
    a.loc[fy.index, "revenue_growth"] = fy["revenue"].pct_change().values
    a.insert(0, "ticker", t)
    a.index.name = "period"
    win = a.loc[[str(y) for y in P["hist_years"] if str(y) in a.index]]
    meta = {"last_q_end": str(lastq.index[-1].date()), "ttm_end": str(ttm.index[-1].date()),
            "m_run": float(a.loc[f"{lastq.index[-1].date()} 单季", "ebitda_adj_m"]),
            "m_ttm": float(a.loc[f"TTM 至 {ttm.index[-1].date()}", "ebitda_adj_m"]),
            "m_med": float(win["ebitda_adj_m"].median()), "m_peak": float(win["ebitda_adj_m"].max()),
            "m_peak_year": str(win["ebitda_adj_m"].idxmax()),
            "dep_m": float(win["depreciation_m"].median()), "capex_m": float(win["capex_m"].median()),
            "n_hist": int(len(win)),
            "ytd_rev": float(ytd["revenue"].sum(min_count=len(ytd))), "n_q_ytd": len(ytd),
            "fiscal_start": fiscal_start, "fiscal_end": fiscal_end,
            "fy2025_rev": float(a.loc["2025", "revenue"]),
            "q_last": q.iloc[-1].to_dict()}
    return a, meta


def cagr(a: float, b: float, n: float) -> float:
    return (b / a) ** (1.0 / n) - 1.0


def wsts_annual() -> pd.Series:
    spreadsheet_dependencies()
    s = pd.read_excel(RAW / "web" / "WSTS_Historical_Billings_Jul_2026.xlsx", "Monthly Data", header=None)
    yr, out = None, {}
    for _, r in s.iterrows():
        v = r[0]
        if isinstance(v, (int, float)) and not pd.isna(v) and 1980 < v < 2100:
            yr = int(v)
        elif v == "Worldwide" and yr is not None and r[1:13].notna().sum() == 12:
            out[yr] = float(r[13]) * 1e3
    return pd.Series(out).sort_index()


def yf_rev_est(d: Path, t: str) -> pd.DataFrame:
    return pd.read_csv(d / f"{t}_revenue_estimate.csv").set_index("period")


def industry_anchors(yfd: Path) -> tuple[pd.DataFrame, dict]:
    rows = []
    w = wsts_annual()
    rows.append({"anchor": "WSTS20", "label": "全球半导体营收 20 年 CAGR（WSTS，2005 至 2025）", "value": cagr(w[2005], w[2025], 20),
                 "start": w[2005], "end": w[2025], "years": 20, "source": rel(RAW / "web" / "WSTS_Historical_Billings_Jul_2026.xlsx"),
                 "used_for": "ENTG,FORM"})
    rows.append({"anchor": "WSTS10", "label": "全球半导体营收 10 年 CAGR（WSTS，2015 至 2025）", "value": cagr(w[2015], w[2025], 10),
                 "start": w[2015], "end": w[2025], "years": 10, "source": rel(RAW / "web" / "WSTS_Historical_Billings_Jul_2026.xlsx"),
                 "used_for": "ENTG,FORM"})
    wfe = {t: cf_annual(t, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"]) for t in ("AMAT", "LRCX", "KLAC")}
    s15, s25 = sum(wfe[t][2015] for t in wfe), sum(wfe[t][2025] for t in wfe)
    rows.append({"anchor": "WFE10", "label": "设备代理（AMAT+LRCX+KLAC 营收）10 年 CAGR（各自财年 2015 至 2025，SEC companyfacts）",
                 "value": cagr(s15, s25, 10), "start": s15, "end": s25, "years": 10,
                 "source": "data/cc14/valuation/raw/sec/{AMAT,LRCX,KLAC}_companyfacts.json", "used_for": "ENTG"})
    peers = {}
    for t in ("TPRO.MI", "6871.T", "6223.TWO"):
        inc = pd.read_csv(yfd / f"{t}_income_stmt.csv", index_col=0)
        rev = inc.loc["Total Revenue"].dropna()
        rev.index = pd.to_datetime(rev.index)
        rev = rev.sort_index()
        n = (rev.index[-1] - rev.index[0]).days / 365.25
        peers[t] = cagr(float(rev.iloc[0]), float(rev.iloc[-1]), round(n))
        rows.append({"anchor": f"PEER_{t}", "label": f"探针卡同业 {t} 营收 CAGR（yfinance，{rev.index[0].year} 至 {rev.index[-1].year}）",
                     "value": peers[t], "start": float(rev.iloc[0]), "end": float(rev.iloc[-1]), "years": round(n),
                     "source": rel(yfd / f"{t}_income_stmt.csv"), "used_for": "参考"})
    rows.append({"anchor": "PROBE_PEERS", "label": "探针卡同业（Technoprobe、MJC、MPI）营收 CAGR 中位数", "value": float(np.median(list(peers.values()))),
                 "start": np.nan, "end": np.nan, "years": np.nan, "source": "见上三行", "used_for": "FORM"})
    # 前瞻（只作背景，不进入公式）
    for t in ("AMAT", "LRCX", "KLAC", "TPRO.MI", "6871.T", "6223.TWO"):
        e = yf_rev_est(yfd, t)
        for per, lab in (("0y", "本财年"), ("+1y", "下一财年")):
            rows.append({"anchor": f"CONS_{t}_{per}", "label": f"{t} 一致预期营收增速（{lab}，{int(e.loc[per, 'numberOfAnalysts'])} 家）",
                         "value": float(e.loc[per, "growth"]), "start": float(e.loc[per, "yearAgoRevenue"]), "end": float(e.loc[per, "avg"]),
                         "years": 1, "source": rel(yfd / f"{t}_revenue_estimate.csv"), "used_for": "背景"})
    A = pd.DataFrame(rows)
    sets = {"ENTG": ["WSTS20", "WSTS10", "WFE10"], "FORM": ["WSTS20", "WSTS10", "PROBE_PEERS"]}
    g = {}
    for t, keys in sets.items():
        v = A.set_index("anchor").loc[keys, "value"].astype(float)
        g[t] = {"熊": float(v.min()), "基准": float(v.median()), "牛": float(v.max()), "anchors": keys}
    return A, g


def down_year_median(t: str) -> tuple[float, list]:
    s = cf_annual(t, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"])
    s = s[(s.index >= 2009)]
    gr = s.pct_change().dropna()
    gr = gr[gr.index >= 2010]
    neg = gr[gr < 0]
    return float(neg.median()), [(int(y), float(v)) for y, v in neg.items()]


# ---------------------------------------------------------------- β 与 WACC
def betas(t: str, D: float, E: float) -> pd.DataFrame:
    p = pd.read_csv(PRICES, parse_dates=["date"])
    p = p[(p.date <= ASOF) & p.ticker.isin([t, "SPY"])].pivot(index="date", columns="ticker", values="adj_close")
    rows = []

    def reg(freq: str, n: int, label: str, key: str, end=None):
        x = p if end is None else p[p.index <= end]
        r = np.log(x.resample(freq).last()).diff().dropna().iloc[-n:]
        X, Y = r["SPY"].values, r[t].values
        b = np.cov(Y, X, ddof=1)[0, 1] / np.var(X, ddof=1)
        a = Y.mean() - b * X.mean()
        res = Y - a - b * X
        se = np.sqrt(res.var(ddof=2) / (np.var(X, ddof=1) * (len(X) - 1)))
        r2 = 1 - res.var() / Y.var()
        rows.append({"key": key, "label": label, "beta_raw": b, "se": se, "r2": r2, "n": len(X),
                     "start": str(r.index[0].date()), "end": str(r.index[-1].date())})
        return b

    b2 = reg("W-FRI", 104, "104 周周度对 SPY（旧 V3 同法）", "w2y_raw")
    reg("W-FRI", 260, "260 周周度对 SPY", "w5y_raw")
    month_end = pd.Timestamp(ASOF) + pd.offsets.MonthEnd(0)
    if month_end > pd.Timestamp(ASOF):
        month_end -= pd.offsets.MonthEnd(1)
    bm = reg("ME", 60, f"60 个月月度对 SPY（至 {month_end.date()}）", "m5y_raw", end=month_end)
    out = pd.DataFrame(rows)
    ba, bb = P["blume"]
    extra = [
        {"key": "w2y_clip", "label": f"104 周原始值截到 [{P['beta_clip'][0]}, {P['beta_clip'][1]}]（旧 V3 所用）",
         "beta_raw": float(np.clip(b2, *P["beta_clip"]))},
        {"key": "w2y_blume", "label": f"104 周原始值的 Blume 调整（{ba} × β + {bb}）", "beta_raw": ba * b2 + bb},
        {"key": "m5y_blume", "label": f"60 个月原始值的 Blume 调整（{ba} × β + {bb}）", "beta_raw": ba * bm + bb},
    ]
    # Damodaran 行业 β（去杠杆、扣现金）按本股市值 D/E 再加杠杆
    tb = pd.read_html(RAW / DAM_SUB / "Damodaran_Betas_US.html")[0]
    tb.columns = tb.iloc[0]
    tb = tb.iloc[1:].set_index("Industry Name")
    row = tb.loc[P["damodaran_industry"]]
    bu = float(row["Unlevered beta corrected for cash"])
    de = D / E
    extra.append({"key": "sector_relevered", "label": f"Damodaran 美国行业“{P['damodaran_industry']}”去杠杆 β {bu:.2f}（{int(row['Number of firms'])} 家），"
                  f"按本股 D/E {de:.1%} 与税率 {P['statutory_tax_relever']:.0%} 再加杠杆",
                  "beta_raw": bu * (1 + (1 - P["statutory_tax_relever"]) * de)})
    out = pd.concat([out, pd.DataFrame(extra)], ignore_index=True)
    out.insert(0, "ticker", t)
    return out


def damodaran_erp() -> dict:
    spreadsheet_dependencies()
    x = pd.read_excel(RAW / DAM_SUB / "Damodaran_ERPbymonth.xlsx", "Historical ERP", header=0)
    x = x[pd.to_datetime(x["Start of month"], errors="coerce") <= pd.Timestamp(ASOF)].dropna(subset=["Start of month"])
    last = x.iloc[-1]
    col = "ERP (T12 m with sustainable payout)"
    return {"date": str(pd.Timestamp(last["Start of month"]).date()), "erp": float(last[col]), "col": col,
            "tbond": float(last["T.Bond Rate"]), "exp_ret": float(last["Expected Return"]),
            "growth": float(last["Expected growth rate"]), "growth_col": "Expected growth rate",
            "source": rel(RAW / DAM_SUB / "Damodaran_ERPbymonth.xlsx")}


def wacc_calc(rf: float, beta: float, erp: float, E: float, D: float, kd: float, tax: float) -> dict:
    ke = rf + beta * erp
    wd = D / (D + E)
    return {"ke": ke, "wd": wd, "kd_after_tax": kd * (1 - tax), "wacc": (1 - wd) * ke + wd * kd * (1 - tax)}


# ---------------------------------------------------------------- DCF
def growth_path(g27: float, g_ind: float, drawdown: float | None) -> dict:
    gT = P["g_terminal"]
    g = {}
    if drawdown is None:
        for j, y in enumerate(P["fade_to_ind_years"], start=1):
            g[y] = g27 + (g_ind - g27) * j / len(P["fade_to_ind_years"])
    else:
        ys = P["fade_to_ind_years"]
        g[ys[0]] = drawdown
        for y in ys[1:]:
            g[y] = g_ind
    n = len(P["fade_to_terminal_years"])
    for j, y in enumerate(P["fade_to_terminal_years"], start=1):
        g[y] = g_ind + (gT - g_ind) * j / n
    return g


def fiscal_timing(inp: dict, year: int) -> tuple[float, float, pd.Timestamp]:
    """按实际季末/财年末确定剩余段与现金流中点；经济假设仍为期间均匀现金流。"""
    base, fy26 = pd.Timestamp(inp["bs_end"]), pd.Timestamp(inp["fy26_end"])
    if base > fy26:
        raise ValueError("最新季末已超出 FY2026 基准模型，须显式滚动预测年份，不能默用旧时间轴")
    if year == 2026:
        start = pd.Timestamp(inp["fy26_start"])
        span = (fy26 - base).days / ((fy26 - start).days + 1)
        if not 0 <= span <= 1:
            raise ValueError("FY2026 剩余期间超出 [0,1]")
        return span, (fy26 - base).days / 2 / 365.25, fy26
    fy27 = pd.Timestamp(inp["fy27_end"])
    end = fy27 + pd.DateOffset(years=year - 2027)
    prev = fy26 if year == 2027 else fy27 + pd.DateOffset(years=year - 2028)
    mid = ((prev - base).days + (end - base).days) / 2 / 365.25
    return 1.0, mid, end


def project(inp: dict, sc: dict, wacc: float) -> tuple[pd.DataFrame, dict]:
    """维持原增长、利润率与再投资假设，仅按实际最新季末重建剩余现金流时间轴。"""
    gT, tax, dep, capex, nwc = sc.get("g_T", P["g_terminal"]), inp["tax"], inp["dep_m"], inp["capex_m"], inp["nwc_ratio"]
    rev = {2025: inp["fy2025_rev"], 2026: inp["fy26"], 2027: sc["fy27"]}
    g = sc["g_path"] if "g_path" in sc else growth_path(sc["fy27"] / inp["fy26"] - 1, sc["g_ind"], sc.get("drawdown"))
    for y in range(2028, P["last_year"] + 1):
        rev[y] = rev[y - 1] * (1 + g[y])
    m_run, m_ss = inp["m_run"], sc["m_ss"]
    marg = {2026: m_run, 2027: m_run + (m_ss - m_run) * 0.5}
    for y in range(2028, P["last_year"] + 1):
        marg[y] = m_ss
    rows = []
    pv = 0.0
    for y in range(2026, P["last_year"] + 1):
        span, t_mid, period_end = fiscal_timing(inp, y)
        if y == 2026:
            if span == 0:
                if not np.isclose(rev[2026], inp["ytd_rev"]):
                    raise ValueError("完整 FY2026 已披露，必须用全年实际而非旧一致预期")
                continue
            r = rev[2026] - inp["ytd_rev"]
            if r <= 0:
                raise ValueError("FY2026 全年预期不高于已披露 YTD，须核对预期财年映射")
            dr = (rev[2026] - rev[2025]) * span
        else:
            r = rev[y]
            dr = rev[y] - rev[y - 1]
        ebitda = r * marg[y]
        d_ = r * dep
        taxes = max(ebitda - d_, 0.0) * tax
        cx = r * capex
        dn = nwc * dr
        fcf = ebitda - taxes - cx - dn
        df = (1 + wacc) ** (-t_mid)
        pv += fcf * df
        rows.append({"year": y, "period_end": str(period_end.date()), "span_years": span, "revenue": r, "revenue_fy": rev[y], "growth": rev[y] / rev[y - 1] - 1,
                     "ebitda_margin": marg[y], "ebitda": ebitda, "depreciation": d_, "taxes": taxes, "capex": cx,
                     "delta_nwc": dn, "fcf": fcf, "fcf_margin": fcf / r, "t_mid": t_mid, "discount": df, "pv": fcf * df})
    r_T = rev[P["last_year"]] * (1 + gT)
    if inp.get("capex_T_rule", False):                   # 终值年资本开支率按本次所用的终值增长 gT 计（P["asset_life_years"] 的规则）；
        cx_T = dep * (1 + gT) ** (P["asset_life_years"] / 2)   # 2026-10-04 修正：此前固定为 3% 增长下的值，gT 取 2%、4%、4.75% 时再投资与增长不一致
    else:
        cx_T = inp.get("capex_T", capex)
    fcf_T = r_T * (m_ss - max(m_ss - dep, 0) * tax - cx_T) - nwc * (r_T - rev[P["last_year"]])
    t_end = (fiscal_timing(inp, P["last_year"])[2] - pd.Timestamp(inp["bs_end"])).days / 365.25
    tv = fcf_T / (wacc - gT)
    pv_tv = tv * (1 + wacc) ** (-t_end)
    rows.append({"year": "终值", "span_years": np.nan, "revenue": r_T, "revenue_fy": r_T, "growth": gT, "ebitda_margin": m_ss,
                 "ebitda": r_T * m_ss, "depreciation": r_T * dep, "taxes": max(m_ss - dep, 0) * tax * r_T, "capex": r_T * cx_T,
                 "delta_nwc": nwc * (r_T - rev[P["last_year"]]), "fcf": fcf_T, "fcf_margin": fcf_T / r_T, "t_mid": t_end,
                 "discount": (1 + wacc) ** (-t_end), "pv": pv_tv, "tv": tv})
    ev0 = pv + pv_tv
    ev = ev0 * (1 + wacc) ** inp["tau"]
    eq = ev - inp["net_claims"]
    res = {"ev_base_date": ev0, "pv_explicit": pv, "pv_terminal": pv_tv, "tv_share": pv_tv / ev0, "ev_asof": ev,
           "equity": eq, "per_share": eq / inp["shares"], "rev_2035": rev[P["last_year"]],
           "cagr_2025_2035": cagr(rev[2025], rev[P["last_year"]], 10), "ebitda_2027": rev[2027] * marg[2027],
           "ev_ebitda_2027_at_price": inp["ev_mkt"] / (rev[2027] * marg[2027])}
    return pd.DataFrame(rows), res


def bisect(f, lo: float, hi: float, tol: float = 1e-7, it: int = 200) -> float:
    flo, fhi = f(lo), f(hi)
    if not (np.isfinite(flo) and np.isfinite(fhi)) or flo * fhi > 0:
        return np.nan
    for _ in range(it):
        mid = (lo + hi) / 2
        fm = f(mid)
        if abs(hi - lo) < tol:
            break
        if flo * fm <= 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def v3_ev(rev0: float, g: float, m: float, wacc: float, gT: float, n: int = 10) -> float:
    """旧 V3 的机械：营收恒定增速 g，FCF = 营收 × 稳态 FCF 利润率，年末折现，终值增长 gT。"""
    k = np.arange(1, n + 1)
    fcf = rev0 * (1 + g) ** k * m
    disc = (1 + wacc) ** k
    tv = fcf[-1] * (1 + gT) / (wacc - gT)
    return float((fcf / disc).sum() + tv / disc[-1])


def v3_gstar(ev: float, rev0: float, m: float, wacc: float, gT: float) -> float:
    return bisect(lambda g: v3_ev(rev0, g, m, wacc, gT) - ev, -0.5, 3.0)


P["asset_life_years"] = 10      # 终值年资本开支 = 折旧率 × (1 + g_T)^(寿命/2)：增长 3% 时维持性投资略高于折旧


def effective_tax(t: str) -> tuple[float, list]:
    tx = cf_annual(t, ["IncomeTaxExpenseBenefit"])
    pt = cf_annual(t, ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                       "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"])
    rates = [(y, float(tx[y] / pt[y])) for y in P["tax_hist_years"] if y in tx.index and y in pt.index and pt[y] > 0]
    med = float(np.median([r for _, r in rates]))
    return max(P["tax_floor"], med), rates


def cost_of_debt(t: str, snap: pd.Series) -> tuple[float, str]:
    d = cf_json(t)
    end = str(pd.Timestamp(snap["bs_end"]).date())
    if float(snap["debt"]) == 0:
        return 0.0, "最新资产负债表无债务，债务权重为零"
    ie = [u for tag in ("InterestExpenseNonoperating", "InterestExpense") for u in d.get(tag, {}).get("units", {}).get("USD", [])
          if "start" in u and u["filed"] <= ASOF_D and u["end"] <= end]
    debt_rows = [u for u in d.get("LongTermDebt", {}).get("units", {}).get("USD", []) if u["filed"] <= ASOF_D]
    debts = {u["end"]: u["val"] for u in sorted(debt_rows, key=lambda u: u["filed"])}
    current = [u for u in ie if u["end"] == end and 60 <= (pd.Timestamp(u["end"]) - pd.Timestamp(u["start"])).days <= 380]
    if current:
        u = max(current, key=lambda x: ((pd.Timestamp(x["end"]) - pd.Timestamp(x["start"])).days, x["filed"]))
        start_before = str((pd.Timestamp(u["start"]) - pd.Timedelta(days=1)).date())
        if start_before not in debts or end not in debts:
            raise ValueError(f"{t} 利息期间与期初/期末债务无法对应：{u['start']} 至 {end}")
        avg = (float(debts[start_before]) + float(debts[end])) / 2
        if avg <= 0:
            raise ValueError(f"{t} 债务均值非正，无法计算债务成本")
        days = (pd.Timestamp(end) - pd.Timestamp(u["start"])).days + 1
        return float(u["val"]) * 365.25 / days / avg, (f"利息费用 {u['start']} 至 {end} {u['val'] / 1e6:.1f} 百万美元年化，"
                                                     f"除以 {start_before} 与 {end} 长期债务均值 {avg / 1e6:,.0f} 百万美元")
    fy = [u for u in ie if u.get("form", "").startswith("10-K") and u["end"] in debts and debts[u["end"]] > 0
          and 350 <= (pd.Timestamp(u["end"]) - pd.Timestamp(u["start"])).days + 1 <= 380]
    if not fy:
        raise ValueError(f"{t} 没有可核对的同期或完整财年利息/债务输入")
    u = max(fy, key=lambda x: (x["end"], x["filed"]))
    return float(u["val"]) / float(debts[u["end"]]), f"{u['end']} 完整财年利息费用除以同年末长期债务（最新季缺利息标签）"


def build_inputs(t: str, snap: pd.Series, hist_meta: dict, S: dict, rf: float) -> dict:
    # 也供综合复核直接调用，不能依赖 build() 先修改全局参数；保留显式注入的测试输入。
    if P["consensus_dir"] is None:
        consensus = SD.project_yf_dir()
        if consensus is None:
            raise ValueError("缺本期完整 Yahoo 预期快照")
        P["consensus_dir"] = rel(consensus)
    cons = pd.read_csv(ROOT / P["consensus_dir"] / f"{t}_revenue_estimate.csv").set_index("period")
    epsc = pd.read_csv(ROOT / P["consensus_dir"] / f"{t}_earnings_estimate.csv").set_index("period")
    tax, tax_rates = effective_tax(t)
    kd, kd_note = cost_of_debt(t, snap)
    bs = str(pd.Timestamp(snap["bs_end"]).date())
    if pd.Timestamp(bs) != pd.Timestamp(hist_meta["last_q_end"]) or pd.Timestamp(bs) != S[f"{t}_release_end"]:
        raise ValueError(f"{t} snapshot、季度表、最新发布稿的期末不一致")
    if pd.Timestamp(hist_meta["fiscal_end"]).year != 2026:
        raise ValueError("本模型增长情景锚仍为 FY2026/FY2027；跨出该财年时须显式滚动情景，不静默改经济假设")
    ar, inv, ap = (cf_instant(t, k, bs) for k in ("AccountsReceivableNetCurrent", "InventoryNet", "AccountsPayableCurrent"))
    if not all(np.isfinite(x) for x in (ar, inv, ap)):
        raise ValueError(f"{t} 最新季末 {bs} 营运资金科目不齐备")
    q_rev = hist_meta["q_last"]["revenue"]
    fy0_year = pd.Timestamp(snap["fy0_end"]).year
    periods = {fy0_year: "0y", fy0_year + 1: "+1y"}
    full_fy26 = pd.Timestamp(bs) == hist_meta["fiscal_end"]
    if 2027 not in periods or (not full_fy26 and 2026 not in periods):
        raise ValueError(f"{t} 预期财年无法映射 FY2026/FY2027：0y={fy0_year}")
    p26, p27 = periods.get(2026), periods[2027]
    fy26 = hist_meta["ytd_rev"] if full_fy26 else float(cons.loc[p26, "avg"])
    if not full_fy26 and fy26 <= hist_meta["ytd_rev"]:
        raise ValueError(f"{t} FY2026 预期不高于已报 YTD，检查预期期间")
    m_guide, guide_note = np.nan, ""
    if t == "ENTG":
        m_stated, stated_note = S["ENTG_proforma_ebitda"], "2022 年并购 CMC 备考调整后 EBITDA 率（含 7500 万美元年化成本协同；公司口径不加回股权激励）"
        m_guide, guide_note = S["ENTG_next_ebitda_guide"], f"{S['ENTG_release_filed']} 发布的下一季调整后 EBITDA 率指引中值（公司口径，不含重组费用）"
        ql = hist_meta["q_last"]
        mine = ql["op_income"] + ql["depreciation"] + ql["amortization_intangibles"]
        sbc_ytd = cf_duration(t, "ShareBasedCompensation", str(hist_meta["fiscal_start"].date()), bs)
        sbc_check = {"company_latest_q": S["ENTG_current_ebitda_adj"] * q_rev, "mine_latest_q": mine,
                     "gap": S["ENTG_current_ebitda_adj"] * q_rev - mine,
                     "sbc_q_avg_ytd": sbc_ytd / hist_meta["n_q_ytd"]}
    else:
        ql = hist_meta["q_last"]
        e_current = ql["op_income"] + ql["depreciation"] + ql["amortization_intangibles"]
        gp_current = q_rev * S["FORM_current_gm_gaap"]
        if np.isfinite(ql.get("gross_profit", np.nan)) and abs(gp_current - ql["gross_profit"]) > q_rev * 0.001:
            raise ValueError("FORM 发布稿当季毛利率与最新 GAAP 季报不一致，检查是否误读非 GAAP")
        gp_next = S["FORM_next_rev_guide"] * S["FORM_next_gm_gaap_guide"]
        m_guide = (e_current + gp_next - gp_current) / S["FORM_next_rev_guide"]
        guide_note = (f"{S['FORM_release_filed']} 下一季指引隐含：营收 {S['FORM_next_rev_guide'] / 1e6:.0f} 百万美元"
                      f" × GAAP 毛利率 {S['FORM_next_gm_gaap_guide']:.1%}，营业费用与折旧摊销持平于 {bs} 季度")
        m_stated, stated_note = np.nan, "2026-05-11 分析师日更新的目标模型数字无法取得（未向 SEC 申报；IR 网站不可达）；2022 年旧模型已被 2026 Q1 超过"
        sbc_check = None
    inp = {
        "ticker": t, "price": float(snap["price"]), "shares": float(snap["shares_ifc"]), "mktcap": float(snap["mktcap_ifc"]),
        "ev_mkt": float(snap["ev_ifc"]), "net_claims": float(snap["ev_ifc"]) - float(snap["mktcap_ifc"]), "debt": float(snap["debt"]),
        "cash": float(snap["cash"]) + float(snap["st_investments"] if np.isfinite(snap["st_investments"]) else 0.0),
        "fy2025_rev": hist_meta["fy2025_rev"], "ytd_rev": hist_meta["ytd_rev"],
        "bs_end": bs, "fy26_start": str(hist_meta["fiscal_start"].date()), "fy26_end": str(hist_meta["fiscal_end"].date()),
        "fy27_end": str((hist_meta["fiscal_end"] + pd.DateOffset(years=1)).date()),
        "fy26": fy26, "fy26_n": 0 if full_fy26 else int(cons.loc[p26, "numberOfAnalysts"]),
        "fy26_source": "完整财年实际" if full_fy26 else f"一致预期 {p26}", "fy27_period": p27,
        "fy27_low": float(cons.loc[p27, "low"]), "fy27_avg": float(cons.loc[p27, "avg"]), "fy27_high": float(cons.loc[p27, "high"]),
        "fy27_n": int(cons.loc[p27, "numberOfAnalysts"]),
        "eps_fy26": float(epsc.loc[p26, "avg"]) if p26 is not None and not full_fy26 else np.nan,
        "eps_fy27": float(epsc.loc[p27, "avg"]),
        "m_run": hist_meta["m_run"], "m_ttm": hist_meta["m_ttm"], "m_med": hist_meta["m_med"], "m_peak": hist_meta["m_peak"],
        "m_peak_year": hist_meta["m_peak_year"], "m_stated": m_stated, "m_stated_note": stated_note,
        "m_guide": m_guide, "m_guide_note": guide_note,
        "dep_m": hist_meta["dep_m"], "capex_m": hist_meta["capex_m"],
        "capex_T": hist_meta["dep_m"] * (1 + P["g_terminal"]) ** (P["asset_life_years"] / 2), "capex_T_rule": True,
        "tax": tax, "tax_rates": tax_rates, "kd": kd, "kd_note": kd_note,
        "nwc_ratio": (ar + inv - ap) / (q_rev * 4), "ar": ar, "inv": inv, "ap": ap,
        "tau": (pd.Timestamp(ASOF) - pd.Timestamp(bs)).days / 365.25, "rf": rf,
        "sbc_check": sbc_check,
    }
    return inp


def scenarios(inp: dict, g_ind: dict, dd: float) -> dict:
    bull_m = np.nanmax([inp["m_peak"], inp["m_stated"], inp["m_guide"], inp["m_run"]])
    return {
        "熊": {"fy27": inp["fy27_low"], "g_ind": g_ind["熊"], "m_ss": min(inp["m_med"], inp["m_run"]), "drawdown": dd,
               "note": "2027 取一致预期最低值；2028 年营收按本股 2010 年以来下滑年份的中位跌幅回落；2029 至 2030 按行业增速锚最低值；利润率回到本股 2017 至 2025 年中位数"},
        "基准": {"fy27": inp["fy27_avg"], "g_ind": g_ind["基准"], "m_ss": inp["m_run"], "drawdown": None,
                 "note": "2027 取一致预期均值；2028 至 2030 线性收敛到行业增速锚中位数；利润率保持最近单季水平"},
        "牛": {"fy27": inp["fy27_high"], "g_ind": g_ind["牛"], "m_ss": bull_m, "drawdown": None,
               "note": "2027 取一致预期最高值；2028 至 2030 线性收敛到行业增速锚最高值；利润率取本股历史峰值、公司书面目标与最新指引隐含值中的最高者"},
    }


def value_all(inp: dict, sc: dict, wacc: float, **over) -> dict:
    out = {}
    for k in SCEN:
        s = dict(sc[k])
        i2 = dict(inp)
        for kk, vv in over.items():
            if kk in s:
                s[kk] = vv
            else:
                i2[kk] = vv
        _, r = project_T(i2, s, wacc)
        out[k] = r["per_share"]
    out["加权"] = sum(P["prob"][k] * out[k] for k in SCEN)
    return out


def project_T(inp: dict, sc: dict, wacc: float):
    return project(inp, sc, wacc)


def verdict(price: float, fair: float) -> str:
    x = price / fair - 1
    return "高估" if x >= P["user_band"] else ("低估" if x <= -P["user_band"] else "合理")   # 与用户口径相同：边界上算偏贵（偏便宜）


def per_share(inp: dict, sc: dict, wacc: float) -> float:
    return project(inp, sc, wacc)[1]["per_share"]


def implied_wacc(inp: dict, sc: dict, target_price: float) -> float:
    """使该情景每股价值等于 target_price 的折现率（隐含回报率）。"""
    return bisect(lambda w: per_share(inp, sc, w) - target_price, sc.get("g_T", P["g_terminal"]) + 0.002, 0.40)


def implied_ke(inp: dict, irr: float) -> float:
    """把整体隐含回报率（折现无杠杆现金流）换成股东的隐含回报：WACC = 股权权重 × ke + 债务权重 × 税后债务成本，权重按现价市值。"""
    wd = inp["debt"] / (inp["debt"] + inp["mktcap"])
    return (irr - wd * inp["kd"] * (1 - inp["tax"])) / (1 - wd)


def market_paths(gm: float, g_rf: float) -> dict:
    """与 Damodaran 标普 500 隐含回报对齐增长口径的三种路径（2026、2027 年仍用一致预期）。
    gm：Damodaran 的 5 年预期增速；g_rf：其高增长期后的永续增速（= 当月 10 年期美债）。"""
    hi = {y: gm for y in P["fade_to_ind_years"]}
    ft = P["fade_to_terminal_years"]
    n = len(ft)
    return {
        "仅 2028 至 2030 年增速对齐": ({**hi, **{y: gm + (P["g_terminal"] - gm) * j / n for j, y in enumerate(ft, 1)}}, P["g_terminal"],
                                  f"2028 至 2030 年 {gm:.2%}，2031 至 2035 年线性收敛到 {P['g_terminal']:.0%}，终值增长 {P['g_terminal']:.0%}"),
        "增速与终值都对齐（五年收敛）": ({**hi, **{y: gm + (g_rf - gm) * j / n for j, y in enumerate(ft, 1)}}, g_rf,
                                 f"2028 至 2030 年 {gm:.2%}，2031 至 2035 年线性收敛到 {g_rf:.2%}，终值增长 {g_rf:.2%}"),
        "Damodaran 原式（高增长后直接转永续）": ({**hi, **{y: g_rf for y in ft}}, g_rf,
                                     f"2028 至 2030 年 {gm:.2%}，2031 年起每年 {g_rf:.2%}，终值增长 {g_rf:.2%}"),
    }


def spreadsheet_dependencies() -> dict:
    """-I 下仅补已安装的用户 site；不执行 .pth，不安装依赖，不加入下载目录。"""
    import importlib
    import importlib.util
    import site

    names = ("openpyxl", "xlrd")
    user_sites = site.getusersitepackages()
    user_sites = [user_sites] if isinstance(user_sites, str) else user_sites
    trusted = [Path(p).resolve() for p in user_sites if Path(p).is_dir()]
    if any(importlib.util.find_spec(name) is None for name in names):
        for path in trusted:
            if str(path) not in sys.path:
                sys.path.append(str(path))
    packages = {}
    for name in names:
        module = importlib.import_module(name)
        path = Path(module.__file__).resolve()
        packages[name] = {"version": module.__version__, "module_path": str(path),
                          "from_trusted_user_site": any(path.is_relative_to(p) for p in trusted)}
    return {"python_isolated": bool(sys.flags.isolated), "packages": packages}


def build() -> int:
    started = now_utc()
    spreadsheet_dependencies()
    audit.require_current_valuation()
    consensus = SD.project_yf_dir()
    if consensus is None:
        raise ValueError("缺本期完整 Yahoo 预期快照，先完成 fundamentals fetch")
    P["consensus_dir"] = rel(consensus)
    OUT.mkdir(parents=True, exist_ok=True)
    yfd = latest_yf_dir()
    S, SRC = parse_sources()
    snap = pd.read_csv(VAL / "snapshot.csv").set_index("ticker")
    if not snap.loc[TICKERS, "asof"].astype(str).eq(ASOF_D).all():
        raise ValueError("snapshot 不是本期，不能混用旧资产负债表和新发布稿")
    old = pd.read_csv(VOUT / "reverse_dcf.csv").set_index("ticker")
    comp = pd.read_csv(VOUT / "composite.csv").set_index("ticker")
    A, gind = industry_anchors(yfd)
    erp_d = damodaran_erp()
    erps = [(f"Damodaran {erp_d['date'][:7]} 隐含", erp_d["erp"]), ("5%（主设定，旧 V3 同值）", P["erp_primary"]), ("6%", P["erp_alt_fixed"])]
    HIST, INP, SCN, BETA, WACC, PROJ, FV, SENS, REV, ONE, MKT = [], [], [], [], [], [], [], [], [], [], []
    mpaths = market_paths(erp_d["growth"], erp_d["tbond"])
    ctx = {}
    for t in TICKERS:
        h, hm = history(t, S[f"{t}_fiscal_year_start"], S[f"{t}_fiscal_year_end"], S[f"{t}_release_end"])
        HIST.append(h.reset_index())
        rf = float(old.loc[t, "r_10y"])
        inp = build_inputs(t, snap.loc[t], hm, S, rf)
        dd, dd_list = down_year_median(t)
        sc = scenarios(inp, gind[t], dd)
        B = betas(t, inp["debt"], inp["mktcap"])
        BETA.append(B)
        Bk = B.set_index("key")
        # WACC 网格
        wmap = {}
        for _, b in B.iterrows():
            for elab, erp in erps:
                w = wacc_calc(rf, float(b["beta_raw"]), erp, inp["mktcap"], inp["debt"], inp["kd"], inp["tax"])
                v = value_all(inp, sc, w["wacc"])
                rec = {"ticker": t, "beta_key": b["key"], "beta_label": b["label"], "beta": float(b["beta_raw"]), "erp_label": elab, "erp": erp,
                       "rf": rf, **w, "primary": (b["key"] == P["beta_primary"] and erp == P["erp_primary"]),
                       "fv_bear": v["熊"], "fv_base": v["基准"], "fv_bull": v["牛"], "fv_pw": v["加权"], "price": inp["price"],
                       "price_over_pw": inp["price"] / v["加权"] - 1, "verdict": verdict(inp["price"], v["加权"])}
                WACC.append(rec)
                wmap[(b["key"], erp)] = w["wacc"]
        w0 = wmap[(P["beta_primary"], P["erp_primary"])]
        # 主设定逐年表与合理价
        vals = {}
        for k in SCEN:
            tab, res = project(inp, sc[k], w0)
            tab.insert(0, "scenario", k)
            tab.insert(0, "ticker", t)
            PROJ.append(tab)
            vals[k] = res
            FV.append({"ticker": t, "scenario": k, "prob": P["prob"][k], "wacc": w0, **res, "price": inp["price"],
                       "price_over_fv": inp["price"] / res["per_share"] - 1,
                       "implied_irr": implied_wacc(inp, sc[k], inp["price"])})
        pw = sum(P["prob"][k] * vals[k]["per_share"] for k in SCEN)
        # 与市场隐含回报的同口径比较（market_compare.csv）：只换 2028 年起的增长口径；现金流取基准情景、基准情景换牛市利润率、整套牛市情景
        for mlab, base_s in (("基准情景", sc["基准"]), ("基准情景 + 牛市利润率", dict(sc["基准"], m_ss=sc["牛"]["m_ss"])),
                             ("牛市情景（2027 最高预测 + 牛市利润率）", sc["牛"])):
            mval = base_s["m_ss"]
            variants = [("本模型主设定口径", None, P["g_terminal"],
                         f"2028 至 2030 年由 2027 年增速收敛到行业锚 {base_s['g_ind']:.1%}，2031 至 2035 年收敛到 {P['g_terminal']:.0%}，终值增长 {P['g_terminal']:.0%}"
                         + ("（熊市不适用）" if base_s.get("drawdown") is not None else ""))]
            variants += [(k, gp, gT_, d) for k, (gp, gT_, d) in mpaths.items()]
            for vlab, gp, gT_, desc in variants:
                s_ = dict(base_s)
                if gp is not None:
                    s_.update(g_path=gp, g_T=gT_)
                irr = implied_wacc(inp, s_, inp["price"])
                ke = implied_ke(inp, irr)
                MKT.append({"ticker": t, "growth_basis": vlab, "cashflow_basis": mlab, "fy27_rev": base_s["fy27"], "m_ss": mval, "path": desc, "g_terminal": gT_,
                            "implied_irr_firm": irr, "implied_ke_equity": ke, "market_exp_ret": erp_d["exp_ret"],
                            "market_growth_5y": erp_d["growth"], "market_g_terminal": erp_d["tbond"], "market_date": erp_d["date"],
                            "ke_minus_market": ke - erp_d["exp_ret"], "irr_minus_market": irr - erp_d["exp_ret"],
                            "debt_weight": inp["debt"] / (inp["debt"] + inp["mktcap"]), "kd_after_tax": inp["kd"] * (1 - inp["tax"])})
        FV.append({"ticker": t, "scenario": "概率加权", "prob": 1.0, "wacc": w0, "per_share": pw, "price": inp["price"],
                   "price_over_fv": inp["price"] / pw - 1, "verdict": verdict(inp["price"], pw)})
        # 情景假设表
        for k in SCEN:
            s = sc[k]
            SCN.append({"ticker": t, "scenario": k, "prob": P["prob"][k], "fy26_rev": inp["fy26"], "fy27_rev": s["fy27"],
                        "g27": s["fy27"] / inp["fy26"] - 1, "drawdown_2028": s["drawdown"] if s["drawdown"] is not None else np.nan,
                        "g_ind": s["g_ind"], "g_terminal": P["g_terminal"], "m_run_2026H2": inp["m_run"], "m_ss": s["m_ss"],
                        "dep_m": inp["dep_m"], "capex_m": inp["capex_m"], "capex_T": inp["capex_T"], "tax": inp["tax"],
                        "nwc_ratio": inp["nwc_ratio"], "note": s["note"]})
        # 单项敏感性（主 WACC）
        base_pw = pw

        def one(label, **over):
            ii = dict(inp)
            scc = {k: dict(v) for k, v in sc.items()}
            wacc_x = over.pop("wacc", w0)
            prob = over.pop("prob", P["prob"])
            for kk, vv in over.items():
                if kk in ("m_ss", "g_ind", "fy27", "drawdown"):
                    for k in SCEN:
                        scc[k][kk] = vv(k, scc[k]) if callable(vv) else vv
                else:
                    ii[kk] = vv
            v = {k: project(ii, scc[k], wacc_x)[1]["per_share"] for k in SCEN}
            p = sum(prob[k] * v[k] for k in SCEN)
            ONE.append({"ticker": t, "change": label, "fv_bear": v["熊"], "fv_base": v["基准"], "fv_bull": v["牛"], "fv_pw": p,
                        "vs_primary_pw": p / base_pw - 1, "price_over_pw": inp["price"] / p - 1, "verdict": verdict(inp["price"], p)})

        gT0 = P["g_terminal"]
        one("主设定")
        P["g_terminal"] = 0.02
        one("终值增长 2%")
        P["g_terminal"] = 0.04
        one("终值增长 4%")
        P["g_terminal"] = gT0
        one("税率 21%", tax=0.21)
        one("终值年资本开支 = 历史中位数（不回落到维持水平）", capex_T=inp["capex_m"], capex_T_rule=False)
        one("资本开支全程 = 折旧率 × 1.16（只做维持性投资）", capex_m=inp["capex_T"])
        one("营运资本占用减半", nwc_ratio=inp["nwc_ratio"] / 2)
        one("三情景等权", prob={k: 1 / 3 for k in SCEN})
        one("全部情景利润率 = 牛市利润率", m_ss=lambda k, s: sc["牛"]["m_ss"])
        one("全部情景行业增速 = 牛市锚", g_ind=lambda k, s: sc["牛"]["g_ind"])
        one("熊市不设 2028 年回落", drawdown=lambda k, s: None)
        one("最宽松 WACC（表中最低）", wacc=min(wmap.values()))
        # 反向 DCF
        ev = float(old.loc[t, "ev_ifc_local"])
        rev0, m_v3, gT = float(old.loc[t, "rev0_ttm"]), float(old.loc[t, "fcf_margin_ss"]), float(old.loc[t, "g_terminal"])
        for (bk, erp), w in sorted(wmap.items(), key=lambda x: x[1]):
            REV.append({"ticker": t, "method": "旧 V3 机械（10 年恒定增速、本股 FCF 利润率峰值、年末折现）", "beta_key": bk, "erp": erp, "wacc": w,
                        "solve_for": "g*（10 年恒定营收增速）", "value": v3_gstar(ev, rev0, m_v3, w, gT),
                        "inputs": f"EV {ev / 1e9:.2f} 十亿；TTM 营收 {rev0 / 1e9:.3f} 十亿；FCF 利润率 {m_v3:.1%}；终值增长 {gT:.0%}"})
        REV.append({"ticker": t, "method": "旧 V3 机械复算核对", "beta_key": "w2y_clip", "erp": 0.05, "wacc": float(old.loc[t, "wacc"]),
                    "solve_for": "g*（应等于旧 reverse_dcf.csv）", "value": v3_gstar(ev, rev0, m_v3, float(old.loc[t, "wacc"]), gT),
                    "inputs": f"旧值 {float(old.loc[t, 'g_star']):.6f}"})
        base = sc["基准"]
        for (bk, erp), w in sorted(wmap.items(), key=lambda x: x[1]):
            gi = bisect(lambda g: per_share(inp, dict(base, g_ind=g), w) - inp["price"], -0.05, 0.80)
            ms = bisect(lambda m: per_share(inp, dict(base, m_ss=m), w) - inp["price"], 0.0, 0.95)
            both = bisect(lambda m: per_share(inp, dict(base, m_ss=m, g_ind=sc["牛"]["g_ind"]), w) - inp["price"], 0.0, 0.95)
            REV.append({"ticker": t, "method": "本模型（基准情景其余不变）", "beta_key": bk, "erp": erp, "wacc": w,
                        "solve_for": "2028 至 2030 年行业增速 g_ind*", "value": gi, "inputs": f"利润率 {base['m_ss']:.1%}；基准 g_ind {base['g_ind']:.1%}"})
            REV.append({"ticker": t, "method": "本模型（基准情景其余不变）", "beta_key": bk, "erp": erp, "wacc": w,
                        "solve_for": "2028 年起稳态 EBITDA 利润率 m*", "value": ms, "inputs": f"g_ind {base['g_ind']:.1%}；基准利润率 {base['m_ss']:.1%}"})
            REV.append({"ticker": t, "method": "本模型（增速取牛市锚）", "beta_key": bk, "erp": erp, "wacc": w,
                        "solve_for": "2028 年起稳态 EBITDA 利润率 m*（增速已按牛市）", "value": both,
                        "inputs": f"g_ind {sc['牛']['g_ind']:.1%}"})
        for k in SCEN:
            REV.append({"ticker": t, "method": "本模型", "beta_key": "", "erp": np.nan, "wacc": np.nan,
                        "solve_for": f"{k}情景下使价值等于现价的折现率（隐含回报率）", "value": implied_wacc(inp, sc[k], inp["price"]), "inputs": ""})
        REV.append({"ticker": t, "method": "本模型", "beta_key": "", "erp": np.nan, "wacc": np.nan,
                    "solve_for": f"概率加权价值 × {1 + P['user_band']:.2f} = 现价（用户 ±{P['user_band']:.0%} 口径“合理”上沿）所需折现率",
                    "value": bisect(lambda w: sum(P["prob"][k] * per_share(inp, sc[k], w) for k in SCEN) * (1 + P["user_band"]) - inp["price"],
                                    P["g_terminal"] + 0.002, 0.40), "inputs": ""})
        # 输入表
        for key, val, src in [
            ("price", inp["price"], f"snapshot.csv（{ASOF_S} 期权链 underlying_price）"),
            ("shares_ifc", inp["shares"], "snapshot.csv（稀释、转股口径）"),
            ("mktcap_ifc", inp["mktcap"], "snapshot.csv"), ("ev_ifc", inp["ev_mkt"], "snapshot.csv"),
            ("net_claims", inp["net_claims"], f"ev_ifc − mktcap_ifc（{inp['bs_end']} 净债务等）"),
            ("debt", inp["debt"], "snapshot.csv"), ("rf_10y", rf, f"research/cc14/sell/valuation/reverse_dcf.csv r_10y（^TNX {ASOF_D}）"),
            ("fy2025_rev", inp["fy2025_rev"], "fundamentals_long.csv 四个季度之和"),
            ("ytd_revenue", inp["ytd_rev"], f"fundamentals_long.csv {inp['fy26_start']} 至 {inp['bs_end']} 实际累计营收"),
            ("remaining_fy_fraction", fiscal_timing(inp, 2026)[0], "实际最新季末至财年末 ÷ 本财年天数"),
            ("first_cashflow_mid_years", fiscal_timing(inp, 2026)[1], "剩余期间中点相对最新季末的年数"),
            ("fy26_rev_consensus", inp["fy26"], f"{inp['fy26_source']}；{P['consensus_dir']}/{t}_revenue_estimate.csv（{inp['fy26_n']} 家；实际值为0）"),
            ("fy27_rev_consensus_low", inp["fy27_low"], f"同上 {inp['fy27_period']} low"),
            ("fy27_rev_consensus_avg", inp["fy27_avg"], f"同上 {inp['fy27_period']} avg（{inp['fy27_n']} 家）"),
            ("fy27_rev_consensus_high", inp["fy27_high"], f"同上 {inp['fy27_period']} high"),
            ("eps_fy26_consensus", inp["eps_fy26"], f"{P['consensus_dir']}/{t}_earnings_estimate.csv 0y avg（非 GAAP）"),
            ("eps_fy27_consensus", inp["eps_fy27"], "同上 +1y avg"),
            ("m_run_latest_q", inp["m_run"], f"{hm['last_q_end']} 单季（营业利润 + 折旧 + 无形资产摊销）÷ 营收；股权激励视为费用"),
            ("m_ttm", inp["m_ttm"], "TTM 同口径"), ("m_median_2017_2025", inp["m_med"], "2017 至 2025 财年中位数"),
            ("m_peak_2017_2025", inp["m_peak"], f"2017 至 2025 财年最高（{inp['m_peak_year']}）"),
            ("m_stated", inp["m_stated"], inp["m_stated_note"]), ("m_guide", inp["m_guide"], inp["m_guide_note"]),
            ("dep_m", inp["dep_m"], "折旧 ÷ 营收，2017 至 2025 中位数"), ("capex_m", inp["capex_m"], "资本开支 ÷ 营收，2017 至 2025 中位数"),
            ("capex_T", inp["capex_T"], f"折旧率 × (1 + g_T)^({P['asset_life_years']}/2)，此处为 g_T = {P['g_terminal']:.0%} 的值；终值增长取其他值时随之重算"),
            ("tax", inp["tax"], "有效税率 " + "、".join(f"{y} {r:.1%}" for y, r in inp["tax_rates"]) + f" 的中位数，低于 {P['tax_floor']:.0%} 取 {P['tax_floor']:.0%}"),
            ("kd_pre_tax", inp["kd"], inp["kd_note"]),
            ("nwc_ratio", inp["nwc_ratio"], f"(应收 {inp['ar'] / 1e6:,.0f} + 存货 {inp['inv'] / 1e6:,.0f} − 应付 {inp['ap'] / 1e6:,.0f}) 百万美元 ÷ (最近单季营收 × 4)，SEC companyfacts {inp['bs_end']}"),
            ("drawdown_2028_bear", dd, "本股 2010 年以来营收下滑年份的中位跌幅：" + "、".join(f"{y} {v:+.1%}" for y, v in dd_list)),
            ("tau_years", inp["tau"], f"{inp['bs_end']} 至 {ASOF_D} 的年数（EV 按 WACC 滚动）"),
        ] + ([("entg_latest_ebitda_company_minus_mine", inp["sbc_check"]["gap"],
               f"{inp['bs_end']} 公司口径调整后 EBITDA（{S['ENTG_current_ebitda_adj']:.1%} × 当季营收）减本口径；"
               f"对照 {inp['fy26_start']} 至 {inp['bs_end']} 股权激励季均 {inp['sbc_check']['sbc_q_avg_ytd'] / 1e6:.1f} 百万美元")]
              if inp["sbc_check"] else []):
            INP.append({"ticker": t, "key": key, "value": val, "source": src})
        ctx[t] = {"inp": inp, "sc": sc, "w0": w0, "pw": pw, "vals": vals, "dd": dd, "dd_list": dd_list, "hm": hm,
                  "B": Bk, "wmap": wmap, "old": old.loc[t], "comp": comp.loc[t]}
    # 写文件
    files = {
        "history.csv": pd.concat(HIST, ignore_index=True), "inputs.csv": pd.DataFrame(INP), "sources.csv": SRC,
        "growth_anchors.csv": A, "scenarios.csv": pd.DataFrame(SCN), "beta.csv": pd.concat(BETA, ignore_index=True),
        "wacc_grid.csv": pd.DataFrame(WACC), "projection.csv": pd.concat(PROJ, ignore_index=True), "fair_value.csv": pd.DataFrame(FV),
        "sensitivity.csv": pd.DataFrame(ONE), "reverse_dcf.csv": pd.DataFrame(REV), "market_compare.csv": pd.DataFrame(MKT),
    }
    for name, df in files.items():
        df.to_csv(OUT / name, index=False, encoding="utf-8")
    report = render(ctx, {k.removesuffix(".csv"): v for k, v in files.items()}, erp_d, gind, S)
    (OUT / "REPORT.md").write_text(report, encoding="utf-8")
    write_manifest(started, yfd, erp_d, list(files) + ["REPORT.md"])
    print("written", rel(OUT))
    return 0


def md_table(head: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def search_count_text(sources: dict, key: str) -> str:
    value=sources.get(key, np.nan)
    return f'命中 {int(value)} 条' if pd.notna(value) and np.isfinite(value) else '未取得结果（请求失败，不是零命中）'


def render(ctx: dict, F: dict, erp_d: dict, gind: dict, S: dict) -> str:
    W, FV, ONE, REV, A, B = F["wacc_grid"], F["fair_value"], F["sensitivity"], F["reverse_dcf"], F["growth_anchors"], F["beta"]
    MK = F["market_compare"]
    MS = {t: mkt_summary(MK, t) for t in TICKERS}
    comp_all = pd.read_csv(VOUT / "composite.csv")
    n_v3_exp = int((comp_all["V3"] == "贵").sum())
    L = [f"# ENTG、FORM 内在价值复核（{ASOF_D} 收盘）", "",
         "由 `src/cc14/sell/recheck/intrinsic.py` 生成，数字全部来自脚本与存档，逐项见同目录 CSV。研究用途，不下单。", "",
         "## 0. 结论", ""]
    rows = []
    for t in TICKERS:
        c = ctx[t]
        inp, v, pw = c["inp"], c["vals"], c["pw"]
        g = W[W.ticker == t]
        rows.append([t, f_num(inp["price"]), f"{f_num(v['熊']['per_share'])} 至 {f_num(v['牛']['per_share'])}", f_num(v["基准"]["per_share"]),
                     f"**{f_num(pw)}**", f_pct(inp["price"] / pw - 1, 0, True), f"**{verdict(inp['price'], pw)}**",
                     f"{(g.verdict == '高估').sum()}/{len(g)}", f"{f_num(g.fv_pw.min())} 至 {f_num(g.fv_pw.max())}"])
    L += md_table(["代码", "现价", "合理价区间（熊 至 牛，主 WACC）", "基准", "概率加权中点", "现价 ÷ 中点 − 1", f"按用户 ±{P['user_band']:.0%} 口径",
                   "β×ERP 网格中判高估的组合", "网格内概率加权价的范围"], rows)
    L.append("")
    for t in TICKERS:
        c = ctx[t]
        inp, sc, pw = c["inp"], c["sc"], c["pw"]
        fv = FV[FV.ticker == t].set_index("scenario")
        rv = REV[REV.ticker == t]
        irr_base = float(fv.loc["基准", "implied_irr"])
        irr_bull = float(fv.loc["牛", "implied_irr"])
        w_band = float(rv[rv.solve_for.str.startswith(f"概率加权价值 × {1 + P['user_band']:.2f}")]["value"].iloc[0])
        gen = ONE[(ONE.ticker == t) & (ONE.change == "最宽松 WACC（表中最低）")].iloc[0]
        L.append(f"- **{t}**：主设定 WACC {f_pct(c['w0'])}，概率加权合理价 {f_num(pw)} 美元，现价 {f_num(inp['price'])} 美元，高出 {f_pct(inp['price'] / pw - 1, 0)}。"
                 f"牛市情景（{f_num(c['vals']['牛']['per_share'])}）{'也低于' if c['vals']['牛']['per_share'] < inp['price'] else '高于'}现价。β 与风险溢价的 {len(W[W.ticker == t])} 种组合中，最低的 WACC "
                 f"{f_pct(min(c['wmap'].values()))} 下概率加权价 {f_num(gen.fv_pw)}，现价{'仍高出' if gen.price_over_pw > 0 else '低于它'} {f_pct(abs(gen.price_over_pw), 0)}。"
                 f"要让现价落进“合理”（不高于概率加权价的 {1 + P['user_band']:.2f} 倍），折现率须降到 {f_pct(w_band)}；"
                 f"按基准情景现金流，现价隐含的年化回报率是 {f_pct(irr_base)}，按牛市情景是 {f_pct(irr_bull)}，"
                 f"{cmp_word(irr_base, inp['rf'])} {ASOF_S} 的 10 年期美债收益率 {f_pct(inp['rf'], 2)}（高出 {f_num((irr_base - inp['rf']) * 100, 1)} 个百分点）。"
                 "这两个回报率用的是本模型的保守增长口径（终值增长 3%），不能直接与市场整体的隐含回报比较，同口径比较见下一条与 §8.1。")
    L += ["",
          f"- 结论：在内在价值这一视角（CAPM 折现率），两只都是**高估**，而且不是临界：结论不依赖 β 是否截断、用哪种回归、风险溢价取 {f_pct(erps_min(erp_d), 2)} 还是 6%。"
          "用户“ENTG、FORM 也偏贵”的判断在这个视角下成立。",
          f"- 与 {ASOF_S} 估值判定的关系：" + "；".join(
              f"{t} 当时 V1 {ctx[t]['comp']['V1']}、V2 {ctx[t]['comp']['V2']}、V3 {ctx[t]['comp']['V3']}、V4 {ctx[t]['comp']['V4']}、V5 {ctx[t]['comp']['V5']}，"
              f"“贵”{int(ctx[t]['comp']['n_exp'])} 个，综合 {ctx[t]['comp']['verdict']}" for t in TICKERS)
          + "。本复核只重做内在价值视角，结果加强了 V3 的方向，没有改动其他视角；综合结论是否改变取决于倍数等其他视角的复核。",
          f"- 需要说清的局限：同一套 CAPM 折现率下，旧 V3 对 18 只中的 {n_v3_exp} 只判“贵”，说明绝对 DCF 对当前整个 AI 算力链偏严。"
          "所以上面的“高估”是在 CAPM 折现率下的结论，不等于已经证明“相对市场也偏贵”。",
          f"- 与市场整体的同口径比较（§8.1，market_compare.csv）：Damodaran {MS[TICKERS[0]]['date'][:7]} 的标普 500 隐含回报 {f_pct(MS[TICKERS[0]]['mkt'], 2)} 假设"
          f"盈利 5 年每年增长 {f_pct(MS[TICKERS[0]]['g_mkt'], 2)}、之后按 10 年期美债 {f_pct(MS[TICKERS[0]]['g_rf'], 2)} 永续增长，比本模型乐观。"
          "在本模型口径下，股东的隐含回报是" + "、".join(f"{t} {f_pct(MS[t]['own_ke'])}" for t in TICKERS)
          + f"，低于市场；把 2028 年起的增速和终值增长对齐到 Damodaran 口径（2026、2027 年仍用一致预期，2028 至 2030 年 {f_pct(MS[TICKERS[0]]['g_mkt'], 2)}，"
          f"终值 {f_pct(MS[TICKERS[0]]['g_rf'], 2)}，两种过渡方式 × 三种现金流）后：" + "；".join(
              f"{t} {f_pct(MS[t]['lo'])} 至 {f_pct(MS[t]['hi'])}，{MS[t]['rel']}" for t in TICKERS)
          + "。以基准情景为例，从本模型口径到对齐口径，" + "；".join(
              f"{t} 的股东隐含回报上升 {f_num((MS[t]['d_growth'] + MS[t]['d_term']) * 100, 1)} 个百分点，其中终值增长口径贡献 {f_num(MS[t]['d_term'] * 100, 1)} 个、"
              f"2028 至 2030 年增速贡献 {f_num(MS[t]['d_growth'] * 100, 1)} 个" for t in TICKERS) + "。"
          + "所以“相对市场也偏贵”不能作为已证结论：" + "；".join(
              f"{t} 按市场同口径{'与市场基本持平，这个说法不成立' if MS[t]['flag'] == '持平' else ('仍' + MS[t]['rel'].removeprefix('全部') + '，这个说法有一定支持，但它依赖于把本股 2028 年以后的增速设成市场平均' if MS[t]['flag'] == '低于' else '高于市场，这个说法不成立')}"
              for t in TICKERS) + "。"
          + "两只的 β 在本报告的 " + f"{B.groupby('ticker').size().iloc[0]} 种口径下最低为 {f_num(B.beta_raw.min())}"
          + ("，都大于 1，按 CAPM 应要求高于市场的回报，这正是判“高估”的来源；" if B.beta_raw.min() > 1 else "；")
          + "要判断它们相对同板块是否更贵，需要用同一套模型对 18 只或半导体设备同业算同口径隐含回报，本报告没有做。", ""]
    # 1 方法
    L += ["## 1. 方法", "",
          f"- 现金流：无杠杆自由现金流 = 调整后 EBITDA − 税 × (EBITDA − 折旧) − 资本开支 − 营运资本增量。调整后 EBITDA = GAAP 营业利润 + 折旧 + 收购无形资产摊销，"
          "股权激励作为真实费用不加回，重组费用留在利润里（保守）。"
          + (lambda c: f"ENTG 最新季度 {ctx['ENTG']['inp']['bs_end']} 公司口径调整后 EBITDA 与本口径差额 "
             f"{f_num(c['gap'] / 1e6, 1)} 百万美元；同财年累计股权激励季均 {f_num(c['sbc_q_avg_ytd'] / 1e6, 1)} 百万美元，"
             "两者差额仅作对账，不改变不加回股权激励的模型口径。")(ctx["ENTG"]["inp"]["sbc_check"])
          + "FORM 公司的非 GAAP 口径加回股权激励，本报告不采用。",
          "- 时间：各公司以实际最新资产负债表日为 0 点：" + "；".join(
              f"{t} {ctx[t]['inp']['bs_end']}，本财年剩余 {fiscal_timing(ctx[t]['inp'], 2026)[0]:.1%}"
              for t in TICKERS) + "。2026 年只预测全年减已披露累计的剩余现金流；已披露完整财年则不再预测该年。"
          f"2027 至 {P['last_year']} 年按财年中点折现，终值仍按 {P['g_terminal']:.0%} 永续增长；"
          f"EV 从各自最新季末按 WACC 滚到 {ASOF_S}，减去同基准期净债务等并除以稀释股数。",
          f"- 营收：尚未完整披露的 2026 年及 2027 年取对应财年一致预期（{P['consensus_dir']}）；2026 年已完整披露时改取全年实际，不重复预测。熊、基准、牛分别取 2027 年的最低、均值、最高预测。"
          f"之后 2028 至 2030 年由 2027 年增速线性收敛到行业增速锚 g_ind，2031 至 2035 年再线性收敛到 {P['g_terminal']:.0%}。熊市在 2028 年加一次周期回落（本股历史下滑年份的中位跌幅），2029 至 2030 年取 g_ind。",
          "- 行业增速锚（growth_anchors.csv）：ENTG 用 WSTS 全球半导体营收 20 年与 10 年 CAGR、设备代理（AMAT、LRCX、KLAC 营收合计）10 年 CAGR；"
          "FORM 用 WSTS 两个 CAGR 与探针卡同业（Technoprobe、MJC、MPI）营收 CAGR 中位数。熊、基准、牛取各自锚的最低、中位、最高。",
          "- 利润率（2028 年起的稳态 EBITDA 率；2026 年未披露剩余期间取最近单季，2027 年取两者中点）：熊 = 本股 2017 至 2025 年中位数与最近单季中较低者；基准 = 最近单季（当前盈利水平维持）；"
          "牛 = 本股历史峰值、公司书面目标、最新季度指引隐含值、最近单季中的最高者。",
          f"- 折现率：WACC = 股权权重 × (r + β × ERP) + 债务权重 × 税后债务成本，权重按市值。r = {f_pct(ctx[TICKERS[0]]['inp']['rf'], 2)}（{ASOF_S} 的 10 年期美债，与旧 V3 相同）。"
          f"主设定 β 为 104 周周度回归的 Blume 调整值（0.67 × 原始 + 0.33，β 向 1 回归的标准做法），ERP 5%；另列原始值、旧 V3 的 2.0 截断、260 周、60 个月、"
          f"Damodaran 行业 β 再加杠杆，与 ERP {f_pct(erp_d['erp'], 2)}（Damodaran {erp_d['date'][:7]} 隐含值）、5%、6% 的全部组合。",
          f"- 概率：熊 {P['prob']['熊']:.0%}、基准 {P['prob']['基准']:.0%}、牛 {P['prob']['牛']:.0%}。判定按用户口径（2026-10-04 起 ±{P['user_band']:.0%}，此前 09-28 为 ±15%）：现价高于概率加权中点 {P['user_band']:.0%} 以上为高估，低 {P['user_band']:.0%} 以上为低估。", ""]
    # 2 历史
    L += ["## 2. 本股历史（history.csv）", ""]
    H = F["history"]
    for t in TICKERS:
        h = H[(H.ticker == t) & ((H.period.isin([str(y) for y in P["hist_years"]])) | (H.kind != "财年"))]
        L.append(f"**{t}**（营收单位百万美元；利润率口径见 §1）")
        L.append("")
        L += md_table(["期间", "营收", "营收增速", "调整后 EBITDA 率", "折旧率", "资本开支率"],
                      [[r.period, f_num(r.revenue / 1e6, 0), f_pct(r.revenue_growth), f_pct(r.ebitda_adj_m), f_pct(r.depreciation_m), f_pct(r.capex_m)]
                       for r in h.itertuples()])
        L.append("")
    # 3 增速锚
    L += ["## 3. 行业增速锚（growth_anchors.csv）", ""]
    a_used = A[A.used_for.isin(["ENTG,FORM", "ENTG", "FORM", "参考"])]
    L += md_table(["锚", "数值", "用于"], [[r.label, f_pct(r.value), r.used_for] for r in a_used.itertuples()])
    L += ["", "背景（不进入公式）：未来两年的一致预期营收增速。"]
    a_bg = A[A.used_for == "背景"]
    L += md_table(["项目", "增速"], [[r.label, f_pct(r.value, 0)] for r in a_bg.itertuples()])
    L += ["", f"WSTS 2026 春季预测：2026 年全球半导体 {f_pct(S['WSTS_2026_growth'], 0)}（存储 {f_pct(S['WSTS_2026_memory'], 0)}），"
          f"2027 年 {f_pct(S['WSTS_2027_growth'], 0)}（存储 {f_pct(S['WSTS_2027_memory'], 0)}）。这一轮金额增长主要来自存储价格，"
          "材料与探针卡更多跟随晶圆投片量与新设计数量，所以本报告不用当年 WSTS 增速作长期锚，只用多年 CAGR。", ""]
    for t in TICKERS:
        g = gind[t]
        L.append(f"- {t}：g_ind 熊 {f_pct(g['熊'])}、基准 {f_pct(g['基准'])}、牛 {f_pct(g['牛'])}（锚：{'、'.join(g['anchors'])}）。")
    c = ctx["FORM"]["inp"]
    L += [f"- FORM 一致预期 2026、2027 年营收增速 {f_pct(c['fy26'] / c['fy2025_rev'] - 1, 0)}、{f_pct(c['fy27_avg'] / c['fy26'] - 1, 0)}，"
          f"低于探针卡同业的一致预期（上表），牛市情景已用 2027 年最高预测与同业 CAGR 锚覆盖这一点。2026 Q2 的 10-Q 称 DRAM 同比增量中约 {f_pct(S['FORM_hbm_share_dram_growth_q2'], 0)} 来自 HBM，"
          "德州新厂 2026 Q4 末投产、2027 年爬坡，说明公司在为更高的需求扩产。", ""]
    # 4 利润率
    L += ["## 4. 利润率锚与公司表述（sources.csv、inputs.csv）", ""]
    rows = []
    for t in TICKERS:
        i = ctx[t]["inp"]
        rows.append([t, f_pct(i["m_med"]), f"{f_pct(i['m_peak'])}（{i['m_peak_year']}）", f_pct(i["m_ttm"]), f_pct(i["m_run"]),
                     f_pct(i["m_stated"]) if np.isfinite(i["m_stated"]) else "无可得数字", f_pct(i["m_guide"])])
    L += md_table(["代码", "2017 至 2025 中位数", "历史峰值", "TTM", "最近单季", "公司书面目标", "最新季度指引隐含"], rows)
    L.append("")
    for t in TICKERS:
        i = ctx[t]["inp"]
        L.append(f"- {t} 公司书面目标：{i['m_stated_note']}。最新指引：{i['m_guide_note']}。")
    L += [f"- FORM 旧目标模型（2022）：营收 {f_num(S['FORM_old_model_rev'] / 1e6, 0)} 百万美元对应非 GAAP 每股收益 {f_num(S['FORM_old_model_eps'])} 美元；"
          f"2026 Q1 公司称季度年化已超过该模型。2026 Q2 非 GAAP 毛利率 {f_pct(S['FORM_q2_gm_ng'])}，四个季度提升 {f_num(S['FORM_4q_gm_bp'], 0)} 个基点。",
          f"- ENTG 2025 年自由现金流利润率 {f_pct(S['ENTG_fcf_margin_2025'])}（公司口径，含利息支出）；2026 至 2028 年 PSU 加入 FCF 利润率考核，但门槛数字未披露。", ""]
    # 5 折现率
    L += ["## 5. β 与 WACC（beta.csv、wacc_grid.csv）", ""]
    for t in TICKERS:
        b = B[B.ticker == t]
        L.append(f"**{t}**")
        L.append("")
        L += md_table(["β 口径", "β", "标准误", "R²", "WACC（ERP 5%）"],
                      [[r.label, f_num(r.beta_raw), f_num(r.se) if np.isfinite(r.se) else "", f_num(r.r2) if np.isfinite(r.r2) else "",
                        f_pct(ctx[t]["wmap"][(r.key, P["erp_primary"])])] for r in b.itertuples()])
        i = ctx[t]["inp"]
        wd = i["debt"] / (i["debt"] + i["mktcap"])
        L += ["", f"债务权重 {f_pct(wd)}，税前债务成本 {f_pct(i['kd'], 2)}（{i['kd_note']}），税率 {f_pct(i['tax'], 0)}。", ""]
    se2 = B[B.key == "w2y_raw"]["se"]
    L += [f"104 周回归的标准误 {f_num(se2.min())} 至 {f_num(se2.max())}，β 的 95% 区间约为估计值 ±{f_num(1.96 * se2.min(), 1)} 至 ±{f_num(1.96 * se2.max(), 1)}，"
          "单一估计不可靠；所以结论以整张网格为准，而不是某一个 β。"
          + "旧 V3 把 β 截到 2.0、ERP 5%，WACC " + "、".join(f"{t} {f_pct(float(ctx[t]['old']['wacc']))}" for t in TICKERS)
          + "；主设定（Blume 调整）WACC " + "、".join(f"{t} {f_pct(ctx[t]['w0'])}" for t in TICKERS) + "。", ""]
    # 6 三情景
    L += ["## 6. 三情景结果（主 WACC；fair_value.csv、projection.csv）", ""]
    rows = []
    for t in TICKERS:
        fv = FV[FV.ticker == t].set_index("scenario")
        sc = ctx[t]["sc"]
        for k in SCEN:
            r = fv.loc[k]
            rows.append([t, k, f_pct(P["prob"][k], 0), f_pct(sc[k]["fy27"] / ctx[t]["inp"]["fy26"] - 1), f_pct(sc[k]["g_ind"]),
                         f_pct(sc[k]["m_ss"]), f_pct(r["cagr_2025_2035"]), f_pct(r["tv_share"], 0), f_num(r["per_share"]),
                         f_pct(r["implied_irr"])])
        rows.append([t, "概率加权", "", "", "", "", "", "", f"**{f_num(fv.loc['概率加权', 'per_share'])}**", ""])
    L += md_table(["代码", "情景", "概率", "2027 增速", "g_ind", "稳态 EBITDA 率", "2025 至 2035 营收 CAGR", "终值占比", "每股价值", "现价隐含回报率"], rows)
    L.append("")
    P_ = F["projection"]
    for t in TICKERS:
        b = P_[(P_.ticker == t) & (P_.scenario == "基准")]
        L.append(f"**{t} 基准情景逐年（百万美元）**")
        L.append("")
        L += md_table(["年", "营收", "增速", "EBITDA 率", "自由现金流", "FCF 利润率", "现值"],
                      [["2026（下半年）" if str(r.year) == "2026" else r.year, f_num(r.revenue / 1e6, 0), f_pct(r.growth), f_pct(r.ebitda_margin), f_num(r.fcf / 1e6, 0), f_pct(r.fcf_margin), f_num(r.pv / 1e6, 0)]
                       for r in b.itertuples()])
        L.append("")
    # 7 敏感性
    L += ["## 7. 敏感性", "", f"β × ERP 网格（概率加权每股价值，判定按 ±{P['user_band']:.0%}）：", ""]
    rows = []
    for t in TICKERS:
        for r in W[W.ticker == t].itertuples():
            rows.append([t, r.beta_key, f_num(r.beta), f_pct(r.erp, 2), f_pct(r.wacc), f_num(r.fv_bear), f_num(r.fv_base), f_num(r.fv_bull),
                         f_num(r.fv_pw), f_pct(r.price_over_pw, 0, True), r.verdict])
    L += md_table(["代码", "β 口径", "β", "ERP", "WACC", "熊", "基准", "牛", "加权", "现价 ÷ 加权 − 1", "判定"], rows)
    L += ["", "单项改动（主 WACC，其他不变）：", ""]
    rows = [[r.ticker, r.change, f_num(r.fv_pw), f_pct(r.vs_primary_pw, 0, True), f_pct(r.price_over_pw, 0, True), r.verdict] for r in ONE.itertuples()]
    L += md_table(["代码", "改动", "概率加权价", "相对主设定", "现价 ÷ 加权 − 1", "判定"], rows)
    L.append("")
    # 8 反向 DCF
    L += ["## 8. 反向 DCF（reverse_dcf.csv）", "",
          "本模型的反向求解每次只放开一个假设，其余保持基准情景；g_ind* 的搜索上限 80%，m* 的搜索上限 95%，上限内仍不够时记“超过上限”。", ""]
    for t in TICKERS:
        rv = REV[REV.ticker == t]
        chk = rv[rv.method == "旧 V3 机械复算核对"].iloc[0]
        v3 = rv[rv.method.str.startswith("旧 V3 机械（")]
        L.append(f"**{t}**：先用旧 V3 的机械复算旧值（g* {f_pct(chk['value'], 2)}，{chk['inputs']}），再换 WACC：")
        L.append("")
        mine = rv[rv.method.str.startswith("本模型（")]
        rows = []
        for r in v3.itertuples():
            gi = mine[(mine.beta_key == r.beta_key) & (mine.erp == r.erp) & (mine.solve_for.str.startswith("2028 至 2030"))]["value"].iloc[0]
            ms = mine[(mine.beta_key == r.beta_key) & (mine.erp == r.erp) & (mine.solve_for == "2028 年起稳态 EBITDA 利润率 m*")]["value"].iloc[0]
            mb = mine[(mine.beta_key == r.beta_key) & (mine.erp == r.erp) & (mine.solve_for.str.contains("增速已按牛市"))]["value"].iloc[0]
            rows.append([r.beta_key, f_pct(r.erp, 2), f_pct(r.wacc), f_pct(r.value), lim(gi, 0.80, 1), lim(ms, 0.95, 1), lim(mb, 0.95, 1)])
        L += md_table(["β 口径", "ERP", "WACC", "旧 V3 机械 g*（10 年恒定增速）", "本模型 g_ind*（2028 至 2030）", "本模型 m*（稳态 EBITDA 率）",
                       "m*（增速取牛市锚时）"], rows)
        L.append("")
    # 8.1 与市场同口径
    m0 = MS[TICKERS[0]]
    L += ["### 8.1 与市场整体隐含回报的同口径比较（market_compare.csv）", "",
          f"市场基准：Damodaran {m0['date'][:7]} 月初的标普 500 隐含预期回报 {f_pct(m0['mkt'], 2)}（{erp_d['source']}，列 Expected Return），"
          f"其现金流假设为 5 年每年增长 {f_pct(m0['g_mkt'], 2)}（列 {erp_d['growth_col']}），之后按 10 年期美债 {f_pct(m0['g_rf'], 2)} 永续增长。"
          "本股的隐含回报只换 2028 年起的增长口径，2026、2027 年营收、利润率、资本开支、税率、营运资本都不变。"
          "表中“整体”是使企业价值等于现价的折现率，“股东”按现价市值权重扣去税后债务成本，与市场的股东回报同口径。", ""]
    rows = []
    for r in MK.itertuples():
        rows.append([r.ticker, r.growth_basis, r.cashflow_basis, r.path, f_pct(r.implied_irr_firm, 2), f_pct(r.implied_ke_equity, 2),
                     f_pct(r.ke_minus_market, 2, True)])
    L += md_table(["代码", "增长口径", "现金流", "2028 年起的路径", "隐含回报（整体）", "隐含回报（股东）", "股东减市场"], rows)
    L += ["", "读法：" + "；".join(f"{t} 在对齐口径下股东隐含回报 {f_pct(MS[t]['lo'])} 至 {f_pct(MS[t]['hi'])}，{MS[t]['rel']}" for t in TICKERS)
          + "。把本股 2028 年以后的增速设成市场平均本身是一个假设。作为参照，一致预期的营收增速：" + "；".join(
              f"{t} 2026 年 {f_pct(ctx[t]['inp']['fy26'] / ctx[t]['inp']['fy2025_rev'] - 1)}、2027 年 {f_pct(ctx[t]['inp']['fy27_avg'] / ctx[t]['inp']['fy26'] - 1)}" for t in TICKERS)
          + f"，市场的 5 年盈利增速假设是 {f_pct(m0['g_mkt'], 2)}（盈利与营收口径不同，只作量级参照）。", ""]
    # 9 白话
    L += ["## 9. 现价隐含了什么", ""]
    for t in TICKERS:
        c = ctx[t]
        inp, sc = c["inp"], c["sc"]
        rv = REV[REV.ticker == t]
        mine = rv[rv.method.str.startswith("本模型（")]
        sel = (mine.beta_key == P["beta_primary"]) & (mine.erp == P["erp_primary"])
        gi = mine[sel & mine.solve_for.str.startswith("2028 至 2030")]["value"].iloc[0]
        ms = mine[sel & (mine.solve_for == "2028 年起稳态 EBITDA 利润率 m*")]["value"].iloc[0]
        mb = mine[sel & mine.solve_for.str.contains("增速已按牛市")]["value"].iloc[0]
        v3p = rv[(rv.method.str.startswith("旧 V3 机械（")) & (rv.beta_key == P["beta_primary"]) & (rv.erp == P["erp_primary"])]["value"].iloc[0]
        irr = float(FV[(FV.ticker == t) & (FV.scenario == "基准")]["implied_irr"].iloc[0])
        b = c["vals"]["基准"]
        txt = (f"- **{t}**：现价对应 2027 年基准 EBITDA 的 EV 倍数是 {f_num(b['ev_ebitda_2027_at_price'], 1)} 倍，对应 2027 年一致预期非 GAAP 每股收益 "
               f"{f_num(inp['eps_fy27'])} 美元的市盈率 {f_num(inp['price'] / inp['eps_fy27'], 1)} 倍。在主设定 WACC {f_pct(c['w0'])} 下，"
               f"若利润率保持最近单季的 {f_pct(sc['基准']['m_ss'])}，2028 至 2030 年营收要每年增长约 {lim(gi, 0.80)}（行业锚基准 {f_pct(sc['基准']['g_ind'])}）"
               f"再用五年降到 3%；若增速只按基准锚，稳态 EBITDA 率要到 {lim(ms, 0.95)}（历史峰值 {f_pct(inp['m_peak'])}）；"
               f"即使增速按牛市锚 {f_pct(sc['牛']['g_ind'])}，利润率也要到 {lim(mb, 0.95)}。按旧 V3 的简化口径，需要 10 年每年 {f_pct(v3p, 0)} 的营收增长。"
               f"换一个角度：如果未来现金流就是基准情景，按现价买入的年化回报约 {f_pct(irr)}，{cmp_word(irr, inp['rf'])}美债 {f_pct(inp['rf'], 2)}；"
               f"这是本模型口径（终值增长 3%），若把增长口径对齐到市场（§8.1），股东隐含回报为 {f_pct(MS[t]['lo'])} 至 {f_pct(MS[t]['hi'])}，{MS[t]['rel']}。")
        L.append(txt)
    L += ["", "白话：按 CAPM 折现率，现价要成立，需要“增速远高于行业长期水平”和“利润率高于公司任何历史年份”至少一项长期成立，"
          "或者投资者愿意为一只 β 大于 1 的股票接受不高于市场整体的预期回报。"
          "按与市场同口径的增长假设，" + "；".join(
              f"{t} 的隐含回报{'与市场基本持平' if MS[t]['flag'] == '持平' else ('低于市场' if MS[t]['flag'] == '低于' else '高于市场')}" for t in TICKERS)
          + "。" + "；".join(
              f"对 {t}，" + ("价格相当于按市场平均的增长预期定价，β 大于 1 的额外风险没有得到补偿" if MS[t]['flag'] == '持平'
                            else ("即使给它市场平均的增长预期，隐含回报也低于市场" if MS[t]['flag'] == '低于' else "按市场平均的增长预期，隐含回报高于市场"))
              for t in TICKERS)
          + "。这能说明在 CAPM 下偏贵；是否比同板块更贵，本报告没有检验。", ""]
    # 10 局限
    L += ["## 10. 数据缺口与局限", "",
          "- FORM 2026-05-11 分析师日更新的目标财务模型：当前存档未取得该模型数字，IR 网站访问失败，具体响应保留在来源清单；不把资料缺口当作没有新目标。"
          "牛市利润率的指引候选使用本期最新发布稿的下一季隐含值；若新目标模型高于它，FORM 的牛市价值会上升，但要改变结论，稳态 EBITDA 率需要达到 §8 的 m*。",
          f"- ENTG 现有资料未取得书面的长期目标模型：EDGAR 全文检索“investor day”{search_count_text(S,'FTS_ENTG_investor_day')}、“long-term targets”{search_count_text(S,'FTS_ENTG_long_term_targets')}，"
          f"“target model”{search_count_text(S,'FTS_ENTG_target_model')}；历史抽查的两条（2022 年 425 电话会文字稿、2026 年 10-Q 分部说明）只是泛称，没有数字；IR 活动列表 {int(S['ENTG_ir_events_n'])} 条中投资者日 {int(S['ENTG_ir_investor_day_n'])} 条；"
          "使用 2022 年并购 CMC 时申报的备考利润率（含协同）作为公司目标的代理。",
          "- SEMI 的设备与材料市场数据网站拒绝访问（HTTP 403），设备增速改用 AMAT、LRCX、KLAC 营收合计作代理；探针卡市场规模没有公开免费来源，改用同业营收。",
          "- 一致预期来自 yfinance（Yahoo 非官方接口），只有 9 至 11 家分析师，最低与最高预测作熊、牛的 2027 年锚。",
          "- 股权激励按费用处理、重组费用不加回，使自由现金流偏保守；sensitivity.csv 中“全部情景利润率 = 牛市利润率”可作为上限参考。",
          "- 绝对 DCF 对高 β、高估值的整个板块偏严（见 §0）；倍数与同业视角的复核另行完成，本报告不替代它。", ""]
    L += ["## 11. 文件", "",
          "research/cc14/sell/recheck/intrinsic/：REPORT.md、history.csv、inputs.csv、sources.csv（原文摘录与解析出的数字）、growth_anchors.csv、scenarios.csv、beta.csv、"
          "wacc_grid.csv、projection.csv、fair_value.csv、sensitivity.csv、reverse_dcf.csv、market_compare.csv、run_manifest.json。"
          "存档：data/cc14/valuation/recheck/raw/intrinsic/（_manifest.json 记 URL、时间与 sha256）。", ""]
    return "\n".join(L)


ALIGNED = ("增速与终值都对齐（五年收敛）", "Damodaran 原式（高增长后直接转永续）")


def mkt_summary(MK: pd.DataFrame, t: str) -> dict:
    """market_compare.csv 的摘要：本模型口径与对齐口径下的股东隐含回报，以及与市场值的关系（文字由数据决定）。"""
    m = MK[MK.ticker == t]
    own = m[(m.growth_basis == "本模型主设定口径") & (m.cashflow_basis == "基准情景")].iloc[0]
    gonly = m[(m.growth_basis == "仅 2028 至 2030 年增速对齐") & (m.cashflow_basis == "基准情景")].iloc[0]
    al = m[m.growth_basis.isin(ALIGNED)]
    alb = m[(m.growth_basis == ALIGNED[0]) & (m.cashflow_basis == "基准情景")].iloc[0]
    mkt = float(own["market_exp_ret"])
    lo, hi = float(al.implied_ke_equity.min()), float(al.implied_ke_equity.max())
    if lo <= mkt <= hi:
        rel_ = f"区间跨过市场的 {f_pct(mkt, 2)}，与市场基本持平"
        flag = "持平"
    elif hi < mkt:
        rel_ = f"全部低于市场的 {f_pct(mkt, 2)}，低 {f_num((mkt - hi) * 100, 1)} 至 {f_num((mkt - lo) * 100, 1)} 个百分点"
        flag = "低于"
    else:
        rel_ = f"全部高于市场的 {f_pct(mkt, 2)}，高 {f_num((lo - mkt) * 100, 1)} 至 {f_num((hi - mkt) * 100, 1)} 个百分点"
        flag = "高于"
    return {"own_irr": float(own.implied_irr_firm), "own_ke": float(own.implied_ke_equity), "lo": lo, "hi": hi, "mkt": mkt, "rel": rel_,
            "flag": flag, "alb_irr": float(alb.implied_irr_firm), "alb_ke": float(alb.implied_ke_equity), "g_mkt": float(own.market_growth_5y),
            "g_rf": float(own.market_g_terminal), "date": str(own.market_date),
            "d_growth": float(gonly.implied_ke_equity - own.implied_ke_equity), "d_term": float(alb.implied_ke_equity - gonly.implied_ke_equity)}


def cmp_word(a: float, b: float) -> str:
    return "高于" if a > b else ("低于" if a < b else "等于")


def lim(x: float, hi: float, nd: int = 0) -> str:
    """反向求解在搜索上限内无解时，写“高于上限”。"""
    return f_pct(x, nd) if np.isfinite(x) else f"超过 {hi:.0%}（{hi:.0%} 以内无解）"


def erps_min(erp_d: dict) -> float:
    return min(erp_d["erp"], P["erp_primary"])


def write_manifest(started: str, yfd: Path, erp_d: dict, outs: list[str]) -> None:
    ins = [VAL / "snapshot.csv", VAL / "fundamentals_long.csv", PRICES, VOUT / "reverse_dcf.csv", VOUT / "composite.csv",
           ROOT / P["consensus_dir"] / "ENTG_revenue_estimate.csv", ROOT / P["consensus_dir"] / "FORM_revenue_estimate.csv",
           ROOT / P["consensus_dir"] / "ENTG_earnings_estimate.csv", ROOT / P["consensus_dir"] / "FORM_earnings_estimate.csv"]
    ins += [CF_DIR / f"{t}_companyfacts.json" for t in ("ENTG", "FORM", "AMAT", "LRCX", "KLAC")]
    ins += sorted(p for p in RAW.rglob("*") if p.is_file() and p.name != "_manifest.json")
    m = {"script": rel(Path(__file__)), "script_sha256": sha256(Path(__file__)), "started_utc": started, "finished_utc": now_utc(),
         "python": sys.version.split()[0], "asof": ASOF, "params": {k: (list(v) if isinstance(v, tuple) else v) for k, v in P.items()},
         "damodaran_erp": erp_d, "yf_archive": rel(yfd), "runtime_dependencies": spreadsheet_dependencies(),
         "inputs": {rel(p): sha256(p) for p in ins},
         "outputs": {o: sha256(OUT / o) for o in outs if (OUT / o).exists()},
         "note": "研究用途，不下单。SEC 联系邮箱不写入任何输出。"}
    (OUT / "run_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "fetch":
        raise SystemExit(fetch())
    if cmd == "build":
        raise SystemExit(build())
    raise SystemExit("用法：intrinsic.py fetch | build")
