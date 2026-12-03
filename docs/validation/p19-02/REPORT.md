# P19-02：通用因果属性与未来数据泄漏检测

基线：`d4d13f6e7bef1af0093fa3949bf5839a5fd849c5`。分支：`test/p19-02-causal-invariants`。

## 方法与时间语义

测试辅助代码位于 `tests/research/causal_invariants.py`，测试入口为 `tests/research/test_causal_invariants.py`。复用 pandas、NumPy、ResearchPanel、现有缓存和 WFO fixture；无新增依赖、生产注册装饰器、运行时校验或 CI 工作流。新入口属于已有 `tests/research` pytest 发现范围。

以决策边界为闭区间比较历史结果；只修改边界之后实际可用的输入。保留索引、列、缺失值和输出键语义，不将结果转为字符串。NumPy 时间轴由调用方显式提供，面板按所有资产共享的时间边界修改。截断与完整输入比较也覆盖追加未来观测；实际可用时间测试额外构造观察日期早于边界、但发布时间晚于边界的记录。

Funding 的决策标签为小时 bar open，实际决策在一小时后；严格排除恰在下一 open 的结算。Ridge 从合法训练前缀拟合后克隆固定状态，只做预测。WFO 分别比较历史预测和首折训练选择 hash，允许后续合法重新训练。前瞻标签和期末风险/收益统计不参与历史不变性断言。

参考并阅读 [invariants.py](https://github.com/DaruFinance/quant-research-framework/blob/main/backtester/invariants.py)、[属性测试](https://github.com/DaruFinance/quant-research-framework/blob/main/tests/test_invariants_property.py)、[detector fit 测试](https://github.com/DaruFinance/quant-research-framework/blob/main/tests/test_detector_fit_invariant.py)、[泄漏演示](https://github.com/DaruFinance/quant-research-framework/blob/main/listings/lah_demo.py)。采用未来污染、训练/预测分离、负例与正常对照的方法，不复制其注册机制。种子固定为 1902，并复用种子 1403 的面板和 207 的 WFO fixture；每个适用路径使用多个截断点。

## 已覆盖函数与金融路径

| 路径 | 覆盖内容 |
|---|---|
| `compute.operators` | `returns`、`volatility`、`market_feature` 的 mean/min/max/breakout；beta 和 residual_returns 通过市场因子间接覆盖 |
| `compute.rolling.rolling` | mean/sum/min/max；一维/二维；pandas-reference 与 pandas-compiled-rolling 差分及未来缺失扰动 |
| `factors.registry.compute_factors` | 14 个日频内置因子：反转、动量、波动率、换手/流动性、均线趋势；多证券价格/量额修改、截断与追加 |
| `research.cross_sectional_factors.factors` | 全部 42 个小时市场因子，包括动量/反转/风险/流动性/资金费；调用冻结 registry 计算路径 |
| `factors.preprocess.preprocess_wide` | rank、zscore；未来污染不变，同时验证同刻合法跨资产信息能改变当刻结果 |
| `portfolio.construction.construct_targets` | notional_neutral、beta_neutral、risk_budget；未来上市资产先置缺失、未来资产退出/不可用、中性化历史目标不变 |
| `market.regime.build_market_regime_features` | CSI500 trailing features 和 BULL/BEAR/SIDEWAYS，未来截断/替换/缺失/异常值 |
| `research.feature_cache.FeatureCache` | 全因子完整输入预热后，在同一缓存目录读取截断/修订/eligibility/资金费改变版本；与无缓存结果比较。既有回归另覆盖 cold/hot/append、历史修订、上下文隔离 |
| `research.cross_sectional_data.settled_funding` | 严格结算可用边界；下一 open 的未来结算不得生成历史信号 |
| `research.multi_mechanism_signals.target_weights_batch` | 全部 24 个 active candidate，包括 funding_filter、trend、mean reversion、cross section、risk overlay；截断/追加、未来价格与资金费修改 |
| `models.ridge.RidgeResearchModel` | 合法前缀拟合、冻结状态预测；未来修改不影响历史预测 |
| `validation.walk_forward` | 历史预测及首折因子选择 hash 不受未来特征/标签改变；既有测试覆盖 train-only 选择、成熟/清洗边界及四种模型 |
| `validation.partitioned_walk_forward` | 既有回归验证未来数据不改变历史训练、逐证券标签成熟边界，以及 ridge/lightgbm/xgboost/factor_score 输入输出一致性 |
| `research.external_validation.monte_carlo._simulate_paired_path_strategies` | Python 和 Zig native 两条账户计算路径，比较 warmup 后历史逐时 trace，不比较合法变化的期末统计；既有差分覆盖缺失/常数/边界、开盘 gap、现金约束与 native 并发冷构建 |
| `research.funding_carry` | 既有回归验证 `append_observations` 保留已知历史、拒绝后续修订；`price_attribution` 仅运行既有会计回归，不宣称事后归因为因果信号 |

## 故意泄漏反例

七类反例各在 65、100、130 三个位置检查，共 21 项；全部由历史比较抛出 AssertionError 检出，并分别配对因果 trailing rolling 正常对照。

| 故意缺陷 | 检出结果 |
|---|---|
| 未来一期收益 `pct_change().shift(-1)` | 3/3 |
| centered rolling | 3/3 |
| 全样本 mean/std 标准化 | 3/3 |
| 使用全样本 mean 拟合状态阈值 | 3/3 |
| 以末期资产状态选择历史股票池 | 3/3 |
| 缓存错误地将末期观测复用于历史键的合成反例 | 3/3 |
| 将后一期结算序列回移后生成信号的合成反例 | 3/3 |

另外比较器自测证明 Series、DataFrame、NumPy 历史值变化和历史行丢失都会失败，正确截断通过。实际可用时间反例证明只按观察时间输出会被检出。

首轮反例三项失败是测试构造中的 pandas Series 条件广播 TypeError，并非泄漏检测通过；修正广播表达式后七类负例全部检出。

## 真实泄漏与未覆盖范围

本次执行的属性和定向回归未发现已确认的真实生产未来泄漏，因此没有生产修复提交，也没有据此认定某个历史研究结果失效。此结论仅对应以上可执行路径。

- 未逐一覆盖扩展因子 registry 的所有候选与用户自定义因子；优先覆盖现有日频 14 因子和小时 42 因子公共路径。
- LightGBM/XGBoost/factor_score 复用 WFO 与 partitioned WFO 的既有验证；新增通用冻结状态预测测试直接覆盖 Ridge，未为每个模型另建相同测试。
- 当前市场状态检测器为无拟合的 trailing 规则；全样本拟合负例使用可解释阈值模型，不引入新的聚类检测器。
- 上市、退市、可交易状态以统一面板的未来 eligibility 和缺失输入表示，未覆盖所有供应商公司行动或历史状态导入器。
- Funding Carry 覆盖结算可用性、funding_filter 信号及观察追加；未扩展到完整云端 Funding Carry 执行生命周期或外部服务。
- 发布时间测试使用显式可用时间适配器；没有为仅提供观察时间的生产源推断不存在的发布时间。真实供应商延迟的证据认定不属于生成式测试。
- Zig 验证对应现有 tier2 native 账户与相关指标差分路径；不将 pandas compiled rolling 称为 Zig，不覆盖不相关 grid/CUDA 引擎。

## 执行结果与耗时

环境：Windows，`D:/Environments/factorlab-py313/Scripts/python.exe`；Zig compiler 可用，native 测试实际执行，无 skip。

1. 新增测试与既有 FeatureCache、WFO selection、tier2 indicators：**138 passed，78.67s**。
2. 最终新增测试与日频因子、Funding Carry、multi-mechanism signals、partitioned WFO：**160 passed，105.98s**。
3. 可用时间截断适配最终修订后单项回归：**1 passed，5.12s**（含解释器/pytest 启动）。

两次联合运行去重共 **225 项测试**。新增属性入口 **83 项**，最终联合运行 JUnit 记录的新增测试执行时间合计 **22.797s**（包含各测试 setup/call/teardown，不含共享 pytest 启动开销）；两次联合运行墙钟合计 184.65s。不是通过全量基线前后对比估计增量。

复现：

```sh
python -m pytest tests/research/test_causal_invariants.py tests/research/test_research_feature_cache.py tests/research/test_walk_forward_factor_selection.py tests/research/test_tier2_indicators.py -q --durations=10
python -m pytest tests/research/test_causal_invariants.py tests/research/test_factors_phase1.py tests/research/test_funding_carry.py tests/research/test_multi_mechanism_signals.py tests/research/test_partitioned_walk_forward.py -q --durations=10
```

## 交付

实现 Commit：[4592b5e9](https://github.com/Wind-Maker1001/FactorLab/commit/4592b5e9)。

Draft PR：[FactorLab #345](https://github.com/Wind-Maker1001/FactorLab/pull/345)。保持 Draft，不自动合并。
