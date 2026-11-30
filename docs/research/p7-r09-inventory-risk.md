# P7-R09：Grid 库存年龄、浮亏预算和风险退出

**NO LIVE MONEY · EXPLORATORY_RESEARCH · ECONOMIC_ADVANTAGE_NOT_ESTABLISHED**

库存风险约束能减少后窗损失，但没有建立跨窗口的账户经济优势。年龄规则主要通过第一次超龄后退出并停止整个剩余窗口降低敞口，同时牺牲全部盈利闭环；浮亏预算保留闭环、改善后窗亏损和回撤，但退出损失仍大于预算尺度且落后现金和固定持有；两批上限因原层级生成顺序只保留远端买单，零成交、最终耗尽重播次数，不是有收益优势的Grid。

## 1. 比较前冻结的规则与时序

两个已经使用过的90天窗口：R04B `[2026-05-14,2026-08-12)` 与 R07 `[2026-08-12,2026-11-10)` UTC。均为探索性样本，不是新 OOS。复用 B/geometric、1000 USDT、零初始库存、0.1单位网格批次、100小时TTL、原参与率；基础手续费/滑点4/6bps，压力8/12bps。四臂×两窗口×两成本，共16账户；另重复一个完整账户验证确定性，没有调整候选阈值。

- **baseline**：原始 Grid。
- **age**：真实FIFO最老未结批次达到100小时，撤已有BUY并禁止新增BUY，保留SELL；达到200小时启动受控退出。最老存续批次低于100小时后门控解除；进入受控退出不可逆，本窗口不重启。
- **loss**：令 E 为当前Paper账户权益，R 为FIFO已实现毛损益减截至当前全部交易费用，U 为当前FIFO未结库存毛浮动损益。剩余额度 `0.005 E + R + min(U,0)`。持有库存且额度不大于零时禁BUY并启动受控退出。已实现盈利补充额度，已实现亏损与买入费用消耗额度，浮盈不补充额度。E已包含盈亏；公式决定触发，不再次扣减NAV。
- **cap**：持仓加全部活动BUY剩余数量不超过0.2单位。从原层级生成顺序接受可容纳订单，不重排、不调整层级选择。已有SELL照常。

规则在候选比较前记录，分别以既有TTL、实际权益比例和两批库存为经济尺度。成本、行情、资金规模、网格及执行假设均未增加收益假设。

资金费使用原始历史结算事件事后归因，不回写Paper现金约束、不进入触发公式；这不是资金费参与现金约束后的执行回测。滑点仅进入成交价一次，手续费仅记账一次。USDM权益守恒为 `equity = cash + unrealized`，不是现货的现金加持仓市值。

研究观察使用已完成小时。只有观察前存在的订单才有当前Bar撮合资格；新观测触发的BUY门控在撮合准入处阻止尚未发生的BUY，撤销随后通过原确认流程执行。风险SELL须在撤单确认后生成，最早下一Bar成交。每次成交按实际增量进入FIFO，部分卖出消耗最老批次，不重置剩余年龄。禁BUY不是PAUSED，EXITING不是清仓；实际归零才EXITED。已有库存即使因突破、回撤或换手进入PAUSED，仍按最新有效账户权益、价格与FIFO批次检查200小时年龄及浮亏预算退出条件；未触发时保持PAUSED禁买，触发后沿用受控退出，不重启已进入EXITING/EXITED的账户。

## 2. 完整账户结果

金额USDT，回撤为小时采样百分比，均从初始1000开始。原始NAV、调整后NAV及逐小时路径全部保存在[metrics.csv](../validation/history/README.md)（原路径：`docs/validation/p7-r09/metrics.csv`）和各账户hourly/funding-nav文件。下表原净收益加1000即原NAV；调整NAV已含全部结算现金流。

|窗口|成本|规则|原净收益|资金费|调整NAV|调整净收益|原回撤%|调整回撤%|
|---|---|---|---:|---:|---:|---:|---:|---:|
|R04B|base|baseline|4.949997|−0.667103|1004.282894|4.282894|0.433542|0.436761|
|R04B|base|age|−0.613392|−0.141954|999.244654|−0.755346|0.117241|0.126864|
|R04B|base|loss|4.949997|−0.667103|1004.282894|4.282894|0.433542|0.436761|
|R04B|base|cap|0|0|1000|0|0|0|
|R04B|stress|baseline|4.630056|−0.667103|1003.962953|3.962953|0.434160|0.437379|
|R04B|stress|age|−0.656785|−0.141954|999.201262|−0.798738|0.117244|0.126867|
|R04B|stress|loss|4.630056|−0.667103|1003.962953|3.962953|0.434160|0.437379|
|R04B|stress|cap|0|0|1000|0|0|0|
|R07|base|baseline|−8.671510|−0.177507|991.150983|−8.849017|1.244350|1.252861|
|R07|base|age|−1.055166|−0.025478|998.919356|−1.080644|0.129294|0.130209|
|R07|base|loss|−7.060471|−0.227394|992.712136|−7.287864|0.916202|0.933578|
|R07|base|cap|0|0|1000|0|0|0|
|R07|stress|baseline|−8.854211|−0.177507|990.968282|−9.031718|1.261561|1.270072|
|R07|stress|age|−1.098333|−0.025478|998.876189|−1.123811|0.129297|0.130212|
|R07|stress|loss|−7.280096|−0.227394|992.492510|−7.507490|0.933406|0.950784|
|R07|stress|cap|0|0|1000|0|0|0|

age在前窗分别少赚5.038240/4.761691，后窗分别减亏7.768373/7.907907；没有跨窗口收益一致性。loss在前窗完全不改变路径，后窗分别减亏1.561153/1.524228。两者后窗均未盈利。

## 3. 闭环、残余与退出：损失没有因清仓而消失

完整闭环必须整批被普通SELL消耗且没有风险退出污染。下面净贡献已扣交易费，滑点包含在成交价，资金费另列。普通卖出、风险退出、残余三者加总为原账户净收益；本次普通卖出恰好全部属于完整闭环。

|窗口|成本|规则|完整闭环数|闭环净贡献|退出净贡献|残余净贡献|期末数量|
|---|---|---|---:|---:|---:|---:|---:|
|R04B|base|baseline / loss|8|5.115978|0|−0.165981|0.1|
|R04B|stress|baseline / loss|8|4.818029|0|−0.187973|0.1|
|R04B|base|age|0|0|−0.613392|0|0|
|R04B|stress|age|0|0|−0.656785|0|0|
|R07|base|baseline|4|0.592832|0|−9.264343|0.4|
|R07|stress|baseline|4|0.491513|0|−9.345724|0.4|
|R07|base|age|0|0|−1.055166|0|0|
|R07|stress|age|0|0|−1.098333|0|0|
|R07|base|loss|4|0.592832|−7.653303|0|0|
|R07|stress|loss|4|0.491513|−7.771609|0|0|
|两窗|两成本|cap|0|0|0|0|0|

R04B baseline/loss闭环资金费后为4.448875/4.150926。R07 baseline闭环资金费后0.432305/0.330986，残余资金费后−9.281322/−9.362704。loss保留相同闭环，但退出资金费后为−7.720169/−7.838476；两项相加才是−7.287864/−7.507490。age全部账户损益均来自风险退出及其持有期间资金费。

**cap的零成交是规则交互，不是库存交易优势。** 原网格按价格从低到高生成，两个额度先被163.47、171.97的远端BUY占用，挤掉更近的BUY。两个窗口都没有这些订单的成交，仍有挂单资金占用，最终以既有 `EXPIRY_RESEED_LIMIT` 进入PAUSED。没有事后改成“优先最近层级”，因为那是另一条待冻结的规则。

## 4. 持有年龄、敞口与占用

年龄使用真实FIFO片段，卖出片段到其成交时刻，期末余额到最后小时末（右删失）；平均值按片段数量加权，包含已卖和未卖批次。它不是只对期末库存求均值，也不是平均持仓成本推算年龄。cap没有批次，CSV中的0是空样本记号，不代表成功缩短了库存年龄。

|窗口|成本|规则|最大/平均观察小时|最大名义敞口|最大资金占用|
|---|---|---|---:|---:|---:|
|R04B|base|baseline / loss|667 / 300.889|63.144|173.760763|
|R04B|stress|baseline / loss|666 / 300.778|63.144|173.834527|
|R04B|base|age|201 / 201|22.502|160.378126|
|R04B|stress|age|201 / 201|22.502|160.442251|
|R04B|base|cap|无批次|0|45.822322|
|R04B|stress|cap|无批次|0|45.840643|
|R07|base|baseline|630 / 255.250|77.480|188.387325|
|R07|stress|baseline|630 / 256.250|77.480|188.462650|
|R07|base|age|201 / 201|22.154|157.850115|
|R07|stress|age|201 / 201|22.154|157.913230|
|R07|base|loss|526 / 232.714|59.988|188.387325|
|R07|stress|loss|526 / 233.857|59.988|188.462650|
|R07|base|cap|无批次|0|47.118840|
|R07|stress|cap|无批次|0|47.137680|

age仅在约9.31%的小时持有库存；两窗都在第一批库存触及200小时后退出，此后不再参与。它并非在后窗十月库存尾部附近精准止损。loss后窗平均名义敞口从19.805521降至16.231248（base），但最大资金占用没有下降，说明其触发晚于占用峰值。

## 5. 退出过程、成本与新风险

|窗口|成本|规则|退出次数|触发至实际完成小时|退出手续费|退出滑点|未完成退出|
|---|---|---|---:|---:|---:|---:|---:|
|R04B|base|age|1|1|0.008559|0.012847|0|
|R04B|stress|age|1|1|0.017108|0.025693|0|
|R07|base|age|1|1|0.008426|0.012646|0|
|R07|stress|age|1|1|0.016841|0.025292|0|
|R07|base|loss|1|3|0.022140|0.033230|0|
|R07|stress|loss|1|3|0.044253|0.066460|0|

baseline和cap均无风险退出，loss前窗无触发；不能把这些路径的零次退出写成成功退出。全部触发退出的研究账户实际归零，期末均为EXITED；baseline及loss前窗仍有0.1残余，baseline后窗仍有0.4。

age在200小时触发、201小时实际卖完，说明年龄阈值不是成交期限。loss在11月5日14:59:59.999999 UTC（base）触发，权益994.776899，已实现净额0.567650，FIFO浮亏−5.790751，剩余额度−0.249216；小时观测已经越过预算。它随后按原0.1单位单笔上限分三次完成，期间仍承担价格变动，最终退出净贡献−7.653303。**0.5%是触发预算，不是硬损失保证。**

loss的资金费从baseline −0.177507变为−0.227394，反而多付约0.049887；全账户基础交易成本从0.258510增至0.295471。残余归零同时伴随实际退出亏损、额外交易成本及更不利的资金费，均已纳入NAV，没有转移到表外。没有量或仅部分成交时，定向测试中的退出仍为EXITING并保留真实仓位。

## 6. 现金、固定持有与既有滞后动态对照

直接复用R07发布的旧窗资金费对照和新窗指标，不重估对照或为每条风险路径另挑目标。固定持有数量为既有0.12/0.13，动态为既有 `lag_B_geometric`。全部两档成本差额及回撤差见[comparisons.csv](../validation/history/README.md)（原路径：`docs/validation/p7-r09/comparisons.csv`），对照原值见[existing-controls.csv](../validation/history/README.md)（原路径：`docs/validation/p7-r09/existing-controls.csv`）。

基础成本下的资金费后收益差，正值表示研究臂更好：

|窗口|规则|相对现金|相对固定0.12|相对固定0.13|相对原滞后动态|
|---|---|---:|---:|---:|---:|
|R04B|baseline / loss|4.282894|6.069182|6.218040|−0.442629|
|R04B|age|−0.755346|1.030943|1.179800|−5.480869|
|R04B|cap|0|1.786289|1.935146|−4.725522|
|R07|baseline|−8.849017|−3.930473|−3.520594|−0.759192|
|R07|age|−1.080644|3.837900|4.247779|7.009181|
|R07|loss|−7.287864|−2.369320|−1.959441|0.801961|
|R07|cap|0|4.918545|5.328423|8.089825|

age前窗相对动态收益更差但回撤低0.295218个百分点，后窗收益和回撤都改善；loss前窗仍落后动态，后窗优于动态但仍落后现金、两个固定持有且回撤更大。cap与现金收益相同却有挂单占用和重播生命周期，不能认定优于现金。压力情景没有改变上述方向。

## 7. 五个研究问题与下一阶段

1. **是否减少库存尾部损失？** age和loss后窗实际退出损失均小于原残余尾损，最大观察年龄从630降到201/526小时；但age丢弃所有闭环，cap根本没有建立库存，不能以残余为零单独宣称成功。
2. **是否改善账户收益和回撤？** age两窗回撤均下降，但前窗由盈转亏；loss前窗不变、后窗收益与回撤改善但仍显著亏损。没有规则建立同时优于现金和既有对照的跨窗口经济优势。
3. **是否依赖后90天特定行情？** 是。age前窗的机会成本与后窗的避险收益方向相反；后窗改善还来自早在八月终止策略，不是持续经营下的库存修复。loss只在后窗触发，两个已用窗口不能证明普适性或OOS有效性。
4. **是否有未完成退出、成本转移或新风险？** 这16账户的触发退出全部完成，但触发后还需1/3小时；预算可穿透，资金费和交易成本可增加。cap暴露了远端挂单占满额度、零成交并耗尽重播次数的新交互；age引入长期停机与失去反弹闭环的经济代价。
5. **哪些规则可进入下一阶段冻结验证？** 仅将原样的loss规则保留为小规模前瞻“风险限制”假说候选：它保留闭环且后窗两档都减亏，但不是已证明收益优势或Demo交易准入。当前终止式age和原顺序cap不进入下一阶段；若改变重启或层级优先级，应另行冻结为新规则，不能挪用本轮结果。下一阶段也可据此不继续投入；本研究不支持扩大资金、搜索参数或自动部署。

## 8. 验证、实现与复现

研究入口复用 `grid_paper.run_experiment`、GridExecution、PaperBroker、TradingController、PaperStore、`grid_fifo.attribution`、`grid_funding.analyze_account` 与既有评价/对照。新增模块只由研究Paper入口的可选参数选择，Demo路径未接入。

38项已有Paper/FIFO/资金费定向用例及10项新增风险/汇总用例通过。新增覆盖FIFO部分卖出年龄、100/200小时边界、禁买保留SELL、挂单额度、未来价格前缀隔离、后续Bar成交、无量及部分退出、预算算式、USDM现金/权益守恒、零成交汇总和重复一致性。全窗口R07/base/age额外重复一次，逐小时、逐成交及完整result完全一致；四条baseline逐小时和成交序列全部与原研究一致。验证文件见[validation.json](../validation/history/README.md)（原路径：`docs/validation/p7-r09/validation.json`）、[determinism.json](../validation/history/README.md)（原路径：`docs/validation/p7-r09/determinism.json`）和定向JUnit XML。

PAUSED退出回归共21项风险/汇总用例通过，另38项既有Paper/FIFO/资金费用例通过，证据见[paused-risk-tests.xml](../validation/history/README.md)（原路径：`docs/validation/p7-r09/paused-risk-tests.xml`）与[paused-existing-tests.xml](../validation/history/README.md)（原路径：`docs/validation/p7-r09/paused-existing-tests.xml`）。暂停用例覆盖后续200小时退出、后续0.5%预算耗尽、父类同次检查先暂停再转退出、成交时父类暂停、阈值前不恢复买入、零库存、无量、部分成交、最小名义金额阻断及退出后不重复触发。

PAUSED退出修复的历史影响核对见[paused-impact.json](../validation/history/README.md)（原路径：`docs/validation/p7-r09/paused-impact.json`）：逐一核对全部16账户的已发布小时库存、权威完整风险转换及成交记录，age/loss均未进入PAUSED；仅4个cap账户因重播上限各暂停60小时，均零成交、零库存。没有账户经过PAUSED且持有库存的受影响状态，因此无需复算，原收益表、对账及研究结论保持有效；参数与既有输入未变。

16账户FIFO/NAV归因误差最大约1e−25 USDT，原NAV差同量级，USDM现金加未实现损益与权益差最大约2.1e−13。资金费逐小时持仓与实际成交事件核对，普通卖出/退出/残余分配之和等于账户总资金费。摘要开发中修正过USDM守恒公式与空成交布尔索引；已完成账本只重新归因，没有为此重做策略交易或调整阈值。

在仓库根、现有pandas/pyarrow环境运行，输出根必须不存在：

```bash
export PYTHONPATH=src
DATA=D:/Code/FactorLab-worktrees/p6-d02-binance-history/results/p6-d02
EVIDENCE=D:/Code/FactorLab-final-evidence
python tools/research/run_grid_inventory_risk.py \
  --repository . --output <新的本地证据目录> \
  --old-snapshot D:/Code/p7-r04b-official-payloads/certified/runs/bde00b2f948842e2b8c2a00465a9f8c6 \
  --new-snapshot "$DATA/hourly/runs/bddaab1cd5c943e28caa62c0fc49ef33" \
  --old-funding "$EVIDENCE/p7-r05-funding-economics-acquisition/funding.json" \
  --new-funding "$DATA/daily/runs/bb0c43caaebd4e46a612b75b9b8b2b15/funding.parquet"
python tools/research/publish_grid_inventory_risk.py \
  --root <上述证据目录> --repository . --output <新的紧凑发布目录> \
  --old-grid "$EVIDENCE/p7-r04b-e01-grid-study" \
  --new-grid "$EVIDENCE/p7-r07-temporal-stability/accounts"
```

本次权威SQLite及完整账户文件位于 `D:/Code/FactorLab-final-evidence/p7-r09-inventory-risk-final`，重复账户位于相邻 `p7-r09-inventory-risk-repeat`。冻结配置与数据身份见[design.json](../validation/history/README.md)（原路径：`docs/validation/p7-r09/design.json`）。交付逐账户小时NAV、资金费NAV/结算、成交、FIFO匹配/批次和触发事件，不复制大型SQLite。不重新下载行情，不建立新回测框架。


## State-conditioned risk budgets (P7-R14)

`NO LIVE MONEY / FINANCIAL_NOT_ESTABLISHED`

### 研究问题与边界

在相同价格路径、权益、费用、容量和权威 Paper 账户规则下，对照原始 Grid 与仅增加动态风险预算的 Grid。回撤下降必须同时结合收益、参与率和实际暴露解释，不视为空仓策略的经济优势证明。

冻结基准为 MC-03 的几何 Grid；策略定义见 `configs/research/p7-r14-regime-risk-budget.json`。原始策略与规则文件不变。研究不引入期权、模型训练、交易所接口或新的撮合/FIFO 系统。

### 已有能力审计

`GridExecution` 已对库存加未成交买单、预留资金、committed capital、交易所最小数量与名义金额、回撤和周转进行约束；订单提议本身占用容量。`TradingController` / `PaperBroker` 决定实际订单和成交，撤单请求在确认之前不释放风险。

`InventoryRiskGrid` 已演示研究 subclass 的买单准入、库存年龄/损失退出和事务 staging 扩展。现有 `_risk(exit_position=True)` 是整仓退出，不是仅卖超额库存；退出等待确认、受容量限制，过滤器也可留下存量。P7-R14 复用该退出生命周期，不实现第二套再平衡器，不在预算下降时篡改库存或账本。

自定义 `StrategyProtocol` 可复用于预算生成，其日频 `run_custom_strategy` 不适用于小时级 Grid：预算适配器调用协议策略而非 A 股目标仓位执行器。网格价格构造、算术/几何/ATR 逻辑均由原有网格实现提供；收盘价 MC 场景仍禁止 ATR，不补造 OHLC。

MC-01 WAL 账户保持原同步和会计规则。MC-03 生成器、实验追踪、FIFO、lifecycle 与 ResearchEvaluation 继续作为输入与评价来源。M17、R13、MC-05 不属于变更范围。

### 冻结时间和预算规则

状态使用 24 个已经完成且可取得的对数收益，其样本波动率采用 `ddof=1`，趋势为收益和；波动严格高于冻结阈值为 high，趋势和不小于零为 up。阈值来自历史冻结前缀，历史 `available_at` 不早于实际采集时间。

预算以一根已完成 Bar 滞后作用于后续决策，不使用当前未闭合 Bar，也不读取生成器潜在状态。种子历史和阈值均在模拟开始前可用。

|状态|库存上限系数|单次新开仓名义额度系数|暂停新买单|
|---|---:|---:|---|
|low_up|1|1|否|
|low_down|0.75|0.75|否|
|high_up|0.75|0.50|否|
|high_down|0.50|0.25|是|

所有额度只能收紧原限制。数量向下量化，不为清除零成交而向上调额。已有买单不再符合预算时请求确认驱动撤单，其在确认前的成交仍按原执行逻辑入账。确认库存高于新预算时触发原有整仓风险退出；不自动重启，退出后参与率下降作为结果报告。

静态低暴露对照使用独立种子的校准路径，以 `clip(B平均名义暴露/A平均名义暴露, 0, 1)` 一次冻结预算系数，无参数搜索。该系数不保证评价样本严格等暴露，报告实际残差。

### 研究进度

审计、预算规则和配对入口已冻结。小样本 20 个账户完成，耗时 34.136 秒；正式研究实现 `ecec74e` 完成 174 个账户，耗时 709.272 秒。预算及配对最终 26 项测试通过，相关回归与首轮失败原因完整记录于 [验证报告](../validation/history/README.md) (original `docs/validation/p7-r14/REPORT.md` at `433cd82`)。

正式结果显示 B 降低风险同时显著减少暴露，部分场景收益也下降。静态对照存在校准零暴露与最小名义额导致的零成交，评价期未形成严格等风险比较。未据结果重新校准或调整规则；结论是工程对照完成，市场状态识别的独立经济优势尚未建立。完整冻结结果、风险归因、账户对账及复现命令见验证报告。

### 证据解释

当前历史快照的取得时间晚于历史观察期，不能据此声称当时真实可部署或严格历史前瞻。研究输出保持 `FINANCIAL_NOT_ESTABLISHED`。模拟收益仅是冻结场景下的工程与风险比较，资金费率沿用原研究的 `NOT_SIMULATED`。


## Source and recovery

Source snapshot `433cd82`; original repository paths: `docs/research/p7-r09-inventory-risk.md`, `docs/research/p7-r14-regime-risk-budget.md`. Original study statuses describe their frozen evidence, not blanket restrictions on later studies. Recover original Markdown and locate original study payloads through [history recovery](../validation/history/README.md) and [INDEX.csv](../validation/history/P13-04-INDEX.csv), filtering by original path; Git originals remain available with `git show 433cd82:<original-path>`. New study outputs belong under `results/`.
