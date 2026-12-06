# P21-02 Cross-strategy risk and capital allocation

## Research interpretation

The bounded matched V179/V182 cohort does not establish a corrected volatility-reduction advantage over equal capital allocation. Both strategies are variants of the same equity process; a second strategy label is not independent economic diversification. The source comprises 977 matched sessions; 126 observations are used before allocation, leaving 851 evaluated intervals.

The historical allocation simulation uses explicitly modeled session-end availability, not backdated acquisition receipts. It is HISTORICAL_REUSE_MODELED_AVAILABILITY. Strict historical-PIT and actual shared-account execution evidence remain DATA_LIMITED. Carry/Grid are not pooled with USD equity accounts without comparable currency, calendars, actual capital and execution evidence.

| Method | Net return | Annualized volatility | Sharpe | Maximum drawdown magnitude | Daily CVaR95 | Transfer costs USD | Primary Holm p |
|---|---:|---:|---:|---:|---:|---:|---:|
| Equal | 138.332% | 15.309% | 1.757 | 14.465% | 2.100% | 5.55 | — |
| Minimum variance | 132.166% | 15.171% | 1.720 | 14.946% | 2.102% | 89.51 | 0.188 |
| Equal risk budget / risk parity | 138.294% | 15.308% | 1.757 | 14.467% | 2.100% | 6.01 | 0.188 |
| HRP | 138.251% | 15.307% | 1.757 | 14.469% | 2.100% | 6.76 | 0.188 |
| CVaR | 136.179% | 15.335% | 1.737 | 14.405% | 2.111% | 101.99 | 0.640 |

Minimum variance lowers annualized volatility by 0.1375 percentage points, but its stationary-bootstrap 95% interval is [−0.3076, +0.0194] percentage points and the four-contrast Holm p is 0.188. Its mean daily net-return difference is −0.00003164, HAC standard error 0.00001353, with synchronized bootstrap interval [−0.00005889, −0.00000652]. Lower realized volatility therefore comes with lower return and substantially more capital-transfer friction; it is not new Alpha. Risk parity and HRP are nearly equal weight in this highly similar two-strategy cohort. Full-history strategy correlation is 0.99799; 95%-tail conditional co-exceedance is 46/49 = 0.93878 and both lose on 43.091% of sessions. At equal capital fractions of 0.475, daily volatility contributions are 0.00479194 and 0.00469509 (50.510%/49.490% shares). These descriptive 977-session diagnostics are separate from the 851-interval evaluated allocation returns. CVaR optimization of historical tails does not guarantee lower subsequent volatility or realized CVaR.

The mean L1 risk-budget-share deviation is approximately 0.00773 for equal/HRP, 0.00000100 for risk parity, 0.97868 for minimum variance and 1.00000 for CVaR. Only risk budgeting promises a budget objective; deviations in other methods are diagnostics, not mandate violations.

## Engineering implementation

`factorlab.research.cross_strategy` separates account equity, strategy attribution, actual positions/fills and target weights. Unique account/pool equity prevents duplicating shared capital. External flows use a closing-flow convention; ambiguous intraperiod flows require a different explicitly prepared return series. Shared strategy returns use attributed net P&L over actual employed capital, never copies of full-account NAV. Shared attribution can be reconciled against one account and explicit unallocated P&L.

Risk diagnostics reuse DenseRisk/StatisticalRisk operations. Negative Euler contributions remain negative; singular covariance needs no inverse; zero portfolio volatility gives unavailable marginal/component shares. Missing returns/positions, incomparable economic definitions and unsupported scenarios retain diagnostic states. PCA factors are not relabeled as economic styles. Asset net exposure sums signed holdings; gross exposure sums absolute strategy positions before netting.

The existing PortfolioOptimizer now has lazy research-side risk_budgeting, risk_parity, hrp and cvar objectives. Original preparation and final constraint checks remain common to every method. Upstream raw solutions are not normalized, projected or replaced with equal weight. Unsupported method mandates reject explicitly. Unit-investment methods transform variables and bounds by the declared investment, including intersection with the implied unit-budget cap; this is not post-solve normalization. RiskBudgeting uses positive objective scaling to condition decimal-return covariance without altering its optimum.

The optional `research-skfolio` extra targets skfolio 1.15.10, independently of production dependencies. Public `cross_strategy` tasks reuse Research Runner admission, workers, result bundles and ExperimentTracker. Definition/data are explicit named JSON inputs; no second scheduler, tracker, risk database or production allocator is introduced.

## Mathematical definitions

For strategy capital weights w and covariance Sigma: variance is w' Sigma w, volatility sigma is its square root, marginal volatility is (Sigma w)i/sigma, component volatility is wi(Sigma w)i/sigma and contribution share is wi(Sigma w)i/sigma². Components sum to sigma when sigma is positive. Zero sigma makes volatility derivatives/shares undefined.

Empirical VaR/CVaR use the existing loss-tail convention on the declared observation period; they are not square-root annualized. Drawdown follows the existing signed minimum NAV/peak−1 convention. Joint tail dependence reports empirical conditional co-exceedance probabilities and tail counts, not an identified asymptotic copula coefficient.

Capital replay tracks drifted actual sleeve capital and reserve cash. At rebalance, post-cost NAV V solves V + fee_rate*sum(abs(V*w−old_capital)) = pretrade_NAV. Incremental transfer costs are charged once; original strategy net costs remain embedded. It models allocation of fixed return streams, not changed fills, capacity, margin or underlying trading behavior.

## Evidence and reproducibility

The frozen [protocol](PROTOCOL.md) sets 95% investment, equal reserves, 5-bp L1 transfer costs, 126-session estimation and 21-session rebalance. The primary one-sided test is annualized volatility(method)−volatility(equal)<0, with 999 synchronized stationary paths, mean block 20, seed 2102, one four-contrast Holm family. The null-centered bootstrap compares delta_boot−delta_observed against delta_observed. Net-return contrasts use HAC lag 20 and synchronized bootstrap intervals. No method or metric is selected from Test results.

`tools/research/run_cross_strategy_evidence.py` consumes existing account parquet evidence. `tools/research/prepare_cross_strategy_smoke.py` prepares separate synthetic acceptance inputs for the public runner. Full historical outcomes reside externally at `D:/Code/FactorLab-local/p21-02-historical-v2`; compact numerical/inference/performance receipts are retained here. The first bounded run retained an HRP bound-translation failure; it was corrected before the second complete run, without changing the frozen method family or financial protocol.

The completed 977x2, five-method, 999-bootstrap study including fixed-schedule return stress took 6.190 seconds, process lifetime peak working set 266,166,272 bytes. This is a single-process measurement, not a statistical speed guarantee. P20-04 risk-operator/storage baselines remain the relevant larger-universe comparison; no unmeasured micro-optimization was added.

Synchronized stress preserves common dates and shocks. Funding reversal, asset-loss attribution and liquidity execution are unsupported where actual component/execution evidence is absent. Fixed scheduled allocations stressed on transformed returns remain FROZEN_ALLOCATION_RETURN_STRESS, not signal-recomputed or actual shared execution.

Numerical acceptance includes independent analytic risk parity/budget solutions, an independent CVaR epigraph LP and HRP comparison, negative/zero/singular Euler examples, actual exposure netting, cash/flow identity and strict timing. Related optimizer, CapitalPolicy and execution regressions passed 270 tests in 31.260 seconds (regression-tests-final.xml); focused numerical acceptance passed 52 tests (numerical-tests.xml). The provenance-pinned installed wheel at commit 6f47d154e1b7fd2e637eede6a5f76b23eebde7b2 completed public CPU dispatch, all five synthetic allocation arms, tracker registration and the result bundle in 5.547 seconds. The worker loaded site-packages under isolated Python, not the source checkout. See installed-dispatch.json for the compact receipt. Fresh-process 20/100-strategy benchmarks completed all eight method/size cells; measured process peaks were 173.95–204.95 MiB (performance.json).
