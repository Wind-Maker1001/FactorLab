# P23-03 全局科研资产发现与实验结果索引

基线：`1b452902`。范围是显式登记来源的科研结果发现、跨 Tracker 比较和证据驱动的历史复用评估。原始收据保持权威且只读，派生 SQLite 可重建；不维护原始数据资产目录，不执行历史金融研究或生产部署。

## 证据状态

已实现显式登记、只读来源投影、派生 SQLite、Store-qualified 查询、分页与覆盖状态、跨库比较和保守复用判定。源码目录回归 110 项通过；既有 Tracker/查询回归 49 项通过。固定提交 `b190977450108452f1e05b31140e5832f9098d30` 的 Wheel 在无数值科研可选依赖的 Python 3.14 核心环境中完成历史验收，安装态目录回归 111 项通过；Windows 别名针对性源码回归 9 项通过。

固定提交 `b190977450108452f1e05b31140e5832f9098d30` 的核心安装实际查询了 13 个 P19/P20/P21/P22 来源，210 条记录全部完成刷新：160 Run、4 报告、46 Maintenance 原生记录。20 组同名 Run 跨库身份分别保留；发现 1 个失败 Run 与 2 个自然前瞻 WAITING 状态。实际历史比较返回不可比较；工程夹具分别验证可比、不可比、单 Run 增量、失联保留和迁移恢复。

6 个负数指标是数值观测，不等同于无增量金融收益结论。明确的负结果/资格结论来自原有报告：P19 的 `NO_QUALIFIED_CANDIDATE`，以及 P20 的 `FINANCIAL_DATA_LIMITED`、标准因子维度增加未持续改善预测、组合模型并非单调更好。索引不将其升级为独立样本外证据。测量方法与结果见 [PERFORMANCE.md](PERFORMANCE.md)，重现命令见 [REPRODUCE.md](REPRODUCE.md)。

## P23-04 集成验证

集成提交 `0faf02b6ff60ead2aafc838bcdb0c44b243b9e9f` 合入最新 main，保留数据资产 `catalog register/refresh/rebuild/access/roots`、data/match 与 supply-plan/supply-execute；实验目录管理改为 `research-catalog configure/refresh/status/rebuild`。跨实验 results/result/compare/reproduce/reuse 继续使用 `--catalog`，按 action 选择各自数据库，不合并权威来源。

该提交固定 Wheel 的 Python 3.14 安装态联合回归 85 项通过（4.92 秒），覆盖两个管理命名空间、数据注册/匹配、受控传输的增量供给与 no-op、跨库查询、金融比较及保守复用。测试仅使用临时元数据和受控小型数据夹具，不执行已完成的金融研究。本次未重测或覆盖历史性能证据。源码联合回归 210 项通过（15.27 秒）。

## 接入来源

Tracker、历史报告与 Maintenance 前瞻记录保留各自原生身份。软件成功、金融资格、历史复用与自然时间成熟状态分别表达；缺失身份不补造。
