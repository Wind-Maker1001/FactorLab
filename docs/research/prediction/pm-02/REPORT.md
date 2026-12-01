# PM-02：事件逻辑与组合兑付研究

## 研究边界

本研究证明结构化解释下的数学关系，不预测概率，不执行交易。数学关系、自然语言结算语义确认及历史结算一致性分别记录。PM-01 提供公共市场模型；PM-03 消费兑付矩阵进行成本和回放研究；PM-04 消费冻结逻辑索引。

## 方法与当前证据

使用独立研究可选依赖 Z3 搜索关系的否定命题；先验证前提可满足，矛盾前提返回 UNKNOWN。数值使用精确实数约束，时间必须携带时区。累积事件的窗口包含单调性必须显式启用并记录假设，快照不继承该假设。分类变量保留未列出的字符串，因而可检测候选结果遗漏。

已实现结构化表达、关系验证、有限真值投影、异常兑付矩阵和有限预算连续 LP。已在 Python 3.13 独立研究环境完成 15 项针对性测试，覆盖独立有限域枚举、严格时间边界、原文证据、异常兑付和真实规则。研究依赖单列 `prediction-logic`，不进入执行环境。

公开样本复用 PM-01 的只读公开数据归档；冻结夹具为 `tests/prediction/fixtures/pm02-real-candidates.json`，保留市场身份、完整原始规则、来源 URL、抓取时间、规则版本和原始响应指纹。固定抽样不按历史收益或结果筛选。

## 真实样本结果

共 154 组去重真实候选，覆盖 308 个真实合约：数值分区 1 组、数值阈值 31 组、候选结果 89 组、日期或数值变化 20 组、显式不同截止时间 10 组、跨平台同类事件 2 组、跨平台同主题但谓词冲突 1 组。每个平台最多抽取 60 个独立事件的相邻合约，不做单事件两两组合扩张。日期/数值模板仅提出候选，不推断累积性。

严格确认的真实结算关系 **0 组**，完整现实语义无法确认 **154 组**。其中 Fed 2026 降息计数的 13 个合约，在共享非负整数计数与正常最终结算假设下，数学上证明 MutuallyExclusive、Exhaustive、Partition；这是同一组的 3 项性质，不增加真实候选组数。规则给出 50bps 计作 2 次、1–24bps 计作 1 次，但未明确其他非整单位切幅的舍入，也未给出完整异常兑付，因此不把条件分区证明视为全状态金融保证。

跨平台审阅：

- Polymarket `616902` 是 2026 全年零次降息；Kalshi `KXFED-27APR-T4.50` 是 2027 年 4 月会议后目标利率上界大于 4.50%。观测量及时间都不同，不能等价。在独立观测量模型中可找到反例。
- Polymarket `565064`/`565065` 允许 AP、Fox News、NBC 三家一致宣告胜方即结算，若截至就职日仍未一致再按就职者；Kalshi `KXPRESPARTY-2028-R`/`-D` 主规则按就职党派，附加规则允许媒体共识加速但要求另见完整规则。媒体宣告与实际就职不同是候选反例；在缺少完整加速条款时，现实等价性仍为 UNKNOWN，而非已证实不等价。

自动规则匹配准确性为 **未测得**：标题/模板筛选不产生严格语义正标签，13 个 Fed 规则模板匹配也不是独立人工标注评测。历史结算一致性为 **未测得**：该冻结研究集合没有足以确认跨合约最终结算一致性的已核验结果，不根据价格等于 0/1 推断结算。不得将两项缺失指标写成 0% 或 100%。

## 兑付与数学结论

最大化所有可行状态中的最低净利润：`max t`，对每个状态 s 约束 `t ≤ Σᵢ(Pₛᵢ−cᵢ)qᵢ`，并有 `Σᵢcᵢqᵢ ≤ B`、`0 ≤ qᵢ ≤ Qᵢ`。预算 B、成本 c 和数量上限 Q 均有限；还可加入下限和线性数量约束。默认允许空仓，避免无机会时强行交易。有限数量上界使合法模型有界；仍分别报告求解器不可行、无界、求解中止和数值失败。返回结果使用 Decimal 逐状态独立重算，报告数值容差。未使用 MILP，不声称数量满足实际盘口的离散步长。

入口：`LogicContext.prove(relation)` 返回数学结果、反例和假设；`feasible_truth_states()` 返回有限真值投影及完整性。`build_matrix(context, legs, settlement_scenarios)` 要求显式给出联合异常场景及其完整性依据。`evaluate_portfolio(matrix, entry_costs, quantities)` 评估既定数量；`optimize_portfolio(matrix, entry_costs, budget=..., maximum_quantities=...)` 求连续最坏状态净利润。正常矩阵完整性不意味着自然语言语义已确认；两者由不同字段表达。

合成互补合约两腿价格各 0.4、预算 8、数量上限各 20 时，正常结算最优各持 10，成本 8、最低兑付 10、最低利润 2；加入双方全额退还入场价的取消状态后，最坏利润为 0。该结果证明退款会消除严格正的全状态利润，不表示真实市场金融有效。

真实 Fed 输出同时给出完整市场矩阵（异常兑付未知，`complete=false`）与仅正常结算条件矩阵（13×13 one-hot，明确排除异常）。默认数学组合评估拒绝不完整矩阵；下游可做明确标注条件范围的离线分析，不升级为无条件保证。

## 复现

安装研究依赖：`python -m pip install -e '.[prediction-logic,dev]'`。

```sh
python -m pytest tests/prediction -q
PYTHONPATH=src python -m factorlab.prediction.logic.study --config configs/research/prediction/pm-02.json --output results/prediction/pm-02/synthetic-study.json
PYTHONPATH=src python -m factorlab.prediction.logic.real_study --samples tests/prediction/fixtures/pm02-real-candidates.json --output results/prediction/pm-02/fed-count-study.json
```

可选重新取样使用 `python -I src/factorlab/prediction/logic/samples.py --database <PM-01公开归档SQLite> --output <新夹具路径>`；数据库以只读 URI 打开，采样时间和真实覆盖随来源变化，冻结夹具用于离线可复核测试。

TODO: 补齐平台完整异常/加速结算规则及独立语义标签后，再测严格关系数量与匹配准确性；待真实可核验结算产生后再测历史一致性。

## 交换协议 v1

`legs` 每项含 `leg_id`、`market_id`（PM-01 的 contract_id）、`platform`、`outcome`，可含 token_id。`states` 每项含 state_id、settlements、可获得的最终到账时间。`payoffs` 是状态 × 腿的十进制字符串矩阵，表示每单位最终收到的固定金额，不扣成本或费用。`refund_cost_fraction` 是相同尺寸矩阵，实际兑付为固定金额加该比例乘每单位入场价格（不含不可退费用）。

`complete` 表示状态枚举和异常条款映射是否完整；另附 `assumptions`、`rule_refs`。延期若无法确认最终金额或规则则不能输出无条件保证。正常事件 NOT 与 NO 腿的兑付不是同一概念，异常状态不能使用 1−YES 推导 NO 兑付。
