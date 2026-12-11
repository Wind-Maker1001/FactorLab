# FactorLab 文档

本页是当前公共文档的主要导航。历史报告保留其来源提交和用途，不作为当前接口或部署状态定义。

## 安装与使用

- [安装选择](../README.md#安装与快速开始)：基础/控制台、四模型研究、计量、神经模型及数据供应商。
- [使用指南](user/GUIDE.md)：Windows/Linux、四模型教程、数据 Schema、自定义因子及结果解释。
- [本地研究控制台](user/research-console.md)：浏览已有实验、策略结果和证据状态。
- [轻量执行端安装](execution-lightweight-install.md)：Linux x64/ARM64 依赖、升级与共享主机资源设计条件。

## 公共架构与科研基础设施

- [研究流水线](research-pipeline.md)：Python 组合接口与公共数据→因子→模型→回测路径。
- [离线研究工作流](RESEARCH_WORKFLOW.md)：当前 CLI、Runner、Batch/Dispatch、任务输入与策略包交接；[已安装 workload 合同](research/installed-workloads.md)。
- [实验追踪](experiment-tracker.md)、[Catalog 与发现](research/research-catalog.md)、[周期维护](research/maintenance.md)：运行身份、恢复、查询及维护协议。
- [因子注册](architecture/factor_registry_v2.md)、[模型工厂](architecture/model_factory_v2.md)、[规模化因子计算](architecture/scalable_factor_computation.md)、[计算后端](architecture/compute_backend_v1.md)及[模型 GPU 合同](architecture/gpu_model_acceleration.md)。
- [组合优化](portfolio_optimizer.md)、[统计与回测使用](user/GUIDE.md)：组合风险、推断和执行近似；具体 API 以对应公开实现为准。
- [交易核心](trading-core.md)与[策略管理 V2](strategy-management-v2.md)：执行、账本、策略包和生命周期接口。
- [双仓库边界与待迁移内容](research/repository-boundary.md)：已完成科研资产治理与后续完整模型策略解耦的区别。

## 数据与金融资格

- [数据治理](data/DATA_GOVERNANCE.md)、[DataHub](data/DATAHUB.md)、[资产发现](data/ASSET_DISCOVERY.md)。
- [Alpaca 数据](data/ALPACA_MARKET_DATA.md)、[Binance Equity](data/BINANCE_EQUITY.md)、[CSMAR 本地研究](data/CSMAR_LOCAL_RESEARCH.md)。
- [真实数据资格](research/empirical-data-qualification.md)：软件复现、输入资格、可执行绩效与独立确认的区别；研究项目结果保持历史身份。

## 策略接口

- [自定义策略](strategies/CUSTOM.md)、[外部 V2](strategies/EXTERNAL_V2.md)、[私有信号](strategies/PRIVATE_SIGNALS.md)。
- [双均线](strategies/DUAL_MA.md)、[配对交易](strategies/PAIRS_TRADING.md)与[技术策略](strategies/TECHNICAL.md)仍绑定公共实现；具体参数与研究成果属于后续迁移范围，不表示已解耦。

## 部署与运维

- [执行端安装与资源约束](execution-lightweight-install.md)：2 vCPU / 1 GiB、Binance/Alpaca/公共组件长期并行及一分钟最短策略周期；实际 Azure 容量尚未认证。
- Binance：[云运行、状态根与所有权交接](binance-demo-cloud-runtime.md)、[代码及策略包发布](binance-demo-strategy-deployment.md)、[备份与灾难恢复](binance-demo-disaster-recovery.md)。
- Alpaca：[Paper 云运行与恢复](alpaca-paper-cloud-runtime.md)、[Paper 执行](alpaca-paper-execution.md)。
- 公共运维：[状态存储](deployment-state-storage.md)、[健康发布合同](application-health-publication.md)、[日志与告警治理](runtime-log-alert-governance.md)。
- [Binance TradFi](binance-tradfi-cloud.md)与[规则观察](binance-rule-observations.md)保留各自市场和观察边界。

## 验证、安全与历史

- [贡献指南](../CONTRIBUTING.md)、[本地验证分层](ci/VALIDATION_LAYERS.md)、[安全边界](../SECURITY.md)。自动 CI 已退役。
- [许可增补](validation/audit-r03/LICENSE_SCOPE_ADDENDUM.md)及[第三方归属](../NOTICE)：历史制品核验不自动批准新制品。
- [AUDIT-03 最终报告](validation/audit-03-final/REPORT.md)：`ACCEPTED_WITH_DOCUMENTED_LIMITATIONS`，分阶段证据，不是单次全套零失败。
- [发布说明](../RELEASE_NOTES.md)、[历史证据索引与恢复](validation/history/README.md)：审计原稿、冻结研究、负结果及恢复命令。历史资产清单、网格/Monte Carlo/预测市场报告由该索引定位，不与当前操作指南混排。
