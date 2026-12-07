# 能力与集成矩阵

本轮初始安装提交为 `fbf87018675feabdaa1d480bab740a20edc8cd5c`。历史数值验收仅沿用原提交，最终修复后的覆盖另记录于安装报告。

| 能力 | 本轮实际集成 | 复用证据与资格边界 |
| --- | --- | --- |
| P22-01 StrategyPackage V2 | 安装态 package preparation → runtime-bound loading → Runner → Tracker → checkpoint；预测时点用例通过 | 原通用回放合同及原市场研究；工程执行不提升历史数据资格 |
| P22-02 普通 Python 组件与独立变体 | 同源码两个有效参数配置、双 worker 独立运行及检查点；无效第三候选保留；P19 SearchEvidence 消费完整尝试集 | 24 历史有效变体、25 声明尝试、1950 评价会话沿用原提交；完整家族 DSR/PBO 不可计算 |
| P22-03 金融计量 | 正式 financial_econometrics 入口完成真实冻结面板 OLS/HAC 与滚动任务；与信用/固收共享 Runner、Tracker | WLS、Fama–MacBeth、面板、事件及多重检验沿用原适用数值/研究证据；本轮不强行在同一市场面板套用全部模型 |
| P22-04 信用 | 正式 credit_risk 完成真实队列审计、受控 Logistic、生存、评级、困境评分和组合预期损失 | 其他受控概率后端和工件验收沿用原证据；45 家历史候选无完整随访，真实 PD 不拟合；生存预测评价限制保留 |
| P22-05 固收 | 正式 fixed_income 完成受控票息/零息组合全重估、冲击及真实输入不足审计 | 原独立公式、有限差分及 QuantLib 对照不重复；真实市场曲线/合约仍 DATA_LIMITED |
| P22-06 CLI | 核心双解释器 capabilities；安装态 describe/validate/plan/local/status/results/result/compare/reproduce；数据发现及结构化查询用例 | 正比较沿用原明确资本/样本/成本协议的安装证据；身份不足拒绝比较，不补造字段 |
| P22-07 可选 MCP | 实际安装的 stdio 及共享服务用例通过，核心环境不依赖 MCP | 仍是实验接口；900/180 秒超时保留，不宣称完整 Agent 工作流或跨接口金融等价 |
| DataHub / 数据版本 | 安装态 DataHub、不可变版本与数据发现用例 | 金融资格不由当前可读取或新安装身份替代 |
| 因子 / Alpha Discovery | 安装态既有 alpha workflow | 不重跑 776 因子历史研究 |
| 模型生命周期 | 安装态实验生命周期、策略预测时点及受控信用训练 | 不重跑未受影响的模型市场研究，不用工程时钟生成真实成熟标签 |
| 回放 / 账户 / 资金 | 安装态策略 pipeline、组合会计、公共资本快照及 package 回放 | 独立策略账户不等于共享组合资本重放 |
| 蒙特卡洛 / 参数统计 | 有界零波动模拟、紧凑 Tracker 记录、参数稳健性用例 | 不重跑大规模模拟；失败候选保持统计分母 |
| Binance / Alpaca / TradFi | 离线成交闭环、执行及 dispatch 用例 | 不连接真实交易，不改变云端部署 |
| 持久化 / 备份 / 恢复 | 安装态灾难恢复、异地备份及生命周期 checkpoint 用例 | 既有模拟盘运行及恢复合同不变 |

初始系统冒烟 236 项、策略与共享服务 15 项、模拟/稳健性/查询补充 54 项全部通过。它们覆盖正式模块的代表调用链，不替代全面源码审查。

集中修复另覆盖 dataset/model 金融准入、batch/feedback 持有尾部与复权风险、回放 benchmark/turnover、总损失回撤、日期对齐 information ratio、CSV 分块筛选、不同标的权重比较、日历修订缓存失效、挂单预留/卖空资格、官方成交时间的资金费归属，以及首任务运行期间状态查询。部署脚本只进行离线命令、版本身份及连续升级迁移合同回归，不执行部署。修复期源码回归不混入初始 Wheel 安装结果；最终固定提交的安装覆盖以 `INSTALLED_ACCEPTANCE.md` 为准。
