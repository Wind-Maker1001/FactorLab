# CI-03 — 测试执行并行化与负载均衡

状态：实施与实测中。

基线：`f67751d2`。目标是在相同必要测试覆盖下比较三/四分片及单 Runner 串行、2 worker、4 worker；以墙钟、累计 Runner/CPU 成本及内存共同决定配置，不增加无限 Runner。

## 已确认的问题

- `sharding.module_plan` 对所有未知模块使用历史最大模块耗时，导致新模块估值失真。
- `current_execution` 仅向 controller 进程内注入可信计划；直接开启 xdist 无法保证 worker 加载同一可信观察器。
- `current_validation` 在收集和退出阶段直接写共享路径，必须在并行执行前改为 controller 单写与 worker 事件汇聚。
- 当前分片各自全仓收集，`integration_checks` 每 suite 两次清点输入并执行一次 `pip freeze`。

## 实测来源

已从近期成功可信 PR CI `46685498462`、`46688320602` 的全部六个 Python 3.13/3.14 分片制品提取模块 JUnit 总耗时（setup + call + teardown），按每次完整运行先汇总再取中位数。更新后的权重携带每模块样本数量、测试节点数，以及各来源分片的运行身份、平台和墙钟。Windows 不与其他 OS 混合建模；当前来源是 windows-latest，不能用于宣称 Linux Runner 的加速。

历史来源只用于更新调度权重，不作为本次 A/B 加速成绩。

## 已实现及验证

- 可信入口通过可导入 bootstrap 在 controller 与 worker 各自验证密封计划，避免只在父进程注入插件状态。
- worker 收集清单使用独立路径，controller 汇聚所有 worker 的选择和执行事件并单写收据；异常退出、重复执行、缺少 worker/阶段均拒绝通过。worker 自动重启关闭。
- 提供 `--workers 0/2/4`；复用 xdist loadscope 的调度机制，默认模块局部性，并允许显式按节点拆分模块。默认配置仍等待实测选择。
- 未测模块按同目录已测模块的单位节点中位耗时估价；没有同目录样本则使用本次库存的全局单位成本，完全无样本时使用每节点 1 秒。
- `integration_checks` 同次调用复用一次 pip freeze，保留每 suite 独立依赖文件与哈希。执行进程限制 BLAS/OpenMP/NumExpr 内部线程。
- 初轮可信分片与并发协议回归：143 passed / 50.03 秒；其中可信串行、2 worker、4 worker 的候选侧工具影子替换端到端验证均通过。后续调度扩展仍在验证。
- 本地基准使用独立环境，避免改动共享环境；补齐全量受控依赖后重新收集当前库存。

## 首轮本地完整串行执行

11330 passed、1 failed、187 deselected，无 skipped；pytest 7237.19 秒，进程树墙钟 7250.81 秒，CPU user 3523.0625 秒、kernel 4092.828125 秒，峰值 job commit 5774954496 字节（不是 RSS），12003 个进程、退出时无残留子进程。

唯一失败为 `test_p2_close_race_before_spawn_and_during_execution_timeout_and_errors`：构造策略时即将 0.45 秒强制超时预算用于 `describe`，在进入超时断言前失败。修复采用正常预算初始化，仅在被测超时调用前设 0.45 秒，保留杀进程、回收和后续健康调用断言；单节点修复验证通过。

本机另有从 01:56 开始的独立研究计算与测试重叠，本轮不是机器独占样本，不作为成功加速成绩。串行失败阻断了自动串接的 2/4 worker；已释放 CI 协调测量窗口给慢测试优化测量，期间继续平台合同整合及轻量验证。

## 修复后串行测量的外部中断

候选 `29a4f790` 的完整串行结果为 11334 passed、2 failed，无 skipped，validation_inputs_unchanged=true；后续 2/4 worker 未启动。Job wall 42873.798 秒，CPU user 2371.421875、kernel 5660.859375 秒，峰值 job commit 4,757,217,280 字节，10318 个进程，退出时无残留。

失败均来自 `test_protocol_cancel_outbox`：`test_retry_keeps_demo_authorization_guard` 记录 33766.442 秒后触发时间校准漂移，另一项策略子进程超时。Windows Power-Troubleshooter 记录睡眠自 2026-12-02 00:29:01.873 UTC 至 09:51:51.440 UTC（本地约 08:29–17:51）；Kernel-General 记录恢复时校时 33762908 ms，与异常测试间隔吻合。同日另有 2026-12-01 23:45:06.411 UTC 至 2026-12-02 00:11:30.402 UTC 的睡眠。受影响整个模块在未改源码情况下独立验证：20 passed，58.82 秒。

本轮保留为外部环境中断的失败样本，不扣除睡眠时间计算收益，不放宽生产时钟或测试超时。后续同候选全量比较依赖连续唤醒窗口；尚未修改主机电源设置或启动新一轮全量测量。

## Fast 独立收集

在 `10244f0f` 独立执行各 Fast 套件的 pytest collection：core 455、cross-market 277、financial-gates 561、configuration 65、locking 99。同一提交的 current collection 共收集 11336 个节点，五个 Fast 套件的实际节点均完全包含于 current，集合差为空。相较首轮串行库存增加的五个节点全部来自新增的耗时采样器测试。此证据仅用于核对实际节点，不等同于依赖和执行条件已证明一致，不据此移除 Fast。

## TODO

- 可信 worker 事件汇聚、异常退出/skip/失败传播已通过 282 项定向回归，耗时 119.25 秒。
- 已完成两次近期成功 CI 的真实耗时提取与权重刷新。
- 已整合 PR #327 的单一平台适用合同，并补充线程环境收据字段；平台/并行可信入口及三/四分片合同回归 159 passed，137.47 秒。
- 新增真实耗时采样器回归，验证完整成功来源、JUnit 精确覆盖，并拒绝缺失分片、重复启动与 skipped 阶段。
- 2 worker 完整 current 实测完成：11336/11336 测试通过，但可信收据为 FAIL（validation inputs 在运行中变化），因此不作为成功性能样本。Job wall 4675.09 秒，CPU user 3525.39 + kernel 6002.27 秒，峰值 job commit 5,572,108,288 字节，11472 个进程，退出时无残留。唯一变化已定位为测量期间更新本报告，不是测试源码变化；后续测量期间冻结仓库输入。
- 静默 2 worker 重测：validation_inputs_unchanged=true，11334 passed、2 failed，无 skipped；两个 worker 均正常结束，无 collection/report errors。Job wall 3668.554 秒，CPU user 2433.453125、kernel 5762.578125 秒，峰值 job commit 5,595,828,224 字节，11473 个进程，退出时无残留。两次失败均在分区数据集发布目录的 `os.rename`，Windows 返回 WinError 5。资源采样线程此时仍遍历 staging；修复将发布移至 `_Guard` 退出并 join 线程后，不增加重试或排除。整个分区数据集模块在 2 worker 下验证：21 passed，57.72 秒；4 worker 完整测量未启动。本轮不是成功性能样本，后续 serial/2/4 必须使用同一修复后候选比较。
- TODO: 完成同 subject 配置 A/B，记录覆盖、墙钟、CPU/Runner 时间、峰值内存和队列影响，再选择默认配置。
- TODO: 与 CI-06 协调最小工作流接线，提交并创建独立 Draft PR。
