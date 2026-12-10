# A03-R01：证券数量规则与回放换手验证

日期：2026-12-10。起点为最新 `origin/main`：`17b5133206ae5f8faab80544da85ebce491c253c`。验证使用 Python 3.14.0、独立环境及合成数据。

## F001：目标数量规则

`src/factorlab/backtest/target.py` 原先按全局 `board_lot` 取整，并省略 `_execute_order` 的 `size_rule`；正式 `run_target_weights` 则调用 `_size_rule(symbol)`。单标的适配器现复用同一个规则解析器及 `OrderSizeRule.round`，将规则传给现有成交器，使费用预算内的可负担数量搜索也遵守证券最小数量和增量。缺失开盘价路径及不足最小数量的拒绝记录使用该证券 minimum。

独立复现：四个恒价交易日，`688001.SH`，开盘/收盘 10 元，初始现金 1500 元，无费用，第一日收盘目标 100%。修复前适配器成交 `[100]`，正式目标权重路径成交 `[]`；适配器最终持仓 100、现金 500、权益 1500。修复后两条路径均无成交，持仓 0、现金及权益 1500。

独立合法数量枚举验证：在 minimum 起点按 increment 遍历，筛选 `数量 × 10 × (1 + commission_bps / 10000) <= 现金`，不调用产品取整函数生成期望值。

| 证券/规则 | 现金 | 零费买入数量 |
| --- | ---: | ---: |
| STAR，minimum 200 / increment 1 | 1500 | 0 |
| STAR，minimum 200 / increment 1 | 2500 | 250 |
| 主板，100 / 100 | 1500 | 100 |
| 自定义证券覆盖，180 / 30 | 2500 | 240 |
| 自定义证券覆盖，180 / 30 | 1500 | 0 |

上述各例另覆盖 10bps 佣金；例如 STAR 2500 元此时只能买入 249 股，单边费用 2.49 元，买后现金 7.51 元，平仓后现金 2495.02 元。测试逐日核对数量、现金、费用、权益及归一化 NAV。自定义规则费用约束同样由合法数量枚举检查。

保留 entry/exit 合同：正目标仅在空仓时入场，已有持仓不因更低正目标连续减仓；零目标退出，NaN 保持。退出不对全部库存重新施加入场 minimum，249 股等非主板整手库存可以退出。失败订单继续沿用现有后续开盘重试与目标覆盖机制。Dual MA 的策略和买入持有基准实际调用链分别覆盖 STAR 1500 元拒绝及 2500 元合法成交。未更改全局 board_lot、市场范围或策略证券规则。

## F004：显式换手口径

仅修改两个回放消费者的 `ResearchEvaluation.portfolio` 调用，不修改评估器、逐日数据或统计实现。

- `src/factorlab/research/strategy_package_replay.py`：使用现有 `SUM_BUY_PLUS_SELL_OVER_PRIOR_NAV`。每天买入加卖出成交金额，不减半，除以前一交易日归一化 NAV × 初始现金，首日 NAV 取 1；窗口汇总为逐日比率之和，不年化。
- `src/factorlab/research/strategy_package_funding.py`：显式声明 `SUM_BUY_PLUS_SELL_OVER_INITIAL_CAPITAL`。将日内各次成交金额按 UTC 日期累加，除以初始资本；窗口汇总为逐日比率之和，不年化。资金费结算不作为成交金额。

评估器现有接口接受显式口径身份；第二条标签表达已经存在的不同分母，不是新增默认口径或计算实现。两者不合并为可直接比较的指标组。

### 独立数值复算及前后对比

现金合成回放：初始现金 10000；买入 800 × 10 = 8000，费用 8；卖出 800 × 12 = 9600，费用 9.6。卖出前期初权益为 11592，因此每日换手为 `[0, 0.8, 9600/11592, 0]`，总计 **1.6281573498964805**。不能替换为 `17600/10000 = 1.76`。最终现金 **11582.4**，NAV **1.15824**。

资金费合成回放：同一 UTC 日四次成交，依次为买入 3.996 × 100、平多 3.996 × 110、开空 2.724 × 110、平空 2.724 × 105。成交金额总计 **1424.82**，除以初始资本 1000 得 **1.42482**；转向的两笔成交均计入。最终现金 **1052.001640**，NAV **1.05200164**。

修复前两个汇总均为 `value=null, status=NOT_COMPUTABLE, reason="missing turnover convention"`；修复后分别返回上述数值且 `status=OK`。零成交的现金四节点及资金费两节点均返回零且 `OK`。

在基线源码与修复源码分别运行相同合成夹具，移除唯一预期改变的汇总 `portfolio_turnover` 后，对比结果完全相等：全部其他指标、每日评估数据（含逐日换手）、成交/订单、最终现金及 NAV。未改写历史回执或研究结论。评估器原有缺口径不可计算及不同口径拒绝比较的测试保持通过。

## 实际测试结果

修复前单独运行七个审计节点：**7 failed in 9.10s**，均重现缺失换手口径。

定向运行以下九个文件：

```text
python -m pytest -q --tb=short
  tests/research/test_target_quantity_rules.py
  tests/research/test_dual_ma.py
  tests/research/test_dividend_execution.py
  tests/research/test_custom_strategy.py
  tests/research/test_custom_strategy_rejections.py
  tests/research/test_strategy_package_replay.py
  tests/research/test_strategy_package_funding.py
  tests/research/test_strategy_package_round2.py
  tests/research/test_research_evaluation.py
```

首轮 **186 passed, 1 failed, 9 skipped in 57.56s**。唯一失败是新增 Dual MA STAR 合成夹具沿用 2018 年日期，不在 STAR 涨跌停规则覆盖期；将该夹具移至 2025 年后，仅重跑数量文件，**12 passed in 2.52s**。合计此组 **187 个不同节点通过、9 跳过**；原七个节点全部通过。九个跳过项要求 commit-pinned installed research wheel。

正式执行器定向回归：

```text
python -m pytest -q --tb=short
  tests/research/test_portfolio_execution.py
  tests/research/test_execution_capacity.py
  tests/research/test_portfolio_dividend_execution.py
```

结果：**55 passed in 6.76s**。两组共 **242 个不同节点通过、9 跳过**。覆盖普通及自定义数量、STAR 增量、手续费、持仓/退出、正式目标权重、分红、容量约束、策略、现金/资金费回放和换手比较合同。

未运行约 14000 项完整默认套件、真实行情或券商交易；未执行部署或 P24。验证仅支持上述合成及定向软件合同，不覆盖真实市场撮合、历史金融结论或生产运行。

## 最小实现

业务变更限于三个调用端文件：单标的数量规则复用，及两处显式评估参数。公共接口、金融引擎、日度 HAC、稳健性实现均不变。新增合成数量回归，扩展既有回放回归的独立换手核对；没有引入新框架。
