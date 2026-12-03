# P19-04 — 行情置换与冻结策略显著性

基线：`7d7fb75f95ff71deca389e37ffee492996fc28bd`。研究角色：`HISTORICAL_REUSE`，不是新增样本外证据。机器可读统计、400 条路径状态及统计量见 [historical.json](historical.json)，串并行复现与源码/数据身份见 [parallel.json](parallel.json)。

## 1. 支持模式与零假设

| 模式 | 条件假设和用途 |
|---|---|
| 完成交易收益无放回置换 | 条件于固定收益多重集合的顺序交换性；评价 NAV 路径、回撤、连续亏损，不评价终值盈利显著性 |
| IID Bootstrap | 观测收益独立同分布、有放回抽样；条件路径风险与抽样不确定性 |
| Moving Block Bootstrap | 固定长度、非循环连续块保留局部依赖；不是无放回置换 |
| Stationary Bootstrap | 几何随机长度循环块，复用 P19-03 绝对 path ID 随机流；不是无放回置换 |
| Joint Bar（主检验） | 同时置换全部资产的同期归一化 OHLC、gap、收益与 volume 原语，检验原有时间排列所带来的优势 |
| Independent Template（次检验） | 收盘收益与日内模板分别置换，volume 随模板移动；有意改变收益与振幅、成交量的依赖 |

两种市场零假设均跨资产共享组内索引，基准收益与资产收益同步。不宣称保留价格水平相关性。按连续相同可用资产掩码划段，保留段首真实锚点；不跨缺失槽构造收益。每段终值保持，故无交易买入持有终值是退化对照。

原样收益 Bootstrap 保留经验均值，不自动构成零 Alpha 假设。交易固定收益集合的连乘终值不变，不能据其超越率解释盈利显著性。simple return=-1 是合法全损，此后财富为零。

## 2. 复用引擎与新增接口

- `research.permutation.permute_market`：两种合法替代 OHLCV 路径；`resample_returns` / `return_risk_report`：四种收益路径风险；`empirical_report`：经验零分布与审计。
- `experiments.permutation_workloads.run_permutation_replay`：每条路径新建 native provider 和 `FactorLabIndependentBacktester`，重新计算指标、因果拟合、信号、目标、订单、成交、费用和账户。未洗牌最终 NAV，未逐路径优化。
- 冻结策略规则、超参数、初始状态与执行经济学；原策略规定的滚动因果拟合仍执行。预热为评价前真实历史，不从评价期末拼接未来数据。
- 未直接复用 Tier-2 calibration 的填补/裁剪作为新 OHLCV 变换；历史引擎 ISO-week 调仓与 Tier-2 每五日调仓不混成同一个检验。已有 Python/Zig 差分作为定向回归保留，未新增 native 金融引擎。
- `experiments.grid_permutation.load_frozen_market/replay_grid`：精确 snapshot 身份加载及冻结 Grid Paper 重放，不重新搜索参数。保留 quantity_unit、规则、成本、容量及初始账户状态，历史价位不缩放。
- summary 使用相同账户执行器计算统计，但不保存完整日账；full 保存 daily/fills/orders/targets。真实方法试跑保留 full，正式分布保存路径统计和执行摘要。

参考 [quant-research-framework](https://github.com/DaruFinance/quant-research-framework) 的 monte_carlo、mc_bar_permutation、bootstrap 与 overfit_report 方法；未复制其 Rust Worker、执行引擎或编排系统。独立模板方法的量价去耦含义单独报告。

## 3. 数据与金融语义

股票输入为既有 `Qlib_v182_v179` 冻结 target fixture，评价 2023-01-01 至 2026-11-23，沿用其前置历史和 SNDK 上市缺失。原包 protocol 使用 provider-adjusted OHLC、split-adjusted volume 单位及无额外 dividend credits；不混入原始分红/拆股事件。基准为无摩擦总收益指数，不是成本匹配可执行账户。

预热历史四条 High/Low 与 Open/Close 相差一个浮点 ULP。导出时仅将这些边界扩至包含原值，逐条原值/修订见 [input-quality.json](input-quality.json)。原始文件、收益价格、成交量和评价期数据不变；置换器继续严格拒绝不合法 OHLC。

Grid 精确原始 snapshot 已恢复：data_version `352d960fad24e50f1423ff173d838a994a29603d2629652f46c7edc76e5e2a83`，bars SHA `16aa66258880efdace966880f59691a29cb74f4f87428240a5ef247ad044a2ab`；与 `configs/mc05_grid_tail.json` 一致。2160 根 NVDAUSDT 小时 OHLCV，2026-05-14 至 2026-08-12（右开）。

Grid 复用后续 Bar **close-quote 撮合，不是 intrabar 高低价撮合**。OHLC 提供给策略/ATR，volume 先取整再按参与率提供容量。Funding 未模拟，无历史 Mark/Index 或基差联合重建；这是无资金费路径研究，不是永续经济完整支持。不为这些相互依赖流伪造独立置换支持。

## 4. 真实完整重放与显著性

seed=1904；每种零假设 100 个市场路径；同一股票路径同时运行 V179、V182 与基准。股票 200 条路径、400 次动态策略账户重放，Grid 200 条路径，均完成、无失败。每条路径保留 ID、状态与统计量。

预定义统计量：净累计收益、负最大回撤、股票策略相同路径相对指数的累计收益差；越大越优。经验 p 为 `(1 + count(null >= observed))/(B+1)`，B 为有效路径数。数学不变量的末位误差按预声明 rtol=1e-12、atol=1e-14 计 ties；避免将乘法顺序误差解释成发现。最终统计从保留的路径向量统一汇总，不重跑或选择性删除路径。

| 策略/模式 | 原历史净收益 | 替代均值 | 替代 5%—95% | 净收益经验 p |
|---|---:|---:|---:|---:|
| V179 / Joint | 186.98% | 137.23% | 76.62%—215.17% | 0.1485 |
| V182 / Joint | 177.19% | 136.57% | 76.64%—220.23% | 0.1980 |
| V179 / Independent | 186.98% | 131.71% | 67.68%—226.38% | 0.1584 |
| V182 / Independent | 177.19% | 132.06% | 70.43%—227.44% | 0.1782 |
| Grid / Joint | 0% | 0.01380% | −0.02984%—0.12406% | 0.8218 |
| Grid / Independent | 0% | 0.01380% | −0.02984%—0.12406% | 0.8218 |

原历史最大回撤 V179 15.25%、V182 15.12%；Joint 替代平均为 19.52%、19.46%，Independent 为 20.47%、20.37%。负最大回撤经验 p 分别为 Joint 0.1683/0.1683、Independent 0.1584/0.1188。

指数原历史净收益 98.78%，各无放回替代路径终值相同，其净收益 p=1；回撤会变化。相对指数累计收益差的 p 与相应策略净收益 p 相同，因为该零假设固定了指数终值，不将其称作额外独立证据。

预声明股票两种 null 的 16 项统计组成主检验族；另保守汇总 Grid 四项为 20 项全研究 family。统一 Holm 后所有 p=1，无显著发现。原始策略表现高于替代均值，但本次证据不足以将该优势归因于被置换破坏的时序结构；不等于证明表现纯属随机。100 路径最小可达 p=1/101，区间见机器结果，未为追求显著性扩大预算。

Grid 原历史无成交，替代 200 条中 124 条收益为零，属于冻结参数与真实价位下的稀疏交易结果。两种 null 的 close 路径相同，而该固定策略的撮合未受模板变化改变，结果分布基本相同；不以此推断两种零假设一般等价。

## 5. 成本、账户与资源

股票初始本金 USD 300,000、单边费率 0.001、滑点 0、前日 volume 容量比例 0.001，冻结定义见输入导出工具。原历史 V179/V182 费用 USD 29,726.53 / 29,125.61，成交 873 / 874；Joint 替代平均费用 23,961.54 / 23,839.00、成交 825.40 / 828.39；Independent 24,008.87 / 23,863.22、成交 828.52 / 832.11。费用随新订单重算，没有对既有净收益重复扣费。原始账户最大 PnL/NAV 残差分别约 6.98e-10 / 5.82e-10 USD，未借款。

| 测量 | 墙钟 | 单路径摊销 | 进程峰值 RSS |
|---|---:|---:|---:|
| 股票 full 审计，4 路径串行 | 21.027 s | 5.257 s | 204.1 MB |
| 相同 full 审计，4 进程 | 11.830 s | 2.958 s | 主 200.4 MB；最大 worker 203.2 MB |
| 股票正式 200 路径，4 进程 summary | 267.973 s | 1.340 s | 主 195.3 MB；最大 worker 198.9 MB |
| Grid 原历史及 200 路径，串行 | 286.791 s | 约 1.427 s（含原历史摊销） | 178.7 MB |

股票正式原始基线另耗时 4.991 s。相同四条 full 路径的原始统计量串并行完全一致，速度比 1.777；小批包含 worker 启动开销，不外推线性扩展。RSS 为各进程实际峰值，不将非同时发生的峰值相加伪称进程树瞬时峰值。试跑和正式研究在同机与部分定向回归并行，数据反映实际墙钟，不是独占硬件 benchmark。没有实测理由新增 Rust/CUDA/分布式基础设施。

## 6. 统一研究入口

公共 `factorlab-research` 链路新增 `stationary_bootstrap`、`overfitting`、`permutation_replay`，贯通 manifest 参数白名单、默认值、CPU 资源准入和执行分派。复用现有 ExperimentTracker 身份、结果、回执和 bundle，未新增 CLI、调度器或实验数据库。

Stationary 调用既有 MonteCarloRunner；overfitting 调用 `SearchEvidence` / `evaluate_overfitting`，保留失败候选和 `HISTORICAL_REUSE`。不将模拟条数视为搜索 trial 数。示例 [p19_04_batch_example.json](../../../configs/research/p19_04_batch_example.json) 需替换为实际 wheel commit，并绑定相对 definition/data 输入。

P19-06 当前无已提交的状态条件化消费者协议需增加注册，沿用现有窗口/候选/family 证据语义，不新增空入口；P19-05 的 DataHub/ResearchPanel 不重复建设。

## 7. 数值与回归证据

- OHLC 合法性、joint 多重集合及同期原语、同步资产和 benchmark、真实缺失槽、identity 重建、固定 seed/path ID、batch/乱序/spawn 进程分片复现、全局 RNG 隔离。
- 非零因果 lag-sign 规则校准：seed81239，80 个 IID 零漂移市场、各 99 条置换；预声明 5% size≤15%、平均 p 在 [0.35,0.65]。相同 innovations 的 AR(0.85) 植入对照要求拒绝率≥80%，均通过。另有 720 次穷举、ties、失败上下界和全损风险验证。
- P19-02 helper 验证完整 V179/V182：仅扰动未来 OHLCV/基准，历史 daily/targets 不变。离线全样本置换不是在线预测器，不要求未来原始样本改变后仍生成同一历史替代路径。
- 首轮联合数值/回放/Grid/入口/stationary：116 passed，9.91 s。
- 旧 Monte Carlo、Grid MC、过拟合、策略 workload 及入口：220 passed，32.41 s。
- 因果、Tier-2/Python-Zig、评价及 workflow 联合：146 passed，1 failed，108.52 s。失败为运行期间其他源码更新导致现有 `executed source identity mismatch`，未放宽身份检查；源码稳定后该项重跑 1 passed，34.75 s。
- 最终公共入口、置换、完整 replay、Grid：103 passed，9.82 s，包括真实 execute_task（不是 mock 分派）。
- 并行测量首次因源码身份登记误用了不存在的 v179_native.py 路径而失败；修正为实际 v179_v182_native.py 后完整重跑通过，失败没有作为市场路径失败筛掉。

以上测试集合有重叠，不相加宣称去重总数。输出附本目录，未恢复或新增 CI。

## 8. 复现、交付与边界

使用现有 Python 3.13 研究环境。在仓库根目录：

```sh
python -I tools/research/validate_permutation_research.py --package PATH_TO_FROZEN_PACKAGE --output NEW_PREPARED
python -I tools/research/validate_permutation_research.py --inputs NEW_PREPARED/inputs --output NEW_EQUITY --paths 100 --workers 4
python -I tools/research/validate_grid_permutation.py --snapshot EXACT_FROZEN_SNAPSHOT --output NEW_GRID --paths 100
python -I tools/research/summarize_permutation_evidence.py --equity NEW_EQUITY/result.json --grid NEW_GRID/result.json --output NEW_SUMMARY.json
```

未开展新 Alpha 搜索、逐路径重优化或新增样本外实证。异步缺失采用分段条件零假设而非声称全期完全交换性；永续依赖流的经济完整联合生成不在支持范围。Grid 为既有 close-quote 权威，未新增 intrabar 回测。没有生产系统、VM、常驻进程、审批门禁或 CI 改动。

实现 Commit：[3affff21](https://github.com/Wind-Maker1001/FactorLab/commit/3affff21)。研究证据与交付链接随报告补充提交。

独立 Draft PR：[FactorLab #352](https://github.com/Wind-Maker1001/FactorLab/pull/352)。保持 Draft，不自动合并。
