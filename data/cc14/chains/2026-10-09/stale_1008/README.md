# FORM、HBM 的 10-08 链（临时）

2026-10-10（周六）抓取时，Cboe 延迟报价对 FORM、HBM 仍停在 10-08 收盘（last_trade_time 2026-10-08T15:59:5x，文件时间戳 10-09 00:41 / 10-08 23:41 UTC），
`fetch_chains.py` 按规则拒绝写出 10-09 链。原始 JSON 存在本目录。为不阻塞其余各步的开发，
`../FORM.parquet`、`../HBM.parquet` 暂由这两份 10-08 报价生成（underlying_price = 10-08 收盘，另加列 quote_asof = 2026-10-08）。
周一（10-12）美东开盘前，Cboe 文件会是 10-09 收盘，届时把这两个 parquet 移到本目录、重抓，再重跑下游。

另：TEM 的 10-09 文件也停在盘中（Cboe 标的最后成交 15:27 ET、期权报价最晚 15:42 ET，close 字段 71.55 不是收盘价 70.93）。
`../TEM.parquet` 加了列 quote_asof 标明这一点，原始 JSON 另存为本目录的 TEM_1009_1542.json.gz；周一与 FORM、HBM 一起重抓。

## 已重抓（2026-10-11）
Cboe 文件在 2026-10-10 19:11–19:51 ET 更新为 10-09 收盘（TEM 70.93、FORM 139.67、HBM 26.12，last_trade_time 15:59:59）。
临时 parquet 与 TEM 盘中原始 JSON（原 `../raw/TEM.json.gz`）移到 `placeholder/`，三只用 `fetch_chains.py --asof 2026-10-09 --tickers FORM,HBM,TEM` 重抓，下游经 `run_week.sh build` 重算。
