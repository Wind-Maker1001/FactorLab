# P17-05：四策略公共执行与生产共存

基线：`44d5269c017f6181ddb517455dad1cbe5c16e300`（2026-12-05 更新 origin 后确认，包含 #376）。

## 金融资格

A 沿用 [P17-04](../p17-04/evidence.json) 六账户金融验收：全池等权/动态，502、1,008、752 交易日三个窗口；最大 NAV 误差 1.5134e-9 USD。它是调整股数研究会计，不是实际股数现金分红连续复现。没有重跑已完成长窗口。

完整 B 仍为 **DATA_LIMITED**。私有 `p17-04/execution-assets/gaps.csv` 有 97 组支付日缺口，原验收累计 1,078 条事件。[P20-R01](../p20-r01/REPORT.md#第三阶段真实来源补缺) 的来源调查继续有效，不重复调查供应商。

留存 Alpaca 市场行动响应于 2026-11-24 15:35:26 UTC 取得，包含 34 条现金分红、两条正向拆股、一条 SPR→BA 合并。其支付日可以作为有限来源证据，但缺历史公告/可用时间、完整区间覆盖和账户实际入账回执。美股样本登记日与除息日相同；现有分红研究执行合同要求登记日早于除息日，不能移动登记日或倒填可用时间使其通过。完整 B 不因此升级。

有限验证入口为 `tools/validation/p17_05_source_audit.py`：读取原留存响应，保留支付日与处理日区别，使用公共 `execution_quantity_ratios` 对 TQQQ 2025-11-20 2:1、SNDK 2026-11-20 8:1 的真实条款作回顾性股数转换，并重复同一官方身份验证不重复应用。这是受控初始持仓的单位验证，不是实际账户拆股、真实成交价或连续 B 收益证据。分红生命周期尚无合格真实输入，不把市场行动响应冒充官方账户支付回执。

## 公共组合执行

新增 `test_p17_portfolio_execution.py` 将四个受控袖套的净额经过真实 `PortfolioSignalStrategy`、公共调整股数转换、`AlpacaDecisionExecution` 和 `PortfolioExecutor`，验证等权/动态两种组合、整数截断、单净额订单及实际账户购买力拒绝。执行及恢复不得修改四个研究账户。受控计算器使用冻结版本标签，但不冒充四套私有数学逻辑；冻结逻辑及历史输入证据沿用 P17-04。

四个新增场景通过（Windows Python 3.14，1.30 s）。首次运行四项均因测试单证券配置未显式指定 leveraged_symbol 失败，补齐与既有单证券测试一致的配置后通过；未修改产品算法。

受影响回归在 Windows Python 3.14 / xdist 双进程下 52 项通过（6.38 s），包括组合桥接、SQLite 决策提交后中断恢复、真实股数拆股接线、Alpaca 精确成交金额及八 Owner 的部分成交/取消/丢失确认/成本去重。随后新增的真实 SQLite 关闭重开断言另以四个组合场景通过。回归使用受控行情和网络替身，不是实际模拟账户成交。

| 证据项 | 复用或新增证据 | 结论范围 |
| --- | --- | --- |
| 四冻结策略、全池等权/动态 | P17-04 六账户及 P17 已有安装包回放 | 数学与调整股数连续会计已验收，不重算 |
| 四账户隔离、净额、实际账户风险 | 新增组合→公共股数→Alpaca 决策执行→共享执行器四场景 | 工程合同通过；购买力不足零订单 |
| 实际持仓/可用资金输入 | `test_signal_runtime.py` 既有资本输入证据、现有公共执行风控与新组合订单 | 不从研究账户直接下单，不扩大风险预算 |
| 提交后中断、SQLite 恢复 | `test_shadow_portfolio_recovery.py` 两个既有中断点，本轮执行；新增组合成交后重开 | 已提交研究状态和执行回执复用，不重复决策、持仓或现金 |
| 部分成交、取消、丢失确认 | 本轮 `test_private_signal_execution.py`；Alpaca 精确成交回归 | 公共生命周期保留，未成交余量不重复提交 |
| 取消后迟到成交 | [TradFi 联合验收](../tradfi-joint-production/REPORT.md) 的共享执行器/Alpaca 151 项证据 | 复用既有原订单恢复，不新增底层实现 |
| 停机补算 | 本轮 `test_portfolio_signal_runtime.py` | 私有影子补算仅输出最新净额，不补发各历史订单 |
| 现金流去重 | 本轮资金费/借券费归属回归及 P18 恢复证据 | 受控公共会计证据，不替代 P17 真实分红支付 |
| Owner、原子准入、部署引用 | [P18-02](../p18-02/REPORT.md)、[P18-03](../p18-03/REPORT.md) | 继承既有完整回滚和状态保持机制；未对 P17 新实例实施生产准入 |

Linux Python 3.13.18、NumPy 2.3.4、pandas 2.3.3、SciPy 1.16.3 的八项组合/恢复合同测试通过（29.35 s，含 WSL 挂载文件访问）。既有 cgroup 工具强制两 CPU、1 GiB、零 Swap，峰值 102,866,944 bytes、CPU 1.490871 s、无限额/OOM/节流事件，结束无残留进程。该测试版本在新增关闭重开断言之前；关闭重开增量单列 Windows 证据。此数值只用于合同测试，不是整机共存、历史预热或一分钟截止时间证据。

初次 Linux systemd 命令因该 venv 无 xdist 而未执行测试；随后一次 WSL 调用被 Git Bash 路径转换拒绝。最终使用既有 `run_resources_cgroup.py` 与 `MSYS_NO_PATHCONV=1` 执行上述八项，无新增依赖或测试跳过。数值库四个线程变量均设为 1，公共 Worker 仍沿用原有线程约束。

## 生产只读事实

2026-12-05 11:05:18 UTC，demo-01 可见物理内存 930,168,832 bytes，MemAvailable 453,308,416 bytes，Swap 使用 602,816,512 bytes，根盘可用 26,154,254,336 bytes。Execute、Alpaca Paper、TradFi Observer 均 active；cgroup 当前内存分别为 156,667,904、114,847,744、14,024,704 bytes。各服务 MemoryPeak 是独立历史峰值，未相加为同步峰值。

11:16:03 UTC 的只读快照确认 VM 为 Standard_B2ats_v2、2 CPU、Ubuntu 24.04；MemTotal 908,368 KiB，MemAvailable 450,508 KiB，SwapFree 1,503,356 KiB。Execute、Alpaca、Observer 当前 cgroup 内存/Swap 分别为 166,252,544/126,763,008、112,697,344/106,819,584、14,749,696/16,715,776 bytes。快照同时包含管理和监控服务；例如 Azure OTEL collector 当前 78,049,280 bytes、metrics extension 35,876,864 bytes。累计 vmstat 的 oom_kill=1 没有时间归属，不能认定为本任务造成的新 OOM。CPU、memory、IO PSI 的 300 秒均值分别为 6.00、5.44、14.32（full 为 0、4.90、12.33）；这与活跃换页及系统压力一致，不构成 P17 一分钟截止能力证明。Alpaca health oneshot 当次为 failed，而 Alpaca 主服务仍 active。11:15 日志记录 healthy=false、行情 StreamDisconnected/RECONNECTING、heartbeat age 36.34 s，执行状态 RUNNING、账户已恢复、交易流 CONNECTED、市场关闭；当次退出码为 1。后续 systemctl show 的 Result=success/ExecMainStatus=0 属于后续调用，不能覆盖该历史失败。未重启或修改生产服务。

原 systemd 定时器包含健康发布、部署、备份及系统 sysstat。现有 sar 的 10:00–11:00 UTC 同步整机历史：平均 CPU user 11.34%、system 3.66%、iowait 11.71%、idle 73.30%；10 分钟采样点 MemAvailable 为 453,908–495,920 KiB（另 480,576 KiB 等采样），不是连续最低值。平均换入 368.35 pages/s、换出 322.09 pages/s，证明该窗口确有换页活动，而非仅静态 Swap 占用。当前可用内存不能视为 P17 可预留预算；CPU credits 未取得。

当前实际 Alpaca 配置为 V69_CAUSAL、P10-12-V179、P10-12-V182、P11-01-LONG-SHORT；四个 active/stable 包身份与水位已写入 `evidence.json`，但它们不是 v11900/k11709/z7780/d12086 或 P17 等权/动态组合。已授权实例的既有运行与迁移证据不能作为 P17 已上线证明。

离线共存入口 `tools/validate_p17_component_coexistence.py` 以收集屏障同时释放 Binance 执行、Alpaca 执行、TradFi Observer 和健康发布测试：64 项通过（3/16/6/39），公共测试重叠 0.175790338 s。既有 cgroup 工具施加 2 CPU/1 GiB/零 Swap，汇总峰值 190,603,264 bytes，wall 6.35575 s、CPU 2.088264 s，无 OOM、Swap 或节流。禁止 IP 连接的 fixture 进程未尝试连接。该短时测量不是历史预热、持续一分钟调度、内存增长或完整 systemd 栈验收。

冻结 expanded_dynamic 包的首个真实预算激活事件单独尝试加载失败：包固定 NumPy/pandas/SciPy 2.4.6/3.1.0/1.17.1，Linux 环境为 2.3.4/2.3.3/1.16.3。没有重写包声明或绕过依赖校验；不能用 fixture 结果替代真实 P17 Worker。复现时将 `--frozen-scenario` 指向原留存场景，使用 `tools/validation/test_p17_frozen_coexistence.py`。故整机生产共存和 P17 Worker 共存仍未建立。

## #377 合并后接续

接续基线为 `a4d9962c795d6774c24490821916823794f362e1`。独立 Linux venv 使用原 CPython 3.13.18，成功安装原包要求的 NumPy 2.4.6、pandas 3.1.0、SciPy 1.17.1；原包 `e1a3cda15a95fc8bdf3fe87f9db3bcfc9f97379a93245f33723b379b7bbb7b9c` 的身份、声明和依赖校验未改变。首轮五组件测量中真实预算激活 Worker 通过；Alpaca/健康组件因新环境缺 pyarrow 失败，已补齐执行依赖继续测量。该首轮 cgroup peak 281,997,312 bytes，无 OOM/Swap/节流，但不算整体通过。

12:25 UTC 生产只读快照可用内存 503,652,352 bytes、Swap 使用 616,644,608 bytes。Execute、Alpaca、Observer 当前 cgroup 内存分别 142,249,984、78,278,656、14,979,072 bytes；对应 Swap 136,855,552、106,504,192、16,736,256 bytes。12:27 的 cgroup 累计 refault/换页记录同时涉及 Execute、Alpaca 和 Azure OTEL/Monitor/metrics；这些计数对应不同服务生命周期，不直接比较为同一窗口速率。进程树显示 Execute 的轻量诊断父进程与实际 supervisor 子进程，不能仅因有两个 Python 就认定重复执行。Observer 单线程，主要交易进程分别 8/7 线程；Azure Monitor/metrics 有 84/62 tasks。CPU Credits 经已有 VM managed identity 的 Monitor API 查询返回 HTTP 403，未取得积分指标。

补齐 pyarrow 22.0.0、websockets 16.1.1、exchange-calendars 4.13.4 后，真实冻结 Worker 与四组件短时联合运行全部退出 0：wall 21.185307337 s、CPU 5.238368 s、同步 cgroup peak 285,413,376 bytes，公共重叠 0.199526578 s，无 OOM、Swap、限额或节流事件。它只证明原冻结预算激活事件与短时组件并发；持续联合测量另行记录。

12:28:45–12:29:45 UTC 的 60.038 秒同步窗口中，Execute/Alpaca 换入分别 3,207/5,264 pages、换出 2,481/4,346 pages；Azure OTEL/Monitor/metrics 也均发生换页。整机平均 iowait 13.02%，12:29:35–40 达 68.81%；三个健康 oneshot 于 12:29:32 同时启动。该相关性暴露健康命令的非必要依赖加载，但不单凭时间重叠认定全部压力由它造成。Alpaca 健康入口原先导入行情历史服务及 NumPy/pandas/PyArrow，现将服务导入移至实际初始化处，不改健康、新鲜度或交易时序。独立 Linux 进程导入测量的峰值 RSS 从 115,596 KiB 降至 25,032 KiB，wall 从 1.593574398 s 降至 0.536529492 s；尚未部署到生产。

FINRA Rule 11140(b)(1) 自 2024-05-28 起对通常低于 25% 的分派采用工作日登记日为除息日；大额分派及迟报另有规则。既有 CNY/上海登记日收盘权益合同并不是通用美股合同，未全局放宽。官方 Paper 公告已实际观察到同日 record/ex 与独立 payable_date。账户现金入账现在要求唯一现金分红公告及明确支付日关联，并按官方 ex_date 阻断跨界交易，保留原始公告、精确官方 net_amount、共享归属及幂等恢复；不重建未知历史权益。相关运行时、健康、执行及公司行动回归在匹配依赖的 Linux 环境 87 项通过（12.82 s）。Windows 原环境的同一运行时组因缺 websockets 出现 7 项失败、58 项通过，未据此修改共享环境。

12:35:59 UTC 官方 Paper 账户为 ACTIVE/USD，无交易或账户阻断；现金 95,611.24、权益 99,850.31、购买力 195,461.55 USD，持有 AAPL 12.256240064 股、无挂单，近期公司行动账户回执为零。市场关闭，下次开盘为 2026-12-07 09:30 America/New_York。原包 account_id=offline-validation、capital=300000 USD、reference_source=FROZEN_DELIVERY；这些离线配置不是新增账户资金授权，也不能直接作为当前账户部署配置。

首个完整时长持续测量运行 544.750553621 s 后退出 1；cgroup peak 401,911,808 bytes、CPU 4.424816 s，无 OOM、Swap 或节流。其组件明细位于已消失的 Linux `/tmp`，未保留可定位失败的日志，因此不计通过；后续测量改用持久目录及完整标准错误留存。

持久目录重验运行 544.4525392 s，cgroup peak 359,178,240 bytes、CPU 8.627838 s，无 OOM、Swap 或节流。十次一分钟组件调度均完成且未错过截止，对账均成功，第五次调度后完成关闭重开；三次原冻结事件分别耗时 18.64839846、10.75987352、15.83373061 s。最终汇总因遗漏既有 storage.decode、错误读取带类型回放 JSON 而退出 1，未生成最终报告；已修复汇总器并重验，不将该次总体退出码改记为通过。该 workload 是真实组件方法配离线来源、历史事件节奏，不是完整生产守护进程与 Azure 代理栈。

现行共享资本策略 budget=100000 USD，既有 V69/V179/V182/lifecycle 配置资本分别 99900/50/50/20 USD；共享同向模式不能仅将声明资本相加作为实际占用。共享 gross/margin 上限均为 100000 USD，仅 lifecycle 有 allow_short 的实例级 margin policy。原 P17 包同时声明 shorting=true 与 fractional_quantities=true，现有 `StrategyAssets.qualify` 明确拒绝此组合，因为美股做空要求整股；原包也没有匹配的实例级做空政策。现行基准配置为 ^SP500TR 本地快照，而原包声明 FROZEN_SP500_TOTAL_RETURN/FROZEN_DELIVERY。直接部署原离线包并不是可接受配置；不得改声明绕过检查或自行复用其他实例资金。12:48:15 UTC 官方 active US equity 资产清单核查覆盖原包 39 个符号：其中 38 个精确符号均 active/tradable/fractionable/marginable/shortable/easy_to_borrow；原包 BRK-B 无精确身份，官方使用 BRK.B。现有资产资格检查要求精确符号一致，不能未经身份映射将两者直接替换。

修复后的完整持续运行退出 0，wall 544.903409997 s、CPU 8.619875 s、同步峰值 401,596,416 bytes；2 CPU/1 GiB/零 Swap 下，无 OOM、限额或节流，结束无残留进程。十次一分钟调度全部完成，最大组件 tick 0.294038121 s，第五次索引调度关闭重开；三次原冻结 Worker 为 26.011594556、17.675963295、13.831744618 s，均低于一分钟。父进程首末 tick RSS 为 145,506,304/145,899,520 bytes；这是有界窗口首末观测，不是无限期无增长证明。该持续离线组件范围通过，完整生产 VM 容量仍未接受。

当前可继续上线的具体前置配置是：明确 P17 实例/组合及获授权预算和风险限额、与实际账户匹配的 binding、合规整股做空或原策略允许的执行声明、BRK-B/BRK.B 的证券身份映射、真实参考及基准来源资格。不能通过编辑原冻结包绕过这些条件。CPU credits 还需现有身份的 Azure Monitor 指标读取权限；不得用 guest idle 推断。现有生产负载存在活跃换页，且健康导入修复尚未部署，不能以本地组件通过直接批准生产容量。上述是当前官方 Paper 自然执行的实际阻塞，历史完整 B 缺口单独保留。

P17-06 当前优化为研究路径的因果特征复用，尚无已发布的适用 Worker 共享路径改动；其长寿命张量缓存不纳入受限执行环境，不重复实现该优化。

## 结论边界

A 为继承接受；完整 B 为 DATA_LIMITED；公共执行、恢复和单组件受限合同已通过。原冻结包的依赖匹配 Linux 环境与真实预算激活已恢复。P17 未部署到当前生产，生产整机在现有压力、换页和健康 oneshot 状态下没有新增容量批准依据。TODO：取得持续联合调度结果、CPU credits 及明确的当前 P17 数据/实例/资金配置后，重新评估生产准入；完整历史 B 缺口与当前准入分开处理。

### 证据范围

机器可读汇总见 [evidence.json](evidence.json)。原始生产快照和敏感响应保留在任务外部，不入库。

没有改变生产实例、资金配置、部署或 VM。
