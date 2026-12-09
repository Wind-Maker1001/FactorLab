# AUDIT-R07 金融与统计改善

基线：`0fbbd4e8d78c810c9cd4357ecaf0f60a86bd2857`，包含已合并的 AUDIT-R01。

本次处理 16 项经独立复核收窄的金融与统计改善。逐 ID 处置与验证见 `remediation-status.json`，历史筛选和原结果关联见 `historical-impact.json`。因子、数据时间、模型原生的详细合同分别见 `factors.md`、`data-time.md`、`model-native.md`。

## 共享账户与代理模型

A009 将标准回放的 prior-session 合同复用于独立共享账户入口，在构造信号提供者之前拒绝首市场记录起点，防止索引回绕。

A010 保留原单区间 NVDA 代理模型，不改 NAV：按小时收盘价触发并同价全额成交，每次买入最多 0.04 单位，受可用现金约束，最低买入名义额 5 USDT，单边费用滑点 5 bps。结果收据明确不含资金费、保证金与清算成本。代理结果及正权重含代理的跨所聚合不具有完整成本策略排名资格；零代理权重对照不因此被排除。资金费文件仅供摘要，非法或非有限 rate 拒绝，不以零填充。

## 风险预算

A011 区分资本预算的单位和与目标敞口的风险上限。bounded simplex 验证 `n*lower <= 1 <= n*upper`，动态袖套初始化受同一可行域约束。预算必须有限、非负、单位和；目标可保留现金。组合先净额，再对空头同时应用 short、gross 和 effective 上限，随后按剩余空间缩放多头，避免非默认 short_cap 使多头翻转。各风险参数是上限，不是必须用满的最低敞口；非负上限允许零敞口，可行域不靠简单截断负 scale 伪装。短仓先满足全部上限后，剩余额度的浮点负残差归零，避免耗尽有效敞口额度时将多仓翻为微小负数；合成反例原产生 `-3.469446951953614e-18` 的多仓，修正后为零。

## 指标口径

A012 保留不同金融含义，不统一改写公式：

|入口|turnover|MaxDD|DSR|
|---|---|---|---|
|legacy fast/execution|每次买卖名义额较大一侧 / 调仓前权益，窗口求和|按对应指标字段的符号|未提供不当作零|
|strategy_package_replay|买入加卖出 gross notional / 当日开盘权益，窗口求和，不除二|保留原符号|另依试验族合同|
|strategy_stress|实际 fills gross notional / prior NAV，窗口求和|正损失幅度|未提供不当作零|
|capital_precision|实际 fills gross notional / prior NAV；另给 252 日年化|保留其已声明字段|未提供不当作零|
|external_validation financial|独立字段|signed drawdown|每日 Sharpe 的 null variance 近似 `1/(n-1)`，252 日年化|
|metrics.overfitting|不推算缺失交易|不转换缺失字段|使用声明的 trial count 与跨试验 Sharpe variance|

ResearchEvaluation 的 maximum_drawdown 元数据明确为 `NAV / running_peak - 1` 的负号回撤，与实际数值一致。公共 portfolio 指标缺失 turnover/cost 保持 NaN，部分缺失不再求和为完整数值。ResearchEvaluation 对未声明 turnover convention 的列保留原始表，但不给可比较 turnover 指标；显式 convention 进入现有 metadata，既有比较合同拒绝不同口径。口径转换应在评估前用原始成交/权益完成，不能仅将所有 turnover 乘二，因为分母也可能不同。

## 权益与年化

A034 年化收益限定为无外部现金流的非负权益简单收益路径；任意收益低于 -100% 明确拒绝，完全损失保持 -100%，在连乘前识别吸收事件，避免先前增长乘积溢出后乘零得到 NaN；有限反例为 650 次 +200% 后一次 -100%。底层净值和回撤不裁剪负权益，也不丢弃亏损观测。现有 FIFO 时长属于多头成交配对，不扩展成未被实际消费者要求的多空账本。

## 验证记录

模型与原生五个定向文件在补齐声明依赖的 Python 3.14 隔离环境中：98 passed，102.72 秒，覆盖 CPU parity、MLP Inf 拒绝与 NaN 正常路径。冷发布测试经独立审查补上编译后、发布前的双进程屏障，补验 1 passed，5.98 秒，确定覆盖两个冷编译产物竞争发布。首次缺依赖运行保留在领域报告，不将环境失败当作数值误差。

账户与指标九个文件首次运行 149 passed、1 failed；失败是既有测试调用未声明新增 turnover convention，补充明确口径后该文件 17 passed，5.27 秒。因子路径分次运行 12 passed、50 passed、359 passed，具体命令、重叠范围和警告见 factors.md，不将分次结果冒充一次整套测试。

风险预算浮点额度、CAGR 吸收事件及 ResearchEvaluation signed drawdown 元数据修正后，三个相关测试文件 44 passed，5.47 秒。

数据与时间路径两组定向测试分别 52 passed（6.32 秒）、60 passed（85.09 秒），覆盖 funding 版本→Hub→面板→执行、collector、严格时点、墙钟 session、分钟归属和合成量。最初八个拒绝测试误用 ValueError，按既有 DataQualityError 合同纠正断言后通过。四模型端到端收据测试首次因隔离环境缺少 LightGBM 失败；补齐项目声明的 LightGBM 4.6.0、XGBoost 2.1.4 后，1 passed（42.07 秒），验证实际 run.json 的 membership 模式与 cutoff。详细证据与历史候选见 data-time.md。

独立审查分别覆盖账户/预算/指标、因子/sequence、模型/原生以及数据/时间的实现与相关测试。确认的预算舍入、完全损失吸收性、drawdown 元数据及冷发布测试同步问题均已修正并定向回归；因子与数据/时间审查未发现其他已证实问题。

## A012 benchmark 口径透传补验

`ResearchEvaluation.benchmark()` 增加可选 keyword-only `turnover_convention=None`，原样传给 portfolio；未修改 `_compatible()` 或缺失指标政策。同口径策略与 benchmark 可执行比较及日收益配对推断，不同口径仍拒绝两类操作。声明口径不生成成交数据：缺少真实 turnover 列时仍为 NOT_COMPUTABLE，原始表不补零；有真实列时按其声明口径计算。

检查全部 Python benchmark 调用：grid_synthetic 的策略与 benchmark 均未声明口径，保留兼容调用；既有 evaluation 配对测试同样保留。新增参数化回归分别覆盖 benchmark 有、无真实 turnover 的情形，并保留未声明口径行为。

仅运行 `python -m pytest tests/research/test_research_evaluation.py -q`：**19 passed，5.11 秒**；未重复其他 R07 回归。实现与新增回归经只读独立复审，无已证实问题。

## 历史处置与结论

16 项处置均见 remediation-status.json。A019 源身份与逐事件情景已实现，但 Regular/Special 同刻经济关系没有可靠供应商合同；信号聚合明确拒绝，Special 默认费用回放拒绝，仅显式 linear_scenario 可执行，相关 TODO 和暂缓依据见 data-time.md。

historical-impact.json 保留逐项触发条件、已查候选和具体缺失输入。已定位 P10-04 的 193 日 proxy 跨所汇总，关联更正其完整成本比较资格，原数字保留；没有将摘要资金费记录冒充已入 NAV 的费用。其余缺少匹配原始输入的候选不宣称零影响，不据合成回归推断历史损失。不重跑已完成的 R01 历史复核，不全量重放科研历史，也不重训未确认输入变化的模型。
