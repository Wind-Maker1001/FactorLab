# P16-R01：美股借券及 Qlib 联合研究可行性

调查日期：2026-12-01。以下为数据和已有证据调查，不是新增回测。

## D. 美股借券及拥挤度

现有研究资产未发现按证券、日期组织的历史借券费、可借量、利用率或空头持仓面板。`src/factorlab/backtest/pairs.py` 的 `BorrowTerms` 接受调用方提供的借券容量和年费率；`src/factorlab/trading/equity_financing.py` 可记账借券费、融资和空头股息，但两者都不提供真实历史借券数据。

| 数据源 | 已核实覆盖 | 研究用途与边界 |
|---|---|---|
| [FINRA Short Sale Volume](https://www.finra.org/finra-data/browse-catalog/short-sale-volume-data)、[解释公告](https://www.finra.org/rules-guidance/notices/information-notice-051019) | 自 2009-11-09 发布日度卖空成交文件；网格展示最近 365 日，旧数据另有文件/API 入口。覆盖向 FINRA 设施报告的交易，不是全市场合并成交。 | 属于交易流量，不是空头持仓、借券费、可借量或利用率。日内卖空可当日平仓，不能累加为 short interest。 |
| [FINRA Equity Short Interest](https://www.finra.org/finra-data/browse-catalog/equity-short-interest) | 半月报告；网页描述五年滚动网格/API 及历史文件。该入口面向 OTC 股票，上市股票需要核实交易所披露来源。 | 属于时点持仓。信号须按实际公布时间而非持仓结算日可得；尚未获得 20 年上市美股面板。 |
| [IBKR Short Securities Availability](https://www.interactivebrokers.com/en/trading/short-securities-availability.php) | 实时可借信息入口。 | 券商特定可借信息，不代表全市场供给，也不建立历史费率/容量覆盖。 |
| [iBorrowDesk](https://www.iborrowdesk.com/faq)、[S&P Global Securities Finance](https://www.spglobal.com/marketintelligence/en/solutions/securities-finance)、[ORTEX](https://www.ortex.com/short-interest/) | 本次直接访问返回 HTTP 403。 | 仅作为采购/数据获取线索；尚未核实授权、历史起点、字段或可用样本。 |

借券利用率需要同一出借方覆盖下的 on-loan 分子及 lendable-supply 分母。Short-interest/float、days-to-cover、卖空成交比例均不等价于利用率。可借量是券商/出借方可触达库存，不是全市场可贷供给。借券费通常由空头承担；高借券费不能像永续合约高正资金费一样被空头直接收取。

**结论：** 真实历史借券成本及利用率策略目前数据受阻，不计算伪成本调整收益。公开卖空流量可支持另一个事先定义的流量假设，但不能替代本研究。所需数据包括：含退市及公司行动的证券标识、观察及首次公布时间、费率和计息口径、可借/可贷/已借数量及出借方范围、持仓和流通股分母、召回/强制买入/locate 规则、股息、融资和担保品规则。不能以零借券费、无限库存或当前可做空状态代替历史。

## E. Qlib 既有证据与合作方残差延续

V69 原源码在 `tests/fixtures/v69_original/v69/strategy.py`，继承链及原协议见同目录 README 和 `original_configs/research_2023_2026/`。V179/V182 原源码在 `tests/fixtures/v179_v182_original/`，配套 `replay_config.json`、协议、来源清单和 `verification.json`。原生策略入口位于 `src/factorlab/strategies/`；V179/V182 需要因果 Ridge 模型产物，已有训练入口 `tools/research/train_v179_v182_ridge.py`。

这些是不同于合作方 38 标的多空残差策略的既有参考。其配置采用 300000 USD 初始资本、每周首交易日开盘交易、此前交易日收盘信息、正常单边交易成本 0.10%、压力成本 0.30%；V179/V182 标的为 AAPL、SNDK、BA、C、JPM、GE、TQQQ、QQQ。不能用这些策略的业绩证明合作方结果。

### 已归档账户结果（非本轮新增复现）

目标期实际交易日为 2023-01-03 至 2026-11-23，共 977 日。百分比为百分数单位，费用为 USD。Beta 使用 SP500TR 基准。

| 正常成本目标期 | V69 | V179 | V182 |
|---|---:|---:|---:|
| 净收益 | 38.8325% | 186.9815% | 177.1905% |
| CAGR | 8.8311% | 31.2488% | 30.0789% |
| 最大回撤幅度 | 4.2431% | 15.2525% | 15.1230% |
| Sharpe | 1.8378 | 1.7779 | 1.7542 |
| Sortino | 2.9316 | 2.8250 | 2.7670 |
| Beta | 0.1768 | 0.5923 | 0.5905 |
| 平均敞口 | 19.1677% | 65.0562% | 65.0424% |
| 成交数 | 371 | 873 | 874 |
| 费用 | 4588.27 | 29726.53 | 29125.61 |
| 基准收益 | 98.7816% | 98.7816% | 98.7816% |

来源：V69 的 `fixture/v69_target_normal/result.json`、`sp500_report.csv`；V179/V182 的 `verification.json` 及 `accounts/<version>/target/<case>/`。V179 已归档二十年正常成本记录为 5032 日、CAGR 11.3009%、回撤 25.7486%、Sharpe 0.8256%；压力成本 CAGR 8.5562%、回撤 27.5527%、Sharpe 0.6495%。该归档未提供 V182 二十年结果。

完整重放还需要恢复原行情：V69 引用的 `fixture/market` 和 V179/V182 引用的 `fixtures/history` 未在对应 fixture 中找到。归档指标不能代替输入数据和因果模型产物。

### 合作方策略的具体输入缺口

已知规则为：38 标的、21 交易日 Beta、近 5 日残差动量跳过最近 1 日、多空各 5、80% 总敞口、每 3 交易日调仓。未找到匹配的源码、38 标的名单、成本证据、逐日账户或完整绩效；约二十年 5% 年化仍为合作方初步结果。

独立核对需要取得：

1. 原始源码、版本配置、准确标的名单及历史入选规则，含 IPO、退市、改名处理。
2. 起止日期、价格/成交量数据和调整口径、交易日历、市场基准；Beta 回归截距、收益定义、估计时滞与缺失值规则。
3. 残差累计及 skip 的精确边界、标准化、并列排序和权重规则，调仓相位及成交时点。
4. 手续费、价差、滑点、冲击、借券费/容量、股息、融资、担保品和召回处理。
5. 逐日净值、持仓、成交、成本分项、完整及分年指标、基准序列和样本选择历史。

**结论：** 在具体输入到位前，合作方策略属于待核对而非已复现，也不应凭描述另造策略去拟合 5% 年化。输入到位后使用共享账户比较多空贡献、实际 Beta、最大回撤、成本和相对于普通动量的增量；若证据否定机制，则停止，不事后调参抢救。
