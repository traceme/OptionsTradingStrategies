"""报告第 1 节：收入构成（市场平台与报告分部），取自 CFO 解读（EX-99.2）表格。

FY27 Q1 起口径改为 Data Center（Hyperscale + AI Clouds, Industrial & Enterprise）与 Edge Computing；
FY26 及以前为 Data Center / Gaming / Professional Visualization / Automotive / OEM and Other。
Q2 FY27 CFO 解读把一家公司从 ACIE 重分类到 Hyperscale 并重述了上期，所以 Q1 FY27 子市场取 Q2 FY27 表内的可比列。
输入：inputs/sec/q2fy27_cfo.txt、q4fy26_cfo.txt、q1fy27_cfo.txt
输出：outputs/segments.csv
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "research/valuation/nvda_2026-09-28"
INP, OUT = BASE / "inputs", BASE / "outputs"


def nums(line: str) -> list[float]:
    vals = []
    for cell in line.split("|")[1:]:
        c = cell.strip().replace(",", "").replace("$", "").strip()
        if re.fullmatch(r"-?\d+(?:\.\d+)?", c):
            vals.append(float(c))
    return vals


def grab(fname: str, names: list[str], cols: dict[int, str]) -> list[dict]:
    lines = (INP / f"sec/{fname}").read_text().splitlines()
    out = []
    for n in names:
        for i, ln in enumerate(lines, 1):
            if ln.strip().startswith(n + " |"):
                v = nums(ln)
                for ci, per in cols.items():
                    out.append({"item": n, "period": per, "revenue_m": v[ci], "source": f"{fname}:{i}"})
                break
    return out


def main() -> None:
    rows = []
    rows += grab("q2fy27_cfo.txt",
                 ["Compute & Networking", "Graphics", "Data Center", "Hyperscale",
                  "AI Clouds, Industrial, & Enterprise", "Edge Computing", "Total"],
                 {0: "Q2 FY27", 1: "Q1 FY27（重述）", 2: "Q2 FY26（重述）"})
    # FY2026 全年（旧口径）：q4fy26 CFO 解读的全年表在文件后半部分（第二次出现）
    lines = (INP / "sec/q4fy26_cfo.txt").read_text().splitlines()
    for n in ["Data Center", "Gaming", "Professional Visualization", "Automotive", "OEM and Other", "Total"]:
        hits = [(i, ln) for i, ln in enumerate(lines, 1) if ln.strip().startswith(n + " |")]
        i, ln = hits[-1]
        rows.append({"item": n, "period": "FY2026", "revenue_m": nums(ln)[0], "source": f"q4fy26_cfo.txt:{i}"})
    # 数据中心计算/网络拆分（旧子市场口径，Q1 FY27 最后一次披露）
    txt = (INP / "sec/q1fy27_cfo.txt").read_text()
    m = re.search(r"Data Center compute revenue was a record \$([\d.]+) billion.*?networking revenue was a record "
                  r"\$([\d.]+) billion", txt)
    rows += [{"item": "Data Center compute", "period": "Q1 FY27", "revenue_m": float(m.group(1)) * 1e3,
              "source": "q1fy27_cfo.txt（正文）"},
             {"item": "Data Center networking", "period": "Q1 FY27", "revenue_m": float(m.group(2)) * 1e3,
              "source": "q1fy27_cfo.txt（正文）"}]
    # 地域收入（按直接客户总部所在地；10-Q Note 16，Q2 FY27 与 Q2 FY26 两列）
    lines = (INP / "sec/10q_q2fy27.txt").read_text().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("Geographic Revenue based upon Customer Headquarters"))
    for i in range(start + 1, start + 6):
        ln = lines[i].strip()
        name = ln.split("|")[0].strip()
        if name == "Total revenue":
            break
        v = nums(ln)
        rows += [{"item": f"geo:{name}", "period": "Q2 FY27", "revenue_m": v[0], "source": f"10q_q2fy27.txt:{i + 1}"},
                 {"item": f"geo:{name}", "period": "Q2 FY26（重述）", "revenue_m": v[1], "source": f"10q_q2fy27.txt:{i + 1}"}]
    df = pd.DataFrame(rows)
    tot = df[df["item"] == "Total"].set_index("period")["revenue_m"]
    df["share"] = [r.revenue_m / tot.get(r.period, float("nan")) for r in df.itertuples()]
    df.to_csv(OUT / "segments.csv", index=False)
    print(df.round(3).to_string())


if __name__ == "__main__":
    main()
