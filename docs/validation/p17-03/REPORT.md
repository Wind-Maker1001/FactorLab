# P17-03：周期维护与工件更新验证

## 当前执行状态

通用维护合同、持久化依赖控制、注册 Ridge 研究执行、月度日历和原部署 owner 更新适配已接入。2026-12-01 15:42 UTC 实际云端服务为 active/running，NRestarts=0；首个 12 月交易日尚未收盘，12 月真实训练、发布和实例更新尚未执行。

维护控制层沿用 Research Runner 的隔离执行与 Tracker 收据，通过持久化周期身份和计算身份分别去重。待输入与执行失败分开处理；独立就绪任务在声明资源预算内并行。现有 V2 `artifact_refresh` 是实例更新的唯一入口，不重置账户或账本。

## 真实消费者

V179/V182 使用同一训练工件，保留八证券、`^SP500TR`、508 交易日窗口、5 交易日标签与 Ridge alpha=80。2026-12 工件必须在当月首个合法交易日收盘且完整输入到达后生成；不能以截至 11 月的数据代替。

实际绑定已核对：`P10-12-V179` / `P10-12-V182` 保留各 USD 50 原资金槽，active/stable 包分别为 `a61f6938cdb1225302e072424e23ce271b0d54aa7ba70a32442f4d046da86a6d` / `125dcb6414ad6b2e5e9d3e6eb0dfb3af17b3e1655b01b6ba0a9f464e6371d2c1`，决策水位均为 `0`。共用原工件 `644397bc065149d508f8a2d56d6b2f6870ec553e1b4acebd1e12cb237e81e042`，覆盖截至 2026-11-23，没有 12 月模型。

研究执行使用 CPython 3.13.9 / scikit-learn 1.7.2。已完成一次源码稳定后的定向回归：129 passed（115.52s），覆盖研究执行、维护、原 V179/V182 运行时和部署。此前测试期间并发编辑源文件导致 runtime identity 改变，停止编辑后相同保护检查通过，未放宽运行时身份合同。

新增月度行情已接入原研究 Yahoo 调整口径自动追加，保留原冻结历史、原始响应和取得时间，重叠调整比例不一致或缺失交易日时停止。加入采集及恢复测试后的定向回归为 135 passed（123.29s）。轻量 SSH owner helper 已部署，实际查询返回原 V179 活动包；没有部署新交易 runtime 或重启 owner。

研究端已注册 `FactorLab-P17-03-Maintenance` 持久任务（每 7 分钟，IgnoreNew、StartWhenAvailable）；实际首次 tick 在首交易日收盘前未产生训练任务。

已安装 wheel 的实测发现旧 Runner 环境检查对所有 CPU 任务也要求 NVIDIA benchmark 依赖，导致 Ridge worker 在训练前拒绝。已改为按 Ridge 实际所需依赖检查，保留原 benchmark 检查；不安装无关 GPU 工具绕过。相关定向测试 74 passed。修正后的 commit-pinned wheel `4a2a75ed9b0e1bc1fda78098a94b79372d38f05c` 已在隔离安装环境完成实际 Runner 训练，worker exit_code=0、state=SUCCEEDED（3.07s），Tracker 保留 start/terminal 与产物收据。179 个月重算结果通过原 `verify_ridge_artifact_compatibility`；历史系数约 1e-16 级浮点差异由既有数值兼容合同处理，不增加逐字相等限制。

已观察常驻任务实际执行 LastTaskResult=0，下一次触发正常登记；这不是 12 月训练成功的证据。

真实快照、训练任务、共享工件、包发布及实例切换结果待合法收盘及完整行情到达后记录。
