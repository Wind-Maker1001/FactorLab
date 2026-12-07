# 全项目审查与修复记录

基线：`fbf87018675feabdaa1d480bab740a20edc8cd5c`。审查对象是现行完整源码，不是本分支文档 diff。确认问题与处理状态以 `findings.json` 为准。

独立审查按六个范围并行：回放/科研；金融统计/信用/固收；application/数据/模型跨文件；Python/PIT/数值边界；账户/订单/适配器；CLI/MCP/持久化及公开合同。候选问题经过独立触发链核查，排除既有明确限制和未证实推测；补充审查继续覆盖账户预留及恢复时间归属。

## 已完成覆盖与反证

已完成六个独立初审角度及一次补漏审查。逐项追踪的数据与模型边界包括 dataset 固定快照准入、walk-forward 消费者、ResearchPipeline 两种执行模式、标签退出时间和风险输入；科研边界包括 package replay、receipts、parameter surfaces、evaluation 及历史派生 turnover。另已核查共享风险指标、rolling covariance、ensemble 与 rolling 准入、跨市场 CSV/执行/公司行动合同，以及 Alpaca 缓存、订单准入与策略资格。补充阅读 console transport/catalog、跨市场 action/benchmark 路径未发现新增可证实缺陷。适用规则核查未发现可引用具体规则与违例行的 conventions 问题。

已排除三个候选：gross_cap 未加入固定经济上下文是允许 cap 作为搜索坐标的既有设计；ensemble 的单行 replay 时间虽低估跨截面依赖，但 rolling 对整个目标日期切片取最大可用时间，阻止所提提前准入；信用评级可在生效日前公告，端点与完整覆盖证据仍受已完成 horizon 和 cutoff 约束，所提提前公告不构成未来泄漏。不同 target-row universe 的 helper 缺陷已登记，但现有示例保留完整相同 universe，不将其描述成既有 CLI 必现故障。

固收/信用公共入口补审已完成，未发现新增可证实缺陷：完整阅读 `research/fixed_income/{__init__,contracts,curve,valuation,portfolio}.py`、`experiments/{fixed_income,credit_risk}.py` 与 `research/credit_risk/{__init__,cohort,financial,portfolio,survival}.py`，另检查 workload admission 和 research_batch dispatch/extras。实际核查涵盖 schedule/day-count/payment adjustment/accrual、yield PV/YTM/duration/DV01、曲线 bootstrap/interpolation/shock、组合情景与匹配，以及信用 cohort/horizon/maturity、时间划分和事实选择、财务比率/Altman、PD×LGD×EAD、survival/CIF evidence；复用既有 ratings 公告时间反证，不将 DATA_LIMITED 或 provenance 限制误报为缺陷。

Deployment/MCP 离线补审已追踪公共脚本注册、MCP schema/dispatch、共享 service、CLI、本地 batch state、SSH wrappers、两类 runtime installer、systemd、Azure strategy inbox、deployment-store scope 及 revision 传播；三个候选均独立确认并登记：**P22-R01-015** 为 Binance 保留其他 unit/drop-in/environment-file 的旧 PYTHONPATH，使隔离验证与非隔离 service 导入不同源码；**016** 为先 review-fixes 部署 A 再 default 部署 B 时保留 literal revision A 的 override，影响 health/event 与 native-V69 archive identity；**017** 为首任务前未发布 RUNNING state，响应式 status 调用得到缺文件输入错误。均未部署验证，触发链及离线构造见 findings。015/016 已修复并离线验证：Binance runtime/health/report 使用 `-I`，candidate SOURCE_ROOT 绑定 release 且 PID cmdline 对应 release 命令；Alpaca `current/run` 透传参数，每次刷新已有 96 override，不再固化 revision。deployment 定向测试 5 项、migration/rollback 10 项及 `bash -n` 均通过；未执行部署，状态为 FIXED_VERIFIED。017 已复用既有 state 保存机制在首任务前落盘 RUNNING；batch/service/MCP 回归 86 项通过（10.38 秒），见 `batch-state-correction-tests.xml`，状态为 FIXED_VERIFIED。不部署或访问线上。恢复时序只核查具名状态与时间矛盾，不将定向检查表述为穷举所有 interleavings。Funding 恢复归属已独立确认并登记 **P22-R01-014**：A 的 settlement 前成交首次通过 settlement 后的 cumulative cancellation 恢复时，inventory 使用 updateTime 而非 execution time；实际内存 SQLite 核查得到 A=0、B=-1、complete=True，而真实同向各持有 1 的归属应各 -0.5。既有及时 journaled fill 不触发；该项只确认这一具名恢复时间矛盾。014 已复用 OrderExecution/execution_activities 与 official symbol:id/time 去重修复，保留及时 journal 及同刻歧义语义，fake 记录实际成交时间；capital/funding/Binance recovery 回归 180 项通过（28.20 秒），状态为 FIXED_VERIFIED，最终 diff 独立定向复查完成，无新增正确性问题：检查 official identity 去重、及时部分确认后完整恢复、残余 cumulative-only fills、BUY/SELL 净库存、strictly-before cutoff 与同刻歧义，以及 contracts/storage/portfolio event 消费链和恢复测试；未发现恢复成交重复计数。Information-ratio 已独立确认并登记 **P22-R01-018**：`metrics/risk.py:154–156` 丢弃 Series 日期索引，而相邻 tracking_error 按日期交集对齐。实际复现 strategy Jan2–4 `[.02,.04,.08]`、benchmark Jan1–3 `[.01,.02,.03]` 得 20.335645，日期对齐应为 11.224972。既有 portfolio 与 structured-risk 内部调用已成对对齐，不将该公共 Series 缺陷误报为原 24 变体受影响。018 已移除 reset_index 并按 inner concat 保留 Series 日期、维持普通数组位置配对；metrics 回归 186 项通过（3.50 秒），见 `information-ratio-correction-tests.xml`，状态为 FIXED_VERIFIED。共享空样本用例有 3 个既有 RuntimeWarning，无失败。

最终 installer 定向复查另独立确认 **P22-R01-019**：隔离执行修复后，下一次部署的 previous-source 探测仍手工注入保留的旧 PYTHONPATH，与正在运行的 `-I` release 不一致。A→B 成功后旧 A checkout 发生不兼容变化，兼容的 B→C 升级可被错误的 A→C evidence 拒绝；该项属于本轮修复引入的新回归，不影响历史金融测量。原部署修复作者已按上一 runtime 的实际隔离模式修正 probe：运行态读取 MainPID 的实际 cmdline，Alpaca 同读实际 environ；停止态解析 systemd ExecStart，Alpaca 识别 current/run launcher 的隔离语义，仅 legacy 非隔离路径恢复 PYTHONPATH。部署及 installer 合同回归 23 项通过、80 项 deselected，`bash -n` 通过。最终独立定向复查两 installer 及 `test_alpaca_deployment.py:11–102` 未发现新增可证实问题，019 为 FIXED_VERIFIED。

## 集中修复

- **P22-R01-001、003、004**：恢复现有数据准入、补齐 ResearchPipeline 最后预测的持有期，以及使用合格复权价格构造风险收益。源码定向回归 49 项通过（138.47 秒），覆盖 dataset build/evaluate/execution 准入、真实价格合同合格与缺失/未来事件/错误版本拒绝，以及 batch/feedback 的复权风险和持有尾部。完整 dataset CLI 补充回归另有 48 项通过（165.09 秒），证据见 `dataset-cli-correction-tests.xml`；此前缺依赖导致的失败已解决。该 pipeline 的持有期问题不影响通过独立 strategy_package_replay 路径执行的原 24 变体。
- **P22-R01-002、005**：benchmark 首行按位置初始化；gross turnover 改为成交名义金额除以上一交易日 NAV 对应的开盘权益。源码定向回归 12 项通过，见 `replay-correction-tests.xml`。
- **P22-R01-006、007、009**：总损失 NAV=0 保留 -100% 回撤；CSV 生成器筛选在分块前物化；不同标的集合的权重按并集补零比较。`tests/research/test_p22_r01_metric_boundaries.py` 三项通过；联合现有 financial_risk_primitives 和 signal_propagation 消费者回归共 192 项通过（28.52 秒），证据见 `metric-correction-tests.xml`。首次测试误将列表传给要求 ndarray 的 compound_nav，修正测试输入后通过，没有扩大函数合同。
- **P22-R01-008**：Alpaca raw 缓存日历版本变化时，复用完整包络刷新；禁止局部发布给旧历史盖上新日历版本。离线定向回归 14 项通过，覆盖历史收盘与完整性修正及同版本尾部刷新。
- **P22-R01-011、012**：统一在分流前执行单笔名义金额上限；减仓扣除同方向挂单的未成交剩余数量，并受官方可用数量约束，BUY 回补采用对称预留语义。execution 专属回归 88 项通过，包含部分成交后的剩余预留。
- 既有 signed-admission 回归另发现声明同时允许卖空及碎股时资格未拒绝；基线最小用例也失败。已补充整股卖空资格检查。execution 与 signed-admission 联合回归 104 项通过（11.24 秒），见 `alpaca-admission-correction-tests.xml`；独立核查已确认基线缺少组合声明拒绝，登记为 **P22-R01-013**，状态为 FIXED_VERIFIED。

## 历史派生量纠正

原始 24 变体的金融测量提交身份及工件不变。仅从保留的 daily NAV 和成交名义金额重算 turnover：sequential 与 parallel 各 24 项，纠正后逐项一致。variant_03 使用原恢复 bundle 中的成功金融结果，不因外层 bundle 的历史超时而丢弃。

`turnover-correction.json` 保留 48 项前后值、来源及派生输出位置；`turnover_correction.py` 可复现。示例：variant_00 的窗口 gross turnover 从 211.13060820770264 纠正为 132.98355682639195。原 NAV、交易、持仓、费用和基准身份均不变。没有重放 24 变体，没有把纠正派生量归为原始提交的新测量。历史参数面 objective admission 仍为 REFUSED。

## 明确保留的数值缺陷（原审查历史）

2026-12-07 后续修复：P22-R01-010 已在固定实现提交 `13f0f0039122ad3bf3d8731e659b2a84178a8ba2` 完成中心矩滚动核修复及独立数值、定向金融与 Wheel 安装态验收，当前状态为 FIXED_VERIFIED。完整证据见 [专项报告](../p22-r01-010/REPORT.md)。以下保留原 DEFERRED 记录，不将后续修复冒充原审查时已完成的工作。

**P22-R01-010**：非中心矩 rolling covariance 在近常数非零输入上发生消减误差。`1 + [-1,0,1] × 1e-9` 的样本协方差应约为 `1.0000000544584412e-18`，当前返回零；Pandas 参考路径同样存在此问题。

源码已标 FIXME。本次不通过全局平移、方差相减或 Python O(n×window) 循环掩盖问题：这些方案不能同时满足局部数值稳定和现有滚动性能要求。正确后续修复需要稳定的编译态中心矩滚动核，保留 O(n×columns) 复杂度；本次不引入新的编译依赖。该项保持 DEFERRED，不计作已修复。
