# P2-09 分块因子与数据集接口

**NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED**

先按[安装选择](../../README.md#安装与快速开始)准备 `research` 数值环境；分块计算和容量脚本另需 `python -m pip install -r requirements/scalable-compute.txt`。该资源监测依赖文件只提供 psutil，不替代 NumPy/Pandas 研究依赖。
核心包导入、分区读取及校验不要求 psutil；缺少它时拒绝启动计算或资源守卫，并提示安装命令。

V2 dense panel 的 `snapshot.compute()` 及使用 V2 snapshot 的 `DatasetBuilder.build()` 保留 250,000 行限制；不将其泛化为所有 legacy build 路径的统一限制。DiscoveryConfig 默认 40 / 最大 50 候选预算保持不变。分块可选入口：

```python
from factorlab.dataset.partitioned import ChunkedConfig, PartitionedDataset

config = ChunkedConfig(
    symbols_per_batch=32, factors_per_batch=16, dates_per_batch=20,
    workers=2, memory_limit_bytes=5 * 1024**3, disk_limit_bytes=8 * 1024**3,
    timeout_seconds=3600,
)
# 已有冻结快照、明确 FactorRefs、原 DatasetBuilder V2 配置与标准输入。
raw = snapshot.compute_chunked(
    bars, refs, calendar=calendar, output_dir="new-raw-run",
    context=data_context, config=config,
)
bundle = builder.build_chunked(
    bars, benchmark, membership, status, listings, calendar,
    output_dir="new-dataset-run", config=config,
)
verified = builder.read_partitioned(
    bundle.path, calendar=calendar,
    expected_identity_hash=bundle.identity_hash,  # 应保存在目录外的可信收据中
    expected_input_hashes=bundle.manifest["input_hashes"],
)
for complete_dates in verified.iter_partitions():
    consume(complete_dates)

# 显式全量适配：保留原 DataFrame 消费方式。
research_frame = verified.to_frame()

# 可选精确日期读取；只解码相交分区，返回完整日期横截面。
window = verified.read_dates(explicit_signal_dates)

# 窗口级 Walk-forward；calendar 必须是显式研究日历，不含构建预热期。
result = runner.run_partitioned(verified, calendar=research_calendar)
fold_resources = result.resource_usage
```

`PartitionedDataset(path)` 可读取原始因子分区；DatasetBuilder 的读取入口还核对
snapshot、FactorRefs 顺序、context、data_version、calendar_id、完整日历摘要及构建选项。
`verify()` 流式验证所有分区，不物化全量；读取每个分区时再次校验文件哈希。

## 执行与语义

证券长表输入可以乱序；benchmark 继续要求日期递增，与原市场状态函数的契约一致。

证券组保留完整显式日历。滚动、滞后、历史资格过滤、next-open 标签均调用现有算法。
不存在时间块拼接滚动状态，也不压缩缺失交易日。完整历史包括调用方提供的预热期、
研究期与未来标签期；研究日期仍由 membership 的首尾界定。
与原标签函数一致，标签不会额外依据 status 改写；终止交易后的缺价格保留 NaN。
训练标签成熟度、purge 和 embargo 仍由原 WalkForwardRunner/Splitter 保证。

每组只准备一次因子输入面板；按独立定义哈希去重，别名递归解析到已固定依赖。
原始 FactorRefs、定义版本、定义哈希与快照不改变。当前闭合注册语言中的 builtin、
expression 均为 `STOCK_LOCAL_FULL_HISTORY` 语义，alias 继承目标执行类型。
AST 不允许 rank、截面算子或自定义 callable；注册/执行显式拒绝不支持的类型。
以后加入横截面因子时必须另设执行计划，不能默认为局部证券计算。

独立定义每批最多 16；AST 引擎继续使用原运算量、缓存与时间上限。
按静态运算估计和缓存余量在批内释放引擎，必要时建立更小执行子批，
不扩大探索引擎权限；单个表达式超预算仍明确失败并记录批号及 FactorRef。
最多同时提交 workers 个证券组，默认 2、允许 1–4；没有全量宽表任务队列。

中间证券分区按日期排序并写 Parquet row groups。日期归并使用谓词下推，
收齐所有证券组后才处理整个日期横截面。资格过滤先依据完整每日 membership 和
每只证券的完整历史状态，横截面预处理随后调用原函数。
最终分区保留原始和处理后因子，以及标签与市场特征；不另存重复全量特征表。

## 持久化与资源保护

输出目录必须不存在。新运行在同一父目录的唯一 `.pending-<uuid>` 中写入，
成功后完成全分区读回校验，再同盘原子 rename 发布。
失败仅清理本次 UUID 临时目录，并在输出旁写唯一 failure JSON；不覆盖既有研究证据。
意外断电/强制终止可能留下 pending 目录，读取正式输出时不会将它当成成功数据。

manifest 保存完整 binding、输入内容哈希、明确 Arrow 模式、每个文件的 SHA-256、
行数、日期范围、主键与内容哈希、计数和执行参数。拒绝缺失、多余、重复分区、
日期范围重叠、重复主键、模式漂移、内容或身份不符。
manifest 本身封存 identity_hash；这是校验和，不能证明未受信任目录的真实性。
分区身份含布局；不同分块参数可以改变分区文件哈希，但物化内容及原 V2 数据身份必须一致。

运行前检查可用内存、磁盘、目标目录；每 100ms 监测进程树 RSS、目录占用和超时，
批边界停止新任务。守卫是协作式限制，不能中断正在执行的单个原生库调用；
容量脚本额外使用父进程监督、超过上限时终止进程树并清理未发布临时目录。
100ms 采样不是操作系统硬配额，可能遗漏极短瞬态；实际结果留有预算余量。
读写字节为 Windows 进程 I/O 计数，包含缓存读取，不能解释为物理 SSD 写入量。

## 小时市场特征的跨运行复用

`factorlab.research.feature_cache.FeatureCache` 为既有小时研究公式提供可选持久化复用；小时公式通过 Registry V2 的受控市场定义和独立完整横截面入口执行，不改变上述日线分块/Walk-forward 契约。`cross_sectional_factors.factors(..., cache=cache)` 绑定输入行情、资格与已知资金费率；`multi_mechanism_signals.target_weights_batch(..., cache=cache)` 共享市场滚动量，但逐候选重新形成权重并投影风险。

创建缓存时必须明确数据集版本与来源/频率/日历/价格口径/可用时间上下文。每次 session 对实际消费的面板按月建立身份，保留资产顺序和缺失值；每个公式另绑定实现版本、参数及先前观测依赖长度。新版本只复用内容身份一致的完整历史月份，变化月份及后续输出使用原公式加足够 warmup 重算。Beta 后再计算滚动残差的预热依赖是组合窗口，不只是最终聚合窗口。价格偏离因子的价格水平滚动方差会保留窗口前的浮点累计状态，因此版本变化时保留全历史重算，避免有限重叠超过既定数值容差。过去资格变化会影响同刻市场收益及其他资产的 Beta；不能只失效被修订资产。

新缓存收据引用不可变月度产物，未变化历史月份在新版本中直接复用引用，只写变化后缀；旧单文件收据继续可读。`ResearchPreparation` 提供单次研究批的已验证源分区共享，`PreparedMarketPanel` 一次快照所需对齐字段，公开返回值仍归调用方所有；不存在全局可变面板缓存。已处理输入的校验与输出反序列化计入实际成本，不增加全仓重复哈希。因子产物以原子收据发布并校验所读文件，未完成发布不作为命中；历史数据版本与缓存产物均不自动清理。未来标签、全样本标准化、训练拟合状态及账户/持仓相关决策不进入此市场缓存。相同输入命中要求逐值精确一致；有限重叠重算与全历史滚动运算的数值比较使用 `rtol=1e-10, atol=1e-12`。

入口与实测命令见[研究工作流](../RESEARCH_WORKFLOW.md#real-hourly-data-and-shared-market-features)。缓存减少的是实际重复计算，不保证小面板的磁盘命中快于直接计算；端到端收益必须包含数据加载、对齐和存储。

## 独立瓶颈

此接口的输入仍为标准长表 DataFrame。输入行情、membership、status 的常驻内存
没有实现源端 Parquet 流式化；当前验收规模可行，不能外推为无限证券/日期。
最终宽表只按日期块常驻，但每个证券组暂存该组全部候选输出。

原四模型和选择器仍消费 DataFrame。`to_frame()` 全量物化；可选
`WalkForwardRunner.run_partitioned()` 先逐分区验证并保留窄规划表，再复用原 Splitter
获得逐证券标签成熟度、Purge/Embargo 掩码，只物化当前折所需的日期宽表。
选择器仍对该折完整 Train 候选池统一统计、去冗余、排序并冻结方向；模型工厂、
Validation 选优、Train-only 拟合与 Test 单次预测不变，没有流式或增量训练。
扩展 Train、方向转换副本、模型矩阵与跨折诊断输出仍占内存。
这不代表 125 万行 × 300 因子的训练/回测已获得低内存认证。

`read_metadata(columns)` 验证全部分区，只保留规划列；`read_dates(dates)` 返回精确、
递增且唯一的显式日期，不重新计算因子、预热或标签。窗口边缘分区仍完整解码，
以维持已有内容/主键哈希合同，过滤后才交给训练消费者；不会把边缘的未来行
交给历史 Train 选择。每次读取检查 manifest 身份、目录库存及选中文件的哈希。
规划阶段验证所有分区，但数据身份核验不是 PIT 或金融来源证明。

`read_stats` 累计区分 `checksum_bytes`（文件 SHA-256 扫描）、`parquet_bytes`
（完整解码分区的文件大小）、`decoded_rows` 与 `materialized_rows`。
它们不是物理磁盘 I/O 或 Arrow 实际传输字节；进程 I/O 另行测量。
无跨折缓存，重叠训练窗口会重复读取和核验。
`resource_usage` 给出规划与各折的增量读取统计、实际阶段行数、耗时和
10ms 采样进程树峰值 RSS（可能遗漏更短瞬态）；此可选入口需要 psutil。
窗口携带 `partitioned_source_identity` 布局身份，而不是伪造完整 DataFrame 的内容身份；
选择收据中的 `dataset_identity_hash` 绑定这一源身份，因此其
`model_prediction_identity` 与全量适配收据不同，Train 统计、选择哈希及预测不受影响。
选择器已有 `summary_only=True` 去冗余路径，保留 O(F²) 汇总证据，
逐日执行相关矩阵与成对缺失/恒等检查。300 因子有 44,850 对，
不保存 2,500 × 44,850 条逐日明细，但 CPU 成本仍随日期及因子对增长。
本轮不更改筛选统计语义、候选排序、方向或 P2-08 消融算法。
需要更大候选池时应显式配置前置候选研究方案，不能把分组筛选冒充全局去冗余等价实现。

合成容量池为固定、标签无关的 14 builtin + 不同字段/窗口/滞后的合法 AST 比率，
包含 RollingMean、RollingStd、Delta、Lag、SafeDiv。
定义数不等于独立经济信号数；manifest 分开记录注册、请求、去重执行、成功数量。
`selected_factors=null` 表示本次容量计算没有执行选择器，不能当作零或全部通过。
