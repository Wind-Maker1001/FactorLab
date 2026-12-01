# P16-01 云端恢复与长期运行

## 当前调查

2026-12-01 10:17 UTC 通过已有 SSH 管理入口登录现有 Azure 主机，确认两个执行服务当前均已退出：

| 服务 | 当前状态 | 退出码 | 最后拒绝时间 UTC | 已有错误记录 |
| --- | --- | --- | --- | --- |
| Binance Execute | failed | 78/CONFIG | 2026-11-29 17:36:09 | STATE_OR_CONFIGURATION_ERROR |
| Alpaca Paper | failed | 78/CONFIG | 2026-11-30 14:41:02 | ValueError |

上述分类还不是根因；后续需定位具体异常及触发状态。两个服务均设置 RestartPreventExitStatus=78，因此该退出不会由 systemd 自动恢复。

Binance 实际启动解释器来自 `p10-12-reset-margin`，PYTHONPATH 指向 `p11-01-binance-c5a54b2-rotation/source/src`，实际状态根为 `/var/lib/factorlab-demo/execute-state-reset-20261128`。Alpaca 当前发布为 `97d029a419105203141c6b3a385ff03f28ae52ff`，状态根为 `/var/lib/factorlab-alpaca-paper/r01-return`，使用其中 `p11-01/instances.json`。不得把父目录的旧账本或恢复隔离标记当作当前运行根处理。

主机启动已持续 8 天 18 小时；内核为 Ubuntu 24.04 Azure x86_64。初始内存观测：总量 887 MiB、已用 376 MiB、available 510 MiB；Swap 总量 2047 MiB、已用 322 MiB。系统盘 61 GiB，已用 53 GiB、剩余 8.4 GiB。此快照是在两个交易服务已退出时取得，不代表双市场运行资源占用。

## Alpaca 根因与修复

使用原发布、原状态根、原实例配置及 systemd LoadCredential，通过互斥的限时诊断 owner 复现：`AlpacaPortfolioAdapter._project_order` 对官方成交活动的 `sell_short` 执行 `Side('SELL_SHORT')`，抛出 ValueError，沿账户恢复链路传播到顶层并退出 78。该故障并非无成交；具体成交归属和账户结果仍需完成恢复后核算。

[官方 Account Activities API](https://docs.alpaca.markets/reference/getaccountactivities-2) 的 FILL side 枚举为 `buy`、`sell`、`sell_short`，明确 sell_short 表示卖空成交。修复在成交事件投影边界将 sell_short 解释为内部 SELL；原始活动、订单 ID、证券校验及累计成交核算均保留。错误方向仍拒绝，不通过忽略成交或重新提交修复。

已实现对应修改及 sell/sell_short 原订单恢复回归；Alpaca portfolio 定向回归 9 passed（1.20 秒）。基于原发布仅回补该修改的候选发布 `cdb0b2bbe6926ab01fbb7cb586f70b7a3a6d82b1` 已安装，轻量依赖检查通过；普通运行时迁移因 sources 改变拒绝准入，current 未切换。

现有精确迁移工具新增仅限该 portfolio 源码对的恢复模式：策略计算导入闭包必须完全不变，包、依赖、解释器及其他源码仍受正常兼容门约束；原实例总体、cash-only 授权、冻结事件排空及所有实例先验证后准入规则保留。相关准入回归 63 passed（2.36 秒）。云端已使用原状态根及 owner 锁完成四个原实例（V69_CAUSAL、P10-12-V179、P10-12-V182、P11-01-LONG-SHORT）的实际双解释器验证，全部通过后写入四份准入记录；源代码对、计算闭包、依赖和解释器检查均通过。2026-12-01 10:37:06 UTC 已原子切换 current 至该候选，同步原 ExecStart 的 revision 并启动原 Alpaca Paper 服务，PID 2297091，启动返回 active/running。原发布保留用于代码回滚。原 runtime.sqlite3 于 10:37:46.378600 UTC 写入 RECOVERED/reconciled=true；原 portfolio 账本已将 F 卖空单恢复为 FILLED，数量 1、成交名义金额 12.16 USD，归属原 P11-01-LONG-SHORT，持仓为 -1。原 V69 AAPL 成交持仓 12.256240064 亦保留。随后新发布已写入官方账户报告：equity 99931.48 USD、cash 95623.47 USD；官方 AAPL 12.256240064、F -1，与两实例持仓一致。V69 状态 WAITING_NEXT_WEEK，其余三个实例 WAITING_SESSION，blocked_instances 为空，执行总体 RUNNING。10:39:03 首轮完整恢复尚未完成时 trade_stream=STARTING；后续用于故障测试的 10:50:17 基线已确认行情和交易流均 CONNECTED，account_recovered=true、healthy=true，无实例阻塞。融资历史中有两段 HISTORICAL_EXECUTION_OR_CAPITAL_BOUNDARY_REQUIRED 及两项未分类活动，未将它们当作零费用。

## 恢复与验证

Binance 原入口诊断运行 180 秒后由 systemd RuntimeMaxSec 正常发送终止信号，主进程退出 0；systemd 结果 timeout 是本次主动限时，不是重现历史退出。既有持续授权自动创建 Campaign，到期时间为 2026-12-01T13:21:42.475591Z，保留全局已用订单数和名义本金。原 V2 调度恢复并产生一笔真实 POST，全局已用订单从 6 增为 7、名义本金从 35.533310 增为 41.510750；不是人工注入信号。期间 RUNNING 与 RECONCILE_REQUIRED 暂停交替，不能据此认定持续健康。该进程 cgroup 峰值 117.7M、swap 峰值 4.1M，CPU 消耗 24.254 秒。随后已启动原持久 systemd Binance Execute 服务。

Binance funding 实例只读重放已定位另一项真实故障：原 DOGE 买单的 FILLED 104 确认，先由 binance-rest-recovery 提交并更新 checkpoint，随后由 binance-rest 使用不同 event_id 再次投递。两事件的原订单 ID、交易所 ID、状态、成交数量、价格、时间、费用及累计名义金额完全一致；Grid 已移除终态买单并生成反向卖单，因此第二次投递被误判为 GridConfirmationConflict，卡住原事件游标。修复需要基于已提交原决策证明终态等价并幂等确认，不能清空 checkpoint 或无条件忽略未知确认。已实现基于原已提交决策的终态确认索引：按决策 rowid 增量投影到 SQLite，重启从原决策核对凭证，不将全部历史保留在内存。完全等价重放通过原决策提交/执行确认链路记录空订单接收，保留 checkpoint；经济字段变化仍拒绝。终态重放及共享策略恢复回归 67 passed（67.91 秒）。首次定向测试发现索引初始化早于原资本账本存在性拒绝，已将初始化移至原 owner 成功打开后，保留缺失账本时的 fail-fast 行为。该修改未部署。准备云端精确迁移时还发现原 Binance 冻结事件枚举使用固定 journal/controller.sqlite3，而实际 controller 位于原账户 journal_id 子目录；已改为复用既有 journal_id(account_id)，相应回归使用真实目录布局。该检查修复尚在回归，后续准入不能利用旧路径遗漏跳过冻结事件。该复现尚不能证明它就是历史 Binance 78 的顶层退出原因。历史 Binance 78 的具体异常仍需定位。官方账户完整对账、Alpaca 策略恢复、故障注入及双市场运行资源测量尚未完成。首次诊断命令中 transient unit 的 `%d` 环境路径未展开，导致凭据路径拒绝；改为读取 systemd 提供的 CREDENTIALS_DIRECTORY 后，Alpaca 成功复现上述业务异常。该诊断配置问题不作为历史故障根因。

2026-12-01 11:01:53 UTC 对原 Alpaca 主进程发送 SIGKILL。systemd 于 11:02:08 自动启动新进程 PID 2308137，NRestarts 从 0 增为 1；11:02:38.606059 账户恢复完成。既有 systemd 一次性采集于 11:04:09 取得的心跳为 11:03:50：account_recovered=true、执行 RUNNING、blocked_instances=[]，原四实例回到 WAITING_SESSION/WAITING_NEXT_WEEK，行情 CONNECTED。该时点交易流仍 STARTING，因此 healthy=false，进程自动恢复已得到证明，交易流恢复及无重复提交尚需后续事件证据。

后续 11:10:44.837210 UTC 心跳确认 Alpaca trade_stream=CONNECTED、healthy=true、account_recovered=true、error=null，进程仍为自动重启后的 PID 2308137，NRestarts=1。

Binance 精确恢复迁移新增冻结事件只读预验证：所有实例先完成源码/计算闭包兼容与原决策等价证明，再以原提交/确认 API 写入不改变 checkpoint 的空订单接收，之后重新执行冻结事件排空检查和准入。不存在原凭证、经济字段变化、非终态或未处理行情事件均拒绝；定向恢复迁移与终态重放回归 12 passed（0.90 秒）。原安装源码已通过只读 SSH 取得，最小候选安装于 p16-01-binance-terminal；两个原包的实际双源码探测均通过，原 runtime ee0436e7… → 候选 a6c67ebd…，策略包、依赖与解释器不变。首次锁内迁移被 stable fully acknowledged instance 门拒绝，未写入准入、未切换源码，异常路径已重新启动原 owner。进一步只读检查显示 funding 实例存在第 7 号自动 ROLLBACK，原因 WAIT_OLD_POSITIONS；无未确认决策和 activation callback。原始事件已确认是 STRATEGY_FAILED:StrategyWorkerError，自动回滚 watermark 对应原已提交终态。恢复工具只允许在原包仍为 active/stable、目标仍为原 previous、无人工 selection、原触发记录完全匹配且冻结事件能证明相同终态时，使用现有 transition API 将该自动回滚记为 FAILED/P16_01_EQUIVALENT_TERMINAL_RECOVERY，再记录等价确认；其他切换仍拒绝。新增定向回归 21 passed（1.04 秒）。第二次迁移因工具错误嵌套 DeploymentStore.atomic 被 SQLite 拒绝，事务回滚且原 owner 已恢复，源码仍未切换；已去除外层嵌套，复用各现有 API 自身事务，并补充真实 SQLite 事务回归。

冻结事件路径修复的完整迁移回归首轮为 68 passed、5 failed；五项真实双解释器探测均被 runtime_migration 全模块审计身份门拒绝，原因是修复后源码尚未登记精确身份。已将该路径修复的规范 AST 身份加入既有审计列表，未放宽源码匹配或计算闭包检查，重跑相关回归中。

2026-12-01 11:22:03 UTC 已完成 Binance 原 owner 精确迁移和源码路径原子切换，原 systemd 服务启动为 PID 2317765。两原策略包全部验证后准入：funding 实例记录 1 个经原已提交决策证明的等价终态接收，XRP 实例 0 个；随后冻结事件排空检查通过。原包 ID、资本、持仓、checkpoint 和订单 ID 不变，原源码路径及 systemd 配置副本保留用于回滚。包含真实 SQLite 提交/确认事务、自动回滚限制与终态重放的回归 23 passed（1.19 秒）。11:22:53 取得启动后证据：funding 实例 RUNNING，原事件 watermark 已推进至先前卡住的 order:ed9b250d…；XRP 实例 READY；pending switch 和 outstanding receipt 均为空，第 7 号自动回滚保留为带恢复原因的 FAILED 记录。11:22:45.740336 官方账户对账完成、11:22:47.130 行情水位有效，account_recovered=true、unknown_count=0、last_exception=null。官方 DOGE 104 与原 funding claim 一致，原 XRP BUY 6.3 订单 di01356a…/3554389922 仍 NEW、成交 0；全局累计 POST 7、名义金额 41.510750 未增加。wallet 4999.98753456、equity 5000.20801560、position initial margin 0.30856806、open-order initial margin 0.29887201。Alpaca 原 AAPL 12.256240064 和 F -1 的 claim 继续保留。研究观察摘要仍有旧时间戳及 rolling_loss 缺失，不将其当成当前完整风险观测。

## 后续故障验证

兼容与迁移完整回归修正旧测试对新增精确计算闭包的预期后为 43 passed（594.19 秒）；Campaign 到期/缺失窗口、全局消费保留及原订单 ID 网络恢复的已有回归 90 passed（11.39 秒）。

开机恢复前置检查发现原公共 observer 服务 disabled；已启用原 factorlab-demo-tradfi-observer.service 开机启动，不另建 observer。两个交易服务原本均 enabled。

11:25:34 UTC 为 Binance 服务设置临时 IPAddressDeny=any，并先安排 90 秒后的原属性恢复及中途一次性证据采集。但取得的 MainPID=0 表明进程已提前退出；journal 明确退出时间为 11:25:02.323 UTC，比网络注入早约 32 秒，退出 78/STATE_OR_CONFIGURATION_ERROR。最后账户对账为 11:24:50，恢复原因 RATE_LIMIT、累计 POST 仍 7、unknown=0。该注入未覆盖运行中的 owner，不能作为网络恢复通过证据。原锁限时诊断已复现顶层 ValueError：matching reconciled official account required。具体调用链为 GridSupervisorRuntime.before_poll → owner.poll → 原 direct-order plan 的 executor.run_once；owner 推进早于 consumer.before_poll 的账户恢复。RATE_LIMIT 断开后 adapter/gateway 尚未恢复 reconciled，读取新账户事实不足以完成原账本对账，执行器正确拒绝并使顶层退出 78。修复将现有 consumer.before_poll 恢复放在 portfolio/owner 调度之前，并让后续调度处于原 ExchangeError/FeedPaused 处理范围内；不降低执行器账户约束。新增恢复顺序及限流期间不得推进、恢复后继续推进的回归；首轮测试夹具错误地赋值只读 bridge 属性，修正夹具后 supervisor 完整回归 50 passed（17.38 秒）。云端 IPAddressDeny 已确认清空。最小安装基线回补的普通兼容检查按预期拒绝 supervisor 源码变化；只读差异诊断确认仅 demo_grid_supervisor 一个源码身份改变，策略计算闭包无增删。现有 P16-01 迁移入口新增精确账户恢复模式，只接受该安装基线源码对、完全不变的计算闭包和其他运行身份，并要求所有原实例稳定、冻结事件排空后才写入准入，不接受终态接收补写或自动回滚退休。相关迁移及终态确认回归 29 passed（1.14 秒）。云端两个原包已全部验证并创建准入，equivalent_terminal_receipts 均为 0；候选发布为 p16-01-binance-account-recovery，原 systemd 配置将保留用于回滚，11:41:28 UTC 已切换原 systemd 源码路径并启动持久 owner，PID 2323350、IPAddressDeny 为空。11:42:12 采集确认 Binance RUNNING、account_recovered=true、unknown=0，官方对账为 11:42:06.186990，累计 POST 7 与名义金额 41.510750 均未增加；Alpaca 同时 healthy=true、trade_stream=CONNECTED、无实例阻塞。补充两种迁移模式的所有实例先预验证后写入回归后，相关迁移/终态确认共 31 passed（1.07 秒）。11:43:09 对运行中的同一 Binance PID 设置 IPAddressDeny=any；事先安排 90 秒后自动清空限制、40 秒断网证据及 135 秒恢复证据，11:43:49 断网快照确认同一 PID 仍 active、未重启，状态 PAUSED/TRANSPORT_ERROR、account_recovered=false、unknown=1，累计 POST 仍为 7。同一断网采集时 Alpaca healthy=false，但 account_recovered=true、trade_stream=CONNECTED、执行 RUNNING 且无 error；11:45:39 已恢复 healthy=true，不能把中间采样记作全程健康。11:45:39 定时快照仍处恢复退避，未恢复对账；随后确认 IPAddressDeny 已清空。网络属性实际于 11:44:39 自动清空；随后还经历一次 R13_QUOTE_GAP 及原有恢复退避。11:47:25.408466 恢复成功；11:48:21 采集确认同一 PID 2323350、NRestarts=0，状态 RUNNING、账户已对账、UNKNOWN 从 1 回到 0，累计 POST 7、名义金额 41.510750 未变，Alpaca 同时健康。末次官方对账为 11:48:09.589281。此次证明运行中断网保持暂停、恢复后继续原账户且未重复 POST；从解除限制到完整恢复约 166 秒，包含报价间隙检测及退避，不等同于纯网络请求延迟。11:49:37.781973 对 Binance 原 PID 2323350 发送 SIGKILL；systemd 自动重启为 PID 2326821、NRestarts=1。11:50:02.700298 官方账户对账完成，11:50:05.781444 取得新心跳：RUNNING、account_recovered=true、unknown=0，累计 POST 7、名义金额 41.510750 未变。故障至完整恢复约 28 秒；Alpaca 同时保持健康。共享策略 supervisor、Alpaca portfolio 和恢复准入定向回归另有 35 passed（10.58 秒）。公开批量行情采集、VM 重启和新能力官方写验证均后置以隔离该真实故障。

11:50:50 UTC 已确认两个交易服务、原 observer、Binance health/daily-report timer 均 enabled，并安排 5 秒后 VM 整机重启。重启前 boot_id 为 f12d54c1-4413-416f-9df9-f07ea9fefd39；11:53:09 新 boot_id e18a1bfe-bc81-48a7-8993-08743e76abc6，原 Binance/Alpaca/observer 分别自动启动为 PID 688/687/689，均 active/running，原 health/daily/backup 定时器恢复。重启清除了 /tmp 临时取证脚本，重新上传只读取证工具后，11:53:37 确认 Binance RUNNING、官方对账为 11:53:28.554131、UNKNOWN=0，POST 7 与名义金额 41.510750 不变；原 DOGE 104、XRP 未成交原订单、两原策略包和 watermark 保留，pending/outstanding 均为空。Alpaca 原四实例资本和 AAPL 12.256240064/F -1 claim、原订单 ID 保留，但该时点 health 仍为 account_recovered=false、trade_stream=STOPPED、InterruptedError，尚不能认定双市场开机恢复完成，正在核对新进程启动。

### Azure 可用性告警关联

Azure Monitor 于 2026-12-01 11:54 UTC 触发 factorlab-vm-unavailable，最近五分钟 VmAvailabilityMetric 平均值 0.833333（告警通知提供）。该窗口覆盖 11:50:55 的计划内整机重启；主机新启动时间为 11:51:42，三个原服务均于 11:51:51 自动进入 active。新 boot_id 与重启前不同，时间线与本次故障验证一致，不另行重启或关闭 Azure 告警。

Alpaca 11:53:37 读到的是重启前 InterruptedError 终止快照；新 PID 687 的 11:53:43 心跳已恢复账户、行情 CONNECTED，交易流 STARTING。11:55:15 双市场均完成恢复，Alpaca healthy=true、trade_stream=CONNECTED。12:01:13 再次核对三个服务仍为原开机 PID 688/687/689、NRestarts 均为 0：Binance RUNNING、UNKNOWN=0、官方对账 12:00:59.151816、有效行情水位 12:01:04.602、批次年龄 2.602 秒；累计 POST 仍 7、名义金额 41.510750，原 DOGE 104、XRP 原未成交订单和原策略包均保留，pending/outstanding 为空。Alpaca healthy=true、账户已恢复、行情及交易流 CONNECTED，最后 REST 观测 12:00:32.219125；当前休市（clock_open=false），不要求休市时存在新成交或新鲜交易报价。原 AAPL 12.256240064、F -1 及原订单 ID 保留，无新增订单记录。此次可用性告警归入计划内重启证据。

Binance 开机后仍出现可恢复的 RATE_LIMIT（11:54:53）及 STALE_OR_FUTURE_QUOTE（12:00:45），分别通过原恢复流程继续运行，未退出或增加 POST；这些事件须保留在观察窗口中，不能将进程恢复解释为全程无故障。

## 资源观测

11:29:26 UTC 通过 Azure IMDS 确认主机为 Standard_B2ats_v2、MalaysiaWest、Linux，未升级 VM。托管身份调用 Azure Monitor 的 CPU Credits Remaining/Consumed 返回 HTTP 403，因此本次未取得 CPU 积分；不能以本机 CPU 使用率代替。主机存在已用 swap，现有 minute 采样在 Worker 退出后显示 worker=0 不能证明 Worker 实际峰值。长期资源结论需使用恢复后窗口，不能把此前包含服务退出的历史共存采样算作新窗口通过。

## 验收状态与后续兼容更新

工程修复已交付于 PR #315；官方实证已覆盖账户恢复、断网、进程重启和整机重启。自然交易、Campaign 跨到期及完整长期窗口仍在验收，不将工程交付等同于全部完成。12:05:36 双市场原开机 PID 仍运行，Binance UNKNOWN=0、累计 POST=7，Alpaca healthy=true。

观测期间允许必要兼容部署，并按实际 UTC、发布、PID 和准入记录分段，不将 24h/72h 变成 P16-02/03/04 的审批或合并门禁。P16-02 负责当前 Binance 唯一部署 writer 协调，P16-03 直接与其协调采集/部署时段。部署方报告三次原 owner 兼容更新：12:21:50 停止、12:22:06 启动，PID 17110，源码 p16-02-signed-571dfa35、runtime fa3d6cec；12:35:36 停止、12:35:53 启动，PID 25485，源码 p16-02-budget-owner-v1、runtime c462be46；12:43:28 停止、12:43:50 启动，PID 29791，源码 p16-02-signed-mailbox-v1、runtime f89498c1。均报告两个原包先验证后准入，须按这些边界分段，不延用 PID 688 的版本连续性结论；上述为部署方记录，后续与自动采集核对。部署方另报告原资本命令 20→30 已 COMPLETE；新增资本、独立验证实例与实际订单归属须沿原资本命令和账本核对，不将其计作 P16-01 自然策略交易。P16-04 正式入口仍待定位。

12:47:18 UTC 独立云端采集确认 Binance MainPID=29791、Alpaca MainPID=687，均 active、NRestarts=0。原 Campaign window-7227c870… 仍有效至 13:21:42.475591 UTC，持续授权、全局上限及原窗口未变；原 dispatch 计数仍为 funding POST 3、XRP POST 4/DELETE 1，总 POST 7。此为自然到期前证据，续期结果待到期后采集。12:49:27 原部署库显示 funding 决策 1117 条、最后 rowid 2231 为恢复的 order:ed9b250d…；XRP 决策 1114 条、最后 rowid 2230 的闭合 bar 时间为 10:00 UTC，尚无 11/12 点新决策。心跳为 PID 32839、账户已恢复、UNKNOWN=0、两个原实例 READY。部署方补充同一 f89498c1 版本维护边界：12:48:05 停止、12:48:11 启动 PID 32441，首次只读注册在写入前失败；12:48:42 停止、12:48:47 启动 PID 32839，随后报告以 21 GET/0 POST/0 DELETE 注册独立 10 USDT 验证实例，原两份 10 USDT 分配不变。该实例不纳入原自然策略验收。部署方随后报告 12:52:50 停止、12:53:07 启动 PID 35974，源码 p16-02-signed-scheduler-v1、runtime bd738e2b，两个原包精确准入；原自然策略 grid_context 与风险门未改变。随后部署方报告该版本启动恢复未成功，journal 出现 grid_start_refused/SAFETY_BLOCKED 并退出 78；12:54:04 已接受的独立验证任务尚无已确认 POST，部署方正在调查启动异常并保留原任务，不重复提交。故 12:53:07 的初始 active 不能记为健康恢复，本次中断计入观察。部署方随后定位该拒绝为新建 tradfi-tasks.sqlite3 继承手工 mailbox 提交 shell 的 umask，文件为 factorlab-demo 所有、0644；存储清单正确拒绝非私有文件。恢复为 0600 后，12:56:54 UTC 以同一 bd738e2b 源码启动原服务、PID 37880。此为部署方报告的修复与启动边界，账户恢复、原任务到期/执行结果仍待证据；不重复提交该任务。Alpaca 原部署库仍只有 V69 与 LONG-SHORT 各一条历史决策，12:49:27 心跳 healthy=true、账户已恢复；正常交易时段证据继续由原采集入口获取。

### Campaign 自然续期与预算连续性

13:27:44.681857 UTC 只读原 runtime.sqlite3：原窗口 window-7227c8708c364b2ead419671a6012f49（到期 13:21:42.475591）保留；新增窗口 window-cca69e6744b94a23b24a9e4d795e218b，到期 16:21:43.425186，窗口时长仍为 10800 秒。两者 authorization、journal_id、prefix、opening_equity=5000、max_loss=250、orders=4、账户配置与 budget_version=1 完全相同，continuous_window 指向新窗口，continuous.state=RUNNING。由新到期及持久时长可确定本窗口起点为 13:21:43.425186，即旧到期后约 0.950 秒；不是采样时手工续期。P16-02 确认此前后未续期或维护，P16-03 截至该次采样仅做公共 GET、尚未交易或维护。

13:29:03 原心跳仍为 PID 48889、RUNNING、account_recovered=true、UNKNOWN=0，新 Campaign enabled；全局累计 POST=9、submitted_notional=54.1407500，保留 P16-02 于 13:20:30 记录的到期前累计值，未随新窗口归零。总上限仍为 100000 单/500000 名义金额，剩余 99991 单/499945.8592500。原 dispatch 计数仍为 funding POST 3、XRP POST 4/DELETE 1，独立验证 POST 2；原 XRP client ID di01356a5b163f3b4ba8fc12793d7b34、exchange ID 3554389922 及原 plan 保留，成交 0、uncertain=false、reconcile_required=false。两笔验证原 client/exchange ID 及 receipt 继续保存在 dispatches 中，无续期重复提交证据。此项证明本次自然到期/自动续期及累计预算连续性，不等于长期窗口完成。

### 历史融资账务调查

只读原融资 receipt 查明两笔未分类活动均为 2026-11-30 的 FEE：一笔 activity_sub_type=REG、net_amount=-0.01 USD，原描述为针对 12.16 USD 卖出所得的 REG fee；另一笔 activity_sub_type=CAT、net_amount=-0.01 USD，原描述为针对 5 trades 的 CAT fee。两笔 status 均为 executed。[Alpaca 官方 Regulatory Fees 文档](https://docs.alpaca.markets/docs/regulatory-fees) 明确将股票 CAT 列为 Consolidated Audit Trail 监管交易费（买卖均适用），并说明费用日内累计、日终收取，合计按币种精度向上取整（USD 为 0.01）；因此每笔 0.01 的金额本身不足以反推精确费率或成交归属。该文档未证明此 REG subtype 的精确定义或两个 receipt 的逐策略归属。它们不是由现有证据证明的借券或保证金融资费用，尚不向融资分类或某实例强制分摊；保留原 receipt 和未分类状态，继续核实官方语义及逐笔归属。

两个历史区间的 confirmation_cut 均为 13，models 均为空，旧快照没有 capital_cut。首个边界新增零持仓证券及 V69 AAPL 零成交订单，第二个边界新增 F 零持仓及 LONG-SHORT 零成交订单；这些结构变化使 economic_fingerprint 改变。该结果说明待调查项不等于已有融资欠费，也不能据当前持仓反写历史。尚未改账或清除 pending。

13:28 后再读原 receipt 及两侧完整快照，精确确认首区间 2026-11-30 14:30:22.843683→14:32:48.625681 仅为 V69 holdings 新增 BA/C/GE/JPM/SNDK/TQQQ 的零键，executions 新增 AAPL BUY 的 quantity/fee/notional 全零项；第二段 14:32:48.625681→14:35:32.800194 仅为 LONG-SHORT 新增 F=0 及 F SELL 的三项全零执行。sleeve cash/capital 没有变化，两侧 confirmation_cut 均为 13、models={}，capital_cut/corporate_ids 均为旧快照未提供。源码 _snapshot 将完整 holdings 和所有订单累计执行（包括零项）直接纳入 economic_fingerprint；_intervals 无新增确认可重放，保留不同指纹，后续因此记录历史边界待处理。已定位为零经济量结构变化触发的边界，不能据此认定存在真实融资敞口变化。进一步核对实际安装模块确认旧版 _intervals 在没有新增 confirmation 时提前返回，绕过后续零持仓经济等价比较；当前主线已有资本/公司行动重放并移除了该提前返回。本专项补充零执行量规范化核对：仅 quantity/fee/notional 全零项可忽略结构差异，未经历史确认解释的非零执行或费用仍拒绝。BUY/SELL、旧快照缺少水位、原记录不变、幂等及融资会计组合回归 58 passed（15.77 秒）；加入 Alpaca 成交投影和 signed execution 的集成回归 85 passed（13.59 秒）。使用候选模块、原解释器和 mode=ro 原账本重放，两个原待处理区间均得到一个 economically_equal=true 区间，原指纹差异保留、models={}；无写入调用，未启动 owner。该结果验证两个结构边界可由既有重放正确解释，尚未部署或清除持久 pending，未改历史费用、现金或权益。

两笔原收费 receipt 仍 posted=0：REG 创建于 2026-12-01 01:16:41.089808 UTC、描述针对 2026-11-30 的 $12.16 proceeds；CAT 创建于 01:05:15.562186 UTC、描述针对当日 5 trades。均 executed、-0.01 USD。描述分别给出卖出所得与日内交易累计线索，但缺少原 order/fill ID，不能仅凭 F 卖空成交金额恰为 12.16 就强制唯一归属，更不能将 REG 自动等同借券利息。保留监管费用语义、日终舍入与逐策略归属的区分。重新取得官方 Regulatory Fees 页面原文：股票 TAF 仅卖出收取，CAT 买卖均收取；系统日内累计并从账户可用余额中扣除待收费额，EOD 收取该交易日费用，USD 合计向上舍入到 0.01。页面将当前费率指向官方 disclosures 下 brokerage fee schedule，并未定义 receipt subtype REG。故 CAT 已有明确监管交易费语义及日终收费依据，REG 的精确收费合同仍待原费率表证明；receipt 的 created_at 是记录创建时点，不用其代替成交时间或日终费用生效时点。

官方 disclosures 链接的 [Alpaca Brokerage Fee Schedule](https://files.alpaca.markets/disclosures/library/BrokFeeSched.pdf) 第 3–4 页进一步明确：SEC Transaction Fee 只适用于卖出，CAT 适用于买卖；费用按实际成交数量（含碎股，不将股数取整）计算，各费用类型分别按账户、按日累计，然后每类合计向上取整到 0.01 USD。日内余额反映应计费用，日终入账。取得的表列 SEC 为成交额×0.0000206、TAF 为 0/股、CAT 为 0.000003/执行等价股；这些是本次取得版本的列示值，未用于反推 2026-11-30 的历史费率。表中未将 activity_sub_type=REG 映射至具体收费项目，因此仍保留原 subtype，不制造 REG→SEC 或融资分类。第 1、5 页另列保证金利息及 HTB 借券费，进一步区分监管交易费用与融资费用。原 PR315 已更新至 7fb871a4 的工程及只读重放证据；该提交的 CI 当前各项 pending，尚无实际失败结果。

13:45:44 UTC 经原 owner 的 paper 凭据只读官方账户及完整日期范围活动（2026-11-30 00:00→2026-12-01 13:50，返回 7 条，未触发分页）：除上述两笔费用外，恰有 5 条 FILL。4 条 AAPL BUY 共 12.256240064 股、4388.71675491520 USD，均属于原 order 312476be-554e-4aad-bec5-7660d5c31b45，原计划与执行快照归属 V69_CAUSAL；唯一卖出是 F sell_short 1 股、12.16 USD，order 182097c0-52c1-4b39-b0a1-ce2c8bf153c5，归属 P11-01-LONG-SHORT。由完整当日官方成交与原订单关联，REG 描述的全部 12.16 USD 卖出所得现在可唯一关联 LONG-SHORT，不再仅是金额巧合；REG 精确 subtype 合同仍与归属分开。CAT 描述的 5 trades 对应 4 条 AAPL 成交及 1 条 F 成交，涉及两个 owner；账户每日向上舍入的 0.01 USD 不能按成交笔数直接虚构逐策略收费。

该时点官方 cash=95623.47、equity=99927.27、long_market_value=4316.16、short_market_value=-12.36、accrued_fees=0，满足官方账户展示精度下 cash+long+short=equity。原 daily_reports 保留 2026-11-30 05:00:08.960547 UTC 的官方现金 100000.05、持仓为空；当日首次成交前 14:37:39.460028 的独立现金观测仍为 100000.05。因此当日真实现金桥接为 100000.05−4388.71675491520+12.16−0.01−0.01=95623.47324508480，按账户美分精度得到官方 95623.47。官方 AAPL 数量 12.256240064、F=-1 与原账本一致，账户现金、费用与权益完成当日对账。原实例现金合计 95623.44324508480（V69 95491.28324508480、LONG-SHORT 32.16、V179/V182 各 50），其开盘资本为 100000、而官方保留历史现金余额 100000.05；因此两者当前差额 0.02675491520 由原有 0.05 基线、当日费用 -0.02 及账户展示精度解释，不能以全历史已退出 ALP-E03 TEST 的成交净额代替当日官方基线。CAT 的跨 owner 舍入分配及 REG 精确合同未据此自动入实例账；原始费用、仓位及所有现金未改写。

部署准入沿用 tools/migrate_p11_01_runtime.py，新增 --financing-recovery 精确单模块迁移模式；只允许 factorlab.integrations.alpaca.financing 的已绑定 source pair，要求原策略计算闭包不变且不得包含该模块，其余运行时、依赖和包保持通用兼容检查。候选模块还包含主线已有的资本/公司行动边界、实际费用入账时点及结构化大快照存储修复，故不将其表述为仅两个零量判断的替换。全部原实例预检通过后才允许写 admission，使用原 owner lock 和 drained gate。对应精确端点、额外模块、计算导入、闭包、依赖、包身份及逆向拒绝回归通过；三/四实例总体预检覆盖末实例失败不写任何 admission、现金权限、包群、冻结输入及成功路径。融资与准入组合 84 passed（5.18 秒）。source pair 采用既有 _PROBE.ast_identity 的语义身份，不使用文件字节摘要替代运行时源身份。已从原 release 复制依赖与源码形成独立 p16-01-financing-v1 候选，仅替换融资模块并附带迁移工具；四个原包实际只读预检全部通过，原运行时 1e5ea5116d5ba5b649b9031673edcbc25d02b17a088da0a6106bbd876b502686→候选 a043d564bdf430bda2f87ef3559ae23f0b0dc509430aceb4e8115238be6cf901，仅绑定 financing 模块发生变化，计算闭包和其余运行时/依赖不变。候选 venv 复制后的脚本解释器路径已按新 release 位置修正，通过原依赖身份验证，没有放宽检查。2026-12-01 14:00:28.195713→14:02:41.924435 UTC 完成原服务维护、owner lock 下四实例全体准入及 current 原子切换，四个 admission_created=true；原 PID 687→67394，ExecStart revision=p16-01-financing-v1，ActiveState=active。14:02:49 UTC 新 PID 在启动阶段 REFUSED:ValueError 并退出 78/CONFIG，未进入自然交易或完成融资处理；首次只读取证仍是旧 PID 的退出 health，两个原边界 done=0，原实例现金和 REG/CAT posted=0 均保持。14:04:15.824854 UTC 已回滚原 cdb0b2bbe6926ab01fbb7cb586f70b7a3a6d82b1 发布，同服务 PID=68388；不将 systemd start 返回 active 视为运行验收通过。四实例 source/closure 预检通过与 owner 实际启动拒绝分开记录。隔离账本副本定位为 NativeWeeklyExecution 将 revision 用作 package manifest 的 code_commit；发布标签 p16-01-financing-v1 不满足完整源码提交号契约，触发 full source commit required。未修改包校验；改用完整提交号 9f42e4b534339b290382fb8dd070628caac9b335 后，14:10:13.867288 UTC 的隔离 Supervisor 构造成功，使用原 SQLite 在线备份与包副本，禁止所有非 GET 交易 API，未运行交易循环。随后于 14:12:36.136414→14:15:22.869968 UTC 重新维护原服务，revision 改为上述完整提交号，PID 68388→73977；四个原包重复准入均 admission_created=false，复用既有精确 admission，无新增或删除历史。14:17:06.107664 UTC 已取得新 PID73977 的实际 health：account_recovered=true、execution/strategy RUNNING、error=null、行情 CONNECTED，融资 pending_intervals=[]，actual/simulated=[]，REG/CAT 仍 unclassified。此时 trade_stream=STARTING、healthy=false；14:17:17.333365 UTC 只读原库确认两个原边界均 done=1、全库 remaining_pending=0；models={}、无 actual/simulated 融资费用，REG/CAT 原 receipt payload 保留且 posted=0。四实例现金与持仓保持：V69 95491.28324508480/AAPL12.256240064，LONG-SHORT32.16/F=-1，V179/V182 各50；官方最新 cash=95623.47。两个零经济量结构边界的实际持久恢复已完成，不以融资解除阻塞代替完整交易健康。

14:25:17.634563 UTC 再取原 owner 证据：PID73977、完整 revision 不变，14:24:06.014002 health 已 healthy=true、trade_stream=CONNECTED、market=CONNECTED、account_recovered=true、error=null；两个原边界仍 done=1、pending=0，现金和持仓保持。14:26:21 的开盘前原日报基线保留 V179/V182/LONG-SHORT WAITING_SESSION，V69 WAITING_NEXT_WEEK（本周 checkpoint 已为2026年第49周），官方 next_open=14:30 UTC；这些等待状态不是本日自然决策证据。已监听原 health 文件的开盘或异常事件，后续从原日报、订单及确认记录采集，不注入交易信号。

### 后续运行版本边界

P16-03 部署协调方报告原 Binance service 于 2026-12-01 13:47:29.574 UTC 停止、13:47:30.023 UTC 恢复，PID 48889→60793；生产源码仍为 p16-02-zero-position-v1。此次窗口注册一次性 Demo 包 request 8，注册时未提交官方订单，原累计 POST 9/notional 54.1407500、验证 sleeve 现金 9.99082030/NVDA=0、总预算 30 均保持。部署方后续报告 request 8 于 13:47:41.199652 UTC 激活失败（ACTIVATION_FAILED:ValueError，继而 ROLLBACK/NO_FALLBACK_PACKAGE），未生成该包 decision、dispatch 或订单，未增加专项交易；原 DOGE/XRP 保留，UNKNOWN=0。该结果不是新包自然交易成功证据。部署方转入隔离账本副本诊断，尚未再次维护线上服务。此为部署方提供的实际维护边界，后续自动观测按新 PID 段统计，不将原进程段拼为不中断运行。

P16-03 后续报告第二次 Binance 维护为 14:16:39.610654→14:16:44.216526 UTC，PID60793→74905，发布 p16-03-qualification-order-v1；只在 zero-position-v1 基础上修复资格 metadata binding 键顺序导致的语义幂等冲突。部署方报告 41 项回归及真实 owner 隔离副本 REAL_SESSION_PREPARED（GET19/POST0/DELETE0）。原 request8 经既有 transition 记 FAILED 并保留，同包 request9 仍 REQUESTED；新累计 POST10/notional60.2391500，其中相对13:47新增一笔已由部署方对应原 XRP reduce-only SELL，非验收包。部署方随后更正：14:16:44 systemctl start 返回 active 后，原 Binance 服务以78/CONFIG退出，journal 为 STATE_OR_CONFIGURATION_ERROR；因此14:16:44仅为启动尝试结束，不是恢复运行边界。验收包仍零决策、零dispatch、零订单，capital_applied=false、原预算保持。部署方正在定位本地状态校验异常并恢复同一 owner；此段为部署方证据，不将排队或短暂 active 计为恢复或成交。

部署方后续报告：旧两个 active 包遗漏 runtime identity 升级准入；按既有 admit_runtime_upgrade 完成两条准入后，14:25:18.359172 UTC 启动进入 RUNNING，验收实例 READY、UNKNOWN为空；14:30附近又以 POLL_OR_CONSUMER_FAILED 退出，仍无验收订单。14:32:16起部署方在同一systemd服务使用源码树外临时trace launcher捕获根因，保持原run、锁及credential，异常退出78且不自动重试；待恢复后移除临时ExecStart覆盖。此为部署方诊断中的运行段，不计为稳定恢复；原DOGE/XRP仓位及XRP exit保留。

14:31:49.056071 UTC Alpaca 开盘取证：PID73977健康、account_recovered=true、trade_stream/market CONNECTED，官方clock_open=true、fresh_quotes=true、missing_symbols=[]。V179/V182/LONG-SHORT由WAITING_SESSION进入WAITING_EVENT；V179/V182 watermark仍0，LONG-SHORT仍为2026-11-30T14:32旧bar，尚无本日自然决策推进。原现金95623.47与AAPL12.256240064/F=-1保持；不以开市健康代替决策或订单证据。已接续监听实例推进或异常事件。

14:34:05.713846 UTC 原日报确认 LONG-SHORT 自然推进至 closed-bar:2026-12-01T14:31:00+00:00:60，checkpoint events=2/phase=COVER，生成原计划31baf0f11656b6ec420cd900cae665a8及 F BUY1限价12.23，client_order_id=flp-f3b6ff70268426cb813f9a16bd66386ac696d4a0。该时点订单NEW、attempted=false、exchange_order_id=null、成交0；实例available cash19.93含12.23预留，不能与官方现金减少混同。官方cash仍95623.47、F=-1；已取得自然决策与订单计划证据，尚无官方提交/成交。14:33:45 health同时记录fresh_quotes=false、market_available=false、healthy=false，行情/交易流仍CONNECTED、account_recovered=true、error=null；保留该不健康段并定位报价新鲜度，不放宽行情门禁。

14:35:34.253499 UTC 原订单记录确认上述自然 F BUY1 已 SUBMITTED，attempted=true、uncertain=false、reconcile_required=false，官方 exchange_order_id=7ed5fabe-22ab-463f-8245-7f95fa7f6bfc；累计成交0、费用0，active=1。由本地计划推进至真实官方订单，未人工注入信号；继续沿原事件记录观察终态与成交后账户对账。

14:36:21.011475 UTC 原订单记录转FILLED/active=0，F BUY1累计notional12.19、费用0；14:38:49.506229 UTC直接只读官方订单确认filled_qty=1、filled_avg_price=12.19，submitted_at=14:35:34.253026238、filled_at=14:36:21.010112611，原client/exchange ID一致。官方cash95611.28=95623.47−12.19、short_market_value=0、F持仓消失，仅保留AAPL12.256240064，完成该自然回补从决策、提交、成交到现金/持仓对账。官方账户cash+long_market_value4304.76=equity99916.04；positions独立GET的估值时点不同，不混用其market_value。14:38:13 health恢复healthy=true/fresh_quotes=true，同PID73977。原日报已推进下一自然14:36 bar，checkpoint events=3/phase=LONG、生成后续计划a9db3fe7e9e25d0af5ac5691e4d1807c；后续计划与预留继续单独核对，不与已完成回补混为同一订单。

14:42:09.920789 UTC 官方GET确认后续F BUY2订单121e4190-544a-43c6-8abf-c105df5e5e91已filled，均价12.17、金额24.34；submitted_at14:41:16.752809480、filled_at14:41:20.528452558，原账本14:41:20.530049记录FILLED/active=0。现金95586.94=95611.28−24.34，F=2、AAPL数量不变，官方cash95586.94+long4319.04=equity99905.98；无空仓、accrued_fees=0。原实例融资basis同为F2、cash=-4.37（32.16−12.19−24.34），是真实融资现金负额，不是先前订单预留；未改变原风险预算。两个历史边界仍done=1/pending=0，REG/CAT仍posted=0。该时点health虽healthy=true，execution/strategy为BLOCKED_INSTANCES、LONG-SHORT为PREVIOUS_TASK_RECONCILIATION_REQUIRED；该health对应14:40开始的poll，继续核实成交后的原计划终态，不将网络健康等同实例恢复完成。

14:43:22.134296 UTC 只读原portfolio_plans确认后续开多计划phase=COMPLETE、目标F2、blocked_reductions=[]；LONG-SHORT账务realized_pnl=-0.03、持仓成本24.34、现金-4.37，原策略声明目标权重1.5/equity_margin=true。新health记录STRATEGY_FAILED，reason=TypeError: Object of type Decimal is not JSON serializable，发生于下一自然决策推进；不再将其解释为仅等待成交对账，正在定位序列化边界，未手动修改checkpoint或原计划。最新可信CI中mailbox两架构及parity、双运行时可靠性两架构、Linux/Windows parity、x64/arm64均pass，Trusted risk selection及四组offline仍pending，无已报告失败。

### 自动采集覆盖核对

12:11:05 UTC Binance samples.jsonl 仍有新样本：账户已恢复、行情新鲜、UNKNOWN=0、POST=7，但 execute_healthy=false、dispatch_eligible=false，研究摘要仍有旧实例失败状态和 rolling_loss 缺失。健康计算源码要求 V2 全部 instance_runtime.state 为 RUNNING；该样本两个实例均为 READY，足以使 execute_healthy=false。host attach 写 READY，成功处理事件后才写 RUNNING，因此 READY 只证明已挂接，不证明自然决策推进；旧研究失败摘要与该健康条件是不同证据。dispatch_eligible 还要求 grid.live_bar，该样本为 false。12:51 原 controller journal 中 DOGE/XRP 的 1h bar 各 148 条、最新均为 12:00；12:53 只读相邻时间检查无小时缺口。原包均要求 1h、history_limit=100，不能将未推进解释为完全没有行情入库。源码另有 orders 决策前置：grid_context 在账户风险未对账或实例 risk.complete=false 时返回空，host 随即跳过，不冻结新 input；进一步代码追踪确认该实例 complete 取决于持仓对账、funding 归属/覆盖及 margin 归属；rolling_loss 是独立的组合 NAV 指标，不直接决定此 complete。12:58:16 风险摘要 reconciled=true、三个实例 incomplete，实际 funding/margin 归属诊断正在与唯一部署方合并采集，不把 rolling_loss 缺失误作已证实根因。13:04:15 使用原安装源码、只读连接原账本，按原 fresh_since=2026-11-28T17:16:50.528852 UTC 过滤五笔资金费，在官方覆盖截止 13:04:12.183 UTC 重算 attribute_funding.complete=true、unattributed_events=[]，funding 归属 -0.00192618 USDT，其余实例 0。原组合 max_rolling_loss=null，新验证实例的独立 futures 限额仍保留。继续核对 margin 归属及同一账户观测截止，尤其原 XRP 未成交挂单对应零持仓行；尚不把候选字段边界当作已证实根因。独立只读状态机检查确认两原实例 active=stable=原包，pending switch、activation callback、未确认 decision 均为空；资本 paused 均为 0、无 retired，原 XRP NEW 订单 uncertain=false、reconcile_required=false。已排除这些恢复/人工暂停门，不能把未推进记作真实 HOLD。P16-02 是唯一云端部署 writer，P16-01 负责自然策略阻塞修复并交其统一兼容部署。保留风险完整性约束，不以 READY 或进程 RUNNING 替代自然调度通过。

12:11:36 UTC 既有 capacity-samples.jsonl 继续采集：本分钟 CPU busy ratio 0.1597、available 451044 KiB、swap used 319360 KiB、OOM 增量 0。Alpaca parent RSS 82080 KiB、进程高水位 103852 KiB；该值不是单 Worker 高水位。采集器明确标注退出于两次采样之间的 Worker 不可见，CPU 积分仍 UNKNOWN/权限未提供。市场库约 967 MB，后续比较增长，当前不宣称增长有界已通过。

12:54:42 汇总原 capacity 采集：12:01:34.859966 至 12:53:43.908535 共 53 样本，最大相邻间隔 61.650 秒，available 最低 417652 KiB、swap 最高 340388 KiB，Alpaca parent 始终 PID 687，Worker 观测数为 0，CPU 积分均 UNKNOWN。市场库首末均 967008256 bytes；portfolio 增长 278528 bytes，其余列出的账户/部署/runtime 库首末不变。该约 52 分钟范围尚非长期增长结论。内核 oom_kill 从 0 增至 1；journal 定位为 12:34:38 的 p16-worker-measure-20261201.service 内存 cgroup OOM，杀死 python PID 23998，anon RSS 85688 KiB、file RSS 11976 KiB，不是交易 owner unit。P16-03 确认为其离线受限测量：128 MiB MemoryMax、swap 禁用，23.025 秒后失败；随后独立 256 MiB 测量成功的结果另由 #313 记录，不替代本专项双市场自然决策 Worker 峰值。该失败保留在共机观察窗口中，不归为整机物理内存耗尽。

### 零持仓挂单保证金导致自然调度阻塞

13:10:29.678896 UTC 原锁内 GET-only 诊断取得完整官方事实：source_complete=true、hedge_mode=false；DOGE 持仓 104、持仓保证金 0.30948846 USDT；XRP BOTH 持仓 0、notional=0，initialMargin=0.29887201，而 positionInitialMargin/openOrderInitialMargin 均未提供，原 XRP NEW 挂单保留。账户汇总明确 positionInitialMargin=0.30948846、openOrderInitialMargin=0.29887201。原 attribute_margin 将 XRP 的未知独立持仓保证金加入待归属集合，最终 complete=false、unattributed_symbols=[XRPUSDT]，使所有实例 risk.complete=false，grid_context 返回空，行情入库后在 Worker 前被跳过。此为实际根因，不是无交易信号或 rolling_loss 限额。该诊断未设置 host 的 funding_since，全历史 funding 未归属项不能替代前述原边界内通过的资金费证据。

最小修复仅在独立持仓保证金缺失且官方确认 quantity=0 时将持仓保证金解释为 0；不把合并 initialMargin 当作持仓占用。官方账户可用资金、原挂单预留与风险上限保持不变。显式非零持仓保证金不覆盖，非零持仓缺失独立保证金且存在挂单仍不完整，原 claim 与官方零持仓不一致仍拒绝。共享资本、风险 NAV、grid context 和实例恢复/决策链组合回归 24 passed（7.48 秒），含新增零仓字段缺失/显式零、矛盾保证金及非零 claim 用例；尚待统一兼容部署后的真实自然决策证据。

同一维护窗口 13:10:03 停止、13:10:30 启动 PID 45705，发布 signed-refresh-v1、runtime 8f7467f3，两个原包从 bd738e2b 精确准入；上述保证金修复尚不在该发布内。部署方随后确认账户已对账、UNKNOWN=0，原 DOGE/XRP 保留、原实例仍 READY。原验证 v2 计划以 COMPLETE/EXPIRED_REBALANCE 结束，子单 CANCELED、attempted=false、成交 0、无交易所订单 ID；不计作官方开空或自然交易。

13:16:23 至 13:16:45 UTC 部署方完成 zero-position-v1 精确更新，runtime 634c63a2、PID 48889。13:18:20 独立只读采集确认原 funding/XRP 决策数分别增至 1118/1116；自然 13:00 closed_bar 已提交为 rowid 2233/2234，且两份 receipt 均在 instance_dispatches 中确认。XRP rowid 2234 的 orders/cancellations 均为空，checkpoint 时间推进至 13:00、sequence 从 1 到 2、close_history 增加 0.9561，取得真实无交易决策证据。DOGE rowid 2233 无新订单、包含一条 BREAKOUT 撤单决策，不将其描述为纯 HOLD。两原 host 状态 RUNNING、账户已恢复、UNKNOWN=0。后续预算采样 POST=8、累计名义金额 47.8219500，部署方官方回报已核对该增量属于独立验证开空：SELL 0.04 NVDAUSDT、成交价 157.78、exchange ID 197829483，13:18:05.927 UTC FILLED；随后 BUY reduceOnly 0.04、成交价 157.97、exchange ID 197829756，13:19:58.303 UTC FILLED。原回报后续记录 NVDA positions=[]、unknown=[]。该独立 roundtrip 不计入原自然策略成交，最终计划与账户账务由 #312 记录。

### 主线代码整合

在原分支合并主线 0440b9d7（包含公共保证金语义 #308），实际文本冲突仅在 test_runtime_migration.py 的历史计算闭包拒绝断言。整合保留主线新增闭包边界及财务源码独立拒绝测试，同时保留 confirmation_replay 必须进入当前计算闭包的断言；未回退主线公共会计。demo_instance_host、decision_runtime、runtime_migration、capital_margin 对主线的差异仍为本专项终态凭证、真实 journal 路径和零仓保证金修复，Alpaca sell_short 与账户恢复前置顺序保留。P16-03 尚未合并的历史 warmup/时间语义及公共配额修改未从旧基线整文件引入。本次同步不涉及云端部署或故障注入，既有证据及观察窗口保留。合并后的资本策略、资本迁移/恢复准入、动态资本及共享资本策略/快照回归 74 passed（12.47 秒）；恢复顺序、终态去重、实例 host、Alpaca 成交投影、精确运行时迁移及保证金组合回归 263 passed（497.55 秒），含实际双解释器历史包兼容拒绝验证；两组共 337 passed。

13:29:45 更新 capacity 覆盖：12:01:34.859966→13:28:49.893186 共 88 样本，最大间隔仍 61.650 秒，available 最低 417652 KiB、swap 最高 365936 KiB；OOM 累计仍只含前述一次测量 cgroup 事件，Alpaca parent 仍 PID 687，Worker 峰值和 CPU 积分仍未取得。市场库相对窗口首样本增长 6979584 bytes，portfolio 增长 409600 bytes，runtime 增长 4096 bytes；保留实际增长，不提前宣称长期有界。既有 Binance monitor 的 13:30:19.132189 样本确认 PID 48889、execute_healthy=true、账户已恢复、UNKNOWN=0；dispatch_eligible=false，未将健康样本等同本轮有新 bar 可调度。样本保留 last_exception=STALE_OR_FUTURE_QUOTE，采集器继续运行，未清空历史异常或重建窗口。

14:08:41 汇总原 capacity：12:01:34.859966→14:08:29.372755 共 123 样本，最大采样间隔增至 332.930 秒，available 最低 417652 KiB、swap 最高 493112 KiB；Alpaca parent 覆盖 PID 687/68388，维护段不得拼为单进程连续运行。OOM 累计仍为前述 12:34:38 离线测量 cgroup 的一次事件。Worker 观测仍为 0，CPU 积分仍 UNKNOWN；未以 parent 高水位替代 Worker 峰值。相对首样本市场库增长 9707520 bytes、portfolio 增长 557056 bytes、deployments 增长 8192 bytes、runtime 增长 4096 bytes，其余列出账户库不变。保留采样缺口、swap 和库增长，不提前判定长期有界。

14:26:51 容量汇总覆盖至14:26:33.050844，共138样本，包含PID687/68388/73977；最大间隔332.930秒、available最低417652 KiB、swap最高493112 KiB，OOM累计仍1。Worker观测仍0、CPU积分UNKNOWN；现有采集实现仅读取采样时存活后代的VmHWM，不能覆盖两次采样间退出的Worker；Azure积分实际读取此前被Monitor权限403拒绝，UNKNOWN不是积分耗尽。市场库累计增长11436032 bytes、portfolio659456 bytes、deployments8192 bytes、runtime4096 bytes。原PR最新head对应CI本次仍全部pending，尚无失败结果。

14:45–14:46 UTC 原owner只读取证补全未交易原因：V179/V182原manifest均为calendar/natural_week_open、America/New_York，周二12月1日不是本周首交易日，故WAITING_EVENT且watermark=0；不是无信号HOLD，也不是当前quote缺失。V69本周checkpoint已2026年第49周，WAITING_NEXT_WEEK。LONG-SHORT原PaperLifecycle在LONG→FLAT分支将allocation.cash/account.cash的Decimal直接写入纯JSON checkpoint，触发已记录的STRATEGY_FAILED；原owner随后自动进入switch5/ROLLBACK/wait_flat，reason=WAIT_OLD_POSITIONS，F2未平、checkpoint仍events3/LONG。此轮只读取证，保留原包、原持仓和自动回滚记录，不制造FLAT信号或手动推进状态。

现有capacity连续新增至14:45:33.115349；14:44:33之前156样本，最大间隔332.930秒，parent PID段687/68388/73977。14:45最新parent RSS97200 KiB、VmHWM136132 KiB，available512788 KiB、swap375780 KiB、分钟CPU busy0.07270、OOM增量0；Worker观测仍0，不能用parent VmHWM替代。窗口market-stream库至14:44已增长127991808 bytes，14:45库1100521472 bytes、WAL4173592 bytes、该分钟增长5521408 bytes；portfolio窗口增长761856 bytes、account4096、runtime12288，开盘流量增长仍需长期观察。原Alpaca health timer最近14:45:31、下一14:46:31；Binance health及daily-report/backup timer仍排程，采集未因本轮取证重建或停用。CPU积分仍UNKNOWN，保留原权限缺口。所有观察独立记录，不作为其他专项门禁。

### LONG-SHORT checkpoint 合同修复

2026-12-01 14:58:52 UTC，使用原 deployments.sqlite3 的 SQLite 在线备份和原安装包隔离复现。副本 checkpoint 为 events=3/phase=LONG，水位 closed-bar:2026-12-01T14:36:00+00:00:60；输入 F2、袖套现金−4.37及官方现金95586.94时，两个现金诊断字段均成为 Decimal，正式 DecisionV2.validate 报 TypeError: Object of type Decimal is not JSON serializable，原 checkpoint 未改变。正式合同对 state 使用普通 JSON 校验、对 targets 明确允许 Decimal；责任在策略包现金诊断字段，不在公共金融传输编码。

策略修复将两个现金诊断字段保存为精确十进制字符串，官方现金缺失仍为None；保留Decimal计算/目标及SHORT→COVER→LONG→FLAT→DONE。精确包资格、事务恢复及Alpaca准入针对性回归46项通过，包括实际子进程Worker读取持久JSON checkpoint后继续FLAT/DONE。部署恢复仅适用于无备用包的原失败回滚，保留其历史及checkpoint/水位，不扩展普通带仓升级政策。

进一步使用线上已冻结的实际14:41闭合bar输入、原包及deployments一致性副本，通过真实Worker再次复现原异常；仅在副本接入修复包后得到events4/FLAT、leveraged_sleeve_cash='-4.37'、official_cash='95586.94'。新Worker重启后在原F2输入下仍请求零目标并保持FLAT，未把目标为零当作已经成交。此轮隔离包使用临时构建标识，仅用于复现，不是线上发布身份。尚未迁移线上包或推进原水位；原失败回滚及F2保留，恢复不得清空checkpoint或通过强制平仓绕过。

## 持续观察

恢复后首个 24 小时采集窗口定为 2026-12-01 12:01:13 UTC 至 2026-12-02 12:01:13 UTC，起点为整机重启后双市场账户、行情、原订单与预算核对完成时刻。既有 health timer、monitor、capacity 和 daily-report 继续采集；此为采集开始而非窗口通过。记录不健康样本、缺失区间、恢复事件和各 PID 的计数边界；Binance 当前 PID 688、Alpaca PID 687，累计 Binance POST 起点为 7。后续 72 小时窗口须先评估这 24 小时事件再开始，不预先宣称通过或覆盖。
