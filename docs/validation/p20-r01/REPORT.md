# P20-R01：同口径模型与净金融价值比较

研究状态：`ENGINEERING_COMPLETE` / `PREDICTION_RESEARCH_COMPLETE` / `FINANCIAL_DATA_LIMITED`。`PROSPECTIVE_OBSERVATION_DAYS_ADDED = 0`。历史资格统一为 `HISTORICAL_REUSE_PSEUDO_OOS`。P20工程集成与研究归档在此收尾，金融数据缺口不延长本专项。

## P20最终集成与归档

最终同步 `origin/main` 的 `981c5bf5`（P20-05，#371），同时保留其前置公共能力。实际冲突位于 `research_tasks.py` 的入口/参数/输入验证注册及 `research_batch.py` 的执行分派；合并后 `model_benchmark` 和 `model_lifecycle` 均保留，`research_workloads.py` 同时提供两者准入。`TrainingRequest.preprocessor` 继续按声明状态转交支持它的模型，保留内部预处理路径；没有覆盖main训练/生命周期实现。

2026-12-05联合回归共200项通过：训练请求、冻结处理器及内部处理互斥、Ridge/LGB/XGB/MLP/GRU、保存重载、公共任务执行、回执/融合与滚动成熟边界，以及离线成交、现金、行动和结算共181项；P20-05模型维护、选择及不可变交付另19项。前组出现2条sklearn特征名警告，无失败。对应入口为 `tests/test_p20_standard_study.py`、`tests/test_model_lifecycle_tasks.py`、`tests/research/test_{training_request,training_prediction_integration,training_pickle_migration,neural_models,tree_training_contract,model_external_contract,prediction_receipts,rolling_predictions,walk_forward_receipts,model_benchmark_workload}.py`、`tests/cross_market/test_{execution_policy,p2_cash_account,contracts}.py` 和 `tests/research/test_maintenance_{models,models_delivery,model_delivery,model_selection}.py`，运行环境为 `D:/Environments/factorlab-py314/Scripts/python.exe -m pytest -q`。

P20-01提供标准特征、预处理与历史采样；P20-02提供公共训练和神经模型；P20-03提供回执、固定融合及因果滚动合同；P20-04提供结构化风险和优化器；P20-05提供生命周期维护与不可变交付。R01保留独立环境比较、冻结研究入口、旧工件适配和最小离线执行策略，不再维护替代融合或第二训练API。原30任务/15配对、90回执、标准语义差分、新84模型/27融合及其他专项既有实验均未重跑；本轮只运行小样本合同回归并读取已保存的逐日证据。

金融准入缺口保留为下文FIXME，不将工程完工解释为金融胜出。前瞻观察须具备可追溯身份、合格名义价/行动、决策前容量及费用、模型实际发布时钟，并在冻结经济学协议后产生独立后续观察；本轮不新增专项、部署或CI门禁。

## 本地派生产物保留策略

新标准研究保留检查点、Test预测/公共回执、预处理状态、来源及窗口manifest、Tracker与Git内摘要；这些可用于后续金融回放而无需重训。标准语义审计的NPZ/provider、可重建特征panel，以及新模型训练/验证预测和全角色合并副本已清理。融合保留Test预测、定义/回执和摘要，逐成员贡献及重复覆盖表不保留。原始来源、第一阶段历史工件、失败及既有90回执不受此次清理影响。

特征面板按 `tools/validation/p20_r01_standard_study.py prepare` 在新目录重建，标准数值对照按前述三阶段审计入口重建；不因缺少已清理的训练/验证预测而重跑已完成模型。原suite缓存入口依赖完整派生产物，清理后不可直接作为续跑命令；后续金融研究读取保留的Test预测和回执。特征定义、冻结参数、复现入口及结论均随代码保留。

## 研究问题与冻结边界

在共同数据、特征、标签、预处理、训练窗口、参数、样本权重和随机性条件下，区分 FactorLab / Qlib 模型实现差异；再检验同一 FactorLab 完整账户中预测改善是否转化为净金融价值。

第一阶段候选仅 FactorScore、Ridge、LightGBM。主检验为各模型相对 FactorScore 的成本后配对日收益差；最小经济效果待真实账户成本盘点后冻结。数据路线为固定美股共同快照，补充真实价格及企业行动，不覆盖旧研究。候选、特征方向、窗口、种子、成本和检验族冻结之前不执行 Test。后续正式因子与通用预测回执分别消费 P20-01 / P20-03 合同，不复制 Alpha158/360 或融合实现。

## 数据资格盘点

| 来源 | 实际范围与用途 | 账户资格 |
| --- | --- | --- |
| Qlib `yahoo-2018-2025-r08` | 固定23股及 SPY；2018-01-02—2025-12-31，每证券2011行，共48264行；原始响应可供两环境共同读取 | 非历史 PIT；缺少拆股/分红事件账本，不直接准入完整账户 |
| Qlib `yahoo-2018-2022-qa` | 既有验收快照 | 不与另一复权快照拼接 |
| FL `four-model-walkforward-20261026-v1` | 已用中国股票原始价格探索，既有模型输入/预测/协议回执 | 不作为未观察 Test；与美股无天然共同证券交集 |
| FL `cnrds-csmar-incremental-20261026-v1` | 既有来源与调整绑定材料 | 不把文件存在视为美股企业行动资格 |

R08 数据下载于 2026-12-03；使用 `adjclose/close` 调整 OHLC，volume 未同步调整，所谓 VWAP 为典型价格代理。本轮不使用该 VWAP。Yahoo quote 的拆股调整口径、真实历史名义价格及成交量单位还需与补充事件核对，不能把 quote 字段名直接当作未复权价格证明。缺少支付日、退市/身份变更或成交限制的数据必须明确记为不可用，不能以当前资料填补历史资格。

## 金融轨道来源调查与准入

账户规则已确定为每日 Top5 等权、下一交易日开盘执行，复用 `cross_market.ExecutionEngine` / `USEquityAdapter` 的现金、结算、持仓成本及行动会计。可选离线策略已接入成交量容量及实际滑点成交价，默认路径不变。真实输入准入后才能冻结成本敏感性和最小经济效果。

公开来源调查记录：

- [Alpha Vantage DIVIDENDS IBM demo](https://www.alphavantage.co/query?function=DIVIDENDS&symbol=IBM&apikey=demo) 提供除息、公告、登记及支付日字段，但部分历史值为字符串 `None`；demo 成功不证明23股完整覆盖或无需注册密钥。
- [Alpha Vantage SPLITS IBM demo](https://www.alphavantage.co/query?function=SPLITS&symbol=IBM&apikey=demo) 将2021-11-04的1.0460列作拆股因子。IBM/Kyndryl 分配事件必须分类审计，不能把供应商调整因子机械当作股数拆分。
- [Apple 2020-07-30 公告](https://www.apple.com/newsroom/2020/07/apple-reports-third-quarter-results/) 给出当时每股0.82美元股息、2020-08-13支付及4:1拆股安排；该公告本身不提供除息日，也不能把公告日直接当成开盘前已知。
- [Nasdaq AAPL dividends API](https://api.nasdaq.com/api/quote/AAPL/dividends?assetclass=stocks) 在当前调查中返回403，不能作为已成功取得的完整来源。

FIXME：金融 Test 尚未准入；补齐23股及基准的名义价格/成交量口径、分红支付/公告时间、拆股及分拆/分配事件覆盖（包括影响2026取数锚点的窗口后调整），并冻结历史费用、容量与滑点。不得用除息日充当支付日，不能假设所有供应商 split 都是股数拆分。需要可访问的完整供应商接口或逐发行人事件审计；目前未宣称已取得完整账本。

## 第二阶段：标准合同与金融执行资格

研究分支已通过合并提交 `284073ff307addc555e9453c2dc4610bf2bc9346` 同步包含 P20-01、P20-04 的 `origin/main`；沿用 Draft PR #367。第一阶段四因子协议、30项完成任务、15组实现配对、首次失败及 ExperimentTracker 记录保持原身份。报告交付修复直接纳入既有紧凑 JSON / 逐日指标 CSV，不重新训练，不取消大型研究产物忽略规则。

正式训练合同由 P20-02 维护，通用预测回执及融合由 P20-03 维护；本研究仅保留共同输入和历史工件适配。P20-03 公共回执实现已通过 PR #368 合并，早期适配使用提交 `931e22c1`，提供 `PredictionProvenance`、`PredictionReceipt`、`receipt_from_scores` 和 `upgrade_exchange`；R01 后续只消费其合同，不复制实现。旧回执的历史预测日期与实际训练完成/预测可用时间不得合并或倒填；升级回执另存，不能修改原工件身份。`max_label_exit`（训练拟合成熟边界）与 `selection_used` / `selection_label_exit`（验证选模或早停）必须分开记录；验证成熟时间未知时，不准入因果滚动选择。实时 `completed_at` / `available_at` 与历史信号日期独立保留。当前原30项结果继续保持不可变。

P20-02 正式训练合同已合并至 main，提交 `b249a76a6c76668d95dba2e97aff39834b1dc144`（#369）。其既有 CPU MLP/GRU 工件位于 `E:/FactorLabData/candidates/p20-02-neural-cpu-20261204-v1`，运行环境为 `D:/Environments/factorlab-py314/Scripts/python.exe`；工件族使用六个 Alpha158 特征加 `RAW_RET5`，不是本研究美股23股的共同输入。后续仅将其作为独立工件合同接入，不能计入原等输入实现配对。既有检查点早于 provenance 补充，缺失的身份/时间不得倒填，不重跑训练。

标准因子先作独立语义审计，不修改四因子冻结族。P20-01 的 Alpha158 / Alpha360 公式目录是唯一实现来源；缺少真实 VWAP 时删除所有依赖该字段的特征，不提供典型价替代。现有调整 OHLC 与未同步调整 volume 的语义问题须单独保留，不能因公式可计算而宣称数据经济口径完整。新合同的 `TrainFittedPreprocessor` 使用训练均值填补和总体标准差，与旧族的训练中位数填补不同；后续候选需独立声明，不能追溯替换旧矩阵。

执行代码盘点表明，最小复用基础仍为 `cross_market.ExecutionEngine`：其结算、现金、持仓成本和行动会计可保留。`multi_mechanism_execution.replay` 已有真实不利成交价、前一根成交量容量及未成交量记录，但账户基础为 Binance 永续，不能替代美股现金账户。`external_validation.replay` 的滑点与容量确实参与成交，不过仍含 QQQ/TQQQ 和周频策略依赖。A股容量合同的冲击是费用扣款而非成交价偏移，也不能冒充同一执行语义。

离线成交策略接线已完成，见下文成交验证；金融研究仍受真实输入资格约束。

## 第三阶段：独立标准模型与金融实证

已同步包含正式 P20-03 公共实现的 `origin/main`（`a9f03684`），不再依赖 Draft checkout 复制接口。标准模型新族与最小离线执行接线均已完成，原30任务、15配对、90回执、标准数值对照以及P20-02/03/04既有实验均不重跑。研究环境具备28逻辑CPU、可用内存约33.55GiB，PyTorch 2.14.1+cu126及一个可用CUDA设备；初始模型预算固定为CPU双worker、每worker两线程，设备比较须另行声明。

旧回执新增独立[成熟字段映射](legacy-maturity-mapping.json)，只引用已有核实边界，不重复生成90回执。最后训练信号日、训练标签退出和验证选择标签退出可以明确映射；历史知识截止及历史模型发布缺乏同时期资料，保持未知。把首个Test日当作截止仅能是新回放假设，不是恢复的历史证据，因此原工件仍不具备历史因果滚动准入。真实2026运行时钟不回填成历史时钟。

### 第三阶段标准模型与正式融合结果

独立冻结族84项模型任务全部完成，无失败任务；正式P20-03接口生成27组固定融合。各模型主种子20261203，树/神经敏感性种子20261204；CPU双worker、每worker两线程。全部模型训练耗时合计约838.52秒，不含准备、进程启动、预测及工件写入。输入为float64调整后量化float32、原始精度经济标签、训练拟合均值/总体标准差；原四因子协议不变。公共训练合同补齐可执行冻结处理器传递，6项定向测试通过，不使用二次拟合替代。

下表为各年度日均Rank IC的三年等权描述性均值，非金融显著性检验、非模型选择依据：

| 模型/融合 | Alpha158157 | Alpha360300 | 新口径四因子 |
| --- | ---: | ---: | ---: |
| Ridge | 0.014711 | 0.007296 | 0.014190 |
| LightGBM | -0.001368 | 0.010737 | 0.022774 |
| XGBoost | 0.027304 | -0.000008 | 0.036057 |
| MLP | 0.017545 | 0.015459 | 0.003861 |
| GRU | 0.006013 | 0.016505 | 0.016026 |
| 固定score均值 | 0.014954 | 0.017302 | 0.026691 |
| 截面标准化均值 | 0.025749 | 0.011639 | 0.013588 |
| Rank fusion | 0.027883 | 0.012052 | 0.024351 |

共用MOM20基线为0.001773。标准因子维度增加未带来一致改善：Alpha158的LightGBM为负，Alpha360的XGBoost约为零；神经模型及融合也未统一超过各族单模型。LightGBM三个族同分证券比例均值约94.83%、84.89%、92.79%；score/zscore融合为0，rank融合仍约21.37%、15.98%、20.64%。消除同分不等于提高净金融价值。zscore/rank融合分数不是原拟合标签尺度，其直接MSE不能与原始模型视作相同校准误差比较。

完整逐候选误差、IC/Rank IC、覆盖、同分、种子、训练损失及资源见 [standard-results.json](standard-results.json)，逐日结果见 [standard-daily-metrics.csv](standard-daily-metrics.csv)。模型/回执保存在 `D:/Code/FactorLab-local/p20-r01-standard-suite-v1`，融合保存在 `D:/Code/FactorLab-local/p20-r01-standard-fusions-v1`。本轮新增模型为FL公共实现；不能把该族比较称为新增Qlib模型配对。跨框架证据仍为原15组及已完成标准特征语义差分。

金融主检验、净收益、实际换手/同分成交路径压力尚无合格输入，未计算HAC/Holm/PSR/DSR/PBO金融结论；预测Rank IC不替代它们。结构化风险算法能力已由P20-04提供，当前无合格基准权重/暴露与收益校准，不重复其合成验证。最终集成已消费P20-05公共生命周期注册、训练/推理/融合任务及不可变交付合同。真实前瞻所需条件仍为历史/实时身份、名义价和完整行动、事前容量与费用、模型实际可用时钟及独立后续观察。

### 年度、种子与资源解释

以下均来自保留的逐日预测及训练回执，不作金融显著性判断。Alpha158 XGB主种子2023/2024/2025日均Rank IC分别为0.032946/0.034904/0.014062；Alpha360对应0.006941/0.002493/-0.009456，增加特征历史维度并未形成一致增益。新四因子XGB为0.033172/0.016389/0.058609，但敏感性种子变为-0.007348/0.003586/0.036800；2023发生符号翻转，因此不能按主种子三年均值认定稳定优势。

神经模型也有年度与种子差异：四因子MLP在2024由主种子-0.016583变为敏感性种子0.018975；Alpha360 MLP在2023为-0.004316/0.021510、2025为0.014511/-0.001903。Alpha360 GRU两种子在三个年度均为正，主种子0.012542/0.030742/0.006232，敏感性种子0.010816/0.032264/0.006271；这是该冻结输入上的描述性稳定性，而非显著胜出。LightGBM无行列抽样且启用确定性，两种子的日均指标一致，不增加独立证据。

融合并非单调改进：Alpha158 rank融合三个年度为0.027379/0.040938/0.015330，2023低于单独XGB；Alpha360 score融合为0.019735/0.032515/-0.000343，最后一年仍为负。四因子score为0.026751/0.031766/0.021556，2025低于XGB；zscore在2023为-0.001035。固定融合保持原成员及权重，不依Test排名选择方法。

训练回执累计耗时：Ridge1.424秒、LightGBM12.543秒、XGBoost14.502秒、MLP151.737秒、GRU658.313秒，FactorScore约0.002秒。单任务MLP4.943—11.919秒、GRU10.720—82.486秒；GRU占总训练时间约78.5%，更高成本没有对应普遍预测增益。这些是双worker共享CPU下的实际训练段记录，不是隔离性能基准，也不包含数据准备和工件IO；8GiB是每任务准入预算，不是实测峰值。没有执行CPU/GPU性能比较。

### 第三阶段真实来源补缺

定向核查发现留存 Alpaca 行动响应含34项现金分红、2项正向拆股、1项股票合并；分红有支付、登记及处理日，缺公告/历史可用时间，覆盖主要为2025—2026，IBM不在响应中，不能替代原23股2018—2025完整账本。SIP/raw抽样名义字段与raw别名一致，但vendor日线范围不能等同开盘拍卖流动性。V179/V182为混合来源，相关Yahoo脚本调整OHLC并反向调整volume，没有可归于全部历史输入的完整事件账本。现有授权探测依赖远端服务凭据，本轮未访问生产服务；本地显式授权绑定尚缺。紧凑证据见 [financial-source-audit.json](financial-source-audit.json)。不再重复无目标查询；严格金融状态维持DATA_LIMITED。

### 第三阶段离线成交接线验证

可选 `OfflineExecutionPolicy` 已接入现有现金/结算/行动会计，默认关闭。名义行情保持估值及市场规则用途，实际不利成交价用于现金、费用、成本及结算；同日同标的容量按实际成交共享，剩余取消并留执行审计。股数基准必须由调用方显式转换至执行日，策略不自动重复应用拆股。

首次相关套件282项通过、5项因运行环境缺少可选LightGBM/XGBoost依赖失败；未重跑无关合成模型研究。最终政策、现金账户和合同定向运行75项通过，其中14项为新增成交策略测试。成交量证据强制满足 `completed_at <= known_at <= decision_at < execution_at`；目标的实际信号时间传入订单及审计，缺省信号明确使用前一交易日收盘。隔夜收到、虽早于开盘但晚于决策的数据被拒绝。该执行接线已完成，真实输入与经济学协议仍另行准入。

### 原工件公共回执适配

使用 P20-03 `931e22c1` 的公共 `upgrade_exchange`，原30个模型臂已生成90份独立回执，共1038680条预测行，保存在 `D:/Code/FactorLab-local/p20-r01-receipts-v1`；紧凑索引见 [receipt-upgrade.json](receipt-upgrade.json)。原工件未改写，未训练模型；适配定向测试4项通过。

源日历核对确认，旧 `training_cutoff` 为最后训练信号日，2023/2024/2025折分别为2022-06-28、2023-06-28、2024-06-26；对应训练标签实际退出为2022-06-30、2023-06-30、2024-06-28。公共合同要求 `max_label_exit <= training_cutoff`，因旧字段语义不同，适配保留旧截止并将该字段设为未知，另存已观察成熟边界及明确不匹配原因；不得把这解释为源成熟证据缺失或擅自改写截止。验证标签退出分别为2022-12-30、2023-12-29、2024-12-31，LightGBM早停的54份回执明确记录使用及成熟边界，Ridge/FactorScore未使用验证选模。实际训练完成和预测可用时间保留，生成/工件发布时间保持未知。此批回执不因此获得因果滚动准入。

复现工具为 `tools/research/upgrade_model_benchmark_receipts.py`，通过 `--contract-source` 指定已发布P20-03 checkout、`--suite`、`--bundles`、`--vendor-snapshot` 指定原材料，`--output` 必须为新目录。只调用公共合同，不合入未合并Draft依赖或复制其实现。

### 标准特征实际语义差分

在相同23证券×2011交易日面板上，复用 P20-01 公式目录及 Qlib oracle，引入独立 float32 二进制 provider；不训练模型。无真实 VWAP 的计算子集版本为 `yahoo-standard-audit-v1`，分别为 Alpha158157、Alpha360300，当前仅 `DRAFT` 计算支持，不是冻结模型候选族。

容差 `atol=1e-8, rtol=1e-6` 下，FL float32 与 Qlib float32 provider 的两个子集均无超容差单元，Alpha158最大绝对差约 `4.97e-10`，Alpha360完全一致。FL float64 与 Qlib float32 在 Alpha158的56特征、564161单元上超容差；FL内部 float64/float32 对照得到相同超差特征数和单元数，最大绝对差 `0.9333333333333333`，说明离散滚动输出可能受输入精度显著影响。Alpha360无超容差单元。所有比较的有限值掩码及 NaN/正负无穷类别均一致。后续共同矩阵必须显式固定输入表示，不能把精度差当作公式差异或直接声称float64与Qlib原生provider等价。

逐特征结果见 [standard-feature-diffs.json](standard-feature-diffs.json)，支持/排除字段和有序需求见 [standard-feature-support.json](standard-feature-support.json)。紧凑审计证据保留；输入NPZ/provider已按上述保留策略清理，可由同一入口重建。新增定向测试3项通过。审计未拟合预处理器；正式拟合须提供封存数据身份、训练键、决策截止与标签成熟边界。序列采样使用既有 `HistorySampler` 的日历与有限/可用掩码，不新增深度模型。

复现使用 `tools/research/audit_model_benchmark_standard.py`，依次以 FL Python 执行 `prepare`、Qlib Python 执行 `oracle`、FL Python 执行 `compare`，均加 `-I`；新运行向三阶段传入相同的新 `--output`。原始Yahoo快照通过既有来源回执核对，未改写。

### 已有金融数据清单

| 已核实材料 | 覆盖与来源证据 | 尚缺资格 |
| --- | --- | --- |
| Alpaca 留存 SIP/raw 日线缓存 | `FactorLab-local/private/p11-02/results/production-input-20261129-final/cache`；验收回执记录39证券×252观察；抽查 META manifest 为 SIP、raw、1Day，2025-11-26—2026-11-27，252行 | 858个分区的Parquet schema已盘点，去重为78个证券/调整口径/窗口组合；39股SIP/raw均为此252日窗口。原23股加SPY缺11个证券，完整行动未合格；不能覆盖原2023—2025窗口 |
| Alpaca 既有 IEX 历史回执 | `authorized_history_summary.json` 记录部分证券2025-01-02—2026-11-27共478观察 | IEX成交量不是全市场合并成交量，不能与 SIP 容量口径互换 |
| 既有美股策略历史 | `T:/FactorLab_Audit_Temp/p10-04/packages/v179_v182/Qlib_v182_v179/fixtures/history`：AAPL、BA、C、GE、JPM、QQQ、TQQQ、SNDK，合并日历1999-05-03—2026-11-20共6933交易日；TQQQ始于2010-02-11，SNDK始于2025-02-24 | 混合来源的文件谱系不证明名义价或行动完整；GE重组、SNDK分拆身份不能按同代码拼接 |
| 中国行动证据 | `FactorLab-archives/primary-local-evidence/FACTORLAB_FINANCIAL_EVIDENCE_20261028` 的来源登记、公告复核、事件完整性与PIT缺口表；`E:/ResearchArchive/CSMAR Raw` 留存分配、股本变动及复权因子ZIP | 属中国证券材料，不证明美股行动覆盖；未读取ZIP内容，不能宣称支付日等字段合格 |
| CSI500历史研究窗口 | `research-window-readiness-20261026-v1` 回执：2021-09-13—2026-09-11，1211交易日，605500成员日、932证券；CSMAR RAW 605481行，真实交易RAW 604927行，CNRDS 578859行；当时可信HFQ标签为0 | 研究行情与标签资格分别记录，不能因RAW存在而接纳HFQ |
| 历史指数权重原始文件 | CSMAR Raw 留存 `指数成分股权重文件183523104`、`183558704`、`183633037` ZIP | 历史权重存在；具体CSI500覆盖、官方来源、发布版本及PIT可用时间仍需核验，不表述为完全缺失 |

Alpaca 分区schema确认具备 `raw_open/raw_high/raw_low/raw_close/raw_volume`，以及证券身份、事件/接收/开闭市时间和 `complete` 字段；另429分区为adjusted字段，不能与429个raw分区混用。去除缓存代际后，SIP/raw对原23股加SPY缺少 ABBV、AMZN、CAT、COST、CVX、HD、IBM、NVDA、PEP、SPY、UNH。该结构清单不等于逐行数值和历史可用性验收。紧凑覆盖证据见 [alpaca-cache-summary.json](alpaca-cache-summary.json)。

上述本地路径分别以 `D:/Code/` 为 FactorLab 路径前缀。多代缓存不计作独立历史。已有 CNRDS 来源坐标引用 `E:/CNRDS Raw/CNSP_个股日回报率_ALL.zip`，但该目录当前不存在；规范化输出仍在，原始档案位置尚未解析。

本轮盘点未核实完整美股拆股、分红支付及分拆账本。已有名义价候选优先复用，不立即重复下载；其覆盖也不能未经独立协议直接替换旧窗口。FIXME：金融准入仍须具备完整证券/窗口的名义价、股数口径、行动及历史可用时间，才可冻结成本、容量与最小经济效果。本轮来源核查已结束。标准因子语义审计及冻结模型Test均已完成；金融状态维持 `DATA_LIMITED`，不执行账户金融检验。

## 实现身份与环境

Qlib 上游版本 v0.9.7，审计提交 `da920b7f954f48ab1bb64117c976710de198373e`。外层本地研究和上游实现分别记账。两环境独立运行，不跨环境加载 pickle。

| 组件 | FL 已有研究环境 | 原 Qlib 环境 |
| --- | --- | --- |
| Python | 3.14.0 | 3.12.7 |
| NumPy | 2.3.4 | 2.5.5 |
| pandas | 2.3.3 | 3.1.2 |
| SciPy | 1.16.3 | 1.18.1 |
| scikit-learn | 1.7.2 | 1.9.1 |
| LightGBM | 4.6.0 | 4.7.0 |
| pyarrow | 22.0.0 | 本轮交换不要求 |
| pyqlib | 不要求 | 0.9.7 |

上述环境存在底层库版本混杂因素。跨环境差异不直接归因为框架；需要在相同库版本条件下作机制归因时另行声明诊断，不改写原始运行身份。

FL 原 Ridge 自带训练中位数填补和标准化，LightGBM 自带填补及固定轮数训练。共同矩阵适配必须避免 Ridge 双重标准化，并显式对齐 LightGBM 验证集和早停。Qlib Ridge 的截距默认 False，与本地 R08 sklearn 默认 True 不同。Qlib Ridge 使用 `copy_X=False`，两臂必须独立装载训练数据。

## R08 原始证据与方法区别

保留 `D:/Code/qlib/artifacts/r08/` 下原协议、运行结果、预测、失败记录及模型工件，不覆盖、不在原运行目录重跑。原研究使用 Qlib 生成157维特征（删除非真实 VWAP 特征），但直接调用 sklearn Ridge 和 `lightgbm.train`，不是 Qlib 模型适配器。

三个年度历史滚动 Test 为2023/2024/2025，2018预热、2019起训练，训练与验证尾部各清除两个交易日。三个 LightGBM 最佳轮数均为1，70日截面全同分。原 Rank IC 差异区间包含零；同分排序可能改变收益与换手，不能据此选择本轮模型或窗口。

本轮显式保留恒定预测日和缺失日：无法定义的 Rank IC 不设为零，金融配对日历不随 IC 是否可计算而改变。确定性同分规则用于输入顺序不变性；代码偏置另用预声明的同分路径压力处理，不把确定性等同于无偏。

## 研究账本

| 项目 | 状态 | 证据 / 下一步 |
| --- | --- | --- |
| 代码基线 | 已定位 | `ac5c9e8a5d2507407961bb991e23bddd8bc97bd3`，独立研究分支 |
| 两环境版本 | 已核查 | 上表；实际训练另绑定环境及代码身份 |
| 共同输入数据路线 | 已确定 | 固定美股快照，补充行动及价格口径 |
| 真实账户成本及最小经济效果 | 待冻结 | 成本来源和账户约束盘点完成后确定 |
| 共同矩阵与预测交换 | 已生成 / 基础测试通过 | 23股46253行；四特征就绪44873行；三个年度 portable float64 矩阵；交换及同分诊断4项测试通过 |
| FL 模型等口径合同 | 已实现 / 定向测试通过 | 外部预处理、Ridge 权重、LGB 验证/早停；5项新测试及16项已有模型/compute测试通过 |
| Ridge / LightGBM 本轮训练 | 30任务全部完成 | 21任务缓存复用，9个 Qlib LGB 修复记录器配置后完成；首次失败全部保留 |
| 完整股票账户与统计检验 | 未运行 | 待真实数据及经济学合同准入 |

## 第一阶段实现对照结果

30个任务全部完成，15组跨框架配对覆盖全部三个年度与预声明种子。所有 Test 配对的最大绝对预测差为0、排序分歧为0、缺失预测为0。FactorScore 的 Qlib 端是明确命名的算术控制，不冒充上游模型；Ridge 和 LightGBM 均调用实际框架实现。虽然底层库版本不同，本次输入和显式设置下没有观察到预测差异；这不是框架性能高低的证据。

| 年度 | FactorScore Rank IC | Ridge Rank IC | LightGBM Rank IC | LGB最佳迭代 | LGB日均同分证券比例 | 两种替代同分键改变Top5的天数 |
| --- | --- | --- | --- | --- | --- | --- |
| 2023 | 0.00115 | 0.00162 | 0.01549 | 2 | 90.71% | 99 / 116 |
| 2024 | 0.00355 | 0.03050 | 0.02576 | 1 | 92.27% | 170 / 180 |
| 2025 | 0.00061 | 0.01044 | 0.02707 | 3 | 95.39% | 227 / 242 |

表中为主种子、原始预测代理标签的描述性日均 Rank IC，不是主金融检验。预测覆盖率均为100%；2024 LGB 有3个不可定义 IC 日，2025各模型有2个无未来标签日，均保留记录。全部输入置换的选股序列检查通过；这里仅验证确定性选股顺序，完整账户路径不变性仍随金融轨道验证。同分键变化仅统计候选Top5成员变化，不冒充已完成的成交路径或净收益压力测试。

详细训练/验证/Test误差、逐轮训练与验证损失、检查点、最佳迭代、资源记录、全部种子、模型相关性及首次失败尝试见 [implementation-evidence.json](implementation-evidence.json)；逐日覆盖、有效样本、IC不可定义原因、同分和方差见 [daily-prediction-metrics.csv](daily-prediction-metrics.csv)。模型工件与逐证券预测保留在本地运行目录，不重复入Git。30项结果已发布到本地不可变 ExperimentTracker。

FIXME：尚未形成获准完整账户收益序列，HAC配对金融检验、成本/容量敏感性、PSR/DSR、CSCV/PBO及原生账户压力结果均为未计算，不以预测 Rank IC 或同分Top5变化替代。固定族无超参搜索，后续适用统计方法还需按真实候选及账户观察条件判定。

## 冻结共同矩阵

协议身份：`e3e1207885d90106a8a20aed7573a493cf370685aa5d0664a846508c83275615`；原始23股来源身份：`636a5de435dc39ac1d86590fef71eb1cb57adea58757780cc22f00c1664c72a5`。

共同特征为既有注册表 MOM20、MOM60、VOL20、PRICE_MA20；FactorScore 为 MOM20 单因子，使用同一训练标准化矩阵。标签为复权次日开盘至再下一日开盘收益预测代理，不是成交盈亏。拟合标签按日截面标准化；原始代理收益另存。首轮无超参搜索，只有 LightGBM 验证早停；三个种子不算独立模型发现或历史观察。

| Test 年 | 训练行 / 截止 | 验证行 / 起止 | Test 预测行 | Bundle |
| --- | --- | --- | --- | --- |
| 2023 | 20217 / 2022-06-28 | 2875 / 2022-07-01—2022-12-28 | 5750 | `a60e86188a434135b16ab783bec7a5cfc80129e2745bc59fd15cb72044c488ba` |
| 2024 | 25990 / 2023-06-28 | 2852 / 2023-07-03—2023-12-27 | 5796 | `87bb947df89a30a144ed72f76c550e4862abc7515512018b97eaff10eb437af9` |
| 2025 | 31740 / 2024-06-26 | 2898 / 2024-07-01—2024-12-27 | 5750 | `02eda70f1296ec6fec6f08c89134d3e2c382dcf88ec11b1f5d4b7197bc31ff01` |

## 可复现入口约定

复用现有 `factorlab-research` dispatch 和模型结果缓存；模型证据发布至 ExperimentTracker，金融 ResearchEvaluation 在账户准入后接入。模型/折独立并行，worker 受实际内存和线程预算约束。跨环境文件内容身份采用 portable 文件回执，避免 pandas 版本相关的对象哈希充当跨环境矩阵身份。已完成且身份一致的训练只因报表或入口修改不得重跑。

工作站复现命令（Git Bash，所有运行输出保留在仓库外）：

```bash
FL=D:/Code/FactorLab-local/p19-r01-wheel-env/Scripts/python.exe
ROOT=D:/Code/FactorLab-worktrees/p20-r01-model-benchmark
COMMON=D:/Code/FactorLab-local/p20-r01-common-v1
OUT=D:/Code/FactorLab-local/p20-r01-model-suite-v1
"$FL" -I "$ROOT/tools/research/run_model_benchmark.py" prepare \
  --source-root "$ROOT/src" --protocol "$ROOT/configs/research/p20_r01_model_benchmark.json" \
  --bundles "$COMMON" --vendor-snapshot E:/QlibData/us/daily/yahoo-2018-2025-r08
"$FL" -I "$ROOT/tools/research/run_model_benchmark.py" run \
  --source-root "$ROOT/src" --protocol "$ROOT/configs/research/p20_r01_model_benchmark.json" \
  --bundles "$COMMON" --output "$OUT" --fl-python "$FL" \
  --qlib-python D:/Code/qlib/.venv/Scripts/python.exe --workers 2
"$FL" -I "$ROOT/tools/research/run_model_benchmark.py" report \
  --source-root "$ROOT/src" --protocol "$ROOT/configs/research/p20_r01_model_benchmark.json" \
  --bundles "$COMMON" --output "$OUT" --evidence "$ROOT/docs/validation/p20-r01"
```

`prepare` 目标必须是新目录；重复执行 `run` 校验已有完成模型，只为失败任务建立新 attempt 目录。首次9个 Qlib LightGBM 因 MLflow 3.18 默认禁用文件式存储而在训练前失败。执行器仅在本轮子进程设置 `MLFLOW_ALLOW_FILE_STORE=true`，不修改原环境；失败目录及日志保留。失败恢复定向测试通过。

金融指标只从统一 FL 完整账户产生；不对比不同回测器累计收益。适用时复用 P19 HAC、Stationary Bootstrap、Holm、SearchEvidence、PSR/DSR 和 CSCV/PBO；不可计算项保留原因。种子、重采样或压力路径均不增加独立历史观察数量。
