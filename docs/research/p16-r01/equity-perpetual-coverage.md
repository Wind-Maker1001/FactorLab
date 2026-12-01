# P16-R01：股票及指数永续合约覆盖

## 官方公开 API 实测

观测时间：**2026-12-01 10:14:56–10:17:47 UTC**。生产环境返回 **209 个 `TRADING / EQUITY` 合约**，其中 208 个 USDT 报价、1 个 USD1 报价。加上 HK_EQUITY 17、KR_EQUITY 8、CN_EQUITY 2，广义股票分类共 **236 个交易中合约**。这是合约数，不是独立普通股数量；其中包括 ETF、杠杆/反向产品和不同区域敞口。

**结论：** 当前截面不是只有两三个标的，具备开展独立合约层面截面研究的调查价值。真正可回测的历史截面仍须通过逐标的历史采集、上市资格和缺口审查确认；不能把今日 208 个 USDT 合约倒填到历史。现有历史仅为数月，不能形成多年美股永续收益。

生产 `exchangeInfo.serverTime` 为 `2026-12-01 03:05:27.952 UTC`，早于抓取时间；Demo 元数据时间也较旧。以下交易规则属于抓取到的快照，不视为秒级实时规则或历史规则。Ticker/book 的事件时间接近实际抓取时间。

## 完整历史采集与资格结论

已完成固定 208 个 EQUITY/USDT 合约的真实小时线及资金费采集，截止 2026-12-01 00:00 UTC。207 个合约在各自上市后的小时网格完整；208 个调查标的全部保留，缺口标的不静默剔除。

按原 1440 小时历史、滞后 720 小时成交额至少 6 亿 USDT、99% 完整率和最多 50 标的规则，53 个合约曾合格，小时合格数峰值 49。首个全天至少 15 个合格标的的日期为 **2026-07-14**，至 11 月 30 日仅 **140 个完整日**，最后一日为 48 个。

当前可开展独立历史描述性观察，但不足以形成三个各至少 60 个有效日的非重叠主检验窗口（至少需要 180 日，尚未计算隔离间隔）。本轮不缩短统计门槛、重叠窗口或回填上市前数据来生成三窗口确认；股票永续六项主检验保留数据不足状态，后续继续覆盖与独立前瞻观察。140 日是历史覆盖，不是 120 个全新前瞻日。

## 来源

- [生产 exchangeInfo](https://fapi.binance.com/fapi/v1/exchangeInfo)：分类、状态、onboardDate、报价币种和订单规则。
- [全部 24 小时 ticker](https://fapi.binance.com/fapi/v1/ticker/24hr)：按 symbol 与元数据关联的真实 Quote Volume。
- [Funding Info](https://fapi.binance.com/fapi/v1/fundingInfo)：当前结算间隔、上下限。
- [QQQ 实际资金费记录](https://fapi.binance.com/fapi/v1/fundingRate?symbol=QQQUSDT&limit=12)。
- 首条日线探测：[TSLA](https://fapi.binance.com/fapi/v1/klines?symbol=TSLAUSDT&interval=1d&startTime=0&limit=1)、[NVDA](https://fapi.binance.com/fapi/v1/klines?symbol=NVDAUSDT&interval=1d&startTime=0&limit=1)、[QQQ](https://fapi.binance.com/fapi/v1/klines?symbol=QQQUSDT&interval=1d&startTime=0&limit=2)。
- [Demo exchangeInfo](https://demo-fapi.binance.com/fapi/v1/exchangeInfo)、[QQQ Demo book](https://demo-fapi.binance.com/fapi/v1/ticker/bookTicker?symbol=QQQUSDT)。
- 官方协议：[Exchange Information](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Exchange-Information)、[Funding Rate History](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History)、[Funding Info](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-Info)、[New Order](https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/New-Order)。

## 上市及历史

| 合约/批次 | 元数据上市时间 UTC |
|---|---|
| TSLAUSDT | 2026-01-28 14:30 |
| INTCUSDT / HOODUSDT | 2026-02-02 14:30 / 14:45 |
| MSTR / AMZN / CRCL / COIN / PLTR | 2026-02-09 14:30–15:10 |
| META / NVDA / GOOGL | 2026-03-26 14:30 / 14:40 / 14:50 |
| QQQ / SPY / AAPL / TSM | 2026-04-06 13:30 / 13:40 / 13:50 / 14:00 |
| MSFT / AVGO / BABA | 2026-04-20 13:30 / 13:40 / 13:50 |
| JNJ / AMDL / NIO | 2026-11-20 09:30 / 09:35 / 09:40 |

首条日线返回 TSLA 2026-01-28、NVDA 2026-03-26、QQQ 2026-04-06，与上市日一致。日线开盘时间为 UTC 零点，不代表上市当日零点已有可交易价格。首条记录探测不证明连续覆盖，也不包含已退市合约。当前发现集不能独自恢复历史上市集合、规则、公司行动或标的映射。

交易所分类不等同于已核实证券标识；合约名不能自行证明发行人、股类、ADR 比率、ETF 杠杆或股东权利。

## 流动性

同次全部 ticker 与四类股票元数据关联得到 236 行。以下均为 USDT 报价合约，约 10:17 UTC 的滚动 24 小时成交额：

| 合约 | Quote Volume（USDT） |
|---|---:|
| SOXLUSDT | 4821379634.26650 |
| SKHYNIXUSDT | 3092515184.62130 |
| SNDKUSDT | 2199729463.02860 |
| NVDAUSDT | 1603080816.03970 |
| ANTUSDT | 1349390433.41310 |
| SOXSUSDT | 1199962693.62140 |
| QQQUSDT | 539095946.51950 |
| MSTRUSDT | 394670290.59730 |
| GOOGLUSDT | 316842176.26440 |
| TQQQUSDT | 249723302.69250 |

这些是交易所报告的衍生品成交额，不是股票现货量或可执行容量保证。单次 QQQ 与 NVDA 查询分别返回 539870618.50760、1602777987.90330 USDT，与批量查询因滚动窗口不同而略有差异。历史资格必须使用滞后历史 Quote Volume；点差、深度及交易时段成本仍需单独记录。USD1 和 USDT 不直接相加。

## 资金费及规则

Funding Info 覆盖上述 236 合约，其中 209 条报告 8 小时间隔、27 条报告 4 小时间隔；此汇总不代表所有 EQUITY 均为 8 小时。QQQ、SPY、NVDA、TSLA 各自记录为 8 小时，上下限为每次 ±0.02000000，即 **±2%**，不是 ±2 bp。

QQQ 最近 12 次记录间隔约 8 小时，首条费率为 0.00013547，其余 11 条为 0。实测零费率与缺失值不同。历史变频和限幅须使用历史事件/带日期的证据，不能倒用当前设置。

QQQ 当前规则：价格 tick 0.01000；LOT_SIZE 最小及步长 0.01、最大 20000；MARKET_LOT_SIZE 最大 2000；最小名义额 5；最大订单数 200；价格乘数 0.9700/1.0300；POSITION_RISK_CONTROL 为 NONE。除这些过滤器外还需考虑保证金、杠杆及账户权限。

永续合约协议支持开空，不需要股票借券。交易所层面的 SELL/SHORT 支持不等同于特定账户权限，也不等于现有所有研究入口均支持多空。`research/binance_perpetual.py` 为 1x LIMIT long-only；Funding Carry 应选择已有共享多空账户执行器，不把该 long-only 入口直接改名复用。

## Demo 覆盖

Demo EQUITY 元数据有 24 个合约：20 TRADING、2 PENDING_TRADING、2 SETTLING；另有两个与生产 KR_EQUITY 重叠的 TRADING 合约在 Demo 被归类为 HK_EQUITY。合计 **22 个**与生产广义股票集合重叠的 metadata-TRADING 合约。

20 个 Demo EQUITY TRADING 合约为 TSLA、HOOD、INTC、CRCL、AMZN、MSTR、COIN、PLTR、EWJ、PAYP、META、NVDA、GOOGL、SPY、QQQ、MVLL、KORU、SOXL、SOXS、MU（均 USDT），另两个为 SKHYNIXUSDT、SAMSUNGUSDT。

QQQ Demo 公共 book 返回 bid 662.46000（0.48）、ask 662.50000（65.17），说明存在当时公共报价；不构成多空下单或成交验证。生产完整截面和 Demo 子集必须作为不同实验，不拼接曲线。

## 可复用入口及下一步

现有 `integrations/binance` 的 discover/collect/update/history/series/replay 以及 `binance_research.py` 可保留原始回执、不可变数据代次、观察截止和缺口信息。现有发现范围为 EQUITY，不含其余区域分类；起始研究建议限定 208 个 USDT 合约，不自动扩展区域。现有独立股票现货数据源不等同于这些永续合约。

NVDA 截至 2026-11-22 的部分历史已被既有研究使用，不属于新样本。

**TODO：** 在宣称历史跨市场验证前，使用现有采集器取得多标的小时线及真实资金费事件，固定不可变数据版本，审查缺口、上市与退市覆盖、实际历史资格和结算标记；然后冻结与原 Funding Carry 独立的合约研究协议。若合格历史截面不足，转为独立前瞻观测，不强行形成组合。
