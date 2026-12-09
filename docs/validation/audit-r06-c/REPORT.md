# AUDIT-R06-C：基础层依赖与原生发布

基线：`d962206a`，包含 R07 不可变原生产物发布修复。比较对象为本目录验证的 R06-C 变更；分支为 `refactor/audit-r06-c-core-decoupling`。

## 所有权调整与语义

- **HTTP**：`factorlab._http.PublicGetClient` 是唯一共享的 GET 执行实现，包含有界重试、预算、原始回执、缓存及非重定向 transport。Binance 保留端点/参数白名单与闭合历史窗口政策；SEC 保留联系身份、跨进程限速、披露 URL 白名单、Decimal/XML 解码；其他交易所保留各自 URL 和合约归一化。原 Binance transport/response 导入仍可用。R06-A 可直接复用同一公共模块，无需第二套实现。
- **市场记录**：`data.market_records` 持有已观测衍生品 bar/funding 列合同及冲突重复拒绝逻辑，Binance 继续导出旧名称。`data.exchange_history` 不再依赖 Binance 的 HTTP 或 market 模块。
- **组合**：`portfolio._targets` 持有四种 long-only 权重方法的通用计算。中性组合、风险预算及续算逻辑仍在 `portfolio.construction`；冻结研究文件未修改。保留稳定排名、浮点运算顺序、调仓、最短持仓、缺失资产退出与现金政策。
- **因子**：AST 合同和有界 evaluator 归 `factors.expression_contracts` / `expression_engine`；生成、开发分割和发现评估政策留在 exploratory。保留原类导出及 `DiscoveryConfig` 构造字段顺序。通用版本绑定 feature cache 归 `compute.feature_cache`，保留原 receipt 协议及研究兼容入口。
- **数据编排**：`ResearchDataAdapter` 移至已有 `research.data_versions`，活跃研究调用使用新位置；旧 Data Hub 路径仅兼容导出。Data Hub 本体与基础数据能力未搬迁。严格 knowledge cutoff、SEC accession 过滤、日历、字段语义和 observed-only 行为保留。文件流式摘要复用 `_identity.file_hash`，消除 Data 对 Dataset 的摘要依赖。
- **统计与配置**：通用 stationary index sampling 归 `metrics.resampling`，原研究入口兼容导出，PCG64/SeedSequence 路径流和布局不变。完整推断选项校验归 `config.inference`，Robustness 继续导出原类型。新进程加载有效配置确认不导入 Metrics 执行模块。HAC、MBB、连续段、缺失日历槽和固定检验族未改变。
- **Evaluation**：上下文、结果和值类型及对应验证器归 `evaluation.contracts`；ensemble/overfitting 不再反向导入研究编排，原公开类型仍可导入。

## 反向依赖实测

计数单位为唯一 runtime 模块边，包含函数内导入，排除 `TYPE_CHECKING` body。相对导入解析到实际模块；`from package import module` 优先具体模块，不额外合成父包初始化边。完整边和 SCC 成员在 `dependencies-before.json` / `dependencies-after.json`，差异与行数在 `change-summary.json`。

| 依赖方向 | 基线 | 变更后 |
|---|---:|---:|
| Data → Integrations | 4 | 0 |
| Portfolio → Research | 1 | 0 |
| Factors → Exploratory | 4 | 0 |
| Factors → Research | 1 | 0 |
| Data → Research | 3 | 1 |
| Data → Dataset | 1 | 0 |
| Metrics → Research | 1 | 0 |
| Config → Metrics | 1 | 0 |
| Config → Factors | 1 | 1 |

上述方向共 **17 → 2** 条。保留的两条边各有明确合同：

1. `data.hub.research` → `research.data_versions` 是历史公开路径的兼容导出，旧验证材料和消费者仍使用它；不能将实现搬迁声称为零反向边。
2. Config → `factors.registry` 校验权威可变注册表。复制静态白名单会改变动态注册后配置验证，不采用。

## SCC 前后对照

| 指标 | 基线 | 变更后 |
|---|---:|---:|
| Python 模块数 | 847 | 857 |
| runtime 模块边 | 3,191 | 3,198 |
| 非平凡模块 SCC 数 | 16 | 15 |
| 最大模块 SCC | 77 | 77 |
| 顶层聚合边 | 213 | 213 |
| 非平凡顶层聚合 SCC 数 | 1 | 1 |
| 最大顶层聚合 SCC 节点数 | 26 | 28 |

消除的是 `evaluation.research / ensemble / overfitting` 三模块环，其余模块 SCC 成员未改变。顶层聚合 SCC 增加的节点是公共 `_http` 与 `compute`：聚合后将叶子原语与同包其他模块的不同方向合并，不能据此宣称全仓分层已完成；模块图没有新增环。此次收益是具体错误执行依赖的解除，而非全图边数下降。

保留的局部协作：

- Dataset/Models 四模块环：factory 的 `FeatureRequirement`、采样/预处理和 neural 的 `InputBatch`/拟合预处理实际协作。拆开需要更广泛的输入合同所有权重构，不以 duck typing 或延迟别名伪装解决。
- Dataset/Factors 三模块环：registry 的公开 `compute_chunked` 便捷入口委托 partitioned 构建，后者复用 builder 与 registry。移除它需要改公开编排入口，不属于独立纯计算提取。
- Feature cache 继续使用 `dataset.identity` 的 seal/check 与 `data.publication` 锁，保持缓存身份字节和错误合同，不再复制一套 identity 协议。

复现图：

```sh
python tools/validation/core_dependencies.py --root . --revision d962206a --output docs/validation/audit-r06-c/dependencies-before.json
python tools/validation/core_dependencies.py --root . --output docs/validation/audit-r06-c/dependencies-after.json
```

## C-007：真实去重与公共原语规模

三个适配器的私有构建、已有产物复用和 first-writer hard-link 发布由 `compute.native_publication.publish_native` 统一：**3 份发布实现 → 1 份，减少 2 份重复实现**。只吞并发发布的 `FileExistsError`；编译、其他文件系统和损坏 DLL 加载失败继续传播，不覆盖不可变产物。

缓存命名空间、源文件/平台/机器/编译器版本身份、编译命令及浮点 flags 仍由各适配器保有。共同点只到发布生命周期：不创建统一编译器配置框架，不合并三个计算内核，不删除后端，不改变 CUDA/CPU 选择、ABI、布局或精度。

按物理源码行（含空行、文档字符串）实测：

- 三个 native adapter 合计 **195 → 183 行**；共享发布实现 **22 行**；该组净 **+10 行**。收益是删除两份并发/清理逻辑，不是源码行数节省。
- 新公共源码文件 **10 个、1,608 行**：HTTP 173、市场记录 17、表达式合同/evaluator 115/742、feature cache 263、重采样 40、推断合同 53、evaluation 合同 118、组合原语 65、原生发布 22。大部分为已有实现迁移，不作为新算法或重复代码减少量。
- 所有受影响生产源码净 **+188 行**（含可选 YAML 导入修复新增 11 行）。其中组合原语包含 **56 行**既有冻结计算函数的独立保留副本；这是保留冻结源码身份的显式代价，不计为去重。新增配置合同/兼容导出也计入净增。

完整逐文件前后行数见 `change-summary.json`。没有将搬迁的 1,608 行算作删除，也没有沿用原审计的预计瘦身量。

## 定向验证

初次验收共 **628 项通过**，仅运行受影响的定向集合；下述 Review P2 修复另运行 134 项相关回归，不重复初次验收全集。测试使用既有参考实现、冻结实现、数值边界和现有公开入口，不以单纯 import identity 代替金融等价性。

| 集合 | 通过 | 主要证据 |
|---|---:|---|
| HTTP、SEC、交易所 history、重定向边界 | 83 | `http-tests.xml` |
| Native 发布与数值 parity | 102 | `native.md`，包含真实 Zig 双进程冷编译 |
| 统计、配置、Data/PIT | 205 | `statistics-data-config.md` |
| Evaluation 与策略包回执 | 44 | `statistics-data-config.md` |
| 因子、缓存、组合、partitioned dataset | 193 | `factors-portfolio.md` |
| 依赖测量相对/延迟/type-only 导入 | 1 | `dependency-analysis-tests.xml` |

原生数值验证包括 Grid 逐步 Paper/native parity、Tier-2 数组与账户轨迹 parity、协方差 Decimal/extreme-value 回归。发布测试包括三个适配器各自的双进程竞争、编译失败、无效产物/既有缓存损坏和权限错误清理。组合新增八个冻结精确权重与前缀因果等价用例，覆盖四种 long-only 方法及调仓控制。

独立审查记录见 `independent-review.md`。

## Review P2：Metrics 的可选 PyYAML 边界

Review 基线 `af883ac4`。`config.__init__` 原先顶层导入 YAML Loader，使 `metrics.robustness → config.inference` 在缺少 PyYAML 的数值环境中失败。现仅将 `load_config` / `discover_repository_root` 改为模块级按需属性；配置类型仍直接导出，`__all__`、`dir()`、module/from/star 导入以及原 loader 函数身份保持兼容。未改变依赖声明、统计合同归属或算法。

架构重新测量仍为 3,198 runtime 模块边、15 个模块 SCC、213 条包边和一个聚合 SCC：完整静态图本就计入延迟导入，不能把延迟加载记成删除边。`optional-yaml-architecture.json` 记录 Loader 边从包初始化阶段移至属性访问阶段；`dependencies-after.json` 及 `change-summary.json` 已更新。

本次仅运行配置导入边界、配置/路径、model robustness 和 inference boundaries：**134 passed in 15.22s**，见 `optional-yaml-tests.xml`。未重跑初次 628 项全集。

源码外 wheel 安装验证：

- 在 `T:/TEMP/factorlab-r06c-p2-LRMlNi/` 构建 wheel，创建不共享 site-packages 的全新 venv；从该目录以 `python -I` 运行 `optional-yaml-wheel.py`。安装包实际来自 venv 的 `Lib/site-packages`，不是源码 checkout。
- Python 3.14.0，NumPy 2.3.5、Pandas 2.3.3、SciPy 1.16.3；以模块发现和 distribution 查询双重确认 **未安装 PyYAML**。四个要求的模块均成功导入；累计收益、年化波动、HAC/MBB 均值区间和固定族 Holm 调整计算通过，Loader 未初始化。
- 随后仅安装 PyYAML 6.0.4，新隔离进程中经原公开入口加载配置成功，配置类型、路径基准、未注册因子拒绝及已安装 wheel 的 source-root 行为均通过。前后数值推断结果相同。

原始安装态结果见 `optional-yaml-numeric.json` / `optional-yaml-config.json`，复现脚本见 `optional-yaml-wheel.py`，命令与独立复审见 `optional-yaml.md` / `independent-review.md`。

## R05 迁移边界

保留在 FactorLab：HTTP 执行/回执、市场记录合同、表达式合同与 evaluator、版本绑定特征缓存、组合计算、推断校验、重采样、evaluation 合同、原生发布原语。

仍属上层：实验发现/研究政策、特定研究数据组装、冻结研究编排及具体研究后端入口。此次不迁出研究资产，冻结研究文件与 C++/CUDA 内核源码不变。
