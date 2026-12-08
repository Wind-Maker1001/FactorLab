# P23-R01 科研与生产运维联合验收

基线为 `9d5eb0852d8645d71fd5e7453adb844f08353f1a`（合并 #402–#405 后的 origin/main）。本轮只执行一项代表性科研工作流、一次生产只读工作流和安装态定向接口检查。

## 科研问题与冻结评价

问题：对 2026 年 10 月 BTCUSDT/ETHUSDT 已有小时价格收益流，现有风险配置方法相对等权的风险、尾部损失及资本调仓成本有何差异？这是一项无杠杆价格收益流的条件组合风险研究，不是新策略开发，也不代表 USD-M 合约账户的实际净收益。

固定数据版本为 `d24299b8dd75f0b731db8a20225d3aeee1089e9aa2230e7e82ea3c7017f8ef6a`，每标的 744 条小时收盘，形成 743 个共同收益区间。正式 `cross_strategy` 入口直接运行 equal、minimum_variance、risk_parity、hrp、cvar 五个既有方法；估计窗口 168 小时、24 小时调仓、95% 投资比例、初始资本 10,000 USDT、资本转移 L1 成本 5 bp。评价使用共同区间、小时 CVaR95、最大回撤、按 8,760 小时缩放的波动率，以及现有同步 stationary bootstrap（199 路径、平均块长 24、seed 2301）和四项 Holm 校正。

收益以相邻小时收盘之比计算，区间起点为前一收盘时刻，`available_at` 明确为区间结束；配置器只使用严格早于决策时刻的已结束收益。原始资产的 knowledge time 仅有事后 acquisition receipt，不能据此认证历史 PIT。研究资格保留为 `CONDITIONAL_HISTORICAL_PRICE_RETURN_SCENARIO_MODELED_AVAILABILITY_NO_FUNDING_NO_EXECUTION`。基础价格收益不含 underlying 交易手续费、funding、杠杆和保证金；5 bp 只作用于配置层资本转移。因此不将该场景称为可执行合约策略、独立样本外结果或金融准入。

### 发现与数据匹配

Research Catalog 实际查询了已有蒙特卡洛、组合风险报告、正式 Runner 记录及失败记录。P23-02 QQQ bootstrap、P21-02 V179/V182 风险配置和 P19 Grid 结果的标的、数据身份与本轮不同，不能作为本轮共同样本对照。P21-02 的冻结研究方法和负结果可用于避免重复问题，不复制为新的实验结论。

Asset Catalog 对 BTCUSDT、ETHUSDT、1h、2026-10-01 至 2026-11-01 右开窗口返回两个精确覆盖分区。旧分区没有 fields 声明，目录如实返回 `UNCONFIRMED`，不更改旧清单。执行准备通过既有 `read_partition` 的摘要校验读取这两个已匹配分区，检查实际列、正且有限的收盘以及完整共同小时网格；目录访问检查和实际读取证据分别记录。没有数据缺口，不调用增量供给。

原始行情不进入公开交付。必要复现输入由 [prepare_research.py](prepare_research.py) 从操作者指定的既有版本生成，分区摘要及派生输入身份记录在 `research-workflow.json`。

### 执行及发现

正式 validate 无诊断，plan 接受 CPU 放置；安装态 local 成功，批次耗时 8.825 秒，任务耗时 7.391 秒。声明内存 1 GiB，准入估计 595,696,448 字节；该平台没有运行时硬内存限额，不将声明误报为强制限制。没有使用生产节点或 Colab，新云端 CU 为 0。

五个方法均完成，共同评价窗口为 2026-10-08 02:00 UTC 至 2026-10-31 23:00 UTC，共 574 个小时区间。严格 availability 条件使首个可评价决策晚于单纯的 168 行切分。现有输出中的 `daily`、`mean_daily_net_difference` 在本研究实际指小时，波动率统一使用 8,760 小时年化。

| 方法 | 场景累计收益 | 年化波动率 | 最大回撤 | 小时 CVaR95 损失 | 资本转移成本 USDT |
|---|---:|---:|---:|---:|---:|
| equal | -9.1885% | 37.3998% | -11.1614% | 1.0040% | 5.1040 |
| minimum_variance | -6.5534% | 31.8031% | -9.1875% | 0.8284% | 5.5069 |
| risk_parity | -8.7772% | 36.2765% | -10.6623% | 0.9662% | 6.2552 |
| hrp | -8.3940% | 35.2848% | -10.1950% | 0.9352% | 7.5148 |
| cvar | -6.3832% | 31.6703% | -9.1875% | 0.8239% | 4.8056 |

相对 equal，四个方法的配对波动率差均为负，95% bootstrap 区间均不跨零，Holm p 均为 0.02；199 路径对应未校正 p 的最低分辨率为 0.005。小时平均净收益差的区间全部跨零，因此不主张收益优势。结论仅适用于这一冻结月份的条件价格收益场景。

原始 ExperimentTracker 保存 `btc-eth-october-risk`；Research Catalog 用 `p23-r01:btc-eth-october-risk` 唯一定位。最终显式注册的五个来源全部刷新成功，共九条记录。输入身份、共同样本摘要、评价身份及输出摘要保存在 `research-workflow.json`。较大的原始 study/report 保持引用，未突破 262,144 字节摘要边界，也未另建结果数据库。

与历史 `p21-runner:cross-strategy` 的正式 compare 返回不可比较，reuse 返回 `NOT_IDENTICAL`：历史合成输入与本轮没有共同样本及评价身份。有效经济比较发生于本轮五个共同样本方法之间。再次按完全相同 dataset 身份查询，找到本轮已有成功结果，没有再次执行研究；这是发现复用，不是补造缺失 provenance 后宣称完全相同执行。

## 生产只读工作流

当前观测、认证回执、逐对象水位、通知审计和既有恢复证据记录于 `operations-workflow.json`。监管组件的运行与 Binance、Alpaca、TradFi 应用健康分别评价。自然通知的 provider acceptance、发送操作成功及实际 Delivered 分别保留，不互相替代。

健康监管规划为 US$2.074984/月、US$24.899808/年，授权上限 US$2.50/月、US$30/年。学生额度、实际账单和规划费用分别记账。执行端 2 vCPU、1 GiB RAM、一分钟最短策略周期约束不变；科研在本地独立研究环境运行。

主节点容量、受保护 release、历史身份与根因、自然开市观察、Dot 证书续期及长期账单观察沿用既有运维交接，不重新作为本轮开发或验收门槛。

## 安装态接口与独立审查

固定基线 wheel 的 70 项定向安装态集成测试全部通过，耗时 12.28 秒，覆盖两个目录命名空间、带 store 身份的结果、正式 Runner、Dispatch 恢复及健康发布接口。另一个 Python 3.14 wheel-only 环境在没有数值依赖时通过七个轻量模块导入及两个目录 CLI 操作。详细环境与覆盖记录见 `interface-compatibility.json`。没有发现需要修改业务源码的集成缺陷。

最终独立审查记录见 `REVIEW.md`。

## 结论

`RESEARCH_WORKFLOW_VERIFIED`：已通过。正式执行、原始 Tracker、全局发现、共同样本比较及精确输入重复需求发现均已有实际证据。

`OPERATIONS_WORKFLOW_VERIFIED`：已通过。Dot 既有 Entra 证书身份在 14:19:43–14:20:46 UTC 完成认证读取，HTTP 全部 200，Request ID、ETag 和对象时间保存在随附原始脱敏回执。主、备节点样本读取年龄分别为 47.578 秒、22.851 秒，均小于 180 秒有效期；四条 Watcher 水位均与对应节点样本一致，Pending 为空。生产邮件前缀完整列出两个对象（一个预算控制对象、一个事件审计），无 continuation，全部 GET 成功。顺序读取不宣称原子快照。

Binance `SERVICE_UNAVAILABLE` 仍真实存在，由常态运维处理；这与 Publisher、Watcher、Outbox 监管链路正常工作分别评价。Alpaca 实际绑定输入健康，TradFi 为只读观察器。自然故障事件的 `provider_accepted=true`、`operation_succeeded=true`，状态为 `SEND_OPERATION_SUCCEEDED`；`delivery_confirmed=false`、收件人送达 `UNVERIFIED`，不记为 `DELIVERED`。本轮未触发通知、修改生产状态或扩大权限。

`P23_INTEGRATION_ACCEPTED`：已通过。独立审查结论为 ACCEPT，无需修正项；审查复用既有证据，没有重复实验或生产操作。三个结论分别记录于 `results.json`。本轮仅提交验收材料，不修改业务源码；独立 PR 不自动合并。P23-R01 到此结束，不新增工程任务，不启动 P24。
