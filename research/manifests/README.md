# 输入清单（OPT-04）

`inputs_2026-09-28.json` 冻结了 v4 结论依赖的输入：13,727 个文件，182.1 MB，路径均为项目内相对路径，逐个记录 bytes、sha256、mtime 和行数（CSV 为行数减表头，parquet 为元数据行数）。清单本身的 sha256 记在 `inputs_2026-09-28.sha256`：

`e90be723299b37f8333ddd263e714a67c6087223cc3594a485f3a5831c356575`

冻结范围由 `src/freeze_inputs.py` 的 SCOPE_FILES（30 个文件）和 SCOPE_TREES（4 个目录，目录里多出或缺少文件都算漂移）定义。范围包括 PLAN OPT-04 列出的全部文件，另外按结论脚本实际读取的文件补了几项：`iv_summary_2026-09-27.csv`、`dolthub_chain_iv_daily_v2.csv`、同业的股息和拆股文件、13F 原表、主表的 9 个上游来源、`research/strategy/K_yf_cache/`。

DoltHub 采集树 `data/options/iv_history/raw/dolthub/_COMPLETE.json` 是 2026-09-28 事后补写的（`backfilled: true`），写入前做了以下核对：
- 核心六只最后一次写入是 2026-09-27 18:43:24，整棵树最后一次写入是 23:24:59，此后都没有写入。
- 文件数与期望值一致：INTC 1238、NVDA 1238、GOOGL 1236、MU 1233、LITE 1224、TSM 176；同业 12 只与 `peers_progress.json` 的记录一致。

## 命令（在项目根目录运行，Python 3.12，加 `-W ignore`）

| 用途 | 命令 |
|---|---|
| 核对漂移（0 通过；1 漂移；2 清单缺失） | `python3 -W ignore src/verify_inputs.py [--json <输出>]` |
| 冻结新版本 | `python3 -W ignore src/freeze_inputs.py --date <YYYY-MM-DD>`（已有同名清单时拒绝执行） |

`freeze_inputs.py` 遇到以下任一情况都会拒绝冻结（退出码 3），并且不写任何文件：
- 采集树缺少 `_COMPLETE.json`，或还有 `_IN_PROGRESS_*`；
- 标记的状态不是 complete；
- 文件数与标记不一致；
- 标记之后仍有写入；
- 最近 10 分钟内有文件被修改。

## 防覆盖

- 以下脚本在目标文件已存在时拒绝执行（退出码 3），拒绝发生在任何下载或写入之前，加 `--force` 才会覆盖：01–04、`build_iv_master.py`、`snapshot_option_chains.py`，以及 `dolthub_provider.py` 的 `--vol-history` 和 `--summarize`。
- `dolthub_provider --chains/--import-parquet` 和 `fetch_peers_dolthub.py` 遇到已封存的树（存在 `_COMPLETE.json`）时同样拒绝执行。
- 每日输出按交易日 D 写到 `data/forward/<D>/{prices,cboe,dolthub,iv_master}/`，其中 cboe 和 dolthub 两个子目录各自有 `_COMPLETE.json`。

## 每日（§7.3，D = 交易日；需数据源合规确认后才启用）

```
python3 -W ignore src/data_providers/snapshot_option_chains.py [--date D]         # 收盘后 -> data/forward/D/cboe/
python3 -W ignore src/01_download_prices.py --out-dir data/forward/D/prices          # 次日上午
python3 -W ignore -m src.data_providers.dolthub_provider --vol-history --out-root data/forward/D/dolthub
python3 -W ignore src/data_providers/build_iv_master.py --exclude alphaquery \
    --source-file dolthub=data/forward/D/dolthub/dolthub_iv_daily.csv \
    --forward-snapshots --prices data/forward/D/prices/prices_close.csv --out-dir data/forward/D/iv_master
```

`--forward-snapshots` 会把每个 `_COMPLETE.json` 状态为 complete 的交易日快照并入主表，所以 TSM 和三只新股的真实 IV 按日累积进主表。自建 ATM 历史用 `snapshot_option_chains.load_atm_history()` 读取，它把冻结的 `atm_iv_daily.csv` 和每日的 `atm_iv.csv` 拼接在一起。

## 主表"真实快照优先"：已切换（2026-09-28，用户决定）

`build_iv_master.py` 的来源 `cboe_snapshot`（类别 chain_computed，rank 3）排在 DoltHub 直接值之后、代理值之前，由 `--snapshot-file`（默认 `data/options/iv_summary_2026-09-27.csv`）和 `--snapshot-date`（默认 2026-09-25）指定。加 `--no-snapshot` 重建出的主表与切换前逐字节一致。

切换只改了 2026-09-25 的 12 行（与 `research/phaseA/F_cboe_snapshot_preference_diff.csv` 一致）：
- iv30 改 7 只：NBIS 0.79246→0.754025，TSM 0.3494→0.319143，CRWV 0.71962→0.686888，CBRS 0.7508→0.708944，QQQ、SMH、SOXX 由指数代理改为快照值。DoltHub 五只的 iv30 不变。
- iv60：12 只全部由 proxy 改为快照值。这 7 只同时补上 25Δ。

执行的命令：

```
python3 -W ignore src/data_providers/build_iv_master.py --exclude alphaquery --force
python3 -W ignore src/freeze_inputs.py --date 2026-09-28 --out research/manifests/inputs_2026-09-28_snapshot-first.json --purpose "<用途>"
echo "inputs_2026-09-28_snapshot-first.json" > research/manifests/CURRENT
```

新清单 `inputs_2026-09-28_snapshot-first.json`（13,727 个文件，sha256 `8ef275120f35322450777df2d4f696b32927ddd50f5374887ea783175eaf309b`）与旧清单逐项比较，只有这两个文件的哈希不同。现行清单由 `CURRENT` 指定，`verify_inputs.py` 不加 `--manifest` 时读它。`inputs_2026-09-28.json` 保留为切换前（v5 基线，git tag `v5-baseline`）的记录。`run_all_verify.sh` 的第二步 `verify_inputs_baseline` 用 `--expect-drift` 证明：相对旧清单，只有 `iv30_daily_master.csv` 与 `iv30_daily_all_sources.csv` 两个文件变化，其余 13,725 个文件字节不变。

下游影响（在两组 APFS 副本里对照重跑证明，记录在 `research/manifests/switch_impact_2026-09-28/README.md`）：
- B-1、B-2 的全部 94 个输出、策略容量 K_* 与 `snapshot_windows`，切换前后逐字节一致；结论与 v5 引用的数字都不变。
- 为此修了两处，修复后在切换前、切换后的主表上输出都与 v5 逐字节一致（理由见上述记录）：
  - `src/phaseB/build_signals.py`：信号面板排除 `cboe_snapshot` 行。否则重跑会给 TSM 多出 2026-09-25 一行，并用 2019–20 的观测给它排百分位。
  - `src/strategy/capacity_snapshot.py`：百分位要求 ASOF 之前一年内至少 60 个真实观测。否则新股和 ETF 只有 1 个观测时百分位恒为 100，TSM 会取到 2020 年的值。
- 重写的报告：`research/phaseA/F_coverage_matrix.csv`、`F_iv_rv_ratio.csv`、`F_level_adj_factors.csv`、`F_master_summary.json`（路径改为项目内相对路径）。手写的 `F_iv_history_sources.md` §0 与页首表已同步，`verify_iv_master` 23/23 通过。

如果以后要回到切换前的主表：`build_iv_master.py --exclude alphaquery --no-snapshot --force`，再把 `CURRENT` 改回 `inputs_2026-09-28.json`。
