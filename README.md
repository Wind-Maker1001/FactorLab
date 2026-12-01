# FactorLab

开源、可审计、可复现的 A 股多因子研究与策略验证平台的研究软件测试版。
面向学生、教师和研究者，保留原14因子、四模型、统计推断、两级回测、自动因子发现、
市场结构和 Forward 软件合同。独立导入包为 `factorlab`，源码位于 `src/factorlab`。

**NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED**

当前为 `0.1.0.dev0` 首个开源研究软件测试版（开发预发布）。接口和结果格式可能继续变化。
软件验收覆盖独立安装、四模型、因子与 RankIC、统计推断、回测、CLI 和合成 Demo。
软件安装与合成研究不授予正式金融资格，也不保证投资收益；PIT/HFQ 尚未正式认证。
原 Qbot/quant-tv 固定基线、版权声明、旧 Golden 和历史收据均保留可追溯映射。

## 安装与快速开始

使用标准64位 Python 3.14；Python 3.13作为兼容环境：

```bash
python -m venv .venv
python -m pip install ".[research]"
python -m pip check
factorlab --help
factorlab demo --output results/synthetic-first-run
```

研究环境亦保持既有锁文件入口完全兼容：`python -m pip install -r requirements/py314-core.txt && python -m pip install --no-deps .`。
执行端（低内存 Linux x64/ARM64 云主机）最小安装见 [执行端轻量化与跨架构安装说明](docs/execution-lightweight-install.md)，可选 `.[execution-binance]`、`.[execution-alpaca]`、`.[execution-tradfi]` 或 `.[execution-dual]`。

先激活所创建的虚拟环境，或使用环境内 python/factorlab 的完整路径。
Windows 的实际复现版本见 `requirements/py314-win64.lock.txt`；供应商依赖单独放在
`.[suppliers]`，开发依赖见 `requirements/dev.txt`。不需要旧 Qbot 的 PYTHONPATH 或完整依赖。

Demo 完全本地生成行情、历史股票池和状态；经14因子和 DatasetBuilder，运行 FactorScore、
Ridge、LightGBM、XGBoost，输出 Fast/Execution 回测、统计、图表、报告与哈希清单。
所有输出标记 `SYNTHETIC / SOFTWARE_ONLY / NOT FINANCIAL EVIDENCE`。

## 本地研究控制台

在仓库根目录运行 `python -m factorlab.console --config configs/console/public-research.json`，
打开 <http://127.0.0.1:8765> 浏览已有研究、策略结果、数据质量和证据状态。
只读、离线、无前端构建；配置与安全边界见[启动说明](docs/user/research-console.md)。

## 文档与证据

* [统一离线研究配置、实验检查与本地重放](docs/RESEARCH_WORKFLOW.md)：自定义日线策略和多证券独立账户研究。
* [真实数据资格与经验结论](docs/research/empirical-data-qualification.md)：区分数据覆盖、工程验收和正式金融准入。
* [网格资金费与执行实证](docs/research/grid-funding-execution-evidence.md)、[Monte Carlo 金融证据](docs/research/monte-carlo-financial-evidence.md)：保留失败路径、统计限制和冻结配置定位；不是收益承诺。
* [独立双均线策略、目标仓位执行与合成回测](docs/strategies/DUAL_MA.md)、
  [中国石油2018年真实数据阻塞报告](docs/strategies/DUAL_MA_2018_DATA_STATUS.md)。
  无需训练模型；真实收益仍受原有准入及公司行为账本限制。
* [配对交易、协整检验与双腿软件模拟](docs/strategies/PAIRS_TRADING.md)：训练/验证/测试隔离与合成反例复现。
* [安装、Windows/Linux、四模型教程、数据 Schema、自定义因子与结果解释](docs/user/GUIDE.md)
* [贡献指南](CONTRIBUTING.md) 与 [安全与准入边界](SECURITY.md)
* [数据治理](docs/data/DATA_GOVERNANCE.md) 与 [数据资产](docs/data/DATA_ASSET_INVENTORY.md)：当前数据使用边界与来源职责。
* [验证分层](docs/ci/VALIDATION_LAYERS.md)：软件回归、冻结收据验证和金融实证的区别。
* 发布包内的 [Release Notes](RELEASE_NOTES.md) 说明软件范围、验证结果与限制。
* [历史原稿、载荷索引与恢复](docs/validation/history/README.md)：历史迁移计划、阶段验收与完整研究输出按来源提交定位，不作为当前规范。

当前实现与接口以源码及对应领域文档为准；用户操作从指南开始，研究配置从研究工作流开始。
新增全轨迹、逐笔成交、大型中间表和调试日志写入已忽略的 `results/<study>/`，不复制整套运行目录到文档树。

## 研究边界

真实数据必须独立证明 RAW、ADJUSTMENT、STATUS、PIT、SOURCE_BINDING、FORMAL。
当前迁移的独立信任根尚未审查，正式消费者有额外拒绝门禁。不得用当前成分回填历史，
不得从文件存在、自报 PASS、合成测试或新 SHA 推导金融认证。

市场结构32项合同中仅14项有合成实现，其余18项保持 CONTRACT_ONLY。日线执行模型
包含 T+1、整手、停牌、涨跌停、现金和费用近似，不能重现真实盘口。旧模型 pickle
绑定旧模块名；新版本须重新训练并生成新身份清单，不能冒用旧收据。

软件按 [LICENSE](LICENSE) 中的 MIT 许可证发布，保留上游版权声明
Copyright (c) 2022 UFund-Me；研究代码的贡献与迁移来源见 [NOTICE](NOTICE)。
上游原文档存在 GPLv3/CC BY-NC-SA 声明差异，这些原文档未进入本候选的 wheel/sdist；
本候选的具体代码与许可证复核未发现该差异导致的软件许可冲突。外部依赖保留各自许可证。
本次仅生成本地候选与审计资料，未创建远端 Release 或上传 PyPI
