# AUDIT-03-FINAL 联合验收

## 基线与合并

验收基线：`0ed83d86e5333c34262d041d1be2ac737e2a1ed9`。以下四个合并提交均为该基线祖先：

| 修复 | PR | 合并提交 |
| --- | --- | --- |
| A03-R01 | #424 | `856b870308de19b448c22404d3ffec75221a9b5d` |
| A03-R02 | #423 | `1086fff000e6433f98c547c5235dbf02597590fb` |
| A03-R04 | #425 | `f3099bc9857e45847c9ae219302f9d792d1d9611` |
| A03-R03 | #426 | `0ed83d86e5333c34262d041d1be2ac737e2a1ed9` |

## 默认离线测试与复验

默认选择未作调整，使用两个 xdist worker、`loadscope`，BLAS 线程数均为 1。完整运行得到 **14,454 passed / 51 failed / 36 skipped / 0 errors**，共 14,541 个唯一节点，耗时 **2,871.59 秒（47 分 51.59 秒）**。

该轮 Python 为 3.14.0，但继承环境实际使用 pytest 9.2.0，而非锁定的 8.4.2；跨虚拟环境 `.pth` 还导致隔离子进程导入旧安装包、worker 文件访问保护拒绝跨前缀依赖。完整运行因此不是合格的干净通过结果。随后构建独立前缀，修正 pytest 8.4.2、pywin32，并补齐 z3、skfolio；没有放宽 worker 隔离保护，没有再次运行无关全套。

复验安装了基线的普通 provenance wheel；对本轮修改的两个源码模块同步安装副本，使 `-I` 子进程也执行修正后的候选代码。这些结果对应基线加未提交修正，不等同于新的已提交 wheel。

证据位于验收工作区相邻的 `_runtimes/`，前缀为 `audit-03-final-`：

| JUnit 文件后缀 | Passed | Failed | Skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: |
| `default.xml` | 14,454 | 51 | 36 | 2,871.59 s |
| `retest-v3.xml` | 45 | 5 | 0 | 153.361 s |
| `affected.xml` | 57 | 0 | 0 | 20.566 s |
| `last-fixes.xml` | 27 | 1 | 0 | 91.911 s |
| `mcp-runner.xml` | 92 | 0 | 0 | 8.703 s |
| `mcp-no-write.xml` | 1 | 0 | 0 | 见该文件 |

以上批次有重叠，不相加为全套通过数。按唯一节点覆盖，原始 51 个失败均已有通过复验。月度模型刷新用例曾在组合运行中停留于 SWITCHING；随后单节点 1 passed（40.17 秒），整文件 5 passed（118.37 秒），未改切换逻辑或放宽断言。原失败数据库中 switch 保持 REQUESTED、reason=NULL，事件只有 REQUESTED；这与 controller 未获得非阻塞锁的早退路径相容，但没有锁持有者证据，不能认定已确认外部锁竞争。TODO：定位该一次性 SWITCHING 失败的确定根因；目前保留为验收稳定性遗留项，不以重跑通过抹除。

原始 36 个跳过包括 11 个安装 wheel 条件、4 个 skfolio 条件及 21 个平台/显式 opt-in 条件。skfolio 的 4 个节点已在 affected 批次通过；安装条件相关三文件补验为 21 passed / 11 skipped，7.05 秒（`installed.xml`）；11 项仍要求 commit-pinned installed research wheel，当前候选安装不满足该条件。平台与显式 opt-in 不改变默认离线测试边界。

## 五项 P2 结论

| 原始问题 | 修复与回归证据 | 判断 |
| --- | --- | --- |
| F001 单证券最小数量及步长 | `backtest/target.py` 与 `execution.py` 统一规则优先级和买入可负担数量；`test_target_quantity_rules.py` 覆盖市场格点、显式 board lot、持有退出、策略和基准。正式 target-weight/TopK 契约不变。 | 原始问题已修复。 |
| F002 缺失日历槽与 fold HAC | `metrics/robustness.py` 保留槽位、以有效观测数平方作分母，协方差不跨连续段；研究汇总按 fold/date 对齐。`test_calendar_hac.py` 使用独立双循环 oracle，覆盖非对称缺失与跨 fold 重复日期；原始七槽 SE 为 0.09880235200593546。 | 原始问题已修复。 |
| F003 Alpaca retained-history 成本 | 交叠窗口、固定预算历史 sweep、独立持久检查点、原订单身份恢复及紧凑生命周期投影；共享恢复顺序、部分/迟到成交、公司行动、重启与事务中断保留回归证据。性能边界见下文。 | 原始增量恢复路径成立；不能外推所有执行配置成本均有界。 |
| F004 换手率口径 | replay 明确为买卖合计/前期 NAV；funding 明确为买卖合计/初始资本。独立分母与零成交测试覆盖，两者不混用。 | 原始问题已修复。 |
| F005 Dataset Registry 示例 | 示例显式传入 `DiscoveryConfig`；四模型训练及 walk-forward 集成测试覆盖示例消费路径。 | 原始问题已修复。 |

## 联合路径修正

本轮发现并最小修正：Alpaca 测试 adapter 缺失真实接口的 `store`；模拟 filled order 缺失 `submitted_at`；未完成账户对账时应先拒绝 direct reservation 的断言。保留取消确认、敞口和下单身份约束，不削弱生产校验。

元数据入口的顶层 pandas 导入移至实际数据操作，恢复轻量导入契约。Runner 在读取缺失 manifest 前曾初始化 recovery 依赖并创建输出目录；现在先解析输入一次，再进入所有权和执行流程。MCP 缺失输入回归验证错误路径及输出目录不存在，MCP/Runner 92 项相关测试通过。未增加超时兜底、重试或锁协议。

## #426 的性能边界

现有 `a03-r03/execution-cycle-final.json` 测得：2k/20k/100k 历史下，实际 WeeklyExecution COMPLETE、非决策窗口的普通执行周期 wall 中位数为 151.6/144.0/139.5 ms，CPU 为 12.8/11.3/9.9 ms，每轮 26 次 JSON 解码。这支持已测普通静止路径不随保留历史线性退化，不代表活跃下单或所有风险配置。

Supervisor 默认每 15 秒 poll。空资本命令队列立即返回，每 tick 最多处理一个命令，因此 populated capital/risk/lifecycle 在 100k 历史的 19.759 秒不能直接当成每个 tick 固定成本。但配置 `equity_margin` 后，`enforce_portfolio_risk → observe → owner_economic_nav → cash` 会在每 tick 为配置 owner 重放历史，即使没有新信号或管理命令。配置为空时该循环不执行；周度准备、分配和买入可负担性等事件也可能进入历史 reducer。

显式 DR 保留完整历史校验；已有 2k/20k/100k wall 样本为 0.417/3.916/20.204 秒。历史规模相关的 DR 本身不是普通增量路径回归。样本 RSS 165/283/759 MB 包含合成 broker 历史，不能据此认定 2 vCPU、1 GiB 生产容量或余量。

TODO：沿用 A03-R03 已记录的现金/风险 reducer 历史成本后续事项；不在本次验收扩大优化范围。尤其不能把配置相关的每 tick 风险重放归为仅管理或 DR 路径。

## AUDIT-03-CLOSE 定向整改

整改分支 `audit-03-close` 从原验收工作树建立，现有六个文件修正与证据均保留。取得最新 origin/main 后，无新增主线提交需要整合。

### 51 个原失败节点

`test-triage.json` 逐项保存完整 nodeid、根因分类、修正和最后有效定向证据：38 项环境因素（14 项缺 z3、23 项跨前缀 worker 导入拒绝、1 项旧安装包 CLI 参数不匹配）；7 项夹具/契约（6 项 adapter.store、1 项未对账时优先拒绝）；1 项 metadata 顶层 pandas 源码问题；1 项 MCP 旧安装包差异及后续暴露的 Runner 输入副作用问题；4 项子进程启动/任务失败在环境替换后通过，但原始 JUnit 未保留具体 child 异常，不能宣称其细粒度根因已确认。该四项为 pilot 锁子进程未就绪及三个 Monte Carlo 子进程用例，其临时目录现已不存在。

后续环境纠正后另外暴露四个 runtime 节点的 HTTP fixture 缺失 submitted_at，已补齐真实字段；初始激活一次性停滞单独记录如下。所有 51 项都有定向通过证据，不代表已合并或干净全套通过。现有修正没有诊断 hook、等待扩展、弱化断言或跳过。

### 初始激活组合异常

原 last-fixes 日志的 gw1 依次运行 runtime 文件五项，gw0 先运行 data_versions 19 项、再运行 query_cli 4 项，monthly 用例开始前 gw0 已结束。原数据库仅有 `init-v179-sep`，V179 active=NULL、switch=REQUESTED、reason=NULL、事件只有 REQUESTED，activation callback 为空。因此异常发生于首次包激活，不是后续月度刷新或 rollback 阶段。

本轮保持原三个文件、Python 3.14.0 / pytest 8.4.2 / xdist 3.8.0、两个 worker 和 loadscope，使用新独立 basetemp 执行一次组合还原：**28 passed，118.39 秒**。实际 worker 文件分组和文件内顺序与原记录相符。产物为 `_runtimes/audit-03-close-combination-1.log` 和 `.xml`。完整原 shell argv 未保存在旧日志，不能宣称逐字恢复原命令。

不同测试的 resolved DB path 和锁路径隔离；原失败没有锁持有者/获取失败证据。REQUESTED 未推进还可能涉及 controller 的其他早退分支，仅凭 reason=NULL 不足以归因为锁。此次未复现，不修改锁、六次 tick、超时或断言，也不继续重复相同组合。残余风险为一次未确定原因的初始激活停滞；最终默认套件仍须覆盖该路径。

### equity_margin 现金读取

已核实 snapshot-only 累计 notional 修正属于现有接受路径：零新增成交量仍可更新 `filled_notional`，而 lifecycle reducer 跳过零数量增量。直接替换为 lifecycle execution_cash 不等价。现已沿用持久化增量投影与事务模式，以源订单/公司行动的逐项现金贡献汇总保持现有经济口径。触发器覆盖源记录增删改及 plan 归属变更，包括直接 SQL reducer/迁移写入；首次初始化回填，后续每批最多处理 100 个 dirty key，稳定读取不解码历史 payload。资本贡献实时查询，买单预留仅走 active orders，风险 marks/NAV 不缓存。进度和贡献与源写入保持同事务；差额与抵消采用 exact_sum/copy_negate，覆盖低 Decimal precision 下的高位金额修正。

现金投影、生命周期报告、equity_margin、迟到融资、风险 NAV、capital migration/zero-quantity/shared accounting/funding 定向组 **76 passed，13.09 秒**。新增独立现金断言覆盖买卖、费用、零新增成交 notional 修正、公司行动 REPLACE、归属迁移/删除、事务回滚、关闭重开和稳定周期禁止历史 JSON；这些是重叠定向回归，不与原全套计数相加。新增并发首次构建测试在全新前缀通过。正式候选 wheel 的三文件 installed-runner 补验 **32 passed，132.60 秒**，包含此前因 commit-pinned 条件跳过的 11 项，不再覆盖 installed 源码。

首轮真实 equity_margin 规模测量已完成，所有风险入口与经济断言通过。每个规模独立进程，2 logical CPU affinity、Windows Job 1 GiB private-commit 上限；这不是实际 Azure VM。稳定完整 poll 中位 wall：baseline 2k/20k/100k 为 0.110/0.431/1.863 秒，candidate 为 0.081/0.143/0.381 秒；JSON 解码从 2025/20025/100025 降至固定 25，返回行约 341 固定。但 SQL VM 为 25,900/205,900/1,005,900，仍有历史规模增长。EXPLAIN 和独立 VM 计数已确认是本轮新增的单列 plan 索引诱导既有 active_orders 查询按 plan 扫描 closed orders 后筛 active；2k closed orders 单查询 10,023 VM，而已有 partial active 索引为 21 VM。已改为复合索引 `(plan,active)`，EXPLAIN 确认同时约束 plan 和 active；新增真实 active_orders 查询回归在 4,000 closed + 1 active 下少于 100 VM，相关十文件 78 passed（29.29 秒）。修正后的三个规模完整周期结果见下表。原始六份 `equity-margin-{baseline,candidate}-{size}.json` 保留，不覆盖为后续结果。candidate 各进程生命周期峰值 RSS 为 127.4/201.5/545.9 MiB，包含播种和完整报告，稳态 RSS 约 124/130/133 MiB；不能将生命周期峰值称为阶段独立峰值。首次构建、两条 journal 追加、公司行动和重启场景分开记录；追加场景不是 broker HTTP 入站性能。必要的完整报告核验在稳定 poll 计时外。

复合索引候选重测（`equity-margin-candidate-v2-{size}.json`）均完成，风险入口及独立经济断言通过：

| retained history | 稳态 wall 中位 | CPU 中位 | JSON | 返回行中位 | VM 指令下界中位 | 稳态 RSS | 生命周期峰值 RSS |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2k | 71.52 ms | 15.63 ms | 25 | 341 | 5,600 | 123.9 MiB | 126.9 MiB |
| 20k | 73.34 ms | 31.25 ms | 25 | 341 | 5,700 | 130.4 MiB | 202.0 MiB |
| 100k | 77.14 ms | 15.63 ms | 25 | 341 | 5,700 | 131.5 MiB | 545.1 MiB |

两个 journal fill 追加后的完整 poll 为 84.17/86.37/89.96 ms，均为 29 次 JSON。这支持固定 owner、持仓和新增事件数下，稳定风险周期及该追加场景不随 closed history 线性增长。首次构建为 0.247/0.579/2.046 s；公司行动增量场景为 0.166/0.732/3.465 s、JSON 4,040/40,040/200,040；重启为 0.192/0.519/2.059 s、JSON 2,035/20,035/100,035。这些恢复/重建路径仍有历史成本，不归为稳定增量。全部进程在所述本地资源约束下完成；该证据不等同于 Azure VM 容量验证。

## 结项状态

五项原始 P2 的修复证据成立，原始失败节点均取得定向通过结果；但本轮不作“无保留联合验收通过”结论：完整默认运行受到环境污染，另有一次未确定根因的月度切换失败。结项判断为**保留项未清，不满足无保留结项**。后续若要求消除保留项，应先定位切换失败并在锁定、隔离环境取得可接受的默认套件证据，而不是继续重跑求绿或扩大功能开发。

AUDIT-03-CLOSE 当前已完成原失败逐节点归类、一次原组合还原及增量现金实现。修正已提交为 `f5e15134`，推送至 `audit-03-close`，Draft PR 为 [#427](https://github.com/Wind-Maker1001/FactorLab/pull/427)。限定范围复审覆盖现金投影、调用者、测试、性能及资源约束入口，无确认缺陷；真实 equity_margin 三规模测量已完成；首轮发现的新索引 planner 退化已修正，新增实际查询 VM 上界回归，复测稳态历史读量、JSON 与 VM 不再随 retained history 线性增长。新依赖前缀由仓库锁定要求与明确版本的可选依赖安装，`pip check` 通过；Python 3.14.0、pytest 8.4.2、xdist 3.8.0，用户 site 关闭，仅保留 setuptools/pywin32 正常 `.pth`，没有跨虚拟环境依赖注入。并发首次现金投影构建新增测试在该新前缀通过。

当前为已提交、已推送的 Draft PR，尚未合并；合并后的一次有效默认全套尚待执行，因此当前不能宣告最终结项。不部署或重启生产节点，不触碰生产交易状态；自动 CI 保持退役。不进行新一轮评分，也不启动 DOCS-CLEANUP 或其他后续专项。
