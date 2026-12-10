# FactorLab 文档

## 安装与使用

- [使用指南](user/GUIDE.md) 包含安装、Windows/Linux、四模型教程、数据 Schema、自定义因子及结果解释。
- [本地研究控制台](user/research-console.md) 浏览已有实验、策略结果和证据状态。
- [轻量执行端安装](execution-lightweight-install.md) 说明 Linux x64/ARM64 依赖和安装方式。

## 架构

- [研究流水线](research-pipeline.md)、[实验追踪](experiment-tracker.md) 与 [组合优化器](portfolio_optimizer.md) 说明研究 API、运行身份和组合构建。
- [因子注册](architecture/factor_registry_v2.md)、[模型工厂](architecture/model_factory_v2.md)、[因子规模化计算](architecture/scalable_factor_computation.md) 和 [计算后端](architecture/compute_backend_v1.md) 说明共享研究组件。
- [交易核心](trading-core.md) 与 [策略管理 V2](strategy-management-v2.md) 说明执行、账本和策略包之间的接口。

## 研究方法与数据

- [科研仓库职责与安装边界](research/repository-boundary.md) 区分公共编排、具体项目及原提交复现，提供迁移路径索引。
- [离线研究工作流](RESEARCH_WORKFLOW.md) 说明实验配置、完整性检查、本地重放及策略包交接。
- [数据治理](data/DATA_GOVERNANCE.md)、[资产清单](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/data/DATA_ASSET_INVENTORY.md) 与 [真实数据资格](research/empirical-data-qualification.md) 说明来源覆盖及用途边界。
- [网格资金费与执行实证](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/research/grid-funding-execution-evidence.md)、[Monte Carlo 金融证据](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/research/monte-carlo-financial-evidence.md) 与 [预测市场研究](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/research/prediction/pm-03/REPORT.md) 提供已发表的结果和复现身份。

## 策略

- [自定义策略](strategies/CUSTOM.md) 与 [外部 V2 策略](strategies/EXTERNAL_V2.md) 说明扩展接口。
- [双均线](strategies/DUAL_MA.md) 附有 [2018 年真实数据报告](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/strategies/DUAL_MA_2018_DATA_STATUS.md)。
- [配对交易](strategies/PAIRS_TRADING.md) 说明协整检验、样本隔离和双腿模拟。

## 部署与恢复

- [Binance Demo 云运行](binance-demo-cloud-runtime.md)、[策略部署](binance-demo-strategy-deployment.md) 与 [灾难恢复](binance-demo-disaster-recovery.md)。
- [Alpaca Paper 云运行与恢复](alpaca-paper-cloud-runtime.md)。
- [应用健康状态发布](application-health-publication.md)。

## 验收与历史

- [本地软件验证与历史验证分层](ci/VALIDATION_LAYERS.md)、[贡献指南](../CONTRIBUTING.md) 与 [安全与准入边界](../SECURITY.md)。
- [发布说明](../RELEASE_NOTES.md) 与 [历史证据索引及恢复](validation/history/README.md)。
