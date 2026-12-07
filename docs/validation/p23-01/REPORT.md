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

### 健康链路成本预检

2026-12-07 查询 Azure Retail Prices API，区域 `eastus`、USD、Consumption 价格：General Block Blob v2 Hot LRS 的写入为 $0.05/10,000，读取和 Other 为 $0.004/10,000，首档容量 $0.0208/GB-month。按 30 天、双节点各一分钟一次覆盖写入，86,400 次写入为 $0.432；Watcher 每分钟读取两节点及一次 outbox，129,600 次读取为 $0.05184。上述 $0.48384 仅为应用稳态事务，不是完整月费，还须覆盖 Functions 宿主锁租约、timer 状态、部署包、容量、网络及通知。

Functions Standard 区域价为 $0.20/百万次、$0.000016/GB-s；零价档阈值分别为 100 万次及 400,000 GB-s。订阅策略已确认 `AzureForStudents_2018-01-01`、Enabled、spendingLimit=On；[学生优惠页](https://azure.microsoft.com/en-us/free/students/) 列有 Functions 每月 100 万请求，但 [Functions 定价页](https://azure.microsoft.com/en-us/pricing/details/functions/) 将免费 grant 限定于 paid consumption subscriptions。尚未确认当前订阅计算资源 grant 的适用性，不把零价档自动算作已享有。首个消费明细请求遇到代理断连，不代表授权拒绝或免费额度为零。随后通过既有 CLI 成功查询 12 月 1–7 日消费明细并按 Functions meter 筛选，返回空列表；该结果仅表明这批已出账明细未发现 Functions 消费，不能证明未出账用量、免费计算额度资格或剩余额度。

[Blob REST 事务分类](https://learn.microsoft.com/en-us/azure/storage/blobs/map-rest-apis-transaction-categories) 确认 Acquire/Renew/Release Blob Lease 为 Other，而非 Put Blob 的 Write 费率。Functions 宿主实际事务量及通知方案尚待纳入总预算；资源创建成本门槛未通过。既有 Action Group 的 createNotifications API 仅用于测试，不能作为生产故障/恢复事件 relay。尚未创建健康存储、Function 或 relay。

预算敏感性按同一 30 天模型估算：宿主规划两份每 30 秒续约的 lease（$0.06912）、每分钟一次 timer 状态写入（$0.216）、每分钟额外三次宿主读取（$0.05184）。Watcher 的 `observe_incident` 对新样本更新 `last_sampled_at`，`watch_once` 因此在正常稳态也每分钟持久化 outbox，另需 43,200 次写入（$0.216）；原 $0.88 模型遗漏了这项。合并应用及宿主规划事务为 $1.0368；沿用容量、网络和低频通知 $0.06 的暂估预留后为 $1.0968/月，即使计算免费额度适用也超过 $1。该预留并非 Relay 确定报价，不能作为完整成本已核实的证明。这是创建前规划数量，不是已经实测的 Functions 事务量。WebJobs SDK 的 SingletonOptions 默认 listener lease 为 60 秒，SingletonManager 在租约半期续约；宿主另一份锁及实际存储事务仍须部署后计量。TODO：在不削弱持久化事件、乱序保护和每分钟监测的前提下减少宿主事务，并取得认证 Relay 的完整报价。

若不计免费 grant，以每次 512 MiB、2 秒的 Watcher 运行估算，43,200 次/月产生 43,200 GB-s，即 $0.6912，调用费另 $0.00864；补计 outbox 写入后模型为 $1.79664/月。512 MiB 和 2 秒仍是敏感性假设，不是云端实测。当前两种计算资格下都没有已核实的低于 $1/月方案，不创建计费资源；学生积分抵扣不视作新增费用为零。订阅 RateCard 对学生 offer 返回 BadRequest（OfferDurableId invalid）。第二阶段直接请求 Consumption balances 返回 404，不能据此认定免费额度为零；Consumption usageDetails 能返回明细，但不提供免费计算资格证明。Microsoft.Web eastus usages 返回 404/51021，并提示订阅可能尚未注册该 provider；这不是订阅无效或 grant 不适用的证明。免费计算资格及剩余额度仍未确认。

Azure Monitor 成功返回主 VM 2026-12-07 07:46–08:46 UTC 窗口：CPU Credits Remaining 平均 575.99661、Consumed 平均 0.309153；这是休市窗口聚合值，不是开市积分验收。

## 容量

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

## 本地回归

生产状态、应用健康发布和备份路径组合回归：`tests/integrations/test_production_status.py`、`test_app_health_publication.py`、`test_demo_cloud_backup.py`，Python 3.14，77 passed in 39.97s。该结果验证本地改动，不替代生产交付或实际外部观察目录恢复。生产清单另已移除原始 ExecStart 参数，仅输出白名单属性，避免命令行凭据泄露；包含敏感 ExecStart 投影回归及精确进程代际关联的测试 5 passed in 0.38s。

独立代码审查确认的两项问题已修正：安装器不带 `--revision` 时，隔离解释器的不可变 release 路径提供进程版本，仍要求 boot/PID/start ticks/InvocationID 和 commit 精确匹配收据；非隔离来源不据解释器路径推定版本。保留报告的 total_kept_bytes 已纳入仍在磁盘上的 unchecked 快照，另列 verified_kept_bytes。对应生产状态/备份组合回归 47 passed in 36.71s；受影响健康发布、SQLite 安全诊断及异地兼容回归 63 passed in 6.83s。

## P17 与 EXH

#398 已合并，其四包隔离迁移/Owner 往返证据沿用原报告。现场 `p17-05-final-preparation.json` 确认当前 `ce0dea99…` 正式 Prepare 为 PREPARED，耗时 75.024886 秒，覆盖 V179/V182/P11/V69；`p17-05-runtime-publication/forward-admission.json` 含四实例正向准入。当前依赖清单包含 NumPy 2.3.5、pandas 2.3.3、SciPy 1.17.1；previous-release 指向 `cdb0b2bbe6926ab01fbb7cb586f70b7a3a6d82b1`。这更新了旧报告中尚未正式 Prepare/发布的事实，不表示 P17 已激活。10:55:34 UTC 现场健康回执仍为 `ce0dea99…`、mode=EXECUTE，strategy/execution 均为 RUNNING、execution.enabled=true、account_recovered=true；同时 market=RECONNECTING、healthy=false。此时 market_open=false、next_open=14:30 UTC，不将账户恢复或策略 RUNNING 概括为整体健康，也不由该投影推断 P17 实例已激活。11:17:20 UTC 再次只读采样，回执 heartbeat 为 11:16:55 UTC，healthy=true、account_recovered=true、market=CONNECTED，strategy/execution 仍为 RUNNING，execution.enabled=true；四实例状态为三个 WAITING_SESSION 和一个 WAITING_NEXT_WEEK，未输出实例敏感内容。此新状态不覆盖 10:55 的历史异常，也不能证明 P17 已激活。固定资金方案维持原授权，重新读取账户前不推断已满足准入。

EXH-01/02/03 已合并；原完整日离线回放、官方只读数据连接与休市实验分别保留原范围。TODO：核查实际部署、独立 Owner/资金授权及官方订单生命周期，不将数据权限等同交易权限，不调整既有资金方案。
