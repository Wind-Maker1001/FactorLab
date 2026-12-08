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
| 两节点应用健康发布器 | 已安装，首次发布成功 | demo-01 PRIMARY 于 `2026-12-07T13:03:54.149297+00:00`、arm-01 STANDBY 于 `2026-12-07T13:03:54.160042+00:00` 使用各自托管身份成功写入；两个 oneshot 均 Result=success、ExecMainStatus=0。连续发布、资源及失败恢复验收待完成 |

这些是服务安装和存活证据，不代替行情、账户、策略或执行健康。

## 已证实的运维缺口

- 主节点 03:15 的 Binance 定时备份于 03:22:38 退出 1，分类为 RECONCILE_TIMEOUT；恢复检查记录 Worker PID 2100395、MainPID 2100392，alive=false。TODO：核对维护入口的实际进程归属判定与已运行健康源码，不以 PID 不同单独判故障。
- 03:30 的 Alpaca 定时备份于 03:30:24 退出 1：生产状态根混入诊断/隔离材料及非私有权限文件。核对运行、准入、账本路径引用与打开文件后，14 项非运行材料已原样迁至 `/var/lib/factorlab-alpaca-paper/p23-01-preserved-evidence`，保留服务所有者和私有权限；六份仍在使用的准入 JSON 仅收紧至 0600。原备份入口补做 `backup-20261207T082421Z` 成功，6,494,662 bytes、verified=true、command_elapsed_seconds=13.93546，未放宽备份合同。ARM 既有 `factorlab-offsite@alpaca.service` 随后成功拉取并校验同名快照，PUBLISHED、ExecMainStatus=0，耗时 7.49662 秒，解除最新副本过期错误。该份随后沿既有 `disaster_recovery recover` 完成独立隔离恢复及官方只读对账：15.46424 秒，revision 精确为 `ce0dea99…`，六份 SQLite 恢复，reconciled=true、blockers=[]、unowned_orders=0、cash_residual=0、budget.verified=true、fill_count=28。`restore-quarantine.json` 保留且 published_for_execution=false。普通周期快照仍明确不覆盖捕获后内部资金迁移、累计预算、停止状态、策略游标和 mailbox 变更；本次不据此声明可直接接管。演练目录为 `/var/backups/factorlab-alpaca-paper/p23-01-recovery-20261207T082421Z`。完整恢复结果、隔离标记、六库清单及运行耗时已持久化至同父目录 `p23-01-recovery-20261207T082421Z.receipt.json`（0600，服务身份所有）。核对无打开文件或映射消费者后已删除隔离演练目录，正式源快照保留；相邻 free 从 20,929,355,776 增至 21,021,683,712 bytes，释放 92,327,936 bytes。
- Alpaca Owner 于 08:16:28 写入 STOP，随后以 OperationalError/78 退出；补做备份的 maintenance_downtime_seconds=0，不将备份成功当作 Owner 恢复。三份核心数据库的 quick_check 均为 ok。沿原 unit 启动后 MainPID=2206830、InvocationID=`106e94a1d46c4c7da26d6502003b53e0`、active/running；未改 release 或风险配置。08:45:23 UTC 新进程健康回执确认 healthy=true、account_recovered=true、trade_stream=CONNECTED、error=null，execution=RUNNING 且 blocked_instances=[]；当前为休市时段。TODO：定位被顶层异常摘要隐藏的 SQLite 失败位置；恢复证据不替代根因修复，不覆盖金融数据库。
- 两节点应用健康发布器已安装并实际完成首次托管身份发布。主节点仅绑定三份健康回执，不向发布器暴露交易状态目录；连续运行、权限拒绝、完整字段与失败恢复验收仍待完成。
- TradFi 的既有账户恢复合同仅显式覆盖外部 task mailbox，不覆盖完整观察历史。现场观察目录为 `/var/lib/factorlab-tradfi-observer`，`samples(observed_at, day, payload)` 及单行 `lifecycle` 表，数据库约 176 MB、WAL 4,148,872 bytes，另含每日摘要和健康回执。已向原备份 unit 部署外部观察 root 和实际 mailbox 路径，维护源码在独立 `/opt/factorlab-dr/p23-01-maintenance/src`，未替换交易 Owner。首次执行因 root 协调器误用服务所有权检查而在预检失败，未停止任何服务；空间预检已改为与主状态一致的保守文件统计，实际快照仍执行严格服务身份私有检查。修正后备份回归 41 passed in 42.74s，已交付并启动原流程。本次 `backup-20261207T090212Z` 创建阶段 187.226 秒、完整性验证 201.497 秒、原隔离恢复演练 419.949 秒均已结束，随后原 prune 阶段达到 1800 秒预算，09:47:50 UTC 总任务以 BACKUP_RETENTION_TIMEOUT / ExecMainStatus=1 结束，retention.pruned_count=0、kept_valid_count=null；不将已验证快照等同于整项维护成功。快照为 203,443,605 bytes，10 个数据库，包含外部 observations.sqlite3 和实际 task mailbox。原 maintenance 回执确认停机 190.493 秒、restart_succeeded=true、reconcile_verified=true；恢复后的 execute_healthy、account_recovered、market_fresh、ready 均为 true、unknown_count=0。整个 unit 峰值内存 192.0M、swap 50.9M、CPU 7min 7.441s，不能据此声称自然开市并发验收。独立审查发现原演练仅比较库名/完整性而未比较观察内容，已补入 samples/lifecycle 的有序逻辑摘要、记录数和首末水位，以及每日摘要/健康回执摘要；含同记录数内容篡改用例的回归 41 passed in 36.71s。同一既有快照的补强内容一致性演练 `p23-01-observer-content-drill` 已通过，耗时 434.145 秒（服务身份、192 MiB、CPU 50%、idle IO、1800 秒预算）。全部 11 项检查为 true，包括 observer_match、task_mailbox_match 和隔离保护。恢复的观察记录为 samples=35,042、lifecycle=1，首水位 `2026-11-24T15:27:42.117681+00:00`，末水位 `2026-12-07T09:02:04.515482+00:00`；有序逻辑内容以及 14 份每日摘要和 tradfi-health.json 的摘要与源快照一致。完整结果已排他创建并 fsync 至私有 `p23-01-observer-content-20261207T090212Z.receipt.json`，临时恢复副本已清理。10:45:37 UTC 生产只读采样为 35,238 条，首水位保持不变，末水位已推进至 `2026-12-07T10:45:31.967577+00:00`；快照后新增 196 条，第一条为 `09:07:28.744701`，跨维护存在真实观测间隔，不声明无间断采集。Observer active/running，InvocationID=`e5e36dfe25574fc0b014b9462b77ddcd`，未见水位回退。异地语义校验及独立保留收尾均已完成，结果见下文；原维护任务仍保留失败结论。

备节点现有 `factorlab-offsite@binance.service` 于 09:45:17–09:45:52 UTC 拉取失败，原始分类为 `incomplete backup inventory`；其有效 PYTHONPATH 仍为 `/opt/factorlab-dr/binance-storage-31dd310f/src`，尚未包含外部观察 root 的新版清单合同。TODO：同步发送/接收两端既有维护校验路径后，仅拉取并验证现有快照，不重做源备份；未取得异地验收前保持失败状态。接收端已安装 P23-01 维护源码并更新原 unit 的 PYTHONPATH；重新执行仍报相同 inventory 错误，不能据源码切换推断兼容已修复。发送端使用原 restricted rrsync 只读导出，不存在另一个 Python 校验器；现已对同一快照启动隔离清单差异诊断，保持原摘要和完整性校验。保留算法已改为优先深验必要的 survivor anchors、每批最多四份过期快照、rename tombstone 后删除并支持接续，未验证留存项明确标为 unchecked；含中断删除和连续批次的备份回归 42 passed in 42.75s；已部署主节点维护源码，独立四快照上限清理批次成功，耗时 215.289172 秒，使用 192 MiB / CPU 50% / idle IO 和 1200 秒预算，不触发 Owner 停止或重新备份。新鲜深验并保护 `backup-20261207T090212Z`，删除三份超过 14 天的快照（11 月 22 日两份、11 月 23 日 03:15 一份），remaining_expired_count=0、pending_deletions=[]。其余 30 份保留项明确记为 unchecked，不冒称全部深验通过。相邻可用空间由 20,756,185,088 增至 20,806,242,304 bytes，净增 50,057,216 bytes；这是并发生产写入下的净空间变化，不是静态删除字节数。完整私有结果保存在 `/var/backups/factorlab-demo/p23-01-retention-batch-20261207.receipt.json`。原 09:47 维护失败收据不改写，本次独立保留收尾成功单独记录。指定快照沿 ARM 既有受限 SSH/托管凭据路径重新拉取后已 PUBLISHED，203,443,605 bytes，elapsed=118.492667 秒；完整物理文件清单、压缩展开摘要和 SQLite 校验通过。随后原 `factorlab-offsite@binance.service` 的 `--latest` 入口也通过：Result=success、ExecMainStatus=0，返回 ALREADY_VERIFIED、snapshot=`backup-20261207T090212Z`，elapsed=107.505852 秒。ARM 观察/任务语义验收随后通过，elapsed=259.352773 秒：35,042 samples、1 lifecycle、首末水位、有序逻辑内容摘要、14 份每日文件、健康回执和 task mailbox 均匹配；物理文件清单及摘要继续由原校验器完整验证。完整报告已 fsync 保存至 `/var/backups/factorlab-offsite/binance/p23-01-offsite-20261207T090212Z.receipt.json`（0600，备份服务身份所有），未再次执行恢复演练。此前相同 inventory 错误未在指定路径和随后原入口中复现，具体首次失败原因尚未证实，不仅凭源码切换虚构归因。

## Function 实际调用可观测性（Entra 验收前的历史批次）

ARM 注册信息确认仅有 `check_application_health`，入口为 `function_app.py` 中同名函数，绑定为 `timerTrigger`（`0 * * * * *`、useMonitor=true），isDisabled=true，invoke_url_template=null；不存在 HTTP Trigger。此前 HTTP 200 `{}` 来自 Functions 管理状态路由，不是 Watcher 代码返回。Python worker 和私有包 SystemAssigned 加载设置已确认。当前没有 Application Insights 配置项，也没有该 Function App 的诊断设置；不能声称已取得 AppTraces、Requests、Exceptions 或 Dependencies 执行证据。

正式入口直接访问生产 Outbox。隔离诊断包 `watcher-diagnostic-v1.zip` 已上传并加载，SHA-256 为 `3386057b6ebebb661e99314c7219c07e41c06ea4a37931463dd21a399bfc3870`；新增 `watcher_diagnostic` Admin 认证 HTTP Trigger 已由运行时注册信息确认，正式 Timer 仍 Disabled。诊断状态机仅在内存运行，通知禁用，回执使用独立诊断对象。尚未发出诊断 HTTP 请求：一等 ARM listkeys 返回 Host InternalServerError；hostruntime 代理密钥 GET 明确不受支持，日志文件访问被 extensions API 拒绝。Host 同时实读为 Running，不能把这些接口错误归因为登录失效。TODO：查明管理密钥获取失败原因并完成一次含 InvocationID 的隔离调用。FUNCTION_INVOCATION_OBSERVED、FUNCTION_EXECUTION_VERIFIED、PACKAGE_READ_VERIFIED、OUTBOX_PERMISSION_VERIFIED 和 WATCHER_VERIFIED 均未通过。

## Function Host 密钥存储定向取证

2026-12-07 最新已发生的 `Microsoft.Web/sites/host/listkeys/action` 于 `13:29:12.6312754Z` 开始，`13:29:13.1000256Z` 失败。Correlation ID 为 `e81a47ae-84c0-45d3-8315-6d2a61137b57`；失败 Activity Event ID 为 `8e6fe282-ed52-4188-96d7-42ef00b6576b`，不是 HTTP Request ID。Activity Log 和该次现存 CLI 命令日志均未记录 HTTP Request ID，保留 UNKNOWN。完整脱敏错误为：

```json
{"Code":"BadRequest","Message":"Encountered an error (InternalServerError) from host runtime.","Target":null,"Details":[{"Message":"Encountered an error (InternalServerError) from host runtime."},{"Code":"BadRequest"},{"ErrorEntity":{"Code":"BadRequest","Message":"Encountered an error (InternalServerError) from host runtime."}}],"Innererror":null}
```

三侧时间线：ARM 在 `13:26:19.6143256Z` 的 trigger sync、`13:27:13.1776587Z` 和 `13:29:13.1000256Z` 的 listkeys 均报告 Host InternalServerError。Host 最近状态读取为 Running，版本 `4.1055.300.26527`、实例 `0--d81327af-53a1-4d81-ba8f-1fd6e5fd1b33`；未取得与上述请求对应的 Host 异常栈，Running 不证明 Secret Repository 初始化成功。Storage 聚合指标在 `13:12–13:27Z` 多个分钟出现 `GetContainerProperties / AuthorizationError`，其中 `13:27Z` 为 4 次；查询截至 `13:28:12Z`，未覆盖最新 `13:29Z` 请求。聚合指标不含 principal、container 或 request ID，不能证明与某次 Host 请求同源。此前隔离权限探针产生的 GetBlob/PutBlob/DeleteBlob 授权失败另行保留，不归入 Host 根因。

已确认 Function 使用 SystemAssigned 身份 `4619e545-1e0d-4484-a117-1b572f43ee90`；没有显式 `AzureWebJobsSecretStorage*` 设置，没有 Application Insights 配置、Function 诊断设置或 Blob 诊断设置。两 Host 容器追加 metadata read 后，首次 listkeys 仍失败；不能据此确认角色传播完成，也不能把容器属性授权失败认定为唯一根因。已排除“没有任何 Host 运行”和“没有诊断函数注册”；ARM 返回的是 Host 错误而非本次操作的 ARM RBAC 拒绝，代理密钥 GET 的不支持错误也不是登录失效证据。

实际非秘密配置值为 `AzureWebJobsStorage__accountName=flp23healthc2fde7`、`AzureWebJobsStorage__credential=managedidentity`；未设置 clientId 或 managedIdentityResourceId。现存 App Service 日志配置确认 applicationLogs 的 fileSystem、azureBlobStorage、azureTableStorage 均为 Off，HTTP 日志、详细错误及失败请求跟踪均关闭，不能从这些日志渠道追溯该次异常。Storage 网络规则 defaultAction=Allow，无 IP/VNet 限制，publicNetworkAccess 属性为 null；未发现显式防火墙拒绝配置，但这不证明实际请求网络成功。

故障定位为 **ARM 转发的 Host Runtime 密钥管理路径返回 500**，根因分类 **UNKNOWN**。Secret Repository 配置、Storage 身份认证/授权、网络和平台内部错误尚未由逐请求日志区分。TODO：取得 Host Secret Repository / AzureWebJobsStorage 初始化异常及关联 Storage 错误码后，才确定最小修复。现有证据不支持继续尝试权限组合。

### 最终定向取证：现有日志能力

对历史窗口 `2026-12-07T13:10:00Z–13:35:00Z` 读取现有平台探测器，无故障复现、无配置修改：

- `functionkeysoperations` 返回 Secret Storage Location 为 `Blob / azure-webjobs-secrets / factorlab-health-watch-c2fde7`；Last 10 Events 为 `No event found in the specified time range.`，不是 Secret Repository 正常证明。
- `FNAPPDiagnosticEvents` 返回 `No diagnostic events were reported for this Function App during the selected time period.`。
- `functions_mi` 确认身份连接完整、配置值格式有效；Host Issues 为 0 errors / 40 warnings，Breakdown 全部来自 `Microsoft.Azure.WebJobs.Script.Diagnostics.HealthChecks.TelemetryHealthCheckPublisher`，InnerExceptionMessage 为空。原始样例仅包含截断的 `Process reporting unhealthy: Unhealthy ...`。探测器的 `Storage RBAC issue: Detected` 及 Blob Data Owner 建议没有附对应主体、资源、Storage Request ID 或原始拒绝异常，不能提升为根因或作为扩权依据。
- `LinuxLogViewer` 返回已禁用，建议使用 Portal Advanced Tools；先前 SCM/VFS 访问未取得日志。`functionappdownanderrors` 本次读取因客户端代理连接关闭失败，不归因为 Azure Host 异常，不自动重试。
- `functionExecutionErrors` 和 `AvailabilityAndPerformanceFunctionApp` 返回 `check_application_health` 在 `13:15Z` 分钟内有 1 次成功执行，后者报告 155 ms；没有 InvocationID、逐次开始/结束日志或诊断回执。这是新增平台聚合执行证据，不替换先前特定窗口的零指标事实，也不满足完整执行验收。

该 App 实际暴露 `FunctionAppLogs` 资源日志类别；当前没有 Diagnostic Setting。订阅资源清单存在一个 Log Analytics workspace：`defaultworkspace-c2fde7b9-2627-422d-bc8b-b7ff32b315f5-eus`，实际 location 为 `malaysiawest`，不能由名称推断 eastus；没有 Application Insights component。

[官方日志流文档](https://learn.microsoft.com/en-us/azure/azure-functions/streaming-logs) 明确内置文件日志流不支持 Linux Consumption，Application Insights Live Metrics 支持所有计划。[资源日志文档](https://learn.microsoft.com/en-us/azure/azure-functions/monitor-functions) 支持通过 Diagnostic Settings 将日志送入 `FunctionAppLogs`。只发现类别不等于日志已可用。[监控配置文档](https://learn.microsoft.com/en-us/azure/azure-functions/configure-monitoring) 和 [设置文档](https://learn.microsoft.com/en-us/azure/azure-functions/functions-app-settings) 明确修改 app settings（含 host.json override）默认导致 Function App 重启。

最小候选为原 App 的 `FunctionAppLogs` 临时导出到现有 workspace，不新增 AI component、不修改部署包/MI/Storage/RBAC；先确认接收与查询能力，再决定是否需要 Error 级 app-setting override。导出会把日本区域日志发送到 Malaysia West 并产生按量摄入；不能把默认日志导出称作仅 Error 过滤。若需要 override，则涉及 Host 回收，启用和恢复均可能重启，必须先确认无关键执行并确定有界维护窗口；当前未执行。回滚只删除本次临时诊断设置，并仅恢复本次更改的设置，不改共享 workspace 全局保留策略。workspace 已核实为 PerGB2018、保留 30 天、dailyQuotaGb=-1（没有日摄入上限），摄入和查询公共入口 Enabled。接入前需确定跨区数据接收和 30 天保留是否可接受；不能擅自更改共享 workspace 的额度/保留配置。实际摄入量、费用、当前内存变化尚无新增测量；本轮未启用日志摄入，未产生本轮新日志存储量。TODO：确定临时接收端及维护方案后验证日志确实可查询，才允许一次密钥路径复现。

### ACS 集成、邮件投递与正式 Timer

同一 incident 的 FAULT 从0开始、ESCALATION 与 RECOVERY 使用递增 revision。ACS 异步发送路径在复发时保留可能已经提交的恢复，追加下一 revision 的 FAULT，不能撤销后漏报复发。源码、回归和云端隔离故障0/恢复1顺序均已验证。正常负载为60封/月，900封仅作异常风暴敏感性；达到预算发送上限时保留 Outbox 并有界退避。

`273fb451` 与远端原分支一致，已 fetch 最新 main 并确认 `93cb75dd` 是当前 HEAD 的祖先。ACS 发送适配器集成现有 Watcher，复用其 SystemAssigned MI 和 Blob Outbox，不创建独立 Relay Function App。2026-12-08 已在原学生订阅创建专用 Email service `factorlab-health-email-c2fde7`、Communication service `factorlab-health-acs-c2fde7` 及 Azure-managed domain；资源为 global、数据位置 Asia Pacific，域 SPF/DKIM/DKIM2/DMARC 验证通过，已关联到专用 ACS。

Email 零售价为 $0.00025/封、$0.00012/MB。集成模型以60封/月正常负载，另留60次重复发送尝试、适配器计算、条件读写、1 GB审计存储、网络/token/额外宿主操作和有界验收日志预算；补入本次查明的 Timer Create Container 请求后，合计规划 $2.074984/月、$24.899808/年，不扣赠送配额或学生额度，超过 $2/月预算 $0.074984。月度发送尝试上限120，超限保留 Outbox 到下一月；900封风暴仅敏感性情景，不能自动全量发送。数量和10 KB传输均为规划假设，不称实际账单。资源创建已证明原学生订阅可用；邮件计量实际抵扣学生额度尚未出账。完整计算见 health-cost.json。

[官方限额](https://learn.microsoft.com/azure/communication-services/concepts/service-limits#rate-limits-for-email)：Azure-managed domain 每订阅5封/分钟、10封/小时，状态查询10次/分钟、20次/小时。发送操作 Succeeded 只代表已出站等待投递，不代表接收端收到。[Repeatable Requests](https://learn.microsoft.com/en-us/rest/api/communication/repeatable-requests) 明确适用于 Email Send API：`Repeatability-Request-Id` GUID 与原始 UTC IMF-fixdate `Repeatability-First-Sent` 必须持久化，窗口五分钟，超窗412；Operation-Id 仅用于长操作关联。适配器发送前条件持久化原请求、两个GUID和首次时间，不确定结果先 GET 原 operation，只有窗口内原 operation 404 才允许至多一次原请求重放；无法确认保留 DELIVERY_UNKNOWN，不以本地标记宣称跨系统 exactly-once。

[官方 Managed Identity 邮件示例](https://learn.microsoft.com/en-us/samples/azure-samples/communication-services-dotnet-quickstarts/email-sample-send-email-with-managed-identity/) 明确自定义角色包含 CommunicationServices Read 与 Write 即可，不需要照搬 SMTP EmailServices Write。已创建角色 `833289cc-60c5-4ee6-8f78-2f59a8c21dc8`，仅这两个 Actions；赋权 `f2b632d2-0b74-5acd-948d-a0a8ad967f0b` 仅位于专用 ACS 资源，成员为现有 Watcher MI。授权模型为 RESOURCE_SCOPED_MINIMUM_RBAC，非 STRICT_SEND_ONLY。2026-12-08T01:55:43Z 云端 Watcher MI 已成功 POST 并取得 PROVIDER_ACCEPTED，证明该最小角色可实际发送；此时尚未确认发送操作完成或最终投递。隔离故障 incident `3642df77-8ca1-41cb-a1ba-2962a6470050`、revision0、operation `3600ee38-6656-4713-972b-24e62ae9e12b`，Function invocation `2d01d9a0-4757-40a9-968b-05bc7c94d56d`。适配器、健康发布和 Function 受影响测试57项通过（0.57秒）。独立审查发现并已修复重放时间检查过旧、异步恢复发送后复发丢通知、验收与正式配置覆盖导致配额账本分离三个问题；最终功能提交 `131b1b8acc2f280d49bdf56bc85967c617ea76d6` 复审未发现剩余可验证缺陷。新的不可变包 `watcher-acs-integrated-v1.zip` 已上传一次并配置，SHA256 `f43d970a38e1735078704dbb1b009ad97d969ef10054d9f5d91a0294a3bab303`、ETag `0x8DF54CE4B14BAC3`，真实隔离调用已加载运行。ACS 投递及 Function 执行临时日志已导出到既有 workspace，验收结束删除。故障与恢复各仅 POST 一次，后续分别 GET 原 operation 确认 SEND_OPERATION_SUCCEEDED，未重新生成请求身份。实际重复健康 fixture 返回零事件，未新增发送。无 ACS 角色的 arm MI 发送返回401/Denied by the resource provider，未扩权。02:02:39Z 关闭查询已关联两份最终 DeliveryStatusUpdate：故障 Delivered 于01:55:50.231Z，恢复 Delivered 于01:57:18.943Z；01:59:36Z 的较早查询只看见恢复 OutForDelivery，保留其时点区别。关闭快照包含1752 billable bytes，按 $2.691/GB 约 $0.000004714632，不是最终账单。ACS 临时导出已删除。两份送达报告取得后曾启用原有一分钟 Timer。平台注册确认 isDisabled=false，但02:09:01Z 查询未取得 Timer 日志；平台执行探测器在01:50–02:10Z窗口也未检测执行，该窗口包含已有成功 HTTP 回执，故不据此证明 Timer 未运行。当前未满足两个真实调度 InvocationID 的验收，根因 UNKNOWN。已恢复 Timer 禁用，并删除验收 ID、临时 Information overrides 与 Function 日志导出；保留已交付 ACS 包和审计。Function 摄入快照14条、11776 billable bytes，约 $0.000031689216；本地运维身份 Outbox 读取拒绝，未扩权或使用账户密钥。TODO：修复调度证据链并取得两个真实 Timer InvocationID，不能以配置启用或手动调用替代。

### 正式 Timer 定向修复（2026-12-08）

02:18:40Z 开启有界监听器日志，复用既有 workspace；ACS 包及57项回归保持冻结。live Host 的一分钟 Timer 绑定、useMonitor=true、isDisabled=false 与 ARM 注册一致，未发现需重新 trigger sync 的证据。Host ID 为 `factorlab-health-watch-c2fde7`，运行时 `4.1055.300.26527`；Host 状态 Running、函数 status 无错误不等于调度成功。执行过一次 Function Host 回收，未触碰交易 Owner。

实际日志在02:19:29Z记录 Timer listener started，同时 `StorageScheduleMonitor.UpdateStatusAsync` 经 `GetStatusBlobClient`、`BlobContainerClient.CreateIfNotExistsAsync`、`ContainerRestClient.CreateAsync` 返回403 / AuthorizationFailure，Storage Request ID `cc5f292f-e01e-0061-3bba-86357f000000`、client request ID `7fa93a82-4f45-4aec-bccb-30701ff1d92a`。初始 Last/Next/LastUpdated 均为 null。该异常证实容器创建操作阻断调度状态更新，不证明监听器未启动，也不能单独解释尚未取得 InvocationID。

[官方 Timer 文档](https://learn.microsoft.com/en-us/azure/azure-functions/functions-bindings-timer) 对身份式宿主存储建议 Storage Blob Data Owner；实际最小修复未照搬其账户级权限。02:26:44Z 创建宿主专用角色 `0b1af77e-95f4-4951-816b-0861b0e81393`，仅含 `Microsoft.Storage/storageAccounts/blobServices/containers/write`，赋权 `1527c9b4-5c76-4d93-9d9b-c6b3ab60dcf2` 仅在既有 `azure-webjobs-hosts` 容器，主体仍为 Function MI。保留原有宿主 blob read/write 和 containers/read，不修改应用健康状态或 Outbox 角色，不授予删除、账户级数据权限或密钥权限。修复后的调度验证结果见本节收尾记录。历史 Host Key 异常没有相同请求级证据，共同原因保持 UNKNOWN。

云端再次读取已核实赋权主体和精确容器作用域，修复后 Host 于02:30:19Z回收。独立权限复审未发现可验证缺陷；containers/write 也允许该宿主容器属性和元数据更新，不称 create-only。两节点当前发布水位分别为 demo-01 `02:28:15.253164Z`、arm-01 `02:28:12.311428Z`，均 PUBLISHED、退出码0；未扩展为 Publisher 完整验收。延迟入库日志已取得修复前真实连续调度：02:20Z invocation `49d35265-0fa2-4439-b47f-8d79a7cab4b0`、02:21Z invocation `f79f8662-7107-48ec-873b-d3171ffc15c8`，同时仍报状态写入403，不能作为修复通过证据。

[Create Container 官方计费表](https://learn.microsoft.com/en-us/rest/api/storageservices/create-container#billing)将其计为 List and Create Container operations；2026-12-08 Retail Prices 日本东 General Block Blob v2 / Hot LRS / LRS List and Create Container Operations 为 $0.05/万次。补入每分钟一次、30天43,200次请求的规划费用 $0.216 后，总额为 $2.074984/月，超过原预算。本轮仅修正漏项，不改通知架构或实施新的成本优化。02:43:16Z完成唯一一次关闭查询，返回64条记录，最新事件02:34Z；其中 `_IsBillable=true` 的字节合计0，仅代表该返回快照，不是最终账单。02:43:42Z已成功禁用 Timer、删除四项日志覆盖和 `p23-timer-listener-bounded` 导出。

修复后两个整分钟连续调用均成功：02:31Z `30f683dd-ca6d-4a77-958f-c40b6a90baf4`（149 ms）、02:32Z `5cfa8a36-4376-4d59-b325-10edc8ce41b3`（164 ms），Host instance `054f6290-c2a2-4efb-a260-9ae40c4fc465`。两次均有 Timer fired、ScheduleStatus、Executing 与 Executed/Succeeded 记录；未返回独立 Host.Results 行。后继 Host `a201f8cf-358b-4aac-aa1a-5d6b5cc91ac7` 于02:33:25Z读回 Last=`02:32:00.0000807Z`、Next=`02:33Z`，执行一次 past-due catch-up，再于02:34Z成功执行，证明调度状态跨 Host 持久化。返回窗口无 Error，原 CreateContainer403已在该窗口消失；无须扩展至账户级 Blob Data Owner。

实际状态读取证据来自未修改的正式入口成功完成：该路径同步读取生产健康状态及 Outbox，异常会使调用失败；没有新增逐对象读取回执。返回窗口没有事件 acknowledgment 日志，不把日志缺席解释为 ACS 零发送，也不重复故障/邮件实验。完整健康读取水位及自然通知审计尚不足以单独通过整体 WATCHER_VERIFIED。调度子项已验证，持续启用因修正后的预算超限保持关闭；Host Key共同原因仍UNKNOWN，Dot外部验收单列不变。定向验证为实际容器作用域读取、修复前403与修复后连续执行及跨Host重载；ACS57项回归及代码未修改，未重复运行。

### Entra 安全入口与执行验收（批次 A/B）

批次 C 有界补充采集：两节点在 `14:16–14:26Z` 持续发布成功。demo-01 最新 `14:26:08.961766Z`，发布服务 InvocationID `980224e7c0b44e39b6a463e179e071d4`，CPUUsageNSec 376,762,000；独立发布 timer inactive，不能将其等同于发布停止，最近分钟发布日志持续存在。arm-01 最新 `14:26:32.320479Z`，InvocationID `ce03c32b0002461c8665d64e4c2ec3ba`，CPUUsageNSec 217,557,000；timer active/waiting，配置一分钟，实测相邻周期约 65 秒。两节点 MemoryPeak 未记录，不推算峰值。发布失败恢复和完整代际字段验收未完成，PUBLISHERS_VERIFIED 保持 false；未重启或重新部署任何生产服务。

最新功能提交 `5d5c3d7a1589ab01735254f77432aac4aa5b3c04` 的七文件独立只读审查已完成，审查文件与该提交一致，未发现已验证的正确性或安全缺陷；该范围不代表整个 P23-01 专项独立审查完成。

本次临时日志导出已于 `14:15:47.641377Z` 删除，`Host.Startup` 临时 override 于 `14:15:55.529871Z` 移除；平台认证保持启用，未请求启用 Timer。关闭前 `14:15:36Z` 查询观测到 35 条 billable 日志、34,783 bytes，按 $2.691/GB 计算摄入零售金额约 $0.00009360。这是当时已摄入日志的测量，不是最终账单或迟到记录总量；未将学生额度抵扣与零售成本混为一谈。

已建立独立单租户 `FactorLab-Health-Watcher-API`（appId `7901b1df-1847-472b-9dfe-67465adce609`，SP `50a7812b-1378-4e38-b7dd-85cc4b386e35`），无 client secret、无新增 Azure RBAC。`13:57:38Z` 应用 authsettingsV2：RequireAuthentication、Return401、精确受众与租户、demo-01 MI 的 client/object ID 双重白名单、无 excludedPaths。修改时原 Admin Trigger 保持不变。初始回滚读取遭客户端 TLS EOF，未执行 PUT；后续使用此前已观测的 disabled/no-AAD/no-global-validation 基线执行首次 PUT 成功，不把该 TLS 错误归为 Host 错误。回滚须先恢复旧 Admin 包，再关闭平台认证。

`13:58:16–19Z` 实际平台探针：两 VM 无 Token 请求均 401；arm-01 有效目标受众 Token 返回 403；demo-01 有效目标受众 Token 请求 `/.auth/me` 返回 404，未证明函数代码执行。Token 只在 VM 内存使用，回执仅保留 oid/appid/aud/tid。该轮平台探针没有执行函数；后续实际路由调用证据见下文。

临时 Diagnostic Setting `p23-watcher-bounded-execution` 已创建，将 FunctionAppLogs 发往获准的现有 workspace；`14:00:59Z` 查询成功但 0 行，日志交付未验证，不发诊断 POST。Malaysia West Analytics Logs 非免费分段零售摄入价为 $2.691/GB，不能套用 Basic Logs 价格或假定免费配额；实际费用以 billable bytes 为准。临时导出结束后删除，仅保留既有 30 天策略，不修改共享 workspace。`14:05:45Z` 查询已取得 Host OptionsLoggingService 的 `13:56:28Z` / `13:58:18Z` 记录，日志交付渠道实际可用；这不代表已取得函数 InvocationID。

新包 `watcher-diagnostic-entra-v2.zip`（3,389,358 bytes，SHA-256 `3a6801a91a6accddcd7828f696ce9a455de8df29daf6fef813c58f69992e00fb`，ETag `0x8DF546AA62BD54B`）于 `14:01:54Z` 单次上传，保留 v1；包切换进行中。入口改为平台认证后的无 Function Key 模式，隔离探针读取旧私有包 SHA/ETag、验证 Function token 的非秘密身份 claims、在 UUID 对象上创建/读取/条件更新及删除拒绝，状态容器拒绝探针不触碰实际节点对象。默认 Error 日志，诊断类别与 Host.Results 保留必要执行记录。现有与新增隔离测试共 43 项通过；不代替云端验收。加载后 Host 返回 Error：`System.Private.CoreLib: Access to the path '/home/site/wwwroot/host.json' is denied. Permission denied.`；ZIP 元数据检查发现新写入文件为 0600，原包 host.json/入口为 100666。尚未发出诊断 POST。原 Admin 包设置已回退，保留 Entra 认证和禁用 Timer；这次部署权限故障不与历史 Host Key 故障混同。权限纠正包仅修改 ZIP 元数据：文件 0644、目录 0755，内容不变；SHA-256 `96b855111c7a7a8861183343ef5a1bd4db9ee64bcfa5f4465cb14c7e7906ed33`。纠正包于 `14:07:09Z` 单次上传，ETag `0x8DF546B61DD7F63`；加载后 Host Running、Timer 禁用。打包、诊断与健康发布受影响回归共 44 项通过。

`14:08:39–40Z` 对实际诊断路由的 POST：匿名请求 401，arm-01 有效且受众正确的非授权 MI 请求 403。随后 demo-01 MI 仅发出一次授权 POST，HTTP 200，运行时 `context.invocation_id` 为 `6fb34eff-0c4b-4528-a0e4-b22c54b62a91`，函数开始/结束为 `14:09:04.262593Z` / `14:09:04.600779Z`，探针及内存状态机耗时 338.19 ms（不含随后独立回执持久化与响应）。HTTP Request ID 未提供，保持 UNKNOWN。

函数实际取得的 Storage token 对应 SystemAssigned principal `4619e545-1e0d-4484-a117-1b572f43ee90`，audience 为 `https://storage.azure.com/`。该身份 GET 私有 v1 包返回 200，SHA 与预期 `3386057b6ebebb661e99314c7219c07e41c06ea4a37931463dd21a399bfc3870` 相符，ETag `0x8DF5465864F5D4E`，Storage Request ID `84c8d56e-301e-00a9-6854-86d74e000000`。在 `diagnostic-5f69d189-fa22-4b78-be92-4c043d00d1d6-permission.json` 上条件创建/读取/If-Match 更新/再次读取分别返回 201/200/201/200，内容均验证；DELETE 返回 403 `AuthorizationPermissionMismatch`（Request ID `52441c64-d01e-00b1-1854-860829000000`）。状态容器同名隔离对象 PUT 返回相同授权拒绝（Request ID `179ffe17-601e-008b-7a54-861251000000`）。完整逐项 Request ID 与 ETag 保存在 production-status.json。正式节点对象、生产 Outbox 均未修改，通知关闭；独立诊断回执已持久化。

安全调用路径、真实 Function 身份和隔离权限已取得执行回执。`14:09:38Z` 按该 InvocationID 查询 Host 日志为 0 行；`14:14:40Z` 查询已返回同一 InvocationID 的 Host 开始、用户开始、用户完成及 Host 成功四条记录，HostInstanceId `21aa9e41-ae98-45b8-8ae4-315d64ece199`，Host 总耗时 382 ms。执行日志关联已验证；两次查询界定了摄入可见性延迟，未重复调用。Host Key 根因仍为 UNKNOWN，完整 Watcher 与 Timer 验收尚未通过。独立只读代码审查覆盖入口、探针、日志配置、平台认证、ZIP 权限规范化及两份新增测试，未发现已验证的正确性或安全缺陷。

`14:01Z` 现场 publisher：demo-01 Result=success/exit=0，InvocationID `46085dcb0ad5417390406354c254358c`；arm-01 Result=success/exit=0，InvocationID `296bf07f9c26495e917206c414b4855e`，最近相邻周期均 PUBLISHED。不重复部署。当前资源组未发现 Communication 或 Logic Apps Relay 资源；投递入口仍未落实，不能因诊断单次调用成功就启用缺少正式通知配置的 Timer。

## ARM 单工作区隔离恢复

arm-01（Standard_B2pts_v2、aarch64）使用现有异地 `backup-20261207T090212Z` 完成单工作区隔离恢复，耗时 385.886682 秒，11 项数据库、账户、控制、预算、mailbox、观察内容及秘密排除检查全部通过。恢复包含 35,042 条 samples 和 1 条 lifecycle，首末水位及每日文件内容匹配。隔离标记保留，execute lock 被拒绝，GET-only lock 允许，C05 对恢复副本和备份的交接均被阻止；published_for_execution=false，源快照保留，演练副本已清理。该路径记为 ARM_ISOLATED_RECOVERY_VERIFIED，不改变主节点 CAPACITY_BUDGET_VERIFIED=false。

进程 RSS 内核高水位 47,900 KiB，用户/系统 CPU 时间分别 32.109264/17.773061 秒；边界采样最低 free 为 50,988,548,096 bytes，清理后 52,275,404,800 bytes。采样中进程 VmSwap 为零，I/O PSI 显著，不能将边界磁盘/PSS/Swap/PSI 当作连续峰值。TODO：补齐恢复时间窗 CPU Credits 证据；故障注入尚未执行，不将正常路径成功等同于失败路径验收。

## Azure 现场核实

Japan East 现有 Linux Y1 计划 `factorlab-health-consumption` 实读为 Ready。健康存储 `flp23healthc2fde7` 已创建成功，公共 Blob 和 Shared Key 访问均禁用；`factorlab-app-health`、`factorlab-app-health-monitor` 两容器均为私有。两 VM 已分别获授自定义 `FactorLab Health Receipt Write`：仅 Blob write 数据权限，容器范围 ABAC 分别限制 `demo-01.json` 与 `arm-01.json`；实际跨对象拒绝验证待完成。Watcher `factorlab-health-watch-c2fde7` 首次创建请求因 TLS EOF 中断，随后 ARM GET 明确返回 ResourceNotFound；后续创建成功，资源状态 Running，系统身份为 `4619e545-1e0d-4484-a117-1b572f43ee90`。私有部署包上传返回 HTTP 201，已配置 SystemAssigned 托管身份读取包；云端函数索引识别 `check_application_health`（python、disabled=true）。定时器保持禁用，Timer 实际触发和身份下的数据访问验收待完成；资源 Running 和函数索引成功不代表健康检查已运行。两节点发布器已部署并首次发布成功；主节点复用既有分钟健康触发器，备节点启用独立 oneshot timer。13:03–13:05 UTC 两节点各取得三次时间戳严格递增的成功发布，journald 记录各次独立 InvocationID。实际 VM 身份对隔离非所属对象 PUT、DELETE 均返回 403 AuthorizationPermissionMismatch，自身对象 GET 也被拒绝；针对正式对象带不匹配 ETag 的跨节点 PUT/自身 DELETE 返回 412，不能作为权限拒绝证明。认证 Relay 尚未部署，通知尚未实际送达。现有 `factorlab-alerts` 邮件接收器不代替认证 Relay，Network Watcher 不代替应用 watcher。

Dot 现有证书主体在两 VM 范围已有 `FactorLab Dot VM Read`，包含 VM/instanceView 和指标定义/值读取。主 VM 系统身份已有权限仅覆盖两块磁盘 Reader，备 VM 初查无身份。已创建仅含 metricDefinitions/read、metrics/read 的 `FactorLab VM Metrics Read`。首次启用备 VM 身份请求遇到 TLS EOF；读取确认 identity=null 后，通过 ARM PATCH 成功启用系统身份。两节点身份现已分别取得仅限自身 VM 范围的该指标角色，未扩大 Dot 权限，未关闭 TLS 校验。两 VM 托管身份实读已通过：备节点 08:51:15 UTC 返回 Remaining 窗口平均 629.75、Consumed 平均 0.005167；主节点首次实读仍为 403，随后诊断请求使用同一主体及原缓存令牌已返回 Success，07:51–08:50 UTC 分钟 Remaining 为 575.84–576。中间未再修改授权；该现象与授权传播一致，不扩大角色。

### 学生额度与全订阅资金预测（2026-12-07历史快照，US$2旧上限）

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

健康完整链路现已交付：既有Publisher持续发布与Dot新鲜对象读取、正式Timer连续调度及跨Host持久化、ACS隔离Delivered和生产自然通知操作成功分别具备证据。正式Timer在新预算及当前学生额度核实后恢复。Dot认证云端读取、水位和Outbox审计已由交付回执验证，不再沿用早期未部署结论。

已通过的功能和权限审查继承原范围，最终独立证据审查已完成，指出的历史/当前状态混用、旧资金预测标签和投递验证作用域问题已修正。自然开市观察、历史未知摘要、OperationalError和Host Key UNKNOWN移交常态运维，不阻塞已完成的工程交付；容量及版本溯源未通过事实不改写成通过。

## P17 与 EXH

#398 已合并，其四包隔离迁移/Owner 往返证据沿用原报告。现场 `p17-05-final-preparation.json` 确认当前 `ce0dea99…` 正式 Prepare 为 PREPARED，耗时 75.024886 秒，覆盖 V179/V182/P11/V69；`p17-05-runtime-publication/forward-admission.json` 含四实例正向准入。当前依赖清单包含 NumPy 2.3.5、pandas 2.3.3、SciPy 1.17.1；previous-release 指向 `cdb0b2bbe6926ab01fbb7cb586f70b7a3a6d82b1`。这更新了旧报告中尚未正式 Prepare/发布的事实，不表示 P17 已激活。10:55:34 UTC 现场健康回执仍为 `ce0dea99…`、mode=EXECUTE，strategy/execution 均为 RUNNING、execution.enabled=true、account_recovered=true；同时 market=RECONNECTING、healthy=false。此时 market_open=false、next_open=14:30 UTC，不将账户恢复或策略 RUNNING 概括为整体健康，也不由该投影推断 P17 实例已激活。11:17:20 UTC 再次只读采样，回执 heartbeat 为 11:16:55 UTC，healthy=true、account_recovered=true、market=CONNECTED，strategy/execution 仍为 RUNNING，execution.enabled=true；四实例状态为三个 WAITING_SESSION 和一个 WAITING_NEXT_WEEK，未输出实例敏感内容。此新状态不覆盖 10:55 的历史异常，也不能证明 P17 已激活。固定资金方案维持原授权，重新读取账户前不推断已满足准入。

EXH-01/02/03 已合并；原完整日离线回放、官方只读数据连接与休市实验分别保留原范围。12:33 UTC 有界现场核查中，Alpaca Owner 仍为 factorlab-alpaca、PID 2206830、InvocationID 106e94a1d46c4c7da26d6502003b53e0；TradFi observer Owner 为 factorlab-demo、PID 2217946、InvocationID e5e36dfe25574fc0b014b9462b77ddcd，未发生本轮重启。已加载的相关服务中未见独立 EXH Owner，这不能证明其他调度入口不存在。四实例准入继承已有收据，Activated 保持 NOT_ESTABLISHED；EXH 执行资格及官方模拟盘订单生命周期保持 PENDING_EXTERNAL，开市执行证据为 PENDING_NATURAL_OBSERVATION，不以 RUNNING 或 WAITING 状态代替。未增加交易任务或资金授权。

### P23-01 最终交付：预算授权与额度刷新

健康监管上限调整为 US$2.50/月、US$30/年，优先使用现有 Azure for Students 额度。现有 US$2.074984/月、US$24.899808/年模型处于新上限内，月度余量 US$0.425016，不实施架构或成本优化。此前因 US$2 上限而禁用 Timer 的结论属于历史批次。

2026-12-08重新获准读取余额与 lots 成功：Azure for Students、Enabled、spendingLimit=On；账面US$100，待抵扣US$4.23，预计可用US$95.77，额度到期2027-11-22 14:54:02 UTC。此前TLS连接失败已解除，未绕过证书验证。正式Timer的Disabled=false配置更新成功。逐对象水位及自然通知审计已由后续Dot云端回执补齐，最终审查见本节收尾。

### Dot生产读取及工程收尾

2026-12-08 13:32:56–13:33:25 UTC，Dot现有Entra证书取得Storage audience授权，认证HTTP200；两节点状态、watch.json、生产email前缀完整枚举及唯一审计对象均HTTP200。原始脱敏回执保存在 `P23-01-Dot-Production-Read-Receipt-20261208.json`，包含各请求时间、Storage request ID和对象ETag；无生产写入或触发通知。DOT_CLOUD_READ_VERIFIED=true，证书到期2027-03-02 18:41:41 UTC的续期转常态运维。

demo-01 PRIMARY样本13:33:06.183136Z、读取时年龄7.1秒；arm-01 STANDBY样本13:32:12.313205Z、年龄64.3秒，均为schema1、180秒有效期内。Watcher两条demo水位均为13:32:06.089795Z，两条arm水位均为13:32:12.313205Z；watch.json于13:33Z更新，pending_events为空。demo读取样本比Watcher水位更新一个发布周期，不要求并发读取完全相同。已有连续发布、身份权限及本次真实新鲜对象读取合并支持Publisher交付验收，不重做失败恢复注入实验。

生产自然故障incident `e80d2743-1b74-4b72-9ccb-d7bcdf944009`，demo-01/APPLICATION、FAULT revision0，Watcher reported=true；独立审计operation `aa4d87f6-678e-44da-aa69-0bdace463b3e` 为SEND_OPERATION_SUCCEEDED，provider_accepted/operation_succeeded=true，POST一次、状态读取一次，delivery_confirmed=false。这仅确认发送操作成功，不是收件端Delivered；此前隔离FAULT/RECOVERY实际Delivered证据保持独立。Binance当前SERVICE_UNAVAILABLE转既有常态运维，不重启服务、不人为制造恢复。

正式Timer已在核实学生预计可用US$95.77后恢复Disabled=false；继承已通过的连续调度、跨Host状态持久化、ACS57项回归、Function权限及灾备验收，不重复执行。健康模型US$2.074984/月、US$24.899808/年处于新授权US$2.50/月、US$30/年内。长期开市观察、证书续期、自然通知收件端报告、历史Host Key UNKNOWN及既有容量/版本溯源问题均保留事实并转常态运维，不作为无限工程门槛。最终独立证据审查已完成，历史状态一致性及投递作用域问题已修正；P23-01工程交付结束，原PR #405准备合并，不自动合并。
