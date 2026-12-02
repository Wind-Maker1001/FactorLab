# P17-03：周期维护与工件更新验证

## 当前执行状态

2026-12 真实维护验收完成。首交易日收盘后九份 Yahoo 数据完成采集、冻结和共享 Ridge 训练，V179/V182 两个 USD 50 原实例通过现有 owner 完成兼容激活。switch 7 / 8 均返回 `SUCCEEDED / ACTIVATED`，活动包与本次发布包一致；维护库七个节点均为 `SUCCEEDED`。

维护控制层沿用 Research Runner 的隔离执行与 Tracker 收据，通过持久化周期身份和计算身份分别去重。待输入与执行失败分开处理；独立就绪任务在声明资源预算内并行。现有 V2 `artifact_refresh` 是实例更新的唯一入口，不重置账户或账本。

## 真实消费者

V179/V182 使用同一训练工件，保留八证券、`^SP500TR`、508 交易日窗口、5 交易日标签与 Ridge alpha=80。2026-12 工件必须在当月首个合法交易日收盘且完整输入到达后生成；不能以截至 11 月的数据代替。

维护前实际绑定已核对：`P10-12-V179` / `P10-12-V182` 保留各 USD 50 原资金槽，active/stable 包分别为 `a61f6938cdb1225302e072424e23ce271b0d54aa7ba70a32442f4d046da86a6d` / `125dcb6414ad6b2e5e9d3e6eb0dfb3af17b3e1655b01b6ba0a9f464e6371d2c1`，决策水位均为 `0`。共用原工件 `644397bc065149d508f8a2d56d6b2f6870ec553e1b4acebd1e12cb237e81e042`，覆盖截至 2026-11-23，没有 12 月模型。

研究执行使用 CPython 3.13.9 / scikit-learn 1.7.2。已完成一次源码稳定后的定向回归：129 passed（115.52s），覆盖研究执行、维护、原 V179/V182 运行时和部署。此前测试期间并发编辑源文件导致 runtime identity 改变，停止编辑后相同保护检查通过，未放宽运行时身份合同。

新增月度行情已接入原研究 Yahoo 调整口径自动追加，保留原冻结历史、原始响应和取得时间，重叠调整比例不一致或缺失交易日时停止。加入采集及恢复测试后的定向回归为 135 passed（123.29s）。轻量 SSH owner helper 已部署，实际查询返回原 V179 活动包；没有部署新交易 runtime 或重启 owner。

研究端已注册 `FactorLab-P17-03-Maintenance` 持久任务（每 7 分钟，IgnoreNew、StartWhenAvailable）；实际首次 tick 在首交易日收盘前未产生训练任务。

已安装 wheel 的实测发现旧 Runner 环境检查对所有 CPU 任务也要求 NVIDIA benchmark 依赖，导致 Ridge worker 在训练前拒绝。已改为按 Ridge 实际所需依赖检查，保留原 benchmark 检查；不安装无关 GPU 工具绕过。相关定向测试 74 passed。修正后的 commit-pinned wheel `4a2a75ed9b0e1bc1fda78098a94b79372d38f05c` 已在隔离安装环境完成实际 Runner 训练，worker exit_code=0、state=SUCCEEDED（3.07s），Tracker 保留 start/terminal 与产物收据。179 个月重算结果通过原 `verify_ridge_artifact_compatibility`；历史系数约 1e-16 级浮点差异由既有数值兼容合同处理，不增加逐字相等限制。

已观察常驻任务实际执行 LastTaskResult=0，下一次触发正常登记；这不是 12 月训练成功的证据。

## 2026-12-01 收盘后真实维护结果

本次维护使用已安装固定 wheel、持久库 `maintenance.sqlite`、Yahoo 原始研究来源及真实 2026-12-01 收盘后的九份数据；没有使用 fixture 替代当月数据，也没有重写 11 月冻结历史或重置账本。

- `ridge_yahoo_snapshot`：`SUCCEEDED`。九份输入（AAPL、BA、C、GE、JPM、QQQ、SNDK、TQQQ、^SP500TR）全部取得并写入 2026-12 snapshot，`knowledge_cutoff=2026-12-01T21:00:23.531982Z`；收据保留原始 Yahoo 响应、取得时间和每份输入哈希。
- 12 月训练：`SUCCEEDED`，目标月 `2026-12`、截止 `2026-12-01`，commit `02e409051a6f80d2ba5d6750c1369b089ad24215`，使用八证券及 ^SP500TR，未省略 SNDK。训练和固定 wheel Runner 的既有 Ridge、179 月历史兼容检查均通过。
- V179/V182：两份 USD 50 原实例包均生成并使用同一训练工件 `baf1e6d9...e779b`；V179 package `35a97f...aa8f`、V182 package `71d2dd...c5b7` 的本地归档和收据均存在。原包归档保留，活动版本按原 `artifact_refresh` 合同切换。
- 部署故障与恢复：原维护记录中两个 `ridge_deployment` 节点为 `BLOCKED`。V179 的 SSH `chmod` handoff 超时；V182 helper 返回 exit status 1。实际重新取得的 stderr 表明两个归档均因 `PermissionError` 无法读取：上传目录的父目录权限为 `0750`，部署 owner 无法穿越。修复为独立临时交接目录，未放宽原 home 权限；沿用相同 operation 和现有 SSH helper，两个归档通过原兼容校验并提交至 `DeploymentStore.request`，switch 分别为 7 / 8。原常驻 owner 随后完成两个切换；权威 helper 收据均为 `SUCCEEDED / ACTIVATED`，V179 active 为 `35a97f8950ae7b8b813ee47d49e07240f0cb0991a4c99a2f8ca8b07ad763aa8f`，V182 active 为 `71d2dd9b25317e28d0b9d04d860ca3455d4abcd38d157932dd55d7711cd2c5b7`。未重启 owner、重置账本或引入新 controller。

依据再次取得的权威激活收据，同步维护库两个 deployment job/node 为 `SUCCEEDED`，保留原 attempts，并在私有恢复收据中保留原失败状态与原因；七个节点全部成功。事件等待脚本曾误查 legacy `switches` 表，超时输出 ABSENT；该输出不作为实例结论，最终结果来自现有 helper 的实例作用域查询。具体连接配置只保留在私有配置与收据中。

已有维护、研究执行、原 V179/V182 runtime、部署合同及安装 Runner 定向回归共 135 项通过；本次状态读取未改变这些结果。

真实维护与兼容激活验收已完成，PR：https://github.com/Wind-Maker1001/FactorLab/pull/321。不自动合并。
