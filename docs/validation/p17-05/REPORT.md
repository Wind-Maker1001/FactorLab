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

## 结论边界

A 为继承接受；完整 B 为 DATA_LIMITED；公共执行、恢复和单组件受限合同已通过。P17 未部署到当前生产，生产整机在现有压力、换页和健康 oneshot 状态下没有新增容量批准依据。TODO：补齐完整数据资格、与冻结包依赖一致的 Linux 环境、CPU credits 及同时整机调度证据后，重新评估未完成项。

### 证据范围

机器可读汇总见 [evidence.json](evidence.json)。原始生产快照和敏感响应保留在任务外部，不入库。

没有改变生产实例、资金配置、部署或 VM。
