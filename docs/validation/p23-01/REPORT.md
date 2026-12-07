# P23-01 生产运行基础设施整合

初始基线：`1b4529025ee921f3173d5a0cb65d388c91050e8e`；已快进同步至 `93cb75dd`（包含 #402、#403、#404），完整保留 P23-03、P23-04 已合并成果。

## 实际生产状态

2026-12-07 08:07 UTC 经现有 SSH 运维身份读取的安装与进程事实：

| 节点/组件 | 实际状态 | 身份或缺口 |
| --- | --- | --- |
| demo-01 Binance Execute | active/running | InvocationID `74926a4738d642bea346b66e200cb7e2`，03:17:37 UTC 启动；解释器、诊断 wrapper 与应用源码不在同一 release 路径，不能仅由解释器路径确定源码版本 |
| demo-01 Alpaca Paper | active/running | revision `ce0dea99d8ec171290c5e1ab7da668c399c32ec0`，InvocationID `47ed541f16964b299dee93023775152f`，03:30:24 UTC 启动；current 指向同名 release；正式准入收据尚待读取 |
| demo-01 TradFi Observer | active/running | InvocationID `a0fee8c376124f5f854fdd62061ec53d`，12 月 5 日 04:56:50 UTC 启动，外部 root 为 `/var/lib/factorlab-tradfi-observer` |
| arm-01 三个应用 | masked/inactive | 三个 unit 的 LoadState/UnitFileState 均为 masked，符合备节点隔离；实际 SKU 为 Standard_B2pts_v2，主节点为 Standard_B2ats_v2 |
| 两节点应用健康发布器 | 未安装 | `factorlab-app-health-publish.service` 的 FragmentPath 为空；不能把 main 的发布能力当作已部署 |

这些是服务安装和存活证据，不代替行情、账户、策略或执行健康。

## 已证实的运维缺口

- 主节点 03:15 的 Binance 定时备份于 03:22:38 退出 1，分类为 RECONCILE_TIMEOUT；恢复检查记录 Worker PID 2100395、MainPID 2100392，alive=false。TODO：核对维护入口的实际进程归属判定与已运行健康源码，不以 PID 不同单独判故障。
- 03:30 的 Alpaca 定时备份于 03:30:24 退出 1：生产状态根混入诊断/隔离材料及非私有权限文件。核对运行、准入、账本路径引用与打开文件后，14 项非运行材料已原样迁至 `/var/lib/factorlab-alpaca-paper/p23-01-preserved-evidence`，保留服务所有者和私有权限；六份仍在使用的准入 JSON 仅收紧至 0600。原备份入口补做 `backup-20261207T082421Z` 成功，6,494,662 bytes、verified=true、command_elapsed_seconds=13.93546，未放宽备份合同。ARM 既有 `factorlab-offsite@alpaca.service` 随后成功拉取并校验同名快照，PUBLISHED、ExecMainStatus=0，耗时 7.49662 秒，解除最新副本过期错误。该份随后沿既有 `disaster_recovery recover` 完成独立隔离恢复及官方只读对账：15.46424 秒，revision 精确为 `ce0dea99…`，六份 SQLite 恢复，reconciled=true、blockers=[]、unowned_orders=0、cash_residual=0、budget.verified=true、fill_count=28。`restore-quarantine.json` 保留且 published_for_execution=false。普通周期快照仍明确不覆盖捕获后内部资金迁移、累计预算、停止状态、策略游标和 mailbox 变更；本次不据此声明可直接接管。演练目录为 `/var/backups/factorlab-alpaca-paper/p23-01-recovery-20261207T082421Z`。完整恢复结果、隔离标记、六库清单及运行耗时已持久化至同父目录 `p23-01-recovery-20261207T082421Z.receipt.json`（0600，服务身份所有）。核对无打开文件或映射消费者后已删除隔离演练目录，正式源快照保留；相邻 free 从 20,929,355,776 增至 21,021,683,712 bytes，释放 92,327,936 bytes。
- Alpaca Owner 于 08:16:28 写入 STOP，随后以 OperationalError/78 退出；补做备份的 maintenance_downtime_seconds=0，不将备份成功当作 Owner 恢复。三份核心数据库的 quick_check 均为 ok。沿原 unit 启动后 MainPID=2206830、InvocationID=`106e94a1d46c4c7da26d6502003b53e0`、active/running；未改 release 或风险配置。08:45:23 UTC 新进程健康回执确认 healthy=true、account_recovered=true、trade_stream=CONNECTED、error=null，execution=RUNNING 且 blocked_instances=[]；当前为休市时段。TODO：定位被顶层异常摘要隐藏的 SQLite 失败位置；恢复证据不替代根因修复，不覆盖金融数据库。
- 两节点尚未安装应用健康发布器。TODO：核对既有 Azure 状态容器、watcher 和 Dot 身份配置，再沿原发布设计补齐，不新增广泛权限。
- TradFi 的既有账户恢复合同仅显式覆盖外部 task mailbox，不覆盖完整观察历史。现场观察目录为 `/var/lib/factorlab-tradfi-observer`，`samples(observed_at, day, payload)` 及单行 `lifecycle` 表，数据库约 176 MB、WAL 4,148,872 bytes，另含每日摘要和健康回执。已向原备份 unit 部署外部观察 root 和实际 mailbox 路径，维护源码在独立 `/opt/factorlab-dr/p23-01-maintenance/src`，未替换交易 Owner。首次执行因 root 协调器误用服务所有权检查而在预检失败，未停止任何服务；空间预检已改为与主状态一致的保守文件统计，实际快照仍执行严格服务身份私有检查。修正后备份回归 41 passed in 42.74s，已交付并启动原流程。本次 `backup-20261207T090212Z` 创建阶段 187.226 秒、完整性验证 201.497 秒、原隔离恢复演练 419.949 秒均已结束，随后原 prune 阶段达到 1800 秒预算，09:47:50 UTC 总任务以 BACKUP_RETENTION_TIMEOUT / ExecMainStatus=1 结束，retention.pruned_count=0、kept_valid_count=null；不将已验证快照等同于整项维护成功。快照为 203,443,605 bytes，10 个数据库，包含外部 observations.sqlite3 和实际 task mailbox。原 maintenance 回执确认停机 190.493 秒、restart_succeeded=true、reconcile_verified=true；恢复后的 execute_healthy、account_recovered、market_fresh、ready 均为 true、unknown_count=0。整个 unit 峰值内存 192.0M、swap 50.9M、CPU 7min 7.441s，不能据此声称自然开市并发验收。独立审查发现原演练仅比较库名/完整性而未比较观察内容，已补入 samples/lifecycle 的有序逻辑摘要、记录数和首末水位，以及每日摘要/健康回执摘要；含同记录数内容篡改用例的回归 41 passed in 36.71s。同一既有快照的补强内容一致性演练 `p23-01-observer-content-drill` 已通过，耗时 434.145 秒（服务身份、192 MiB、CPU 50%、idle IO、1800 秒预算）。全部 11 项检查为 true，包括 observer_match、task_mailbox_match 和隔离保护。恢复的观察记录为 samples=35,042、lifecycle=1，首水位 `2026-11-24T15:27:42.117681+00:00`，末水位 `2026-12-07T09:02:04.515482+00:00`；有序逻辑内容以及 14 份每日摘要和 tradfi-health.json 的摘要与源快照一致。完整结果已排他创建并 fsync 至私有 `p23-01-observer-content-20261207T090212Z.receipt.json`，临时恢复副本已清理。10:45:37 UTC 生产只读采样为 35,238 条，首水位保持不变，末水位已推进至 `2026-12-07T10:45:31.967577+00:00`；快照后新增 196 条，第一条为 `09:07:28.744701`，跨维护存在真实观测间隔，不声明无间断采集。Observer active/running，InvocationID=`e5e36dfe25574fc0b014b9462b77ddcd`，未见水位回退。异地语义校验及独立保留收尾均已完成，结果见下文；原维护任务仍保留失败结论。

备节点现有 `factorlab-offsite@binance.service` 于 09:45:17–09:45:52 UTC 拉取失败，原始分类为 `incomplete backup inventory`；其有效 PYTHONPATH 仍为 `/opt/factorlab-dr/binance-storage-31dd310f/src`，尚未包含外部观察 root 的新版清单合同。TODO：同步发送/接收两端既有维护校验路径后，仅拉取并验证现有快照，不重做源备份；未取得异地验收前保持失败状态。接收端已安装 P23-01 维护源码并更新原 unit 的 PYTHONPATH；重新执行仍报相同 inventory 错误，不能据源码切换推断兼容已修复。发送端使用原 restricted rrsync 只读导出，不存在另一个 Python 校验器；现已对同一快照启动隔离清单差异诊断，保持原摘要和完整性校验。保留算法已改为优先深验必要的 survivor anchors、每批最多四份过期快照、rename tombstone 后删除并支持接续，未验证留存项明确标为 unchecked；含中断删除和连续批次的备份回归 42 passed in 42.75s；已部署主节点维护源码，独立四快照上限清理批次成功，耗时 215.289172 秒，使用 192 MiB / CPU 50% / idle IO 和 1200 秒预算，不触发 Owner 停止或重新备份。新鲜深验并保护 `backup-20261207T090212Z`，删除三份超过 14 天的快照（11 月 22 日两份、11 月 23 日 03:15 一份），remaining_expired_count=0、pending_deletions=[]。其余 30 份保留项明确记为 unchecked，不冒称全部深验通过。相邻可用空间由 20,756,185,088 增至 20,806,242,304 bytes，净增 50,057,216 bytes；这是并发生产写入下的净空间变化，不是静态删除字节数。完整私有结果保存在 `/var/backups/factorlab-demo/p23-01-retention-batch-20261207.receipt.json`。原 09:47 维护失败收据不改写，本次独立保留收尾成功单独记录。指定快照沿 ARM 既有受限 SSH/托管凭据路径重新拉取后已 PUBLISHED，203,443,605 bytes，elapsed=118.492667 秒；完整物理文件清单、压缩展开摘要和 SQLite 校验通过。随后原 `factorlab-offsite@binance.service` 的 `--latest` 入口也通过：Result=success、ExecMainStatus=0，返回 ALREADY_VERIFIED、snapshot=`backup-20261207T090212Z`，elapsed=107.505852 秒。ARM 观察/任务语义验收随后通过，elapsed=259.352773 秒：35,042 samples、1 lifecycle、首末水位、有序逻辑内容摘要、14 份每日文件、健康回执和 task mailbox 均匹配；物理文件清单及摘要继续由原校验器完整验证。完整报告已 fsync 保存至 `/var/backups/factorlab-offsite/binance/p23-01-offsite-20261207T090212Z.receipt.json`（0600，备份服务身份所有），未再次执行恢复演练。此前相同 inventory 错误未在指定路径和随后原入口中复现，具体首次失败原因尚未证实，不仅凭源码切换虚构归因。

## Azure 现场核实

运维账户交互认证后，订阅级资源清单及 Storage/Function 专项查询均成功：当前没有 Storage Account 或 Function。两资源组部署历史为 VM、网络及 Azure Monitor 安装；现有 `factorlab-alerts` 仅启用邮件接收器，没有 Webhook、Logic App 或 Function 接收器。应用健康 Blob/watcher 链路尚未部署，不能将早先权限受限的列表解释为资源不存在，也不能将 Network Watcher 当作应用 watcher。

Dot 现有证书主体在两 VM 范围已有 `FactorLab Dot VM Read`，包含 VM/instanceView 和指标定义/值读取。主 VM 系统身份已有权限仅覆盖两块磁盘 Reader，备 VM 初查无身份。已创建仅含 metricDefinitions/read、metrics/read 的 `FactorLab VM Metrics Read`。首次启用备 VM 身份请求遇到 TLS EOF；读取确认 identity=null 后，通过 ARM PATCH 成功启用系统身份。两节点身份现已分别取得仅限自身 VM 范围的该指标角色，未扩大 Dot 权限，未关闭 TLS 校验。两 VM 托管身份实读已通过：备节点 08:51:15 UTC 返回 Remaining 窗口平均 629.75、Consumed 平均 0.005167；主节点首次实读仍为 403，随后诊断请求使用同一主体及原缓存令牌已返回 Success，07:51–08:50 UTC 分钟 Remaining 为 575.84–576。中间未再修改授权；该现象与授权传播一致，不扩大角色。

### 学生额度与全订阅资金预测

实际 ARM 订阅为 Enabled、AzureForStudents_2018-01-01，spendingLimit=On。Billing Profile 范围的 Consumption `credits/balanceSummary` 和 `lots` 成功返回：来源 Azure for students credit，原始 $100，生效 2026-11-22 14:54:02 UTC，到期 2027-11-22 14:54:02 UTC；账面余额 $100，待抵扣 $3.86，估计可用 $96.14，过期额度和待调整均为零。该证据不等于 Functions 免费执行 grant 已确认；历史错误路径的 404 不再作为学生余额结论。事件接口有重复行，不叠加重复 PendingCharges。

全订阅 ActualCost 查询 11 月 7 日至 12 月 7 日 11:50 UTC，共 CNY25.706469，涉及 rg-factorlab-demo、defaultresourcegroup-eus、factorlab-test；首次返回用量为 11 月 22 日。按最近七个完整 UTC 日（11 月 30 日至 12 月 6 日）平均 CNY2.080724/日，使用当前账单额度汇率 6.66455 CNY/USD 折算，既有资源约 $0.312208/日。再加健康链路 $2/30 天规划上限，未来 30/90 天预计消耗 $11.36623/$34.09869，余额约 $84.77377/$62.04131；固定速率算术耗尽日约 2027-08-17，早于额度到期日。该预测随资源用量和账单延迟变化，不使用当日不完整用量或激活前零用量稀释消费速率。机器证据见 `student-credit.json`。

[学生账户官方页面](https://azure.microsoft.com/en-us/free/students/) 明确允许仍具学生资格时逐年续订，并使用学校邮箱注册和续订；不将下一年额度视作已经到账或自动续入。当前优惠[条款](https://azure.microsoft.com/en-us/pricing/offers/ms-azr-0170p/) 明确额度耗尽会停用订阅；排除 Marketplace、第三方品牌、单独许可产品及列明服务。原生 Blob、Functions、Logic Apps 不在该排除列表，但邮件连接器关联账户的授权和单独许可仍须落实。订阅实际资源清单未发现 Logic Apps workflow、API connection、Communication Services 或 Email Services，当前没有可复用的已认证邮件资源。

TODO：通过现有 Dot 通道落实余额低于 $50/$25/$10、预测 30 天内耗尽和 30 天内到期提醒；当前尚未连接。不得转换订阅、增加付款方式或允许额度耗尽后自动扣款；额度耗尽停用属于需提前避免的生产风险，不视为健康状态。

### 健康链路成本预检

2026-12-07 查询 Azure Retail Prices API，区域 `eastus`、USD、Consumption 价格：General Block Blob v2 Hot LRS 的写入为 $0.05/10,000，读取和 Other 为 $0.004/10,000，首档容量 $0.0208/GB-month。按 30 天、双节点各一分钟一次覆盖写入，86,400 次写入为 $0.432；Watcher 每分钟读取两节点及一次 outbox，129,600 次读取为 $0.05184。上述 $0.48384 仅为应用稳态事务，不是完整月费，还须覆盖 Functions 宿主锁租约、timer 状态、部署包、容量、网络及通知。

Functions Standard 区域价为 $0.20/百万次、$0.000016/GB-s；零价档阈值分别为 100 万次及 400,000 GB-s。订阅策略已确认 `AzureForStudents_2018-01-01`、Enabled、spendingLimit=On；[学生优惠页](https://azure.microsoft.com/en-us/free/students/) 列有 Functions 每月 100 万请求，但 [Functions 定价页](https://azure.microsoft.com/en-us/pricing/details/functions/) 将免费 grant 限定于 paid consumption subscriptions。尚未确认当前订阅计算资源 grant 的适用性，不把零价档自动算作已享有。首个消费明细请求遇到代理断连，不代表授权拒绝或免费额度为零。随后通过既有 CLI 成功查询 12 月 1–7 日消费明细并按 Functions meter 筛选，返回空列表；该结果仅表明这批已出账明细未发现 Functions 消费，不能证明未出账用量、免费计算额度资格或剩余额度。

[Blob REST 事务分类](https://learn.microsoft.com/en-us/azure/storage/blobs/map-rest-apis-transaction-categories) 确认 Acquire/Renew/Release Blob Lease 为 Other，而非 Put Blob 的 Write 费率。Functions 宿主实际事务量及通知方案尚待纳入总预算；资源创建成本门槛未通过。既有 Action Group 的 createNotifications API 仅用于测试，不能作为生产故障/恢复事件 relay。健康存储、Function app 和 relay 尚未创建。最终部署尝试中，eastus 的 Y1 计划被 Azure 的 RequestDisallowedByAzure 区域策略拒绝；策略允许 malaysiawest、japaneast、centralindia、indiasouthcentral、indonesiacentral。随后在 japaneast 成功创建 factorlab-health-consumption（Y1/Dynamic、capacity=0），尚无运行 Function。已提交 Microsoft.Web、Microsoft.Logic、Microsoft.Communication 注册；未转换订阅或增加付款方式。Japan East 实价已确认 Blob Write/Read/Other 与原模型一致，容量首档 $0.02/GB-month、Functions $0.000016/GB-s 和 $0.20/百万次，Logic Apps built-in $0.000028/action、standard connector $0.00013/action。完整费用必须使用这些区域价格，不能将 eastus 拒绝泛化为学生订阅禁止 Functions。

预算敏感性按同一 30 天模型估算：宿主规划两份每 30 秒续约的 lease（$0.06912）、每分钟一次 timer 状态写入（$0.216）、每分钟额外三次宿主读取（$0.05184）。Watcher 的 `observe_incident` 对新样本更新 `last_sampled_at`，`watch_once` 因此在正常稳态也每分钟持久化 outbox，另需 43,200 次写入（$0.216）；原 $0.88 模型遗漏了这项。合并应用及宿主规划事务为 $1.0368；沿用容量、网络和低频通知 $0.06 的暂估预留后为 $1.0968/月，即使计算免费额度适用也超过 $1。该预留并非 Relay 确定报价，不能作为完整成本已核实的证明。这是创建前规划数量，不是已经实测的 Functions 事务量。WebJobs SDK 的 SingletonOptions 默认 listener lease 为 60 秒，SingletonManager 在租约半期续约；宿主另一份锁及实际存储事务仍须部署后计量。TODO：在不削弱持久化事件、乱序保护和每分钟监测的前提下减少宿主事务，并取得认证 Relay 的完整报价。

若不计免费 grant，以每次 512 MiB、2 秒的 Watcher 运行估算，43,200 次/月产生 43,200 GB-s，即 $0.6912，调用费另 $0.00864；补计 outbox 写入后模型为 $1.79664/月。512 MiB 和 2 秒仍是敏感性假设，不是云端实测。原 $1/月门槛已由 $2/月、$24/年规划上限取代，优先使用现有学生额度；不再为满足旧门槛推进未经实测的微优化。学生额度抵扣与服务原价、Functions 免费计算 grant 分开记账。当前创建前条件是原生服务抵扣资格、认证 Relay 和完整预期费用核实。订阅 RateCard 对学生 offer 返回 BadRequest（OfferDurableId invalid）。第二阶段直接请求 Consumption balances 返回 404，不能据此认定免费额度为零；Consumption usageDetails 能返回明细，但不提供免费计算资格证明。Microsoft.Web eastus usages 返回 404/51021，并提示订阅可能尚未注册该 provider；这不是订阅无效或 grant 不适用的证明。免费计算资格及剩余额度仍未确认。

Azure Monitor 成功返回主 VM 2026-12-07 07:46–08:46 UTC 窗口：CPU Credits Remaining 平均 575.99661、Consumed 平均 0.309153；这是休市窗口聚合值，不是开市积分验收。

## 容量

最终收尾采用现有 `demo_cloud_storage` 的单展开工作区发布：压缩源保持不变，完整校验私有展开目录后写入 GET-only 隔离标记、同步文件并原子发布，不再用 SQLite backup 复制第二份完整数据库树。单展开发布、预算和隔离标记测试已通过（1 passed）；受影响 storage 文件首次全跑为 14 passed、1 failed，失败为既有 freeze 测试替身遗漏 observer_root 参数，已同步当前接口，定向重跑 1 passed；压缩/非压缩恢复身份及隔离合同另 2 passed。首次生产容量调用使用 root，私有存储所有权合同拒绝执行，未开始恢复；已改用实际快照 Owner factorlab-demo 执行必要的隔离容量验证。实际 Owner 下首次使用已部署旧模块时因 observer inventory 合同较旧而拒绝，未进入恢复发布；改为仅在隔离进程内载入当前完整 storage/backup 候选，不覆盖生产源码或重启服务。实际单工作区隔离验证完成，345.866 秒，11 项内容比较及隔离合同全部通过，源快照保留、临时恢复目录清理。阶段边界实测：开始可用 20,771,500,032 bytes，展开后最低观测 19,475,001,344 bytes，清理后 20,780,072,960 bytes；相对开始额外占用约 1,296,498,688 bytes，不再同时保留两份展开树。日常稳态高于 20 GB，但展开期间仍低于该目标 524,998,656 bytes；这是边界采样而非持续整盘最低值。额外工具 margin 为 268,435,456 bytes，未来 30 天增长另计，因此 CAPACITY_BUDGET_VERIFIED 仍为 false。回执见 `restore-capacity.json`。按实测额外占用 1,296,498,688 bytes、工具 margin 268,435,456 bytes 和已有观察库 30 天增长情景 410,000,000 bytes，需稳态可用至少 21,974,934,144 bytes；相对清理后仍缺 1,194,861,184 bytes，且其他库/WAL/日志增长尚未量化。安全替代是让已具充足空间的 ARM 备节点承担隔离恢复验证，主节点只保留现有快照并执行顺序维护；不删除受保护 release、不升级 VM。该替代不等于主节点全周期余量已通过。历史身份调查和自然开市观察不再阻塞其他交付，15 个已关联 Alpaca release 全部保留。

初次采样根盘可用空间：demo-01 为 21,079,080,960 bytes，arm-01 为 52,002,553,856 bytes。保留收尾后的主节点为 20,806,242,304 bytes，相对既有 20,000,000,000-byte 目标仅余 806,242,304 bytes。现有 TradFi 正式快照含 1,286,197,248 bytes 数据库，压缩后总量 203,443,605 bytes；仅一次约 1.29 GB 解压工作区就会暂时跌破 20 GB 目标，同时存在源验证和恢复目录时约需两份展开空间（约 2.57 GB，另加工具 workspace margin）。因此不能将当前空闲高于 20 GB 解释为完整备份/恢复周期均满足余量目标。

观察数据库从 11 月 24 日首样本至 12 月 7 日约 13 天累计约 176.5 MB，折算约 13.6 MB/天仅为累计平均，不是测得的未来线性增长率。若按该速率不做观察历史保留，30 天约增加 0.41 GB，尚未计入其他 SQLite/WAL、日志和新增压缩快照；现有 0.806 GB 稳态余量不能支持长期保证。TODO：结合各库多时点增长和引用感知 release/log 保留完成长期方案；不能删除唯一恢复来源或前瞻观察证据。

第二阶段 11:15:05 UTC 主节点可用盘为 20,818,108,416 bytes。保持 20 GB 余量的一份展开空间要求至少 21,286,197,248 bytes 可用，两份同时展开要求至少 22,572,394,496 bytes；相对当前分别缺 468,088,832 和 1,754,286,080 bytes，均未计工作区 margin、未来增长及新快照压缩输出。若同一周期还新增一份相同大小压缩快照，两份展开情景需至少 22,775,838,101 bytes，缺 1,957,729,685 bytes。正式源快照已存在时不能重复计作新增占用。

低优先级、idle IO 的 `du -x -B1 --max-depth=1` 测得以下分配字节；各路径有共享/硬链接可能，不能把独立调用的总数相加当作整盘独占占用：

| 类别 | 分配字节 |
| --- | ---: |
| Binance 备份父目录（含非快照证据） | 3,639,824,384 |
| Binance 状态父目录 | 1,366,650,880 |
| Alpaca 状态父目录（含保留证据） | 1,301,839,872 |
| Binance 历史 release 目录 | 4,714,131,456 |
| Alpaca 历史 release 目录 | 10,839,994,368 |
| `/var/log`（其中 journal 534,913,024） | 1,883,480,064 |

当前 Binance 活跃状态根占 1,138,200,576 bytes；Alpaca 活跃状态根占 140,673,024 bytes。历史 release 是进一步引用感知保留的主要核查对象，但仅凭目录年龄/大小不能删除：必须排除 current、previous、运行进程、准入/回退收据及恢复消费者引用。TODO：完成引用映射及增长采样后实施已有保留机制，补足至少 1.958 GB 加增长和 workspace margin；本轮未删除恢复或运行来源。

11:15:05 UTC 主节点 MemAvailable 为 432,324,608 bytes，Swap 已用 598,888,448 bytes；CPU/memory/IO PSI some 的 avg300 分别为 2.39/0.66/6.36，memory/IO full 为 0.59/5.67。11:16:37 UTC Binance cgroup 当前/历史峰值为 166,064,128/343,195,648 bytes，Alpaca 在 11:15:05 为 126,787,584/305,565,696，TradFi 为 11,583,488/20,983,808。历史独立峰值不相加为同步峰值。这些均是休市窗口单点及历史 cgroup 计数，不替代 14:30 UTC 后自然开市容量验收；自然观测保持 PENDING_NATURAL_OBSERVATION。

## OperationalError 诊断

08:10–08:18 UTC 的完整 Owner journal 仅保留异常类型，无 SQLite code/name、错误详情或调用栈；因此尚不能区分锁竞争、只读/空间错误或事务生命周期缺陷。STOP 发生于 08:16:28，早于 08:24 的 Alpaca 补做备份，不能将后者归因为该次退出。现有完整性和恢复结果不证明锁竞争不存在。

运行入口已增加 SQLite 数字码、枚举名称及文件/函数/行号栈诊断，不记录 SQL、绑定值、局部变量或异常原文，保持原退出码和风险行为。针对真实 SQLite 错误的隔离回归及已有运行测试共 27 passed in 5.82s。该诊断尚未生产部署，根因保持未决；不为采证主动制造生产异常。

## 第三阶段：引用与通知可靠性

11:41 UTC 初步扫描了两个 release 根的 82 个目录、运行进程的 exe/cwd/cmdline/environ 路径及 fd/maps、systemd 配置和灾备合同；11:42 UTC 再检查限定深度内 5,283 个文本配置/收据。`release-references.json` 保留逐目录引用及扫描边界。多个看似闲置的 Alpaca release 实际被当前 `runtime-admissions` 引用，不能凭无运行进程或目录年龄删除。无扫描命中的目录仍为 UNKNOWN，不是 UNREFERENCED；超大文本、SQLite 中的引用、压缩快照及跨目录软链接覆盖未完成前不授予删除资格。后续只读查询当前 Alpaca deployments.sqlite3 的准入摘要及 runtime-admissions 路径，将 15 个 release 与持久化路径精确关联；其中仍有历史摘要 `762369d8098312e886d799c8cde3e235a998abf319617a049cbb21c555781600` 缺少路径收据映射；对 Alpaca 状态、备份和 release 根内限定深度、大小与类型的 4,322 个文本文件检索亦未找到该摘要。最后一轮定向调查确认 runtime_identity 为排序后的 Python 文件逐文件 SHA-256 拼接再 SHA-256，不是 Git commit ID；SQLite 的 tagged JSON binding 和 previous_runtime_sha256 各有一条该摘要匹配，未提供对应工件路径。现有部署收据未建立路径映射，没有可直接关联的 Git 对象或必要归档线索；调查就此结束，标记 UNKNOWN 并保留相关对象，不再扩大搜索。现有 `tools/release_retention.py` 已复用该映射并在未解析身份时拒绝清理，因此不能绕过它按扫描无命中删除；该历史未知不再作为 P23-01 或健康部署阻塞。绑定内容、历史状态根和压缩来源覆盖仍待完成。没有执行生产删除，没有新增恢复实验，实际回收字节为 0。TODO：完成剩余引用覆盖、准确路径边界和源码身份，再执行安全批次；磁盘缺口尚未解除。

Outbox 已改为带 ETag 的读/条件写：首次使用 If-None-Match，后续 If-Match；冲突传播并停止该次后续发送。故障/升级先持久化再投递，接收成功后才确认；若接收成功但确认前中断，下一次会重复发送同一事件 ID，接收端必须去重。恢复确认现在排在尚未发送的故障/升级之后，不再清空它们；复发只移除待发恢复，保留故障序列。该变更尚未部署云端。

正常健康态水位写入优化尚未实施：直接不保存 `last_sampled_at` 会丢失重启后的排序证据，不能仅凭写入下降宣称正确。TODO：证明 idle/incident 边界上的排序合同后再减少正常写入。`health-cost.json` 保留完整成本项的已知价格、规划数量、缺项及故障/重试敏感性。eastus Retail Prices 实查 Logic Apps Consumption 标准连接器为 $0.000125/操作、内置 action 的非零档为 $0.000025/操作、保留容量为 $0.12/GB-month；不假设当前订阅已获得 4,000 次内置免费额度。按每次投递六个内置 action 加一次标准连接器的未部署方案，单次 $0.000275，一次故障/恢复 $0.00055；每日十次 incident 且各有一次升级为每月 900 次投递、$0.2475，若各三次尝试为 $0.7425。这些是明确动作数的敏感性情景，不是已经落实的认证 Relay 报价，未计实际 run history、网络或连接器账户资格。没有创建计费资源，健康部署和成本验收仍未通过。

## 本地回归

生产状态、应用健康发布和备份路径组合回归：`tests/integrations/test_production_status.py`、`test_app_health_publication.py`、`test_demo_cloud_backup.py`，Python 3.14，77 passed in 39.97s。该结果验证本地改动，不替代生产交付或实际外部观察目录恢复。生产清单另已移除原始 ExecStart 参数，仅输出白名单属性，避免命令行凭据泄露；包含敏感 ExecStart 投影回归及精确进程代际关联的测试 5 passed in 0.38s。

独立代码审查确认的两项问题已修正：安装器不带 `--revision` 时，隔离解释器的不可变 release 路径提供进程版本，仍要求 boot/PID/start ticks/InvocationID 和 commit 精确匹配收据；非隔离来源不据解释器路径推定版本。保留报告的 total_kept_bytes 已纳入仍在磁盘上的 unchecked 快照，另列 verified_kept_bytes。对应生产状态/备份组合回归 47 passed in 36.71s；受影响健康发布、SQLite 安全诊断及异地兼容回归 63 passed in 6.83s。

## 最终交付边界

Binance 12:35 UTC 实际 Owner 为 factorlab-demo、PID 2217349、InvocationID 675cf8bab026460aa9fce83ef99d237f，源路径与 wrapper 启动参数吻合。对该源树 581 个 Python 文件建立包含相对路径和内容长度的内容身份 `fe79385d6c5239b8fecfa287dc42024c57c521217fef8995f2eb100d07d9d8c2`。该身份不冒充 Git revision；无对应部署 revision 收据，Git 版本保持 UNKNOWN，调查结束。实际回退资格和状态兼容性仍要求已有准入合同，不能只因 previous 指针存在而确认。

健康部署已取得允许区域中的实际 Y1 计划，不存在“学生订阅全面禁止 Functions”的结论。完整链路仍未交付：没有运行 Watcher、Blob publisher 或 Dot 认证云端读取。既有 Action Group 收件地址不能当作 Dot 接收地址。OAuth 邮件方案缺少现成授权连接；Azure-managed ACS 域可避免邮箱 OAuth，但硬限制每小时 10 封、每分钟 5 封，且现有内置角色包含不必要资源管理及密钥权限，尚未落实发送最小权限与突发事件合同。该条件不能被写成既有订阅资格拒绝。保持 HEALTH_MONITORING_DEPLOYED/VERIFIED=false，不将基础计划当作完整生产交付。

独立代码审查本次因审查执行隔离无法读取目标工作区而未完成，状态为 NOT_PERFORMED_ISOLATION_BLOCKED，不记作通过。自然开市观察转入常态证据，不阻塞工程 PR；历史未知摘要、OperationalError 根因亦不阻塞无关交付。

## P17 与 EXH

#398 已合并，其四包隔离迁移/Owner 往返证据沿用原报告。现场 `p17-05-final-preparation.json` 确认当前 `ce0dea99…` 正式 Prepare 为 PREPARED，耗时 75.024886 秒，覆盖 V179/V182/P11/V69；`p17-05-runtime-publication/forward-admission.json` 含四实例正向准入。当前依赖清单包含 NumPy 2.3.5、pandas 2.3.3、SciPy 1.17.1；previous-release 指向 `cdb0b2bbe6926ab01fbb7cb586f70b7a3a6d82b1`。这更新了旧报告中尚未正式 Prepare/发布的事实，不表示 P17 已激活。10:55:34 UTC 现场健康回执仍为 `ce0dea99…`、mode=EXECUTE，strategy/execution 均为 RUNNING、execution.enabled=true、account_recovered=true；同时 market=RECONNECTING、healthy=false。此时 market_open=false、next_open=14:30 UTC，不将账户恢复或策略 RUNNING 概括为整体健康，也不由该投影推断 P17 实例已激活。11:17:20 UTC 再次只读采样，回执 heartbeat 为 11:16:55 UTC，healthy=true、account_recovered=true、market=CONNECTED，strategy/execution 仍为 RUNNING，execution.enabled=true；四实例状态为三个 WAITING_SESSION 和一个 WAITING_NEXT_WEEK，未输出实例敏感内容。此新状态不覆盖 10:55 的历史异常，也不能证明 P17 已激活。固定资金方案维持原授权，重新读取账户前不推断已满足准入。

EXH-01/02/03 已合并；原完整日离线回放、官方只读数据连接与休市实验分别保留原范围。12:33 UTC 有界现场核查中，Alpaca Owner 仍为 factorlab-alpaca、PID 2206830、InvocationID 106e94a1d46c4c7da26d6502003b53e0；TradFi observer Owner 为 factorlab-demo、PID 2217946、InvocationID e5e36dfe25574fc0b014b9462b77ddcd，未发生本轮重启。已加载的相关服务中未见独立 EXH Owner，这不能证明其他调度入口不存在。四实例准入继承已有收据，Activated 保持 NOT_ESTABLISHED；EXH 执行资格及官方模拟盘订单生命周期保持 PENDING_EXTERNAL，开市执行证据为 PENDING_NATURAL_OBSERVATION，不以 RUNNING 或 WAITING 状态代替。未增加交易任务或资金授权。
