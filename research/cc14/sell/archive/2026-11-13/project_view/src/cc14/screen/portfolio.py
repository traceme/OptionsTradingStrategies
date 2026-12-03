"""cc14 组合层压力与模拟（规格 §12），读 screen.py 的输出（inputs.csv、selection.csv、stress_limits.csv、candidates_<T>.csv）。

合约集合（只含 A、B 层）
  final_limited   用户规则按 §9.2 压力限额选出的合约与张数（status ∈ ok / reduced / below_20pct；
                  below_20pct 的张数是"各名字预算内的最大张数"，不得自动执行，这里只用来量化）；每只一张合约
  final_split     final_limited 按 §11.7（v0.3）实际下单的各腿（split_plan.csv）：总张数 ≤ 所选行权价一日分批上限时
                  就是所选合约一条腿，超过时拆到 ≤ 3 个行权价；拆不开的名字不含；只做组合压力
  option_a_all20  组合口径的选项 (a)：D11 = A、B 层各名字"20% 覆盖最小所需 D11"的最大值，各名字在该 D11 下按 §9.2
                  选出的合约 × 20% 覆盖张数（stress_limits.csv 的 opt_a_all_*）
  user_top_20     用户规则首选（更划算且过滤通过，压力检验前）按 20% 覆盖张数（参考：D11 足够大时用户规则会卖的合约）
  max_yield_20    过滤通过者中年化 bid 收益率最高的合约按 20% 覆盖张数（不看模型，"照卖不误"的对照）

1. 组合压力（portfolio_stress.csv）：十四只按 09-25 持仓市值加权、每日再平衡的篮子，取 2018 年起篮子涨幅最大的
   42 个交易日窗口；各名字按该窗口的实际对数涨幅计算损失后求和（当时没有完整历史的名字用其 R_stress）。
   另报两个对照：(i) 不补值（没有历史的名字记 0）；(ii) 各名字单独压力损失之和（不分配到同一窗口）。
   比较对象：D11 × 13F 总市值（不分配）与各名字预算之和。
2. 组合模拟（portfolio_sim.csv）：当前选出的合约按其期限连续滚动（每期复制当前合约：相同的 K/S、bid/S、期限、
   是否跨财报），各名字在同一历史起点日取 ξ（保持截面相关），以季度块自助 2000 次拼接时间线；
   ξ 按当前 σ_P 重标（V = σ_P²(N − n_ex)/252，与模型 B 相同的 M 归一），跨财报时另抽跳空 J（名字尺度 × 共同形状）。
   漂移取 μ_base 与 μ4（CBRS 无 μ4，用 μ_base 并标注）。按张数加权（美元），输出 1 年、3 年 ΣX 的
   P(ΣX > 0)、中位数、5% 分位、最差值与均值。
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from cc14.model import common, core, jumps  # noqa: E402
from cc14.screen import screen  # noqa: E402

OUT = screen.OUT
ASOF = common.ASOF
BASKET_H = 42
N_BOOT = 2000
SEED = 20260925
HORIZONS = {"1y": 252, "3y": 756}
SETS = ("final_limited", "final_split", "option_a_all20", "user_top_20", "max_yield_20")
SIM_SETS = ("final_limited", "option_a_all20", "user_top_20", "max_yield_20")   # final_split 同名多腿须共用 J，不做模拟


def load_sets() -> dict:
    inputs = pd.read_csv(OUT / "inputs.csv").set_index("ticker")
    sel = pd.read_csv(OUT / "selection.csv")
    sl = pd.read_csv(OUT / "stress_limits.csv").set_index("ticker")
    sp = pd.read_csv(OUT / "split_plan.csv")
    out = {k: [] for k in SETS}
    for tk, inp in inputs.iterrows():
        if inp.tier not in ("A", "B"):
            continue
        cand = pd.read_csv(OUT / f"candidates_{tk}.csv", parse_dates=["expiry"]).set_index("contract")
        u = sel[(sel.ticker == tk) & (sel.rule == "user")].iloc[0]
        if isinstance(u.contract, str) and u.n_contracts > 0:
            out["final_limited"].append((tk, cand.loc[u.contract], int(u.n_contracts), u.status))
        for x in sp[(sp.ticker == tk) & sp.contract.notna()].itertuples():
            out["final_split"].append((tk, cand.loc[x.contract], int(x.n_contracts), f"split_{x.split_status}"))
        oa = sl.loc[tk, "opt_a_all_contract"]
        if isinstance(oa, str):
            out["option_a_all20"].append((tk, cand.loc[oa], int(sl.loc[tk, "opt_a_all_n"]), "option_a_all"))
        top = sl.loc[tk, "user_top_contract"]
        if isinstance(top, str):
            out["user_top_20"].append((tk, cand.loc[top], int(inp.n20), "user_top"))
        ref = sl.loc[tk, "ref_contract"]
        if isinstance(ref, str):
            out["max_yield_20"].append((tk, cand.loc[ref], int(inp.n20), "max_yield"))
    return inputs, out


# ================================================================== 1. 组合压力
def set_d11(sname: str, sl: pd.DataFrame) -> float:
    """集合对应的 D11：option_a_all20 用组合口径选项 (a) 的 D11，其余用默认值。"""
    if sname == "option_a_all20":
        return float(sl.opt_a_all_D11_bp.dropna().iloc[0])
    return float(screen.D11_BP)


def basket_stress(inputs: pd.DataFrame, sets: dict) -> pd.DataFrame:
    held = inputs[inputs.shares_13f > 0]
    names = list(held.index)
    P = common.load_prices("close", names)
    P = P[(P.index >= screen.R_OWN_START) & (P.index <= ASOF)][names]
    w = held.mv_usd.values
    res = core.basket_worst_window(P.values, w, BASKET_H)
    d0, d1 = P.index[res["start"]], P.index[res["end"]]
    gains = dict(zip(names, res["name_gain"]))
    total_budget = float(inputs.loc[inputs.tier.isin(["A", "B"]), "budget_usd"].sum())
    d11_usd = screen.D11_BP / 1e4 * common.FUND_13F_TOTAL
    sl = pd.read_csv(OUT / "stress_limits.csv")
    rows = []
    for sname, items in sets.items():
        tot = {"filled": 0.0, "nofill": 0.0, "standalone": 0.0, "pos_only": 0.0}
        for tk, c, n, status in items:
            g = gains.get(tk, np.nan)
            filled = not np.isfinite(g)
            gu = float(c.R_stress) if filled else float(g)
            loss = float(core.stress_loss(inputs.loc[tk, "S"], c.strike, c.bid, c["T"], inputs.loc[tk, "r"], gu, n))
            solo = float(c.stress_loss_per_contract) * n
            tot["filled"] += loss
            tot["nofill"] += 0.0 if filled else loss
            tot["standalone"] += solo
            tot["pos_only"] += max(loss, 0.0)
            rows.append({"set": sname, "scope": "name", "ticker": tk, "contract": c.name, "status": status,
                         "n_contracts": n, "window_start": d0.date(), "window_end": d1.date(),
                         "basket_gain_log": res["basket_gain"], "name_gain_log": g,
                         "gain_used": gu, "gain_source": "R_stress（窗口内无完整历史）" if filled else "窗口实际涨幅",
                         "loss_usd": loss, "loss_bp": float(core.usd_to_bp(loss)),
                         "standalone_stress_usd": solo, "standalone_stress_bp": float(core.usd_to_bp(solo)),
                         "budget_usd": float(inputs.loc[tk, "budget_usd"])})
        rows.append({"set": sname, "scope": "portfolio", "ticker": "合计", "n_contracts": sum(x[2] for x in items),
                     "window_start": d0.date(), "window_end": d1.date(), "basket_gain_log": res["basket_gain"],
                     "loss_usd": tot["filled"], "loss_bp": float(core.usd_to_bp(tot["filled"])),
                     "loss_nofill_usd": tot["nofill"], "loss_nofill_bp": float(core.usd_to_bp(tot["nofill"])),
                     "loss_pos_only_usd": tot["pos_only"],
                     "standalone_stress_usd": tot["standalone"], "standalone_stress_bp": float(core.usd_to_bp(tot["standalone"])),
                     "D11_bp": screen.D11_BP, "D11_usd": d11_usd, "sum_budgets_usd": total_budget,
                     "loss_pct_D11": tot["filled"] / d11_usd * 100, "n_names": len({x[0] for x in items}),
                     "n_legs": len(items), "set_D11_bp": set_d11(sname, sl),
                     "loss_pct_set_D11": tot["filled"] / (set_d11(sname, sl) / 1e4 * common.FUND_13F_TOTAL) * 100})
    # 窗口内各名字涨幅（全部十三只持仓，便于核对）
    for tk in names:
        rows.append({"set": "window", "scope": "name_gain", "ticker": tk, "window_start": d0.date(),
                     "window_end": d1.date(), "basket_gain_log": res["basket_gain"], "name_gain_log": gains[tk],
                     "weight": float(inputs.loc[tk, "mv_usd"] / w.sum())})
    return pd.DataFrame(rows)


# ================================================================== 2. 组合模拟
class NameSim:
    def __init__(self, tk, c, n, inp, pool):
        self.tk, self.n = tk, n
        self.S, self.K, self.bid = float(inp.S), float(c.strike), float(c.bid)
        self.T, self.N, self.n_ex = float(c["T"]), int(c.N), int(c.n_ex)
        self.cross = bool(c.cross)
        self.r = float(inp.r)
        self.sigma = float(screen.sigma_for(tk, self.N - self.n_ex, "P")[0])
        self.h = int(c.h_xi)
        self.V = self.sigma ** 2 * (self.N - self.n_ex) / 252.0
        xs = screen.xi_sample(self.h)
        self.a, _, _, self.lnM = xs.prep(self.V)
        self.pool_xi, self.pool_w = xs.xi, xs.w
        sub = pool[(pool.ticker == tk) & (pool.h == self.h)]
        self.xi_by_t = pd.Series(sub.xi.values, index=pd.DatetimeIndex(sub.t))
        jd, js, cr, _ = jumps.jump_dist_for(tk, ASOF, pd.Timestamp(c.expiry))
        self.jn = jd.normalized(js) if jd is not None else np.zeros(1)
        self.jw = jd.weights if jd is not None else np.ones(1)
        da, dt = screen.div_schedule(tk)
        self.pr = core.Pricer(self.S, self.K, self.T, self.r, self.sigma, core.var_factor(N=self.N, n_ex=self.n_ex),
                              div_amt=da, div_tau=dt)
        self.mu_base = float(c.mu_base)
        self.mu4 = float(inp.mu4) if np.isfinite(inp.mu4) else float("nan")

    def x_usd(self, xi, J, mu):
        F = float(self.pr.forward(mu)[0])
        ST = max(F, 0.0) * np.exp(self.a * xi - self.lnM + (J if self.cross else 0.0))
        x = core.x_expiry(self.bid, ST, self.K, self.T, self.r)
        return x * 100.0 * self.n


def simulate(inputs, items, pool, rng) -> list:
    sims = [NameSim(tk, c, n, inputs.loc[tk], pool) for tk, c, n, _ in items]
    if not sims:
        return []
    dates = pd.DatetimeIndex(sorted(set(pool.t)))
    q = dates.to_period("Q")
    blocks = [dates[q == p] for p in q.unique()]
    rows = []
    for hname, H in HORIZONS.items():
        cyc = [max(1, int(round(H / s.N))) for s in sims]
        tot = {d: np.zeros(N_BOOT) for d in ("mu_base", "mu4")}
        per = {d: np.zeros((N_BOOT, len(sims))) for d in ("mu_base", "mu4")}
        fill = np.zeros(len(sims))
        for b in range(N_BOOT):
            tl = []
            while len(tl) < H:
                tl.extend(blocks[rng.integers(len(blocks))])
            for j, s in enumerate(sims):
                st = [tl[k * s.N] for k in range(cyc[j])]
                xi = s.xi_by_t.reindex(pd.DatetimeIndex(st)).values
                miss = ~np.isfinite(xi)
                if miss.any():
                    xi[miss] = rng.choice(s.pool_xi, size=int(miss.sum()), p=s.pool_w)
                    fill[j] += miss.sum()
                J = rng.choice(s.jn, size=len(st), p=s.jw)
                for d in ("mu_base", "mu4"):
                    mu = s.mu_base if (d == "mu_base" or not np.isfinite(s.mu4)) else s.mu4
                    v = float(np.sum(s.x_usd(xi, J, mu)))
                    per[d][b, j] = v
                    tot[d][b] += v
        for d in ("mu_base", "mu4"):
            note = "；".join(f"{s.tk} 无 μ4，用 μ_base" for s in sims if d == "mu4" and not np.isfinite(s.mu4))
            for scope, arr, tk, j in [("portfolio", tot[d], "合计", None)] + [("name", per[d][:, j], s.tk, j) for j, s in enumerate(sims)]:
                rows.append({"horizon": hname, "sessions": H, "drift": d, "scope": scope, "ticker": tk,
                             "n_names": len(sims) if j is None else 1,
                             "cycles": "、".join(f"{s.tk}×{cyc[i]}" for i, s in enumerate(sims)) if j is None else cyc[j],
                             "n_boot": N_BOOT, "p_gt0": float(np.mean(arr > 0)), "mean_usd": float(np.mean(arr)),
                             "median_usd": float(np.median(arr)), "q05_usd": float(np.quantile(arr, 0.05)),
                             "worst_usd": float(np.min(arr)), "mean_bp": float(core.usd_to_bp(np.mean(arr))),
                             "median_bp": float(core.usd_to_bp(np.median(arr))),
                             "q05_bp": float(core.usd_to_bp(np.quantile(arr, 0.05))),
                             "worst_bp": float(core.usd_to_bp(np.min(arr))),
                             "xi_fill_frac": (float(fill.sum() / (N_BOOT * sum(cyc))) if j is None
                                              else float(fill[j] / (N_BOOT * cyc[j]))),
                             "note": note})
    return rows


def main():
    t0 = datetime.now(timezone.utc)
    inputs, sets = load_sets()
    bs = basket_stress(inputs, sets)
    bs.to_csv(OUT / "portfolio_stress.csv", index=False)
    pool = screen.xi_pool()
    rng = np.random.default_rng(SEED)
    rows = []
    for sname in SIM_SETS:
        items = sets[sname]
        r = simulate(inputs, items, pool, rng)
        for x in r:
            x["set"] = sname
            x["members"] = "、".join(f"{tk} {c.name}×{n}" for tk, c, n, _ in items)
        if not r:
            rows.append({"set": sname, "scope": "portfolio", "ticker": "合计", "n_names": 0,
                         "note": "该集合没有合约"})
        rows.extend(r)
        print(f"{sname}: {len(items)} 只", flush=True)
    sim = pd.DataFrame(rows)
    cols = ["set", "horizon", "drift", "scope", "ticker"] + [c for c in sim.columns if c not in ("set", "horizon", "drift", "scope", "ticker")]
    sim[cols].to_csv(OUT / "portfolio_sim.csv", index=False)
    ins = [OUT / f for f in ("inputs.csv", "selection.csv", "stress_limits.csv", "split_plan.csv")] + \
          [OUT / f"candidates_{t}.csv" for t in inputs.index[inputs.tier.isin(["A", "B"])]] + \
          [screen.XI_POOL, common.CC / "prices_daily.csv", Path(__file__)]
    man = {"script": screen.rel(Path(__file__)), "asof": str(ASOF.date()), "started_utc": t0.isoformat(),
           "finished_utc": datetime.now(timezone.utc).isoformat(),
           "parameters": {"basket_h": BASKET_H, "n_boot": N_BOOT, "seed": SEED, "horizons": HORIZONS,
                          "block": "日历季度", "sets": list(SETS), "sim_sets": list(SIM_SETS), "xi_column": "xi",
                          "cycles": "每只 round(H/N) 期，每期复制当前合约"},
           "inputs": {screen.rel(p): screen.sha256(p) for p in ins},
           "outputs": ["portfolio_stress.csv", "portfolio_sim.csv"]}
    (OUT / "run_manifest_portfolio.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print("完成", flush=True)


if __name__ == "__main__":
    main()
