# Cross-strategy risk allocation protocol

## Estimand and cohort

Primary estimand: capital allocation over frozen, already-net V179/V182 USD strategy returns. Source qualification is HISTORICAL_REUSE_PSEUDO_OOS. Their retained acquisition receipts postdate the historical decisions; an allocation simulation with explicitly modeled session-end availability is qualified HISTORICAL_REUSE_MODELED_AVAILABILITY. Strict historical-PIT allocation evidence remains DATA_LIMITED; acquisition timestamps are not backdated. Existing account trading costs remain embedded. This is FIXED_RETURN_REPLAY, not a shared-account execution backtest. Source eligibility requires matching return definitions, timestamps, availability, currency, calendar, account costs and observation coverage. Carry and Grid remain separate cohorts unless those requirements reconcile; no assumed USD/USDT conversion. Missing exposures or execution evidence remain DATA_LIMITED.

The existing historical sample and its disclosed outcomes are reused; this experiment does not create prospective observations or identify new Alpha. Methods are not selected using allocation Test returns.

## Frozen methods and fairness

Equal weight, minimum variance, equal-risk budgeting (risk parity), HRP, historical CVaR95. Equal risk budgeting and risk parity are one effective method, not duplicate independent trials. Custom fixed budgets are supported by the API but are not an additional selected historical arm.

Each method uses initial capital 10,000 USD, 95% investment, 5% zero-yield reserve, identical eligible strategies and incremental capital-transfer cost of 5 bp per dollar transferred (securities-weight L1 convention). Historical net trading costs are not charged again. The common reserve must not be enlarged to manufacture risk reduction. Weights apply to post-transfer-cost NAV; transfer costs are funded before allocation.

Rolling history: last 126 available daily observations; rebalance every 21 eligible observations. Sample covariance, daily arithmetic returns; annualization 252. A decision consumes only observations and availability strictly earlier than that decision. Input observation timestamps identify interval starts; end-mark histories must be shifted explicitly by the evidence adapter, with true availability retained. No zero filling, automatic strategy removal, covariance ridge, constraint relaxation or failed-solve equal weighting.

Upstream skfolio methods must preserve the original optimizer constraints and pass independent post-solve validation. Unsupported mandates and missing optional dependencies remain explicit failures. All attempted methods remain in the declared family.

## Primary inference

Primary effect: annualized volatility(method) minus annualized volatility(equal). Negative means improvement. One-sided null: no risk reduction. One common stationary-bootstrap index path is used for all strategies/methods, 999 paths, mean block length 20 observations, seed 2102. Bootstrap centered effect distribution estimates the one-sided p-value; all four nonbaseline method contrasts are one Holm family, including unavailable tests. Percentile 95% intervals are reported without being relabeled as corrected confidence intervals. Degenerate inference remains unavailable, not significant.

Secondary risk metrics: daily loss CVaR95, maximum drawdown, risk-budget deviation. Paired mean daily net-return differences use Bartlett HAC lag 20 and synchronized bootstrap intervals as economic cost/return improvement diagnostics. Risk improvement and return cost are reported separately; neither simultaneous significance nor a new-method winner is required.

## Joint stress

Fixed-return stress preserves date synchronization. Predeclared cases: baseline, common-correlation increase, volatility 1.5x, common loss, single-strategy loss, and concentration loss where asset holdings permit attribution. Funding reversal requires actual funding-PnL components; liquidity execution stress requires an existing native execution adapter. Without these components the scenario is UNSUPPORTED, not a fabricated return haircut labeled execution. Common sampled blocks are shared across all columns and allocation arms.

## Numerical and engineering acceptance

Analytic Euler risk decomposition including negative contributions, zero and singular variance; signed net versus gross common-asset exposure; unique shared capital, flow timing and missing state; infeasible original constraints and upstream failures; independent same-protocol checks. Existing optimizer, CapitalPolicy and execution regression behavior must remain unchanged.

Use existing Research Runner and ExperimentTracker. Measure elapsed time and process peak memory at historical scale plus P20-04-compatible risk dimensions; preserve hardware, method, sample and dependency metadata. No performance threshold is inferred from one observation.
