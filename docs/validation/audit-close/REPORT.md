# AUDIT-CLOSE — Final targeted acceptance remediation

## 范围与基线

仅处理 FINAL-TEST-001、FINAL-TEST-002。审计基线与开始实施时的最新 `origin/main` 均为 `3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82`。交付分支为 `fix/audit-close-final-acceptance`。

## FINAL-TEST-001：默认软件入口与历史控制分离

默认 pytest 复用 `tools/ci/run_checks.py` 的软件 selector，仅在采用配置 `testpaths` 的默认调用时生效。显式路径与节点保持显式请求原义，`--suite full` 仍保留混合布局诊断。历史节点、上游绑定模块、历史发布文件沿用已有清单；混合文件的软件断言仍保留，另将 C01 的五个自重哈希资格拒绝用例纳入软件验收。

现有 runner 在 Windows 上传递完整文件清单触发实际 `WinError 206`；改用 pytest 已支持的 `@pytest-selection.args`，目标与 deselect 均逐行原样传递，不改变测试范围。定向回归同时比较默认与 response-file 软件选择。

原有 C01 26 个 setup errors 依赖旧布局、上游原像、独立 pin 与退役 workflow，归属原有历史重放合同，不是当前布局下应重造输入的单元测试。断言及旧控制源码均未改写。`tools/security/archive_replay.py --tests ...` 在固定历史提交的隔离归档中执行指定原始测试体，不必重跑完整历史集合；选择文件必须属于固定归档的 tracked 原始文件且解析后仍在归档内。绝对路径、父目录逃逸、未跟踪文件和 pytest 选项伪装均有拒绝回归。

本次实际历史入口请求 `tests/research/test_c01_preservation.py` 与 `tests/market_admission/test_revision_contract.py`，原始提交 `0ec7af5870c54a0ee202fbceeb97b7d87c293411` 不可用；现存旧 snapshot 的 alternates 指向已缺失对象路径。入口写出 `NOT_RUN / ORIGINAL_SOURCE_COMMIT_UNAVAILABLE`、退出码 2，并保持 `approval=BLOCKED`、`financial_admission=false`。没有把原 26 项计为通过，没有伪造或恢复已退役 CI 门禁。历史验真前置证据不足状态保留在 `history-prerequisite/receipt.json`。

显式入口与前置条件见 `docs/security/CONTROL_MAPPING.md`。历史重放成功也不构成正式数据准入。

## FINAL-TEST-002：对齐真实金融与观察合同

- **做空资格**：有效签名混合策略改为整数股做空，继续验证官方资产规则、签名执行、订单身份与重启恢复。碎股做空明确拒绝并断言零 POST。相关资产资格 fixture 原先在检查 cash-only 前意外触发碎股拒绝，现改为整数股以隔离目标拒绝原因；参数矩阵不再宣称支持碎股做空。
- **分红关联**：合法分红提供与活动日期、证券及现金分红类型正确关联的合成公告；缺公告及支付日期不匹配均拒绝。原现金、持仓、拆股与对账断言保留，拆股公告不替代分红公告。
- **账户观察**：风险准入使用执行器已经收到的权威账户响应。已观察日内亏损 30、限额 20 时，已准备新增风险订单必须以 `PORTFOLIO_DAILY_LOSS_LIMIT` 拒绝且零 POST。另一场景按顺序断言账户观察 1000 → asset GET 期间远端变为 970 → 一个 POST → 后续权威恢复观察 970；恢复确认亏损后，后续新增风险准入拒绝且 POST 数量不再增加。远端未传达变化不被当作执行器已知，REST 观察与提交不宣称原子化。

没有修改交易运行时代码或增加 GET、轮询、依赖、进程、风险状态机或审批。未知订单、恢复、风险预算与减仓保护通过既有定向测试覆盖。

## 验证证据

支持环境默认完整收集与原软件 selector 均退出 0，各收集 14,488 个选中节点、8 个 deselected，零收集错误、零 skip；两者选中节点逐项完全一致，见 `collection-parity.json`。金融资格、公司行动、账户风险及执行恢复定向回归为 141 passed、零失败、零跳过。

最终环境、命令、结果统计与证据索引见 `verification.json`、`environment.json`、JUnit 与原始日志。测试仅使用模拟 transport 和隔离夹具。安装合同未改变，不执行无关独立安装态验证；完整软件只做收集，不执行近 15,000 项历史测试。

FIXME（范围外基线）：扩大定向回归时发现一个未修改的问题：`tests/integrations/test_alpaca_http_recovery.py::test_non_json_gateway_response_preserves_http_retry_status` monkeypatch 已不存在的 `market_data.client.urlopen`，在测试准备阶段失败。该问题不属两个冻结阻塞项，保留原样并记录在初次金融回归日志中，不计作通过。

## 独立复审

实际 diff 独立复审确认并修复了新 `--tests` 入口可选择归档外测试的问题；限制到原始 tracked 文件后补充正负例。修正后的实际 diff 复审结果无剩余确认缺陷。

## 最终判定

**FREEZE_READY（仅本次两个软件工程冻结阻塞项）。** FINAL-TEST-001 与 FINAL-TEST-002 已验证闭环。实现提交为 `d2420eb9c310b715ab29175ffbdcddf4ff08702f`；包含本报告的提交为交付证据提交，完整修改文件索引见 `verification.json`。

补齐依赖后的安全／准入回归实际结果为 **117 passed、9 failed、0 errors、0 skipped**。本次 selector、历史入口正负例、独立安全控制、C01 自重哈希资格拒绝及正式准入拒绝均通过。9 个失败节点位于未修改的 `tests/market_admission/test_admission.py`：探索性数据消费 2 项、离线命令 6 项、CLI 离线模型 1 项，均期待没有资格包也成功，而现有实现拒绝并要求 replayable v2 qualification。FIXME：这些范围外探索性软件合同冲突保留原样，逐项列入 `verification.json`，不放宽准入、不计作通过。连同前述 HTTP monkeypatch，共记录 10 个范围外基线失败；不将本次判定表述为完整软件测试全绿。

判定仅针对软件工程冻结。生产状态 UNKNOWN、Azure 同机容量 PRODUCTION_UNVERIFIED 及真实资金交易就绪性保持原审计处置；不合并、不部署，不扩展其他整改专项。
