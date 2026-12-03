# 2026-11-13 那一期存档

刷新前复制完整周度输出、方案、数字登记、规格、全部版本行动卡，以及可变基本面输入。
`valuation/snapshot.csv` 与 `fundamental_inputs/snapshot.csv` 都是本期原快照。
`project_view/` 保存当期源码、日期输入与专项历史报告的依赖；原历史代码、报告和清单没有改写。
`archive_manifest.json` 登记原路径、存档路径和逐文件 SHA-256；已有存档禁止覆盖。
历史核查只在临时项目副本运行存档中的原核查脚本，不读取 current 快照/曲面/源码，也不把核查产物写回历史目录。

复核：`python3 -I -W ignore src/cc14/sell/archive_week.py verify --asof 2026-11-13`。
