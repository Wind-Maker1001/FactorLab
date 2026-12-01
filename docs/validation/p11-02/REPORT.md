# P11-02 — Alpaca V69/V179/V182 自然交易与共享账户验收

## 工程验收与自然事件边界

工程基线同步至 `origin/main f33ee309`，合并无文本冲突，复用主线公共交易、资金会计及风险实现。输入准备和只读取证入口已完成；自然交易实证按已发生事件更新，后续事件由 [P16-01（PR #315）](https://github.com/Wind-Maker1001/FactorLab/pull/315) 及长期策略绩效观测持续收集，不将未来自然成交作为本 PR 无限等待的前置条件。

| 实例 | 自然决策 | 官方自然成交 | 运行状态及证据时点 |
| --- | --- | --- | --- |
| V69_CAUSAL | NATURAL_DECISION_ACCEPTED；本周 checkpoint 为2026年第49周 | OFFICIAL_FILL_ACCEPTED；AAPL BUY 12.256240064股 | 2026-12-01 14:45–14:46 UTC：WAITING_NEXT_WEEK |
| P10-12-V179 / V179_TREND_BLEND | PENDING_NATURAL_EVENT；watermark=0 | PENDING_NATURAL_EVENT | 同时点 WAITING_EVENT；calendar/natural_week_open，周二不是本周首交易日 |
| P10-12-V182 / V182_RECOVERY_BLEND | PENDING_NATURAL_EVENT；watermark=0 | PENDING_NATURAL_EVENT | 同上 |

本轮 [15:01:54 UTC原账本只读回执](natural-observation-20261201.json)确认：V69原自然event=`2026-11-30`、event_time=`2026-11-30 14:30:59.042474+00:00`，input_identity及dispatch保留；信号截止11月27日、session11月30日。本周checkpoint=[2026,49]。V179/V182仍各0条已提交决策、watermark=0、现金各50、持仓为空，active/stable均保持原包。原11月30日14:35:22日报曾分别记录`PREPARATION_INCOMPLETE/INCOMPLETE_QUOTE:C`及`INCOMPLETE_QUOTE:BA`；本日周二等待不能抹去周一未取得自然决策的实际准备不完整证据。

15:00:22心跳PID73977、account_recovered=true、行情/交易流CONNECTED、clock_open/fresh_quotes=true；独立LONG-SHORT仍因Decimal故障处于自动ROLLBACK/WAIT_OLD_POSITIONS，execution为BLOCKED_INSTANCES。healthy=true仅是连接健康，不能写成全实例运行通过。

V179/V182 的等待不是已提交的无信号 HOLD、合法零目标或风险拒绝；没有原决策就不赋予这些解释。三策略金融有效性仍为 **FINANCIAL_EVIDENCE_INSUFFICIENT**：V69 的真实成交证明执行发生，不证明策略已产生稳定超额收益，亦不替代 V179/V182 尚未发生的自然事件。

## V69 官方成交、归属及账户对账

[P16-01取证报告（a24859e8）](https://github.com/Wind-Maker1001/FactorLab/blob/a24859e86cf7a9dcb9350cf83c0500ba250d7ed2/docs/validation/p16-01/REPORT.md)于 **2026-12-01 13:45:44 UTC** 使用原 owner 的 Paper 凭据，只读官方账户及完整日期范围活动（2026-11-30 00:00 至 2026-12-01 13:50 UTC），返回7条活动且未触发分页：

- 4条 AAPL BUY 成交合计 **12.256240064股、4388.71675491520 USD**，全部关联官方原订单 `312476be-554e-4aad-bec5-7660d5c31b45`；原计划和执行快照归属 **V69_CAUSAL**。
- 唯一卖出为 F sell_short 1股、12.16 USD，订单 `182097c0-52c1-4b39-b0a1-ce2c8bf153c5`，归属独立 **P11-01-LONG-SHORT**；不混入 V69/V179/V182 成交或收益。
- 另有 REG、CAT 两笔 executed FEE，各 -0.01 USD。REG 描述的全部12.16 USD卖出所得由完整官方成交范围唯一关联 LONG-SHORT；其精确 subtype 合同与归属分开。CAT 描述5 trades，对应4条AAPL及1条F成交，涉及两个策略；按账户每日累计向上舍入的0.01 USD不能按笔数虚构逐策略费用。

本轮 [15:02:37–15:02:40 UTC官方GET回执](official-observation-20261201.json)再次确认原AAPL订单FILLED，client ID=`flp-1135e396bedc4dbb3232db97fd9971bfd77661c4`，submitted_at=11月30日14:36:20.461009 UTC、filled_at=14:38:58.282393 UTC，filled_avg_price=358.080188。金额按4条FILL逐笔价格×数量合计，不以舍入后的订单均价重算替代。活动中的部分成交时间与累计状态并非完全按累计数量递增，保留官方原件，不通过重新排序累计值制造额外成交。

原自然目标还包含GE=13.547643268，两标的原始目标权重各0.044000000000000004。原计划`840fd20422b2392be958c2c2dbb5e347`虽phase=COMPLETE，但abandoned=true、stop_reason=ABANDONED_REBALANCE，保留GE/STALE_QUOTE及AAPL/UNRESOLVED_ORDER_OUTCOME历史原因。原AAPL订单当前FILLED、active=0；GE未成交、实际归属0。故本次证明AAPL真实执行，不宣称完整目标组合调仓成功。计划历史报告记录AAPL滑点成本-17.89179769536 USD（相对原参考价359.54）、累计执行费用0、跟踪误差0.06293381536975228315676167920；这些是该计划报告时点的执行指标，不是最新NAV或费用全量归属结论。

当日首次成交前官方现金为100000.05 USD（05:00:08.960547日报及14:37:39.460028独立观测）。现金桥接：

`100000.05 − 4388.71675491520 + 12.16 − 0.01 − 0.01 = 95623.47324508480 USD`

按官方美分展示为 **95623.47 USD**。13:45:44官方 long_market_value=4316.16、short_market_value=-12.36、equity=99927.27，满足同一账户快照 `cash + long + short = equity`。官方 AAPL=12.256240064、F=-1 与原归属账本一致。

该时点原实例现金合计95623.44324508480 USD：V69=95491.28324508480，LONG-SHORT=32.16，V179/V182各50。与官方展示现金的差额0.02675491520来自原有0.05基线、当日费用-0.02及展示精度；不将差额分配为任一策略利润，不用历史退出的ALP-E03 TEST净额替代当日现金基线。REG/CAT原receipt当时仍posted=0，未强制写入策略账本。

这些数值属于明确时点，不是持续不变的当前余额。P16-01后来记录独立LONG-SHORT于12月1日自然回补F1、再买F2，14:42:09账户现金变为95586.94、F=2，V69的AAPL数量不变。本轮15:02官方GET再次确认cash=95586.94、equity=99910.76、long_market_value=4323.82、short_market_value=0，账户等式残差0；独立positions GET仍为AAPL12.256240064/F2，但其估值时点不同，不把positions市值与account快照混算。原四袖套现金合计95586.91324508480（V69仍95491.28324508480，LONG-SHORT=-4.37，V179/V182各50），原有费用/精度差额仍为0.02675491520，买入预留均零。随后独立策略的Decimal checkpoint序列化故障及自动回滚由P16-01处理，不改变三策略成交归属。

## 恢复与版本边界

P16-01定位原Alpaca退出78的实际原因：官方FILL side=`sell_short`投影为内部Side时ValueError。修复保留原活动与订单身份，将卖空成交映射为内部SELL，未丢弃成交或重发订单。

- 12月1日10:37:46.378600 UTC：原账本RECOVERED/reconciled=true；原F空头及V69 AAPL12.256240064保留。
- 11:01:53 SIGKILL后，原systemd自动重启；11:02:38.606059账户恢复，11:10:44.837210行情/交易流CONNECTED、healthy=true。
- 整机重启后12:01:13 UTC：原三策略包、资本、AAPL归属及原订单ID保留，无新增订单记录，Alpaca账户已恢复且行情/交易流CONNECTED。该时点休市，不用休市报价证明开市就绪。
- 融资模块兼容更新期间曾因revision标签不满足完整源码提交号契约启动拒绝并回滚；修正后14:17:17原两个零经济量结构边界均done=1、pending=0，原现金与AAPL数量不变。14:24:06心跳healthy=true，14:31:49开市证据clock_open/fresh_quotes=true、missing_symbols=[]。

以上复用已经发生的原owner恢复及维护证据，不重复部署或重启。后续版本和故障段按P16-01时间线分别观察，不拼接成无中断长期健康。

## 输入、冻结模型与原始基线

11月29日的原始只读快照保留其原观察时间，不能当作12月当前状态：[运行账本](runtime-journals.json)、[官方账户](official-paper.json)、[绩效](performance.json)、[输入准备](input-readiness.json)。

- 八原证券AAPL、SNDK、BA、C、JPM、GE、TQQQ、QQQ各252完整session，覆盖2025-11-26至2026-11-27；原始/复权历史完整、无重复或缺日。使用原yahoo_ratio公式，不声称与Yahoo历史完全相同。
- 信号截止2026-11-27 18:00 UTC（提前收市），执行开市11月30日14:30 UTC；不使用未完成日线。17次官方只读请求在独立临时cache完成，未运行策略、训练或写生产经济账本。
- 原基准为`^SP500TR`，不是SPY、QQQ或价格指数；原快照截至11月27日、末值16393.859375，采集于11月28日11:07:41 UTC。
- 原净资本V69=99880、V179/V182各50，独立LONG-SHORT=20 USD。V69的80入/100出是资本流，不是交易损益；不直接相加不可变allocation基数替代capital_balances。
- V179/V182 manifest声明TQQQ经济倍数3；风险经济敞口须使用`abs(归属数量×官方价格)×3`。50 USD袖套不为验收扩大，尚无非零自然TQQQ路径实证。

### Ridge月份与发布可用性

11月29日输入证据中的冻结工件为`644397bc065149d508f8a2d56d6b2f6870ec553e1b4acebd1e12cb237e81e042`，provenance生成于2026-11-23 22:00 UTC、覆盖至11月23日。11月27日信号选择2026-11模型：训练起点2024-10-22、截止2026-10-26、504训练日/3845样本，五session标签成熟及生效日均为11月2日；不把生成时间解释为11月初已部署。

月份按**信号日**选择，不按执行日机械切换：首个新月执行若使用上月完整信号，可以合法使用上月模型；真实12月信号必须有已成熟且已发布的12月冻结工件。原运行要求`strict_model_month=true`、`allow_offline_fit=false`；`select_causal_month_model`在严格覆盖下对缺失月份抛出ModelArtifactStaleError，不允许静默沿用11月或执行节点临时训练。12月首个完整交易日收盘是本月训练标签成熟边界，不能把12月1日盘中尚未收盘的日线当成工件已可用的证明。

[2026-12-01 15:02:35 UTC安装包回执](model-publication-20261201.json)实际核实V179包`a61f6938cdb1225302e072424e23ce271b0d54aa7ba70a32442f4d046da86a6d`及V182包`125dcb6414ad6b2e5e9d3e6eb0dfb3af17b3e1655b01b6ba0a9f464e6371d2c1`：两者工件身份仍为上述644397bc…，最后拟合月份均为**2026-11**，`models['2026-12']`均不存在。现役包中12月模型状态为**NOT_PRESENT_IN_INSTALLED_PACKAGE**，实际12月发布时间为**null（尚无已发布工件）**；源文件mtime为11月28日12:26:00 UTC，仅证明文件时点，不将其当作12月发布记录。当前两实例尚无自然决策，不能声称已实际选择或推断过11月/12月模型。

本次观察早于12月1日完整收市21:00 UTC，不能提前使用本日未成熟标签生成12月模型。下次自然周首日12月7日若使用12月4日信号，必须提供真实成熟且已发布的12月工件；现役包届时若未更新，应严格拒绝而非沿用11月。TODO：沿既有模型发布流程在标签成熟后记录真实生成/发布时间、模型输入截止及原包兼容准入，纳入P16-01后续运行验收；本PR不训练或部署新包。

## 后续自然事件与金融观测

本专项功能冻结；以下事项移交P16-01及常规运行维护，不在P11-02重复实现，也不作为本PR工程合并前置条件：

- V179/V182的12月冻结Ridge工件生产、因果时序验证、发布及兼容部署。模型训练在研究端完成，不占用Azure执行节点资源；缺少合法信号月份工件时严格拒绝对应决策，不静默使用旧模型。
- 下一次合法自然调仓及官方成交观测。
- V69报价过期及未完成调仓的后续观察，保留GE/STALE_QUOTE与ABANDONED_REBALANCE事实。
- 共享账户资金、费用归属及长期策略绩效核算。

验收结论独立保留：工程状态仅在最新HEAD的可信FactorLab trusted merge gate通过后标记`ENGINEERING_ACCEPTED / READY_TO_MERGE`；V69为`OFFICIAL_FILL_ACCEPTED`且同时保留`ABANDONED_REBALANCE`，V179/V182为`PENDING_NATURAL_EVENT`，金融有效性为`FINANCIAL_EVIDENCE_INSUFFICIENT`。

后续原owner事件由P16-01和长期绩效观测继续记录：V179/V182原自然event/session/cutoff、模型月与工件、原计划及订单；先卖后买、碎股/最小订单、现金竞争、预留与释放、共享持仓、风险约束、TQQQ三倍敞口，以及实际成交、费用、成本、权重偏差和同期基准收益。真实无信号、合法零目标及风险拒绝仅按原决策回执分类。

V69已取得自然决策、官方AAPL成交、归属、当日账户对账和成交后恢复实证；其策略级完整成本与相对基准绩效仍需连续经济观测。TODO：沿原官方活动与费用合同补全跨策略日终舍入归属，不将零执行费用字段解释为全部经济成本为零。自然事件尚未发生的项目保留PENDING_NATURAL_EVENT，不构造信号、改参数、扩大资金或强制下单，不以其无限阻塞本PR工程收尾。

## 可重复入口与回归

`tools/p11_02_natural_evidence.py --state-root <现役根>`：SQLite mode=ro、每库单独读事务；复用PortfolioStore核算而不调用迁移初始化，先解码typed-map再脱敏，保留原模型及订单身份。health与各库不是跨库原子快照。

`tools/p11_02_input_evidence.py --credential-file <私有凭据> --cutoff 2026-11-27 --execution-session 2026-11-30 --releases <包目录> --packages <V179包ID> <V182包ID>`：复用MarketDataService、日历、公司行为和纯AST工件解析，仅临时cache写入，不运行策略或训练。

合并主线后必要回归：只读取证4 passed（1.40秒）；既有V179/V182跨月空执行行、真实缺月严格拒绝、标签成熟及重启边界5 passed（13.34秒）。未修改策略参数、资金配置或部署；自然事件及长期金融有效性与工程回归分开评价。
