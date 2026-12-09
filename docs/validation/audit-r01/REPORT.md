# AUDIT-R01 金融与统计正确性整改

基线：`88437634662f21ccfebf0d79b81be7694afd3162`。

15 项必办金融发现已完成最小必要修改和独立审查。逐项修改、测试与历史处置见 `remediation-status.json`；原结果与修正身份的关联见 `historical-impact.json`。

联合定向回归：128 passed、4 failed、2 skipped，1 条现有协方差 reference-kernel 性能告警，耗时 366.70 秒。4 个失败均为树分类器生命周期训练缺少 `lightgbm`／`xgboost`，2 个既有可选测试因相同依赖跳过。金融反例与相关执行、统计测试无失败。审查后新增的双顺序 fold 对齐反例在独立运行中通过。

### 缺失依赖定向补验

复用科研环境 `D:/Code/FactorLab-worktrees/_runtimes/audit-r03-research`（Python 3.14.0、LightGBM 4.6.0、XGBoost 2.1.4、NumPy 2.3.5、pandas 2.3.3、scikit-learn 1.7.2、pytest 8.4.2）。树模型版本符合项目 research extra。该环境最初缺少交易日历，在科研环境内按项目 `exchange-calendars>=4.11,<5` 补装 4.13.4 及其依赖，未修改项目或生产依赖。

仅补跑原失败、跳过及被排除项：

```sh
PYTHONPATH=src "$RESEARCH_PYTHON" -m pytest tests/test_model_lifecycle_tasks.py -q -k 'lightgbm or xgboost'
PYTHONPATH=src "$RESEARCH_PYTHON" -m pytest tests/cross_market/test_model_factory_equivalence.py::test_fit_predict_state_serialization_and_trusted_load tests/cross_market/test_research.py::test_us_four_models_topk_execution_e2e -q
# 科研环境补装日历依赖后，仅重跑尚未通过的端到端项：
PYTHONPATH=src "$RESEARCH_PYTHON" -m pytest tests/cross_market/test_research.py::test_us_four_models_topk_execution_e2e -q
```

`RESEARCH_PYTHON` 指向上述环境的 `Scripts/python.exe`。原 4 项失败、2 项跳过全部通过：6 passed、10 deselected，4.50 秒，7 条 LightGBM 特征名提示。跨市场序列化 8 项通过；四模型端到端项首次因缺少日历包失败，补齐后 1 passed，38.47 秒。最终补验 15 项全部通过，无剩余实际失败或依赖跳过。保留上文初次回归结果，不将分次补验冒充一次全套通过；未重复既有金融回归或历史研究。

原联合命令：

```sh
PYTHONPATH=src python -m pytest tests/research/test_audit_r01_shared.py tests/research/test_audit_inference_boundaries.py tests/research/test_alpha_workflow.py tests/research/test_cross_sectional_neutrality.py tests/research/test_cross_sectional_statistics.py tests/research/test_cross_sectional_study.py tests/research/test_model_history_sampling.py tests/research/test_portfolio_dividend_execution.py tests/research/test_execution_backtest_phase3.py tests/research/test_binance_champion_research.py tests/research/test_multi_mechanism_overlay.py tests/research/test_champion_selector.py tests/test_model_lifecycle_tasks.py tests/cross_market/test_audit_financial_truth.py -q
```

本次不重放无触发证据的研究，不覆盖负结果，不创建因果替代策略，不修改生产部署或启动后续专项。

## 共享账户

AUD-A-008 保留固定 `dev_b` 反波动权重对照，不新增策略。每个应用结果记录实际校准截止；只有应用首日严格晚于该截止才具有因果排名资格。重叠历史区间保留原收益，但标记 `noncausal_calibration_control`，不进入 `alpaca_causal_ranking_candidates`。

AUD-A-027 在现金竞争计算前排除非有限、零及负执行报价，并按原有策略顺序预分配 symbol 共享成交容量，避免多个袖套把同一容量重复计入现金需求。非比例执行仍遵守原有执行顺序。

最小金融反例验证：无效报价与有效买单竞争时，有效单获得全部可用现金；同 symbol 多袖套与另一 symbol 竞争时，以真实共享容量计算共同现金缩放。校准测试同时覆盖截止早于、等于应用首日，并验证长期重叠对照被排除。

定向回归：`PYTHONPATH=src python -m pytest tests/research/test_audit_r01_shared.py tests/research/test_p10_04_external_validation.py -q`，30 项通过。随后合法 OHLC fixture 的 4 项反例通过；独立审查未发现问题。

## 跨市场

AUD-A-002 去掉 REV 在 FactorScore 工厂中的第二次取负，用真实上涨、下跌价格验证反转排序。AUD-A-014 在重建 grid 前拒绝源行缺失 availability；重建缺行不被误认作缺 provenance 的源观察。两个执行入口均拒绝显式缺失的 signal_at。AUD-A-025 按候选数量收费，在合法数量格点中搜索可负担买量，仍使用扣除结算锁定后的可用现金。

跨市场回归 291 项通过，9 项未执行；初始全套运行揭示 LightGBM/XGBoost 未安装，排除包含它们的序列化组和四模型集成项后通过。集成后金融反例与工厂等价测试 98 项通过，8 项序列化组未执行。

## 时间资格、成交与统计

显式决策时钟现在要求真实 availability 列；原生命周期入口已传递该列，不另建 session 推断规则。支持的现金分红在除息日先调整交易所参考价；`10 − 1.2 = 8.8` 的合法卖出与真实跌停 `7.92` 分别验证。价格、比例和 tick 全链使用 Decimal，包含 `1.65` 半分边界，并保持 `.BJ` 拒绝。

Binance 挂单比较使用未成交剩余量；撤单释放资金后，重新读取账户并计算目标、差额及 guardrail，覆盖部分成交、改价和缩小目标。现有同状态权益恒等式仍不是独立账本核验，已标记 TODO。

选择资格按选择截止计算，后续执行资格独立约束回放。离散 ES 使用精确尾部概率质量，保留 signed-return 与 loss 的金融区别；选择去冗余窗口采用半开区间。统计 coverage 保留原计划计数，日历空槽与检验族不删除；配对 HAC/MBB 接收 fold 段，避免跨段构造依赖。组合风险仅让非零持仓对贡献，非零持仓缺协方差仍遵守既有 missing 政策。

时间与成交反例及相关回归共 57 项通过；独立审查未发现问题。统计反例、overlay 与 champion-selector 回归 36 项通过，原有协方差 reference kernel 性能告警 1 项。独立审查发现一致性门槛的非重叠块仍按拼接数组对齐，可能遗漏后续 fold；已改为按每个连续段起点对齐。加入正负 fold 调换顺序后比例均为 0.5 的反例，10 项统计边界测试通过；复核确认修复，六项统计审查无剩余发现。

## 历史结果筛选

逐项证据和原结果关联见 `historical-impact.json`。P14-04 的全跨度资格约束已确认；原归一化行情、funding 与 terminal 原始数据未找到，因而不能计算修正后的资格／选择，原空选择及负结果保留。文件列出缺失输入身份和需复核的结果族，不推断选择仍为空。

P10-04 的 `twenty/risk_budget_inv_vol_3` 已建立独立修正身份记录：保留原指标，将其标为事后校准诊断并排除因果排名与优越性主张，不重放收益。原结果仍可定位。

A007 对可定位的 36 条历史机制收益流重新计算离散尾部指标，CVaR 均未变化；另一个报告引用的 remediation/performance 输入缺失，不与已验收益流混同。P11-05 标准测试 fold 相邻，不命中 A016 的折间空槽条件；已查 P10-04 strategy_order 结果不命中 A027 的 proportional_cash 条件。

A015 缺少重算端点选择所需因子矩阵；A026 留存表的 10 个生命周期中有 3 个零成交撤买单，但缺少现金、预留和目标快照，不能据此确认旧目标缩量；A035 引用的明细数据目录不存在。其余候选也逐项记录触发条件和所缺字段。未命中或缺原始输入的记录不伪造重算、不重放全部研究；原始结果保持不变。
