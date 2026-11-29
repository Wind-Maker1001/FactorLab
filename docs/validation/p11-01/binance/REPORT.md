# P11-01 — Binance V2 研究型多策略持续模拟交易

## 当前部署基线

仓库基线：`40143a984522006a1c0f75c04692978477f9ee8d`。PR #279 合并提交：`68b4c4d73d6e9bcd68bf90908545b52277bb2ee8`。

2026-11-29 10:57–10:59 UTC 现场只读采集确认：Binance Execute 使用 `/opt/factorlab/releases/p10-12-reset-margin/venv/bin/python`，systemd 最终生效状态根是 `/var/lib/factorlab-demo/execute-state-reset-20261128`。`execute-state-r01-return` 属于 Reset 前旧周期，不能使用其中的 STOPPED 状态、资本或请求计数判定当前运行情况。服务 active/running、enabled，当前进程 NRestarts=0；该数字不是状态根累计重启次数。

当前周期健康 RUNNING、account_recovered=true、UNKNOWN=0；官方账户投影钱包和可用余额均为 4999.99065091 USDT，零持仓、零挂单。新周期累计4次POST、提交名义额23.809740 USDT，均为 P10-12 既有工程往返，不是本任务自然研究交易。当前进程请求计数 POST=0、DELETE=0，不能与跨进程累计预算混为一谈。

现有两个实例仍为 P10-12 bounded 包，注册策略资本各10 USDT，公共资本预算20 USDT，费用预留率0.001，资本模式 SHARED_SAME_DIRECTION。实例标的分别 DOGEUSDT、XRPUSDT，公共标的暴露上限各7 USDT；两实例 claim 均为零。研究包尚未切换。

Campaign 当前有效至 2026-11-29 11:17:58 UTC，显示 NVDAUSDT、最大名义额7 USDT、数量0.04、最多一个挂单、窗口4次POST。必须结合 V2 实例能力实际使用的账户授权判断，不将 legacy Campaign 的标的显示直接视为实例可交易标的。

服务现场 MemoryCurrent=71,999,488 字节、MemoryPeak=100,999,168 字节、MemorySwapCurrent=37,990,400 字节。当前部署资源数字不构成候选研究包资源验收。

## 研究网格生命周期接线

现有 `AdaptiveGridV2` 已有普通买入/反向卖出及检查点恢复，但缺少突破/资金费终止后的 F11 退出和 F08 下一代轮换。本次正在沿原引擎补齐这些路径，而非把原 bounded 包的计数交易解释为研究信号。F11 的规则对齐、名义额分块和碎仓规划从原 Demo bridge 提取为共享函数；候选通过显式 lifecycle 配置启用，原包默认语义不变。V2 候选在原实例状态内保存代次及退出计数，只在已对账、无活动订单、无持仓和无占用的下一根自然小时线轮换，生成独立原生订单身份。回归与部署验证尚在进行。

官方公共接口于 2026-11-29 11:00 UTC 左右确认 DOGEUSDT/XRPUSDT 为 TRADING/PERPETUAL、最低名义额5 USDT，数量步长分别1和0.1；NVDAUSDT 为 TRADING/TRADIFI_PERPETUAL、数量步长0.01、最低名义额5 USDT。不同标的可分别满足既有7 USDT暴露约束；共享 NVDA 两笔各至少5 USDT的同时持仓不能绕开单标的上限。非 NVDA 上沿用研究参数属于工程研究，不延伸既有 NVDA 金融结论。

2026-11-29 本地定向回归：生命周期、研究包隔离执行和原自适应网格共14项通过（39.22秒）。覆盖持仓突破后的 reduce-only 退出、部分成交、平仓后下一小时线轮换、跨代旧确认重放及非生命周期检查点拒绝。研究包使用官方采集规则验证 DOGEUSDT/XRPUSDT 的5–7 USDT原生订单，并通过原隔离加载器；这是测试输入下的工程证据，不是官方自然成交。此前原 owner、实例 host、连续 Campaign 和 legacy bridge 的组合回归中79项通过；当时两个失败分别已由上述回归修复验证。

包替换及原实例 host 回归20项通过（36.43秒）；F11 原订单撤单确认先于重报价的生命周期回归7项通过（0.94秒）。替换工具复用原 Demo admission，新增 expected-active 映射，错误旧包身份拒绝；替换请求不创建公共资本账本、不授资、不直接提交官方订单。

## 持续研究观测接线

正在验证的观测路径从原公共资本风险投影读取 NAV、分配资本、利用率、已实现/未实现损益、实际手续费及资金费；研究包首次观测保存财务基线，以便扣除同一实例此前的工程往返结果。资金流收益链复用原 CapitalPerformance 与资本事件中的转资前估值，持久化峰值和观测回撤。订单成交率分母为当前研究包对应的原账户订单记录；持仓时长按原累计成交确认的增量和数量加权 FIFO 计算，未成交不补零。账户观测保留官方权益、可用余额、未归属公共现金及 Reset 钱包/未实现损益对账残差；账户回撤、日内/滚动损失直接消费原 PortfolioRisk 的外部资金流调整口径及持久化高水位；缺失指标保留 UNKNOWN，不用原始权益另算替代值。现金对照为不交易的 USDT 反事实基准，不是新增资金实例。观测每分钟最多写一次原元数据事件日志，并进入已有健康输出；不新增经济分录或账户 owner。本地观测及执行组合回归27项通过（29.01秒）；冷切换、公共资本、唯一 owner、连续 Campaign 及 legacy bridge 组合回归73项通过（18.44秒）。待现场验证。冷启动遇到已持久化的包替换请求时，由原 DeploymentController 先完成排空与切换，不先绑定待淘汰旧包到新运行时；不使用任意 runtime admission 绕过原身份校验。

部署前冻结源码组合回归91项通过（37.08秒）；随后将账户损失度量改为直接复用 PortfolioRisk，相关观测、包及 host 回归13项通过（9.99秒）。P8-R11 与 P8-S02-F01 的冻结结论保持不变：历史网格及趋势候选均未证明真实成本后的稳健正样本外收益，现金为不交易研究对照；DOGEUSDT/XRPUSDT 的本次运行不继承 NVDAUSDT 的金融资格。当前基线仓库未找到 P9-UCR-02/P9-UCR-06 对应文档，不能将未核实材料计作已审阅证据。

## 首次现场切换

2026-11-29 11:57:37 UTC 停止旧 PID 1556517，11:57:38 UTC 启动候选 d6671e5、PID 1849112。原 DeploymentController 完成两个研究包激活，旧包保留 previous；替换工具没有授资或提交订单。11:58:09 UTC 进程以 78/CONFIG 退出：首次实际采集 `/fapi/v1/fundingRate` 被传输层 READ_PATHS 拒绝，触发 POLL_OR_CONSUMER_FAILED/SAFETY_BLOCKED。该路径是资金费策略所需官方只读历史接口，候选补入原只读白名单，不改变写接口、环境或账户限制。服务当前 failed；尚未形成持续研究运行。退出前零持仓、零挂单，POST=0、DELETE=0。该进程内存峰值115716096字节、Swap=0。

只读接口修复后定向回归30项通过（2.47秒），源码提交1f84663。12:00:17 UTC 启动 PID1849956，12:00:26 UTC 因运行时身份变更拒绝启动。随后在原 owner 锁内核对两版全部 Python 源文件，唯一差异为官方 fundingRate 只读接口；核对包绑定及原待处理输入后，使用原 admit_runtime_upgrade 为两个已激活研究包记录 EXACT_OFFICIAL_FUNDING_HISTORY_READ 准入，不改原绑定、不授资。12:04:44 UTC 启动 PID1851019；初始快照为 STARTING、两个实例READY、NRestarts=0，MemoryCurrent100605952字节、MemoryPeak115712000字节、Swap=0。

12:04:44 UTC 启动段在首次自然 bar 构造 F11 上下文时触发 DOGEUSDT collection 缺失；退出报价读取没有像原提交路径一样先调用 market_sources.require。该段发生3次自动重启，12:06:53 UTC 主动停止完成，inactive/dead。修复复用原标的注册入口，不另建采集器；新增首次 bar 报价注册测试，与原网格、生命周期及 host 组合24项通过（36.07秒）。

e2438ea 经原精确准入后于12:09:59 UTC启动PID1852423；账户恢复为true、服务及两实例RUNNING、UNKNOWN=0。启动时行情 collection 暂时不可用，12:10:46.465919 UTC恢复；历史 last_exception 保留 MARKET_COLLECTION_UNAVAILABLE。采样内存92192768字节、峰值113315840字节、swap21413888字节；NRestarts=3为此前失败段累计值。官方钱包4999.99065091 USDT，零持仓/挂单，本进程POST=0、DELETE=0。原检查点确认资金费实例 WAITING_FUNDING_HISTORY；波动率实例对12:00自然闭合小时线触发BREAKOUT，撤回未提交提案，WAITING_NEXT_BAR_ROTATION。未制造订单。

12:17:12 UTC停止PID1852423，12:17:15 UTC启动观测状态版PID1855139；12:17:28.122952 UTC完成恢复，无恢复失败、last_exception=null。新增状态确认账户已对账，但两个实例资金费投影不完整，风险缺失funding/rolling_loss。原因是报告使用read_facts默认不更新资金费覆盖，却刷新了账户观测时点，导致覆盖区间落后；原决策上下文使用同步资金费的margin_facts，不存在该时点错配。报告改为read_facts(sync_funding=True)，不完整尝试也每分钟最多一次；rolling_loss仍需真实历史窗口，不补零。

同一时点资金费观测修复11项通过（7.12秒），提交799fa48；12:20:41 UTC停止旧PID1855139，12:20:44 UTC启动PID1856503。主机采样MemAvailable524607488字节、swap已用447496192字节、磁盘可用11940790272字节；单元enabled。未修改主机参数。

systemd异常段精确边界：12:04:44启动→12:05:10退出；自动重启12:05:25→12:05:39退出、12:05:54→12:06:11退出、12:06:26→12:06:43退出；12:06:53主动停止。

799fa48现场观测于12:20:55.057009 UTC形成，12:20:57.044429 UTC完成启动恢复：RUNNING、account_recovered=true、两实例RUNNING、UNKNOWN=0、last_exception=null。两个实例经济投影均完整，原公共元数据日志成功保存研究基线。官方钱包/权益4999.99065091 USDT、未归属现金4980 USDT、公共资本20 USDT；钱包和未实现损益对账残差均0。DOGE资金费实例NAV9.99097220、XRP波动率实例NAV9.99967871；两者利用率0、研究包提交/成交数0。基线保留旧工程累计费用0.00478780/0.00473129及已实现损益-0.00902780/-0.00032129，不作为研究包表现。实际资金费均0；未成交时成交率及持仓时长为null。账户观测回撤及日内损失0，rolling_loss因真实历史窗口不足保留null。现金对照return_index=1。

本进程systemd active/running、NRestarts=0、MemoryCurrent71860224字节（68.5MiB）、MemoryPeak85778432字节（81.8MiB）、swap18038784字节（17.2MiB）。这是启动运行段采样，不是长期容量或收益结论。部署源码799fa48、原固定依赖解释器及Reset根保留；单元enabled，未修改其他市场服务。脱敏现场输出见deployment-evidence.json。

后续核实原 controller.sqlite3 已保存4条研究观测。资金费结算表为空并非官方缺少历史：官方接口返回500条有效递增记录；在主机上以原 FuturesClient 复现，_read_funding 将校准时钟浮点 upper_ms 直接传入要求整数毫秒的 timestamp，触发 INVALID_TIMESTAMP 后被采集暂停路径捕获。修复为整数毫秒转换，使用浮点校准读数的采集回归15项通过（1.61秒）。源码4280116ae7fabfa4db28d515a5c19afddfe4cb1e经原锁、排空检查及EXACT_FUNDING_CLOCK_INTEGER_MILLISECONDS准入，12:32:20 UTC停止旧段，12:32:22 UTC启动PID1859921，12:32:34.234118 UTC恢复；使用p11-01-binance-funding-clock/source/src，固定解释器、Reset根和两个活动包不变。

12:33:21 UTC现场健康RUNNING、两实例RUNNING、account_recovered=true、UNKNOWN=0、last_exception=null、POST=0、DELETE=0，官方零持仓/挂单。原控制器结算观测已入库DOGEUSDT 500条，覆盖2026-06-14 16:00至2026-11-29 08:00 UTC，采集阻断解除。财务研究基线跨重启保留在12:20:55，最新观测12:33:19、经济投影完整、两类残差0；策略检查点仍是上一自然小时线状态，等待下一根闭合小时线消费新入库历史，不重放旧bar。该恢复边界已同步共享主机稳定性验收，先前各切换段不拼为连续72小时；暂无进一步主机维护计划。最终修复段脱敏输出见funding-clock-evidence.json；deployment-evidence.json保留此前799fa48段。

TODO: P11-04前置只读核查发现持久health.service仍使用80d22fa旧release，存在失败及与执行器恢复投影不一致，另有backup.service失败待核；由P11-04继续核清。这里的执行器健康证据来自Reset根cloud-health.json及原控制器，不代表持久监控或72小时验收通过。

TODO: 自然行情异步到来后继续采集官方研究订单/成交及实际费用/资金费；等待下一根自然小时线，不强制发单。P9-UCR-02/P9-UCR-06材料仍待补齐。

## Extended CI与轮换Bar修复

Extended历史准入断言改为真实历史端点：QUOTE_PAIR使用dcff4f477262d268dff0924c9634a2ae491d76aa→d5af12ff1f1bc4be80e7840d9739067698b01e72；FUNDING_PAIRS使用d3a0ff066719fddec3d402a60d4cb9c154d06142→dcff4f477262d268dff0924c9634a2ae491d76aa。不修改旧准入哈希、经济语义或拒绝条件；P11原始及review-fix迁移另增加真实历史端点绑定验证。

Codex P2已在原F08生命周期复现：平稳100历史后轮换至150，新代sequence=0漏计当前已完成close。修复仅在波动率轮换分支将当前闭合close放入新代预热尾部，复用原有截断；资金费参数不变。回归覆盖极端波动阻止BUY、正常波动合法订单、三代连续轮换、检查点恢复及旧确认不重复消费close。

现场初查PID1859921、账户恢复、UNKNOWN0、零持仓；XRP已有自然BUY挂单di83008dba175458491ec25016f87af8（filled0），因此现役部署受该策略计算缺陷影响。13:00之后研究财务投影不完整，不能把停留在13:00的完整报告当作最新风险。原资本账本与初始化授权收据核实：共享资本20 USDT、实例各10 USDT、DOGE/XRP标的限额各7 USDT，订单限额7 USDT、每分钟20单、报价最大年龄5秒；收据中的原控制器account_budget为27 USDT，不替代公共资本20 USDT预算。两实例账本持仓均0。TODO: 以新StrategyPackage合法替换现役包并记录最终边界；不得以runtime兼容准入放行此经济变化。修复提交c5a54b279b7f3cc73391c36287404327797ed5cd已推送并回复Codex原线程、请求复审。主机上保持原strategy.py与全部参数重建的资金费包472fa7508a957e10bc3dd98e065a4c5904732af6d0a8a96f38eeec4fb3c3dfb0、波动率包9f2b272ef0cf96a2da7aafddf95a857b7bfbfabf6830c0e27c22b4011c679c2d均通过原隔离加载器，migration仍为wait_flat，未授资或发单；完整定向组合回归222项通过（1219.06秒）。14:01:35 UTC请求停止，14:01:42停止完成并启动修复进程PID1891407；原替换请求5/6已使两新包成为active，旧包保留previous，未执行经济runtime兼容准入。原XRP自然BUY于14:01:57.888 UTC由原控制器撤单，累计成交0；修复进程POST=0、DELETE=1。启动行情短暂不可用发生于14:02:15.628560，14:02:25.686825恢复，健康RUNNING、account_recovered=true、两实例RUNNING、UNKNOWN0、官方零持仓/挂单。该恢复时间已交付P11-04作为新连续运行边界。14:02:00.461560经济投影完整，钱包4999.99065091 USDT，钱包及未实现损益残差0；rolling_loss继续因历史窗口不足保留null。新包实例研究基线从该观测建立，账户研究基线仍保留12:20:55，旧包自然挂单记录不计作新包提交。历史last_exception保留MARKET_COLLECTION_UNAVAILABLE，当前reason=null。完整可信CI及Codex复审尚待终态。

## 当前结论

ENGINEERING_ACCEPTED：研究包、F11/F08生命周期、原owner/资本/风险接线与定向回归通过；现场暴露的只读接口、报价注册及资金费覆盖时点缺口已修复。

DEPLOYMENT_ACCEPTED：两个研究包由原部署控制器替换到原实例，保留原资本及账户owner；修复源码通过精确运行时准入，官方账户恢复、经济投影和残差核实完成。

CONTINUOUS_RUNTIME_ACTIVE：最新进程及两个实例RUNNING，单元enabled，沿用原持续授权和自动Campaign机制。该状态表示部署正在运行，不表示已取得长期稳定性证据。

NATURAL_EXECUTION_ACCEPTED 尚未满足：13:00自然小时线后XRP研究实例已出现官方BUY挂单，现场初查累计成交为0；自然提交已发生，成交与退出证据仍待后续事件。不以旧工程往返、未提交提案或未成交挂单替代完整执行证据。

FINANCIAL_EVIDENCE_INSUFFICIENT：本次尚无研究成交收益证据，也不改变历史非正期望研究结论；不晋升Champion。
