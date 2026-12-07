# P22-R01 安装态验收

## 初始固定基线

提交：`fbf87018675feabdaa1d480bab740a20edc8cd5c`。使用现有 `tools/research/build_research_wheel.py` 从 Git 归档构建 Wheel，未使用工作区未提交内容。以下为本轮初始安装观测，最终修复提交的验收尚未开展。

在源码树之外创建两个独立 venv，直接安装 Wheel。核心安装仅解析 FactorLab 与 tzdata 2026.6；未使用 `.pth` 引用。

| 环境 | Python | 实际包位置 | 构建身份 | 核心 CLI |
| --- | --- | --- | --- | --- |
| core313 | 3.13.9 | venv `Lib/site-packages/factorlab/__init__.py` | 与固定基线一致 | `factorlab-research capabilities --json` 退出 0 |
| core314 | 3.14.0 | venv `Lib/site-packages/factorlab/__init__.py` | 与固定基线一致 | `factorlab-research capabilities --json` 退出 0 |

两环境的独立解释器均确认 numpy、pandas、scipy、mcp 不存在；科研发现入口仍成功执行。此观测验证核心安装与这些可选依赖分离，不代表科研任务已执行。

初始构建、安装及发现均成功。core313 随后安装声明的可选科研依赖，完成正式 Runner 与共享服务调用；core314 保留核心隔离状态。

## 初始集成结果

受控 cross_strategy 完成正式 CLI 发现、描述、验证、计划、执行、状态、分页结果、单结果、比较及复现。金融身份不足时比较返回拒绝理由。冻结 Gate 数据版本的 data/match 查询也完成；字段 schema 未确认及历史发布时间不足保留结构化诊断，不升级 PIT 资格。

10 个联合计量、信用与固收任务全部成功，真实输入不足任务仍在 study 和 Tracker 中保留 DATA_LIMITED；详见 `initial-acceptance.json`。两个短合成策略变体通过双 worker 分别运行，产生不同 package_id、独立 Tracker 与两个非空 checkpoint；无效第三尝试保留 NOT_COMPUTABLE。总耗时 12.084405 秒，两个 worker 的声明内存预留总计 2 GiB、观测可用内存约 30.24 GiB。该测试在科研工作站执行，不是生产 VM 容量测试。

安装态既有代表用例共三组：系统冒烟 236 项、策略/预测/MCP共享服务 15 项、模拟/参数/查询 54 项，均通过。每组使用安装环境与 `-o pythonpath=`，测试源码作为控制案例，不替换 installed factorlab。

双 worker 回放完成后，验收脚本导出 SearchEvidence 使用非法 ENGINEERING role 而失败；改为显式合成测试的 TEST role，仅从保存结果导出成功，不重复回放。该失败属于本轮脚本错误，保存在 `failures.json`。

## 修复期源码回归与最终安装的区分

集中修复回归从工作树源码导入，不归入上述基线 Wheel 验收：回放 12 项、数据/pipeline/qualification 49 项、完整 dataset CLI 48 项、共享风险/信号传导 192 项、日历缓存 14 项、Alpaca 准入及资格联合 104 项、batch/service/MCP 86 项均通过。相应 XML 或详细运行记录见 `REVIEW.md`。科研环境另安装既有 suppliers extra，以运行离线 CLI 测试；core314 的核心隔离观测不变。

## 最终固定提交安装

修复源码提交 `577455ff9cd944a36a1cd4dc924c8a3b1c52673a` 已通过既有 Git 归档构建工具生成 Wheel。Python 3.13.9/3.14.0 两个源码树外环境已重新安装该 Wheel；3.14 实际导入来自 site-packages，构建资源显示该固定提交，numpy/pandas/scipy/mcp 均不存在，capabilities 退出 0。

最终科研安装态回归使用 Python 3.13、`-I -m pytest -o pythonpath=`，覆盖集中修复和全系统代表调用链；十项有界联合科研任务另通过最终正式 CLI 复验金融资格。安装态集中修复与全系统代表回归 **453 项通过，198.25 秒**，见 `final-installed-tests.xml`；十项联合任务全部 SUCCEEDED，33.933987 秒，见 `final-joint-acceptance.json`。受控任务保持 CONTROLLED，真实信用/固收不足项保持 DATA_LIMITED，计量保持历史条件关联/历史复用。不会将工作树源码回归伪记为最终 Wheel 结果。
