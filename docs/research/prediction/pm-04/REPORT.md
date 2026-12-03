# PM-04：市场摩擦压力、离线性能与 Worker 复用

## 研究边界与证据分层

本研究回答的是逻辑价差的脆弱性与后续研究所需资源，不开发真实资金交易、不扩大公共交易执行器、不部署服务。基线为 `345dde2`。以下标记贯穿全文：

- **实际测量**：本任务在明确环境执行的观测。其工作负载仍可属于隔离模拟。
- **历史生产观测**：已有报告记录的 Azure 服务/宿主观测，保留日期和覆盖边界。
- **隔离环境模拟**：合成市场状态、localhost WebSocket、假设成交/结算现金流；不是平台端到端实盘性能。
- **设计预算**：新增宿主 40 MiB、轻量 Worker PSS 25 MiB、新增整体峰值 100 MiB，均是待验证目标。
- **尚未验证的推断**：从上述证据导出的工程建议，不是部署许可或市场可实现收益。

## 数据与模型

### 真实输入能支持什么

PM-01 的公开数据包含 12,214 条 Polymarket 历史价格、300 条 Polymarket 成交、134 条 Kalshi 成交和 48 个 REST 盘口快照。没有成功获取的真实 WebSocket 消息流。PM-03 的冻结 Level-A 主研究采用固定 UTC 小时网格，有 723 次可对齐的 Fed 年度降息次数篮子观测；其中 427 次为正常分区条件下正差，保守去重为 31 个低价机会，40 个观测段删失。平均指示价差 0.00168257、中位数 0.001。历史价格不等于可成交卖价，历史费率未知、完整篮子盘口覆盖不足，语义/历史一致性仍未确认。因此真实经济价值仍是 `NOT_IDENTIFIABLE_FROM_LEVEL_A`，不是零，也不是已证实为正。

`pm04_history_anchor.py` 只提取这 723 个 `1 - indicative_edge` 总成本样本，全部保留，不只选择正差；模拟只在抽样成本加假设费用低于正常条件兑付 1 时产生入场信号。输入的样本值、时间窗口和验证状态冻结在 `configs/research/pm04_history_anchor.json`。该适配不复制 PM-03 的对齐、episode 检测、会计或回放核心。费用敏感性可从[预测市场归档](../../../validation/history/README.md#prediction-evidence)恢复，原路径为 `evidence/history-fee-sensitivity.json`；其中费用是明确假设，并非已知历史费率。

对于以真实指示成本为锚的随机研究，13 腿价格按总成本等分、正常结果均匀、机会到达和各摩擦分布均为**情景假设**。这不是经验腿价/结果分布校准，更不是对小时级数据做毫秒回放。未知异常兑付单独加入一个假设全损状态，不能据此声称真实合同全状态保证。

### 六类摩擦与相关结构

独立的纯情景输入 `configs/research/pm04_scenario.json` 是两平台各一腿、价格 0.46/0.48 的互补篮子思想实验，不能据此推断真实 6% 价差存在。两个正常结果的概率各 0.49；另 0.02 是刻意不利的“仅第一平台退还成本、第二平台零兑付”状态。退款不返交易费。MC-PM04 的异常覆盖概率叠加于此基础混合；不是把未知规则默认成正常 0/1 兑付。

| 情景 | 改变内容 |
| --- | --- |
| MC-PM01 | 250 ms 基础延迟、对数正态抖动；报价不利变化与机会生存 |
| MC-PM02 | 可得数量降至 40%，随市场状态变化；等比例缩量不计作组合不完整 |
| MC-PM03 | 每腿 20% 概率部分成交；逐腿数量决定逐状态兑付 |
| MC-PM04 | 额外结算等待 7 天、5% 异常状态覆盖概率 |
| MC-PM05 | 2% 假设结算兑换成本、15% 估值折价、额外等待 3 天 |
| MC-PM06 | 每个候选槽仅 15% 概率出现机会 |
| joint | 延迟、深度、缺腿、结算、兑换、估值及机会频率同时受压 |
| joint_independent | 与 joint 相同单变量边际及 AR(1) 持续性，移除共同市场因子 |

共同和四个独立标准高斯因子均采用平稳 AR(1)，持续系数 0.7。额外结算等待为配置天数乘 `exp(0.3 × settlement_loading × 共同因子)`，结算载荷固定 0.75；移除其他变量共同载荷时不改变结算边际分布。共同载荷 0.75，即原始潜在冲击间相关系数为 0.5625；延迟增加、深度减少、不利报价变化和机会消失因此相关。独立对照保留单变量时间相关，避免把移除横截面相关与改变边际持续性混淆。相关结构是情景选择，未由真实网络/订单流校准。报价生存时间尺度 1,500 ms、每秒 0.02 的逐腿绝对不利价格变化也是假设。

每条路径有 24 个候选槽、间距半天，每个平台初始 100，目标每腿 20 股，基础费率为名义金额 0.2%，正常两天后确认结果。有限平台现金独立约束买入，没有隐含跨平台资金转移。买入费用立即扣款，结算应收不作为可用现金；到付款时才释放成本占用，随后运行至所有已买入合约付清。估值在入场、结果确认、付款和候选槽事件时更新；最大回撤是此事件网格的虚拟 NAV 回撤，不是连续市场逐 tick 回撤。兑换成本作用于每次付款，是研究假设。

组合不完整指已执行篮子的逐腿数量不平衡，不把全腿同比例缩量等同缺腿。路径资金利用率为成本占用金额×时间 / 初始资金×实际观测时间，包含结算 runoff。结算等待按有成交腿的路径均值汇总；无成交路径保留 null，不伪造零等待。收益不作年化。

### 复现与统计

领域路径使用 `PCG64 / SeedSequence([seed, global_path_id])`，沿用 `research/regime_jump.py` 的路径身份约定；不同情景采用配对随机流。并行直接使用 `compute/parallel.py:create_process_pool/chunksize_for_tasks` 和单线程 BLAS 限制。现有价格 MC 入口只接受 GBM/收益 bootstrap，不能把摩擦伪装成标的价格过程；本任务只新增领域路径模型，没有新通用调度器。

VaR/CVaR、Wilson 概率区间、分位数秩区间及路径 bootstrap 直接复用 `research/monte_carlo/reliability.py:summarize_paths`，CVaR 使用现有分数边界尾部均值。95% bootstrap 区间只条件于已观测模拟支持，不能覆盖未建模罕见异常。每情景先比较每 seed 1,000 / 10,000 路径，seed 为 404/405/406。预先设定诊断：99% 尾部质量至少 100 条、VaR/经验 CVaR 区间宽度各不超过初始资金 1%、相邻层尾部变化不超过 1%。需要时仅追加不稳定情景，不用数量替代校准。

CPU 路径必须复用公共并行机制。现有 CUDA/Colab 后端围绕密集价格/收益数组，当前堆式事件现金流不能直接调用为等价实现；这是 **ADAPTER_REQUIRED**，不是 GPU 已加速，也不构成引入原生代码的证据。

### 纯情景压力结果

baseline、MC-PM01/03/04/05 的初始尾部诊断未通过，追加到每 seed 100,000 路径（合计300,000）；其他情景保持每seed10,000（合计30,000）。追加的五个情景均满足预设条件精度；例如 baseline 每seed CVaR99 为 9.058% / 9.038% / 8.755%，池化8.958%。基础矩阵18情景运行104.6秒，五情景扩展425.7秒，均为本地4进程墙钟，不是目标VM耗时。

以下收益、CVaR、回撤与利用率均以初始资本为分母；CVaR99是最差1%路径的平均损失，不是收益尾分位。

| 情景 | 平均终值收益 | 亏损概率 | CVaR99损失 | 最大回撤p99 | 平均资金利用率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| baseline | 11.284% | 2.731% | 8.958% | 18.282% | 33.139% |
| MC-PM01 | 6.813% | 6.413% | 9.231% | 17.525% | 27.289% |
| MC-PM02 | 4.825% | 1.573% | 1.909% | 9.552% | 14.207% |
| MC-PM03 | 10.199% | 13.021% | 16.654% | 23.161% | 29.945% |
| MC-PM04 | 3.186% | 36.414% | 26.262% | 29.483% | 59.301% |
| MC-PM05 | 5.905% | 27.920% | 25.471% | 30.949% | 60.153% |
| MC-PM06 | 1.695% | 7.107% | 5.221% | 12.959% | 5.546% |
| joint | 0.707% | 39.773% | 11.385% | 15.502% | 18.310% |
| joint_independent | 0.620% | 40.093% | 11.329% | 15.426% | 18.739% |

joint 的均值仅保留baseline的6.27%，独立对照为5.50%。共同压力没有在此模型中单调增加亏损：共同恶化也会过滤成交，改变被执行样本。相关与独立均值差约0.087个百分点，不能把相关性简单当作独立损失相加的放大系数。

缺腿压力的尝试内不完整率37.15%，joint22.69%；baseline仍有2.75%，来自平台隔离资金耗尽后的不对称缩量，而不是基础设定本身随机缺腿。结算压力平均持款等待约9.25天，joint约4.99天；结算和兑换情景把平均成本时间利用推至约59–60%，不能只比较成交时瞬间保证金。

流动性25%/50%/75%的均值为3.019%/6.000%/8.512%；资金利用为8.89%/17.66%/25.02%。减少成交量同时降低获利和绝对尾损，不能据较低CVaR称策略更有容量。

在其余joint摩擦固定、jitter=0的延迟扫描中，0/25/100/500/1,000/5,000ms均值为1.626%/1.528%/1.246%/0.137%/−0.642%/−0.632%，相对baseline价值保留14.41%/13.55%/11.04%/1.21%/−5.69%/−5.60%。5秒尾损反而下降是成交几乎消失，平均资金利用只1.64%，不是延迟改善风险。0.5–1秒之间的均值过零只属于给定报价变化/生存参数，不能当真实市场延迟SLA。

### 真实指示成本锚与费用敏感性

723小时的假设名义费率敏感性：0/5/10/20/50/100bps下，正常分区条件正差观测数为427/427/384/290/147/35；全样本平均条件价差为0.001683/0.001183/0.000684/−0.000314/−0.003309/−0.008301。这是毛价差对费用的脆弱性，不是历史净收益；20bps是假设而非平台历史费率。

成本锚基础层每情景30,000路径，费用仍假设20bps并只在条件净差为正时入场。baseline平均终值收益约0.694%，MC-PM02约0.294%，MC-PM05约−2.757%，MC-PM06约0.105%；这些不是历史回测收益。

13腿沿用每腿每秒0.02的不利绝对价格变化，因此250ms且无额外随机放大时，篮子重定价已达0.065，远大于全样本均值价差0.001683。延迟情景转负主要是在检验这一明确假设，而不是从历史数据识别了13腿实际滑点。正常结果均匀、例外全损、等分价格和iid成本抽样均不可省略；真实可实现利润的结论仍为不可识别。

成本锚不稳定情景扩展至每seed100,000条路径，六情景扩展墙钟694.5秒；结算边际一致的独立对照另行重算，最终均满足预设条件精度。最终均值 / 亏损概率 / CVaR99损失为：

| 情景 | 平均终值收益 | 亏损概率 | CVaR99损失 |
| --- | ---: | ---: | ---: |
| baseline | 0.6946% | 0% | −0.1469% |
| MC-PM01 | −11.3590% | 99.9873% | 34.0856% |
| MC-PM03 | 0.6046% | 43.8843% | 46.1808% |
| MC-PM04 | −5.7694% | 27.3590% | 44.2945% |
| joint | −5.1854% | 78.1467% | 35.4063% |
| joint_independent | −5.5371% | 80.7010% | 36.2886% |

baseline的负CVaR损失表示最差1%路径在这个刻意正常兑付的条件模型里仍有小额收益；不是无风险证明。部分成交情景均值仍略正，却有接近44%亏损概率和46%尾损，说明篮子平均毛差不足以代表缺腿风险。尾部精度达标仅降低模拟误差，不修复未知真实费用、规则和成交分布。

确定性会计边界另用 PM-03 `a7323fc1` 的 `VirtualAccount` 交叉核对：正常兑付收益0.005812、单平台成本退款−0.048188，两例成本时间利用均0.094188，与本模型误差小于1e−12。第2天确认结果后可用现金仍181.16240，第5天付款才释放资金；这验证现金流/占用口径，不验证随机分布或真实市场可执行性。

## 离线性能实验

`tools/evidence/pm04_benchmark.py` 使用现有 websockets 依赖在同进程 localhost server/client 间传输合成消息，经过 JSON 解析、有界 FIFO、绝对数量盘口增量、预计算反向关系索引与逐状态最低兑付计算。盘口只保留当前各价位；消息不留存。无界线程/每合约线程方案不在实验设计中。

关系模板冻结自 PM-02 的 `synthetic-complement-with-refund` 矩阵（`configs/research/pm04_matrix.json`），包含共同成本退款。只消费证明后的矩阵，不重写证明或 LP 求解器。合成语义仍为 UNCONFIRMED，不能称市场保证。报价与矩阵运算采用 float 作监控候选筛查；正式 Decimal 计价边界仍属于 PM-02/PM-03，浮点边缘信号不具执行权限。

完整扫描与增量影响集比较使用相同关系模板；合约数 100/1,000/5,000/10,000、每合约派生 1/4 个关系。完整扫描采样 200 条消息，增量采样 20,000 条，二者样本数量不同但每消息重算次数和时间口径相同。分别测无限速吞吐、1,000/10,000 msg/s 输入、SQLite 每条/64条提交、轮转日志、profiling 和 10 分钟低速常驻。SQLite 使用 WAL+FULL，操作事件有界保留 10,000 行，经济账本不套此 TTL。

每个基准用独立 transient cgroup，CPUQuota=200%、MemoryMax=1 GiB、MemorySwapMax=0；这约束本地进程，不等价于 Azure B 系列 CPU 性能或 CPU 积分。宿主是本地 WSL Linux x86_64，不是 Ubuntu 24.04 生产 VM。资源直接复用 `tools/evidence/runtime_capacity.py:snapshot`，记录进程树、RSS/PSS、cgroup 峰值、CPU/swap/PSI。共享 cgroup 峰值只读一次，不跨进程相加。

延迟分离 parse、book/index、math、queue、receive-to-compute；pipeline 从本地发送端记录的同机单调时钟算到计算完成，包含本地 socket/接收排队，不是公网平台 E2E。p50/p95/p99 是固定内存 log2 histogram 的桶上界，桶宽最多约 1.1%。背压贯穿 queue=256 和 WebSocket max_queue=16，无丢弃策略。长运行额外记录采样 CPU 时间，不把资源采样开销归为数学计算。

`pm04_worker.py` 通过现有包构建/安装和 `LoadedStrategy` 运行实际 lightweight V2 冻结模型例子；它测试框架成本，**不是预测市场策略实现**。使用实际 loader receipt 区分 spawn、child lifetime、总时间。pre-spawn 是槽位等待+请求准备+源包写入，不伪称纯排队计时。10 ms 的现有 snapshot 采样提供 Worker PSS 下界，child-local RSS 与 service cgroup peak 是不同证据。

### 监控与存储实测

在本地 WSL Linux、Python 3.13.18、websockets 15.0.1、SQLite 3.53.1 环境中：

| 合约数 / 每合约关系数 | 增量吞吐 msg/s | 全扫描吞吐 msg/s |
| --- | ---: | ---: |
| 100 / 1 | 55,162 | 4,347 |
| 1,000 / 1 | 56,095 | 505 |
| 5,000 / 1 | 55,629 | 94 |
| 10,000 / 1 | 49,653 | 50 |
| 100 / 4 | 30,111 | 1,236 |
| 1,000 / 4 | 30,541 | 121 |
| 5,000 / 4 | 32,397 | 25 |
| 10,000 / 4 | 31,114 | 12.8 |

10,000 / 4 的增量 RSS 高水位为 45.5 MiB，已高于 40 MiB 宿主预算；不能只看吞吐就宣布资源达标。固定输入 10,000 msg/s 实际完成 9,994 msg/s，receive-to-compute p99 为 0.710 ms。这是当前合成稀疏更新形状的结果，不代表任意关系扇出或真实平台突发流。

10 分钟实验完成 600,000 / 600,000 条消息，无丢弃，队列峰值 32/256。receive-to-compute p50/p95/p99 为 0.530/1.220/1.987 ms；本地 pipeline 为 1.169/2.097/3.165 ms。逐条数学计算 p99 为 0.0575 ms，JSON 解析 0.0164 ms，book/index 0.00776 ms；队列等待 p99 为 1.944 ms，是此负载接收后延迟的主要组成。CPU 时间 40.785 秒 / 600.075 秒墙钟，即约单核 6.80%，不等同 Azure CPU 百分比。资源采样自身消耗 0.0239 秒 CPU。

30–570 秒 PSS 从 45,179 KiB 增至 45,499 KiB，约 35.6 KiB/分钟；结束时 45,699 KiB，RSS 峰值 50,816 KiB，cgroup memory.peak 为 48,099,328 bytes。可观察到小幅增长，不能称完全稳态或据十分钟线性外推无限泄漏。当前缓存固定 80,000 档、40,000 个 edge、零保留消息，数据库保留 10,000 行；结束 database/WAL/log 总字节分别为 1,130,496 / 4,152,992 / 1,117,955。采样本身也保存在有界实验结果中。

SQLite 每条提交吞吐 38,186 msg/s，64 条批量为 50,865 msg/s；长运行的批提交 p99 为 0.299 ms。临时目录位于本地 Linux 文件系统，WAL+FULL 的这些数字不证明 Azure 磁盘耐久性或 fsync 时延。轮转日志单独实验为 34,040 msg/s。

cProfile 的 10,000 / 4 实验共约 382.7 万次调用；`Relation.edge` 累计 0.608 秒（含初始化），consumer 0.627 秒，`Monitor.compute` 0.489 秒。数学循环而非系统调用已是主要可见 CPU 热点，但非 profiling 的数学 p99 仍远低于毫秒，当前首先消除全表重算，不需要原生化。

### 实际 V2 Worker 与文件系统对照

共存实验以 10,000 合约 / 40,000 关系、1,000 msg/s、SQLite64+日志运行监控，同时让 4 个宿主调用线程各执行 8 次真实 lightweight V2 `decide()`；宿主进程内部槽位上限 1，完成 32 次。采样只累计峰值，不积存 snapshot。单 Worker PSS 采样峰值 15,006 KiB，Worker 宿主进程树 PSS 峰值 30,012 KiB；共享 service cgroup 峰值 75,956,224 bytes（72.44 MiB），包括监控、Worker 宿主及子进程，不重复相加。监控处理 120,000 条，receive-to-compute p99 2.097 ms，结束监控 PSS 41,420 KiB。该实验与本地离线 MC 有宿主算力竞争，属于带竞争共存观测，不是独占 CPU 基准。

Windows 挂载源树上的 loader receipt total p50/p99 为 531/1,097 ms，但完整 `decide()` p50/p99 达 12.15/19.56 秒。独立 profile 显示缓存后的 `runtime_identity()` 仍执行 659 次 `stat`，耗时 1.679 秒，几乎全部在文件元数据调用；并发身份检查还经过公共锁。不能把这段未包含在 receipt 的耗时归给 Worker spawn 或网络。

把相同源文件放到原生 Linux 文件系统后，在相同 2 CPU / 1 GiB 限额、4 调用线程/1槽位下，16 次 `decide()` 共 1.370 秒。完整 API p50/p99 为 274/592 ms；receipt total 为 271/585 ms，pre-spawn 等待+准备为 198/520 ms，spawn 为 0.637/10.65 ms，child lifetime 为 68.6/125.8 ms。缓存身份检查仍是同样 659 次 `stat`，但约 0.001 秒。单 Worker PSS 采样峰值 11,221 KiB，进程树 26,505 KiB，cgroup 峰值 27,275,264 bytes。样本仅 16 次，p99 桶接近样本最大值，不代表生产长期尾部。

这支持继续复用受槽位约束的 one-shot 研究调用，也说明必须测完整公开 API，不能只拿子进程 receipt 代表调用延迟。当前明确瓶颈是 WSL 跨文件系统元数据访问，而不是需要 io_uring 的市场网络 I/O；本任务不修改公共身份检查核心。`RUSAGE_CHILDREN.ru_maxrss` 包含读取版本的 git 子进程，不能当 Worker 专属 RSS；Worker 预算以明确标注的 PSS 采样下界判断。

## Worker 与公共基础设施源码复用审计

审查的是基线源码，不以 README 或历史 PR 标题推断能力。DIRECT_REUSE 指机械能力可直接复用，不表示预测市场领域已被支持。

| 能力 | 判断 | 具体源码与边界 |
| --- | --- | --- |
| FACTORLAB_DECISION_V2 | DOMAIN_EXTENSION | `strategies/protocol.py:144` StrategySpecV2、`:208` DecisionV2；`trading/contracts.py:15` Market 基线仅三种 Binance/Alpaca 市场。事件合约市场身份尚不存在。 |
| one-shot Worker | DIRECT_REUSE | `strategies/loader.py:679` LoadedStrategy._call 获取槽位、写临时源包、`python -I -B` 新进程、受限通信、回收；`:716` 子进程不继承账户凭证/HOME/PYTHONPATH。 |
| lightweight 路径 | DIRECT_REUSE | `strategies/worker.py:173` _prepare_runtime 跳过数值库预载；`:251` main 仍包含框架、依赖、模块和执行成本，不是裸进程启动。 |
| 多实例包加载 | DIRECT_REUSE | `loader.py:572` from_strategy_package 校验安装包与绑定；`deployment.py:95` registry/decisions/dispatches/checkpoint 按 instance_id 隔离。一个实例可多符号，不需一合约一进程。 |
| 包构建/部署管理 | DIRECT_REUSE / ADAPTER_REQUIRED | `package.py:101` validate_manifest、`:199` build_package、`:220` install_package、`:284` read_package；完整身份/依赖可复用。`deployment.py:637` DeploymentController 的 quiesce/reconcile/wait_flat 仍需未结算事件持仓适配。 |
| 整机槽位与文件锁 | DIRECT_REUSE（需配置） | `loader.py:34` worker_vm_limit 可选，`:60` worker_pool_limit 默认每宿主一槽；`:231` _try_acquire_vm_slot 用 flock/msvcrt，`:269` 有截止时间获取。共同锁目录必须跨服务可见；systemd PrivateTmp 不能被误当默认共享锁。 |
| 实例切换锁 | DIRECT_REUSE | `controller_lock.py:9` 非阻塞实例锁；`DeploymentController.step:665` 使用。不替代账户 owner 锁。 |
| SQLite/WAL | DIRECT_REUSE | `deployment.py:66` DeploymentStore 用 WAL+FULL；`trading/storage.py:188` PaperStore 提供事务、commit 计时，WAL 仅 research_wal=True 时启用，不是全库默认。 |
| 公共资金 | DOMAIN_EXTENSION | `trading/capital.py:75` CapitalPolicy，bind:282、validate_orders:369、qualify:484、snapshot:810 支持 allocation/额度/所有权；不等于跨平台钱包或结算应收。 |
| 组合成交会计 | ADAPTER_REQUIRED | `trading/portfolio_accounting.py:143` build_portfolio_report 复用 Decimal 成本/费用/确认成交；ResearchAdjustment:73 是不可支用调整。事件退款、应收、FX 聚合需领域适配。PM-03 已承担此研究领域接口。 |
| 单腿订单状态机 | DIRECT_REUSE | `trading/state.py:17` advance 验证累计成交、费用、身份及晚到完全成交；`:58` unknown 待对账。不提供跨平台原子腿/补偿。非 Alpaca TIF 在 `contracts.py:90` 只有 GTC。 |
| 决策异常恢复 | ADAPTER_REQUIRED | `decision_runtime.py:103` InstanceDecisionRuntime 先持久化 decision 再 adapter.execute/ack，恢复 outstanding receipt；`management.py:7` DecisionExecutionAdapter 要求稳定子意图 ID 和 durable acceptance，不承诺成交完成。 |
| 公共组合执行器直接接跨平台 | NOT_APPLICABLE | `trading/portfolio_runtime.py:15` PortfolioRuntime 绑定单 controller/gateway；`:42` advance 使用 account.market。研究不扩展此执行核心。 |
| systemd | ADAPTER_REQUIRED | `deploy/systemd/factorlab-demo-execute.service:10` 与 `factorlab-alpaca-paper.service:8` 提供用户/凭证/重启/只读系统/私有临时目录；业务入口和状态根不能原样用于新领域。 |
| 健康监控 | ADAPTER_REQUIRED | `integrations/alpaca/cloud_runtime.py:286` Supervisor、`:491` health；Binance `demo_cloud_monitor.py:422` sanitize_sample、`:758` summarize_window、`:1209` evaluate_alerts。bounded JSONL 可复用，业务告警需映射。 |
| 资源取证 | DIRECT_REUSE | `worker.py:23` _ResourceReceipt 和 `loader.py:691` parent receipt；`tools/evidence/runtime_capacity.py:46` snapshot、`:32` cgroup_metrics。快照漏短命进程、schedstat 仅主线程，不是全部消息处理延迟。 |
| ARM64/x64 | ADAPTER_REQUIRED（目标验证） | loader 用 sys.executable，纯 Python 无 x64-only 分支；`runtime_migration.py:200` probe 记录解释器/依赖/machine，`:221` require_compatible 不自动认可跨架构。源码兼容不能当 ARM64 性能测量。 |
| 备份/灾难恢复 | ADAPTER_REQUIRED / DOMAIN_EXTENSION | `integrations/disaster_recovery.py:102` recover、`:73` _catch_up 仅路由 Binance/Alpaca；`ledger_replay.py:112` AccountReplay、`:219` AccountEventWriter、`ledger_replication.py:113` BatchReceiver 可复用持久化模式。新 settlement reducers/对账未实现，不触发 takeover。 |

### 协议缺口不能用任意 context 掩盖

1. spec 和 binding 都只有单 market/account；DecisionV2 验证每单市场等于 spec.market，不能合法表达双平台组合订单。
2. `protocol.py:88` 观测枚举没有盘口增量、规则版本、结果、退款/延期与 FX。`events.py:39` 的 context 与 `:91` 的 payload 可携带字典，但没有领域验证语义。
3. 无篮子 ID、全腿最低兑付约束、缺腿风险/跨平台确认/补偿协议；durable acceptance 不等于原子成交。
4. capital.currency/requested 不表达平台隔离现金、结算应收和兑换折价，research adjustment 不可直接变现金。
5. V2 symbols/targets/orders 上限各 1,000，事件 observations 上限 20,000，请求 8 MiB，Worker 响应 4 MiB。10,000 合约常驻监控不能等同一次完整 Worker 请求；应由监控筛选后发送有界研究上下文，未来领域协议另行设计。
6. interval schema 只要求正整数；最短正式一分钟是运行约束，不是因为字段能填更小值就应突破。

## Azure 容量：历史证据与新增预算

**历史生产观测**来自 `docs/validation/p11-04/REPORT.md:9–35,77–95`。2026-11-29 10:55:18Z x86_64 宿主物理内存 908,368 KiB，MemAvailable 484,616 KiB，Swap 已用 460,932 KiB。三个服务的 MemoryCurrent/Peak 分别为 Alpaca 36,999,168/213,372,928 bytes、Binance 68,763,648/100,999,168 bytes、公共 observer 21,004,288/114,028,544 bytes。它们不是同步峰值，不能相加声称共存峰值。

更重要的是已有 22.966 小时、1,367 次采样中，每个可比较区间均有换入/换出，总计 1,062,310/1,123,549 个 4,096-byte 页面，MemAvailable 为 365,556–555,200 KiB，没有观测 OOM。历史穿过十个 executor PID，不能当作连续单版本稳态。2026-11-29 16:45–16:49 的 224.631 秒区间 CPU busy 8.510%，仍有 486/304 页换入/换出。

这些观测说明“有 MemAvailable”不能单独证明实时容量：在旧服务已经 paging 的宿主上，新增内存与短命 Worker 峰值仍需共存证据。Azure Monitor 的 metrics/read 曾返回 403，CPU credits 保留 UNKNOWN；本研究不重试权限、不改 IAM。Standard B2ats v2、2 vCPU、1 GiB、Ubuntu 24.04 和一分钟正式周期保持既定约束，不升级硬件掩盖问题。

本地预算对照如下：

| 设计预算 | 实测与判断 |
| --- | --- |
| 新增宿主 ≤40 MiB | 1,000 合约/1关系：末次 PSS 23.94 MiB、RSS峰值28.82；5,000/4：32.77/38.0。10,000/4 的高速末次 PSS40.27、十分钟末次44.63，RSS峰值49.63，**不满足整个目标规模的宿主预算**。这是完整实验宿主（包括 localhost 生产端和采样），不是纯生产接收器的独立分解。 |
| 轻量 Worker PSS ≤25 MiB | 原生 Linux 单 Worker 采样峰值10.96 MiB；共存 Windows挂载源树14.65 MiB，观测值低于预算。10ms采样不是PSS高水位，不能保证所有短命峰值均低于25。 |
| 新增整体峰值 ≤100 MiB | 监控+Worker共享cgroup峰值72.44 MiB，**本地此负载低于预算**；没有包含实际Binance/Alpaca服务。 |

因此现有 Azure VM 适合作为后续**有界、低频研究候选**，不是当前可直接增加 10,000 合约宿主的部署结论。先以每实例合约数/关系数和进程槽位限制资源；若目标仍要求 10,000/4 且宿主40MiB，需压缩当前 Python 盘口/关系对象表示或剥离实验生产端后重新测量，不能提高 VM 配置掩盖预算超支。生产宿主已有 paging、CPU credits UNKNOWN，现有证据不足以许可新增服务与现有服务安全共存。后续真正需要的只读容量窗口应覆盖同步 service peak、swap/PSI 和 B-series credits；独立协调完成前不在该 VM 注入负载。

TODO: 在后续经独立协调的容量研究中验证目标 Azure 平台同步共存峰值、CPU credits 和实际平台消息形状；本任务不部署或进行生产压力测试。

## 技术选型与后续投入

优先保留 **单 asyncio 接收器、有界队列、增量影响集、候选筛选后 one-shot Worker**。完整扫描随关系总数线性放大，增量方法已经用相同工作负载消除了主要算法成本；不应先换硬件。真实关系若有高扇出，需把关系数/受影响集作为配置预算，而不是只限制合约数。

SQLite/WAL 可继续复用，但操作日志批量与保留策略必须和不可删除的经济账本分开；本地临时磁盘提交速度不能替代云盘测量。当前不引入新常驻调度服务、原生扩展、io_uring、DPDK 或 RDMA：没有它们可以解决的已测瓶颈。后续若出现计算预算超标，先从 `Relation.edge` 的重复小对象/求和和关系表示入手，再用同一负载比较实现。

**不能判定公网网络主导端到端耗时。** 当前只有 localhost 和场景延迟，真实 WS、订单确认及结算链路没有成对时钟证据；网络相对本地数学更慢只是待测假设。需要先补规则一致性、可成交盘口/费用、逐腿确认和结算时间证据，这比纳秒级 I/O 优化更能改变经济结论。

**保持正式策略至少一分钟周期。** 常驻研究监控可以增量处理消息，但这不等于放宽正式决策周期。场景中的秒级信号衰减既没有证明真实短寿命机会，也没有证明更频繁调用能弥补费用、缺腿和规则风险；高频工程投入目前没有经济证据支持。大规模 MC 应继续在本地/研究算力离线运行，不进入现有 VM。

## 可复现命令

研究环境为 CPython 3.13.18、numpy2.3.5、scipy1.16.3、pandas2.3.3、pyarrow22.0.0、threadpoolctl3.6.0、websockets15.0.1、pytest8.4.2；SQLite3.53.1。生产 VM 不运行以下命令。

```sh
PYTHONPATH=src:. python -m pytest tests/prediction/test_stress.py tests/prediction/test_monitor.py -q
PYTHONPATH=src:. python -m factorlab.prediction.stress.study \
  --input configs/research/pm04_scenario.json --output <new-output.json> \
  --sizes 1000 10000 --seeds 404 405 406 --workers 4
PYTHONPATH=src:. python -m factorlab.prediction.stress.study \
  --input configs/research/pm04_scenario.json --output <new-tail-output.json> \
  --sizes 10000 100000 --seeds 404 405 406 --workers 4 \
  --scenarios baseline MC-PM01 MC-PM03 MC-PM04 MC-PM05
PYTHONPATH=src:. python -m factorlab.prediction.stress.study \
  --input configs/research/pm04_history_anchor.json --output <new-history-output.json> \
  --sizes 1000 10000 --seeds 404 405 406 --workers 4 \
  --scenarios baseline MC-PM01 MC-PM02 MC-PM03 MC-PM04 MC-PM05 MC-PM06 joint joint_independent
PYTHONPATH=src:. python -m tools.evidence.pm04_suite --output <new-benchmark-directory>
PYTHONPATH=src:. python -m tools.evidence.pm04_worker --output <new-worker.json>
PYTHONPATH=src:. python -m tools.evidence.pm04_crosscheck \
  --pm03-source <pm03-a7323fc1-source-directory> --output <new-crosscheck.json>
# 同一2CPU/1GiB transient service内运行下面的共存负载：
PYTHONPATH=src:. python -m tools.evidence.pm04_benchmark \
  --output <new-coexist.json> --contracts 10000 --degree 4 \
  --messages 120000 --rate 1000 --sqlite-batch 64 --logging \
  --sample-seconds 5 --worker-calls 8
```

所有结果入口拒绝覆盖已有输出；完整本地结果位于 gitignored `results/prediction/pm-04/`，公开的精简原始证据已收入[预测市场归档](../../../validation/history/README.md#prediction-evidence)，保留 `evidence/` 原路径，不包含凭证或私人账户数据。
