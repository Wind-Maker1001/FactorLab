# CI-01：CI 必要性审计与历史机制裁撤

审计日期：2026-12-02。基线：`f67751d2`（最新 origin/main 建树时）。

## 结论与实际裁撤

本次删除 **15 个 Python 文件、976 行、51,653 字节**：13 个已经完成使命的一次性迁移/证据生成入口、1 个被现行比较器替代的比较入口、1 个无调用者的旧锁观察器。删除测试文件/测试用例 **0/0**，删除运行中的 workflow/job/人工门禁 **0/0/0**。后者由 CI-06 负责，不能将交接建议算作已实现收益。没有改变 pytest 通过判定、历史失败矩阵、不可变 V1/V2 锚、财务检查或恢复契约。

这些删除对象在当前工作流、源码、测试、shell 入口和操作文档中没有执行消费者；旧比较器仅有的操作指引已改为现行 V2 入口。`extract.py` 与 `bind_git_blob_identities.py` 是封闭的两文件依赖，成对删除，不留下 import。所有被删文件的原文仍可在 Git 基线提交中取得。

**自动 CI job 耗时实际节省为 0 秒**：这些脚本原本就不在自动路径上。本包消除的是失效入口、重复实现、误用风险和全仓输入清单中的无用文件；不把维护性裁撤包装成分钟级提速。增量 runner 每轮前后各一次文件清单扫描，删除 15 个文件至多少做 30 次文件读取/哈希（共 103,306 字节，不含文件系统元数据），不是删除可信输入校验。其壁钟收益未计量。

处理标记：KEEP 保留独立契约；DELETE 删除；MERGE 并入已有等价执行；CONDITIONAL 仅在相关变更触发；PERIODIC 周期/显式诊断，不阻塞普通变更；OPTIMIZE 保留契约、减少重复工作。每项的“交接”表示未在本包修改。

## 删除清单与依据

下表均为已删除，原路径以基线提交为准。

| 原文件 | 原作用、原消费者 | 决定及依据 |
|---|---|---|
| tools/migration/capture_baseline.py | 固定 `D:\Code\FactorLab-extraction`、提交 `0ec7af5`，捕获另一本地仓库的源码与环境 | DELETE：无活动消费者；一次性提取前快照，不是当前仓库验收 |
| tools/migration/extract.py | 从上述固定仓库导出旧 qbot 命名空间、改写候选 README 和提取清单 | DELETE：只被下行 blob 绑定脚本 import；现仓已完成迁移，不应再提供初始化写入入口 |
| tools/migration/bind_git_blob_identities.py | import extract 的范围与旧提交，给已完成提取清单补充 raw blob 身份 | DELETE：无外部消费者；与 extract 成对退役；保留已记录身份，不重新生成 |
| tools/migration/rename_namespace.py | 移动 qbot 到 src/factorlab，批量重写导入和打包配置 | DELETE：无消费者；旧目录前置条件已不成立 |
| tools/migration/port_layout.py | 对早期源码逐字替换，复制资源并从 behavior_probe 生成 demo | DELETE：无消费者；当前 loader/CLI 已经过后续演化，不能作为重复迁移入口 |
| tools/migration/compare_core_ast.py | 从固定外部旧提交读取选定数学域，做导入改名后的 AST 对照 | DELETE：无消费者；是一次迁移的等价性观察，不能当作当前金融正确性判定 |
| tools/migration/compare_test_inventory.py | 比较固定 full-suite-r2 与 full314-final-r4，断言恰少 27 个历史节点 | DELETE：无消费者；固化单次实验差额；当前节点覆盖由现行执行清单检查 |
| tools/migration/finalize_validation.py | 汇总三个硬编码旧 job、旧 packaging/attack 轮次及 coverage | DELETE：无消费者；不能接受新 job，旧失败报告保留原状 |
| tools/migration/bind_final_head.py | 绑定同批旧 job 与无 remote 的干净本地 HEAD | DELETE：无消费者；对已有 origin 的当前仓库前提不成立；PR 身份由可信合并对象机制负责 |
| tools/migration/index_evidence.py | 遍历本地 migration/evidence、local-ci、local-artifacts 再哈希日志/产物 | DELETE：无消费者；重复建索引且依赖已退役本地目录，不参与现行证据消费 |
| tools/migration/summarize_evidence.py | 全量重新解析历史 JUnit、再建全量与 compact 两份汇总及环境文件 | DELETE：无消费者；历史一次性汇总，不为删除再造汇总器 |
| tools/migration/refresh_manifest.py | 重写迁移 candidate postimage，依赖私人隔离 notebook | DELETE：无消费者；迁移清单应作为历史观察，不因普通开发自动刷新 |
| tools/migration/verify_preservation.py | 重扫固定外部私人源码、旧工作区状态及迁移 Golden 映射 | DELETE：无消费者；原始提取过程的源仓保护，不是当前资金/因果性测试 |
| tools/ci/review_validation_boundary.py | legacy/current JUnit 与 186 条历史矩阵的旧独立比较；仅旧文档指引调用 | DELETE：现行 validation_v2 已在 Full 使用，增加原始覆盖/关键节点/真实执行输入约束，旧 CLI 无独立部署消费者 |
| tools/ci/lock_diagnostics.py | patch os.open/close/unlink 的旧 Python 观察器，执行并发预测与 pending-delete 演示 | DELETE：无活动调用；Full 同名 job 实际用 windows_lock_probe，不是此文件；保留原生探针、并发压力与故障注入，不再维护第二个观察入口 |

没有删除仅因“历史悠久”而被怀疑的测试，也没有为了统计测试删除量删掉独立的拒绝/恢复断言。

## 工作流、job、门禁的逐项决定

耗时为代表性 GitHub job 的 started_at 到 completed_at，不含排队；不是跨版本 A/B。矩阵耗时总和是 runner-seconds，不能等同 PR 关键路径收益。

### PR：factorlab-pr.yml

消费者：主分支规则集要求指定 App 发布的 `FactorLab trusted merge gate`。样本 [46700455699](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700455699) 的完成 job 耗时如下；尚未完成的 current 分片不估算最终耗时。

| Job/机制 | 作用与消费者 | 耗时 | 决定 |
|---|---|---:|---|
| risk | 从可信 base 计算范围、封存风险计划和 PR 身份；所有下游消费 | 67s | OPTIMIZE，CI-02：缩小真正控制面的 review 分类，不取消可信来源 |
| fast | 固定 core/cross-market/financial-gates/configuration/locking；merge-gate 必需 | 435s | MERGE，CI-02/03/06：消除固定套件内部及 Targeted/Current 的重复覆盖，不取消资金和风险断言 |
| targeted | 可信选择与执行清单；merge-gate 必需 | 245s，真实 failure | CONDITIONAL，CI-02/06：无额外目标时不要建立重依赖执行 job；已有覆盖必须有相同身份的可信证据，不能隐藏本次失败 |
| control-review | 环境人工审批，只有 risk.review=true 才必需 | job 3s，人工等待不包含在内 | CONDITIONAL，CI-02/06：只保护可信控制器部署；普通 Markdown/业务变更不应误分类 |
| current（两 Python、多分片） | 扩展全量软件执行；coverage 与 merge-gate 消费 | 样本未结束 | CONDITIONAL，CI-02/03：保留全量风险升级，避免同时再次执行已在 Fast/Targeted 可信覆盖的节点 |
| current-coverage | 聚合真实 started/completed/JUnit 集与身份；merge-gate 消费 | 样本未结束 | KEEP，CI-03：不能用文件存在或计划覆盖代替真实执行 |
| locking（Linux/Windows） | 原生并发/进程压力、故障注入；条件 merge-gate | 76s / 144s | CONDITIONAL，CI-02/06：锁/并发/持久化变更才扩展，普通业务不重复压力 |
| package | wheel/sdist、隔离安装、攻击归档与发布边界；条件 merge-gate | 452s | CONDITIONAL，CI-02/05/06：打包/资源/依赖边界变化才扩展；不要每个 job 再打包 |
| merge-gate | 无候选代码执行的 App status 发布；主分支规则集消费 | 依赖尚未完成 | KEEP：是自动可信结果发布，不是普通业务人工审批 |
| bootstrap push 分支 | `ci/fast-pr-full-validation` 的临时触发 | 未单独计量 | DELETE 交接 CI-06：目标 PR 触发已存在，不保留临时测量触发 |

### Full：factorlab-full.yml 与兼容入口

样本 [46430592487](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46430592487)，2026-11-30。Full 由周一周期、tag、手动和 workflow_call 触发，不是普通 PR 的另一个必需状态。

| Job/机制 | 实际消费者及独立价值 | 耗时 | 决定 |
|---|---|---:|---|
| package | release-gate；分发边界和真实安装与源码 pytest 不等价 | 534s | CONDITIONAL：软件发行保留；和已验证同一对象的 PR 打包复用需 CI-06 明确身份，不凭 head 名称跳过 |
| incremental/current 六分片 | current-coverage 与 release-gate；两 Python 兼容 | 1681/1199/1622/1555/1523s；另1分片1806s后cancelled | PERIODIC 全量兼容；CI-03 优化分片，CI-04 处理业务慢测，不重复 pytest 收集 |
| current-coverage | validation-v2-review/release-gate；真实分片集合 | 8s，failure | KEEP：失败/取消的分片不能聚合成通过 |
| lock-diagnostics | release-gate；固定 afac4f9、ed2b4c1 与当前各100轮，重复旧修复对照 | 180s，failure | DELETE 交接 CI-06：从自动 Full 和 release-gate needs 删除整项，不改为 continue-on-error；原生探针按需保留 |
| lock-acceptance-v2 | release-gate；当前代码的跨进程/线程与故障注入 | Windows141s / Linux102s | CONDITIONAL：相关改动必测，周期兜底；不以旧修复重放替代当前安全契约 |
| legacy/historical | V2 比较与 release-gate；原始186条50 FAIL/136 ERROR 的实况 | 176s，failure | PERIODIC 交接 CI-06：独立历史诊断，不作为软件发行的永久失败依赖；不删除历史断言、不改历史退出码 |
| validation-v2-review | release-gate；历史/当前对照与不可变覆盖基线 | 34s，failure | PERIODIC：与历史诊断一起显式执行；软件状态不声称历史认证；不解冻4157旧节点基线 |
| release-gate | Full 发行汇总 | 3s，failure | OPTIMIZE 交接 CI-06：区分软件发行必需结果与历史认证，不能将红色依赖简单当作成功 |
| factorlab.yml/full | 仅 workflow_dispatch 转调 factorlab-full.yml，无额外验证 | 无独立样本 | DELETE 交接 CI-06：用户可直接 dispatch Full；删除入口后处理文档与调用者 |

### Grid、Cloud Runtime、Disaster Recovery

| 工作流/job | 实际作用、消费者 | 实测 | 决定 |
|---|---|---:|---|
| grid-economics.yml/parity（两 OS） | native CPU 与 Paper 经济结果/边界；PR job/JUnit | Linux368s / Windows606s，[46700459088](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700459088) | CONDITIONAL：保留数值/资金等价；文件级套件也在 Current，CI-02/06 对齐触发和唯一执行，不另造“提速”判定 |
| demo-cloud-runtime.yml/offline（两 OS×两 Python） | 18个普通平台/持久化/部署测试文件；Linux另含真实systemd | Windows793/769s，Linux681/606s，总2849s，[46700459117](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700459117) | MERGE 交接 CI-03/04/06：普通pytest与Current/Targeted合并，系统验收独立，不整项取消 |
| offline/Linux真实systemd安装与验收 | 隔离安装、SIGTERM/SIGKILL、备份恢复、Execute环回；与mock/unit不同 | 安装39/32s、恢复11/11s、重启18/17s、Execute187/161s | CONDITIONAL：真实服务/权限/生命周期变更必须；第二Python移到周期兼容，由CI-06实施 |
| lightweight-mailbox（x64/ARM） | 两个最小虚拟环境间真实HTTP Observer/Execute；mailbox parity消费 | 44/38s | KEEP 条件触发：真实进程、最小依赖、架构兼容不能由单环境pytest代替 |
| lightweight-mailbox-parity | 两架构JSON逐字对照 | 9s | KEEP：两个输出的明确自动消费者，成本小 |
| runtime-reliability（x64/ARM） | 最小锁定双市场依赖中的快照/迁移/容量/灾难恢复及Linux cgroup | 281/362s | MERGE 重复普通测试到此特定环境；保留最小依赖与原生cgroup，不和通用core环境假等价 |
| runtime-reliability/backup_runtime | 代表规模配对快照测量；artifact供性能诊断 | 19/20s（含在上行） | PERIODIC：性能测量与金融恢复正确性拆开；CI-06编排，CI-04负载边界 |
| Cloud固定旧分支push | feat/p8-c01、ops/p8-c02旧开发分支 | 无独立样本 | DELETE 交接 CI-06：PR/dispatch已提供入口 |
| disaster-recovery.yml/x64 | 两市场恢复、offsite传输、ledger故障；产生实际SQLite tar | 128s，[46700459110](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46700459110) | MERGE 普通test_disaster_recovery与runtime-reliability重叠；保留故障和x64导出 |
| disaster-recovery.yml/arm64 | 原生ARM恢复上游实际x64 SQLite字节 | 20s | KEEP：跨架构可恢复性是独立契约，不是重复哈希或模拟断言 |

Cloud 普通 pytest 四份分别708/680/377/291s，总2056 runner-seconds；系统步骤总476s。建议把普通测试的重复执行移到唯一受信覆盖，并将第二 Python 的真实 systemd 移到周期任务。**2056s 是涉及重叠套件的成本上限，不是可以全部删除的收益**：OS、Python、最小依赖及真实系统覆盖不同。第二 Python systemd 的样本成本221s，可在相关 PR 上移出关键路径，前提是保留周期兼容执行。Grid 与 Current 的目标集合有交集，但 native编译环境仍须保留。

## 人工审批与外部合并规则

2026-12-02 只读读取 GitHub environments 与规则集：

- `ci-control-review` 有 required_reviewers；当前 workflow 已仅在 `risk.review=true` 时创建。待处理的是选择器的过宽 `CONTROL_ROOTS`，不是把所有业务变更一概描述成有审批。
- `ci-merge-publisher` 只有 branch policy，没有 required_reviewers。不要为“取消人工审批”删掉实际不存在的审批，或删掉受信状态发布。
- 活跃规则集 **26809886 / FactorLab Main Protection** 要求 PR，常规 required_approving_review_count=0，唯一 status 是 App integration **5670895** 的 `FactorLab trusted merge gate`，无 bypass actors；规则集还启用 require_extra_approval_for_unattributed_changes。传统 branch-protection API 的404不表示规则集不存在。
- `docs/ci/` 全目录被 `pr_risk.CONTROL_ROOTS` 视作控制变更，说明 Markdown 也可进入人工环境。CI-02 应按实际执行消费区分说明文档与矩阵/输入文件；CI-06保持真正控制器部署审批与无候选执行的App发布。外部环境/规则集未在本包修改。
- `validation_v2.py` 输出中的 `independent_human_review=PENDING`、`HISTORICAL_MIGRATION_APPROVAL=PENDING` 不参与 passed 表达式，不是一个实际人工阻塞job。它们是历史认证边界，不能为了提速把它们改成已批准。

## tools/ci：入口、消费者、必要性

除上文已删除两项外，逐文件决定如下。测试/执行耗时归属上文调用 job，不能将共享工具再加一次耗时。

| 文件 | 消费者/作用 | 决定 |
|---|---|---|
| integration_checks.py | Fast/Targeted/Current/Historical；真实pytest与receipt | OPTIMIZE，CI-03：suite去重、收集/输入扫描复用；不直接改本文件 |
| current_execution.py | 受信integration runner；先核验计划再载入candidate pytest | KEEP，CI-03所有权 |
| current_validation.py | current执行插件；历史分区与实际执行观察 | OPTIMIZE，CI-03：全量收集次数而非弱化覆盖 |
| validation_layers.py | current/targeted插件；精确历史partition | KEEP：明确拒绝新失败伪装成历史 |
| targeted_validation.py | 受信targeted runner与安全回归 | KEEP，CI-02：不能让候选数据自批通过 |
| sharding.py | 风险绑定、分区、聚合、V2真实集合 | OPTIMIZE，CI-03；不得只证明计划而不证明执行 |
| current_module_timings.json | sharding权重与来源回归 | OPTIMIZE，CI-03：历史权重应由近期有效观测更新，不额外做逐文件重复性能验收 |
| pr_risk.py | risk job、选择器契约测试 | OPTIMIZE，CI-02：变更命中、无目标跳过与人工审查边界 |
| pr_identity.py | 各PR执行job、sharding聚合 | KEEP：身份/计划摘要有明确安全消费者，不是可删装饰哈希 |
| pr_merge_ref.py | risk及执行job，重建固定base/head合并对象 | KEEP：不可用可变merge ref替代 |
| validation_v2.py | Full comparison与15项本次定向回归 | PERIODIC：保留唯一独立历史比较，不再并存旧比较器 |
| run_checks.py | 独立V1安全测试仍将其作为被保护控制文件；旧本地software/runtime/full入口无当前workflow调用 | CONDITIONAL：不推荐新任务使用；TODO由控制契约维护者在移除显式攻击目标后退役CLI，不在本包改tests/security所有权 |
| lock_acceptance.py | PR/Full，当前进程/线程压力及faults | CONDITIONAL：独立并发与失败关闭约束 |
| windows_lock_probe.py | Full固定三版本历史诊断job | PERIODIC：保留原生低层探针按需诊断，CI-06先删旧固定对照编排 |
| csmar_signal_check.py | 无自动消费者；显式外部CSMAR候选CLI，独立均线算术与未来扰动 | CONDITIONAL：相关信号/适配器验收时有独立因果性价值，不对普通PR运行 |
| demo_cloud_systemd.py | Linux offline job；真实服务kill/restart/stop | CONDITIONAL：保留真实OS语义 |
| demo_execute_systemd.py | Linux offline job；真实Execute环回服务 | CONDITIONAL：保留实际下单生命周期边界，不接Azure |
| binance_mailbox_acceptance.py | Cloud最小依赖x64/ARM job | KEEP：双进程双环境协议与依赖边界 |
| disaster_recovery_portability.py | DR export/restore两架构job | KEEP：同一SQLite字节的真实跨架构恢复 |

### 重复扫描、哈希、收集、打包、依赖核验

- `integration_checks.run()` 在目标为空之前就扫描仓库，之后每个suite又全仓扫描；Fast五个suite共10遍。每个suite还各做一次pip freeze，Fast共5次。同一runner的一次依赖安装可以共享一份快照，跨job/架构不能默认相同。CI-03负责执行阶段、CI-05负责依赖。
- incremental 的 core/cross-market/financial-gates 启动三次pytest；`tests/cross_market/test_exploratory_scenario.py` 在后两者重复。configuration/locking 再启动两次；各进程重新加载测试配置/插件。CI-03合并同一执行范围，保留现有失败传播。
- Current每个分片都建立全量收集与历史partition；六分片共享的是计划，不是执行。CI-03可一次产生可信清单后分发，不能让候选自报清单排除失败。
- V2 preservation 的原始Git blob、checkout EOL和执行输入摘要用途不同，不应仅因“都哈希”而删除。跨job receipt 的 subject/run/attempt/依赖摘要仍有聚合消费者；固定版本的历史身份不应普通开发重新生成。
- `packaging_ci.py` 的 wheel/sdist 各隔离安装是不同分发路径；`inspect_distributions.py` 检查两处调用存在重复模块/许可证扫描机会，交CI-05/06在单次package入口复用，不删除 hostile-archive 攻击或隔离安装。
- PR Targeted 安装候选依赖后再次checkout trusted并重取风险计划，是恢复可信控制文件的边界；不能把重复checkout简单当作无用步骤删掉。优化需要CI-06保证安装阶段不能污染后续可信执行。

## .github/scripts/ci：历史控制器与测试

这19个文件都在 V2 `BASELINE_4157.json` 的335条 preserved_path 范围内。删除它们会改变实际安全/历史消费者，不属于无消费者裁撤。它们不是所有都在当前自动路径执行：默认 pytest.testpaths 不包含 `.github/scripts/ci`；需区分字节保留与重复运行。

| 文件 | 消费者及实际作用 | 决定 |
|---|---|---|
| research_checks.py | 历史市场/归档/C01测试与security loader；旧可信根检查 | CONDITIONAL：归档重放用，不添加普通PR全量执行 |
| c01_preservation.py | research_checks、C01研究测试；保护原始对象/发布边界 | KEEP：有真实消费者，非仅自测 |
| security_admission_revision.py | research_checks/C01/p1_review；独立revision批准边界 | KEEP：不把身份变成金融批准 |
| frozen_engineering_migration.py | test_five_year_frozen_baseline、fixture verifier；固定工程postimage与AST函数对照 | KEEP：与已删的一次性源码迁移器不同，有实际测试消费者 |
| validate_fixture_equivalence.py | test_five_year_frozen_baseline；原始fixture/test函数体等价 | KEEP：保留fixture语义，不以改小输入制造通过 |
| validate_execution.py | 历史安全revision、CI合约/执行证据测试；原始benchmark执行约束 | CONDITIONAL：归档控制路径，不接入新PR重复验证 |
| validate_reports.py | validate_execution及旧CI合约测试 | CONDITIONAL：保持历史receipt读取语义 |
| benchmark.py | 旧执行证据链及测试；完整离线benchmark | PERIODIC：历史显式重放，不能再与Current并跑一份全量验收 |
| ci_profile.py | benchmark的资源profile | CONDITIONAL：只随显式benchmark消费 |
| ci_resources.py | benchmark资源约束 | CONDITIONAL：保留历史记录含义，CI-03观察器不复刻第二套 |
| compile_runtime_receipts.py | 无当前workflow消费者，旧runtime证据汇编 | PERIODIC：历史重放依赖；受preservation约束，后续真正退役需版本化契约变更，不能改锚偷删 |
| download_runtime_evidence.py | 无当前workflow消费者，旧远端证据取回 | PERIODIC：同上，不在本次下载旧artifact或重新证明旧事实 |
| summarize_runtime.py | compile_runtime_receipts；旧运行汇总 | CONDITIONAL：只属于上述链，不能单独删成悬空import |
| test_actual_failures.py | benchmark失败传播回归；非默认testpaths | CONDITIONAL：与历史工具的显式回归一同保留 |
| test_ci_contracts.py | research_checks/validate_execution/reports合约；非默认testpaths | CONDITIONAL：不是当前PR默认重复收集 |
| test_execution_evidence.py | 执行证据的拒绝攻击；非默认testpaths | CONDITIONAL：保留历史协议回归 |
| test_frozen_engineering_migration.py | postimage漂移、scope扩张、fixture减小等攻击；非默认testpaths | KEEP：安全拒绝断言有独立价值 |
| test_parallel_execution.py | 旧benchmark并行执行证据；非默认testpaths | CONDITIONAL：不与CI-03新观察器强行融合协议 |
| test_trigger_policy.py | 检查已退役原始workflow的事件/取消规则；非默认testpaths | PERIODIC：只针对原始归档版本，不以恢复旧workflow来修复当前CI |

## tests/security：逐套件决定

消费者：Fast financial-gates、Targeted按影响选择、Current全量；Full复用同一套软件契约。没有人为增加一份“CI-01测试体系”。

| 文件 | 独立验证价值 | 决定/所有权 |
|---|---|---|
| test_independent_controls.py | 源码/控制器篡改、闭合范围、自签anchor不能批准资金 | KEEP；去重执行不删攻击断言 |
| test_pr_identity.py | base/head/event身份、不可变合并、受信执行 | KEEP，CI-02；不是业务慢测 |
| test_pr_risk.py | 风险分类、扩展、受信计划、路径命中 | OPTIMIZE，CI-02；doc误升级在此回归 |
| test_targeted_validation.py | 历史隔离、收集错误、缺失执行/真实退出码 | KEEP，CI-02；空目标跳过不可掩盖收集失败 |
| test_trusted_shard_plan.py | 封存计划与实际执行身份，候选不能自选范围 | KEEP，CI-02/03 |
| test_four_shard_contract.py | 分片数扩展、覆盖与漂移攻击 | MERGE 交CI-03：与通用分片参数回归重叠的fixture/正向用例可合并，保留独特攻击 |
| test_v2_weight_activation.py | 权重来源、生产计划、旧V1权重重放 | OPTIMIZE 交CI-03：来源与真实新权重保留，旧格式replay从每次Fast移到相应兼容回归 |
| test_validation_v2.py | JUnit身份、原始软件/安全覆盖、历史失败漂移、分片聚合攻击 | KEEP；共享夹具的重复分片正向用例合并由CI-03处理，不改4157原始覆盖判断 |

## 其余迁移、证据及文档

| 对象 | 消费者/作用 | 决定 |
|---|---|---|
| tools/migration/inspect_distributions.py | PR/Full package、packaging_ci；模块/许可证/发布边界 | KEEP；重复扫描交CI-05/06复用 |
| tools/migration/scan_distribution.py | package与归档攻击；私有内容/路径/恶意archive拒绝 | KEEP；不可因通过已生成日志省略攻击输入 |
| tools/migration/check_distribution_rejections.py | PR/Full hostile archive回归 | KEEP；有不同于正常包扫描的失败输入 |
| tools/migration/packaging_ci.py | wheel/sdist隔离安装与smoke，PR/Full package | CONDITIONAL；同一对象避免重复打包，隔离路径不等价 |
| tools/migration/installed_smoke.py | packaging_ci；脱离源码checkout的真实安装验证 | KEEP；源码import不能替代wheel/sdist导入 |
| tools/migration/behavior_probe.py | 显式跨版本合成输入/输出CLI，无自动调用；compare_numerics可消费其输出 | CONDITIONAL：有独立数值比较价值，禁止用来生成替代历史pins |
| tools/migration/compare_numerics.py | 显式两个结果目录比较，无自动调用 | CONDITIONAL：报告模型数值漂移，不充当批准 |
| tools/migration/lock_core.py | 显式本机环境依赖闭包冻结，无自动调用 | OPTIMIZE 交CI-05：不以当前环境重写已审定锁；是否并入统一锁工具由依赖负责人处理 |
| tools/migration/verify_pit_archive.py | tests/evidence/test_pit_archive_verifiers 与 tests/migration/test_independent_boundary | KEEP：合成对象攻击、缺对象、真实归档边界，不因历史名字删除 |
| p11_01_transition.json / p11_01_review_fix_transition.json / p11_04_transition.json | tools/migrate_p11_01_runtime.py与runtime migration测试 | KEEP：仍使用的状态迁移允许边，不是旧CI证据 |
| p16_01_short_fill_transition.json / p16_01_financing_transition.json | 同一运行时迁移器 | KEEP：关联空头成交/融资会计契约，不能按版本号清理 |
| p16_01_binance_account_recovery_transition.json / p16_01_binance_terminal_transition.json | Binance恢复工具按显式transition输入；恢复状态语义 | CONDITIONAL：仅恢复操作消费，保持原始边定义；不占用真实执行端做审计 |
| tools/migrate_p11_01_runtime.py、migrate_p16_01_binance_recovery.py、migrate_alpaca_v69_runtime.py、migrate_p10_12_binance_candles.py | 实际持久化状态/数据迁移，不是历史CI namespace迁移 | CONDITIONAL：相关恢复/迁移契约保留；普通CI不对生产状态运行 |
| tools/evidence/backup_runtime.py | Cloud最小runtime job；代表规模测量 | PERIODIC：与正确性断言拆开 |
| tools/evidence/runtime_capacity.py | Cloud原生Linux容量测试与runtime诊断 | CONDITIONAL：保留真实cgroup/thread测量，负载优化交CI-04 |
| tools/evidence/alpaca_backup.py | backup evidence测试及云备份证据 | KEEP：备份可恢复性，不向Azure执行端发请求 |
| tools/security/fixed_validator.py | V1篡改攻击、formal admission边界 | KEEP：固定校验器不重签 |
| tools/security/archive_replay.py | 显式历史重放入口 | PERIODIC：只在具备原始对象时运行，缺对象仍非通过 |
| tools/security/journal.py | 旧run_checks实际阶段观察 | CONDITIONAL：随旧入口契约一起处理，不单独制造悬空plugin |
| tools/security/acceptance_report.py / seal_review_material.py | 历史覆盖映射、人工材料封存 | PERIODIC：与普通软件merge分离，不新增审批依赖 |
| docs/ci/CI_BASELINE_FAILURE_MATRIX.csv | current/targeted/V2的精确186条隔离 | KEEP：删除它会把新失败纳入不受控隔离；历史记录不改成PASS |
| docs/ci/source-integrity-inventory.json | 473文件的旧base afac4f9 worktree观察，无活动读取代码 | PERIODIC 历史记录：不是当前文件存在清单，不刷新为当前hash；不让旧清单成为新门禁 |
| docs/ci/INTEGRATION.md | 旧入口说明，曾误称历史失败是普通merge blocker | OPTIMIZE 已实施：纠正软件/历史/Full release边界，不修改执行判定 |
| docs/ci/VALIDATION_LAYERS.md | 操作入口说明 | OPTIMIZE 已实施：移除已删旧比较器指引，使用现行V2 API |
| docs/ci/LICENSE_SCOPE_REVIEW.md | 许可证决策与发布范围说明 | KEEP：知识性来源，无CI执行开销；非金融批准 |
| docs/validation/v2/BASELINE_4157.json | V2不可变原始节点与335个保留文件 | KEEP：当前软件增长不重写原始4157覆盖证明 |
| docs/security/v1/trust-anchor.json、docs/security/evidence、历史identity/perf输入快照、THIRD_PARTY_CODE_INVENTORY.csv | 固定版本身份/来源记录，可能记载被删路径 | KEEP 历史记录：路径绑定其记录版本，不是当前执行依赖；原文可由本报告基线提交恢复，不重写或补造旧证据 |

历史快照中保留被删文件名不构成活动悬空调用。V1固定锚本就不能批准当前新软件，本次不刷新其文件集来“通过”。V2 preserved_path 的335条不包含本次15个文件；仍保留全部受保护文件与历史失败状态。

## 工作包交接清单

| 所有者 | 路径/调用点 | 明确实施项与保持条件 |
|---|---|---|
| CI-02 | tools/ci/pr_risk.py CONTROL_ROOTS、tests/security/test_pr_risk.py | 说明文档不触发控制审批；真正被执行/解析的控制数据和代码仍审查。对齐Grid/Cloud/DR与Current的风险覆盖，区分空Targeted与执行失败 |
| CI-03 | tools/ci/integration_checks.py run/main、current_validation/current_execution/sharding、相关分片测试 | 合并Fast重复suite/场景；减少重复collection和扫描，依赖快照一次采集；真实started/completed/JUnit必须保留，同一subject/run/attempt才可共享证据 |
| CI-04 | Cloud/DR表列测试文件、Grid batch tests、容量/快照代表规模负载 | 普通unit与真实系统/大规模性能分离；保留ledger、风险、因果性、订单一致性和恢复断言；不把大输入改小后宣称同一性能证明 |
| CI-05 | requirements、package依赖与tools/migration/lock_core.py、packaging_ci/inspect_distributions复用边界 | 按profile安装，单job一次依赖兼容检查/快照；保留最小runtime真实环境；候选PR只读恢复可信cache，不能写入主分支信任域 |
| CI-06 | .github/workflows/factorlab.yml | 删除转调兼容workflow，修引用 |
| CI-06 | factorlab-full.yml lock-diagnostics、release-gate.needs | 删除旧固定修复对照自动执行；保留当前锁acceptance，按需诊断入口不用旧对照堵发行 |
| CI-06 | factorlab-full.yml legacy/validation-v2-review/release-gate | 历史诊断与软件发行分离，保留真实红色结果与原始证据，不continue-on-error伪绿 |
| CI-06 | demo-cloud-runtime.yml offline/runtime-reliability及旧push分支 | 普通pytest唯一执行；Linux系统验收拆出，第二Python周期执行；去掉旧开发分支触发 |
| CI-06 | disaster-recovery.yml x64、grid-economics.yml parity | 与软件选择统一去重；保留真实SQLite跨架构和native经济等价，不删除独立环境证明 |
| 后续控制契约维护 | tools/ci/run_checks.py、tests/security/test_independent_controls.py显式篡改目标 | TODO：去除旧CLI需同时迁移受保护目标与旧journal消费者；本包不争抢tests/security控制所有权 |

上述交接项不计入本包删除量或已实现耗时收益；本包无消费者对象的裁撤可独立合并。

## 回归与引用闭环

- 现行V2比较器定向回归：`python -m pytest tests/security/test_validation_v2.py -q -k 'complete_independent_comparison or coverage_regressions_are_refused or duplicate_junit_node_is_refused or junit_identity_matches_collection or ambiguous_junit_identity_is_refused or uncollected_junit_node_is_not_hidden'`：**15 passed, 108 deselected，0.95s**。覆盖丢失软件/安全节点、历史失败伪PASS、结果漂移、inventory谎报、重复/歧义JUnit和隐藏节点拒绝。
- V1源码范围/资金拒绝定向回归：`python -m pytest tests/security/test_independent_controls.py -q -k 'integrity_is_never_an_approval or closed_source_scope or runtime_has_no_local_approval_path'`：**5 passed, 44 deselected，24.60s**。验证完整性不授予批准、源码增删改名仍拒绝、运行时无本地批准通道。
- 最终活动引用检查：针对最终15个删除对象与 `from extract import SCOPES` 在全部 tracked 内容中搜索一次。仅剩8个历史记录文件：THIRD_PARTY_CODE_INVENTORY.csv、docs/ci/source-integrity-inventory.json、docs/security/evidence/{final-source-test-identity,test-results}.json、docs/security/v1/trust-anchor.json、docs/validation/ci-perf-05/{target-inventory,validation-inputs-43735048156,validation-inputs-43735547182}.json。没有活动源码导入、脚本命令、workflow、打包清单或当前操作文档引用。历史记录保持原状，不用删除路径来改写当时的身份。
- 总计 **20项定向回归通过**；未新增仅断言文件已删除的恒等测试。

本次没有新增校验框架，没有跑全仓验收或重放旧失败来重复证明历史，也没有使用 Azure 模拟交易执行资源。
