"""verify_cc_doc — 高估四只备兑 call 策略文档的数字对账（2026-09-28）。

对象：research/STRATEGY_CC_OVERVALUED.md；登记表 research/cc_overvalued/doc_numbers.md
（两者由 src/cc_overvalued/options/build_strategy_doc.py 从模板生成）。
本脚本不 import 生成脚本，按登记表独立复核，写法参照 src/strategy/verify_doc_numbers.py：

1. 登记表逐行复核来源。
   csv 类：按"机读条件"的筛选条件（与聚合）从 CSV 现场取值，按格式键重算文字，须与登记的"文档中的写法"一致。
   text 类：来源文件中须有一行同时含登记的原文与定位字样；写法中的每个数字都须在该行出现（百分数按 ×100、÷100 也算）。
   design 类：本文设计值，只做第 2 步。
2. 逐字查找：写法须出现在登记的每个"出现位置"。章节按标题取到下一个同级或更高级标题为止；
   表格取"**表 x.y"标题下的第一个表，列名对得上时只在该列查找，对不上时在整个表里查找。
   数字前后不能紧接其他数字（"4" 不会匹配 "14"）。行内数字在章节里查找时，先把由登记表生成的表格整块置空，
   避免正文被改而同一章节的表格里恰好有同一个数时漏报。
3. 结构：文档里没有残留的 {{占位符}}；没有破折号；登记表条目数与表头声明一致。
4. 反引号里的路径都存在（相对项目根；裸文件名在 research/、src/、data/ 下按文件名查找；
   含 <T>、* 的按通配查找；data/forward/<D>/ 是每日脚本的未来输出，豁免）。

输出：research/cc_overvalued/V_status_verify_cc_doc.json（status、checks、failures 等）。
退出码：0 全部通过；1 有失败。只读：除上述状态文件外不写任何文件。

用法（项目根目录）：
  /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -W ignore src/cc_overvalued/verify_cc_doc.py
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "research" / "STRATEGY_CC_OVERVALUED.md"
REG = ROOT / "research" / "cc_overvalued" / "doc_numbers.md"
OUT = ROOT / "research" / "cc_overvalued" / "V_status_verify_cc_doc.json"
MINUS = "−"
PATH_EXT = (".md", ".csv", ".py", ".json", ".parquet", ".sh", ".txt")


# ============================================================== 格式（与生成脚本的格式键同义，独立实现）
def _sgn(s: str, v: float, sign: bool) -> str:
    s = s.replace("-", MINUS)
    if sign and v > 0 and not s.startswith("+"):
        s = "+" + s
    return s


FMTS = {
    "p0": lambda v: _sgn(f"{v * 100:.0f}%", v, False),
    "p1": lambda v: _sgn(f"{v * 100:.1f}%", v, False),
    "p2": lambda v: _sgn(f"{v * 100:.2f}%", v, False),
    "sp0": lambda v: _sgn(f"{v * 100:.0f}%", v, True),
    "sp1": lambda v: _sgn(f"{v * 100:.1f}%", v, True),
    "sp2": lambda v: _sgn(f"{v * 100:.2f}%", v, True),
    "q1": lambda v: _sgn(f"{v:.1f}%", v, False),
    "q2": lambda v: _sgn(f"{v:.2f}%", v, False),
    "sq2": lambda v: _sgn(f"{v:.2f}%", v, True),
    "x1": lambda v: _sgn(f"{v * 100:.1f}", v, False),
    "sx1": lambda v: _sgn(f"{v * 100:.1f}", v, True),
    "x2": lambda v: _sgn(f"{v * 100:.2f}", v, False),
    "ax1": lambda v: f"{abs(v) * 100:.1f}",
    "f2": lambda v: _sgn(f"{v:.2f}", v, False),
    "f1": lambda v: _sgn(f"{v:.1f}", v, False),
    "f0": lambda v: _sgn(f"{v:,.0f}", v, False),
    "af0": lambda v: f"{abs(v):,.0f}",
    "i": lambda v: f"{int(round(v)):,}",
    "raw": lambda v: str(v),
    "date": lambda v: str(v)[:10],
    "md": lambda v: str(v)[5:10],
    "yn": lambda v: "是" if str(v) == "True" else "否",
}

_CSV: dict[str, pd.DataFrame] = {}
_TXT: dict[str, list[str]] = {}


def load_csv(rel: str) -> pd.DataFrame:
    if rel not in _CSV:
        _CSV[rel] = pd.read_csv(ROOT / rel)
    return _CSV[rel]


def load_txt(rel: str) -> list[str]:
    if rel not in _TXT:
        _TXT[rel] = (ROOT / rel).read_text(encoding="utf-8").splitlines()
    return _TXT[rel]


def csv_value(rel: str, where: dict, col: str, agg):
    df = load_csv(rel)
    m = pd.Series(True, index=df.index)
    for k, v in where.items():
        if k not in df.columns:
            raise KeyError(f"列 {k} 不存在")
        if isinstance(v, list):
            m &= df[k].isin(v)
        elif isinstance(v, float):
            m &= (df[k] - v).abs() < 1e-9
        elif isinstance(v, (bool, int)):
            m &= df[k] == v
        else:
            m &= df[k].astype(str) == str(v)
    sub = df[m]
    if agg is None:
        if len(sub) != 1:
            raise KeyError(f"筛选得到 {len(sub)} 行（应为 1 行）")
        return sub.iloc[0][col]
    if len(sub) == 0:
        raise KeyError("筛选得到 0 行")
    return getattr(sub[col], agg)()


# ============================================================== 登记表
def split_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip())[1:-1]
    return [c.strip().replace("\\|", "|") for c in cells]


def read_registry(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    declared = None
    for ln in lines:
        m = re.match(r"条目数：(\d+)", ln)
        if m:
            declared = int(m.group(1))
    hi = next(i for i, ln in enumerate(lines) if ln.startswith("| 编号 |"))
    head = split_row(lines[hi])
    rows = []
    for ln in lines[hi + 2:]:
        if not ln.startswith("|"):
            break
        c = split_row(ln)
        if len(c) != len(head):
            raise SystemExit(f"登记表列数不符：{ln[:80]}")
        rows.append(dict(zip(head, c)))
    return head, rows, declared


# ============================================================== 文档：章节与表格
class Doc:
    def __init__(self, path: Path):
        self.text = path.read_text(encoding="utf-8")
        self.lines = self.text.split("\n")
        self.heads = []
        for i, ln in enumerate(self.lines):
            m = re.match(r"^(#{1,6}) (.+)$", ln)
            if m:
                self.heads.append((i, len(m.group(1)), m.group(2).strip()))
        self.titles = {h[2] for h in self.heads}

        self.masked = list(self.lines)      # 章节查找用：生成的表格行置空（见 mask_tables）

    def mask_tables(self, tids):
        """行内数字只在正文与模板手写的表格里查找：把由登记表生成的表格（tids）整块置空，
        避免"正文改了、同一章节的表格里恰好还有同一个数"时漏报。"""
        for tid in tids:
            try:
                a, b = self._table_span(tid)
            except KeyError:
                continue
            for j in range(a, b):
                self.masked[j] = ""

    def section(self, title: str) -> str:
        for k, (i, lvl, t) in enumerate(self.heads):
            if t == title:
                end = len(self.lines)
                for j, lvl2, _ in self.heads[k + 1:]:
                    if lvl2 <= lvl:
                        end = j
                        break
                return "\n".join(self.masked[i:end])
        raise KeyError(f"找不到章节：{title}")

    def _table_span(self, tid: str) -> tuple[int, int]:
        """tid 如 "表 0.3"：标题行以 "**表 0.3" 开头且其后不是数字、字母或点；返回标题下第一个表的行范围。"""
        for i, ln in enumerate(self.lines):
            if ln.startswith("**" + tid):
                nxt = ln[len(tid) + 2:len(tid) + 3]
                if nxt and re.match(r"[0-9a-zA-Z.]", nxt):
                    continue
                j = i + 1
                while j < len(self.lines) and not self.lines[j].startswith("|"):
                    if self.lines[j].startswith("**表") or self.lines[j].startswith("#"):
                        raise KeyError(f"{tid} 标题下没有表格")
                    j += 1
                a = j
                while j < len(self.lines) and self.lines[j].startswith("|"):
                    j += 1
                return a, j
        raise KeyError(f"找不到表格：{tid}")

    def table(self, tid: str) -> tuple[list[str], list[list[str]]]:
        a, b = self._table_span(tid)
        block = [split_row(ln) for ln in self.lines[a:b]]
        return block[0], block[2:]


def has_token(text: str, tok: str) -> bool:
    """逐字查找；数字前后不能紧接其他数字（避免 "4" 命中 "14"、"0.1" 命中 "0.15"）。"""
    return re.search(r"(?<![0-9.,])" + re.escape(tok) + r"(?![0-9]|[.,][0-9])", text) is not None


def split_locations(loc: str, titles: set) -> list[str]:
    parts, out, cur = loc.split("；"), [], None
    for p in parts:
        cur = p if cur is None else cur + "；" + p
        if cur in titles:
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return out


# ============================================================== 数字比较（text 类）
NUM_RE = re.compile(r"[−\-]?\d[\d,]*(?:\.\d+)?%?")


def numbers(s: str) -> list[float]:
    out = []
    for t in NUM_RE.findall(s):
        t2 = t.replace(MINUS, "-").replace(",", "").rstrip("%")
        try:
            out.append(float(t2))
        except ValueError:
            pass
    return out


def num_ok(d: float, pool: list[float]) -> bool:
    for x in pool:
        for a, b in ((d, x), (d / 100, x), (d, x / 100)):
            if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12):
                return True
    return False


# ============================================================== 路径
def path_tokens(span: str) -> list[str]:
    out = []
    for t in re.findall(r"[\w./<>*\-]+", span):
        t = t.strip("[](),，.")
        if t and ("/" in t or t.endswith(PATH_EXT)):
            out.append(t)
    return out


def path_exists(t: str) -> tuple[bool, str]:
    if (ROOT / t).resolve() == OUT.resolve() or t.endswith(OUT.name):
        return True, "本脚本的输出"
    if t.startswith("data/forward/"):
        return True, "每日脚本的未来输出（豁免）"
    t2 = re.sub(r"<[^>]+>", "*", t)
    if "*" in t2:
        hits = glob.glob(str(ROOT / t2)) + [h for base in ("research", "src", "data")
                                            for h in glob.glob(str(ROOT / base / "**" / t2), recursive=True)]
        return bool(hits), f"通配 {len(hits)} 个"
    if (ROOT / t).exists():
        return True, "项目根"
    if "/" in t.rstrip("/"):
        for base in ("research", "src", "data", "research/cc_overvalued", "research/cc_overvalued/options"):
            if (ROOT / base / t).exists():
                return True, base
        return False, "不存在"
    for base in ("research", "src", "data"):
        if next((ROOT / base).rglob(t), None) is not None:
            return True, f"{base} 下按文件名找到"
    return False, "不存在"


# ============================================================== 主流程
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--doc", default=str(DOC))
    ap.add_argument("--registry", default=str(REG))
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    doc_path, reg_path, out_path = Path(a.doc), Path(a.registry), Path(a.out)
    D = Doc(doc_path)
    head, rows, declared = read_registry(reg_path)
    fails: list[str] = []
    cnt = {"来源复核：csv 重算": [0, 0], "来源复核：text 原文": [0, 0], "逐字查找：章节": [0, 0], "逐字查找：表格": [0, 0],
           "结构": [0, 0], "反引号路径": [0, 0]}

    def tick(cat, ok, msg=None):
        cnt[cat][0] += 1
        if not ok:
            cnt[cat][1] += 1
            fails.append(f"[{cat}] {msg}")

    D.mask_tables({r["出现位置"] for r in rows if r["编号"].startswith("表") and "[" in r["编号"]})
    sec_cache: dict[str, str] = {}
    tab_cache: dict[str, tuple] = {}
    for r in rows:
        rid, txt, loc, kind = r["编号"], r["文档中的写法"], r["出现位置"], r["类型"]
        src_file = r["来源文件"].strip("`")
        mach = json.loads(r["机读条件"]) if r["机读条件"] else {}
        # ---- 1. 来源复核
        if kind == "csv":
            try:
                v = csv_value(src_file, mach["where"], r["列"], mach.get("agg"))
                exp = FMTS[mach["fmt"]](v)
                tick("来源复核：csv 重算", exp == txt, f"{rid}：CSV 现场重算为 {exp!r}，登记为 {txt!r}")
            except Exception as e:  # noqa: BLE001
                tick("来源复核：csv 重算", False, f"{rid}：{src_file} 取值失败（{e}）")
                continue
        elif kind == "text":
            lines = load_txt(src_file)
            src, has = mach.get("src", ""), mach.get("line_has", [])
            hit = [ln for ln in lines if src in ln and all(h in ln for h in has)]
            if not hit:
                tick("来源复核：text 原文", False, f"{rid}：{src_file} 中找不到同时含 {src!r} 与 {has} 的行")
                continue
            pool = numbers(hit[0])
            bad = [d for d in numbers(txt) if not num_ok(d, pool)]
            tick("来源复核：text 原文", not bad, f"{rid}：写法 {txt!r} 中的 {bad} 不在来源行里")
        # ---- 2. 逐字查找
        if rid.startswith("表") and "[" in rid:
            tid = loc
            m = re.match(r"^[^\[]+\[(.*)\]$", rid)
            col = re.sub(r"#\d+$", "", m.group(1).rsplit("|", 1)[1]) if m and "|" in m.group(1) else None
            try:
                if tid not in tab_cache:
                    tab_cache[tid] = D.table(tid)
                hdr, body = tab_cache[tid]
                if col in hdr:
                    j = hdr.index(col)
                    ok = any(len(b) > j and has_token(b[j], txt) for b in body)
                    where = f"{tid} 的“{col}”列"
                else:
                    ok = any(has_token(c, txt) for b in body for c in b)
                    where = f"{tid}（整表）"
                tick("逐字查找：表格", ok, f"{rid}：{where}找不到 {txt!r}")
            except KeyError as e:
                tick("逐字查找：表格", False, f"{rid}：{e}")
        else:
            for title in split_locations(loc, D.titles):
                try:
                    if title not in sec_cache:
                        sec_cache[title] = D.section(title)
                    tick("逐字查找：章节", has_token(sec_cache[title], txt), f"{rid}：§“{title}”中找不到 {txt!r}")
                except KeyError as e:
                    tick("逐字查找：章节", False, f"{rid}：{e}")

    # ---- 3. 结构
    tick("结构", "{{" not in D.text and "}}" not in D.text, "文档残留 {{占位符}}")
    dash = [i + 1 for i, ln in enumerate(D.lines) if "—" in ln or "–" in ln]
    tick("结构", not dash, f"文档含破折号或长横线：第 {dash[:10]} 行")
    tick("结构", declared == len(rows), f"登记表声明 {declared} 条，实际 {len(rows)} 条")
    tick("结构", "机读条件" in head, "登记表缺少“机读条件”列")

    # ---- 4. 反引号路径
    seen = set()
    for i, ln in enumerate(D.lines):
        for span in re.findall(r"`([^`\n]+)`", ln):
            for t in path_tokens(span):
                if t in seen:
                    continue
                seen.add(t)
                ok, why = path_exists(t)
                tick("反引号路径", ok, f"第 {i + 1} 行 `{t}`：{why}")

    n_checks = sum(v[0] for v in cnt.values())
    status = {
        "status": "passed" if not fails and n_checks > 0 else "failed",
        "script": "verify_cc_doc",
        "doc": doc_path.relative_to(ROOT).as_posix() if doc_path.is_relative_to(ROOT) else str(doc_path),
        "doc_sha256": hashlib.sha256(doc_path.read_bytes()).hexdigest(),
        "registry": reg_path.relative_to(ROOT).as_posix() if reg_path.is_relative_to(ROOT) else str(reg_path),
        "registry_sha256": hashlib.sha256(reg_path.read_bytes()).hexdigest(),
        "n_registry_rows": len(rows),
        "n_checks": n_checks,
        "checks": [{"name": k, "n": v[0], "failed": v[1]} for k, v in cnt.items()],
        "n_failures": len(fails),
        "failures": fails[:300],
        "caveat": "只证明文档中的数字与登记来源（CSV 现场值、原文、设计值）一致、路径存在；不证明数据或结论正确，也不预测未来收益。",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out_path)
    for c in status["checks"]:
        print(f"  {c['name']:<16} {c['n'] - c['failed']}/{c['n']}")
    for f in fails[:40]:
        print("  FAIL", f)
    print(f"[V_status] {status['status']}: verify_cc_doc {n_checks - len(fails)}/{n_checks} checks -> "
          f"{out_path.relative_to(ROOT).as_posix() if out_path.is_relative_to(ROOT) else out_path}")
    sys.exit(0 if status["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
