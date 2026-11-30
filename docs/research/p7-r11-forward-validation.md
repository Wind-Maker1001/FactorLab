# P7-R11：Grid 前瞻验证工程协议

**NO LIVE MONEY · BLOCKED · NOT_ESTABLISHED**

本版本冻结协议工程与评价入口，金融参数尚未批准，不启动交易或金融评价。历史 R04B `[2026-05-14,2026-08-12)`、R07 `[2026-08-12,2026-11-10)` 均已用于研究，不能重新称为未触碰 OOS。R08 的后窗账户亏损主要来自残余长期库存；闭环盈利不代表完整账户盈利。

## 身份与不可变性

入口为 `python -m factorlab.experiments.grid_forward`，复用 `ExperimentTracker` 的权威 JSON、规范化哈希、排他硬链接发布和读取校验；SQLite 只是现有可重建索引，不是第二个研究数据库。

协议身份为 `r11-<json_hash(protocol)>`。版本名、冻结时间或任意规则改变都会改变身份；再次发布同一身份会失败，不覆盖。工程 schema 为 `P7_R11_ENGINEERING_V1`，金融状态固定为 `PENDING_APPROVAL`，不能通过编辑状态字段激活。金融激活必须建立新的不可变版本，保留此版本及原结果。

[冻结证据](../validation/p7-r11/protocol.json)中的哈希保证内容绑定，不是交易所真实性或第三方时间戳证明。收集者声明的时间及 receipt 需要独立来源验证后才能用于金融资格判断。

## 金融激活前必须批准的字段

工程版本没有默认金融配置，以下字段均是激活阻断项，而不是隐含沿用历史参数：

| 类别 | 必须冻结的内容 |
|---|---|
| 策略 | Grid 源码提交 SHA、完整参数、原始策略身份；R09 是否纳入及其规则/源码版本 |
| 数据 | 数据源、NVDAUSDT 合约身份、观察频率、UTC 半开窗口 `[start,end)`、采集与可知时间证据 |
| 执行 | 闭合 Bar、只在后续观察执行订单、超时撤单确认、部分成交与风险退出语义 |
| 成本 | 统一手续费/滑点、资金费来源与结算时点；不能把事后 overlay 当作可执行现金 |
| 预算 | 初始资本、名义敞口上限、初始库存与估值、固定持有数量、滞后目标算法 |
| 会计 | NAV、回撤、FIFO、库存年龄、残余库存、闭环、成本与资金占用定义 |
| 判断 | 主要指标、统一对照、经济失败条件、最低 Bar 数及持续时间、样本结束边界 |
| 中止 | 缺失/重复/不连续数据、未确认执行和研究中止规则；不得按结果择时结束 |

R08 的 1000 USDT、零库存、1h、100h TTL 和 4/6 bps 基础成本仅是历史参考，不作为当前金融授权。本基线没有可接入的 R09 冻结研究或 M13 证据适配，本协议排除 R09，不等待外部数据运行。

## 固定的比较与会计契约

原始 Grid、固定持有、既有滞后动态敞口、现金使用相同初始资本、预先声明的敞口边界、UTC 时间轴、估值及成本口径。固定持有规模必须在开始前确定，不能以未来平均库存倒推；滞后目标只使用当时已经可知的 Grid 状态，在后续观察执行。现金假定零交易、零资金费、零利息。R09 只有在单独冻结后才能进入新版本。

NAV 包含初始资本、已实现及未实现损益，扣除费用；滑点已进入成交价，不重复扣除。资金费调整 NAV 是基础 NAV 加有符号资金费现金流。最大回撤从包含初始资本的路径计算。库存按 FIFO，年龄截至统一实验结束，残余按共同末价估值，不虚构末尾成交。完整闭环是正常 SELL 完全耗尽 BUY 批次且未被风险退出污染。

评价接口声明的指标包括期末 NAV、净收益、资金费调整净收益、回撤、平均/最大持仓敞口、已实现/未实现损益、库存年龄与剩余数量、完整闭环数及净贡献、手续费、滑点、资金费及最大资金占用。对照差异按同一资金费调整后账户净收益计算。统计推断、Paper 经济结果与交易所可执行结果必须分开；闭环数量不能单独决定成功。

工程版本只冻结这些接口契约，不输出金融指标。金融激活的 Paper/FIFO/资金费连接与外部证据内容验证留在入口的 TODO；审批金融配置后应在新版本实现，不能解除本版本的 BLOCKED 状态。

## 数据类别与时间准入

- **A / HISTORICAL_REFERENCE**：仅设计、参考或测试；评价入口拒绝。
- **B / FORWARD_PAPER**：冻结后新观察；允许检查时点证据，但不代表真实成交。
- **C / DEMO_CONFIRMED**：必须包含交易所确认的 trade/order ID 与 `EXCHANGE_CONFIRMED` 来源；影子价格触及、仅订单接受或自行构造的成交不是成交确认。

最小证据格式为 `{"kind":"FORWARD_PAPER","observations":[]}`。非空观察要求 `opened_at`、`closed_at`、`known_at`、`decision_at`、非空 `receipt` 以及布尔 `completed_bar: true`。全部时间必须显式 UTC，满足：

`frozen_at <= opened_at < closed_at <= known_at <= decision_at <= evaluated_at`

Bar 使用连续半开边界，后一 Bar 的 open 必须等于前一 Bar 的 close。重复、乱序、断档、未闭合与未来信息拒绝。`closed_at` 是区间右边界，不是历史 CSV 的结束前一微秒标签；适配时必须显式转换。Demo 类型的每个输入观察是成交证据观察，还须具有上述交易所确认字段；它不是允许把每个市场 Bar 自动视为成交的格式。

当前入口返回 `UNVERIFIED_RECEIPTS`：只校验提供的时间声明与字段，尚不授予金融样本资格。不存在金融阈值时，有观察也不能宣称样本充分或不足，输出 `NOT_ASSESSED`；空观察明确输出 `INSUFFICIENT_FORWARD_SAMPLE`。两者均 `BLOCKED`、`NOT_ESTABLISHED`、`metrics: null`。

## 可复现运行

在安装当前项目的 Python 环境中：

```sh
python -m factorlab.experiments.grid_forward freeze \
  --store /path/to/private/r11-store --version engineering-v1 \
  --frozen-at <explicit-UTC-timestamp>
python -m factorlab.experiments.grid_forward evaluate \
  --store /path/to/private/r11-store --identity <freeze-returned-id> \
  --evidence docs/validation/p7-r11/empty-evidence.json \
  --evaluated-at <explicit-UTC-timestamp-after-freeze>
python -m pytest tests/test_grid_forward.py tests/research/test_experiment_tracker.py -q
```

`evaluate` 不创建账户、下载行情或发送订单。同一协议、证据及评价时间产生相同结果；CLI 输出 JSON，由调用者保存成新证据，不回写覆盖实验定义。冻结记录可以复制到新 tracker 的 `experiments/` 中，再由现有 tracker 重建索引。

小规模测试与实际 CLI 空样本输出见 [验证说明](../validation/history/README.md) (original `docs/validation/p7-r11/README.md` at `433cd82`)。当前成果为工程协议冻结，不是 Grid 有效性的金融结论。


## Evidence admission and evaluation (P7-R12)

**NO LIVE MONEY · FINANCIAL_PROTOCOL_PENDING_APPROVAL · ECONOMIC_ADVANTAGE_NOT_ESTABLISHED**

R12 独立验证研究输入，不修改 R11 的 `P7_R11_ENGINEERING_V1`、`PENDING_APPROVAL` 和 `BLOCKED / NOT_ESTABLISHED`。历史两个 90 天窗口均已使用；R09/R10 不是已经验证的风险改善。

### 输入与身份

入口：`python -m factorlab.experiments.grid_forward_evidence`。输入只读；显式 `publish()` 才使用既有 ExperimentTracker 发布独立 R12 experiment/run。R12 身份绑定 R11 原身份及外壳哈希、证据内容、评价时间和适配器代码身份。JSON 为权威记录，现有 SQLite 仅为索引。

`P7_R12_FORWARD_EVIDENCE_V1` 封套必须包含 `kind`、`window: [start,end]`（UTC 半开）、`max_quote_gap_seconds` 和 `source`。source 包含格式、名称、规范化 JSON 的 SHA-256 与原始 payload。摘要绑定内容而非外部真实性；独立核验必须以另外保管的可信摘要/交易所证据为基础。`max_quote_gap_seconds` 是本次工程采样完整性声明，不是金融样本阈值或交易参数。

类别：

- `HISTORICAL_REFERENCE`：仅方法调试与旧结果核对，不进入新前瞻评价。
- `FORWARD_SHADOW`：提案和离散报价，不存在实际成交收益；不能提升为 R11 `FORWARD_PAPER` 或 Demo。
- `DEMO_CONFIRMED`：要求订单/成交 ID、交易所来源与端点、成交/接收/确认时间、数量、价格、费用/资产、账户/提案绑定、完整性状态和内容摘要。字段齐全只通过结构校验，仍为 `UNVERIFIED_RECEIPT`。

R11 协议按原 tracker 外壳摘要、协议身份和工程定义逐一校验。即使重新计算摘要，也不能改变原协议的审批状态或比较规则。

### NORMALIZED_V1 与未来 M15 兼容契约

未来采集端应提交 source.format=`NORMALIZED_V1`；不导入、不等待 M15 分支。紧凑可执行例子为 [人工输入](../validation/p7-r12/synthetic-shadow.json)。payload 必须含：

- `binding`：account、instrument、strategy、version、interval_seconds、session_started_at、prior_bar_ids。先前已处理事件身份必须保留；重启缺口写入 gaps，不续期、不重新标为 live。
- `bars`：id、opened_at、closed_at、received_at、known_at、decision_at、completed_bar、live。必须冻结后开始，区间连续，闭合后接收/可知再决策，全部不晚于评价时间。
- `proposals`：id、bar_id、market_at、decision_at、captured_at、deadline、side、price、quantity、account、strategy、version、replay。时间、Bar 身份、账户与部署绑定必须一致。
- `books`：同一盘口的 market_at、received_at、bid、ask、bid_quantity、ask_quantity。市场时间严格递增，非交叉报价；候选仅使用市场和接收时间都晚于 capture 的报价。capture 前报价只是基线。
- `fills`：仅 Demo 允许；字段参见上文和 `evaluate()`。receipt 为删除 receipt 字段后的规范化 JSON 摘要。仅接受 BINANCE_USDM_DEMO、EXCHANGE_CONFIRMED、`/fapi/v1/userTrades` 声明；这不是网络真实性认证。
- `gaps`：所有已知重启/采集中断；非空阻止合格结果。
- `ends`：at、ids、reason；保留原始 deadline，终止只缩短观察，不生成补成交。

格式错误直接失败；准入错误保留 issue code。不排序修复、不删除重复、不插值、不缩短窗口后继续放行。离散采样不能证明两次报价之间没有触价；采集端声明和完整性摘要也不能独立证明不存在隐瞒的数据。

### M13 已发布证据

M13 begin 的 market_at 是 Bar 的排他 close 边界，但已发布 CSV 没有独立 Bar open、closed 标志、known_at 和 live 提交凭据。因此适配器不从 source 字符串倒推缺失证明，不把 begin 时间当成 known_at。

唯一真实提案发生在 `2026-11-15T12:27:19.763402Z`，早于 R11 冻结 `12:27:55.334651Z`；后续报价不能把旧提案提升为冻结后提案。复现结果保留 `INVALID_TIMELINE`、`M13_BAR_KNOWLEDGE_NOT_PUBLISHED` 等原因，合格工程指标与金融指标均为 null。原 CSV 不复制，输入记录绑定其紧凑事件摘要。

### 输出语义与工程指标

时间/完整性、样本、receipt 和金融准入分别输出。合法声明为 `VALID_ENGINEERING_OBSERVATION`；时间倒置为 `INVALID_TIMELINE`，其他完整性错误为 `INVALID_EVIDENCE`。零提案或完整性失败为 `INSUFFICIENT_SAMPLE`；合法非空输入为 `NOT_ASSESSED`，因为最低金融样本阈值未批准。真实性始终 `UNVERIFIED_RECEIPT`，金融始终 `NOT_FINANCIALLY_ADMITTED`，metrics 始终 null。

完整输入才输出工程指标：有效 Bar/提案数；Bar 覆盖秒数除窗口秒数；完整报价覆盖提案数除总提案数；中断次数；观察触价（BUY midpoint <= limit，SELL 反之）；盘口候选（BUY ask <= limit，SELL bid >= limit）；未观察到触价的右删失比例；capture 到共同窗口/deadline/已记录终止三者最早边界的持续时间；`(limit / bid_or_ask - 1) * 10000` 距离；已采样 midpoint 相对 limit 的绝对偏离范围。

覆盖要求首尾及相邻报价间隔不超过声明 max_quote_gap_seconds。失败时只有 diagnostics 输入计数与缺口信息，不输出修补过的指标。价格偏离仅为采样范围，不是持仓浮亏、连续路径极值或可成交价格。

### 金融评价准备，未激活

`financial_contract()` 返回阻断项；`financial_preflight()` 检查未来声明是否包含精确四组对照和共同条件，不审批凭据、不运行账户，即使 DECLARED_ONLY 也不激活。

未来必须另行冻结批准版本，包含策略代码/参数、风险版本、数据身份、窗口/频率、资本/初始库存/名义上限、统一费用与滑点、实际资金费结算、固定持有事前数量、滞后目标可知时间、订单超时/部分成交/撤单/风险退出、最低 Bar 和持续时间、经济失败条件及共同终止时间。R09 必须单独冻结，不能隐式纳入 R11。

复用边界：Paper `run_experiment` 产生账户与订单证据；其旧 end 过滤为 inclusive，未来适配必须事先转换到半开窗口。FIFO `attribution` 要求 result.json、trades.csv、daily.csv 与权威 PaperStore 成交相互一致，不能由影子报价制造这些文件。资金费复用 cashflow 和 drawdown，以实际结算时持仓和现金流接线，不能将历史 overlay 视为可执行现金。既有 exposure 对照必须由批准的资本、固定持有规模与滞后目标驱动，不能沿用历史硬编码。

NAV 包含初始资本、已实现/未实现损益并扣费；滑点在成交价中不重复扣除。回撤路径包括初始资本。残余库存共同末价估值，不虚构清仓；持仓年龄截至共同结束。FIFO 完整闭环与风险退出污染单列，资金费、手续费、滑点及资金占用分别归因。

未来判断必须同时回答：

1. 共同资本/敞口的 Grid 与三类对照账户差异，而非闭环数量。
2. 完整闭环与残余库存的 FIFO 贡献，库存尾部是否继续主导亏损。
3. 风险退出前后暴露时间与同等暴露对照，区别减仓与收益质量改善。
4. 成本及实际资金费是否抵消闭环利润。
5. 数据完整性、样本持续时间和预注册失败条件是否足以支持判断；不足则继续 NOT_ESTABLISHED。

无真实合格前瞻样本时不改变金融状态。复现命令和实际测试结果见 [验证记录](../validation/history/README.md) (original `docs/validation/p7-r12/README.md` at `433cd82`)。


## Collected shadow evidence and its limits

M13/M15 observe Grid proposals and discrete best-book updates; they do not place orders or create Paper fills. BUY midpoint touch is not a fill; ask crossing is only an opposite-book candidate (SELL uses bid), not an exchange-confirmed receipt. Receive time, market time, proposal capture, prior completed bars, restart gaps and original expiry must remain distinct. Reproduction entry point: `python -m factorlab.integrations.binance_futures_trading.forward_observation`; evaluation: `python -m factorlab.experiments.grid_forward_evidence`. Use the original protocol/account/strategy/instrument binding and a new output directory.

M15 published 71 books, one proposal, 68 descriptive forward pairs, zero touches/crossings and a right-censored proposal; it stopped `STALE_POLL`. Median effective book gap was 18.3975s, not the configured five seconds. R13's two windows contained 1,107 GET requests, 58 books, two proposals and 50 descriptive forward pairs, zero touches and two censored proposals. R12 rejected both windows: qualified pair count zero. These studies do not estimate execution probability or strategy return.

R11's original `P7_R11_ENGINEERING_V1` remains `PENDING_APPROVAL`; historical studies and later Demo fills do not retrospectively approve it. Financial approval requires a separately frozen immutable version. Later actual Demo fills and the complete F11/F08 offline lifecycle are described in [funding/execution evidence](grid-funding-execution-evidence.md), not inferred from old shadow touches.


## Source and recovery

Source snapshot `433cd82`; original repository paths: `docs/research/p7-r11-forward-validation.md`, `docs/research/p7-m13-forward-execution.md`, `docs/research/p7-m15-forward-shadow.md`, `docs/research/p7-r12-forward-evaluation.md`, `docs/research/p7-r13-forward-evidence.md`. Original study statuses describe their frozen evidence, not blanket restrictions on later studies. Recover original Markdown and locate original study payloads through [history recovery](../validation/history/README.md) and [INDEX.csv](../validation/history/P13-04-INDEX.csv), filtering by original path; Git originals remain available with `git show 433cd82:<original-path>`. New study outputs belong under `results/`.
