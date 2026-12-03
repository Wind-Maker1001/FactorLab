# P19-05：衍生品持仓量与链上数据研究接入

## 来源与实际覆盖

采用 Binance Vision 官方 USD-M daily metrics 归档，而不是用近期 OI API 推定多年历史。数据归属 Binance Vision；以下覆盖分清目录探测、边界实取和连续下载。

| 来源 | 实际验证 | 接入判断 |
| --- | --- | --- |
| Binance `/futures/data/openInterestHist` | 近期请求成功；2022 年窗口及 31 天前请求返回 400。官方连接器说明最新 30 天、5m 至 1d、默认 30/最大 500；实测 limit=500 和 501 分别返回 500 和 501 条 | 文档上限与实测不一致，不能声称服务强制 500；不依赖它取得多年历史 |
| Binance Vision USD-M daily metrics | 六标的目录首键：BTCUSDT 2020-09-01，其余五个 2021-12-01；均实际下载首日和 2026-12-02 文件。查询时最新目录日为 2026-12-02。另验证 2022-11-01、2026-10 边界样本 | 日 ZIP 无 API 分页；按指定日期和标的有界下载。目录跨度不等于已验证连续覆盖 |
| Coin Metrics Community API | BTC/ETH 在 2020-01、2022-11、2026-12 的四指标实际返回；正式快照为 2022-11 的 60 行，响应无下一页 token | 接入最小离线 JSON 快照，不建节点、索引器或通用数据库 |
| Glassnode / CryptoQuant | 无密钥请求实际返回 401 | 不引入付费依赖 |

OI 连续采集范围为 **[2022-11-01, 2023-02-01)**，标的为 BTCUSDT、ETHUSDT、SOLUSDT、BNBUSDT、XRPUSDT、ADAUSDT。每个标的 26,496 条，共 **158,976 条、92 天、552 个成功日 ZIP、原始响应 6,859,771 字节**；请求的 5 分钟网格缺口为零。该规模用于固定的小型研究，不代表整个目录历史无缺口。下载中出现 TLS EOF 和超时后，利用已有缓存降低并发恢复，没有伪造失败日期。

原始 `create_time` 为 UTC 观测标签；`sum_open_interest` 标准化为基础资产数量，`sum_open_interest_value` 为 USDT 名义价值，不将 USDT 写成 USD。BTC 2022-11-01 首条数量为 134355.504、名义价值为 2751998635.29785250。早期文件存在完全重复记录，折叠后一天 288 个观测；冲突重复拒绝导入。部分近期文件未按时间排序，归一化后排序。

BTC 首日文件的 LastModified 为 2026-03-18，其他五标的首键 LastModified 为 2023-06-16。这些是修订/存储证据，不是原始发布时间。OI `available_at` 只记录首次本地取得时间；固定归档版本不能消除历史修订偏差。

**许可：** [Binance Dataset Terms](https://github.com/binance/binance-public-data/blob/master/TERMS_AND_CONDITIONS.md) 当前版本 1.0（2026-08-26）规定 CC BY-NC-SA 4.0，商业用途须另行书面企业授权；README 工具代码的 MIT 不能代替数据许可。[Coin Metrics 社区数据许可](https://github.com/coinmetrics/data/blob/master/LICENSE) 为 CC BY-NC 4.0。本次为非商业离线研究，原始数据不随源码发布。

来源入口：[Binance Vision](https://data.binance.vision/)、[Binance public-data](https://github.com/binance/binance-public-data)、[OI API](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics)、[Coin Metrics API](https://community-api.coinmetrics.io/v4/timeseries/asset-metrics)。边界实取摘要见 [source-probes.json](evidence/source-probes.json)。参考项目 [carry](https://github.com/DaruFinance/quant-research-framework/tree/main/backtester/carry) 的本地加载接口不被当作历史供应或发布时间证据。

## 资产复用、版本与消费

复用既有 `P14-03/binance-hourly` 的 30 标的小时线/Funding 版本，选取其中六标的，不重新下载价格和资金费。既有版本只包含 bars_1h/funding，没有 OI；BTC 小时线覆盖 2022-11-01 至 2026-12-01，35,808 小时无缺口。P16-R01 已明确的 OI 缺失不能用既有行情代替。

研究固定版本：

- 市场：`d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a`
- OI：`45641bbdafd69360902f0e879070a5cd07c869d5649f80d401192cbfe92d2e35`
- 链上：`cc0c11ddd0b83afe823b18cefc702f7ca764cc0b051201a536a3ab043b389cc5`

复用 DataVersionStore 的不可变月分区、父版本、修订分类、原始回执及固定版本读取；可选观测集导入保留原有市场数据与合约身份。相同值重新取得时保留首次知识时间；值发生改变则产生修订版本。DataHub 复用 SourceMetadata 和 QueryResult，提供 OI/链上查询、单位和来源信息。

ResearchPanel 的小时标签是 bar-open，决策为一小时后；OI 必须严格早于决策，默认最多陈旧 5 分钟，Funding 同刻记录不视为已知。严格消费同时要求 `available_at < decision`。缺失、上市前、404、网格缺口均保持缺失，禁止无限前填。回顾性消费必须显式选择 retrospective。

知识截止过滤作用于**所选固定版本**，不会自动跨父版本恢复被修订的旧值；研究历史 vintage 应固定先前版本。它不是完整双时间数据库，也不将今天取得的历史归档称作当年可交易数据。真实研究的严格历史 PIT 对齐为 **0 个 symbol-hours**，回顾性对齐为 **13,248 个 symbol-hours**。

## 链上接入判断

交易所余额/流入/流出可研究现货供给、流动性压力与衍生品杠杆的关系，足以支持最小快照加载；活跃地址仅作为网络活动代理，不解释为用户数或 Carry Alpha。

固定指标为 `AdrActCnt`（地址数）、`SplyExNtv`（原生资产数量）、`FlowInExUSD` / `FlowOutExUSD`（USD）。实际 BTC/ETH 各 30 天、每指标 30 个非空值，共 **60 行、240 个指标值、原始响应 28,630 字节**。各指标可单独缺失，不补零；资产 BTC/ETH 不猜映射为交易对。

快照首次导入时间为 `2026-12-03T20:33:39.063923+00:00`。2022 年观测的交易所指标含 2026 年的 flash 状态时间，原样保留为 provider_status，不能解释为历史首次发布时间。以 2022-12-01 为知识截止返回零行。当前快照没有建立原始发布/修订 vintage 序列，因此本次不运行链上历史 Alpha 检验。真实消费摘要见 [onchain-snapshot.json](evidence/onchain-snapshot.json)。

## 固定最小研究

复用既有因子/标签/统计接口，固定三个信号：24 小时 OI 变化、OI 变化乘价格变化、OI 变化乘 24 小时 Funding 和；24 小时变化要求全部 25 个小时观测有效。每日取 23 点 bar-open 标签，使用 next-open 到次日 open 的收益标签；分组数 3、最少 3 标的。对照既有 `illiquidity_168` 的横截面秩相关，不做参数搜索、方向翻转或策略优化。

每信号有效小时观测 13,104 个；92 个日槽位中 89 个有效 IC 日。沿用 HAC20 与 20 天 moving-block bootstrap（2,000 次、seed 42）。

| 信号 | 平均 Rank IC | HAC p | HAC 95% CI | MBB 95% CI | 与流动性因子平均秩相关 |
| --- | ---: | ---: | --- | --- | ---: |
| OI change 24h | -0.03307 | 0.30682 | [-0.09648, 0.03035] | [-0.08261, 0.04598] | 0.01244 |
| OI × price | 0.00289 | 0.94609 | [-0.08085, 0.08663] | [-0.04571, 0.11057] | 0.00168 |
| OI × funding | -0.05618 | 0.06628 | [-0.11614, 0.00378] | [-0.10560, 0.00994] | 0.02185 |

三个区间均包含零，未建立稳健预测 Alpha。低流动性相关性本身不证明增量 Alpha。这里是六标的、小窗口、复用历史、忽略未知原始发布时间的**描述性结果**，不作为可交易 PIT 或新增样本证据；正式增量研究属于 P19-R01。完整结果见 [oi-study.json](evidence/oi-study.json)。

## 复现与验证

本地路径按实际资产位置替换；end 为不含端点：

```bash
python -I tools/research/collect_open_interest.py --root /path/to/oi --symbols BTCUSDT ETHUSDT SOLUSDT BNBUSDT XRPUSDT ADAUSDT --start 2022-11-01 --end 2023-02-01 --workers 4
python -I tools/research/import_onchain_snapshot.py --root /path/to/onchain --input /path/to/snapshot.json --source-url https://community-api.coinmetrics.io/v4/timeseries/asset-metrics
python -I tools/research/study_open_interest.py --market /path/to/binance-hourly --oi /path/to/oi --market-version d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a --oi-version 45641bbdafd69360902f0e879070a5cd07c869d5649f80d401192cbfe92d2e35 --symbols BTCUSDT ETHUSDT SOLUSDT BNBUSDT XRPUSDT ADAUSDT --start 2022-11-01 --end 2023-02-01 --output /path/to/oi-study.json
```

定向及兼容回归覆盖 OI、链上、DataVersionStore、DataHub、横截面因子、Funding Carry、Basis Carry、Liquidity Carry。最终完整结果为 **72 项通过（34.88 秒）**，包含每日午夜约束反例。最终采集器成功重放六标的缓存并发布增量版本 `d7be505c0f25a67b0dc112a872cd7e943305acb91d62a0cf19f3b44f162e4673`，六标的仍各 26,496 条且零缺口；研究继续固定原始 OI 版本以保持结果可复现。测试覆盖未来知识时间、同刻边界、不可用新记录不遮蔽旧记录、陈旧度、小时标签、修订固定版本、首次取得保留、缺口/重复/单位与旧市场分区保留。

## 交付引用

实现提交：[be4e5080](https://github.com/Wind-Maker1001/FactorLab/commit/be4e5080)；来源/研究证据提交：[b3ef8379](https://github.com/Wind-Maker1001/FactorLab/commit/b3ef8379)。

独立 Draft PR：[#348](https://github.com/Wind-Maker1001/FactorLab/pull/348)，分支 `feat/p19-05-derivatives-data`，未合并。
