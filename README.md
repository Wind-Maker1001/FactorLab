# FactorLab

## 独立 V2 Python 包（`v2/`）

V2 2.66.0 需要 Python 3.11 或更高版本。请使用独立虚拟环境。仓库根目录的 `pip install .` 用于一代，不适用于 V2 源码包。

从源码安装时，将两个源码包分别解压到同级目录 `FactorLab` 和 `FactorLab-Research`，在这两个目录的父目录运行：

```sh
python -m pip install ./FactorLab/v2 ./FactorLab/v2/policies
python -m pip install ./FactorLab-Research/v2 ./FactorLab-Research/v2/vol ./FactorLab-Research/v2/heston
```

也可在含 `wheels/` 的发行目录安装同版五个 wheel。仅运行交易端时只需第一条；第二条另需 NumPy、SciPy 和 QuantLib ≥1.35，离线安装前须备齐这些依赖。

```sh
python -m pip install --no-index --find-links=./wheels factorlab-v2==2.66.0 factorlab-policies-v2==2.66.0
python -m pip install --no-index --find-links=./wheels factorlab-research-v2==2.66.0 factorlab-vol-v2==2.66.0 factorlab-heston-v2==2.66.0
python -m pip check
```

核心、策略、科研、波动率和 Heston 的命令入口依次为 `fl2`、`fl2-policies`、`fl2r`、`fl2vol` 和 `fl2heston`。

### 2.65.0 升级：首次发送前的资金与持仓检查

每笔 READY 买单首次发送前都按最新账户状态复核。可用资金为负时暂缓发送，保留 READY 和预留，不因此阻断恢复或合规减仓。恰为零不触发这项限制；但同标的任一未决卖单限价低于或等于买入限价时，买单仍不得发送。减仓按实例核对实际持仓，扣除同标的全部未决卖量（含本单），不能用未成交买单抵补。UNKNOWN、LIVE 及未结成交义务仍须保留预留；资金变化不等于撤单或成交确认。详见[账户控制](v2/ACCOUNT_CONTROL.md)。

`fl2.decisions.strategy('position', 'stock', now + 60, quantity=5, unit='share')` 表达目标持仓，不是再买五股。回调按实例返回 `{owner: decision}, next_state`；冻结实例声明 `output='position', output_version=1`。`json.dumps` 保存后用 `fl2.decisions.read(json.loads(text))` 重读。旧权重默认按账户净值换算；显式 `weight` 使用 `benchmark='account', basis='nav'`。目标经只做多裁剪、扣除持仓和同实例在途余量，再按资金与市场约束规划。回放的时间和实例键定位原决策，调整或拒绝不代表场所已受理，成交以回报为准。

`risk`、`limits`、`linked`、`quote` 保留风险口径、逐笔委托和撤单引用、关联腿与残余敞口、双边报价及库存约束。单流规划器没有这些转换或撮合能力，记录拒绝而不拆单。多标的数量目标用 `Portfolio.minute` 按标的提供行情与实例目标，单流不混用市场、标的或事件类型。

`fl2.simulation.instances` 分别选择当时可见的预测。相同来源和语义内优先最近观察、较高修订、较晚发布；同级冲突不交易。实现方须将行为参数放在冻结定义中，为可恢复回调设置不可变 `function.release`，并在实现或影响结果的依赖变化时更新。没有引用仍可直调或新建运行，不能接管旧仿真。复用错误的引用不能检测到外部行为漂移。

### V2 交付与运行验收

- **功能完整（Functional Complete）**：恢复一代有效业务能力，集成二代新增能力，核心研究到交易链路可运行。
- **生产就绪（Production Ready）**：策略部署、账户恢复、双市场同机运行及目标环境资源验收通过。生产部署另需授权。
- **长期实证（Production Proven）**：以实际运行记录验证周期可靠性（7 天）和长期稳定性（30 天及以上）。24 小时观察用于验证持续运行，72 小时用于初评生产适用性。时长本身不代表通过。

在 Azure Standard B2ats v2（Ubuntu 24.04 x64，2 vCPU、1 GiB RAM、无交换空间）上同机运行 Binance、Alpaca 和公共管理组件。整机内存峰值不超过 864 MiB，余量至少 160 MiB；最短策略周期为一分钟，调度耗时 P99 不超过 45 秒。记录稳态内存及增长趋势、持续 CPU 占用与积分消耗和恢复、错过的调度、断线重连与限流、SQLite 增长、日志轮转及磁盘占用。核对场所资金、持仓、订单与成交，验证 UNKNOWN 恢复不重复提交、异常终止后重启重建及多策略资金和状态隔离。

运行证据须注明实际代码与依赖版本、配置和环境。账本、恢复、调度、策略部署或环境变化按影响范围重验。无关研究更新不重置观察期，长期观察不阻塞无关发行。离线合成负载不能替代目标环境实测。

## 一代（`factorlab`）

公共量化研究、金融计算、交易执行与运维基础设施。独立导入包为 `factorlab`。
提供因子与模型、组合构建、统计推断、回测、数据资格及 Forward 软件合同；
研究任务通过原有 Runner、Tracker、Catalog 和 Dispatch 执行、追踪与发现。
具体项目与冻结复现由私有 [FactorLab-Research](https://github.com/Wind-Maker1001/FactorLab-Research) 承载，
使用 `factorlab_research` 命名空间并单向依赖固定提交的 FactorLab 安装包。
双仓库及已迁移科研资产的治理已完成；公共仓库仍包含与当前实现绑定的具体模型、策略和研究入口，
完整模型策略解耦尚未完成，归属与待迁移范围见[仓库边界](docs/research/repository-boundary.md)。

**NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED**

当前为 `0.1.0.dev0` 首个开源研究软件测试版（开发预发布）。接口和结果格式可能继续变化。
软件验收覆盖独立安装、四模型、因子与 RankIC、统计推断、回测、CLI 和合成 Demo。
软件安装与合成研究不授予正式金融资格，也不保证投资收益；PIT/HFQ 尚未正式认证。
原 Qbot/quant-tv 固定基线、版权声明、旧 Golden 和历史收据均保留可追溯映射。

## 安装与快速开始

使用标准64位 Python 3.14；Python 3.13作为兼容环境：

```bash
python -m venv .venv
# 激活环境：Windows PowerShell 使用 .venv\Scripts\Activate.ps1；POSIX 使用 . .venv/bin/activate
python -m pip install ".[research]"
python -m pip check
factorlab --help
factorlab demo --output results/synthetic-first-run
```

按用途选择安装；完整研究锁不是控制台或执行端的最低依赖：

| 用途 | 安装入口 |
| --- | --- |
| 基础包与只读本地控制台 | `python -m pip install .` |
| 四模型合成研究 | `python -m pip install ".[research]"` |
| 面板估计与金融计量 | `python -m pip install ".[research-econometrics]"` |
| 神经模型 | `python -m pip install ".[research-neural]"` |
| 可选数据供应商 | `python -m pip install ".[suppliers]"` |
| 低资源交易执行 | 按[执行端说明](docs/execution-lightweight-install.md)选择市场 extra 与锁文件 |

完整研究环境可使用既有锁文件：`python -m pip install -r requirements/py314-core.txt && python -m pip install --no-deps .`。
执行端（低内存 Linux x64/ARM64 云主机）最小安装见 [执行端轻量化与跨架构安装说明](docs/execution-lightweight-install.md)，可选 `.[execution-binance]`、`.[execution-alpaca]`、`.[execution-tradfi]` 或 `.[execution-dual]`。

先激活所创建的虚拟环境，或使用环境内 python/factorlab 的完整路径。
Windows 的实际复现版本见 `requirements/py314-win64.lock.txt`；供应商依赖单独放在
`.[suppliers]`，开发依赖见 `requirements/dev.txt`。不需要旧 Qbot 的 PYTHONPATH 或完整依赖。

Demo 完全本地生成行情、历史股票池和状态；经14因子和 DatasetBuilder，运行 FactorScore、
Ridge、LightGBM、XGBoost，输出 Fast/Execution 回测、统计、图表、报告与哈希清单。
所有输出标记 `SYNTHETIC / SOFTWARE_ONLY / NOT FINANCIAL EVIDENCE`。

## 本地研究控制台

安装后在任意目录运行 `python -m factorlab.console`，
打开 <http://127.0.0.1:8765> 浏览明确标记的独立合成示例。具体研究通过 `--config PATH` 接入外部配置，项目投影与历史结果由 FactorLab-Research 管理。
只读、离线、无前端构建；配置与安全边界见[启动说明](docs/user/research-console.md)。

## 文档与证据

[文档入口](docs/README.md) 汇集使用指南、架构、研究方法、策略、部署与恢复。
[历史证据索引](docs/validation/history/README.md) 提供来源提交、原始载荷及恢复命令。

当前实现与接口以源码及对应领域文档为准；用户操作从指南开始，研究配置从研究工作流开始。
新增全轨迹、逐笔成交、大型中间表和调试日志写入已忽略的 `results/<study>/`，不复制整套运行目录到文档树。

## 研究边界

真实数据必须独立证明 RAW、ADJUSTMENT、STATUS、PIT、SOURCE_BINDING、FORMAL。
当前迁移的独立信任根尚未审查，正式消费者有额外拒绝门禁。不得用当前成分回填历史，
不得从文件存在、自报 PASS、合成测试或新 SHA 推导金融认证。

市场结构项目位于 FactorLab-Research：32项合同中仅14项有合成实现，其余18项保持 CONTRACT_ONLY；
原始报告与历史验收证据通过[归档索引及固定提交](docs/validation/history/README.md)恢复，不要求常驻当前工作树。
仓库职责和复现入口见[科研资产边界](docs/research/repository-boundary.md)。
日线执行模型包含 T+1、整手、停牌、涨跌停、现金和费用近似，不能重现真实盘口。旧模型 pickle
绑定旧模块名；新版本须重新训练并生成新身份清单，不能冒用旧收据。

软件按 [LICENSE](LICENSE) 中的 MIT 许可证发布，保留上游版权声明
Copyright (c) 2022 UFund-Me；研究代码的贡献与迁移来源见 [NOTICE](NOTICE)。
上游原文档存在 GPLv3/CC BY-NC-SA 声明差异，这些原文档未进入本候选的 wheel/sdist；
历史许可证复核结论仅适用于报告中列明哈希的 wheel/sdist，不自动覆盖当前新增源码、fixture 或新制品。
当前分发范围与待构建制品的许可核验见 [R03 许可增补](docs/validation/audit-r03/LICENSE_SCOPE_ADDENDUM.md)。
外部依赖保留各自许可证；单独安装依赖不等同将其源码、原生库或工具链打包分发。
