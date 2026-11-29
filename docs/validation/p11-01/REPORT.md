# P11-01 Alpaca 有符号组合执行验收

基线：`68b4c4d73d6e9bcd68bf90908545b52277bb2ee8`。上一候选运行版本：`a90e00dec582966804c53104694b744008850c59`。Draft PR：#281。

## 缺陷修复版本（2026-11-29）

三个缺陷均先独立复现：零数量 claim 的四个执行/资本/灾备用例因缺失 mark 抛出 `KeyError`；30% 配置下直接卖空 10 股 × 4 美元及缺少官方保证金输入的两个用例均错误产生 POST；缺报价 SPY −50 → 0 / IWM +50 的两种目标入口分别错误进入 INCREASE、WAITING，而非阻止该计划增仓。

修复源码版本：`97d029a419105203141c6b3a385ff03f28ae52ff`。受影响资本、保证金、多实例及灾备回归 134 passed（594.46 秒，`review-fix-affected-regression.txt`）；执行器、有符号执行及资本资金回归 74 passed，减仓隔离及恢复准入 4 passed（`review-fix-execution-regression.txt`）；四实例精确准入、部署入口及回执保留测试 109 passed（`review-fix-runtime-admission.txt`）。这些测试组有重叠，不合计为独立用例总数。

四实例精确运行时准入保留原包、资金、账本和订单身份，原三实例维持现金授权。资本转移继续保留被阻塞计划的资金承诺；风险准入只延后尚不能执行的增仓，并继续检查未物化决策回执。三个原审查线程已回复并解决，已触发修复 HEAD 的 Codex 复审和可信 CI。修复版本已完成云端安装和四实例精确迁移准入（`review-fix-cloud-deployment.txt`），新进程于 2026-11-29T09:59:42 UTC 的健康快照为 healthy=true、account_recovered=true、error=null，行情和交易流均 CONNECTED、无阻塞实例，四实例均恢复至各自等待状态（`review-fix-cloud-current-health.txt`）。下一官方开市为 2026-11-30 14:30 UTC。

本轮 CI 的 Linux 离线及最小双运行时任务暴露安装器回滚测试夹具缺少 `migration` 初始化，`set -u` 因此在执行迁移前退出（`migration: parameter not set`）。夹具现显式提供模式，并覆盖默认及 P11 修复迁移、服务原本运行及停止的四种组合，保留迁移失败返回码和原服务状态恢复断言。迁移、部署及四实例修复准入回归 46 passed，967.29 秒（`review-fix-ci-migration-regression.txt`）。

以下 2638 项完整回归及原部署证据均属于上一版本，不作为本次修复后版本的验证结果。

## 验收状态矩阵

| 维度 | 状态 | 证据 |
| --- | --- | --- |
| 工程 | ENGINEERING_ACCEPTED | 完整 trading/integrations 回归 2638 passed、20 skipped、零失败；定向有符号执行、保证金及费用恢复回归通过 |
| 离线 | OFFLINE_ACCEPTED | 三个原包 12 组成对决策及检查点一致、现役账本投影一致、三种旧订单跨版本恢复、91 项精确迁移准入测试通过 |
| 部署 | DEPLOYMENT_ACCEPTED | 候选 healthy=true、账户恢复、行情和交易流 CONNECTED、无阻塞实例；原三个包不变；独立实例已获资激活；三服务无重启 |
| 官方交易 | PENDING_NATURAL_EVENT | 尚无 P11 官方成交；等待最小卖空、平空、库存恢复及经济对账 |
| 官方账户融资借款 | 风险预算受限 | 所需多头金额超过既有账户 gross 上限，不提高预算，不以实例负现金替代官方借款 |

## 工程及离线证据

复用公共 PortfolioExecutor、CapitalPolicy、PortfolioRisk、SQLite outbox/确认及既有实例 tick；默认现金多头不变，保证金与卖空显式按实例授权。支持有符号目标、先平后开的跨零反转、公共购买力及保证金预留、同方向共享空头、两方向成本/PnL、UNKNOWN 原订单身份恢复。跨实例反向持仓和内部虚拟净额结算不在本次范围。

- `offline-regression.txt`：完整 trading/integrations 回归 2638 passed、20 skipped，3485.53 秒（58 分 05 秒）；跳过项全部因缺少可选 LightGBM/XGBoost 依赖。
- `signed-regression.txt`：69 passed，121.39 秒。覆盖真实策略包→V2 运行时→公共执行器→持久化订单/账本/报告及重启，包括多空、杠杆、两向反转、资格和购买力拒绝、共享库存、部分成交撤单及 UNKNOWN。
- `margin-regression.txt`：9 passed，8.23 秒，包含初始保证金配置下限。
- `financing-compatibility.txt`：59 passed，384.50 秒，包含费用自动化、初始化事务回滚、独立实例打包和 V69/V179/V182 兼容。
- `financing-recovery-regression.txt`：34 passed，41.56 秒。缺失历史借券价格的区间持久待处理，补入原快照时间且有来源的价格后重启，单次计提且不重复。

费用采集、ACT/360/ACT/365F 显式研究模型、持久到期调度及舍入余数已接入账户 tick。借方 INT 按官方合同识别；通用 FEE 需要精确分类证据。实际费用需要历史义务归属，不能按记账日猜测。BROKER 与 SIMULATED 来源分开，实际结算替换同一模拟义务；无法由已确认成交解释的资本或公司行动边界保留待归属区间。当前候选快照没有实际或模拟费用，不据此声称官方已扣费。

### 精确运行时迁移

现役旧版本 `e451adc3308ae401e8e5bb8cc8dc3f6a930b6d14` 到候选包含 39 个源码端点对，其中 adapter、models、storage、loader、package、protocol、contracts 七个变化模块进入三个原包的计算闭包。首次普通迁移以 `unproved runtime compatibility: sources` 拒绝，未切换 current；其记录见 `candidate-installation.txt`、`runtime-source-differences.json`、`runtime-compute-differences.json`。

随后沿 DeploymentStore.admit_runtime_upgrade 完成限定准入。`tools/migration/p11_01_transition.json` 绑定审查过的精确端点和语义；`tools/migrate_p11_01_runtime.py` 限定原三个实例及包身份，拒绝原实例新增保证金授权、未排空冻结输入及普通路径运行恢复账本。未列出的身份变化仍由原 require_compatible 拒绝；三个实例全部验证后才写入任何准入。`runtime-admission-tests.txt`：91 passed，1.44 秒，包含未审查端点、额外闭包、依赖/包身份及最后一个实例失败时不提前准入。

复用的兼容证据：

- `paired-fixture-decisions.txt`：三个相同已安装原包，各两个场景（小额空仓、持仓及拆分因子），首次及重复决策共 12 组输出和检查点一致；六次首次目标非空、六次重复不再调仓。
- `paired-runtime-decisions.txt`：实际账本三个原包都没有已提交决策历史，明确为 INSUFFICIENT_COMMITTED_HISTORY，不作为通过证据。比较入口自身 5 项测试通过，见 `runtime-comparison-tests.txt`。
- `paired-installed-portfolio-state.txt`：同一现役 SQLite 快照在新旧运行时的现金、资本、持仓及订单投影一致；V69 现金 99,880 美元，另两个各 50 美元。订单数为零，不将它作为旧订单恢复证明。
- `legacy-order-runtime-recovery.txt`：旧运行时创建部分成交、UNKNOWN、成交后确认丢失状态，候选恢复；均沿用原 ID、仅一次离线 POST，最终 5 股及现金 50 美元。UNKNOWN 查询缺失期间预留不释放。

上述离线替身和冻结数据证据均不冒充官方券商回执。

## 部署、资本与资源

`qualified-candidate-deployment.txt` 记录候选安装及三个原包的限定准入。`candidate-instance-recovery.txt` 确认原包身份未变，独立实例 `P11-01-LONG-SHORT` 获得 20 美元资本，已准备包 `0876e9c2cc3eb6bf5d54f656c6e4cd8b26102a828ad29340fc7fc1e0e54ef782` 激活并 WAITING_SESSION。

资本来自既有动态资本机制：`p11-01-test-pool-100` 从 V69 释放 100 美元，`p11-01-return-surplus-80` 归还 80 美元；V69 净减 20 美元，另两个原实例不变，账户预算仍为 100,000 美元。测试实例 gross 上限 40 美元，初始和维持保证金上限各 20 美元。原实例保持现金模式，未替换策略包或订单身份。

`candidate-steady-state.txt`：候选 healthy=true、account_recovered=true、error=null、无阻塞实例、行情及交易流 CONNECTED；V69 等待原自然周，V179/V182 和独立实例等待交易时段。三服务 active/running 且 NRestarts=0。该官方健康快照时间为 2026-11-28T21:45:47.981687+00:00。

Linux 保持原 2 vCPU，总可见 RAM 930,168,832 字节：

- `candidate-startup-state.txt` / `candidate-concurrent-resources.txt`：Alpaca 本次启动峰值内存 249,266,176 字节。
- `candidate-concurrent-resources.txt`：候选离线执行器在三个服务并发运行时完成 40 次交替有符号目标、79 次离线成交，CPU 4.995 秒、墙钟 8.437 秒、负载峰值 RSS 29,356,032 字节，官方请求 0。这不是官方调仓成交。
- `candidate-steady-state.txt`：Alpaca/Binance/observer 当前内存分别 60,166,144 / 49,618,944 / 30,015,488 字节；系统 available 517,910,528 字节。系统已有 swap 使用 462,569,472 字节，不宣称无换页运行。

此前 Windows 离线测量在 `offline-resources.json`，候选安装前 Linux 并发测量在 `linux-concurrent-resources.txt`；部署结论采用上述候选实际运行证据。

## 官方交易与剩余自然事件

官方时钟给出的下一开市为 2026-11-30 09:30 America/New_York（14:30 UTC）。最近官方 F ask=12.91，资产 marginable/shortable/easy_to_borrow；一股空头保守预留 `12.91 × 1.5 × 1.01 = 19.55865` 美元，因而选取 20 美元资本。历史收盘报价不作为开盘下单依据，仍须新鲜行情和既有风控。SNAP 官方 ask 为零，未用来定价。

TODO: 开市后沿已激活实例完成最小官方 Paper 卖空、买入平空、库存恢复及成交/经济账本对账，记录原订单身份和实际回执；完成前不授予 ONLINE_ACCEPTED。不增加逐笔人工审批，不扩大预算。

实际账户融资与实例杠杆分别验收。官方现金 100,000.05 美元，账户 gross 上限 100,000 美元；即使忽略手续费，实际借款要求多头买入超过 100,000.05 美元，超出账户 gross 上限至少 0.05 美元，相对测试实例 40 美元 gross 上限缺口超过 99,960.05 美元。不强求超预算在线借款，不以实例负现金替代，不将此预算约束标为券商能力不可用。
