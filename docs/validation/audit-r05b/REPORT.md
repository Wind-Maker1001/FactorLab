# AUDIT-R05B：科研与工程历史资产归属治理

状态：外部独立审查 FIX_REQUIRED 的四项发现已完成源码定向整改，正在补齐最终安装态证据。横截面经济验证绑定实际 frozen 组合实现及公共风险绩效源码；Alpha 参数合同、独立合成工作流与 selector 定向测试 98 项通过，经济准备、执行和恢复测试 2 项通过。历史归因控制器已先推送科研保全再移除公共原件，台账已按唯一实际路径更正。限域独立源码复审确认四项具体修复通过，并指出的报告状态滞后已在此更正。公共 PR：[422](https://github.com/Wind-Maker1001/FactorLab/pull/422)；私有科研 PR：[2](https://github.com/Wind-Maker1001/FactorLab-Research/pull/2)。不自动合并，不部署生产。

公共基线：`3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82`。科研基线：`88cb5c2fb15104aebd9b5d8e568f9b3b9498aa95`。依赖方向保持 FactorLab-Research → FactorLab；科研仓库保持私有。AUDIT-CLOSE #421 的金融、安全、测试选择及原始身份合同保留。

## 最后边界

`tools/research/summarize_funding_carry.py` 是历史资金费研究报告控制器，无当前公共执行消费者；两条旧迁移文档引用不是执行依赖。科研提交 `acfc81978004315d7b028fa3634baa17032f28cf` 已先推送，随后移除公共原件。

完整保全位于科研仓库 `archives/engineering/funding-carry-report-controller`：`original/` 保存原始 Git 文件，`worktree/` 保存继承修改后的完整文件，`inherited-change.patch` 保存未提交 diff，`preservation.json` 记录原始提交、blob、工作区身份和复现要求。三份内容分别逐字节保全。唯一继承修改是 `performance` 导入从历史 neutrality 模块转向已有 `metrics.risk`；未提交差异不能确定作者，故不臆断修改者。两版 AST 除该 import 外相同，固定 `10000` 分母和全部历史报告计算保持原样，没有提取为新公共能力。

## 最终台账

定向整改按唯一实际路径对账：残留清单实际 KEEP 2421 条，缺失 KEEP 路径 0，未审查项 0，HISTORICAL_RESEARCH 残留 0；迁移映射记录 1864 个唯一公共原件移除。重复 source 已去重，已退役却仍标 KEEP 的记录按原保全事实更正；历史归因控制器已在科研提交 `144ba47` 推送后移除公共原件。内部公共移动与拆分后保留项另行标记，不计作历史原件删除。19 条旧历史类别标签已按既有当前消费者 KEEP 决策修正，未重新审计或改变归属结论。

测试树采用相同 tracked-path/物理行口径：基线 1063 条、211162 行；最终 1025 条、199844 行，包含 fixture，不等同于测试函数数。逐项目保全、拆分、许可、原始身份及失败记录见 migration-map.json、historical-reproduction-index.json、consumer-closure.json、test-decisions.json 和 verification.json。源码/内部依赖指标见 architecture-comparison.json。

## 验证与复现

复用已经完成的最终验证：默认收集 14370/14375 项，5 deselected，无收集错误，118.69s；torch、mcp 两个可选模块在该环境跳过。普通 setuptools wheel 绑定公共提交 `2127394895c13480c13982d1e7334287466d4f71`；仓库外隔离安装的五个入口、三个 provider、Colab/部署资源与 Runner→Tracker→Catalog 链通过，保留 RUNNING 起始及 SUCCEEDED 终态两份不可变回执。科研包非 editable 安装的八项合成诊断通过；共享组合合成 fixture 25 项通过。

最后一批仅执行完整字节保全、AST 差异及固定资金分母检查，并核查实际引用；未重复安装验证、全量收集或历史实证计算。限域内部审查已修复普通 wheel/sdist 输入身份、staged deletion 身份遗漏及 BH 导入问题。外部独立审查尚未开展，当前完成状态不代表外部审查通过。

历史复现使用记录的原始 checkout、依赖和授权输入，不把新路径或命名空间冒充旧身份。原回执、负结果、失败记录、DATA_LIMITED、UNPROVABLE 和 NOT_IDENTICAL 限定保持。私有可见性不赋予再分发许可；供应商原始观察、账户观察及未知许可材料继续受限本地/Git 保全，不上传。八条已上传原始安全版本与后续本地受限快照的元数据已分版本澄清；1154 份排除上传的未跟踪暂存副本仍未纳入提交。

## 长期工程原则

两仓库 AGENTS.md 及现有开发规范明确：科研默认在科研仓库；公共仓库不依赖具体历史项目；仅按明确公共消费者或真实缺口提取最小通用能力；通过既有策略接口部署而不携带实验环境；公共回归使用独立合成夹具。不新增审批机制、CI 门禁或管理框架。
