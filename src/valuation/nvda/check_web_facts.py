"""校验 inputs/web_facts.json：每条事实的 snippet 必须在其 file 中逐字出现（空白字符归一：PDF 转文本会在句中断行）；key 不重复。

退出码：0 通过；1 有失败项。
用法（项目根目录）：python3 -W ignore src/valuation/nvda/check_web_facts.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# 弯引号、破折号归一（网页与 PDF 常混用）
QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"})
INP = ROOT / "research/valuation/nvda_2026-09-28/inputs"


def load() -> dict:
    return json.loads((INP / "web_facts.json").read_text())


def main() -> int:
    facts = load()["facts"]
    bad, seen = [], set()
    for f in facts:
        if f["key"] in seen:
            bad.append((f["key"], "key 重复"))
        seen.add(f["key"])
        p = INP / f["file"]
        if not p.exists():
            bad.append((f["key"], f"文件不存在 {f['file']}"))
            continue
        norm = lambda t: re.sub(r"\s+", " ", t.translate(QUOTES))
        if norm(f["snippet"]) not in norm(p.read_text(errors="ignore")):
            bad.append((f["key"], f"snippet 未在 {f['file']} 找到"))
    print(f"web_facts: {len(facts)} 条，失败 {len(bad)}")
    for k, why in bad:
        print("  FAIL", k, why)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
