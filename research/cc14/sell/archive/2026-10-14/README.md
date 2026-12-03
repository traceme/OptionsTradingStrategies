# 2026-10-14 那一期存档

用户于 2026-11-14 要求全部持仓研究股票按最新价格和财报重估，并生成本周行动卡。刷新前从当前工作树复制上一期研究结果；源结果对应提交 `3838579`，其后提交仅增加 NBIS／CRWV 专项研究与核查记录，不改变本期周度估值和选约。

- 保留 data、fund、options、plan、recheck、user_band、valuation、cards 的完整原输出及方案文档、数字登记和规格。
- `valuation/snapshot.csv` 为原 `data/cc14/valuation/snapshot.csv`，供历史对比读取。
- `fundamental_inputs/` 保留刷新前的基本面派生 CSV；原始抓取资料仍保留在各日期数据目录，不删除或覆盖。
- 本轮的新价格、期权链和原始资料按新日期另存。旧行动卡数字不随本轮重算改变。
