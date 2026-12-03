# 六只专项：复算及边界

本目录是独立研究修订，不覆盖本周原行动卡、期权链、user_band 或任何 v5 冻结输入。Codex 项目只读。行情时点由 facts.json 固定；此处报告不是实时交易信号。

## 生成顺序

在项目根目录，用项目指定 Python 解释器并加 `-I -W ignore`：

```text
src/valuation/six_review/diagnose_old.py
src/valuation/six_review/compare_codex.py
src/valuation/six_review/evidence_intc_be_tem.py
src/valuation/six_review/evidence_lite_mrvl_tsm.py
src/valuation/six_review/inputs.py
src/valuation/six_review/model.py
src/valuation/six_review/analyze.py
src/valuation/six_review/report.py
src/valuation/six_review/test_model.py
src/valuation/six_review/seal.py
src/valuation/six_review/verify.py
```

`fetch_sources.py` 只用于取得本次独立目录的两个官方附件；已有缓存优先，不为复算重新联网。复算生成步骤会覆盖本专项自身结果，历史版本复算应在项目副本完成；不要用新一周的 current snapshot 覆盖本期结果。独立核查不会重新运行生成步骤，只更新核查记录。

最终还运行 `bash src/run_all_verify.sh --quick`。它要求所有冻结输入无漂移，并检查研究数据只读性。`seal.py` 是本专项文件指纹登记，不是授权改变既有冻结输入；任何代码/报告改动后先重算受影响产物，最后登记指纹，不可只重登记以掩盖未复算。

## 表格含义

- `summary.csv`：两种基准、机械分类、方法跨度和研究判断，不为两种方法设任意平均权重。
- `facts.json`、两份 `evidence_*.json`：来源路径、原文定位、指纹、资本结构；供应商预期不是已实现事实。
- `assumptions.json`：经营路径、资本投入、要求回报及资本缓冲；均非管理层承诺。
- `operating_cases.csv`、`cashflows.csv`：联合经营情景和逐期现金流。
- `sensitivity.csv`：单因素变化；股份压力不等于预测公司一定发行股票。
- `reverse_checks.csv`：现价需要的折现率或退出倍数，仅诊断，不反写主假设。
- `merger_pair.csv`：两只换股完成条件、相同最终股权的价值关系。
- `personalis_cashflows.csv`、`personalis_values.csv`、`tem_transaction.csv`：交易双方预测、经济股权薪酬、交割均价/现金选择/奖励股数及共识去重压力。
- `report_tables.csv`、`report_prose.csv`：报告数字的转录登记，接入根文档数字锚点；上游另由独立核查重算。

## 研究中纠正的口径

- INTC：复核补入已确认可退款税收应收款，以研究假设回收时点折现；不将它与普通亏损税盾混为一谈。少数股东经济索偿未闭环，增加绝对金额压力。
- 税损：基准未加既有税盾；新增亏损抵扣仍是未按司法辖区校准的简化，另列取消抵扣和TEM既有联邦税盾机械上界，并补盈利失败压力。
- TSM：补全流动债和融资租赁债。未来资本投入/折旧参数用含使用权投入/折旧的经济口径，不再额外扣租金或租赁本金偿付；这仍是参数化预测而非逐项租约模型。保留漏计现有租赁本金的反事实敏感性以显示边界脆弱性，不把漏项当可选正确口径。
- BE：补融资义务及融资租赁，客户对价不加作金融资产。
- TEM：识别旧折旧摊销漏项、最新股数、经常股权薪酬和待完成收购；目标股票资产与并表价值不能重复加。
- LITE/MRVL：历史会计损失、处置利润不代表可持续经营价值；转债本金、转换股份及股权奖励分别处理。

## 不把数学核查冒充投资证明

独立核查不导入主模型：从收入递推现金税、投入、折现与终值；以分段线性资本索偿求股价，区别于主模型的二分法；再核对并购股权关系及目标现金流。来源指纹只能证明引用未变，不自动证明外部资料真实或预测可实现。

本次主模型按合并经济利润定价，分部只用于约束已报收入/利润，不虚构总部费用分摊和分部加总价格。历史风险暴露推得的要求回报是偏保守的代理，资本结构和经营风险无法精确分离，因此必须与盈利倍数法并列。两种方法共享收入/利润路径，不是完全独立模型投票。

尚未完成的收购不赋人为完成概率。TEM 的目标新增价值全加与不加是共识并表不透明的两端压力，并不证明内部交易已完整抵销。股票奖励、债券补偿、少数股东权益与交割前现金变化仍有估计误差。报告的条件性结论不得升级为精确目标价。
