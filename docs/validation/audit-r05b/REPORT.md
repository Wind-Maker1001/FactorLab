# AUDIT-R05B：科研与工程历史资产归属治理

状态：PARTIAL。历史资产已按项目族分批保全并推送，剩余一项继承的未提交源码修改边界尚未闭合，不能宣称历史源码零残留。

TODO：`tools/research/summarize_funding_carry.py` 仍包含历史初始资金 `10000` 的汇总分母，并带有任务开始前的未提交 import 修改。保留该修改不覆盖、不删除、不纳入提交；后续必须在保全当前及原始版本后，完成该历史报告入口的归属处理。此项不应通过把历史常量包装成公共能力来消除。

公共基线：`3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82`。
科研基线：`88cb5c2fb15104aebd9b5d8e568f9b3b9498aa95`。
依赖方向：FactorLab-Research → FactorLab。

本轮覆盖全部 Git 跟踪资产，并对 tests、tools、docs/validation 中测试与可执行验收代码分类。公共金融、安全、恢复、安装及 API 合同保留；项目测试随项目；退役工程控制器进入科研仓库独立工程历史档案。迁移前保全目标，目标提交推送成功后才移除公共来源。原始回执、hash 与历史资格不重写。

## 当前执行状态

- 两仓库 main 基线已获取，独立 R05B 分支/worktree 已创建。
- 项目族及测试生命周期分类进行中，已开始按保全成功的批次删除公共历史资产。测试及可执行验收清单现有 1,440 条逐文件记录，包含全部 1,063 个 `tests/` 跟踪路径；仍有未决生命周期与 fixture 闭包，不能据此宣告语义分类完成。
- `test_perp_risk.py` 已确认需按节点拆分：固定七场景交付归历史实验，其余金融合同保留。只读 Paper 导出解析闭包已原样提取至 `research/perp_risk_inputs.py`，相关测试改用公共入口；合成规则、价格与 Monte Carlo fixture 已提取到 `tests/research/perp_risk_fixtures.py`，两文件回归通过 48 项（5.68s）；固定七场景交付节点及完整原测试已保全到科研提交 `49b8e3ecf0976d1c2743e85fc9cb64063393d38a`；公共测试已移出该历史节点，其余十一项函数的金融断言原样保留。
- 已从基线 Git blob 向科研档案补充保全 17 个历史测试/fixture，公共来源尚未移除，许可与复现闭包检查仍待完成。
- P16 basis 测试已识别六个直接验证公共 replay 钱包准备金与资金费合同的节点，并提取到 `test_replay_wallet_reserves.py`，六项全部通过（4.86s）；原文件保留至历史保全推送。Liquidity-carry 测试已逐断言确认属于具体冻结项目协议，随该项目保全。
- 公共绩效统计已提取至 `metrics/risk.py`，当前 alpha 与多机制执行消费者已改用该入口；原历史实现不改。公共目标选择所需 Pareto `nondominated` 已归入 `research/objectives.py`，不再通过历史 grid study 导入。
- Walk-forward 测试剩余 discovery import 已解除，summary-only 与预算等公共诊断断言原样保留；10 项定向回归通过（26 项未选择）。
- `grid_monte_carlo` 的峰值内存探针与 close-only 小时观察构造已归入既有资源/网格输入模块，当前两个消费者不再导入该历史实验。初次 native 回归因测试环境缺少既定 `ziglang` 依赖而失败（18 failed、21 passed、1 skipped）；安装项目声明的可选依赖后，native、输入、置换与四模型特征选择联合回归通过 76 项（141.57s）。
- 共享账户账务核对已原样提取至 `backtest/accounting.py`，公司行动消费者不再依赖历史共享组合策略；28 项公司行动账务回归通过（4.17s）。
- 市场面板与执行所用 funding event 身份/信号校验已从历史 multi-mechanism campaign 提取到 `cross_sectional_data.py`；同时间 Regular/Special 结算经济合同未确认的既有 TODO 和拒绝边界保留，相关数据、执行及钱包回归通过 23 项（6.10s）。
- 通用 Paper runner 已提取至 `research/paper.py`，网格模拟、压力测试及资金费测试改用公共入口；保持执行、费用、资金费 tie 与回执语义，排除历史固定场景及 inventory-risk 分支。相关回归通过 83 项（28.11s）。
- HAC 均值标准误已归入既有 `metrics/robustness.py`，当前跨策略分配不再导入历史 model study；34 项回归通过（5.67s）。受价格资格门控的 raw feature/label 面板闭包归入既有 `price_inputs.py`，复用正式 factor expression API，保留窗口、缺失路径与横截面计算；35 项价格消费合同回归通过（4.06s）。
- Grid 预算执行闭包已原样归入 `strategies/grid_budget.py`，当前压力适配器不再依赖历史实验路径；执行、恢复与压力工作负载回归通过 56 项（9.38s）。通用 paired-stress 控制器及其精确资源计量闭包已分别归入 `strategy_stress/study.py` 和既有 `research_resources.py`，相关回归通过 18 项（18.97s）。
- 当前横截面 replay 所用 NPZ 面板加载器和 factor study 所用 UTC 半开 walk-forward folds 已分别归入 `cross_sectional_data.py`、`cross_sectional_study.py`，不再通过历史 multi-mechanism campaign 导入；相关回归通过 17 项（10.60s），注册 campaign 消费者尚未闭合。
- 注册 factor 工作负载使用的资格统计、合同冻结和 universe 阶段已归入既有 `factor_workloads.py`，不再导入历史 CLI；34 项注册研究合同回归通过（13.39s）。
- 注册 grid-scan 的配置构建与指标归约闭包已归入 `grid_simulation/scan.py`，注册入口保持不变，历史 parameter study 原件不改；scan、study、batch 与 discovery 联合回归通过 134 项（14.55s）。
- P22-02 measure 测试的单个节点已逐断言确认是历史 sibling-subprocess 控制器集成，随 measure/study 脚本保全；当前 strategy component、包身份、runtime mismatch 与 Runner continuation 测试及参数化 V2 examples 保留公共归属。
- 已对本次检查时的 1,952 个已复制资产（1,652 个独立原始 Git blob）进行目标字节与原始 blob 的直接比较，全部一致。该检查验证原件复制完整性，不代表许可审查或已推送保全完成；其后新增复制仍需纳入最终检查。
- 已生成当前残留 inventory、静态/字面量 consumer closure 及基线/工作区架构比较。其状态均为实施中；文本候选与计算型动态入口尚待语义闭合，不作为零残留证明。
- `docs/validation/p17-05/evidence.json` 含账户信息，科研工作区副本已撤下，禁止再分发；原始证据由基线提交及迁移映射所记 Git blob 保全，原始回执不改写。`p7-r04b-e01/exploratory-history/reconciliation.json` 的账户标识来源尚未确认，也已排除出科研上传副本并保留原始提交/blob；同族 `account-disposition.csv` 与 `exploratory-history/summary.csv` 中的 16 个账户标识均与该记录一致，两份副本也已排除上传并保留原始 Git 身份。P22-06 与 P23-R01 的另外两处命中已由生成代码确认为合成或 modeled-sleeve 标签。P21-03 的 `empirical/alpaca-paper.json` 经生成代码确认复制了已排除 P17-05 的账户观察（权益、现金与购买力），派生副本亦已排除上传，原始 Git 身份保留。P6-B01 的 `bars.parquet`、`funding.parquet`、`mark.parquet` 经 schema 检查确认保留逐条供应商观察，许可未确认，按原始输入规则排除上传；原始 Git 身份保留，缺少授权输入的复现保持 DATA_LIMITED。
- 当前横截面账务审计使用的 signed FIFO 原语已从历史 benchmark 提取至 `trading/fifo.py`，保持费用分配与多空损益计算不变；历史原件仍在保全快照中。
- 当前风险与永续执行消费者所用 `cashflow`、`position_settlements` 及时间解析闭包已提取至 `trading/funding.py`；固定日期、标的过滤及历史报告逻辑未纳入公共原语。
- 已纳入 AUDIT-CLOSE #421（`fddecabd05d4661f1365cfc1c19d9e8a7208d402`），保留其测试配置、CI selector、安全回归及 archive replay 合同。

P20 注册 model benchmark 适配器经闭包检查确认绑定冻结日期、seed 矩阵及历史回执协议，已改判随历史项目迁移；通用 `TrainingRequest`、预处理、checkpoint、预测回执及 `model_lifecycle` 保留。适配器和五个历史测试文件的基线原件已保全到科研工作区，共享注册与混合测试的八个基线原件也已保全。混合 standard-study 测试中当前共享预处理与模型 reload 断言已原样提取到既有 neural model 测试；初次定向执行因缺少可选 torch 依赖而跳过两项；按项目声明范围安装 torch 2.14.1 后，两项均通过（29.69s，8 deselected）。原 standard-study 混合测试随后已保全推送并迁出；适配器及共享注册的剩余消费者继续处理。

P7-R09 四份 baseline hourly/funding-settlements CSV 保留逐小时 close 与逐笔 rate/mark 观察，且被后续 funding-adaptive study 直接作为行情输入；这些并非仅含汇总统计的结果。再分发许可未确认，科研上传副本已排除，原始 Git 身份保留，相关复现需要授权输入。

P19-R01 的 `traded-grid-funding-events.csv` 经协议输入链确认派生自上述 P7-R09 结算数据，仍保留逐笔 time/rate/mark 观察，故同样排除上传并保留原始 Git 身份。

`tests/fixtures/p12_02_stochastic/paths.npz` 的全部冻结 study/scenario 路径已由固定 seed 的合成校准精确重现；7 项回归通过（5.60s，18 条既有 NumPy timezone warnings），该 fixture 不按历史行情输入排除。

混合 `automatic.py` 的基线原件已补充保全到 Binance 历史项目快照，公共通用能力保留，历史模式节点及验证/dispatch 分支已记录拆分边界；公共历史分支现已迁出，通用流程保留。迁移映射中 608 条无保全状态记录经批量核对为 598 条 KEEP 与 10 条公共内部迁移，不是待复制历史资产。

## 未闭合的公共消费者

`automatic.py` 已移除固定 Binance campaign 分支，公共金融模拟器及执行依赖已完成拆分。multi-mechanism、overlay 和 BH 的当前注册工作负载与 caller-input 合同保留，不以历史命名作为迁出依据；BH 改为直接使用已提取的 `trading.fifo`。历史固定项目断言和结果随各项目闭包保全。

## 验证

`test_cross_sectional_audit.py` 与 `test_cross_sectional_execution.py` 在本轮 signed FIFO 提取后通过：20 passed（4.64s）。资金费原语提取后，`test_perp_risk.py`、`test_perp_risk_paper_funding.py` 与 `test_market_economics_math.py` 通过：59 passed（5.87s）。随后只读 Paper 输入闭包提取后，前两文件再次通过：48 passed（2.94s），覆盖导出完整性及资金费时序拒绝边界。

基线默认收集为 14729/14731 项、2 deselected、1 error；缺失原 workflow 的历史控制器已随其原始复现合同迁出，没有伪造控制对象。最终默认收集通过：14370/14375 项，5 deselected，118.69s；torch、mcp 两个可选模块在当前环境跳过。普通 setuptools wheel 已按提交 `2127394895c13480c13982d1e7334287466d4f71` 构建并安装；仓库外真实 Runner→Tracker→Catalog 链通过，保留 RUNNING 起始与 SUCCEEDED 终态两份不可变回执。科研包非 editable 安装后，8 项合成诊断测试通过。限域审查修复了 sdist 未提交输入、staged deletion 身份遗漏与 BH 断裂导入；历史回执身份没有改写。R05 旧记录不充作本轮验证结果。

## 已交付批次：P13-01

科研提交 `5482d7db4bc692ac9e85384487f8ca5b3f329d5b` 已推送，远端分支身份已确认。MIT 源码、两个测量控制器、共享冻结加载器和原始性能报告按原相对布局保全；不包含行情输入。公共侧已移除无当前消费者的完整 study 控制器和报告。共享 benchmark/helper 仍有其他退役控制器消费者，随这些闭包后续迁出，当前不制造断裂导入。定向工具与测试引用检查未发现被移除入口的当前消费者，未重跑无关数值测试。AUDIT-CLOSE #421 已纳入（`fddecabd05d4661f1365cfc1c19d9e8a7208d402`），本批不修改其测试选择或金融安全合同。

## 已交付批次：P14-01

科研提交 `c47f1b2e49e8909b05443dd05edb37c253d9ec34` 已推送并确认远端身份；MIT 源码、性能汇总、非金融 CUDA 可行性实验和依赖脚本已保全，不含历史行情输入。公共侧已移除三个退役 profiling/study/CUDA 控制器及两份测量报告文件。`validate_p14_01.py` 及其 unified benchmark 消费者已在后续 Unified Tier-2 批次联合迁出。公共 P14 与 Unified Tier-2 清理已随提交 `aea51d61` 成功推送。当前 native 实现及数值回归保持不变；定向消费者检查无当前入口依赖，未重跑无关测试或历史性能实验。

## 已交付批次：Unified Tier-2

科研提交 `e623daf0056b71942dc3fe3454ff5c04943b4f2b` 已成功推送，保全 paired throughput、逐日 exact differential 原始控制器及 P12/P13 依赖。公共侧移除两个已闭合的历史入口；定向 tools/tests 检查仅发现二者之间的内部引用。数值实现及当前软件回归不变，未重跑历史测量。P12/P13 共享脚本仍随其他历史消费者后续迁出。

## 已交付批次：退役 engineering workflows

科研提交 `857fcc77b802df1a534e4d461597c793c5324c43` 已推送，保全 48 份经内容审阅的 MIT 源码及源码级复现合同，不含外部输入、账户观察或生成证据。按现有消费者图及保留消费者的传递闭包移除 35 个公共历史入口；13 个入口仍有测试、CI、当前文档或其他历史消费者，继续随其闭包处理。未改变金融实现或重跑无关测试。混合 automatic 原件另已保全并推送至 `3bceb66779ae7ecab87a2cfdca4c6e8895beaebc`；公共历史分支拆分仍待断言及消费者闭合。

P11 paired-runtime 比较闭包另已保全至科研提交 `af639a21d29b44fa534c8c65b844a27935d46ef9`：两个 retired 比较控制器及其五个参数化拒绝/成功断言共同迁出，合成 SQLite journal 与 subprocess fixture 原样保留。首次工程 workflow 清理后默认测试收集为 14760/14762、2 deselected、1 error（47.44s）；唯一错误仍是既有 historical revision_contract 读取缺失的 market-admission.yml，未出现新增收集错误。

MC-04 固定七场景控制器及 demo 闭包已保全到科研提交 `c3f584e80b4c2d15705a0b03aee459372146d6c6`，公共历史源码与 demo 已移除，Monte Carlo 文档改为历史 checkout 入口并保留当前风险/只读 Paper API 指引。公共金融测试不再导入历史实验模块；所有当前算术、资金费、隔离、费用与 MC 输入断言保留。

## 已交付批次：科研 workflow 源码

科研提交 `f74597832404f73843f45dd63c8e661f2060fbdc` 已保全并推送 51 份经内容审阅的 MIT 源码；另 4 份包含账户基线观察或供应商观察字面量的原始源码排除上传，并保留公共原件、原始 Git 身份及工作区外的本地受限归档。按既有消费者图和保留消费者的传递闭包，公共侧移除 28 个闭合历史入口；23 个仍随测试、当前文档、公共源码或被排除源码的消费者闭包继续处理。未改变金融实现，未重跑无关测试。

历史 revision-contract 原测试与 Git 对抗 fixture 已原样保全到科研提交 `7fe9a8101813c5afe6b6bba69264e5f64a70a621` 后迁出；原独立 workflow 缺失仍如实记录为 NOT_RUN_MISSING_ORIGINAL_INDEPENDENT_WORKFLOW，不伪造控制对象、不放宽历史 hash。当前 CI 仅删除该已迁出文件的 UPSTREAM_BOUND 记录，AUDIT-CLOSE 当前金融/安全节点选择不变。

Regime campaign：353 份派生回放、统计及合成诊断结果已保全推送至 `b78563dff4b9184717a3376b0a017cfafbcc7227`；112 份含原始行情价格或嵌套价格锚的未修改资产隔离到本地，公共原件保留，未推断数据再分发许可。

安全节点首次定向验证为 13 passed、1 failed，失败原因是严格源码身份拒绝尚未提交的 7 份公共原语。公共原语及调用方形成一致提交 `b7ca6427` 后，仅复测失败节点并通过（1 passed in 4.35s），身份合同未放宽。

默认收集（base Python）：14457/14465 项、8 deselected、4 errors。修正保留测量工具对已迁出捕获脚本的地址常量依赖，复用现有 Environment.DEMO.host；另三个错误来自 base 环境缺少 baostock，改用已具备该依赖的现有 factorlab-py313 环境进行定向验证和收集。

Regime 派生结果公共闭包：科研提交 `b78563dff4b9184717a3376b0a017cfafbcc7227` 保全后移除 351 份历史结果；A-schedule.csv 随历史 benchmark 消费者闭合后迁出；旧审计引用的 protocol.json 继续处理其消费者。112 份许可待确认原件保持不动。

P20 混合测试已物理拆分：原测试完整保全于科研提交 `552a15e4b2147bff4aa7da7e59fd022f7aa41a2a` 后迁出；共享预处理、状态传递及 reload 断言留在 test_neural_models.py，复用此前两个参数用例通过结果。历史固定矩阵与 P20 dispatcher 断言原样保留。

现有 factorlab-py313 环境默认收集通过：14493/14501 项，8 deselected，287.41s；torch/mcp 可选模块各有模块级 skip。测量工具依赖修复定向验证 5 passed in 1.09s。该收集口径在后续 P20 测试迁出之前。

Binance 金融依赖闭包：预算持久化 broker、执行假设、限价退出规划提取到 research.paper_execution；因果小时输入、合成 funding 和 Grid 配置构造扩展既有 strategies.grid_adaptive。函数体不变，旧研究入口改为使用同一公共实现，18 项定向回归通过。原始文件在仓库外本地保全，未据此授权上传含历史观察的源码。

执行原语提取定向回归：18 passed in 17.16s，覆盖离线生命周期、限价退出及因果 funding。

Factor metrics golden 测试按断言职责确认为当前软件回归，不再列为混合迁移：八个函数针对固定 seed 合成输入验证当前数学、异常、输入隔离及分位成员。冻结参考源码和合成 golden tables 是仍在使用的数学 oracle，不是历史策略结果；原断言及 fixture 保持不动。

Binance 物理拆分已完成：完整金融模拟器及预算/funding/halt/exit 断言留在公共侧，固定 NVDA 选拔、历史 OOS 和导出断言由原测试快照保全。发布 envelope 归入既有 release adapter，测试改用合成 selection fixture；压力情景显式传入，不带入观察 funding 默认值。金融/发布测试 17 passed（8.75s）、通用 automatic 15 passed（180.80s）、历史 multi-mechanism 消费者 4 passed（5.34s）。原 engine/test 保全提交 `bda2eed66a1c170e22d652d7d567ece4d4361b85`。

源码身份混合测试已拆分：138 文件旧 qbot/EOL 回执重建节点及一次性 source_hash_audit 控制器保全推送至 `d5324379f115c59c18e6d1645f5fe722f8ea641e` 后迁出；当前 framed identity、编码、额外文件、提交变更及 Git 路由攻击断言原样保留。原 forensic receipt 缺失记录为 NOT_RUN_MISSING_ORIGINAL_FORENSIC_RECEIPT，不伪造历史证据。CI 仅移除该历史节点选择记录。

TDX 交付混合测试已拆分：原 V1/V2 发布 checkout 节点完整保全于科研提交 `05fa9248d92ea789df95ff5e3c9426a7e4bf11b5`；当前字节封存工具原样归入 tools/security/seal_delivery.py，合成篡改、EOL 与路径拒绝断言留在公共测试。旧 wire schema 和路径准入合同不变，历史 receipt 资格不重写。

Grid replay 两个历史测量控制器保全推送至 `5b6b0e19c757fb1b7b8f969fcbededd7b9820d2e` 后迁出，原 A-schedule.csv 已在 regime 保全提交中保存，随最后执行消费者一并移出。P19-07 命令明确使用原始 checkout 与授权输入，历史性能及金融回执身份不变。

Overlay 混合测试原件保全推送至 `e976ac70c483a22260c2b903e78530e86269a6ca`；两个当前金融断言已移入既有 test_financial_risk_primitives.py，覆盖 fractional tail、成交损益及按小时而非事件数加权的敞口。两项定向测试通过，其余五个 overlay 专属函数仍随 campaign 消费者闭包处理。

Multi-mechanism 四个独立 acquisition/freeze-run/audit/plot 工具源码保全推送至 `257563ed6dfbfd5ab11cc84eef06762f73d26e5b` 后迁出；当前源码、测试、工具及 CI 无调用。仅保全源码，不执行采集、不上传外部行情，原始执行与 supplement 身份保留。注册 batch 阶段及公共金融实现不变。

Feature-cache 历史 benchmark 复用已推送保全提交 `857fcc77b802df1a534e4d461597c793c5324c43` 后迁出，当前缓存 API 和数学测试不变；工作流文档指向原 checkout。两项资源测量工具按完整源码及当前文档合同改判 ACTIVE_OPERATION_TOOL/KEEP：已安装 signal 的 checkpoint/worker 资源，以及 TradFi projection/observation-storage 资源验证均属当前公共能力，不因旧归档标签而删除。

P17 冻结资本矩阵 runner 复用科研保全提交 `f74597832404f73843f45dd63c8e661f2060fbdc` 后迁出。唯一当前测试消费者所需原始报价覆盖检查原样归入 capital_execution.validate_quote_coverage；上市前空值及内部缺失报价拒绝定向回归通过。分数股和现金超配断言未改，precision/parallel 的独立历史闭包继续处理。

P17 parallel/precision 两个历史控制器完成联合迁出；固定 24 账户矩阵节点及完整原测试保全推送至 `692926267cb301223149a22d96f9bc53af34c988`。当前 feature-only 复用、账户隔离及异常恢复断言原样留在公共侧，不重跑未改变的数学测试。

测试归属修正：adjustment foundation 的 15 个函数及 factor candidates 的六个函数均为当前软件合同，独立合成 rational golden 与公共 catalog 定义快照保留，不做历史节点拆分。ordered-allocation 的 actual-input 历史节点含来源未确认的观察价格及持仓/account-like 数值，完整原件已按原 Git blob 本地受限保全，禁止科研上传；当前分配、部分成交和 opening-budget 断言在等价合成拆分完成前保留。

P8 固定报表控制器迁出；原测试保全于 `516ebfb1d8c8cdd45768ac2dcfef30ec77b5be05`。当前身份绑定、单位语义、缺失值、归档隐私与 admission 合同保留；分红 entitlement 对账改用独立合成回执，仍拒绝来源错配、重复/多版本事件与金额漂移。

P8 固定配置保全推送至 `5738777e056c1a9542bf36abbe8ea84fa9c6d1f8` 后迁出；其中仅有符号、日期、schema/member 路径及身份 hash，不含供应商观察数据。历史命令明确使用原 checkout，当前合成测试无需该配置。

ordered-allocation 的实际输入历史节点已替换为独立合成价格/持仓；legacy/original-order × 正反顺序四组合仍覆盖减仓确认、部分成交门禁、instance gross 拒绝与顺序预算分配。完整当前模块定向通过；原件只在本地受限归档和原 Git 对象保全，未上传科研仓库。

P12/P13 calibration/reference 与 P22 covariance 历史验收驱动完成三文件联合迁出。新增驱动源码保全推送至 `180833000ce43173ef43b99f9098175b7e8a00c3`，其余复用既有保全；真实输入不随源码上传。当前 covariance/compute 金融断言及实现不变，历史命令绑定原 implementation checkout。

P22 covariance 完整 15 文件历史工程证据按原始 Git blob 保全推送至 `e1e8fbe1c22972bf650c862f9809532097056efd` 后迁出，包括安装回执、数值/性能/派生影响指标和原审查/失败历史。其 13f0f003 implementation 身份及 Linux cross-build/runtime 区分保持；不冒充本轮验证。通用 REPORT/review/performance basename 命中已批量标为无关输出文件名。

Regime 合成测试脱离历史控制器：因果识别/targets、负结果与平局、单 seed 正式 replay 断言保留，辅助代码仅在测试目录；固定 100/20 次 campaign 断言及完整原测试保全推送至 `2d5cdfc`。不新增生产接口、不重跑历史 campaign。

Runtime migration 与单包更新测量工具归属修正为当前离线运维能力：调用者选择 runtime/source/revision/实例规模，复用真实 V2 package/deployment 路径及 owner-lock 拒绝，无内嵌行情/账户观察数据。保留两工具及其共享 helper，不因历史编号移除当前能力。

只读 demo SQLite snapshot 工具移至 `tools/capture_demo_ro_snapshot.py`，当前 shell quoting 与 tar escape 五种安全断言通过。原始工具已在既有科研提交保全，历史命令仍用原 checkout；未执行远端采集、未迁移任何快照或账户输入。

P13-02/P13-03 两份完整历史工程报告按原 Git blob 保全推送至 `0406fa2f5bb7d2e5b9facf82f920cb6a25efe8ee` 后迁出；原性能限定、输入缺口、失败及旧删除/复现映射保持原样，不冒充本轮验证。无当前可执行消费者，不变更金融实现或测试。

GET-only recovery tooling remains a current bounded Preview capability; offline consumers retain account-freshness, write-refusal, resource-release and credential-redaction contracts.

P19-06 固定结果族 113 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传原始行情锚点。当前 regime 注册能力和合成断言不变。

P18-02 historical runtime measurement and exact-package qualification evidence archived after research push at `a56ca8eebaf36dd672b5a6d6d1a2c02213e59fd1`; original refusals, failed attempts and frozen-source limits retained. Current operational tools and runtime safety tests remain public.

P19-06 固定结果族 10 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传内嵌账户标识和冻结 warmup 价格序列。当前 host/runtime 实现及安全断言不变。

Four current comparison/robustness/workflow regression modules no longer load historical P5/P6/P7 fixed configurations. Shared synthetic fixture retains execution parameters, uses an independent source identity, and keeps all assertions. All 33 tests passed; the subsequent synthetic missing-input risk fixture passed its targeted regression. Historical controller closure remains separate.

Three historical P5/P6/P7 fixed comparison configurations preserved and pushed at `13689e4c69dd44f7c8bd09f155cdde11ef2bc34a` before public removal. Current comparison regressions use independent synthetic fixtures; original study reproduction requires original checkout and authorized inputs.

Current independent-account CLI relocated to `tools/run_strategy_robustness.py`; original historical controller remains privately preserved. Synthetic subprocess test retains exit/status/no-empirical-output contracts. No financial implementation change.

Five historical external-validation campaign controllers preserved at `ac71e934927bec42e5913a8afcc3feae896b03fd` before removal. Current replay/shared-account/Monte Carlo/configuration APIs and workloads remain public. Daily-null DSR approximation moved unchanged to existing metrics; original source is retained for frozen reproduction.

After external-validation historical campaign removal, the retained financial and shared-account regression modules passed all 36 cases in 19.04 seconds.

Historical P10-04 external-validation fixed configuration preserved and pushed at `c39264c910cdfa77969fb4ed817b19b9a65b2040` before public removal. Current configuration API and financial regressions use caller-owned synthetic fixtures; original study reproduction requires original checkout and authorized inputs.

Historical P10-04 report preserved verbatim at `4fcb52912620fedd808baf47e6b843c4cfba9d4d` before public removal, including negative returns, unstable-tail qualifications and no-promotion verdict. Original checkout and authorized external inputs remain required.

Historical P19-06 fixed configuration preserved and pushed at `6a6f46b06dd810e7a73d003a6cb0377f15f72a57` before removal. Current selection, paired inference, protocol rejection and complete workload tests use independent synthetic configuration; all financial assertions retained.

Historical P19-08 fixed configuration preserved and pushed at `eb6baa3d7480417573a4ea3bfaee5b72247da144` before removal. Current protocol rejection test uses minimal synthetic declarations and CLI requires explicit specification; historical source/data identities are not fixture inputs.

Historical P19-09 fixed stress configuration preserved at `d7fdcc4f8192c82733a5618828f40266c2cc255b` before public removal. Its historical controller was already separated; current stress implementations and financial assertions remain unchanged.

Three retired heterogeneous benchmark configurations preserved at `b1c5045a4d2b71217029d5f532883d2ba59cee3f` before public removal. Registered reliability/scale benchmark profiles and current launcher remain public; no executable consumers of these three fixed configurations remain.

Three historical benchmark pilot configuration preserved at `3b9f3f8a4ca9cdeb60e061001daac458dfed059c` before public removal. Regression fixture is independent; current documentation uses registered reliability profile. Original pilot parameters remain in frozen archive.

Three original registered benchmark profiles preserved at `86ea42b4b01bd71404c5bb2f792aeb54a9dc21d0` before public removal. Current profiles reside in package resources and remain public; historical originals retained privately. Existing installed resource loader replaces source-tree configuration reads; no workload algorithm change.

Historical Binance P7-R01 evidence publisher preserved at `9b4e0b59db293cdc73c358be5226989a15767a32` before removal. Negative-result conditions retained. Current temporal, accounting and SQLite resource-release regressions are untouched; mixed study primitives remain a separate closure.

Historical Binance P7-R01 study controller preserved at `2f7ccae` before removal. Negative-result conditions retained. Current temporal, prediction-quality, initial-equity drawdown, strategy watermark, Decimal partial-fill and SQLite resource-release assertions now bind existing trading.strategy_replay primitives; 15 targeted cases passed. Fixed training registry and research orchestration are removed.

Historical P11-05 remediation entrypoints preserved at `0c496e87976cd2765096c81a0fecbd4e55e63f6a` before removal. Negative-result conditions retained. Current target diagnostics, candidate ranking, immutable binding, journal recovery and account-audit contracts remain public while their mixed-source closure proceeds.

Historical P11-05 remediation controller preserved at `68a50587f61c59321e6cb856d3705a7861ea9063` before removal. Original campaign and supplemental-freeze test preserved before splitting. Current target/ranking/input-integrity/journal and account-audit primitives moved unchanged into existing modules; 31 impacted cases passed. Fixed historical roots and 7840/5712 campaign orchestration removed.

Historical P11-05 neutrality registry preserved at `4e78225bd27c38bd575ba63a958e97d25aa500a5` before removal. Fixed 152-hypothesis registry and complete original test module preserved before splitting. Current paired inference, performance and realized exposure calculations moved unchanged to existing metrics and portfolio modules; 18 impacted cases passed.

Historical P16 basis-carry exporter preserved at `2d1daac3422c745ec88d833622c981dc90543d8e` before removal. Frozen campaign bindings preserved. Current registered account engine and dual-wallet financial/safety regressions remain public; mixed strategy tests are a separate closure.

Historical P16 basis strategy preserved at `86b7688e4179cddc17229c8691390c78548f8133` before removal. Original strategy and complete test module preserved before splitting. Current caller-owned paired replay uses existing wallet lifecycle unchanged; ten financial and reserve cases passed. Three strategy-selection cases remain in private original test source.

Historical P16 combined carry reporter preserved at `b94d8b4082fefbd9096d21b9aa1fee09d5d1bc35` before removal. Frozen campaign bindings preserved. Current registered account engine and dual-wallet financial/safety regressions remain public; mixed strategy tests are a separate closure.

PM03 固定预测样本族 1 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传原始行情锚点。当前 prediction 软件能力和合成断言不变。

Evidence-valued position and ledger reconciliation now live in existing shared-portfolio machinery with all 16 regression assertions retained and passed. The historical security/date execution adapter and sidecar policy remain pending joint closure; this extraction does not mark those source paths removed.

Historical P16 liquidity-carry campaign preserved at `718dc2a22ecf1a5f7af3f4036efdb4684aeda92b` before removal. All eight original campaign tests, named hypothesis, fixed family and missing-account qualifications retained privately. Public factor kernels, statistical inference, registered account execution and shared-account safety regressions remain unchanged.

P4 source-evidence bundle preserved through restricted local original/current archives and original Git objects; only metadata uploaded. Fixed controller and complete original seven-case test are privately preserved. Five current binary64/invalid-input assertions pass against independent caller-owned synthetic scope in bounded_evidence. Vendor unit claims retain immutable original evidence citations, without a public runtime file dependency.

Historical P16 protocol configurations preserved at `78d94b65b305b65daea84e02fc63158bfe9d6a79` before removal. Pre-outcome declarations, no-promotion and complete-family qualifications preserved. Current wallet execution and financial regression remain independent of these historical configurations.

Legacy model benchmark orchestration, two CLIs and complete historical tests privately preserved before removal. Registered model execution remains public. Session maturity, receipt unknown-clock/provenance/overwrite and immutable failed-attempt history boundaries now run through existing public APIs; 19 cases passed initially and the two corrected serialization cases passed on targeted rerun.

P17/P21 历史账户证据及其唯一控制器 3 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前 TCA、只读账户解析、金融核算和执行能力保持不变。

P6 历史行情快照、固定配置及示例 23 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传行情观测。当前 bridge 20 项断言与 Windows 深路径回归使用独立合成快照；完整原测试保全。

Standard registered worker now accepts caller-owned study identity/seeds without historical admission defaults. Frozen original worker/audit and original complete test module privately preserved first. Differential and sequence calendar-mask assertions retained against existing public APIs; historical standard controller family remains pending, not marked removed.

Fixed standard 84-job orchestration, primary-seed fusion and P20 launcher privately preserved and removed. Registered worker and public ensemble machinery remain public; preparation/audit and natural observation closure remain pending.

Historical P21-04 drift evidence reconstruction and controlled dispatch launcher preserved privately before retirement. Registered model_drift capability and its current tests remain public.

Standard preparation/audit/oracle and natural-observation historical controllers privately preserved and removed jointly. Current source-binding, label maturity and post-close feature contracts live in existing forward machinery with caller-owned source identity/factors/history requirements; all 11 impacted cases passed. Original complete tests preserved.

P9/P10 historical evidence controllers and mixed valuation/recovery adapters retired jointly after restricted local preservation. Current evidence scopes and native price contracts are caller-owned; safety predicates remain in existing sidecar, bounded evidence, scenario, shared portfolio and price-consumption modules. Original observation-like fixtures remain local only; current fixtures use independent synthetic identities, dates, documents, prices and volumes. 188 affected cases passed initially; five corrected Decimal expectations passed on exact rerun; joint P10/G04 25 cases passed. OOS model-study closure remains separate.

已退役 P9/P20 控制器的固定协议 5 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传来源绑定协议内容。当前注册 worker 及安全测试采用调用方明确声明和独立合成输入，不依赖这些固定协议。

Historical standard prediction summary and two completed one-shot execution/TCA engineering probes preserved before retirement. Current registered diagnostics, TCA and financial execution assertions remain public.

EXH 历史工程验收及账户行情能力观测 4 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Real-model/OOS fixed campaign controllers preserved locally and retired. Current raw-input, maturity, reconstruction, execution and compute contracts use existing public modules with explicit caller-owned panel and label choices. Complete original tests preserved.

Historical independent-grid, passive-control and temporal/MC campaign controllers preserved locally and retired. Current financial, funding, completed-bar and normalization contracts use existing machinery with explicit synthetic inputs. Complete original tests retained; eight generic bounded-reference cases retained in grid-paper tests.

历史运行时与性能工程验收及生产观测 33 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Historical two-cycle checkpoint reuse/interruption engineering probe privately preserved before retirement. Current maintenance providers, handlers and model financial/recovery contracts remain public.

Historical Qlib reference generator and comparator privately preserved before retirement. Current feature algorithms and numerical/missingness contracts remain public.

Historical two-cycle Ridge reuse and simulated-availability preparation controller/tests privately preserved and retired jointly. Current prospective maintenance and natural label/model safety contracts remain public.

Historical fee and corporate-action evidence controllers preserved locally and retired jointly. Current fee schedule, cash-ledger and corporate-action record-close discovery assertions use existing public machinery; caller-owned schedules and source inputs replace frozen campaign bindings. Complete original tests retained.

历史运行时与性能工程验收及生产观测 65 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

R10/R11 fixed acquisition and campaign runner slices locally preserved and removed. Current funding, paired windows, causal execution and exact local-cache timeline rejection remain public; fixed config-count assertion preserved with complete original mixed test.

Fixed standard real-data study, training-integration and proxy controllers preserved locally and retired. Current RAW feature input-subset, partition temporal isolation and uninterrupted qualification assertions remain public; three current cases passed. Complete original tests retained.

历史运行时与性能工程验收及生产观测 31 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Fixed R09 campaign runner/report/artifact slices and redundant synthetic adapter retired after local preservation. Current stochastic baselines call the existing generator directly, preserving seven path/seed/calibration/error/zero-count assertions; current evaluation workers unchanged.

Fixed prediction-market controllers and original rule-observation fixture retained locally and retired from public source. Current caller-configured logic/economic/replay APIs remain public; direct synthetic proof and settlement tests retain uncertainty boundaries.

Fixed MC eleven-window declarations and exclusive calendar assertion retired after local preservation. Current execution screening, terminal-touch and native wallet safety retained with caller-owned economics; four affected cases passed.

PM 历史固定工程验收控制器 6 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Current ownership review corrected stale extraction decisions for caller-owned cross-sectional portfolios/workflow, registered multi-mechanism history with OOS safety, and controlled synthetic model-drift diagnostics. These are current public capabilities, not historical campaign residue; no financial behavior changed.

Registered alpha execution now uses existing alpha_discovery with caller source names and study identity. Strict hashes, locks, reveal order, no test reselection and account qualification retained; original historical controller locally preserved.

Exclusive R08 snapshot/report campaign assertions archived with full original. Current native reservation lifecycle and invalid-input assertions retain explicit synthetic economics. Current Paper accounting contracts unchanged.

R08 历史报告启动器 1 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Current bounded discovery and private-input admission use caller-owned dates, seed, immutable manifest/receipt/label pins and sample count. Actual-value binding, ordering, budgets and receipt integrity retained. Exclusive historical delivery and committed-fixture assertions archived intact. Cross-sectional CLI uses installed sibling source files with identical hash inputs.

Current isolated subprocess measurement uses existing strategy_component_study and resource supervision. Fixed P22 candidate and joint preparation controllers locally preserved and retired; installed RSS and rejection assertions remain current. Installed subprocess validation remains pending the committed wheel.

Current bounded archive reading and six-input assembly use caller-owned benchmark and membership identity. Existing preflight owns exact source/security/window routes, pins and receipt-only diagnostics. Fixed D06/D07/P4 controllers retired with complete originals.

Current registered regime and budget consumers use equivalent existing owners. Duplicate budget module and fixed funding base/stress run retired; complete originals locally preserved.

标准特征、训练及前瞻历史工程结果 82 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Current shared accounting, valuation, execution, risk and entitlement contracts retained with caller-owned identities. Historical run/export/plot/tracker controllers and exclusive tests preserved locally and retired jointly.

Fixed MC capacity runner, finite parameter enumeration, cell campaign orchestration and parameter CLI retired jointly. Generic registered scan, input helpers, financial reductions and passive controls retained; complete originals locally preserved.

Intermediate committed research wheel validated outside checkout in an isolated environment without PYTHONPATH: all five console entrypoints, three maintenance providers and packaged Colab/build resources loaded. Actual isolated study subprocess/RSS/rejection test passed. Final ordinary-wheel validation follows remaining source closures.

模型及实证输入历史结果 27 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Current benchmark launcher uses existing generic owner. Duplicate legacy benchmark and fixed campaign report retired; registered profiles, controller, workers and resource capabilities retained.

参数、压力及机制历史结果 74 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Current cross-strategy record binding retains all metrics, protocol, capital, window and sample assertions using independently constructed synthetic inputs. Fixed installed acceptance and joint historical receipt controllers and complete result dossiers locally preserved and retired together.

Alpha 及组合历史结果 6 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

分配历史工程结果 4 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Registered regime optimization, causal frozen-funding stress and current Colab launchers remain public infrastructure. Fixed benchmark report and duplicate owner were retired separately; saved historical extraction labels corrected to current executable ownership.

Native workbook, Parquet, resume, duplicate, settlement and exact numeric contracts retain public domain owners with caller-owned scopes. Historical data controllers and P4 fixtures are retired together. Inventory licensing uses declared facts only; absent authorization remains unknown.

Current operational acceptance and funding observation retain their safety contracts using independently constructed conflict and study fixtures. Package symbol and study identities belong to callers; generic alpha launchers use the existing alpha_discovery owner. Historical original mixed sources remain locally preserved.

Bounded market acquisition remains in the current feed owner with quote-volume and request-boundary assertions. Fixed P16 measurement and P8 report/reconciliation campaigns retire with complete originals. Independent conflict fixtures and declared inventory licensing close P16 and P21 dossier consumers; funding observation no longer reads the historical P15 configuration.

Fixed funding analysis and publication controllers are preserved and retired. Generic replay requires caller candidate identity and uses the same declared initial capital as replay economics for independent audit. Retained freeze source bindings reference no retired controller.

原生扫描和来源准入历史诊断结果 24 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Distribution scanning no longer permits the retired P4 historical input exception or reads its evidence dossier. Archive path, link, credential, native source and exact retained synthetic Parquet checks remain unchanged. All data directories outside installed factorlab data code are rejected; historical P4 records are preserved locally.

Caller-owned FIFO attribution, causal quote scheduling and registered model admission remain current public infrastructure. Saved campaign classifications corrected to actual executable ownership without financial behavior changes.

Historical fixed-income preparation and completed P22 dossiers retire with original and current versions preserved. Current workflow uses independently constructed synthetic calendar, curves, bonds and source-neutral incomplete candidates, retaining every financial, input-admission, no-valuation and Tracker assertion without supplier authorization claims.

Fixed empirical study, lifecycle reproduction, funding benchmark campaign and weekend driver slices retire with complete original modules preserved. Generic financial calculations, account lifecycle and current synthetic safety assertions remain in their existing owners.

网格账户与生命周期历史工程结果 12 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Window freezing requires independent caller snapshot identity, explicit boundaries and provenance; actual bytes remain independently verified by existing loader. Fixed certified-snapshot campaign defaults retire with complete originals. Replay and financial audit contracts remain unchanged.

Monte Carlo reliability requires caller grid configuration and instrument rules, including explicit CLI inputs. Repository historical NVDA configuration fallback retires with original sources preserved. Registered workers, group completeness, budget admission and statistical behavior remain unchanged.

Scoped grid consumer review retains current execution, financial policy, forward admission, inference and synthetic replay contracts. Fixed campaign controller slices retired separately; immutable admission knowledge is not removed as a historical default.

Current source, TDX and HFQ evidence contracts retain independent synthetic safety assertions in existing data and diagnostics owners. Caller scopes replace historical windows, security and request defaults. Fixed examples and the complete P21 executable/result dossier retire together; active publication admission scanner remains current infrastructure.

F03 reporting requires an explicit caller baseline run instead of a historical repository result directory. Existing full price digest, baseline CSV, latent event comparisons and source/calibration identity checks remain unchanged.

已闭合网格记账和执行历史工程结果 60 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

F06 and convergence current tests use independent synthetic grid and study declarations instead of historical repository configuration. Versioned RNG seed and slot semantics, conditioned-tail inventory and participation assertions remain intact.

Configured repair, raw smoke, TDX staging, supervised source diagnostics and generic paper/synthetic examples remain current capabilities after historical defaults are removed. Active committed-byte publication admission scanner retains its exact security policy.

Current ranking, rank distance, weight distance and feedback comparison extend existing signal propagation. Four synthetic tests retain tie, support union, allocator and execution mismatch assertions. Fixed allocation and CSMAR query controllers and closed tri-source dossiers retire with complete originals.

Forward evidence tests construct independent synthetic observations and freshly frozen protocols through existing APIs. Causal, receipt, timeline, summary-integrity, duplicate-source, quote-gap and nonactivation assertions remain. Historical record equality and complete original forward dossiers retire without altering production immutable safety contracts.

已闭合来源准入及执行历史工程结果 53 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Fixed PM01 representative event acquisition, thematic alignment and initial endpoint supplement controllers have no executable public source, test, tool or CI consumer. Historical module digest provenance remains an unchanged historical fact. Current providers, schema, client, store and collector capabilities remain intact; full original controllers are locally preserved.

Current package and factor tests use independent synthetic market and catalog declarations. Ownership, causal orders, sizing, exact package promotion, full candidate registration and train-only deterministic selection remain; exclusive V69 historical discovery controller and test retire together.

Exact source-candidate and heldout-window rejection extends existing parameter stability, retaining synthetic safety assertions. Complete historical robustness controller and its exclusive CLI case retire. Unconsumed experiments strategy_stress duplicate retires; registered stress workloads use the retained research strategy stress owner.

Fixed P14-04 account publication controller with campaign-specific inference family, artifact layout and manifest identity has no executable public consumers. Current alpha discovery preparation and execution remain in their existing public owners. Complete historical report source is preserved locally with research metadata.

已闭合数据及执行历史工程结果 19 项按受限本地归档和原 Git 对象保全后迁出；原版及当前文档版本均保留。科研仓库仅接收保全元数据，不上传账户观测或账户派生金额。当前扩展时段运行时和金融安全测试保持不变。

Account-health schema tests use an independently declared synthetic account instead of historical official observations. Reserved exit budget, last-post rejection, NAV loss, available margin and invalid-funds assertions remain unchanged. Operational validation capability remains public.

Current Monte Carlo workers retain execution, replay, RNG and statistical formulas. Caller-declared capital, market, instrument and costs drive actual Paper accounts and matching risk denominators. Launchers require caller definitions; Paper imports use the existing research.paper owner.

Existing research.paper receives the missing current inventory-risk and passive-control contracts, preserving exact execution behavior. Current synthetic demo, FIFO and stress consumers retain deterministic bars and four-arm comparisons. Duplicate grid_paper retires after MC import closure. Only the exclusive retired campaign-summary test is removed; financial inventory assertions remain.

Historical stationary-bootstrap controller binds the v179/v182 account package and QQQ/AAPL/JPM input layout. Its sole external capability consumer now reuses existing research_resources peak RSS measurement. Unconsumed parameter surface renderer contains exclusive campaign selection-lock and pseudo-OOS reporting conventions; generic parameter surface contracts remain public.

Calendar completeness, obligation valuation and terminated-benchmark inference refusal extend existing supplement_metrics and champion owners. Independent synthetic overlay declarations retain causal risk, calibration, exclusive freeze and runner assertions. Historical comparison controller and three concrete campaign definitions retire; registered caller-driven overlay and BH workloads remain intact.

Current exploratory acquisition APIs and CLI require caller-declared history and research dates instead of historical campaign defaults. Synthetic callers declare their own chronology; source admission, acquisition arithmetic, evidence and refusal contracts remain unchanged.

Original MC05 report and run evidence, exact original-byte manifest verifier and its exclusive test suite retire together. The mixed F01 suite loses only its original historical evidence identity assertion; current simulation, nested RNG streams, financial replay and calibration rejection tests remain unchanged. Historical grid configuration remains until separate current fixture consumers close.

Current configuration, notice provenance, market admission, forward and diagnostic tests declare independent synthetic configurations rather than loading a concrete historical research campaign. Existing safety and financial assertions remain. No historical configuration is retired until its remaining consumers close.

Current lifecycle engine retains financial, FIFO, funding and cancel/fill contracts. Unified execution forwards caller instrument and opening wallet including CASH accounting. Unconsumed historical S02 handoff publisher and official Gen1/Gen2 reconstruction retire with only their exclusive assertions; unused imports are removed.

Unconsumed P16 report controllers bind historical candidate/control capture layouts, fixed10000 capital and BTC benchmark assumptions. Complete source is preserved locally; current basis/liquidity replay, generic metrics and account audit contracts remain in their existing public owners.

Current registered model workers, Monte Carlo execution/statistics/resource contracts and synthetic risk comparison remain public after concrete campaign boundaries close. Independently declared source identities and pre-execution admission remain safety contracts.

Historical P8 strategy comparison, unified lifecycle campaign and frozen Binance source declarations have no remaining executable consumers after lifecycle handoff extraction. Their internal configuration edges close together. Current Binance release strategies, market restrictions, lifecycle algorithms and independently declared safety tests remain public.

Remaining Monte Carlo test consumers declare independent synthetic inputs while preserving RNG domains, allocation strides, financial equivalence and registered execution assertions. F06 consumes a complete caller definition without hidden historical configuration composition. Historical F06, optimization and original tail definitions retire together; current execution and statistical algorithms remain public.

Acquisition and five-year preparation require caller-owned symbols. Statistical audit requires independently declared manifest/source identities, baseline, symbols, windows and observation counts through loading, execution and publication; historical narrative and exclusive delivered-campaign assertions retire. Existing statistical algorithms, privacy schemas, source-byte checks and refusal contracts remain public.

Shared portfolio keeps current calendar, NAV alignment, isolated-account aggregation and shared cash/inventory algorithms. Exclusive fixed historical campaign orchestration retires; causal calibration classification remains independently tested. Proxy paths and account capital are explicit caller inputs without historical report fallback.

Closed historical lifecycle, cross-sectional, model benchmark and economics campaign configurations retire. Current model worker tests independently declare synthetic features, model parameters, seed set and existing pre-execution implementation admission, retaining checkpoint, prediction availability, identity rejection and nonuniform-weight safety assertions.

Explicit-input native pairs preparation, replay invariance verification and paired basis input binding remain public CLI capabilities. Historical example invocations do not define implementation ownership. Delivered inventory now resolves retained split owners and excludes preserved removals from current-category counts.

Unconsumed fixed Monte Carlo campaign renderer embeds historical capital, costs and capacity narrative. Complete source is preserved before retirement; current execution, independent accounting audit and statistical owners remain unchanged.

Current constrained runtime acceptance, recovery soak, read-only replacement preflight and DEMO_ONLY order acceptance remain public operational safety capabilities. Their native protocol labels and order identifiers are not historical research bindings.

Caller-driven runtime admission, installed signal recovery, synthetic TradFi projection and bounded GET-only Preview resource diagnostics remain current public operational tools. Synthetic workload constants are not historical campaign assets.

Current tested deployment preparation, activation, bounded capability probes and read-only account evidence exports remain operational infrastructure. Existing deployed identities, budget recipes and parameter provenance are current safety knowledge rather than historical-only campaign assets.

Closed historical pipeline, pairs, multisecurity, real-model and account campaign configurations retire after actual executable consumers close. Pipeline and pairs tests independently declare synthetic inputs while preserving numerical, replay and safety assertions. Shared portfolio fixed controller has already retired; generic account algorithms remain public.

Current independent-candidate source qualification, comparison, transactional backup recovery and bounded caller-defined spot acquisition remain public capabilities with direct safety consumers. Factual security identities and survey schema labels remain intact.

Complete historical alpha-discovery and funding-carry result families retire after their fixed report controllers and executable consumers close. All positive, negative, failed and accounting outputs are preserved together in exclusive local archive plus original Git; no restricted payload is redistributed. Current financial algorithms and independently declared tests remain unchanged.

Historical top-level configurations and remaining Monte Carlo dossiers retire after actual consumer closure. Parameter-space tests declare independent synthetic economics; F04A CLI requires a complete caller definition while retaining exact baseline financial comparisons and caller-owned frozen account inputs. Current selection retains exact measured timing values, hardware, reliability, workload matching and measurement scope in its existing owner, with source provenance rebound to that extracted evidence.

Historical research originals and prediction history-anchor input retire with the exclusive retained-evidence regression for the historical 54-account, 18-hypothesis family. Current documentation links resolve to exact original Git blobs without repinning experiments or changing historical facts. Current algorithms and financial safety remain public; historical reproduction requires original source and identity-bound authorized inputs.

Unconsumed historical funding-overlay report shell fixes NVDAUSDT, acquisition timestamps and 100-percent coverage independently of caller payloads. Complete original report source is preserved; current funding algorithms, acquisition and caller-owned reporting contracts remain public.

Seven current synthetic prediction/build-plan configurations, one immutable funding-carry runtime-admission configuration and ten native Binance strategy or registered research workload sources remain public capabilities. Private-signal templates require caller-owned source/release bindings; supported-market restrictions, financial admission boundaries and causal/accounting safety contracts remain intact.

Historical fixed P3 data diagnostics, window plans and financial gap tables, dated dual-MA status and validation reports, and original v69 migration comparison artifacts retire after bounded current-reader closure. Current document links bind exact original Git blobs without rewriting historical facts or repinning experiment identities. Current installation, deployment, CI, legal, security trust and source evidence, migration/PIT inputs and public execution safety capabilities remain retained.

Offline fixed-scale reconciliation timing and GET-count measurement controller retires. Current reconciliation tests retain independently declared canceled-order history, late-fill fee accounting, unchanged durable state without new fills, repeated gateway recovery idempotence and GET-only exchange access. Financial gateway implementation remains unchanged.

Completed on-host S04 engineering controller retires after unchanged acceptance planning, timeout downgrade and exact fill/fee evidence helpers move to existing demo_acceptance owner. Current Decimal budget, atomic exit reservation, recovery, health, order and trade assertions remain; only exclusive controller source-text assertion retires with the preserved original.
