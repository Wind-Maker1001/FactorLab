# AUDIT-R05B：科研与工程历史资产归属治理

状态：AUDIT-R05B-REVIEW 四项合并阻塞已定向整改并完成受影响入口验收，限域独立源码复审通过，交原外部审查者限域复验。公共 PR：[422](https://github.com/Wind-Maker1001/FactorLab/pull/422)；科研 PR：[2](https://github.com/Wind-Maker1001/FactorLab-Research/pull/2)。不自动合并，不部署生产，不启动 P24。

公共基线：`3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82`。科研基线：`88cb5c2fb15104aebd9b5d8e568f9b3b9498aa95`。依赖方向保持 FactorLab-Research → FactorLab；科研仓库保持私有。AUDIT-CLOSE #421 的金融、安全、测试选择及原始身份合同保留。

## 定向整改与实际验收

| 发现 | 修复位置与合同 | 验收结果 |
|---|---|---|
| R05BR-001 | `research/cross_sectional_economics.py` 两处身份集合绑定实际 frozen 组合实现及 `metrics/risk.py` 绩效实现，移除不存在的历史 neutrality 和未参与执行的 wrapper；checkpoint 仍拒绝身份变化 | 源码态 2 项通过；安装态 2 项通过，覆盖 prepare-only、全新正式执行、已提交回放恢复、原回执与 journal 保留、源码和输入变化拒绝 |
| R05BR-005 | `experiments/research_tasks.py`、`research_contracts.py`、`research_discovery.py` 统一调用者显式提供的 freeze `source_names`；必填非空、唯一、规范包内 Python 源码，实际文件必须存在，未知字段仍拒绝 | 注册任务与参数回归通过；正式 wheel 的 manifest→真实 Runner→Tracker SUCCEEDED→Catalog FOUND→原任务不变恢复通过 |
| R05BR-002 | `examples/research_workflow.py` 使用独立合成费用与六策略参数；`docs/RESEARCH_WORKFLOW.md` 改用实际生成的配置说明 | 真实 CLI 的三次运行、compare、verify、两个 replay 通过；源码外安装态完整执行得到 SYNTHETIC_EXAMPLE_COMPLETED，无科研包或历史配置依赖 |
| R05BR-003 | 固定 P3 归因控制器先保全到科研 `archives/engineering/return-attribution-controller` 再移除公共原件；保留公共归因原语、deterministic 示例与独立测试 | 科研保全提交 `144ba473b55d19688a158533068b9417a37e1be0` 已先推送；归档 Git blob 为原始 `a6461603ddd7cd965de1a8149bdf09e032cb057f`；无当前执行消费者 |

Selector 的失败 fixture 已替换为当前实际整模块排除的 `test_five_year_frozen_baseline.py`。默认/显式软件选择节点相等与显式历史请求可见的原断言全部保留，未改变 selector 合同。

定向源码测试：注册、发现、Alpha 工作流、完整合成工作流、selector 共 **98 passed，94.02s**；最终经济验证 **2 passed，3.01s**。未重跑已通过的 361 项或全量测试。最终安装态经济验证 **2 passed，2.15s**，正式 Alpha 链及完整合成示例通过，pip check 通过。初始安装环境缺少既有声明的 nvidia-ml-py、复制的 Torch 所需 setuptools，以及首次非隔离构建工具版本不符，均记录于 verification.json；使用既有依赖和正常隔离构建修正，没有增加生产依赖。

限域独立源码复审覆盖四项具体修复、selector、归档合同与实际风险源码身份补充，结论 **SCOPED_PASS**；复审发现的报告状态滞后已就地更正。原外部 FINDINGS、复现材料和历史失败记录不改写。

## 最终台账与保全

按唯一实际路径对账：实际 KEEP **2421** 条，缺失 KEEP **0**，未审查项 **0**，当前 **HISTORICAL_RESEARCH=0**；迁移映射记录 **1864 个唯一公共原件移除**。重复 source 已去重，已退役却仍标 KEEP 的记录按原保全事实更正；公共内部迁址不计作历史原件删除。迁移、残留、消费者及历史复现索引同步更新，不以分类重命名代替源码移除。

归因控制器保持原始计算、P3-09 预测 Git 身份、固定 NAV 比较、P3-12 负对照报告语义。其既有历史输入继续使用原 Git 与受限本地保全，不随源码归档扩大上传许可。复现必须使用记录的原始 checkout、环境与授权输入；新路径不是旧冻结身份。

最后资金费控制器既有保全仍位于科研 `archives/engineering/funding-carry-report-controller`，科研提交 `acfc81978004315d7b028fa3634baa17032f28cf` 已先推送，随后移除公共原件。original/worktree/patch 保留完整版本和继承导入差异，固定 `10000` 分母和历史计算未变。

历史回执、负结果、失败、DATA_LIMITED、UNPROVABLE、NOT_IDENTICAL 与金融资格不改变。私有可见性不赋予供应商数据再分发许可；原受限本地材料继续不上传。原报告 1154 为旧暂存统计，外部复核按 EXCLUDED、目的存在且未跟踪口径为 **1155**（含 KEEP 历史副本），不与已提交源码数量混算。

## 安装身份与两仓库绑定

本轮正式安装验收公共代码提交为 **`a1751d62ad6e1e832675caef9aecb57c99dc4964`**。wheel 由既有 pinned build dependencies 正常隔离构建，非 editable 安装到新环境；产品导入来自安装包，未将公共或科研源码加入模块搜索路径。安装验收不安装 FactorLab-Research。测试和示例作为调用者夹具复制到源码外，完整合成 CLI 使用正式公共包。

科研依赖保持 **`2127394895c13480c13982d1e7334287466d4f71`**，未为历史归档改绑。该完整 SHA 已从 GitHub 实际 fetch 成功，仍为当前公共提交祖先；旧 pin 与本轮安装验收代码身份分开记录，不冒充相同构建。公共 PR #422 建议采用 **merge commit** 保留已验证祖先身份；保持科研 #2 → 公共 #422 的原合并建议顺序，不自动合并。最终证据提交只更新记录；两个 PR 的最终实际 HEAD 在交付消息中列明。

## 长期工程原则

科研默认在科研仓库；公共仓库不依赖具体历史项目；仅按明确公共消费者或真实缺口提取最小通用能力；通过既有策略接口部署而不携带实验环境；公共回归使用独立合成夹具。不新增审批机制、CI 门禁或管理框架。原架构和全量历史审计不因本轮定向整改重新开展。
