# cc_overvalued：高估四只的备兑 call 策略（INTC、NBIS、LITE、CBRS）

用户决定（2026-09-28）：在已知现有研究结论为"默认不卖 call"的情况下，坚持执行备兑 call。第一步采用用户提供的估值结论：高估 INTC、NBIS、LITE、CBRS；合理 TSM、GOOGL、MU、HBM；低估 NVDA、CRWV。第二步只在高估的四只上做期权选择。策略文档见 `research/STRATEGY_CC_OVERVALUED.md`。

## 目录
| 路径 | 作用 |
|---|---|
| `options/select_calls.py` | 合约筛选：逐合约算盈亏平衡预期收益 μ*、各情景期望超额、被行权概率，做报价、价差、容量过滤，按用户规则选合约 |
| `options/strategy_support.py` | 策略文档用的补充计算：各波动率口径、底价 p_min、执行边际、周期分布、停止条件模拟、压力情景 |
| `options/build_facts.py`、`options/fetch_facts_sources.py`、`options/sec_client.py` | 四只的执行事实（持股、期权市场、日历、解禁、分红、已有证据），SEC 原文存档 |
| `options/build_strategy_doc.py`、`options/strategy_doc/template.md` | 从模板和 CSV 生成策略文档；**改文档要改模板再生成，不要手改** |
| `options/screen_report.py` | 生成 `research/cc_overvalued/options/SCREEN.md` |
| `gate/` | 历史检验"只在高估时卖"（INTC、LITE，SEC 基本面按 filed 日期防前视，DoltHub 真实 bid） |
| `verify_cc_doc.py` | 策略文档的数字对账，已接入 `src/run_all_verify.sh` |
| `_stopped_valuation_2026-09-28/` | 一次已停止的十只估值尝试（用户随后提供了估值结论）。没有完成、没有复核、不被任何脚本使用，只作存档；它取回的 yfinance 基本面在 `data/cc_overvalued/raw/yf/` |

## SEC EDGAR
联系邮箱放在 `config/sec_contact.local`（不进仓库）。脚本用它组成 User-Agent，不把邮箱写进任何输出。

## 每日重算
报价换成当日收盘的期权链后，按文档 §4 的每日检查清单重跑 `options/select_calls.py`。启用任何每日自动抓取之前，数据源须经法务确认（`research/STRATEGY_OPTION_SELLING.md` §11.5）。
