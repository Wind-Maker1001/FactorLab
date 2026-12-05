# Binance / TradFi 联合生产验收

## 正式结项与源码归档（2026-12-05）

T01/T02 联合生产验收已于 09:38:54 UTC 结项，PR #375 进入可合并状态。执行端功能冻结，官方 Demo 沿用当前发布及既有维护机制运行。以下各阶段的“未完成”“待授权”和候选限制均为当时记录，最终状态以本节及“最终断档诊断与业务影响”为准。

本次归档包含已验收的全部必要源码增量及其回归：Funding 小页和页级原子提交、元数据提前刷新、资金费归属时间戳读取、既有有界轮次遥测、受限单快照、SQLite 非阻塞诊断、服务诊断包装器和健康检查 worker 身份识别。单快照仍在风险聚合前后执行原五秒检查；完整恢复、资金费覆盖及回放、原订单身份、取消订单迟到成交核对和单 owner 语义不变。

### 仓库与生产修复对应

| 已验收生产修复 | 仓库归档位置及对应关系 |
| --- | --- |
| Funding 页级提交、元数据提前刷新、时间戳解码及 owner 计时 | `demo_instance_host.py`、`demo_strategy_context.py`、`demo_market_collection.py`、`capital_funding.py`、`demo_grid_supervisor.py`；与已部署诊断发布所保留的对应函数语义一致 |
| 受限单快照 | `demo_grid_context.py`；与最终快照候选的产品函数语义一致，保留两次真实年龄检查及资金费同步 |
| SQLite 事务与入口故障定位 | `trading/storage.py`、`demo_runtime.py`、`demo_grid_supervisor.py`；归入实际已上线的脱敏、单次有界非阻塞 datagram 诊断及原异常传播 |
| 服务包装器 | `tools/demo_sqlite_diagnostic.py`；与已部署 `service-diagnostic.py` 语义一致，仅归档时改为稳定工具名称，保留原命令参数、信号及退出状态 |
| 包装器 worker 健康身份 | `demo_cloud_runtime.py`；与独立健康发布的修复一致，只接受直接 MainPID 或其同 cgroup 的直接子进程 |

最终 Execute 发布为 `/opt/factorlab/releases/tradfi-sqlite-snapshot-zd_y596q`，四实例原生准入 runtime 为 `472aa5b3a3f27b47df288e14c30b7d80d390da2dadba4657f5be8612408ab429`；四者均已 admitted，原绑定保留，非 runtime 绑定、compute closure、解释器及依赖保持不变。相对准入前归档运行时的源码变化集合为 storage、demo_runtime、demo_grid_supervisor 和 demo_grid_context。健康修复独立发布为 `tradfi-health-worker-7af64ha9`，没有重启 Execute。

仓库归档的是相同修复，不将仓库整树或 Git HEAD 冒充生产整树身份：生产沿用既有精确补丁谱系，仓库保留其已有增量快照存储实现。事务诊断移植保留仓库原有 `_record_cache` 清理及 `_records_loaded` 失效语义，不以生产旧存储文件覆盖仓库。源码对应已按上述实际候选/部署源码进行函数级语义核对；部署绝对路径、专用 drop-in 及金融状态不随源码归档迁移。

### 复用的验收证据与运维边界

复用本报告记录的产品回归及四实例兼容性/原生准入证据，不重跑完整回归或重复部署。受限单快照联合回归 23 项通过；精确候选定向回归 14 项通过。SQLite 事务六场景、入口七场景、真实 systemd/journald 收件、关闭/不可达及独立接收端重启留存证据继续有效；worker 身份定向验收同时证明同 cgroup 直接子进程可识别、无关进程拒绝及退出码 78 保留。此次移植仅补跑事务诊断与仓库增量存储的窄范围兼容回归：16 项通过（1.47 s），覆盖 BEGIN/BODY/COMMIT 首异常、ROLLBACK 二次异常、脱敏诊断及原增量缓存失效，未重复完整回归。测试在既有 Linux CPython 3.13.18 环境执行。

实际业务结项依据为原声明周期内水位推进、四实例无未派发决策、UNKNOWN=0、保护后自然恢复及资源/维护证据。五秒继续约束交易准入，不是主循环或健康发布 SLA；12.083 秒最大健康发布间隔不等于使用过期证据交易。09:38:54 UTC 健康入口修复后的检查正确识别存活 worker 和已恢复账户，仍因行情年龄 5.280213 秒如实退出 1，未放宽保护或清除告警。历史 SQLite OperationalError 的具体根因保留待自然异常采证；自然成交及合约实际时段继续按运维观察，时段保持 UNVERIFIED，不作为本次结项阻塞。

## 版本与验收状态

2026-12-05 09:38:54 UTC 完成 T01/T02 联合验收结项，Execute进入功能冻结及常态运维，官方Demo保持运行。最终断档诊断未发现需要继续性能开发的实质性执行阻塞；健康检查的包装器进程身份误判已修复。五秒限制继续约束实际交易准入，不作为循环或健康发布 SLA；短暂保护、自然成交待观察及历史SQLite异常自然采证纳入运维。最终运行分布、业务影响及维护检查的真实结果见“最终断档诊断与业务影响”。以下按时间保留既有实施与观测记录。

2026-12-04 UTC 开始联合验收。GitHub 已确认 #370 (`31dd310f`)、#372 (`80642a3a`)、#373 (`33a16087`)、#374 (`69c38092`) 合并，集成基线为 `69c38092f332a5c03993a15f76f4c17e2578d324`。

候选源码已在 `/opt/factorlab/releases/binance-tradfi-joint-69c38092/production-source` 完成四实例精确兼容性核验。首次切换在任何准入及配置写入前，因部署脚本误将注册表绑定与包运行时绑定比较而中止；旧版 Execute 和两个 timer 已恢复。部署脚本改用 DeploymentStore 既有包运行时绑定校验后，四实例准入均已提交；部署证据 JSON 的 Decimal 序列化失败随后修复。19:39:18.373 UTC 已核实四条已提交准入并完成服务切换：Execute 使用联合源码并显式观察 QQQ/SPY；Observer 使用同一源码、execute-health 模式观察 NVDA/QQQ/SPY，保留其历史 state root 和 Mailbox；部署及备份 timer 均已恢复。没有回滚准入或金融状态。停止窗口确认共享投影返回 MARKET_PROJECTION_UNAVAILABLE。生产不是整棵 main，而是既有精确运行时发布叠加本次合并差异，保留生产回移差异和新格式 deployment 状态。

## 发布前生产基线

2026-12-04 19:26:38 UTC，demo-01 为 Ubuntu 24.04.5 LTS / x86_64 / 2 vCPU，物理可见内存 887 MiB，MemAvailable 415 MiB，Swap 已用 617 MiB；根文件系统约 61 GiB、实际可用约 26 GiB。

Execute PID 1032439，自 18:40:43 UTC 持续运行，systemd NRestarts=0，cgroup MemoryCurrent=181,014,528 bytes。Alpaca Paper PID 970130，自 12:00:02 UTC 运行，MemoryCurrent=136,155,136 bytes；TradFi Observer PID 812600，自 2026-12-03 19:21:45 UTC 运行，MemoryCurrent=31,768,576 bytes。cgroup MemoryCurrent 不等于单进程 RSS。

Execute 使用 `/opt/factorlab/releases/binance-order-recovery-c227b062/production-source`，轻量 venv 为 `/opt/factorlab/releases/p10-12-reset-margin/venv`；实际 state root 为 `/var/lib/factorlab-demo/execute-state-reset-20261128`。release 名称不是完整源码 commit 身份。

发布前四实例健康投影均为 RUNNING；联合版本启动后的生产日志已再次记录四者均为 RUNNING，最新该条行情水位为 2026-12-04 19:40:25.924 UTC：

- `p10-12-binance-one-reset-20261128`
- `p10-12-binance-two-reset-20261128`
- `p16-02-short-validation`
- `p16-04-funding-carry`

19:27:56 UTC 附近官方账户恢复投影为 recovered、UNKNOWN=0、无未决 open orders，持仓为 DOGEUSDT 104、XRPUSDT 6.3。钱包 4999.76636616 USDT，NAV 随未实现损益变化；既有累计订单预算消耗为 28 笔 / 165.8208300 USDT，进程启动后 POST=0、DELETE=0。研究归属投影显示资金费 -0.00485451 USDT、手续费 0.03499933 USDT；这不是本轮新交易证据。

## 观察遥测实际缺陷

现场发现仅供观察的 QQQ/SPY book reader 未被执行消费，其 CollectionRequests 队列未在 observe 中 drain。该路径会漏计公共 GET，持续约 1500 次采集后还可能触发 MARKET_TELEMETRY_OVERFLOW。源码已在既有 observe 路径汇总所有活跃读者遥测，不调用 collection.check/receive，不确认或清除采集故障；针对超过队列上限的 1501 次采集增加回归，观察投影与 supervisor 相关 71 项通过（22.04 s）。修复版候选为 `binance-tradfi-joint-69c38092-telemetry`，四实例精确探针全部通过，compute closure 无变化，唯一源码身份变化为 demo_market_collection。19:55:17.048 UTC 已完成四实例单主准入与切换，Execute 与 Observer 使用修复版源码，部署及备份 timer 已恢复；停止窗口再次确认 MARKET_PROJECTION_UNAVAILABLE。

19:57:38.501 UTC 修复版样本已记录 collection bookTicker GET=106、错误为零，总 GET=790，观察读者已进入汇总。四实例均 RUNNING，UNKNOWN=0、open orders 为空，累计预算和 DOGE/XRP 仓位不变，POST=0、DELETE=0。该样本发布时账户/市场年龄为 1.579/1.186 秒，文件年龄为 1.146 秒，采样时两者仍低于五秒；Observer 的 19:57:17 记录仍为 STALE_OR_FUTURE_QUOTE，单次新鲜样本不代表持续可用。FundingRate 182 次全部为 DataQualityError。经生产同一传输层的有界只读复现，BTC/AAVE 历史窗口请求失败，具体为 HTTP 403、118-byte HTML Forbidden 响应，随后被 JSON 解析报告为 invalid response JSON；BTC 最新单条请求成功。进一步对照：limit=1000 的最新页和单日窗口均为同样 403；60 日历史窗口 limit=1 则为 HTTP 200。现有证据指向页面大小相关的上游响应差异，而非历史窗口整体不可用，也不是已确认的 markPrice 数值解析问题。固定 BTC、同一 60 日窗口及生产网络的受控对照中，limit=100 返回 HTTP 200 / 100 条 / 0.247 s，limit=200 返回 HTTP 200 / 180 条 / 0.316 s；未返回可用权重或 Retry-After 头。尚无证据将拒绝具体归因为 WAF 或频率限制。本地修复使用至多 200 条页面：有起始水位向后推进，无起始水位按原数量向前补页，保留总历史要求、顺序和结算身份；22 项采集回归通过（1.89 s），尚未发布。生产实际输入库位于既有 controller.sqlite3：Carry 的 26 个标的各有 187 条 settlement，首尾为 2026-10-03 16:00 / 2026-12-04 16:00 UTC；当前 warmup start/end/cursor 为 2026-10-03 12:00 / 2026-12-04 20:00 / 2026-12-04 20:00 UTC。DOGE 共有 516 条 settlement，最近同为 12-04 16:00。已有数据不能据 403 推断为全量缺失。TODO：核实逐次结算完整性及修复后的增量采集，不重复补齐已完整持久化区间。

此前实际 API 计数漏掉观察读者，不能用它宣称整机公共 GET 已下降。Observer 不再独立 GET，但新增 QQQ/SPY 两秒 book 需求相较旧 Observer 的三十秒采样会增加总 GET；部署后必须以补正后的计数区分去重与新增需求。

## 剩余故障定向核实

剩余故障修复已发布为草稿 PR [#375](https://github.com/Wind-Maker1001/FactorLab/pull/375)，截至归档审计与日志读取修复提交 `19635641`；生产持续新鲜度仍在验证，草稿状态不代表正式结项。本轮首个修复提交为 `413b173b`（观察遥测、无订单计划恢复范围、Funding 小页与失败间隔、账户检查年龄及定向回归）。生产发布在既有补丁源码上精确叠加对应差异，不将 Git commit 名称冒充整棵生产源码身份；实际绑定与源码转移保存在 funding 发布的 runtime-proofs.json / deployment-admissions.json。

持久监控记录明确区分账户与行情新鲜度：20:22:23.968 UTC，行情检查年龄 3.765 s，账户发布年龄 2.846 s，加上 heartbeat 至检查的 2.805 s 后约为 5.651 s，账户新鲜度判定失败，故 execute_healthy=false；进程 active/running、四实例 RUNNING、UNKNOWN=0。20:31:25.591 UTC 同样为行情新鲜而账户超时，账户发布年龄已为 6.770 s。监控旧字段 account_age_seconds 保留发布年龄，而 account_recovered 已按检查年龄判定，造成表面矛盾；本地已统一输出检查年龄，五秒判断不变。同步链路确认账户恢复后仍有 host refresh、研究投影、订单/资金费/bar 收集、owner 调度和发布。后续不停止 Execute 的 45 s / 50 Hz 主线程采样成功：44.98 s 样本权重中，正常调度及其他等待 16.06 s，账户恢复路径 11.22 s，投资组合恢复路径 5.40 s，bar/history 4.12 s，研究/观察 4.12 s，资金费收集 1.14 s，其他 2.92 s。这是主线程栈驻留估计，不是各轮独立耗时，分类具有包含关系选择优先级。底层网络建立连接、TLS 握手及读响应合计约 12.80 s；账户并行 GET 汇合等待约 5.58 s。bar 字段缺失扫描单一路径约 2.64 s，不能将其独自认定为全部延迟来源。同一采样文件进一步归属调用者：原订单身份查询约 4.48 s、账户恢复读集约 3.42 s、资金费同步约 2.14 s、risk_account income 查询约 1.88 s，均为上述栈权重中的调用路径而非新增独立耗时。历史字段 SQL 的只读定向核实显示，26 标的均命中现有 (symbol,interval_seconds,closed_at) 复合主键范围索引，单标的约 0.009–0.046 s；24 标的缺失 quote_volume 行数为零，DOGE/XRP 分别为 15/13 行，尚需结合原采集回执区分是否可补齐。不能据此归因为缺少索引。当前包的 warmup cursor/end 均已到 2026-12-05 00:00 UTC；该水位不等同于新一期资金费已结算或入库。

Funding 窗口逐周期核实覆盖 26 个标的：2026-10-03 12:00 至 12-04 20:00 UTC，每标的 187 条、187 个唯一八小时周期、跨度 187 周期，无周期缺口或周期重复。部分上游原始 settlement 时间为周期边界加 1 ms，严格整点相等比较会误报 21 个缺口；保留原始毫秒与 event_id，不取整、不重写账本。该结果证明此窗口周期覆盖 100%，不需要完整重补。实际 Carry 包 8e0d5f755d8c6698e7869c9f510756a40af21d777efcbbb1d27a965e8bb011e1 的 manifest 已核实上述 26 标的与配置 executable_symbols 完全对应；要求 closed_bar/funding_settlement、1440 小时 warmup、24-bar batch，研究 universe completeness_fraction 仍为 0.99、历史窗口及计算定义未改。修复后的增量采集仍待新进程证据。失败采集此前不推进 funding_due，可能在后续 owner 轮次立即重试；本地改为成功及失败完成后均沿用既有 60 s 间隔，仍传播原异常。小页分页、失败间隔及健康字段相关 78 项回归通过（14.66 s）。候选 binance-tradfi-joint-69c38092-funding 的四实例精确运行时探针全部通过，compute closure 无变化，源码身份变化限于 demo_market_collection 与 demo_cloud_runtime；20:42:07.910 UTC 已完成四实例单主准入与切换，Execute 与 Observer 使用 funding 发布，部署及备份 timer 已恢复；停止窗口确认 MARKET_PROJECTION_UNAVAILABLE。随后有界 journal 观察器未匹配到 JSON 行（OBSERVED_CYCLES=0），但 journal 实际包含多次自然运行和成功/失败结果；该计数是观察器解析失败，不能据此认定维护周期未运行。已转向既有持久 samples.jsonl 提取同一新进程证据。同一新 PID 1069049 的持久监控样本确认，20:43:27、20:44:28、20:45:28 UTC 连续三个自然周期 execute_healthy=true，账户检查年龄分别为 3.599、3.070、3.037 s，行情检查年龄分别为 4.915、4.003、1.541 s。20:46:28 两者分别为 5.754、5.818 s，触发五秒保护；20:47:28 恢复，20:48:28 再次为 9.148、11.708 s 而失败。六次采样均为进程 RUNNING、alive=true、UNKNOWN=0；连续三次成功不消除随后真实的新鲜度失败。最新进程投影已从 20:48:09 的 STALE_ACCOUNT 于 20:48:20 恢复，consecutive_failures=0，POST/DELETE=0。FundingRate 与 premiumIndex 各完成 156 次、错误均为零，最大单次耗时分别为 0.349、0.414 s；这证明小页请求已恢复成功，2026-12-05 01:20:46 UTC 的持久输入核对显示，26 标的发布后各新增 175 条 forecast，最新 observed_at 为 12-04 23:59:22–23:59:38，effective_at 仍为 12-05 00:00；settlement 无发布后新增，最新仍为 12-04 16:00。小页请求及午夜前 forecast 入库已恢复，但尚未跨过午夜结算边界，Funding 输入可用性不能据零 HTTP 错误宣布完成。01:21 UTC 现场进一步确认 Execute MainPID=0、ActiveState/SubState=failed、ExecMainStatus=78、NRestarts=0，最后健康投影为 EXITED，heartbeat=1796428916.2242675；Observer 与 Alpaca 仍 active/running。此时为实际进程退出，不再是运行中五秒 readiness 暂停。进程累计 POST/DELETE 仍为零，既有预算消耗仍为 28 笔 / 165.8208300 USDT，UNKNOWN=0；这些末次投影不能替代退出后的官方账户对账。午夜退出日志仅保存 grid_start_refused / SAFETY_BLOCKED，原入口未保留具体抛出位置。01:23:29 UTC 已对同版本、原状态和原风险授权发起唯一 Execute 恢复，仅本次启动使用临时调用位置诊断，保留原拒绝和退出逻辑；启动命令成功返回，运行时 systemd 覆盖已移除，策略部署 timer 已恢复。恢复后的首个周期已报告 RUNNING、reason=null、GET=292、POST/DELETE=0；其 quote 水位仍为停机前的 1796428896268，不能把该运行周期当作新鲜行情或持续运行验证。01:26:19 UTC 持久输入核对确认，26 标的均已新增且仅新增一条 12-05 00:00 settlement，原始 event_id 为各 symbol:1796428800000；forecast 全部推进至 12-05 08:00，实际 observed_at 为 01:25:01.417–01:25:04.991。Funding 恢复后已跨结算边界增量入库，不需要重补完整历史。新 PID 1131318 同时仍出现 MARKET_COLLECTION_UNAVAILABLE，末次投影为 PAUSED / RECOVERING、UNKNOWN=0、POST/DELETE=0。临时诊断已捕获恢复进程的致命异常类型为 RiskRejected：owner.poll → advance → PortfolioExecutor.run_once → DemoPortfolioAdapter.submit_risk_checked/submit_order → DemoSession.submit_instance_intent/_submit_prepared → TradingController.submit/assess，在 controller 的本地风控判定后、broker.submit_order 前抛出，随后被统一映射为 SAFETY_BLOCKED 并退出。这不是已证明的行情采集异常，也不是交易所拒单。现有实例适配仅将 QUANTITY_FILTER/PRICE_FILTER/MIN_NOTIONAL/UNSUPPORTED_ORDER_TYPE 的 RiskRejected 记录为终态，其余直接传播。01:28:23 UTC 同版本诊断恢复进一步加入仅输出 RiskDecision.reason 的证据，未改变风控准入。第二次诊断已确认 risk_reason=STALE_QUOTE，属于原五秒行情保护在 controller.submit 的最后本地风控阶段触发，而非永久配置或金融归属错误。源码修复让该原因与既有 STALE_RULES 一样转为 DataQualityError，由既有 supervisor 进入暂停/恢复，其他 RiskRejected 仍保留原处理，不吞掉安全错误。定向回归实际推进时钟使报价过期，验证拒绝时无 POST、无新增订单，随后恢复并成功提交；STALE_RULES/STALE_QUOTE 两个用例通过（2.67 s）。supervisor、共享行情及实例 owner 联合回归 64 项通过（28.22 s）；四实例精确运行时探针全部通过，compute closure 无变化，源码身份变化仅为 demo_session。候选发布 binance-tradfi-joint-69c38092-stale-quote 的切换在提交任何新准入前被既有 require_drained 拒绝：冻结事件 bar:75527c7c03f12851ac729bc5499ee8d34789b7548b8c245ae3fedb7d1e526b5b 尚无已提交 decision。未跳过检查、删除事件或修改金融状态；已恢复原版本 Execute 及策略部署/备份 timer，启动命令成功；随后只读核实 Execute PID 1135291 为 active/running，但共享文件仍为旧 EXITED 投影，不能据此宣布恢复。冻结输入归属 p16-04-funding-carry，四实例 pending/activation/outstanding 均为空，另外三实例无未提交冻结输入。后续有界 journal 确认此次启动仍退出 78，入口标签为 SQLITE_CORRUPT_OR_UNAVAILABLE；该汇总标签尚不能证明数据库损坏，01:37:52 UTC 已启动保持原状态语义的 SQLite 错误码及调用位置诊断；随后五分钟有界事件流未捕获终止拒绝，随后核实 PID 1135982 为 active/running，四实例 pending/activation/outstanding 和未提交冻结输入均为空，原 Carry 冻结事件已由原版本处理完成。共享健康文件仍为旧 EXITED/STOPPED 投影，不能据进程存活宣布恢复健康。排空条件已实际改变，重新切换已于 2026-12-05 01:44:23.461 UTC 成功完成：停机锁内四实例排空及绑定检查通过，准入提交并切换至 /opt/factorlab/releases/binance-tradfi-joint-69c38092-stale-quote/production-source，Execute/Observer 使用修复版，策略部署及备份 timer 恢复。停止窗口投影按预期返回 MARKET_PROJECTION_UNAVAILABLE。新进程 PID 1137857、Observer PID 1137871 均 active/running。01:45:27 新进程已发布 RUNNING，四实例 READY、UNKNOWN=0、GET=267、POST/DELETE=0，官方钱包 4999.76541382 USDT，研究账户钱包对账残差为零；last_valid_market_at 仍为启动前 01:43:27.414，不能作为新鲜度通过。启动期证据显示 27 份初始化读取，各自重复账户及元数据请求，累计 endpoint 耗时不等于独立墙钟耗时，后续需区分其启动成本与稳态链路。01:46:09.861 UTC 实际健康文件已推进，heartbeat 为 01:46:07.239，RUNNING、account_recovered=true、UNKNOWN=0、GET=479、POST/DELETE=0；账户发布年龄 0.950 s，加文件年龄 2.622 s 后约 3.571 s，账户检查新鲜度通过；市场发布年龄 4.365 s，加文件年龄后约 6.987 s，市场检查新鲜度仍失败。NVDA/QQQ/SPY 实际 quote 水位均推进至 01:46:05，元数据 acquisition 为 01:45:31.116；Observer 在 01:45:54 仍为 STALE_OR_FUTURE_QUOTE。启动与发布已恢复，但持续五秒新鲜度尚未解决，后续 20 次自然发布事件汇总显示全部 RUNNING、POST/DELETE=0、recovery_attempts=0，行情检查年龄均低于五秒；其中 18 次账户与行情年龄均通过，另两次账户检查年龄为 14.065/13.171 s，而行情为 1.905/0.654 s。普通发布间隔约 3.3–3.8 s，亦有约 7、10、18 s 的长间隔，说明持续问题仍包含账户恢复后同步工作的长轮次，不能由多次正常样本宣布解决。同窗口既有 journal 的相邻发布请求增量两次出现 poll /fapi/v1/order 各 38 次、累计耗时 11.284/10.976 s；同期 last_recovery_seconds 仅约 0.596 s。请求累计值包含并发时不能直接等同墙钟，但此处 PortfolioExecutor._recover_account → _recover → DemoPortfolioAdapter.query_order 是 owner 线程逐条同步读取，已定位为长轮次的具体阻塞来源。另一个轮次有 last_audit_seconds=3.882 s、last_recovery_seconds=2.268 s，证明审计与实时读集亦有独立耗时。Funding 的 26+26 GET 在后台既有四线程池中完成，不将其累计时长当作主线程串行阻塞。正在核实同账户原订单恢复在未完成决策间的重复次数；保留取消终态迟到成交复查，不退回 active-only 过滤。暂时性报价拒绝修复提交为 439a1210。SQLite 汇总拒绝在此次诊断恢复中未复现，具体错误尚未取得；冻结输入恢复及暂时性保护退出修复部署均已完成。TODO：核实修复后的保护暂停/恢复，并继续收敛持续新鲜度。正式结项保持未完成，EXECUTION_RESTORED、NATURAL_EXECUTION_VERIFIED、CONTINUOUS_OPERATION_OBSERVED 仍须分别依据实际执行及运行证据判断。健康 timer 现场确认仍使用 binance-state-storage-31dd310f/maintenance-source；为保留存储维护回移，仅复制该维护源码并补正同一账户年龄字段，不整套换成 Execute 源码。

75 秒、20 Hz 的实际进程调用栈采样共取得 13,236 个线程样本、零采样错误，确认原订单恢复由 owner.poll → advance 进入：同一次推进的 prepare_plan → PortfolioExecutor.create 和随后 run_once 均调用 _recover_account。协议中已有订单进入 adapter.query_order，协议中尚无订单的原身份进入 _require_absent；阻塞包括连接、TLS 及响应读取。不能用瞬时 outbox 为空否定这些实际调用。当前本地候选将每轮原身份 GET 限制为四线程并行，所有归属读取、响应校验、确认和账本写入仍留在 owner 线程，保留取消订单迟到成交复查与官方缺席判定；未删除 create/run_once 的恢复边界。候选的订单适配与 supervisor 回归 63 项通过（14.37 s）；补充官方缺席、身份已存在、读取失败及本地拒绝不发请求的用例后，订单/组合集成回归 63 项通过（6.16 s）。首次该组运行有一项跨进程恢复测试因子进程未继承 src 导入路径失败，设置 PYTHONPATH=src 后通过，未修改产品代码规避该失败。共享执行器、资金分配、会计及 Alpaca 兼容回归 151 项通过（10.99 s），包括串行和批量两条路径下取消订单迟到成交由后续计划恢复。候选 staging 首次因本地 stdin 编码错误在远端 Python 执行前中止；显式 UTF-8 后，严格补丁应用在 adapter 和 portfolio_execution 上拒绝匹配，尚未进入四实例运行时探针。失败仅发生在新候选目录，未停生产或提交准入；只读提取确认生产 adapter 仍按 origClientOrderId 查询，本地基线已有 orderId 选择逻辑；候选为旧生产方法仅增加可选预读响应，不替换其直接读取路径。其余补丁明确以 UTF-8 解码 Git 内容，消除非 ASCII 上下文生成的额外差异；新的 order-reads-v2 候选正在重新 staging 和四实例探针，不启用模糊匹配。order-reads-v2 的四实例精确运行时探针已全部通过，compute closure 均无变化，源码身份变化仅限 adapter、demo_session、demo_portfolio_adapter 和 portfolio_execution。2026-12-05 02:07:39.904 UTC 已完成保留排空/绑定检查的四实例单主准入与切换，Execute/Observer 使用 /opt/factorlab/releases/binance-tradfi-joint-69c38092-order-reads-v2/production-source，既有策略部署/备份 timer 已恢复；停止窗口按预期返回 MARKET_PROJECTION_UNAVAILABLE。修复提交为 46250089；实际发布保留生产 origClientOrderId 直接读取路径，精确增量及源码身份分别存于 adapter-read-delta.patch、merged-delta.patch 和 runtime-proofs.json。切换后有界自然事件流仅取得一次 RUNNING：02:08:54 UTC 检查账户/行情年龄为 3.773/4.805 s，GET=284、POST/DELETE=0、UNKNOWN 恢复状态为 RECOVERED；随后收到 grid_start_refused / SAFETY_BLOCKED，持续运行验证失败，不能据首个新鲜样本结项。02:09:31.335 UTC 已在原状态与授权下恢复唯一 Execute，临时入口仅捕获异常类型、风险原因及调用位置，启动后移除运行时覆盖并恢复部署 timer；后续诊断捕获 SafetyBlocked（非 RiskRejected）：create → _recover_account → 批量 future → network.__call__ 第 172 行。只读核实该生产网络门禁仍要求 symbol + origClientOrderId，批量读取选择 orderId 时在发请求前被拒绝；这是候选兼容缺陷，不是行情过期。已在本地将批量读取统一为归属记录的 symbol + 原 clientOrderId，保持网络门禁不变，定向订单适配与共享执行器回归 105 项通过（8.26 s），client-identity 候选四实例精确探针均通过，compute closure 均不变，源码身份仅 demo_portfolio_adapter 变化；已发起该候选的单主准入与恢复。兼容修复提交为 5e02c1b3。2026-12-05 02:13:34.434 UTC 已完成四实例准入并恢复至 /opt/factorlab/releases/binance-tradfi-joint-69c38092-client-identity/production-source，Execute/Observer 和既有 timers 的切换命令均成功；停止窗口返回 STALE_MARKET_HEARTBEAT。切换后 20 次自然发布均 RUNNING、recovery_attempts=0、POST/DELETE=0，未再触发网络身份门禁退出。首条启动样本账户/行情年龄为 6.507/368.390 s，后续 19 条中 16 条两者均低于五秒，两条账户为 5.119/5.131 s（行情 0.816/1.360 s），另有一条行情为 5.358 s（账户 1.797 s）。这证明进程恢复，但仍有真实五秒 readiness 失败，持续新鲜度未完成；不能将启动旧行情或正常样本计为连续健康。未修改账本或制造订单。02:17:32.914 UTC 只读快照确认新 PID 1146699 持续 RUNNING、UNKNOWN=0、POST/DELETE=0；账户/行情发布年龄 1.487/1.931 s，文件年龄 1.347 s，该次检查两者通过，但 Observer 02:17:35 仍有 STALE_OR_FUTURE_QUOTE。既有同窗口 journal 显示常规 last_recovery_seconds 约 0.57–0.76 s，一次为 1.521 s；scheduled audit 为 3.508 s。38 次原订单 GET 的累计遥测为 3.596 s，现为并行路径，不作为主线程墙钟耗时。长轮次仍有两到三份账户读集；不停止 Execute 的 45 s / 30 Hz 采样取得 12,046 个线程样本、零采样错误，其中主线程 1,349 个；600 个为正常调度等待，104 个落在 _bar_field_request 的 SQL 扫描，研究资金费归属解码 75 个、订单事件扫描 46 个，账户读集汇合等待 92 个。这些为采样驻留而非每轮独立耗时；尚未将任何单项认定为全部剩余延迟。本地候选为已完成且未变化的历史字段窗口增加进程内复用，bar 插入/字段丰富和补齐回执写入时失效，窗口或字段变化重新检查，事务内不复用或记忆扫描结果；不缩短历史、不改变缺失与官方 NO_DATA 语义。历史字段恢复、warmup、缺口/增量采集及 supervisor 首轮回归 120 项通过、1 项因旧测试 fixture 未初始化新增进程内状态而失败；补齐 fixture 后字段恢复与 warmup 65 项通过（8.77 s）。既有事务中断/重启回归保持通过，新增用 SQL trace 证明未变化窗口不再执行扫描且数据/请求变化后重查。四实例精确探针均通过，compute closure 无变化，源码身份仅 demo_instance_host 变化。修复提交为 8230af45；2026-12-05 02:27:10.749 UTC 已完成四实例准入与切换，实际源码为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-field-scan/production-source，Execute/Observer 及既有 timers 均按发布脚本恢复，停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。随后有界窗口取得同一 PID 1150734 的 60 次自然发布，全部 RUNNING、recovery_attempts=0、POST/DELETE=0，无致命退出。首条启动行情年龄 102.452 s；其余 59 条中 56 条账户和行情均通过五秒检查，三条账户年龄 5.562/5.279/5.186 s，行情分别 3.951/1.663/2.113 s。末条检查年龄 1.379/2.178 s，账户恢复耗时 0.575 s；窗口内历史审计耗时曾为 3.436/3.821 s。持续新鲜度仍未完成，剩余失败明确为账户证据年龄而非行情；依赖核对确认 host.step 同时推进部署恢复与实时决策，不能整体移至账户恢复之前；研究 read_facts 亦不等同于原订单及账本恢复。本地新增执行后账户证据边界：沿用真实 observed_at 和 read_started_monotonic 两者的最大年龄，仅当剩余五秒有效期不能覆盖既有 poll_seconds 时，再调用原 session.recover 完整 GET 对账；证据仍新鲜则不增加请求，对账失败沿用原暂停/恢复路径。五秒阈值和执行前恢复均保留；supervisor 定向回归 63 项通过（18.30 s），覆盖源时间与实际采集起点两种年龄、保持原执行前恢复顺序、新鲜时不增加请求、余量不足时完整恢复及失败时不标记 recovered。首轮新增年龄测试误向只读 bridge 属性赋值，2 项 fixture 失败、61 项通过；改为沿用 consumer.bridge 构造后全部通过。此前一次测试命令包含不存在的 test_demo_supervisor.py，未执行测试，已更正为实际文件。候选四实例精确探针全部通过，compute closure 均无变化，源码身份变化仅限 demo_grid_supervisor；2026-12-05 02:46:10.983 UTC 已完成四实例单主准入与切换，实际源码为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-freshness-boundary/production-source，Execute/Observer 及既有部署/备份 timers 已按发布脚本恢复；停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。切换后有界观察取得 PID 1156309 的 60 次自然发布，均 RUNNING、reason=null、recovery_attempts=0、POST/DELETE=0；全部账户检查年龄低于五秒，窗口中账户最大年龄 3.160 s，末条 1.445 s，覆盖历史审计 3.139/3.522 s 的轮次。首条启动行情年龄 99.670 s；其余 59 条中 58 条账户与行情同时通过，另一次行情检查年龄为 5.031 s，账户为 1.416 s（heartbeat=1796438947.6983898，检查=1796438948.0579205）。末条行情检查年龄 2.384 s。账户超时在此窗口未再出现，但仍存在真实行情边界失败；正在提取同窗口采集/发布及 Observer 既有记录，持续新鲜度尚未完成。同窗口既有 Observer journal 共 9 次采样，5 次 market_error=null、4 次 STALE_OR_FUTURE_QUOTE，02:52:12 的后续当前投影亦为过期且 quotes 为空；不能将发布后立即检查的 58/59 通过率等同于消费者可用率。失败发布实际 feed quote 水位为 1796438943108，发布 heartbeat 对该报价年龄约 4.590 s、读取再增加约 0.360 s；已确认该报价本身在发布时接近边界，并非账户失败。随后按 5 次自然 Observer 事件读取共享文件：3 次报价过期、2 次成功；事件发出至诊断读取相差约 0.3–0.5 s，不将诊断读取冒充 Observer 同时刻原始状态。02:55:12 失败事件后文件 heartbeat=1796439307.972355，诊断时文件年龄 4.835 s，发布账户年龄 1.052 s、feed 行情年龄 3.310 s；NVDA/QQQ/SPY 水位分别为 1796439306424/1796439304694/1796439307072。02:56:12 失败事件后文件年龄 4.414 s、发布账户年龄 0.926 s，三报价水位均早于 heartbeat 约 1–1.6 s。证据确认消费者失败包含发布空窗造成的实际老化，刚发布时账户通过并不保证下一轮期间持续通过。现有调度每轮工作后额外等待两秒；历史审计还按原路径串行扫描各标的及五个归档订单。当前版本 45 s / 30 Hz 采样取得 12,585 个线程样本、零错误，主线程 1,349 个样本中 680 个处于轮次结束后的固定等待；另有执行前账户读集等待 92 个、create/run_once 原订单并行恢复各 40 个，以及 risk_account income 网络、研究订单扫描和 bar 处理。样本不是逐轮独立墙钟，也未证明历史审计为该窗口主因。本地进一步修正正常轮次调度为起点到起点的 poll_seconds 周期，扣除恢复、投递和发布耗时，超周期时不额外叠加两秒；异常退避仍完整保留。新增确定性时钟回归覆盖短/长轮次及连续失败退避，调度、strategy/grid supervisor 联合回归 84 项通过（20.43 s），四实例精确运行时核验均通过、compute closure 均不变，源码身份变化仅 demo_supervisor；2026-12-05 03:02:14.128 UTC 已完成 cadence 候选的四实例单主准入与切换，实际源码为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-cadence/production-source；Execute/Observer 与既有 timers 已按脚本恢复，停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。已同时启动自然发布与消费者侧有界观察。消费者窗口取得 5 次记录，前两次仍为切换前 PID 的 EXITED 投影、MARKET_PROJECTION_UNAVAILABLE，属于新进程尚未首次发布的启动期；随后新 PID 1161387 为 RUNNING，3 次读取中两次 STALE_OR_FUTURE_QUOTE、一次成功。03:04:14.854 失败事件后的诊断读取显示文件年龄 5.278 s，发布账户年龄 1.140 s，三个共享报价早于 heartbeat 约 1–1.9 s；正常调度修正尚未消除长轮次发布空窗。随后自然发布窗口完成 60 次，同一 PID 1161387 全部 RUNNING、reason=null、recovery_attempts=0、POST/DELETE=0；首条启动行情年龄 101.003 s，其余 59 条账户及行情全部低于五秒，末条检查年龄 1.639/3.579 s。但相邻发布最大间隔仍达 8.956 s，消费者失败仍真实存在。当前本地候选仅并行化历史审计中原有至多五个归档订单 GET，沿用四线程上限；持久证据在发请求前由 owner 验证，响应消费、保留期判定、迟到成交及最终水位提交仍在 owner 线程。新增并发及线程归属回归，归档审计、增量恢复和分页相关 55 项通过（6.88 s）。同时收敛已采样命中的研究全日志解码：PaperStore.order_events/funding_events 在原 SQL 中按持久化 type 筛选，保留全部匹配历史和原始 rowid 顺序，不再解码无关快照及研究元数据；无新缓存或历史截断。新增混合日志重启及无关元数据不解码回归，组合金融回归 124 项通过（10.34 s），覆盖共享资金、签名仓位、资金费、订单控制、恢复及分页；两项合并候选的四实例精确运行时核验均通过、compute closure 均无变化，源码身份变化仅 recovery 与 trading.storage，保留生产已有存储实现差异；2026-12-05 03:11:55.617 UTC 已完成四实例单主准入与切换，实际源码为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-audit-journal/production-source，Execute/Observer 与既有 timers 已按脚本恢复；停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。已同时启动自然发布和实际 Observer 消费的有界观察。首个消费者窗口包含两条启动期旧 EXITED 投影，不计入稳态通过；新 PID 1164840 的 03:13:26、03:13:56、03:14:26 三次自然 Observer 读取全部成功取得 NVDA/QQQ/SPY，market_error=null、account_fresh=true。随后诊断读取的文件年龄分别为 2.113/1.788/0.017 s；诊断读取不是消费者同一时刻快照。已启动十分钟有界消费者窗口覆盖多个审计周期，仍不据三次成功宣布持续可用。未新增服务、调整审计覆盖或放宽阈值。十分钟实际 Observer 窗口已完成，共 20 次：前六次为计划维护及启动不可用，随后一次为 PAUSED 下报价过期；03:18:57 起的 13 次 RUNNING 消费中，7 次三标的及账户均新鲜，5 次 STALE_OR_FUTURE_QUOTE、1 次 STALE_METADATA，失败时 account_fresh=false。五次报价失败后的诊断文件年龄分别约 8.554/6.253/5.522/6.173/10.734 s；这些后读数不是消费者同时刻快照，但与实际发布空窗一致。03:22:59 的元数据失败须进一步核实 acquisition TTL 与刷新耗时；不能以成功后的恢复掩盖周期性失败。持续新鲜度验收未通过。修复版后续 45 s / 30 Hz 采样取得 12,962 个线程样本、零采样错误，其中主线程 1,349 个；采样器报告最高约 4.93 s 滞后，故不将样本权重换算为精确墙钟。最高单栈 330 样本为 closed_bar → grid_context → risk_snapshot → attribute_funding 解码完整 portfolio_plans；该路径只使用 created_at，却遍历解码全部计划内容。本地已改为从原持久映射中仅解码 created_at，保留全历史、最早时间比较及资金费算法；新增重启后只解码时间戳且覆盖起点仍生效的回归，资金费、共享快照、签名仓位与资金分配回归 46 项通过（4.92 s），尚未部署。另已核实 metadata.observe 仅在 metadata_due 到期后才启动后台刷新，而 projection 同时在该到期点判为过期，故即使请求成功也存在刷新期间不可用窗口；仍须保留 300 s acquisition TTL，不能靠延长有效期消除失败。本地合并候选在原期限前 60 s 启动既有后台刷新，projection 仍使用 acquisition+300 s 原期限；未完成刷新不更新旧证据时间，迟到结果仍按真实 acquisition 判断。新增回归覆盖提前启动、未完成时保留旧期限、到期确实不可用及新状态接替。首轮组合回归 128 项通过、1 项遥测 fixture 失败：该 fixture 将期限设为仅剩 50 s 且未构造后台读取器，现已处于提前刷新区间；改为标准新鲜期限后重跑，129 项全部通过（18.27 s），未改产品逻辑规避。两项候选的四实例合并精确探针全部通过，compute closure 均无变化，源码身份变化仅 capital_funding 与 demo_market_collection；funding-metadata 切换在停机或提交准入前被既有 writer-active 检查拒绝：factorlab-demo-backup.service 仍运行。生产源码未切换，未中断备份；随后事件监听取得该维护的 Deactivated successfully 终止记录；2026-12-05 03:50:34.986 UTC 已通过原 writer-active、四实例排空及绑定检查，完成 funding-metadata 单主准入与切换，实际源码为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-funding-metadata/production-source；Execute/Observer 与既有 timers 已按原脚本恢复，停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。已启动自然发布窗口及十分钟实际消费者窗口，覆盖元数据提前刷新边界；自然发布窗口已完成：同一 PID 1176459 的 60 次发布全部 RUNNING、reason=null、recovery_attempts=0、POST/DELETE=0，账户与行情即时检查均低于五秒，首条亦已新鲜；末条年龄为 1.586/2.703 s，last_recovery_seconds=0.582、last_audit_seconds=2.475。然而最大相邻发布间隔仍为 10.541 s（heartbeat 1796442791.263020 至 1796442801.804349），不能由即时检查全通过认定消费者持续可用。十分钟消费者窗口已完成，共 20 次：前三次为旧 EXITED 或初始元数据尚未发布；其余 17 次中 11 次市场及账户均成功、6 次 STALE_OR_FUTURE_QUOTE，其中末次诊断投影为 PAUSED，五次失败 account_fresh=false、一次 true。metadata acquisition 从 03:52:00.883 推进至 03:56:07.663，早于旧证据 03:57:00.883 到期，窗口无 STALE_METADATA，提前刷新已跨边界生效。报价和账户的持续可用性仍未通过，需继续定位长轮次及保护暂停原因，不能将元数据修复等同于整体完成。随后提取既有日志确认该次自然保护路径为 PAUSED / RECONCILE_REQUIRED、feed_reason=MARKET_COLLECTION_UNAVAILABLE，账户仍 reconciled=true，最后行情水位停在 04:00:02.744；记录中两次 PAUSED 后于 04:00:57.465 恢复 RUNNING，行情推进至 04:00:56.412，期间 POST/DELETE 始终为零。此为自然发生的暂停及恢复证据，不是进程致命退出；尚未由汇总原因确定底层采集失败类型。后续 45 s / 10 Hz 采样取得 4,426 个线程样本、零错误，无滞后警告，主线程 449 样本；正常调度等待最高单栈 87，执行前账户读集等待 46，readiness 中 saved_grid_deployment 查询 36、状态发布同查询 12，decision outstanding 查询 23，另有账户/规则读取及研究 order_events 扫描。该样本不能直接解释先前每一次空窗；正针对实际持久部署绑定查询核实 SQLite 执行计划及单次读取耗时，未删减恢复检查或增加部署。实际 controller.sqlite3 的绑定查询执行计划为 SCAN events，单次只读实测 0.0411 s、命中原绑定；根目录 portfolio 库的首次测量不属于目标库，未据其归因。该耗时不足以独自解释十秒级空窗，不为此新增单项部署。源码进一步确认 grid_context 逐标的调用 symbol_context，规则过期时 DemoSymbolRegistry.observe 会重新读取官方规则及账户，需结合原遥测核实其成本，不能直接延长交易规则有效期。随后既有遥测显示稳态规则 exchangeInfo/leverageBracket 各仅 3 次，并非每轮全标的重复刷新；不能将 27 份初始化规则请求当作稳态成本。后台 bookTicker 1,085 次无 HTTP 错误但最大请求耗时 6.424 s，超过五秒报价保护；这提供真实慢响应证据，尚不能与 04:00 暂停逐请求对应。FundingRate/premiumIndex 各 286 次、零错误，最大 0.577/0.708 s；账户 V2 最大 1.989 s。请求累计时长含并行，不能直接相加为轮次墙钟；当前 round_loop/round_operations 遥测未启用。两分钟 10 Hz 采样取得 12,100 个线程样本、零错误，无滞后警告；主线程 1,199 样本中，正常调度等待最高单栈 270，账户恢复读集等待 167，执行前资金费 income 的响应/连接/TLS 三条栈合计 133，组合风控 income 对应三条栈合计 97，create/run_once 原订单恢复汇合各 29/24。上述为特定栈样本而非各操作完整或逐轮墙钟。为停止依赖采样猜测单轮空窗，本地入口启用已有 RequestCounts.enable_rounds 的有界遥测，不新增服务或任务系统；supervisor 恢复及 cadence 回归 84 项通过（20.04 s），四实例精确探针全部通过，compute closure 均无变化，源码身份变化仅 demo_grid_supervisor；2026-12-05 04:11:24.963 UTC 已完成 round-telemetry 原单主排空、绑定及四实例准入切换，实际源码为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-round-telemetry/production-source；Execute/Observer 与既有 timers 按原流程恢复，停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。已启动六分钟事件驱动窗口，按自然发布读取上一条已完成轮次的有界请求及操作数据；不把上一轮数据冒充当前发布轮次。窗口已完成，共 112 个唯一已完成轮次（111 poll、1 recovery），全部 RUNNING，无 caught_error、轮次 error、HTTP failure 或 throttled。loop_seconds 的 p50/p95/max 为 2.000/3.882/8.037 s，四轮超过五秒：04:12:40 recovery 8.037 s（history_audit 2.540 s）；04:14:15 poll 7.834 s、04:15:16 poll 5.854 s、04:17:17 poll 5.563 s，后三轮无 history_audit，账户单请求最大耗时分别为 2.101/1.739/2.196 s。market_poll p50/p95/max 为 1.219/3.846/7.998 s；正常 scheduling_wait 为 0.712/0.844/0.851 s。91 轮为 9 次账户 GET，另有 21 轮包含更多读集；须区分必要执行及证据刷新，不能按请求数直接删减恢复边界。book_market_to_received p50/p95/max 为 2.439/3.866/4.617 s，book_received_gap 为 1.995/4.035/8.444 s；前者是行情源时间至 owner 消费的年龄，非纯网络 RTT，后者是消费间隔而非五秒准入阈值。稳态慢轮不包含审计，故审计并非全部空窗来源；并发请求累计 RTT 不作为轮次墙钟相加。持续新鲜度仍未通过，下一步定位 market_poll 内账户恢复与行情消费的串行边界。随后 04:22:26–04:31:58 UTC 十分钟实际 Observer 窗口取得 20 次 RUNNING 消费：15 次市场及账户均成功，5 次 STALE_OR_FUTURE_QUOTE，其中两次 account_fresh=false、三次 true，无 STALE_METADATA。04:22:26 失败后诊断读取比事件晚 1.850 s，文件已老化 12.121 s，三个报价年龄约 14.7–15.0 s；04:23:57 失败后文件年龄 2.514 s、三个报价约 5.24–5.60 s；04:27:58 失败后 SPY 报价约 5.70 s，而 NVDA/QQQ 为 3.83/2.18 s，证明失败包含单标的源证据老化。另两次失败后的文件及报价已刷新，不能用后读新快照否定原消费者结果。事件触发读取保留的上一完成轮次并非正在阻塞的轮次：首个长空窗对应的保留轮次仅 2 s，不能据此归因该空窗；既有有界 journal 已提取随后完成的六个超过四秒轮次。首个失败对应 04:22:17.161 开始的一轮，loop=13.033 s、market_poll=12.861 s，无历史审计或错误，包含两份账户读集及三次 income，最慢账户请求 1.578 s，13 次后台 bookTicker 最大仅 0.371 s；不能将并发 RTT 相加解释剩余空窗。04:24:19 与 04:25:20 两轮为 5.991/6.554 s，同样两份账户读集，无审计；04:25:46 审计轮为 4.233 s，其中审计 2.546 s；04:27:00 一轮 4.906 s 含四份账户读集；04:28:18 一轮 4.731 s，账户请求最大 1.933 s。请求数与现有粗粒度操作计时仍不足以定位十三秒轮次的内部等待，原有 120 s/10 Hz 低频 owner 栈采样完成，共 12,072 个线程样本、主线程 1,199，零采样错误，但出现 1.15 s 滞后警告，不折算精确墙钟。主线程最高单栈为调度等待 281、账户读集汇合 164；执行前 Funding income 响应/连接/TLS 三栈合计 111，组合风控 income 对应三栈合计 113；Funding 输入 observe 的逐条事务提交单栈 33，另有同步 Funding 账本事务提交 15。原始路径为 /tmp/factorlab-owner-after-reads-rgf6dpqa/owner.raw，未将此后采样冒充先前十三秒轮次的精确归因。本地针对已命中的逐条 FULL 提交新增 observe_batch：同一采集页在一个既有持久事务内逐条校验与写入，整页提交后才沿原路径推进覆盖，身份冲突回滚全部新增和丰富内容；单条 observe 复用相同校验。不改变 synchronous、原身份、历史窗口及金融定义。新增一次提交后重启可读、重复页幂等、页内冲突回滚新增及丰富的回归，首轮联合回归 44 项通过、两项失败均为已有 Funding 小页修复后的旧断言：仍预期 1000 行页的两次/一次请求，实际 200 行页分别八次/三次且保留全部 1440/441 条。更新请求数、200 行上限与连续分页起点断言后，Carry 历史/运行时恢复联合回归 46 项通过（9.35 s）。另保留空采集页不发起事务，该分支及观察上下文/历史定向回归 12 项通过（0.64 s），funding-pages 候选的四实例精确运行时探针全部通过，compute closure 均无变化，源码身份变化仅 demo_instance_host 与 demo_strategy_context。2026-12-05 04:41:39.457 UTC 已通过原单主排空、绑定及四实例准入，成功切换至 /opt/factorlab/releases/binance-tradfi-joint-69c38092-funding-pages/production-source，Execute/Observer 及既有 timers 按原流程恢复；停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。十分钟自然消费者关联窗口已完成，共 20 次：前三次为切换旧 EXITED 或初始化无报价；其余 17 次中新 PID 1194600 有 9 次市场及账户均新鲜、7 次 STALE_OR_FUTURE_QUOTE（4 次 account_fresh=false、3 次 true），另一次 market_error=null 但 PAUSED、account_fresh=false。失败后诊断文件年龄最高 6.346 s；04:45:40 仅 NVDA 报价约 6.588 s，04:51:41 仅 QQQ 报价约 6.354 s，说明实际失败既包含发布空窗也包含单标的证据老化。04:45:10 失败后文件已经刷新，不能用后读快照否定原结果。04:50:03 开始的已完成轮次仍达 6.359 s；页级事务修复未消除持续新鲜度失败，同一窗口既有 journal 确认自然暂停为 RECONCILE_REQUIRED / feed_reason=STALE_OR_FUTURE_QUOTE，随后恢复。提取九个超过四秒轮次，其中 04:43:20、04:45:20、04:47:21、04:51:21 分别 8.899/8.780/8.643/7.244 s，无审计且所有记录的单请求 RTT 均低于一秒；04:50:23 为 9.761 s，审计占 2.502 s。因此页级提交不是全部瓶颈，慢轮亦不能简单归为交易所慢响应。现有请求 RTT 在 transport 边界计时，不包含全部本地签名/排队与 owner 处理，不能用 RTT 总和推算内部残差。源码中研究 observe 每 60 s 同步运行，和多次慢轮周期接近，但尚无逐轮直接归属，不据周期吻合修改研究计算。本地在已有有界 round operations 内细分 consumer 恢复/历史、Mailbox、共享观察、实例执行及发布前账户恢复的墙钟范围，保留调用顺序和全部业务逻辑，首轮 supervisor/cadence 定向回归 72 项通过、12 项失败均因手工 __new__ 构造的账户恢复 fixture 缺少正常构造函数已有的 RequestCounts；补齐真实遥测对象后 84 项全部通过（20.20 s），未加入运行时缺失属性兜底；owner-timing 候选四实例精确运行时探针全部通过，compute closure 均无变化，源码身份变化仅 demo_grid_supervisor；2026-12-05 04:56:50.639 UTC 已通过原单主排空、绑定检查及四实例运行时准入，成功切换至 /opt/factorlab/releases/binance-tradfi-joint-69c38092-owner-timing/production-source，Execute/Observer 与既有 timers 按原流程恢复，停止窗口返回 MARKET_PROJECTION_UNAVAILABLE。六分钟窗口已完成，取得 78 个唯一轮次（75 RUNNING、3 PAUSED）。04:58:19 一轮 13.059 s，其中 closed_bar_callback 7.817 s、consumer 恢复/历史 1.446 s、实例执行 0.643 s，另含失败后原有 2 s 退避；不能把退避计作业务处理。05:00:14 恢复轮 11.105 s，consumer 恢复/历史 7.022 s，另含 4 s 退避。无错误慢轮 05:01:23 为 7.981 s，其中 consumer 恢复/历史 5.061 s、实例执行 1.185 s、发布前完整账户恢复 1.124 s；05:02:25 为 6.361 s，对应 3.794/1.777/0.596 s。共享观察约 0–0.001 s，非这些轮次的主阻塞。证据已将空窗定位为多阶段累积，并另发现单次闭合 bar 回调显著阻塞；后续应针对恢复/历史内部及 bar 回调处理收敛，不删除账户恢复或原失败退避。03:15:36 UTC 资源快照显示既有 scheduled backup 正在 activating/start，Execute 为 inactive/dead、ExecMainStatus=0，末次投影 EXITED；此段不能计为连续执行，同窗口 journal 确认 03:15:00 既有 backup 启动，03:15:01 systemd 正常停止 Execute、Deactivated successfully，03:16:36 重新启动；该次为计划维护停启，不是致命异常退出，未主动中断备份。完成的六分钟自然发布窗口取得 41 条记录：旧 PID 1164840 为 38 条 RUNNING 和一条 EXITED，新 PID 1166290 为两条 RUNNING；两进程各自首条均含启动旧行情，分别约 107.348/177.328 s。旧进程其余 37 条及新进程第二条账户/行情检查均低于五秒、POST/DELETE=0、recovery_attempts=0。然而旧进程相邻 RUNNING 发布最大间隔仍为 14.369 s（heartbeat 1796440441.067914 至 1796440455.436619），发生在计划停机之前；修复后仍未消除所有长轮次，不能据立即发布样本全部通过认定持续新鲜度完成。Observer 与 Alpaca 仍 active/running，Alpaca PID 970130 未变；MemAvailable 517,640 KiB，demo-01 / arm-01 可用磁盘分别为 26,451,521,536 / 51,215,511,552 bytes，均满足 20 GB 底线。既有异地 Binance/Alpaca 最近成功时间分别为 02:45:44 / 02:55:50 UTC。末次执行投影 UNKNOWN=0、POST/DELETE=0，预算及 DOGE/XRP 仓位未变；这是退出前投影，不替代恢复后的账户对账。

02:34:01 UTC 发布后资源快照：Execute PID 1150734、Observer PID 1150740、Alpaca PID 970130 均 active/running、NRestarts=0，四实例均 RUNNING、UNKNOWN=0、open orders 为空，POST/DELETE=0，原 DOGE 104 / XRP 6.3 及累计预算 28 笔 / 165.8208300 USDT 保持。账户/行情发布年龄 2.790/0.358 s，加文件年龄 1.423 s 后该次检查均通过；Observer 02:33:41 仍报告 STALE_OR_FUTURE_QUOTE，不能据此样本宣布共享观察持续可用。Execute/Observer/Alpaca RSS 为 77,600/13,944/60,124 KiB，VmSwap 为 15,388/10,904/69,400 KiB，MemAvailable 432,100 KiB；该静态换页量不代表当时存在换页 IO。demo-01 / arm-01 可用磁盘 26,611,851,264 / 51,215,564,800 bytes，均满足 20 GB 底线。既有策略部署/备份 timers active/waiting；异地 Binance/Alpaca 最近分别于 01:45:46 / 01:55:12 成功完成，无新增备份或恢复实验。

## 2026-12-05 慢轮内部定位与最小修复建议

本节复用已完成的 78 轮记录及既有栈采样，结合源码只读核实；状态仍为持续新鲜度未通过。以下修复为建议，尚未实施。

### 闭合 bar 回调：已确认报价在同步处理期间失效

04:58:19.721593–04:58:32.781218 UTC 的轮次耗时 13.059 s，market_poll 为 10.193 s，其中 closed_bar_callback 为 7.816918 s；consumer 恢复/历史为 1.446171 s、实例执行为 0.642546 s，另有原失败退避 2.000131 s。该轮最终 PAUSED / STALE_OR_FUTURE_QUOTE。报价源时间为 04:58:21.189，owner 收到时间为 04:58:22.251，接收时源年龄仅 1.062 s。demo_market_feed.py:334–359 先校验整批输入，再同步调用闭合 bar 回调及提交 bar acknowledgement，最后才重新检查同一份报价的年龄。单次回调已超过五秒；按记录的接收年龄与回调时长，持有报价至少老化至约 8.879 s，比五秒界限多约 3.879 s，尚未计入其他处理。因此该轮存在明确的本地消费顺序致过期路径，不需要以 HTTP 慢响应解释。

该轮共有 24 次账户 GET，即三份八端点读集；V2 account 的三个 RTT 为 0.540/0.534/0.794 s。请求记录覆盖整轮，不能将三份读集全部归入回调。源码已确认回调内一个重复获取点：demo_grid_context.py:45 首先 read_facts() 取得权益，capital.py:846–857 随后先读 gateway 账户，再因 margin 未传入而调用 DemoPortfolioAdapter.margin_facts()，后者再次 read_facts(sync_funding=True)。execution.py:245–276 的 gateway.read_account 使用当前 facts 并检查原订单、费用、资金费与本地恢复一致性，本身不是第三份网络账户读集。现有记录没有该回调内部各次读集、归属计算、历史读取及持久提交的独立墙钟，不能把 7.817 s 全部归为重复账户请求。既有栈采样只能证明这些路径曾驻留，不能补成此轮的精确分项。

单快照候选限定为：grid_context 内仅获取一次新的 read_facts(sync_funding=True)，由同一 facts 计算 official_equity，并通过已有 risk_snapshot(margin=...) 参数传入；保留 snapshot 内原 gateway.read_account 和全部 reconciliation、资金费覆盖及归属检查，不使用旧 facts 缓存。下述隔离验证进一步确认，直接传参本身缺少消费时年龄检查，必须在风险计算前后维持原五秒边界，不能将获取成功等同于可安全复用。该受限复用已在本地实现，产品回归结果见下节；生产未切换。

### 恢复/历史阶段：真实慢请求与同步后处理并存

05:01:23.942275–05:01:31.923024 UTC 的无错误轮次耗时 7.980749 s，consumer_recovery_and_history 为 5.061484 s，实例执行为 1.185454 s、发布前完整账户恢复为 1.124395 s，Mailbox 为 0.394745 s，共享观察仅 0.000544 s；market_poll 的 7.934186 s 是包含上述内部工作的外层计时，不能再次相加。该轮 17 次账户 GET 包括两份完整读集与额外 income；第一组 V2 account RTT 达 3.283724 s，第二组为 1.076283 s，symbolConfig 分别为 0.781100/0.736012 s，三次 income 约 0.239–0.243 s。此轮不能沿用此前其他慢轮“所有 RTT 低于一秒”的结论。

consumer 的源码边界（demo_strategy_release.py:450–464）包含原 session.recover，以及 readiness、instance_host.step 所触发的历史/研究工作；5.061 s 不是纯账户网络耗时。V2 的 3.284 s 是整轮内已量化的真实 transport 阻塞，但现有聚合记录没有逐请求开始/结束与该阶段的对应关系，不能断言其全部处于这个阶段，也不能用 5.061−3.284 推导精确本地残差。并发 RTT 同样不能相加。

adapter.py:974–1046 已有 V2 permission 提前并行机制：初次 V3 响应缺 canTrade 时可能追加串行 V2，识别响应形状后 _read_v2_permission_early 会使后续轮次提前发出 V2，且每轮仍获取新权限证据。现有证据未记录该慢轮的 flag 值或 V3/V2 起止关系；不能把 3.284 s 自动解释成尚未并行，也不建议重复新增并行机制。即使并行，该单请求自身也已占 3.284 s。建议先收敛上述已证实的重复读集，保留执行前恢复和发布前必要完整恢复，不以移走或删除 reconciliation 换取速度。

### 尚存阻塞与结项条件

TODO：7.817 s 回调的内部墙钟拆分，以及 5.061 s 恢复/历史中官方恢复与后续历史/研究的精确分界，现有证据仍不足；不得以采样权重或并发 RTT 差值替代。已有证据足以提出上述最小修复，但不足以承诺修复后所有轮次低于五秒。此前 NVDA/QQQ 单标的老化及长发布空窗仍属剩余阻塞。Funding 跨结算边界的真实增量入库证据保持成立，不重新补齐历史。持续新鲜度、自然保护后的稳定恢复与正式结项仍未完成。

## 2026-12-05 单快照复用隔离验证

### 调用边界与安全条件

沿用已记录的 owner-timing 运行时谱系，对当前 grid_context → read_facts → risk_snapshot → DemoPortfolioAdapter → gateway 路径进行源码追踪，并在既有离线 HTTP fixture 中运行原实现。候选仅在仓库外的一次性 harness 内由原函数构造，不修改 FactorLab 源码。现有 NetworkFixture/wired 将 HTTP opener 全部替换为内存响应，并禁止真实 connector；所有数据库均由 pytest tmp_path 创建。没有连接生产、读取真实账户或改变部署。隔离目标为 snapshot 边界，symbol rules 和 native order 映射不纳入对比；保留真实 DemoInstanceOwner、账户组装、资金费持久同步、gateway 一致性及 CapitalPolicy 计算。

原路径先获取权益 facts，risk_snapshot 内 gateway.read_account 再根据当前 facts 和原本地订单/资金费账本进行一致性检查，随后 margin_facts 再获取一份含资金费同步的新 facts。候选先 read_facts(sync_funding=True)，将其同时用于权益和 margin，仍调用 gateway.read_account。read_facts 本身不执行完整订单恢复，也不把新资金费自动回放进 controller；它不能代替 session.recover。只有既有恢复边界已完成、当前 gateway 检查及资金费覆盖/归属均通过，且消费期间事实仍在五秒内，单份 facts 才能服务同一次决策。资金费记录和覆盖仍来自原持久账本接口，不是 AccountFacts.income 的替代填充值。

### 实验结果

比较三个版本：原函数、只做 margin 传参的直接复用、在调用风险计算前后使用原 _require_fresh_account_read 校验的受限复用。最后一版的检查也仅存在于 harness。11 个场景各执行三条路径，共 33 次 context 比较；另复用现有非零持仓、资金费、取消订单及重启恢复集成用例。最终 12 项通过，耗时 3.06 s。

| 场景 | 原路径 | 直接复用 | 受限复用 |
| --- | --- | --- | --- |
| 新鲜、完整且账本已恢复 | 返回 context | 返回完全相同的 context 与完整 risk snapshot | 同左 |
| 获取期间推进六秒 | AccountReadExpired，清除 facts | 同左 | 同左 |
| 官方 positions 缺失 | DataQualityError，清除 facts | 同左 | 同左 |
| 官方 account 读取失败 | DataQualityError，清除 facts | 同左 | 同左 |
| 资金费覆盖缺失 | 不返回 context | 同左 | 同左 |
| 恢复后新增资金费，尚未回放 controller | 不返回 context | 同左，gateway 已判未对齐 | 同左 |
| 原订单一致性索引与本地状态不匹配 | 不返回 context | 同左 | 同左 |
| 获取后、风险计算前推进六秒 | 重新获取 margin 后返回 context | 使用六秒前 facts 返回 context | AccountReadExpired，不返回 context |
| 风险计算完成前推进六秒 | 返回 context | 返回 context | AccountReadExpired，不返回 context |
| 仅源年龄推进六秒 | 重新获取 margin 后返回 context | 返回过期 context | AccountReadExpired |
| 仅 monotonic 获取年龄推进六秒 | 重新获取 margin 后返回 context | 返回过期 context | AccountReadExpired |

新鲜场景对完整 risk snapshot 和 context 做相等比较，不只比较通过/拒绝标记；三版均执行一次 gateway 检查。新增未回放资金费时原路径的 snapshot.reconciled 仍为 true，但策略 complete=false，最终拒绝；两种复用在 gateway 检查时已看到新资金费，snapshot.reconciled=false，亦拒绝。这是检查顺序引起的中间标记差异，不能宣称所有内部字段完全相同，也不能为追求字段一致绕过恢复。该场景必须由原恢复流程回放真实事件，不能将 read_facts(sync_funding=True) 视为完成恢复。

获取失败与不完整的实验均实际触发原异常清理；harness 中风险消费时的过期检查直接抛出异常，未清除已保存的旧 facts，但不返回 context。后续产品实现须保留既有暂停/恢复异常传播，不将旧 facts 当作重试成功证据。现有资金费恢复回归通过，验证非零官方资金费、部分成交、取消与重启后的账本和资金分配；它是原恢复机制证据，不将其冒充候选在真实生产订单上的验证。context 比较阶段全部为 GET，没有 POST/DELETE，也没有改变原订单查询身份或增加 owner。

初次七场景运行 5 项通过、2 项断言失败：一项误预期不完整账户返回 None，实际在组装时即 DataQualityError；另一项误预期原路径在风险入口推进时钟后必拒绝，实际第二次 margin 获取取得新的时间起点并通过。修正实验预期后，九场景通过；最终扩展两个独立时钟过期场景及原资金费恢复用例，12 项全部通过。上述失败均为 harness 预期修正，没有修改产品逻辑。

### 可量化收益与授权边界

新鲜 fixture 中，原路径为两份完整账户读集加一次 income，共 13 GET；两种复用均为一份完整读集加同一次 income，共 7 GET：完整读集减少 50%，该次 context 的 GET 减少 6/13，约 46.2%。删去的六个 GET 分别为 account、positionRisk、positionSide/dual、openOrders、symbolConfig、apiTradingStatus 各一次；没有删减 retained snapshot 的任何端点。fixture 的 V3 自带 canTrade，因此未触发生产响应可能需要的 V2 permission，不能将六次视为生产固定数；在同样需要 V2 的结构下可额外去掉重复的一次权限 GET，但没有以本次 fixture 声称该数量已实测。原资金费同步保留一次。覆盖缺失时原/复用为 14/8 GET，双方仍作两次 income 读取；资金费新增和订单不一致场景为 13/7 GET，均拒绝。获取失败或过期时没有保证减少请求：并行资金费同步可能使复用在失败前多发一次 income，实测 stale 为 1/2 GET，失败或不完整为 6/7 GET。

最终运行的新鲜场景离线墙钟原/直接复用/受限复用为 3.259/2.517/2.112 ms；受限复用相对原路径在这一对样本少 1.147 ms。这是内存 HTTP 与临时 SQLite 的单次执行，不是生产延迟估计或稳定速度排名。可确认的生产结构收益是一份重复完整读集及其本地组装成本，而不是某个 RTT；并发关键路径、资金费同步、后续归属与发布仍会影响总耗时。因此不从 3.284 s V2 RTT、7.817 s 回调或 5.061 s 恢复/历史阶段扣除一个假定固定秒数，也不据此次隔离验证宣布五秒持续新鲜度通过。

结论：同一份新获取、含必要资金费同步、通过原恢复一致性与完整性检查、且在风险计算前后均未过期的官方事实，可以用于同一次决策的权益和风险。仅增加 margin=facts 参数尚不安全。受限复用已按后续窄范围源码授权本地实现，见下节；任何后续运行时准入、部署或切换仍须单独授权，持续新鲜度仍未结项。

### 受限单快照本地实现与产品回归

grid_context 现在只调用一次 read_facts(sync_funding=True)，同一事实对象同时提供权益与 risk_snapshot(margin=...)，在风险聚合前、聚合返回后均调用原 _require_fresh_account_read。原五秒上限及源时间/monotonic 两种检查未改变，gateway.read_account 仍由 risk_snapshot 调用；没有传入替代 account 或跳过原订单、资金费、覆盖、回放与归属检查。AccountReadExpired 原样传播，不捕获后返回旧快照，也不替换为 SafetyBlocked；既有 DataQualityError 暂停/恢复路径保留。没有增加 quote 获取或改变回调顺序。

新增 test_demo_grid_snapshot.py 在真实离线签名 HTTP fixture 中直接执行产品 grid_context，覆盖新鲜、获取过期、positions 缺失、读取失败、资金费覆盖缺失、资金费新增未回放、原订单不一致、风险计算前过期、聚合期间过期，以及独立源时间/monotonic 过期。断言权益与 margin 使用同一获取对象、始终只有一份读集、有效证据执行一次原 gateway 检查及两次年龄检查；过期不返回 context，缺失及失败证据继续清除 facts。补正原 lifecycle 测试 fixture 以提供真实接口要求的时钟及年龄检查，不改原 lifecycle 断言。

产品 11 场景、既有 lifecycle 场景及非零持仓/资金费/取消/重启恢复用例共 13 项通过（2.97 s）；另新增原 supervisor 的 AccountReadExpired 暂停与下一轮恢复回归，1 项通过（0.35 s），确认首次报告 PAUSED / STALE_ACCOUNT、零报价，按原 2 s 退避后先恢复再消费，随后报告 RUNNING。两次运行共 14 项通过，没有产品测试失败。

产品实测新鲜 context 为 7 GET：account、positionRisk、positionSide/dual、openOrders、symbolConfig、apiTradingStatus、income 各一次，相对上节已测原路径 13 GET 减少六次；资金费覆盖缺失为 8 GET，两次 income 保留且拒绝，新增未回放资金费和订单不一致为 7 GET 且拒绝。聚合期间过期也是 7 GET，完成原 gateway 检查后由第二次五秒检查抛出 AccountReadExpired；仅源时间或 monotonic 过期在聚合前即拒绝。获取过期为 2 GET，positions 缺失或读取失败各为 7 GET，全部停止且不回退旧事实。context 回归计数范围内没有 POST/DELETE。重启恢复用例中的交易及取消仅发生于原离线内存交易所，不涉及真实账户。

原订单身份、完整恢复边界、单 owner 与原持久化语义保持不变。收益仍限定为消除一份重复账户读集；没有生产耗时下降或持续五秒新鲜度通过的新证据。TODO：如继续生产验收，运行时准入与部署/切换需另行授权；当前代码仅在现有 worktree 本地修改和隔离回归，未 push、merge、部署、重启或访问真实账户。

## 受限单快照部署审查准备（2026-12-05）

### 精确补丁与适用证据

本地测试基线 HEAD 为 `ee4c4f09b5028090a776dace7503db60d81f9a45`，并非该 commit 的干净检出，也不是已构建生产候选。此次审查的源码增量仅为 demo_grid_context.py 中一次含资金费同步的获取、margin 参数及风险聚合前后两次原年龄检查；没有修改共享 CapitalPolicy、adapter、gateway、交易身份、调度或报价获取。对应 Git blob 身份为：

- `src/factorlab/integrations/binance_futures_trading/demo_grid_context.py`：`7aa8bf902d5e68d33045ca77a46cc3dea77e1299`。
- `tests/integrations/test_demo_grid_context.py`：`ea99362c23c8973ddc479e8fee42fb05fb089ddf`，仅补原 fixture 的时钟和检查接口。
- `tests/integrations/test_demo_grid_snapshot.py`：`92d6149e9d43566b25b1fb475e0d30c4a3fc549f`，新增离线回归，仍为未跟踪文件；将来准备提交时必须显式包含，不能仅导出 git diff 而漏掉。

工作区另有先前 Funding 页级事务、metadata 提前刷新、capital_funding 时间戳解码和 owner 遥测等源码及测试增量，全部保留，不属于本次单快照补丁。此次共享 host diff 仅有此前 observe_batch 改动，没有本次新增调用或改变调用顺序。部署候选必须以经核实的生产补丁谱系为基础精确应用本次单模块增量，禁止整棵工作区替换生产，也禁止将本地 HEAD 当作生产源码身份。

共享调用审查发现 grid_context 同时用于 demo_instance_host.closed_bar 的 orders 决策（约 241 行）和 collect_order_events 的首次订单事件 context（约 417 行）。因此此改动覆盖两类 context 构造，不仅覆盖慢 bar。返回 None 时前者不投递该实例，后者在推进对应事件 cursor 前停止；抛出的 AccountReadExpired 保持 DataQualityError / STALE_ACCOUNT，由原 supervisor 暂停并恢复。已冻结输入的重放仍复用其原输入，不重写 context。demo_research_report 的 portfolio_risk_snapshot 是另一条调用，未改动；共享 risk_snapshot 的默认读取语义及其他 Binance/Alpaca 使用者也未改动。

上述精确本地源码在本轮联合运行 snapshot、lifecycle、完整 test_demo_instance_host 和既有资金费/部分成交/取消/重启恢复用例，23 项通过（8.05 s）。该次包括先前 14 项产品证据，不能将两者累计为独立 37 项。现有 host 测试覆盖原确认路由、阻塞投递后恢复和持久决策恢复；11 场景账户证据测试直接调用真实产品 grid_context，但以空 symbols 隔离 snapshot，native mapping 被 fixture 替换。因此没有将这些结果写成真实生产订单事件或非空全标的延迟证明。此前 33 次原/复用比较为仓库外隔离实验，13→7 GET 的对照来自该实验；本轮产品回归确认保留路径为 7 GET，不重新宣称执行了原路径。当前审查未发现此次精确增量的非预期源码扩散。

### 后续运行时准入条件（本轮不执行）

1. 在批准候选准备后，先只读确认届时实际 source、四实例 package/runtime/allocation 绑定、writer 状态、恢复与冻结输入状态；旧 owner-timing 路径仅是最后记录，不能当作当前现场事实。获取目标模块，严格匹配原上下文后应用单模块补丁，拒绝模糊应用或全树覆盖。若目标已有其他改动，停止并重新审查合并差异。
2. 使用既有精确运行时探针对四个原实例逐一生成候选 runtime-proofs，比较 compute closure、绑定及模块差异；预期源码身份变化仅 demo_grid_context，compute closure 是否受该模块影响必须由探针实测，不预先承诺不变。任何额外模块变化或不兼容 closure 都阻止准入，不能改包或重新初始化策略绕过。
3. 本轮没有 staging、运行时探针、prepare/admit 或配置写入；本地 blob 不是 runtime admission 证明。候选准备与探针若涉及远端文件写入，需要另行授权；真正准入提交、停启和配置切换同样须获得部署授权。后续必须沿用 operator_lock、writer-active、require_drained 及原绑定检查；备份正在运行或冻结输入无已提交 decision 时保持原服务，不中断 writer、不强制排空。
4. 保留恢复先于执行和发布前必要完整恢复。资金费新增但未回放必须继续拒绝，不能为改善可用率把它标为 reconciled；五秒、metadata TTL、原订单 symbol+origClientOrderId、取消订单迟到成交复查及单 owner 均不变。

### 获准切换后的有界只读观察方案

复用现有 journal、RequestCounts 完成轮次、Execute health 和自然 Observer 事件，不启用额外遥测或采样服务。切换前后各提取一段最多十分钟的已有/自然事件记录；切换后窗口预先限定为十五分钟，事件驱动消费，到时结束，不为等待成交或凑通过率延长。将计划维护和初始化旧投影单列。至少覆盖自然的 context 构造及多个资金费/研究周期；没有自然触发则记该场景待观察，不制造交易。若窗口内没有新的资金费结算，仅复用已证明的历史结算与离线回放证据，不声称完成新结算在线验证。

逐条保存消费者实际成功/失败及每标的报价、账户检查年龄；区分发布时间年龄和消费者时刻年龄。完成轮次数据属于上一轮，必须按 started_at 对齐，不能将当前阻塞归给上一轮。比较实际 context 读集次数、income 请求、closed_bar_callback、consumer_recovery_and_history、总轮次及发布间隔，分离有/无 context、审计和恢复轮次；只有能明确归属时才报告每次 context 节省，整轮 GET 不直接等同 context GET。记录原恢复、暂停后恢复、UNKNOWN/未决、原订单身份、资金费覆盖与回放一致性；只读现有证据，不主动发新账户/订单探测或触发策略。聚合 p50/p95/max 和实际失败次数，不以即时发布样本替代持续消费者新鲜度。

停止/升级条件：任何五秒过期或不完整证据仍被用于决策、资金费未回放却通过、身份/归属改变、重复 owner、未决/UNKNOWN 无法按原路径消除、进程致命退出，均立即终止验收并保全原证据，不追加交易或反复重启。普通 STALE_ACCOUNT/STALE_QUOTE 继续按原逻辑暂停和恢复，不放宽阈值；窗口内再出现消费者五秒失败即判持续新鲜度未通过，重复同类故障不再追加诊断循环。此处“停止”指停止验收/后续推广，不授权本轮或观察者自动停服、改配置、回退；运行安全动作按既有机制执行，需人工操作时上报具体原因。

### 回退准备及可执行阻塞

此次无 schema、包、授权或金融状态迁移。部署审批前需保留届时实际旧源码和 runtime-proofs/admissions、原服务入口及配置路径，准备仅撤销 demo_grid_context 增量的反向候选；必须以实际当前状态核验旧代码兼容性及四实例准入，不将“以前运行过”当作回退资格。回退仍经同一单 writer、排空和绑定检查，若新增冻结输入尚未提交，不能强制回退；暂停/恢复沿原路径处理。保留所有新订单、费用、资金费、水位与持久状态，绝不恢复历史数据库覆盖当前账本，复用既有正式备份而不触发大型备份实验。

实际生产基线已于 2026-12-05 05:59–06:00 UTC 只读核实：Execute PID 1200010 active/running，/proc 中选取的 PYTHONPATH 为 /opt/factorlab/releases/binance-tradfi-joint-69c38092-owner-timing/production-source；备份及策略部署 writer 服务当次均 inactive/dead。06:00:21.932661 UTC 保存的 /proc/locks 显示 session.lock inode 1310894 的排他 flock 由 PID 1200010 持有，restore-quarantine 不存在。只读取锁表，没有尝试获取、释放或创建锁；部署锁当前不可取得，既有 Execute 不停。writer/drain 等条件仅是各自读取时点的证据，正式切换仍须在原锁内重新验证。

已下载该实际源码、四个活动实例包及既有 runtime-proofs/admissions，保存在本地隔离目录 D:/Code/FactorLab-local/tradfi-snapshot-review-2rascccr。候选 candidate/ 从下载的 baseline/ 复制，只应用 guarded-snapshot.patch；逐文件 source-manifests.json 确认唯一变化为 demo_grid_context.py。该模块与已审查 worktree 实现的 AST 相同，但保留生产原空行布局，故不能直接用前述 worktree blob 充当候选字节身份。针对这个精确候选的 snapshot、lifecycle 及资金费重启恢复定向回归 14 项通过（2.82 s），输出明确记录候选导入路径；不重复未改 host 全套回归。新鲜 context 仍为 7 GET，过期、缺失、失败及资金费未回放仍拒绝，原暂停/恢复回归通过。

候选共保留 598 个源码文件；唯一变化模块的 SHA-256 从 `77ff045539f9598f9fcbb1c25d97e02636ca6100ffb63578772926229a11d446` 变为 `ce0c6f61bcab605cf920b270f8e46eaced1470749a4fcd988a5a2b62afc79c08`。同一隔离目录已准备仅撤销此增量的 `rollback-guarded-snapshot.patch`，不涉及数据库恢复。

四个活动实例的原绑定、package/allocation 及当前有效 runtime admission 均已只读核对。原 `instance_runtime_bindings` 有意保留历史 runtime 作为回退绑定，不能直接要求其 hash 等于当前运行时；按原 canonical dumps 比较除 runtime 外的绑定，并逐包匹配当前 admission，四者通过。保存的当前有效 runtime 为 `e001717f0d2c97c84571155c122322b0842ea6376ac87e349680783adc40102c`，其 admission 的 previous runtime 为 `9ceb24a576e2c931fdb9adf6f72215ccab794dc4405a3780c2369dcb073b85fc`。证据为本地 `evidence/binding-review.json`、`runtime-proofs.json` 和 `deployment-admissions.json`，没有改写任何绑定。

复用已保存生产探针契约进行本地 source/compute closure 比较：两个 P10 实例各 497 个源码身份、155 个 closure 项，P16 short 为 488/78；三者 baseline 源码身份与保存的生产证明一致，候选包 manifest、非 runtime 绑定和 compute closure 均不变，源码身份仅 demo_grid_context 变化。该模块语义身份从 `1461acf31c68248007c84c5254c79e75d559982c48f82892b47af51604fd2c07` 变为 `05cffd0faa67b5783ca387850065e92e89606fbffebb1fbf05b91e333eab2877`，三者候选 source-runtime 身份为 `b2b317455ed9c8494b9a57ef8135e084fb2945a7fe7fe9b9379d8e2a023ce062`。这些探针省略环境清单部分，只证明本地源码和计算闭包，不能当作完整解释器/依赖运行时准入证明。

Carry 原 Windows 环境因 numpy/pandas 版本不符而拒绝加载；2026-12-05 已在本地 WSL `FactorLab-P8-C03-Debian` 补齐验证。复用现有 CPython 3.13.18 / Clang 23.1.3 基础解释器，新建 `/opt/tradfi-carry-review-2rascccr` 专用 venv，未修改全局 Python 或既有 venv。通过显式 `https://pypi.org/simple`、only-binary、no-cache 安装生产证明的固定版本：numpy 2.3.4、pandas 2.3.3、tzdata/pytz 2026.6、python-dateutil 4.0.0、websockets 16.1.1，pip 26.3；wheel 来源均为 files.pythonhosted.org，下载 URL/哈希见 `evidence/carry-install-report.json`。pip check 为 `No broken requirements found.`。专用 venv 占 155,553,686 bytes；准备前 D: 可用 81,099,542,528 bytes，WSL 文件系统可用 1,017,751,404,544 bytes。

对原 baseline 和未改变的精确 candidate 分别执行保存的完整 boundary_probe，未删减环境清单或绕过依赖/包校验：Carry package `8e0d5f755d8c6698e7869c9f510756a40af21d777efcbbb1d27a965e8bb011e1` 的 baseline binding 与历史证明完全一致，candidate 的非 runtime 绑定和 manifest 不变；两侧 compute closure 均为 119 项，与历史一致。baseline 的 495 个源码身份匹配历史，candidate 唯一源码身份变化仍为 demo_grid_context，转换与前三包相同。至此四包本地源码/closure 比较均通过；未重跑无关产品回归。

两次完整本地探针的解释器及依赖文件清单完全一致，且全部依赖文件证据与保存生产证明完全一致。解释器版本、架构及 executable SHA-256 `318659dbea813cd6c0fc7f5f6b5599611e3138fa9002fb58f8beb19cc3973ecf` 也匹配；完整 stdlib 清单有两个路径差异：`_sysconfigdata__linux_x86_64-linux-gnu.py`、`EXTERNALLY-MANAGED`，故不将本地完整 interpreter proof 写成与生产相同。完整结果见 `evidence/carry-linux-baseline.json`、`carry-linux-candidate.json`，核对摘要见 `carry-linux-review.json`；复现入口为专用 venv 的 `python -I -B /mnt/d/Code/FactorLab-local/tools/tradfi-carry-local-probe.py`。这些是本地匹配依赖环境证据，不是实际部署目标中新候选的准入证明。TODO：获准准备远端候选后，以实际部署解释器重新生成候选完整 runtime proof 并执行原准入比较。

2026-12-05 06:06:01.450935–06:06:06.699331 UTC，以只读事务核对 registry 和实际账户子目录 controller.sqlite3；按原绑定、content_identity 及已提交 decision 语义原地聚合冻结输入，不导出全量 payload：

| 实例 | 匹配绑定的冻结输入 | pending | callbacks | outstanding | 未提交冻结输入 |
| --- | ---: | ---: | ---: | ---: | ---: |
| p10-12-binance-one-reset-20261128 | 69 | 0 | 0 | 0 | 0 |
| p10-12-binance-two-reset-20261128 | 114 | 0 | 0 | 0 | 0 |
| p16-02-short-validation | 2955 | 0 | 0 | 0 | 0 |
| p16-04-funding-carry | 165 | 0 | 0 | 0 | 0 |

共核对 3,303 份冻结输入；结果保存在 `evidence/drain-counts.json`。Execute 持续运行，两库读取并非持有 operator lock 的跨库原子切换，因此这只是当时的排空前提证据，不能替代获准切换时在原锁内重新检查。

回退准备已保留精确 baseline、原绑定和有效 admissions，且本次无 schema/package 迁移；Carry 两侧包绑定、closure 和完整本地依赖证据现已通过。反向补丁在一次性本地模块副本中实测恢复 baseline 原始字节，未触碰状态；Windows Git 默认换行转换曾导致 CRLF 差异，禁用转换后以 `git -c core.autocrlf=false apply` 验证通过，反向补丁本身保存为 LF。该结果证明本地代码级回退和包/依赖兼容性，不替代实际部署环境证明，也不预先证明未来新冻结输入的排空。未来新增的金融状态和冻结输入必须保留，实际代码回退仍需原锁、排空及绑定检查，绝不恢复旧数据库。当前停在本地候选审查：远端候选文件写入/上传或 staging 是下一道批准边界；admit/activate、配置变更、部署及必要停启须另有明确授权，push、merge 亦不在当前授权内。持续新鲜度和原 7.817 s 回调内部残余成本仍未结项，单份账户读集节省不构成固定秒数收益承诺。

### 授权远端隔离暂存验证：前置检查未完成（2026-12-05）

本轮获准仅使用现有主机和独立暂存目录验证精确候选，不含准入、激活、配置变更或服务切换。上传前已逐文件核对本地 candidate 与保存 manifest，目标模块 SHA-256 仍为 `ce0c6f61bcab605cf920b270f8e46eaced1470749a4fcd988a5a2b62afc79c08`。远端前置脚本误用 `factorlab-demo-execute.service` 获取 PID，返回 0，随后读取 `/proc/0/environ` 失败；该错误不能说明实际 Owner 已停止或候选不兼容。后续只读查询实际服务名时，现有授权主机 SSH 返回 `connect to host 85.211.193.242 port 22: Connection timed out`，因此停止，不追加连接重试或扩大入口/权限。

未完成的证据是当前 Owner 的实际服务/PID、部署解释器及源码是否仍匹配保存 baseline、远端可用空间；故没有创建远端暂存目录、上传候选或运行四实例部署解释器探针，也没有新的远端 runtime/回退验证结果。没有改动生产配置、数据库、锁、Owner 或金融状态。本地验证结论保持原样。错误记录保存在本地 `evidence/remote-preflight-error.txt`；复现脚本为 `D:/Code/FactorLab-local/tools/tradfi-snapshot-remote-verify.py`，恢复执行前须先按只读现场查询修正实际服务名，不能直接将本次 PID=0 当作生产事实。TODO：现有 SSH 入口恢复可用后，先完成上述前置核实，再在本轮授权范围内暂存并生成实际部署运行时证明。

### 单次 SSH 重试结果（2026-12-05）

按授权仅对原 demo-01 入口执行一次有界只读检查（ConnectTimeout 15 秒、ConnectionAttempts 1、总时限 60 秒），SSH 成功。现场 systemd 确认真实服务名确为 `factorlab-demo-execute.service`，但 `ActiveState=failed`、`MainPID=0`；ExecStart 保存的前次进程为 PID 1200010，开始于 04:56:50 UTC，停止于 06:06:07 UTC，`code=exited; status=78`。因此此前将 PID=0 归因于“错误服务名”的判断撤销：当前证据是该服务没有有效 MainPID，不是服务名错误。此次查询只匹配 factorlab 服务和 grid supervisor 入口，不据此扩大为整机不存在其他进程的证明，也不从退出码推断原因。

由于有效 Owner PID 前置条件未满足，无法通过当前 Owner 的 /proc 核实实际源码和解释器，按本轮边界停止。没有创建隔离暂存目录或上传候选，没有生成新的部署运行时证明，没有启动/重启/修改服务或其他生产状态。完整只读输出保存在 `evidence/ssh-one-retry.txt`。TODO：由用户决定是否授权调查该服务退出及恢复；本轮暂存/验证授权不包含恢复生产服务。此前空间、源码现场核实和远端四实例运行时验证仍未完成。

### Execute 退出只读因果调查（2026-12-05）

查询原服务 journal，限定 06:05:30–06:06:20 UTC、最多 100 条，取得 19 条服务记录（其中一条长 JSON 被 journal 拆行）。对外证据仅保留状态、异常类别及时间，不复述账户/订单 payload。06:05:59.997262 UTC 最后记录 RUNNING；最后一轮始于 06:06:00.818255，止于 06:06:06.642890，5.824633 s，`interrupted=true`、`error=OperationalError`、`caught_error=null`、wait=0。该轮 11 个已记录请求全部 GET、HTTP 200 且无请求错误；不能据此推断任何未记录请求。consumer_recovery_and_history 为 5.584372 s，不能仅凭接近 SQLite 默认等待时间就认定锁超时。

确认的传播顺序：06:06:06.710028 最终状态 EXITED / POLL_OR_CONSUMER_FAILED；06:06:06.781134 输出 grid_start_refused / SQLITE_CORRUPT_OR_UNAVAILABLE；06:06:07.137202 systemd 记录 exited 78/CONFIG，随后 failed。只读核对远端 demo_market_feed.py、demo_supervisor.py、demo_grid_supervisor.py 三个文件 SHA-256 与保存 baseline 一致。对应代码：demo_market_feed.py:208–212 对通用异常暂停 feed、通知 history_paused 后重抛；demo_supervisor.py:81–91 仅对原指定瞬态异常走恢复退避，SQLite OperationalError 不属于该分支；demo_grid_supervisor.py:1030–1041 在 finally 发布 EXITED；:1055–1056 将 sqlite3.DatabaseError（包含 OperationalError）统一映射 SQLITE_CORRUPT_OR_UNAVAILABLE；:1080–1085 捕获后返回 CONFIG_ERROR。事件名 grid_start_refused 在此是 CLI 顶层统一分类，不表示本次异常发生在启动阶段。

最早可确认的因果异常类别是该轮的 SQLite OperationalError，随后进入原异常传播和 fail-closed 退出路径；没有证据表明本次是五秒 freshness、SafetyBlocked 风险规则、OOM 或 systemd 主动停止触发。已确认的是存储异常导致停止继续运行，不是已确认“数据库损坏”。现有日志未保存异常 message、sqlite_errorcode、traceback 或失败 SQL/数据库路径，故无法区分 SQLITE_BUSY/LOCKED、只读/权限、I/O 或其他 OperationalError，也不能定位首个失败 SQL。此前只读排空事务窗口 06:06:01.450935–06:06:06.699331 与故障轮重叠；该时间关系及约五秒耗时仅构成锁竞争假设，不能据此认定诊断事务导致退出。没有为验证假设重现竞争、运行数据库修复或完整性扫描。

Dot 独立核验于 2026-12-05 06:42:48 UTC（北京时间 14:42:48）通过既有 SSH 确认 demo-01 VM 在线，Execute=failed、MainPID=0、退出码 78、06:06:07 UTC 退出、NRestarts=0；TradFi Observer 进程仍运行，但不代表行情新鲜。该独立结果由 Dot 提供，本轮不重复探测；脱敏证据见同一候选目录 `evidence/dot-independent-status-20261205T064248Z.txt`。

脱敏证据为本地 `evidence/exit-cause-sanitized.json`、`exit-source-hashes.json`；原有 journal 读取输出保留于本次任务输出，不进入公开源码。调查止于报告，没有远端文件/配置/权限/服务/锁/数据库写入，没有重启、恢复交易或上传候选。TODO：后续若需精确锁定根因，必须取得已有的具体 SQLite 错误 message/code 或另行批准离线复现/最小异常诊断；当前不能以统一分类字符串宣称损坏或安全恢复资格。

### 本地隔离 SQLite 合成复现（2026-12-05）

候选审查包根目录及 evidence 中没有数据库副本，未找到本轮可用且带采集/一致性来源证明的生产副本；按授权先用合成样本验证机制，不新抓生产数据库。使用既有 CPython 3.13.18 隔离 venv、SQLite 3.53.1，以及保存的退出同版本 baseline 中真实 PaperStore.transaction 和 CLI 分类函数；源码不改动。临时数据库位于新建 `/var/tmp/tradfi-sqlite-repro-r2jxg_9r`，与云端原件不存在文件连接。脚本在导入产品模块前禁止 socket connect/getaddrinfo 和子进程启动，移除敏感名称环境变量，不加载交易凭据或交易客户端。实验不访问生产数据库。

| 合成数据库文件 | journal | 排空式只读 BEGIN + SELECT 保持 | busy timeout | SQL 阶段及结果 | 耗时 |
| --- | --- | --- | ---: | --- | ---: |
| DELETE-False-5.0.sqlite3 | DELETE | 无 | 5 s | UPDATE 后 COMMIT 成功 | 0.005536 s |
| DELETE-True-5.0.sqlite3 | DELETE | 有 | 5 s | COMMIT 抛 OperationalError，code=5 / SQLITE_BUSY，database is locked | 5.018753 s |
| WAL-True-5.0.sqlite3 | WAL | 有 | 5 s | UPDATE 后 COMMIT 成功 | 0.002457 s |
| DELETE-True-0.2.sqlite3 | DELETE | 有 | 0.2 s | COMMIT 抛 OperationalError，code=5 / SQLITE_BUSY，database is locked | 0.201381 s |

只读连接使用与当时排空脚本一致的 mode=ro、query_only=ON、BEGIN 后 SELECT；写侧使用真实 PaperStore.transaction 的 BEGIN IMMEDIATE / COMMIT / 失败 ROLLBACK。两个失败样本的实际异常交给同版本 run_cli 分类函数，均返回 78 和 grid_start_refused / SQLITE_CORRUPT_OR_UNAVAILABLE，与生产末端分类一致；本实验没有执行 feed/supervisor 整链，不能称完整退出链路已动态复现。失败耗时随 busy timeout 改变、无并发和 WAL 对照成功，支持“rollback journal 下读事务阻止写提交可造成同类退出”的机制。WAL 仅是合成对照，不构成生产 journal 变更建议。

当前未核实生产 journal 模式、具体失败数据库或 SQLite 原始 code/message；合成单库和持续读事务也不等于当时两个生产只读事务的精确调度。因此 SQLITE_BUSY 是本地复现结果，不能回填为生产已确认根因。可复现脚本为 `D:/Code/FactorLab-local/tools/tradfi-sqlite-repro.py`，结构化证据为候选 `evidence/sqlite-synthetic-repro.json`。实验完成即停止；没有云端操作、产品源码修改、联网执行、交易或账本写入。TODO：生产根因仍需已有原始 SQLite 错误证据，或具备来源证明的历史副本及 journal 信息，不能通过制造生产锁竞争补证。

### 14:06 故障轮历史证据排序（2026-12-05，仅本地归档）

复核范围仅为已归档 journal、排空脚本/回执及同版本 baseline，不连接云端，不重跑合成实验。故障轮为北京时间 14:06:00.818255–14:06:06.642890（UTC 06:06）。11 次 GET 在 telemetry 中的记录顺序为：① feed klines；② session positionRisk；③ positionSide/dual；④ v3/account；⑤ income；⑥ openOrders；⑦ symbolConfig；⑧ apiTradingStatus；⑨ v2/account；⑩⑪ feed bookTicker。全部 HTTP 200；账户 GET 并行执行、collection 后台采集可交错，该列表没有逐请求绝对时间，不能将其当作串行调用顺序，更不能将末尾两次 bookTicker 当作恢复完成证明。结构化脱敏提取见 `evidence/sqlite-historical-order.json`。

故障轮只记录 consumer_recovery_and_history=5.584372 s、market_poll=5.824114 s，没有 portfolio_mailbox、shared_market_observation 或 instance_execution 外层阶段；在 worker.before_poll:646–647 内失败的判断最符合现有阶段证据。该 measure 包含整个 ReleaseConsumer.before_poll，不仅是账户 GET，也可能包括内部 host.step，因此不能排除该范围内的实例注册表操作。feed 的 before_delivery 在 klines 后调用恢复；故障尚未进入正常 closed_bar_callback/cursor_commit 路径。

按“符合故障阶段及排空直接共享文件程度”排序（不是概率或根因认定）：

| 顺位 | 数据库及可能 SQL 阶段 | 支持证据 | 反证/尚不能确认 |
| --- | --- | --- | --- |
| 1 | 账户目录 `eb66189ca89a5d1f8253a4e35c66bd12/controller.sqlite3`：恢复/reconcile 的状态与事件写入，BEGIN IMMEDIATE、DML 或 COMMIT | 排空直接读取该文件；gateway.recover 最终调用 controller.reconcile，也可原子导入/重放；真实 PaperStore 默认连接超时未覆盖为特殊值，合成证实读锁可阻止 COMMIT | 生产无失败 SQL/code；SELECT/BEGIN 也可能异常；未证明 journal=DELETE 或发生锁等待 |
| 2 | `strategy-deployment.sqlite3`：ReleaseConsumer/内部 instance_host.step 中绑定、decision/dispatch 等读写阶段 | 排空直接读取该文件；同一 recovery measure 包含 ReleaseConsumer.before_poll，其 legacy-disabled 分支在 session.recover 后仍可 host.step | 无内部 step/SQL 时间戳，不能证明执行到注册表写入；不能把未出现外层 instance_execution 当作内部 step 未运行 |
| 3 | 同账户 `protocol.sqlite3`：Funding coverage/事件、reconciliation 元数据 UPDATE/UPSERT/COMMIT 或读取 | income 和完整账户 GET 已返回；adapter.reconcile/read_facts 的 Funding 和元数据持久化位于恢复路径 | 排空脚本完全未打开 protocol；若错误确为该脚本读锁直接阻塞，不能由其跨文件锁住 protocol，但独立 I/O/权限/其他连接竞争仍可能 |
| 4 | `runtime.sqlite3`、`grid-supervisor.sqlite3` 等控制/授权库：SELECT 或 campaign 状态操作 | 同一 consumer.before_poll 内有 control/ensure_campaign 分支 | 不在排空读取范围，阶段证据较弱；已有 GET 也不能排除后续控制读取失败 |

排空脚本的两连接均 mode=ro、query_only=ON，显式 BEGIN 后依次 SELECT。registry 读取 active、strategy_registry、instance_runtime_bindings、instance_decisions、instance_switches、activation_callbacks、instance_dispatches；controller 仅遍历 demo_instance_inputs，decode/content_identity 在读事务存续期间计算。没有读取 protocol、feed cursor、runtime 或 market-admission 库，没有 DML 或获取 operator lock。回执总窗口为 06:06:01.450935–06:06:06.699331，5.248396 s；BEGIN 为 deferred，实际读锁从各库首个 SELECT 起，两个库首读和释放时间均未记录，不能声称每个锁都持续 5.248396 s。连接上下文在 ended_at 前完成提交/回滚，释放读事务；sqlite connection context manager 不等于 close，不能把连接对象存活等同读锁仍持有。故障轮结束早于排空 ended_at 56.441 ms，故障最终 EXITED 发布晚于它 10.697 ms：仅确认时间重叠，不能据此证明阻塞锁仍在或已释放。

归档没有 PRAGMA journal_mode 回执或合格数据库头部/sidecar 证据。PaperStore 默认不执行切换 journal_mode，research_wal 才显式设 WAL；SQLite journal 模式可由已有文件持久化，源码默认并不能确认历史生产模式。合成 DELETE/WAL 差异不能代替这一缺失事实。

可从现有证据排除/降级的路径：①此次排空直接对 protocol/其他未打开文件加读锁；②故障轮正常 bar callback 后的 cursor ACK 提交作为首发异常（无相应阶段且失败位于恢复范围）；③将已记录 11 次 GET 的 HTTP 错误作为首因；④本地 guarded snapshot 候选导致此次退出（未上传/运行）。不能排除 SELECT/BEGIN/DML/COMMIT 中任一具体 SQLite 阶段、非锁类 OperationalError，或异常传播/清理时二次异常掩盖首发异常。末端分类及约五秒耗时均不证明 SQLITE_BUSY。

历史根因仍未定位。最少缺少：首发 SQLite 异常的数据库角色、SQL 阶段、sqlite_errorcode/errorname 和脱敏 message/原始 traceback；该连接当时 journal_mode、busy_timeout；若要归责排空，还需两库首读/事务释放及故障 SQL 开始/结束的同一单调时钟时间。未来自然故障的最小安全区分方案（仅提案、不实现）：在已有存储事务/错误出口记录角色别名而非账户路径、阶段名而非 SQL 参数、原始错误码和受限脱敏消息、异常链及单调耗时；沿用既有日志，不另开 DB、不执行探测写、不记录凭据或订单 payload。journal/busy_timeout 仅在正常连接已有初始化时各记录一次；任何获准只读诊断记录每库首读/事务释放时间并尽快结束读事务，不在人为持锁状态等待事件。不得捕获后继续交易或改变重试/退出语义；未来 code=BUSY/LOCKED 与提交阶段重叠才支持锁竞争，READONLY/IOERR/CANTOPEN 等按原始码分流，均保留首异常，不能自动恢复或改 WAL。当前仅更新本地报告和脱敏提取，无新实验或生产操作。

### 本地 SQLite 诊断补丁草案及针对性验收（2026-12-05）

所有构建脚本、源码副本、独立补丁和结果均位于 `D:/Code/FactorLab-local/tradfi-snapshot-review-2rascccr/diagnostic-9edip1i_`；原 baseline、既有 candidate 和原工作树产品源码不变。交付 `build-test.py`、`diagnostic-draft.patch`、`source/`、`test-results.json`。构建和测试在既有本地 CPython 3.13.18 隔离环境完成，audit hook 禁止 socket 和子进程，不初始化交易 runtime、不加载凭据、不访问真实数据库。补丁仅在副本扩展 PaperStore.transaction，并在 demo_runtime 的两个既有 PaperStore 构造点传入固定 controller/protocol 角色；其他构造默认 other。

6 个注入式针对性对照通过：正常、BEGIN 失败、BODY 失败、COMMIT 失败、ROLLBACK 二次失败、诊断 sink 失败。测试从原版和副本提取真实 transaction 方法执行，比较 SQL 调用次序、最终抛出异常对象身份、commit/transaction 计数；均一致。正常路径没有诊断输出；失败日志包含固定角色、BEGIN/BODY/COMMIT、原始 SQLite code/name、受限异常类型链和单调耗时，不包含预埋的敏感 message/SQL/路径字符串。COMMIT 首异常 code=5/SQLITE_BUSY、ROLLBACK 二次异常 code=10/SQLITE_IOERR 分别保留，最终仍传播原版会传播的二次异常。诊断 sink 抛 OSError 时未替换原事务异常。同版本 CLI 分类函数单独对照仍返回 78 / SQLITE_CORRUPT_OR_UNAVAILABLE。以上为确定性异常注入验证，不是新一轮真实锁等待实验，不代表完整 feed/supervisor 动态链或生产故障复现。

覆盖缺口：transaction 外直接 db.execute、PaperStore 初始化、其他 SQLite store 不采证；BODY 不能区分 SELECT 与 DML；两处显式角色构造未做完整 runtime 动态集成。正常事务不新增数据库查询、重试或 I/O，但新增内存阶段赋值/分支。重要阻塞：草案故障时同步 print/flush 到 stderr，虽然 sink 抛错不会掩盖原异常，却不能保证 sink 阻塞时不会延长异常传播，且无故障输出延迟上界证据。因此“不得新增阻塞”的严格条件未通过，当前仅为可审阅草案，不能标记为完整验收通过或可部署。TODO：若继续，应先确定复用哪一种既有、有界且不会在故障调用线程等待的诊断出口；不能擅自增加线程、队列、后台服务或更改文件描述符阻塞模式来绕开约束。当前不实现新出口。该缺口与历史生产根因无关，历史根因仍未定位。

### 诊断草案非阻塞输出验收（2026-12-05）

在原隔离 `diagnostic-9edip1i_/source` 上替换同步 stderr：由调用方显式提供已连接本地 AF_UNIX/SOCK_DGRAM socket，每次故障最多一个 <=4096 bytes datagram，以 MSG_DONTWAIT | MSG_NOSIGNAL 发送；未配置、满队列、关闭或其他写失败均直接丢弃，不重试、不等待接收方、不创建线程或等待后台退出，不改变全局 stderr 或 socket 阻塞模式。构造时限制 socket 类型；异常链最多八层，SQLite name/code 有长度/范围限制。正常事务不发送、不增加数据库查询或 I/O。原事务 SQL 顺序、异常传播及 CLI 78 不变；故障发送本身不等待接收方，但普通内存分配、调度及 syscall 不是硬实时上界。

实际针对性结果见 `diagnostic-9edip1i_/nonblocking-test-results.json`：原六项正常、BEGIN/BODY/COMMIT、rollback 二次异常、sink 失败回归全部通过，原版/候选的 SQL 操作顺序、异常对象身份和计数一致。正常收件的故障调用整段耗时 16.872–68.202 微秒（包含事务测试路径与序列化，不等于纯发送耗时）；正常事务 8.817 微秒且无 datagram/stderr 输出。接收方不读时先填满队列（11 个预填 datagram），保持 sender 原阻塞模式不变，连续 100 次异常发送全部丢弃，p50 8.247 微秒、max 16.417 微秒，无等待接收方或额外排空；读回仅见原预填数据。已关闭 sender 的写失败为 16.364 微秒；关闭 receiver 为 12.804 微秒，均保留原事务异常。正常接收检查首发/cleanup code 5/10 分离及敏感字符串不泄漏；同版本 CLI 仍为 78。所有数据是本次本地微基准样本，不承诺生产时延。

更新后的独立 `diagnostic-draft.patch` 与 `test-nonblocking.py` 同目录交付；旧 `build-test.py`/`test-results.json` 仅保留前版同步实现的历史证据，不用于重建新版。验证入口为既有隔离 Python 执行 test-nonblocking.py。测试只使用匿名本地 socketpair 和注入式连接，无 IP 网络、凭据、实际数据库或云端操作。

原同步 stderr 的接收方阻塞问题在传输层已解决，但端到端采集仍有明确缺口：demo_runtime 只传角色，尚未向 PaperStore 传入诊断 socket，默认无 sink 时静默丢弃；本轮不新增接收进程、服务或生产接线。需另行确定既有消费者如何提供此 socket，不能称现有启动入口已经能收集诊断。覆盖仍仅 PaperStore.transaction，BODY 不识别单条 SQL 种类，完整 supervisor 不在动态测试范围。丢弃是保留原退出时序的显式取舍，无送达保证、无失败重试或额外丢弃计数 I/O。历史生产根因结论不变，仍未定位。

### 本地启动入口与诊断接收闭环（2026-12-05）

本节更新上一节“demo_runtime 尚未传入 socket”的状态：隔离诊断副本现通过可选环境变量 `FACTORLAB_SQLITE_DIAGNOSTIC_FD` 接收显式继承的已连接本地 datagram 描述符，复制该描述符并由现有 ExitStack 管理生命周期；open_grid_session 的 protocol/controller PaperStore 构造均传入同一个 sink 和各自固定角色。默认未配置时关闭；无效值、缺失描述符、错误 socket 类型或不可用接收端不改变原启动/异常退出路径。每次故障仍仅一次有界非阻塞发送；无接收确认、重试、线程或退出等待。接收端仅为短生命周期本地测试父进程，不新增常驻服务，也未安装服务侧描述符提供配置。

实际证据为 `diagnostic-9edip1i_/test-startup.py`、`startup-test-results.json` 和 `startup-receipts.json`；独立 `diagnostic-draft.patch` 已包含本次接线。七个独立 CPython 子进程均实际退出 78，stdout 均为原 CLI 的 grid_start_refused / SQLITE_CORRUPT_OR_UNAVAILABLE，stderr 为空，而非仅断言分类函数返回值：

| 场景 | OS 退出码 | 收到诊断数 | 子进程墙钟秒 |
| --- | ---: | ---: | ---: |
| 默认关闭 | 78 | 0 | 1.860117 |
| 正常接收 | 78 | 1 | 1.669373 |
| 接收端饱和且退出前不读 | 78 | 0 | 1.579593 |
| 接收端关闭 | 78 | 0 | 1.721288 |
| 描述符不存在 | 78 | 0 | 1.741172 |
| 配置值无效 | 78 | 0 | 1.676043 |
| 错误 socket 类型（stream） | 78 | 0 | 1.790861 |

饱和场景先填入 11 个 datagram，子进程退出后才读取，读回仅有预填数据，故障诊断按设计丢弃。正常接收得到一条 controller / BODY / OperationalError / SQLITE_ERROR 诊断；不含合成表名、数据库位置或异常消息。墙钟包含解释器启动和模块导入，不是纯发送耗时；此前传输层六项回归及饱和微基准继续有效，本次未重复运行未受影响的矩阵。

真实与模拟边界：子进程实际执行诊断副本的 cli.main 参数解析、run_cli 分类及操作系统退出，调用实际 demo_runtime 描述符接入 helper 和实际 PaperStore，在内存 SQLite 中触发合成 SQL 错误；cli.run 被离线启动夹具替代。完整 open_grid_session、凭据、行情、账户与 supervisor 初始化没有动态执行，两处实际 session 构造接线属于补丁覆盖而非该子进程的动态覆盖。本轮通过的是允许离线夹具的本地入口—脱敏接收—真实退出闭环，不是完整生产启动验证。采证范围仍仅 PaperStore.transaction，未覆盖初始化、事务外 SQL 或其他 store；历史线上故障原因仍未定位。

### 服务启动侧诊断通道候选（2026-12-05）

核对仓库现有 `deploy/systemd/factorlab-demo-execute.service`：Type=simple，ExecStart 直接调用 venv 的 factorlab-demo grid-supervisor start --execute，RestartPreventExitStatus=78，允许 AF_UNIX，未另配 SQLite 接收器。既有 `tools/ci/demo_execute_systemd.py` 提供离线 systemd 验收先例。本候选复用 journald 原生 datagram 接口，不添加日志服务或常驻进程：`service-diagnostic.py` 仅在开关为 1 时作为同一服务内父包装器，创建 socketpair、继承发送 FD 给原启动命令，接收诊断后以 MSG_DONTWAIT | MSG_NOSIGNAL 转交 journal socket。每次唤醒至多处理 64 条；子进程退出后只做这次有界处理，以 pidfd 取得原退出状态，不等待接收确认或后台退出。关闭时直接 exec 原命令。stdout/stderr 保持原样；没有新增磁盘日志写入路径。

交付在原 `diagnostic-9edip1i_`：service-diagnostic.py、service-diagnostic.conf、service-side.patch、test-service.py、service-test-results.json、service-receipt.json。drop-in 默认 FACTORLAB_SQLITE_DIAGNOSTIC_ENABLE=0；开启值为 1。独立 service-side.patch 包含包装器及 unit override，须与原 diagnostic-draft.patch 配套。回退为移除该专用 override，恢复原 ExecStart；关闭开关则保留包装器但直接 exec 原入口。候选未安装到服务路径。

隔离 Linux CPython 3.13.18、WSL2 kernel 6.6.87.2 实测四个真实包装器/启动子进程：默认关闭、正常接收、接收端不存在、接收端饱和，均实际退出 78，stdout 保留原 CLI 分类，stderr 为空。依次墙钟 2.147166、1.719290、2.302354、2.385337 秒，含启动与导入。成功接收一条 journal 原生格式消息并保存脱敏 JSON，角色 controller、阶段 BODY、SQLite_ERROR；合成表名及数据库位置未进入消息。饱和场景接收端不读直到进程退出，预填 513 条，最终只读回预填内容，诊断丢弃且仍退出 78。首轮夹具因发送端自身缓冲限制未能证明接收队列饱和、断言失败；增大发送缓冲后以实际队列饱和完成该项。既有事务六项及入口七项结果保留，未重复执行。

上述四项通过 subprocess 运行而非 systemd。真实部分包括包装器、FD 继承、CLI main/run_cli、runtime helper、内存 PaperStore SQL 故障及接收端保存；cli.run 仍为离线夹具，接收端为临时 UNIX datagram socket，非真实 journald。完整 session、凭据、行情、账户和交易均未执行。上线条件包括目标 Linux 的 pidfd 支持、实际部署 ExecStart/解释器路径适配、服务沙箱内 journal socket 可达及 journal 保留策略；实际部署须配套 runtime/storage 补丁。journal 缺失或过载按设计丢弃，不能承诺故障证据送达。测试环境 PID1 为 systemd，版本 257 (257.13-1~deb13u1)。

补充真实 systemd 启动证据：`test-unit.py` 通过本地 systemd-run --wait --pipe --collect 创建唯一命名 transient unit，Type=exec、Restart=no、RuntimeMaxSec=15。配置开启后，实际执行同一包装器和离线启动入口，临时接收端收到并保存 `unit-receipt.json`；`unit-test-results.json` 保存 manager 输出：Finished with result: exit-code；Main processes terminated with: code=exited, status=78/CONFIG；Service runtime: 2.650s。systemd-run 本身返回 78。此项确实经 systemd 257 启动，不是仅在 systemd 主机上调用 subprocess；无持久 unit 安装或既有服务重启。使用临时接收 socket 而非真实 journald，且未复刻生产 unit 的凭据和全部沙箱配置；保留此前所述上线条件与离线 cli.run 边界。

### 真实 journald 查询闭环（2026-12-05）

本轮仅使用本机隔离 Linux，systemd 257 (257.13-1~deb13u1)、CPython 3.13.18。新增 `diagnostic-9edip1i_/test-journal.py`，结果保存在 `journal-test-results.json`。真实 systemd-run 临时 unit → 包装器 → 实际 CLI main/run_cli → 离线 cli.run 内存 SQLite 故障 → 原生 journald → journalctl 查询。每项使用唯一 unit 名，以可信 `_SYSTEMD_UNIT` 和 `SYSLOG_IDENTIFIER=factorlab-sqlite` 双过滤，journalctl --sync 后查询并保存脱敏字段和 cursor；没有查询其他服务的日志。

首轮真实接收发现此前临时 socket 夹具未识别的协议错误：最后 MESSAGE 字段缺少换行，journald 记录来源但遗漏 MESSAGE，测试 KeyError 失败。已在 service-diagnostic.py 补足原生消息末尾换行，并更新 service-side.patch；原结果保留为历史证据，不能再把原临时 socket 收件等同于有效 journald MESSAGE。

修正后的实测：开启项唯一标识 `sqlite-journal-enabled-9fb7ceded3f54a2594f964f666201567.service`，journalctl 恰好查询到一条完整诊断，event=sqlite_transaction_failure、role=controller、phase=BODY、primary=[OperationalError/code 1/SQLITE_ERROR]、cleanup=[]、cleanup_phase=null；严格核对字段集合及单调耗时，拒绝合成表名、:memory:、SELECT、SECRET、credential 字符串。systemd 明确报告 status=78/CONFIG，runtime 1.816s。默认配置值 0 项 `sqlite-journal-off-57cf411dd5ce48d9b06927c4638b27cf.service`，诊断记录 0、退出 78、runtime 1.944s。不可达项 `sqlite-journal-unreachable-c7881e9ebc3d4b7188425a651d69735b.service`，通过不存在的本地接收 socket 路径验证，诊断记录 0、退出 78、runtime 1.681s。每项 Restart=no、RuntimeMaxSec=15；均已结束并 collect，无持久 unit。此处 runtime 不是发送调用的硬实时上界。

沙箱核对基于仓库 unit 本地材料：本次临时 unit 实际带入 UMask=0077、NoNewPrivileges、ProtectSystem=strict、ProtectHome、PrivateTmp、PrivateDevices、ProtectKernelTunables、ProtectKernelModules、ProtectControlGroups、RestrictSUIDSGID 和 RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6，开启项仍可写入真实 journal。没有加载生产 User/Group、LoadCredential、状态目录挂载或 WorkingDirectory，因此这些身份/路径组合仍待部署环境确认；本机 root 身份的可达性不证明生产服务身份的权限。

发布路径仅用已归档材料核对：readonly-state.json 的 source 为 `/opt/factorlab/releases/binance-tradfi-joint-69c38092-owner-timing/production-source`，既有解释器证据指向 `/opt/factorlab/releases/p10-12-reset-margin/venv/bin/python`。仓库 unit 和当前 service-side.patch 使用 `/opt/factorlab/venv/bin/...`，本地材料未证明该路径与归档解释器及源码绑定相同。故该 override 是路径待适配候选，不能原样认定适用于目标发布；上线前须固定对应发布的包装器、解释器、原启动命令和源码绑定，并验证服务身份及 journal 保留策略。

接收端重启后的留存未验证：本轮使用宿主默认 journald，重启它会涉及全局接收服务，故未执行，也未修改全局 journald 或重启系统。已证明的是服务结束后可通过真实 journalctl 查到记录，不等同于 receiver restart 或 reboot 持久化。cli.run 仍是明确标注的离线夹具，未执行完整 open_grid_session 或任何凭据、行情、账户、交易调用。既有测试结果保留；此次只修改 journal 帧尾，未重跑不受影响的事务矩阵。回退仍为移除专用 override 恢复原 ExecStart，或将开关设为 0 直接 exec 原命令；候选从未安装到生产。

### 本地发布适配清单与独立 journal 接收端重启留存（2026-12-05）

本轮仅核对已有本地材料。最小适配清单如下，均不表示生产已适配：

| 项目 | 本地可证 | 适配前待证/动作 |
| --- | --- | --- |
| 解释器 | evidence/ssh-one-retry.txt 保存 `/opt/factorlab/releases/p10-12-reset-margin/venv/bin/python`；runtime-proofs.json 保存 executable 摘要 318659dbea813cd6c0fc7f5f6b5599611e3138fa9002fb58f8beb19cc3973ecf | 不能将该摘要与当前 `/opt/factorlab/venv` 自动等同；最终 override 使用已确认发布解释器 |
| 源码 | evidence/readonly-state.json 的归档 source 为 `/opt/factorlab/releases/binance-tradfi-joint-69c38092-owner-timing/production-source` | 包装器及 runtime/storage 诊断补丁须进入同一已确认源码发布；保留原命令、模块查找及源码绑定，不能仅替换 Python 路径 |
| 身份及目录 | 仓库 unit 指定 User/Group=factorlab-demo、WorkingDirectory=/opt/factorlab、状态根 /var/lib/factorlab-demo | 未取得生产 effective unit/UID/GID/全部 drop-in 的归档证明；不能把仓库声明当生产运行事实，须确认服务身份的代码可读性和 journal 可达性 |
| 沙箱 | 仓库 unit 声明 ProtectSystem=strict、ProtectHome、PrivateTmp/Devices、内核保护、NoNewPrivileges、RestrictSUIDSGID、允许 AF_UNIX/INET/INET6、ReadWritePaths=/var/lib/factorlab-demo、UMask=0077；上一轮已在本地临时 unit 验证硬化子集写 journal | 生产身份、LoadCredential、RequiresMountsFor、ReadWritePaths 与实际发布路径组合尚未实测；本轮不读凭据 |
| 退出及开关 | 原 unit RestartPreventExitStatus=78；候选默认 ENABLE=0，开启后本地实际退出 78 | 不改变 restart/stop 策略，不新增 LogNamespace 到生产；当前 service-side.patch 的泛化路径仍需适配 |

可回退步骤（仅方案，未执行生产操作）：先保存生效 unit/drop-in 及原 ExecStart 的精确内容；将候选包装器与 runtime/storage 补丁放入独立发布，保留原发布不覆盖；专用 override 初始关闭，仅修改 ExecStart 和显式开关，不重写身份/凭据/沙箱。启用只能安排在另行授权的切换内。关闭采证为将 ENABLE 设回 0，包装器直接 exec 原命令；完整回退则移除本候选专用 override、恢复保存的原 ExecStart/源码绑定，在授权窗口 reload/切换。不要用删除其他 drop-in、覆盖账户数据库或恢复金融状态来回退。由于原 ExecStart 与候选发布路径尚未绑定确认，不生成冒充可直接上线的绝对路径 override。

隔离 Linux 存在 systemd-journald@.service/.socket 原生模板，支持独立 namespace；未修改全局配置，未重启默认 journald。新增 test-namespace.py，首轮因 namespace 记录没有 `_SYSTEMD_UNIT` 元数据，按 unit 过滤得到零条而失败（namespace-first-attempt.json 保留）。检查仅该唯一 namespace 的 factorlab-sqlite 消息后，改为唯一 namespace + identifier 归属，不伪造 unit 元数据。

最终实测 namespace=`sqlite-retention-0b231e722e284b14a2126aa3bfa303db`；真实 systemd 临时 fixture 使用 LogNamespace 将 journal socket 隔离到该接收端，运行原包装器和离线内存 SQLite 夹具，systemd 返回 78/CONFIG、runtime 1.928s。journalctl --namespace 同步后恰好查得一条脱敏 controller/BODY/OperationalError/code 1/SQLITE_ERROR 记录。仅重启 systemd-journald@该唯一namespace.service，PID 215→230，重启后再次查询，完整安全字段与 journal cursor 前后一致。证据见 namespace-test-results.json。测试模板版本沿用本机 systemd 257 (257.13-1~deb13u1)，Python 3.13.18。临时 fixture 已结束，专用接收 service/socket/varlink socket 停止，cleanup=0；唯一 namespace 的日志保留用于本地证据，无新常驻服务。

此结果证明同机独立 namespace 接收进程重启后的已同步记录留存，不证明重启系统、断电留存、生产 journal 保留策略或生产有效身份；该 namespace 的 unit_metadata=null 已如实记录。默认 journald、全局配置、生产和交易均未触碰。此次不改候选产品代码或重跑既有不受影响矩阵。

### 上线前单次生产只读元数据核对（2026-12-05 08:20:03 UTC）

经既有 demo-01 SSH 入口仅一次查询，BatchMode/StrictHostKeyChecking、连接超时 15 秒、整体超时 45 秒；使用普通 azureuser 执行系统 Python 标准库和 systemctl show/stat，无 sudo、无提权、无重试。采证时间由远端记录为 2026-12-05T08:20:03.176693+00:00（北京时间 16:20:03）。本地脚本 production-readonly-check.py、结果 production-readonly-results.json 均在原 diagnostic-9edip1i_；SSH 返回 0。未读环境、凭据、账户、交易、账本或 SQLite，未执行服务变更。

逐项结论：

- 已证有效 unit 为 factorlab-demo-execute.service，loaded/failed/failed，MainPID=0。没有当前运行进程，因此实际运行 UID/GID、进程 exe/cwd 和当前加载源码不能取得；不能将有效配置冒充当前进程状态。
- 已证有效 ExecStart executable 为 `/opt/factorlab/releases/p10-12-reset-margin/venv/bin/python`；stat 实际解析到 `/opt/factorlab/python/cpython-3.13.18-linux-x86_64-gnu/bin/python3.13`，owner UID/GID 0/0，mode 0755。脱敏命令只保留路径及固定操作 token，识别到 start、--execute；没有保存原始 argv，完整模块/启动形式仍未证，不能据此自动生成替换 ExecStart。
- 实际发布源码路径仍未证：有效命令的允许路径提取仅取得解释器，没有源码路径；本轮禁止读取环境，且无 MainPID。此前归档 owner-timing/production-source 仍仅历史证据，不升级为实时绑定。
- 已证有效 User/Group=factorlab-demo/factorlab-demo，DynamicUser=no；WorkingDirectory=/opt/factorlab，RootDirectory 为空；这是有效 unit 配置，不是存活进程身份。FragmentPath=/etc/systemd/system/factorlab-demo-execute.service，存在多项有效 drop-in；只保存其路径元数据，未读内容，不能假设仓库模板可覆盖全部生效配置。
- 已证有效沙箱：UMask=0077，NoNewPrivileges=yes，ProtectSystem=strict，ProtectHome=yes，PrivateTmp=yes，PrivateDevices=yes，ProtectKernelTunables/Modules/ControlGroups=yes，RestrictSUIDSGID=yes，RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX，ReadWritePaths=/var/lib/factorlab-demo。RestartPreventExitStatus=78。
- 已证 StandardOutput=journal、StandardError=inherit、LogNamespace 为空；默认接收路径 `/run/systemd/journal/socket` 存在且为 socket，UID/GID 0/0、mode 0666。仅元数据，不向生产 socket 发送探测；服务沙箱内真实发送、父目录/安全策略权限、生产 journald 持久化及限流仍未证。此前本地 journal 及 namespace 测试不替代这些生产条件。

适配/回退清单据此收紧：本地候选可绑定上述已证解释器路径，但完整 ExecStart 与实际源码绑定缺失，故不生成可执行的生产替换 override。当前 service-side.patch 中 `/opt/factorlab/venv/bin/...` 仍是模板，禁止原样当生产适配使用。继续前须取得不含环境/凭据的精确原启动模块形式与发布源码绑定，保留全部现有 drop-in、身份、目录和沙箱。未来只增加专用 override，初始开关关闭；回退关闭开关仅停止采证，完整回退须移除专用 override 并恢复事先保存的精确 ExecStart/发布绑定，不触碰其他 drop-in 或金融状态。本轮不应用、不 reload、不启动/重启任何生产服务；生产适配仍明确阻塞在源码绑定和完整启动形式证据不足。

### 最终交付：启动结构补证与本地适配验收（2026-12-05）

单次普通用户生产只读补证时间为远端 2026-12-05T08:23:33.552609+00:00。production-structure-check.py 经既有 SSH 执行一次有界 systemctl ExecStart 查询，未提权、未执行或导入应用、未读环境/凭据/业务状态。production-structure-results.json 保存 SSH/query 返回 0。确认原入口结构为 `/opt/factorlab/releases/p10-12-reset-margin/venv/bin/python -m factorlab.integrations.binance_futures_trading.demo_grid_supervisor start --execute`，另有三个 argv 元素经 allowlist 输出为 withheld。故仅上述结构已证，不能丢弃未知 argv 拼成假完整命令。

本次命令采用 -m 而非脚本，未取得可静态分析的启动脚本；查询没有取得源码绑定、包定位或源码指纹。模块名不证明导入位置；禁止读取环境且没有明确的可定位包路径，因此停止远端扩展、不重试，不执行应用找位置。归档源码路径不冒充实时证据。剩余确切缺项为实际源码/包文件定位及指纹、其与解释器的绑定、三个未披露 argv 的无损保留方法；此前有效身份与沙箱实时证据仍适用其采证时刻，不新增运行状态推断。

交付 `release-adaptation.conf.in` 为显式 NON-DEPLOYABLE 模板：绑定已证解释器及模块，包装器发布路径和原剩余 argv 使用未解析 token，默认关闭。不得将旧 service-side.patch 的泛化路径或本模板直接部署，不猜测占位符。最终替换须保留完整原 argv、原模块查找绑定和现有所有身份/沙箱/drop-in，不可仅替换解释器。现有 diagnostics runtime/storage 独立补丁、包装器补丁和历史验收均保留。

回退清单：应用前保存精确原 ExecStart、源码绑定和本候选专用 override；关闭 ENABLE=0 只停止采证，仍保留原启动参数；完整回退移除仅本候选专用 override、恢复精确原入口及源码绑定。不得删除其他 drop-in、覆盖原发布或业务状态。本轮不生成伪完整的上线命令，也不在生产应用/reload/启动/重启。风险仍为缺失 argv/源码绑定、生产身份下 journal 实际发送及生产留存策略未验证；默认无损关闭和日志尽力丢弃不能弥补发布绑定缺证。

最终本地验收 test-final.py / final-local-results.json 实际通过：开关未设置、显式 0 两种关闭路径，逐元素核对含空字符串、空格、引号、字面 $HOME 的 argv 与直接原入口完全一致，均真实退出 78；移除包装器的 rollback-direct 亦 argv 一致、退出 78。随后重跑受交付影响的真实 systemd/journald 闭环：开启 unit sqlite-journal-enabled-00fecda312624203ae10772d89ec5403.service，journalctl 查询一条允许字段诊断且无敏感哨兵，退出 78/CONFIG、runtime 2.744s；关闭与不可达各零条诊断、退出 78，runtime 2.405s/1.774s。历史 journal 结果另存 journal-test-results-before-final.json，未覆盖丢失。该实际回退测试验证包装器移除后的进程入口/参数，不冒充生产 unit reload 验收。完整源码/剩余 argv 绑定缺证仍阻塞可部署配置，本轮其他独立可做工作已完成；不继续远端探测。

### 已授权诊断发布与实际启动（2026-12-05 08:59 UTC）

本轮授权扩展为部署诊断并解决实际启动故障。08:58:15 UTC 最小模块核对从配置中仅选择模块搜索路径，没有输出其他环境或敏感 argv：确认 owner-timing/production-source 为首个配置搜索根，storage.py、demo_runtime.py、demo_grid_supervisor.py 的实时路径和指纹保存在 production-module-location.json；未执行应用定位或导入。该配置路径核对取代之前源码绑定缺证，不再为此停留。

08:59:24 UTC 已创建独立发布 `/opt/factorlab/releases/tradfi-sqlite-diagnostic-10xntxnb`，复制原源码并仅替换已验收 storage/runtime 诊断文件、附带 wrapper；原发布未覆盖。新专用 drop-in 保留原 ExecStart 指令及全部参数，仅前置 wrapper，并将首个模块搜索根切至新发布；其他身份、凭据、风控、状态路径与 drop-in 未变。实际执行前确认 MainPID=0、三模块指纹未变、可用空间满足保留要求。生产 systemctl start 返回 0，当时 active/running、MainPID=1248973、invocation=fec1dc20fb684c81be98d726ae4ba789。证据为 production-deployment-results.json；这只证明启动当刻，尚不表示联合验收通过或 SQLite 根因已解决。诊断采证正在针对该 invocation 完成。

回退为仅移除 production-deployment-results.json 记录的专用 sqlite-diagnostic drop-in、daemon-reload，并在明确切换时恢复原入口；原 release 和全部其他 drop-in 仍在。金融状态没有初始化、覆盖或回退。后续状态与实际诊断同本节续记。

09:00 前后首个诊断启动 invocation 最终 failed/78，只有 STATE_OR_CONFIGURATION_ERROR，无 transaction SQLite 记录，first-startup-capture.json 保留。为定位未分类异常，在独立诊断发布的 run_cli catch 增补仅 type/errno/代码栈文件名与行号的有界非阻塞记录，不记录消息/locals/argv；原退出策略不变。第二次启动 invocation=1c2bc8b161aa49749f3862f6d9280b72 当刻 active，09:02:15 已 failed/78，仍仅统一配置分类，无附加记录。因此当前既未捕获实际 SQLite 错误，也未解决启动故障；继续排查诊断路由/模块实际来源，不能以 start 返回 0 报健康。production-startup-watch.json 保存脱敏事件流结果。此处为实际实施中状态更新，不是任务完成结论。

09:03:21 UTC 后从已确认存在的 journal 记录读取到实际脱敏栈：ValueError、无 errno/SQLite code，终点为 deployment.py:480 _require_runtime_binding，说明新诊断源码尚未被原生运行时升级准入允许。此前事件流在 stdout refusal 到达时提前结束，晚于 stdout 到达的 journal 诊断未被当次流捕获；不是诊断未生成。已修正采集终止条件，等待 refusal 与诊断两者。诊断路由证据 diagnostic-routing.json 证明配置已指向新发布且存在 907-byte journal MESSAGE；无 cwd 包覆盖。

已复用既有 runtime proof/admit_runtime_upgrade 流程为四实例准入诊断运行时，未新建兼容性测试系统、未重跑隔离矩阵。保留原绑定，仅新增升级 admission；原生稳定 active/pending/callback 条件通过。相对归档已准入运行时，manifest、compute closure、解释器和依赖、非运行时 binding 完全一致，源码变化只含 storage、demo_runtime、demo_grid_supervisor 三模块。四实例 admission 均成功，新 runtime=67c5d28a9ba9d853b8c223e383993e47bd68ca9ea281d9adb9ec5350963f9184。runtime-admission-results.json 保存结果；此前未准入造成的本轮配置拒绝已处理，不再冒称历史 SQLite 原因。已启动准入后的运行时并以有界事件流采证，启动后状态待该流完成。

准入后第三次实际启动的有界日志流已结束：09:07:50 UTC，invocation=d0fdbfe699574e84bdeb463137bb2125，systemd active、MainPID=1250742、ExecMainStatus=0，100 秒窗口没有捕获可解析状态或 SQLite/refusal 事件（admitted-startup-results.json）。这说明尚未再次退出，不证明初始化已完成或五秒新鲜度；已转为读取当前启动健康文件的安全字段与父子进程等待点，区分初始化进行中与已恢复运行。

09:08:28 UTC 当前 health 的 pid=1250746 与 wrapper 子进程一致，startup_recovered=true；状态 PAUSED/MARKET_COLLECTION_UNAVAILABLE、unknown_count=0，之前 09:07:37 已自然恢复。09:09:20 UTC 读取的最近发布记录已 RUNNING/reason=null、account_recovered=true，发布时 account_age=0.823170s、market_batch_age=1.754429s、last_recovery=0.592930s；该文件读出时已距其 heartbeat 数秒，不将读出时间当作新鲜采样时间。market projection 保持 contract_hours=UNVERIFIED；没有扩订阅、改变五秒阈值或交易预算。production-health-results.json 和 production-market-evidence.json 保存允许字段，不含账户金额、订单或价格。

原生准入后启动故障当前不再复现；本轮尚未出现实际 SQLite 错误，不据此宣称历史 OperationalError 的具体根因已修复。为继续联合验收，已启动 180 秒有界 inotify 监听既有 cloud-health.json 的实际发布，不轮询文件、不额外请求交易所、不新建常驻服务；逐条记录 heartbeat 对齐的新鲜度、TradFi quote 年龄与保护恢复，并在窗口结束一次查询本 invocation 的脱敏诊断。

### 联合验收续行：实际连续观测与受限单快照接入（2026-12-05）

09:10:24–09:13:25 UTC 的 180 秒 inotify 观测共 67 次真实健康发布：RUNNING 65、PAUSED 2，结束仍 active/PID1250742、无 SQLite/startup 诊断。可见账户样本最大 2.253686s，但整体行情批次最大 18.841183s、发布间隔最大 9.938104s、文件事件接收滞后最大 0.193534s。两次保护分别 STALE_ACCOUNT 和 STALE_OR_FUTURE_QUOTE；同期三只 TradFi 独立 quote 均仍在五秒内，不能把旧批次年龄等同于各订阅行情源失效。joint-health-observation.json 保留逐次安全字段。保护暂停和发布间隔分别记录；五秒限制适用于实际交易准入的账户与行情证据，不作为健康发布或整个循环的响应 SLA。该窗口的发布间隔本身不构成验收失败。

继续收敛此前已验收的重复账户读取，未新增兼容性体系或重跑旧测试。09:14:12 UTC 已从诊断发布复制独立 `/opt/factorlab/releases/tradfi-sqlite-snapshot-zd_y596q`，只叠加原 candidate 的 demo_grid_context.py，指纹 ce0c6f61bcab605cf920b270f8e46eaced1470749a4fcd988a5a2b62afc79c08；切换前原模块指纹仍为归档 baseline。stage 时未改配置，snapshot-stage-results.json 记录。保留五秒前后检查、Funding 同步、原 reconciliation 与订单身份；该修改只收敛重复读，不承诺消除所有网络/发布空窗。正在走同一既有原生运行时准入；准入完成后才切换，原诊断发布保留用于回退。

四实例的快照版原生 admission 已全部成功，runtime=472aa5b3a3f27b47df288e14c30b7d80d390da2dadba4657f5be8612408ab429；非运行时绑定/compute closure/解释器/依赖仍保持，源码变化集合仅诊断三模块加 demo_grid_context。09:15:43 UTC 已正常停止旧 Execute 并切换到独立快照发布，原 ExecStart/全部参数和原状态根保留，启动返回0、当刻 active/PID1254336、invocation=5aa896b44c234492b50928c66ff66184。snapshot-admission-results.json、snapshot-activation-results.json 记录。原专用 override 已以 .before-snapshot 后缀保存，不被 systemd 当作 .conf 加载；恢复该文件内容到专用 .conf 即回到诊断版，再移除专用 .conf 可回原发布；不要删除准入记录或改写业务状态。正在对新 invocation 做相同180秒真实发布观察，保留前轮证据；此时不宣告连续新鲜度通过。

### 快照版运行观测（2026-12-05 09:21 UTC）

快照版连续观测窗口 09:16:23–09:19:24 UTC（snapshot-health-observation.json；聚合 snapshot-health-summary.json）：52次发布，STARTING 1、RUNNING 51；结束仍 active、无退出78和 SQLite/startup诊断。RUNNING 样本账户年龄最大4.232883s、市场批次年龄最大4.792891s；50个样本具备完整三只TradFi quote，NVDA/QQQ/SPY年龄最大3.646595/4.071026/4.375675s，unknown_count始终0。STARTING样本旧批次67.711111s单列，不计作正常运行通过证据。正常运行50个发布间隔的中位数2.001565s、p95 9.228267s、最大12.082658s，其中8个超过5秒。这是健康发布分布，不是交易准入失败计数；发布间隔不承担五秒 SLA。实际交易准入仍执行原账户与行情五秒限制及全部金融安全规则。

09:20:14 UTC 抽取既有累计 owner timing（snapshot-round-timing.json，无新增埋点或交易所探测）：round_loop max12.189373s/p95 7.307382s，closed_bar_callback max4.050148s，consumer_recovery_and_history max4.951661s，instance_execution max6.381920s，publication_account_recovery max3.947794s，market_get max4.843846s。不同操作分布的最大值不能当作同轮或相加；足以证明狭义重复读收敛后，既有 owner 串行工作/网络长尾仍存在，不足以定位每个发布空窗的精确内部因果。不得通过刷新虚假heartbeat、旧facts复用、阈值放宽或丢弃恢复/历史工作宣告通过。后续以策略周期、水位推进、恢复和资源情况判断业务影响；有限处理长尾不自动触发性能开发。

09:21:08 UTC 最后现态采证（production-closeout-evidence.json）：Execute active、wrapper PID1254336/worker1254341、ExecMainStatus=0，当前invocation未见SQLite或startup故障诊断。最近发布记录 RUNNING、account_recovered=true、unknown_count=0，账户/批次年龄1.154864/2.555739s；读出时该heartbeat已8.399597s，未伪称为采证时刻的新鲜事实。09:20:07 曾因STALE_OR_FUTURE_QUOTE保护，09:20:16自然恢复，consecutive_failures=0、startup_recovered=true。启动恢复已完成；该次短暂保护后正常恢复，不将零保护暂停作为验收条件。

诊断代码已实际部署、journal路径及脱敏异常位置已在生产工作；本轮真实捕获并修复的是新源码原生准入缺失导致的配置拒绝。历史OperationalError/SQLite错误本轮没有复现，不能称其具体根因已解决，也不制造线上SQLite错误来凑证。诊断留在现发布，等待自然异常时采证；未清库、重置策略或扩大预算，未人为制造交易。回退可恢复.before-snapshot至专用.conf退回诊断版，或移除专用.conf退回原发布；原生admission只增不替换原绑定，回退不需要删除金融/调度记录。

### 最终断档诊断与业务影响（2026-12-05）

验收分开记录实际交易准入新鲜度、主循环推进间隔和健康回执发布间隔。五秒是交易准入限制，不是健康回执或主循环 SLA；最短策略周期为一分钟。实际发布观测自09:16:23.171943至09:19:24.218738 UTC，持续181.046795s，共52次回执（1 STARTING、51 RUNNING）。51次RUNNING覆盖146.680591s，50个发布间隔中位数2.001565s、p95 9.228267s、最大12.082658s，8个超过五秒。交易准入保护保持不变，不能将这些间隔计作使用过期证据交易。

截至09:26:44 UTC的既有遥测累计221轮：主循环中位数2.000170s、p95 7.307382s、最大13.566702s；market_poll最大11.926993s，closed_bar_callback最大8.993720s，instance_execution最大7.114300s，恢复/历史最大4.951661s，单次market_get最大4.843846s，发布所需账户恢复最大3.947794s。长尾与有限网络采集、Bar处理、实例执行及必要恢复工作一致。各操作可能嵌套，分布最大值不能相加或当作同一轮。最长12.082658s发布间隔对应的逐轮内部记录未保留，不作精确拆分。游标提交207次、最大0.029863s，mailbox最大0.013247s；现有证据不支持将持续SQLite/磁盘阻塞或健康序列化认定为瓶颈。轮次计时不包含summary sink，文件可见延迟也不等于完整序列化耗时。

水位/派发核对至09:31：四实例未派发决策均为0；一分钟实例决策数从09:26的3021增至3026，最新两条处理时间为09:30:02、09:31:13。其余三个实例声明3600s周期，最近处理时间09:08–09:10，窗口内未到下一周期，不能按一分钟周期判为停滞。未见决策持续积压、已完成Bar持续不处理或恢复持续不可用的迹象；存在有限处理延迟和短暂保护暂停。09:24:07的行情保护于09:24:17自然恢复，连续恢复失败为0。Execute保持同一invocation、NRestarts=0，内存125,923,328/402,653,184 bytes、任务15/532，磁盘可用26,229,772,288 bytes。既有TradFi健康和正式备份成功，维护timer保留。

通用健康任务退出1的独立原因已确认：诊断包装器的systemd MainPID与健康回执worker PID不同，旧检查仅允许PID相等，导致运行中的worker被判退出，连带出现账户恢复异常及持续健康失败告警。直接交接MAINPID的本地真实systemd试验虽通过PID匹配，却令故障出口78变成0，因此未部署。最小修复仅扩展既有健康进程身份匹配：允许MainPID直接子进程且/proc cgroup完全相同，直接MainPID仍接受，无关进程拒绝；原五秒证据、金融及告警规则不变。真实systemd定向试验同时通过身份匹配、无关进程拒绝和原出口78。修复独立应用于既有health单元的源码入口，不修改Execute源码或金融状态、不引入执行端运行时准入、不重启Execute；09:38:54 UTC已完成既有health单元的一次入口切换，独立发布tradfi-health-worker-7af64ha9，Execute未重启。检查明确得到alive=true、account_recovered=true，worker PID1254341与MainPID1254336的有效父子身份已识别。该次检查仍如实退出1：检查时行情证据5.280213s，market_fresh=false、ready=false；账户证据3.536795s。保留这次真实五秒检查结果，不修改时间戳、阈值或告警显示，不将一次检查时证据变旧解释为交易准入曾放行过期数据。原来持续将进程判退出的缺陷已消除；历史告警状态由既有维护周期处理，不手工清除。health-worker-deployment-results.json记录实际结果，health-worker-test-results.json记录定向验收。回退只需移除health单元的worker-identity.conf专用覆盖并daemon-reload，无需操作金融状态。

结项：发布长尾来自既有有限处理工作，水位按声明周期推进，未发现实质性持续执行阻塞，无需继续性能开发或改变执行架构。T01/T02联合验收完成，官方Demo保持当前正常执行，执行端功能冻结并进入常态运维。沿用原备份、恢复及健康维护周期；真实保护暂停与健康检查失败继续如实呈现。历史SQLite异常具体根因仍未知，保留已上线非阻塞诊断等待自然异常；自然交易和合约实际时段证据继续待观察，合约时段保持UNVERIFIED，不阻塞本次交付。

## 联合回归

选取预算、共享投影、新格式 deployment 迁移/回执和健康交界回归：73 项通过（9.39 s）；拒单和原订单身份恢复定向回归另有 5 项通过（1.51 s，8 项未选取）。四实例候选运行时探针全部通过，新旧 compute closure 无变化；初次联合版本源码身份变更限于本次七个模块，已按上述切换记录写入生产运行时准入。

arm-01 于 19:28:32 UTC 为 Ubuntu 24.04.5 LTS / 2 vCPU，可见内存 944 MiB，MemAvailable 657 MiB，Swap 已用 84 MiB，根文件系统实际可用约 48 GiB。当地交易及维护 timers 为 masked；异地 Binance / Alpaca timers 保留，最近触发分别为 18:45:17 / 18:55:17 UTC，触发时间本身不代表备份成功。

19:30 UTC Azure IMDS 确认 demo-01 为 MalaysiaWest 的 Standard_B2ats_v2，arm-01 为 japaneast 的 Standard_B2pts_v2。CPU 积分查询分别返回 Monitor HTTP 403 和 managed identity HTTP 400，本轮没有修改权限或新增资源。

## 联合版本生产实测

19:40:55 UTC，Execute PID 1049162、Observer PID 1049186、Alpaca PID 970130 均 active/running、NRestarts=0。单进程 RSS 分别为 61,088 / 17,508 / 115,412 KiB；VmSwap 分别为 23,376 / 8,428 / 18,372 KiB。整机 MemAvailable 471,592 KiB，Swap 已用 506,136 KiB。demo-01 实际磁盘空闲 26,931,146,752 bytes，arm-01 为 51,216,113,664 bytes；两台均高于 20 GB。

启动后两个相隔约 82.61 秒的有限样本中，Execute / Observer / Alpaca 的 cgroup CPU 时间分别增加约 8.812 / 0.109 / 4.293 秒，平均约为单核 10.67% / 0.13% / 5.20%。该窗口包括启动，不代表稳态长期容量。两核汇总 CPU 计数约 14.95% 忙、16.01% iowait。两台在所查 19:25 UTC 后内核记录中均无 OOM 匹配。

联合健康文件已包含 NVDA/QQQ/SPY 三份实际 book，metadata acquisition 为 19:40:21.860812 UTC，三标的均由官方元数据标为 TRADIFI_PERPETUAL / EQUITY / TRADING。其余元数据是现有策略的 Crypto 需求，不是全 TradFi 订阅；26 个仅请求 bar 的 Crypto 标的无 book 时明确为 MARKET_COLLECTION_UNAVAILABLE。合约时段仍为 UNVERIFIED。

四实例均 RUNNING，账户 recovered、UNKNOWN=0、open orders 为空；DOGE 104 / XRP 6.3 持仓、累计 28 笔 / 165.8208300 USDT 预算保持，联合进程 POST=0、DELETE=0。19:40:53 发布样本的账户证据年龄已为 5.347 秒，约 2.097 秒后采样；因此该样本不满足执行健康的五秒界限。Observer 启动时记录 STALE_MARKET_HEARTBEAT，随后记录 STALE_OR_FUTURE_QUOTE，未回退到公共 GET。19:39:18 起的前 13 条实际账本记录中，3 条成功同时读取 NVDA/QQQ/SPY（19:43:19、19:43:49、19:44:20 UTC），其余为 2 条旧心跳、1 条不可用、7 条过期 quote。共享链路已实际成功，但可用比例不足，不能据此宣布健康验收通过。元数据后于 19:45:28.321232 UTC 刷新，collection exchangeInfo 累计 2 次，符合按 acquisition 时间约五分钟更新。

## 既有维护与待确认项

正式备份 `backup-20261204T173642Z`：状态 SUCCEEDED，8 个数据库，76,242,607 bytes；既有隔离恢复演练记录为 passed，包含绑定、预算、订单、资金费、新格式数据库一致性及恢复隔离。沿用该正式来源，不将旧快照写回实际金融状态。arm-01 的 Binance / Alpaca 异地备份单元最近分别于 18:46:00 / 18:55:20 UTC 完成，Result=success、ExecMainStatus=0；无需为本轮重复大型演练或跨区传输。

健康 timer 此前持续失败；recovery 发布后，既有 timer 于 20:13:22–20:13:23 UTC 自然运行成功，Result=success / ExecMainStatus=0，但此前仍有五秒边界失败样本，单次成功不代表持续问题消失。策略部署 timer 于 20:13:36 UTC 自然运行成功；实际日报为 factorlab-demo-daily-report.timer，上次 00:05:01 UTC 成功、下一次 00:05 UTC，备份下一次 03:15 UTC。TradFi 与 Alpaca 既有 health 单元分别于 20:13:56 / 20:13:57 UTC 成功；Execute 20:13:22 监控记录 ready=true / execute_healthy=true，但仍有 unexpected_restart 活跃告警，且 20:13:02 曾出现 QUOTE_TIME_REGRESSION、20:13:15 已恢复。Observer 的健康单元成功不替代 quote 实际可用性证明。原始 Execute 健康文件可见 recovered 与约 1 秒证据，同时 timer 在其他采样时刻显示市场年龄约 9–14 秒及 ready=false；已见真实短暂 STALE_OR_FUTURE_QUOTE 恢复过程。已确认检查时健康文件年龄会同时增加行情与账户证据年龄；不能仅依据 RUNNING 状态认定维护健康，也不能通过放宽交易/备份准入阈值消除告警。以服务用户单次剖析现有健康存储扫描耗时 0.009 秒，该次扫描不能解释数秒发布间隔。15 秒 Python 栈采样取得 117 个样本、零采样错误：主线程实际经过 collect_bars 的请求构造、研究投影 order_events，以及实例 advance → PortfolioExecutor._recover_account；后者遍历历史计划、保存计划，并可进入官方 query_order。采样未将这些样本等同于墙钟百分比，也尚未证明单一根因；只读核实生产已有 4,924 个计划，订单为 FILLED 20、CANCELED 9、REJECTED 2，均 uncertain=false；该实时恢复路径仍遍历并保存全部计划，且只跳过 FILLED/REJECTED，取消终态继续被查询。首版本地修复按 active 过滤，定向测试结果为 128 passed / 3 failed：取消终态仍需恢复迟到成交，不能排除。该方案未部署。修复已收窄为仅选择实际有订单的计划，保留取消终态复查及全部原恢复语义，跳过没有订单的历史计划；新增同时验证空计划不加载、取消订单继续复查的回归，重跑既有 130 项全部通过；新增测试先因跨实例标的归属冲突、再因前序计划未完成的测试构造失败，已改为独立实例/标的的无订单计划，单独回归通过（0.85 s），合计 131 项通过。候选 binance-tradfi-joint-69c38092-recovery 四实例精确运行时探针全部通过，compute closure 无变化，唯一源码身份变化为 portfolio_execution；20:09:33.404 UTC 已完成四实例单主准入与切换，Execute/Observer 使用 recovery 发布，部署及备份 timer 已恢复。停止窗口再次确认共享投影不可用。20:10:00.508 UTC 的启动期样本中，新 Execute/Observer 进程及两个 timer 均 active，但健康文件仍是上个进程的 EXITED/STOPPED 投影，Observer 明确报告 MARKET_PROJECTION_UNAVAILABLE；该样本不能作为新进程恢复完成证据。只读数据库显示 4,930 个计划、31 个有订单计划。随后新 PID 1059185 已发布 RUNNING、UNKNOWN=0、POST/DELETE=0；但账户证据发布年龄为 9.884 秒，采样时文件年龄另有 3.236 秒，健康仍不满足五秒要求。只读读取/解码对照为旧范围 4,931 个计划 0.073 s、新范围 31 个计划 0.016 s；该局部收益不等于总轮次延迟已解决。20:12:49.740 UTC 样本为 RECOVERED、UNKNOWN=0、POST/DELETE=0，发布时账户年龄 2.814 秒、文件年龄约 2.218 秒，检查时账户证据约 5.032 秒，仍略超阈值。该次诊断误将 evaluate_health 返回的 (result, ready) tuple 当字典，打印失败；原始健康样本和资源读取成功。Execute/Observer/Alpaca 的 cgroup MemoryCurrent 分别为 171,433,984 / 17,641,472 / 131,211,264 bytes，均 NRestarts=0；MemAvailable 424,628 KiB，磁盘空闲 26,874,970,112 bytes。后续含等待的 15 秒采样显示主线程除正常调度等待外，仍同步经过账户并行 GET 汇合、历史 userTrades 审计、资金流水 income 查询、bar 字段扫描及研究投影；这些工作与健康发布共用主线程。尚未将任何单一路径认定为剩余延迟的唯一根因。另取 10 秒 vmstat 实测（排除启动以来平均行）：swap-in 0–6,200 KiB/s、swap-out 0–1,988 KiB/s、I/O wait 0–20%、CPU idle 23–98%，存在短时实际换页及 I/O 压力；尚未与具体新鲜度失败建立逐轮因果。该阶段的后续诊断与结项见“最终断档诊断与业务影响”；不再以五秒发布/轮次上限作为未完成开发项。

自然订单、新 Mailbox 预算任务及不确定执行恢复仍待实际观察；不新建策略或制造成交。合约时段保持 UNVERIFIED；V2 calendar 宿主能力不在本次开发范围。
