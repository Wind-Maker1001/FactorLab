# P22-R01 联合科研与阶段验收

## 范围与基线

固定共同基线 `fbf87018675feabdaa1d480bab740a20edc8cd5c`，包含 P22 七项已合并工程。本轮覆盖联合金融研究、正式 Wheel 安装、现行全系统代表冒烟、完整源码审查及确认缺陷修复，最终以独立 Draft PR 交付。不启动 P23，不改变生产/模拟盘部署，不建立新调度、数据或模型框架。

## 当前证据状态

初始安装与联合科研执行完成；全基线审查已进入集中修复与补充独立核查。benchmark 索引、turnover、总损失回撤、CSV 分块筛选、目标权重并集比较及日历缓存身份已修复并通过定向回归；数据/持有期/风险输入定向回归 49 项通过，订单准入联合回归 104 项通过。完整 dataset CLI 补充回归 48 项通过（165.09 秒），见 `dataset-cli-correction-tests.xml`。滚动协方差消减误差明确保留为 DEFERRED，源码已有 FIXME。最终固定提交安装验收已通过，本轮集中工程结束，保留明确延期项。

现有证据与本轮测量分开记录于 `evidence-index.json`。原 24 变体回放、776 因子研究、大规模 Monte Carlo、独立公式/QuantLib 对照均不重复运行。历史结果保留原始提交身份及资格。

## 安装与代表调用

现有构建工具从固定 Git 归档生成包含 provenance 的 Wheel；两个源码树外 venv 分别使用 Python 3.13.9/3.14.0 安装。实际导入来自 site-packages，核心安装不含 numpy/pandas/scipy/MCP，正式 capabilities 调用成功。

Python 3.13 可选科研环境完成：

- 既有受控 cross_strategy 的正式 CLI validate、plan、local、status、results、result、compare、reproduce 链。
- 10 个金融计量、信用及固收任务，共享正式 Runner 与 Tracker，全部 SUCCEEDED，30.265796 秒。
- 236 项数据、因子研究、模型生命周期、账户资金、交易适配器、持久化及恢复代表用例，33.38 秒。
- 15 项安装态策略、预测时间和 MCP/共享服务用例，43.94 秒。
- 54 项有界 Monte Carlo、参数稳健性、结构化查询和数据发现用例，5.38 秒。
- 两有效合成策略配置以双 worker 执行，并保留第三无效尝试；回放已成功，随后导出脚本使用非法 window_role 的失败已更正，仅重新导出旧结果，没有重复执行回放。

实际金融资格和数值见 `RESEARCH_RESULTS.md` 与 `initial-acceptance.json`；性能口径见 `PERFORMANCE.md`。

## 审查与修复

审查覆盖现行完整源码，而非仅 P22 diff，按六个模块/跨模块范围并行组织，只读发现与独立核查先行。确认项、金融影响和集中修复范围统一记录于 `REVIEW.md`、`findings.json`。补充核查确认首任务执行期间尚未发布 batch state，导致共享 status 查询失败；已在初始化 RUNNING 收据后立即持久化，batch/service/MCP 回归 86 项通过（10.38 秒）。补充审查另确认恢复成交时间导致资金费归属错误，已修复并通过 180 项回归；information ratio 日期对齐修复及既有指标回归 186 项通过。两个安装脚本的旧导入路径/旧 revision 保留问题已通过 15 项离线回归；连续升级的 previous-source 探测补修已通过 23 项离线合同回归及 shell 语法检查，最终定向独立复查已完成，无新增可证实问题；不执行部署。最终独立复查未发现新增可证实问题，共 19 项中 18 项 FIXED_VERIFIED、010 DEFERRED，无开放确认项。修复源码提交为 `577455ff9cd944a36a1cd4dc924c8a3b1c52673a`，已从固定归档成功构建 Wheel，双解释器安装成功，453 项安装态回归通过（198.25 秒），十项联合任务成功（33.93 秒）。

## 金融结论边界

历史策略资格保持 HISTORICAL_REUSE；25 次完整搜索尝试不删失败，完整家族 DSR/PBO 保持 NOT_COMPUTABLE。真实市场计量仅支持历史条件关联，不声称因果或净套利；信用与固收缺少合格真实输入的任务保持 DATA_LIMITED。720 发行人和虚构债券仅支持受控数值与集成验证。

CLI 仍为正式科研主入口。MCP 仅验证本地 stdio 和共享服务；原 900/180 秒超时证据不改写，不宣称完整 Agent 工作流通过、效率更高或跨接口金融结果等价。
