# P16-R01 复现与证据边界

最终结论：`NO_QUALIFIED_CANDIDATE`。研究范围关闭，不以失败结果搜索新参数。紧凑证据在 `evidence/`；原始 API 回执、行情、NPZ、逐笔成交、快照与完整账户目录保存在外部研究存储，不提交仓库。

## 留存内容

- `liquidity-carry.json`：全部 27 路流动性账户、成本情景、独立审计、风险与六项原始检验。
- `account-family.json`：全部 27 路基差账户、独立审计与统一 18 项 Holm；股票永续六项缺失不缩减分母。
- `basis-attribution.json`、`risk-attribution.json`：实际资金费、价格/费用、钱包余额、顺序成交错配、机会成本敏感性、Beta 与稳定性。
- `provenance.json`：原冻结配置/输入身份、实际执行源码绑定与注册账户定义。基线提交不等同于基差扩展源码；流动性使用基线 wheel，基差使用 source-bound 本地注册 CPU runner。

`liquidity-carry.json` 保留原先六项输出，其 `holm_status` 是阶段状态；最终修正只以 `account-family.json` 为准。配置的 `PRE_OUTCOME_SPECIFICATION` 是原预定义身份，不因最终结论而改写。基差储备政策单独保存在 `configs/research/p16_r01_basis_execution.json`。

## 外部输入

以下变量均由复现者指向外部目录，不能以仓库紧凑 JSON 替代行情：

- `PERP`：原 30 标的调查集，含 `qualification_manifest.json`、各标的 `bars_1h.parquet`、`funding.parquet`、`current_rules.json`。
- `TERMINAL`：原结束边界资金费回执，同一标的结构，保留真实结算 mark。
- `SPOT`：`collect_p16_spot.py` 采集目录，含绑定协议的 `survey.json`、真实现货小时线、当前规则及拒绝记录。
- `WORK`：新的外部输出根目录，以下阶段输出目录须尚不存在。

全部命令从此仓库根目录执行，使用安装了项目依赖的 Python。原始数据必须匹配 `evidence/provenance.json` 中的身份；换数据属于另一次复现，不覆盖原冻结结果。今日交易规则不是历史时点规则；当前调查集存在存活者偏差。

## 流动性账户

```sh
python -I tools/research/run_p16_liquidity_carry.py --stage freeze --config configs/research/p16_r01_alpha_discovery.json --data "$PERP" --terminal-funding "$TERMINAL" --output "$WORK/liquidity-study"
python -I tools/research/run_p16_liquidity_carry.py --stage export --output "$WORK/liquidity-study" --workers 3
```

原执行 wheel 来自基线 `a230ced87b86027b398ec1da186cc12d9ed74938`，通过 `tools/research/build_research_wheel.py` 构建并安装到独立环境；不得覆盖仍用于原 Shadow 的环境。

```sh
factorlab-research local --manifest "$WORK/liquidity-study/registered/manifest.json" --output "$WORK/liquidity-accounts"
python -I tools/research/run_p16_liquidity_carry.py --stage report --output "$WORK/liquidity-study" --results "$WORK/liquidity-accounts"
```

原冻结源码身份包括当时报告代码，后续仅修正汇总的独立审计调用、UTC 日期映射及缺失估计 JSON 序列化；不改变已执行目标与账户。原始冻结文件保留外部目录，不原地重写使其匹配当前源码。

## 基差账户与全族汇总

```sh
python -I tools/research/prepare_p16_basis_inputs.py --protocol configs/research/p16_r01_alpha_discovery.json --execution configs/research/p16_r01_basis_execution.json --perpetual "$PERP" --spot "$SPOT" --terminal-funding "$TERMINAL" --output "$WORK/basis-inputs"
python -I tools/research/export_p16_basis_accounts.py --inputs "$WORK/basis-inputs" --output "$WORK/basis-registered"
python -I tools/research/run_p16_basis_registered.py --definitions "$WORK/basis-registered" --output "$WORK/basis-accounts"
python -I tools/research/report_p16_accounts.py --protocol configs/research/p16_r01_alpha_discovery.json --liquidity "$WORK/liquidity-study/account-report.json" --basis-definitions "$WORK/basis-registered" --basis-results "$WORK/basis-accounts" --output "$WORK/account-family.json"
python -I tools/research/describe_p16_basis.py --results "$WORK/basis-accounts" --output "$WORK/basis-attribution.json"
python -I tools/research/describe_p16_risk.py --data "$PERP" --liquidity "$WORK/liquidity-accounts" --basis "$WORK/basis-accounts" --output "$WORK/risk-attribution.json"
```

基差每窗独立 10000 USDT，两个钱包各 5000，不转账、不借款。各自初始资本的 10% 触发、20% 恢复储备；任一触发联动减仓。独立部分成交并非原子双腿成交，对冲错配作为失败风险保留。

股票永续仅 140 个满足截面广度的完整历史日，不能支持三个各至少 60 日的非重叠窗口；不构造虚假三窗口。借券及合作方策略的输入缺口见调查报告。

## 验证与持续观察

本轮发布回归覆盖现货客户端、现金本金、独立储备、资金费先后、延迟/并列/缺失、账户重建与日期边界。紧凑证据回归检查 54 个唯一账户、全部审计、18 项预算、六项缺失及最终 Holm 数值。

原 Funding Carry、Shadow 冻结配置、账户起点及运行任务保持不变，持续观察不停止。独立评估完整日修复不自动迁移原定时任务。研究结论不触发部署、额外研究或合并。
