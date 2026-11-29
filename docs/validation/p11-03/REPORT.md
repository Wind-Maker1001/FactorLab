# P11-03 — Multi-market mechanism research

## Frozen economic question

Do causal trend, reversion, cross-sectional and risk-control mechanisms survive fees, slippage, realized funding and shared-account execution, rather than merely rank well on reused history?

The [frozen contract](../../../configs/research/p11_03_multi_mechanism_frozen.json) pins 24 candidates, two parameter neighborhoods per mechanism, a 10,000 USDT account, 1× maximum target gross and 15% ex-ante annual volatility target. Historical rules are conditional current-rule assumptions, not audited historical exchange rules. Independent post-candidate-freeze OOS must accumulate at least120 complete days; historical rolling tests cannot substitute for that requirement.

## Data qualification

[Data qualification](data-qualification.json) retains complete responses, exclusions and observed coverage. BTCUSDT, ETHUSDT and SOLUSDT each have26,304 consecutive closed hourly bars and3,288 observed funding events, including settlement mark prices. The scored panel uses only full UTC days. Public raw responses and request receipts are retained externally with the pinned source files.

NVDAUSDT is excluded from the common primary panel: its first returned hourly bar and four funding events precede the current exchange metadata's onboard time. The original records remain retained. Its previously audited windows were already consumed by R10/R11/S02-F01 and P10-04, and cannot be relabeled fresh.

Current exchange-rule snapshots do not establish historical minimum-notional, precision or fee-tier validity. The frozen baseline assumes5bp per-side fees plus3bp adverse slippage, applies actual observed funding, and reports doubled-friction and execution-stress cases. These are conditional economic scenarios, not observed L2 realizations.

## Validation protocol

Expanding folds use365 training days,7 purge days,90 validation days,2 embargo days and60 test days, stepped by60 days. Each validation-selected finalist list is persisted before opening its test. Tests are disjoint; positions start from cash and pay terminal liquidation costs. Unfilled residuals are recorded rather than forgiven. Signals use only closed history and execute at the next bar open.

All24 definitions remain in the comparison family, including failures and nonfinalists; market/fold/comparator claims are counted conservatively. Four validation-rank policies can be followed through all test folds without inventing returns for windows where a particular mechanism was not selected. A mechanism-only correlation matrix uses actual common observations, never fills its absent OOS windows with cash.

PaperBroker supplies the shared collateral, fill and funding accounting. Ranking signals are executed in one multi-asset account, with sells preceding buys, previous-bar volume limits and quantity/notional rules. Partial remainders are canceled and explicit future rebalance signals can retry. Filled-order participation alone is not used to certify intended capacity.

## Financial conclusion

**INCONCLUSIVE; no deployment candidate.** The frozen selection policies do not establish a net advantage over cash. The highest validation-ranked policy loses 4.45% across 600 historical test days; only rank 3 earns a positive compounded return, and its paired, family-adjusted uncertainty interval includes zero. Selecting rank 3 after seeing that outcome would be another search, not an independent confirmation. The original campaign recorded `INSUFFICIENT_FRESH_OOS`; the operational confirmation state is [NO_FROZEN_CANDIDATE](independent-oos.json), because no candidate qualified for a new independent confirmation freeze. This is not a candidate merely waiting for 120 days.

The registered CPU batch used source commit `047c60eb2c5d397a86d7b5618308cce4e00f13ef`. It completed in 148.46 seconds including batch overhead, with 10 folds, 165 successful test cells and 15 retained failures. All 24 candidates received validation evaluation in each fold; only four validation-locked finalists plus CASH/BH received each fold's three test cases. These are not 24 complete mechanism-specific test histories. The scored test calendar is 2025-03-08 through 2026-10-28 UTC; the last half-open boundary is 2026-10-29. The panel begins 2023-11-30 UTC.

| Frozen validation-rank policy | Test days | Compounded net return | Maximum drawdown | Positive paired blocks |
|---|---:|---:|---:|---:|
| 1 | 600 | −4.45% | 14.96% | 28.33% |
| 2 | 600 | −7.29% | 15.91% | 28.33% |
| 3 | 600 | +2.63% | 14.25% | 36.67% |
| 4 | 600 | −26.48% | 34.26% | 31.67% |
| CASH | 600 | 0% | 0% | — |

Each fold replays a fresh 10,000 USDT account. Compounding the daily percentage returns describes an indexed selection-policy curve, not a continuously resized, independently replayed account. Summed USDT contribution and fee tables instead sum these fixed-capital fold accounts.

[Net equity and drawdown](figures/equity-drawdown.png) show ranks 1 and 2, with [daily source returns](figures/equity-source-returns.csv). All four rank streams are retained in [results](results/). No curve bridges failed BH windows.

## Mechanism, costs and generalization

Breakout is frequently selected because its sparse exposure limits losses in validation, not because it has demonstrated positive test alpha: the 24/168-hour and 72/504-hour variants average −0.506% and −0.269% per selected 60-day test, respectively, over four folds each. Mean-reversion variants also lose in their selected tests: range reversion averages −11.92% over one selected short-neighborhood fold and −4.95% over one long-neighborhood fold. These small, different selected samples are not an all-calendar head-to-head experiment.

Short-neighborhood cross-sectional mechanisms have positive selected-window averages: relative strength +10.08% over two folds, rank-risk +9.39% over two, and cross momentum +12.07% over one. Their longer-neighborhood counterparts lose approximately 3.27–4.33% per selected fold. This is parameter/window instability, not evidence that the short parameter is a robust winner. The [cost and neighborhood table](figures/cost-sensitivity-table.csv) preserves exact candidate identifiers and the selected test samples.

For the rank-1 selection policy, the mean 60-day test return is −0.382% at baseline, −0.721% at doubled costs and −0.504% under execution stress. Aggregate per-fold fees rise from 208.10 to 415.53 USDT under doubled costs; funding is −71.06 and −70.83 USDT respectively. Funding and fills change with the realized positions; doubled costs are not implemented by subtracting a fixed surcharge after an ideal simulation. Execution stress can outperform doubled costs because altered fills and delayed exposure can avoid losses; that is not evidence that worse execution improves the mechanism.

[Cost sensitivity](figures/cost-sensitivity.png) reports each mechanism only in its actually selected tests. Rank 1's maximum daily observed gross is 0.723 at baseline, below 1×. Daily observations do not certify an intrabar bound. Intended participation and capacity metrics remain in every test row; they must not be inferred from filled volume alone.

Single-instrument transfer of rank-1 definitions averages −0.175%, +0.018% and +0.127% per fold for BTC, ETH and SOL. Removing BTC, ETH or SOL still gives negative mean fold returns (−0.315%, −0.126%, −0.134%). These are re-executed restricted-universe portfolios, not the sum of standalone accounts. The all-asset rank-1 attribution is BTC −62.95, ETH +297.70 and SOL −616.29 USDT across fixed-capital folds: only ETH contributes positively, so its positive-contribution share is 100%, exceeding the frozen 60% ceiling. The different SOL transfer and attribution signs reflect re-ranking and shared risk budgets when the universe changes.

[Asset contribution](figures/asset-contribution.png) and [generalization.csv](results/generalization.csv) therefore reject a cross-asset robustness interpretation. The same market panel contains three crypto perpetuals; it is not independent evidence from an equity market. NVDA remains a separately reported incumbent-contract control.

Training-threshold state diagnostics for rank 1 have 212 bull, 137 bear, 110 high-volatility and 141 range test days. Mean net daily returns are +0.0808%, −0.0566%, −0.0803% and −0.0285%, respectively. State priority is high volatility, bull, bear, range. The bull gain is not a state-selection trading rule: these are frozen diagnostics, and choosing only favorable states after this run would invalidate the test.

Risk-overlay candidates are risk controls, not established new alpha sources. All active families share a volatility ceiling. The original `vol_target` allocation is broad-market rather than a same-base paired trend overlay, so its result cannot establish incremental overlay value. The separately [frozen F01 supplement](overlay-ablation/frozen-definition.json) supplies six original bases with four dynamic overlays and four training-calibrated static controls; its formal historical execution completed all 1,620 cells without failures. The original campaign and rankings remain unchanged.

## F01: same-base overlay ablation

The [supplement report](overlay-ablation/report.json) records 1,620 completed cells, zero failures and 48 primary contrasts: six original bases, nine arms, ten folds and three cost cases. All static controls were calibrated from training decision schedules before supplemental test replay. This is observed-history mechanism validation, not fresh independent OOS. [Full metrics](overlay-ablation/metrics.csv), [600-day aggregates](overlay-ablation/aggregate-metrics.csv), [calibrations](overlay-ablation/calibrations.json), [cost contrasts](overlay-ablation/descriptive-comparisons.csv) and [state diagnostics](overlay-ablation/states.csv) retain the complete comparison.

**No overlay establishes independent incremental value after the frozen family correction.** None of the 48 contrasts has a strictly positive adjusted lower bound for both HAC/block-bootstrap mean evidence or for the risk-adjusted score. The [paired evidence](overlay-ablation/paired-comparisons.json) preserves all intervals, including degenerate zero differences rather than inventing statistical evidence.

The added 10% volatility overlay B is identical to its corresponding training-calibrated static control in these six realized books: the public 15% ceiling already determines the active base risk, so attenuation reproduces static scaling. Its lower drawdowns are exposure reduction, not evidence of dynamic timing alpha. Market-state overlay C improves baseline net return over both A and its static control for all six bases descriptively, but not with family-adjusted confirmation. For example, long-neighborhood trend returns 21.06% under C versus 17.22% under A and 15.19% under static_C; maximum drawdowns are 9.01%, 10.32% and 9.39%. Funding overlay D is mixed relative to static_D, while composed E often lowers absolute risk primarily through much smaller exposure. Across equally weighted base/fold cells at base costs, mean hourly exposure is 0.192 under A, 0.128 under both B/static_B, 0.155 under C versus 0.156 under static_C, and 0.065 under E versus 0.056 under static_E. C's descriptive gain over static_C occurs in all six bases in all three cost cases, despite mean fees of 26.17 versus 24.85 USDT per cell; this is a timing hypothesis worth distinguishing from merely holding more cash, not confirmed incremental value. D's mean funding debit is 4.28 versus 5.10 USDT under static_D, but its fees rise to 23.78 versus 16.87 USDT and its realized mean exposure is higher (0.122 versus 0.106). Funding savings alone are not net alpha. A smaller drawdown alone does not establish incremental financial value.

[Paired equity/drawdown panels](overlay-ablation/figures/dual_ma_72_504-paired.png) display A, each overlay and its own static control with separate styles and source tables. [Independent financial audit](overlay-ablation/independent-audit.json) reconciles 14 random/extreme/stress cells using FIFO plus separately reconstructed derivative cash and event-time funding; all pass the 0.000001 USDT tolerance, with maximum observed absolute error 0.00000000000364 USDT. These are bookkeeping checks, not proof of profitability.

## Dependence, statistical uncertainty and conditional risk

Ranks 1 and 2 have approximately 0.97 common-calendar daily-return correlation, despite different validation ranks. [Correlation figure](figures/correlation.png) and [matrix](figures/correlation-table.csv) show this redundancy. Among mechanism histories, breakout neighborhoods have correlation 0.910 over 240 common observations and conditional joint lower-tail correlation 0.818 from eight joint-tail observations. Other pairs often have no common selected dates or too few joint-tail observations; null is not zero dependence. Full counts and tail diagnostics remain in [dependence.csv](results/risk/dependence.csv).

The conservative multiplicity family is 1,920. Each paired test uses 384,000 moving-block bootstrap replicates and existing HAC evidence. Rank 3's annual mean improvement is +2.40 percentage points, but its family-adjusted daily mean interval spans approximately −0.104% to +0.164%, and its risk-adjusted score interval spans −0.496 to +0.397. It also misses the 60% positive-block condition. All four rank policies are rejected by the unchanged Champion Selector. The recorded bootstrap boundary diagnostic is `insufficient_bootstrap_tail_resolution` because the floating-point tail count evaluates to 4.9999999999954525 rather than 5; no promotion conclusion depends on this conservative boundary rejection.

Existing GBM, moving-block bootstrap, regime and jump engines fit the initial training net-return series only. GBM/MBB/jump each converge for 21 candidate histories; regime converges for 11 and retains `insufficient_training_support` for 10. Five independent seeds and the frozen half-width/change conditions govern stopping. The [model-separated risk figure](figures/conditional-risk.png), [scenario table](results/risk/scenarios.csv) and [risk contract/results](results/risk/risk.json) retain path counts, devices and uncertainty.

These are one-day conditional net-return distribution simulations, not a rerun of dynamic trading, exchange liquidity or future funding. Their intervals measure Monte Carlo error, not uncertainty about the historical training distribution or independent financial validity. Jump probability is a stress assumption, not an estimated event frequency. Repeated simulation does not create additional historical tail observations. No matched accelerator speedup justified offloading this approximately 148-second CPU workload; Colab use is 0 CU against the 10 CU ceiling.

## Execution failures and independent financial audit

All 15 failed cells are BH in folds 02, 03, 05, 09 and 10, in all three cost cases. [Deterministic event diagnostics](bh-lifecycle/original-bh-diagnostics.json) reproduce all 15 failures: opening orders complete, subsequent funding exhausts the remaining cash-minus-entry-collateral buffer, and the terminal reduce-only submission is rejected with `InsufficientCollateral`. Unrealized gains do not replenish this broker's available collateral; several failing paths have substantial positive unrealized P&L. No pending opening reservation remains at rejection. This is an entry-notional collateral contract, not exchange maintenance-margin liquidation. The original failures remain unchanged, not deleted, zero-filled or treated as completed profitable controls. BH's five successful base folds average −10.43%, but that surviving subset is not a valid full-calendar benchmark. The separately [frozen F02 supplement](bh-lifecycle/frozen-definition.json) defines strict fixed holdings with explicit termination and an 80%-gross reserve-managed holding control. Its formal execution completed all 60 cells and 3,600 daily marks. Neither matched BH superiority nor matched incumbent superiority is established by the original campaign.

The existing independent FIFO helper plus separately reconstructed funding settlements reconciles 13 saved test cells: seeded random samples, best/worst terminal returns and execution-stress cases. Every sampled terminal NAV and funding balance agrees within 0.000001 USDT; [audit records](results/independent-audit.json) retain each difference. This confirms sampled bookkeeping, not population profitability or every unsampled execution. Purposeful tail samples are not used to estimate event probabilities.

The first registered launch failed before simulation because the isolated environment lacked declared `psutil` metadata. Its failed directory remains retained; installing the declared research extras allowed the same frozen inputs to run in a new directory. No financial thresholds or candidate definitions changed.

## F02: complete benchmark lifecycle

The [lifecycle report](bh-lifecycle/report.json) retains all 60 cells: two contracts × ten folds × three costs, with no unexplained failed cells. BH-A fixes opening quantities and never actively rebalances; BH-B starts at 80% target gross, reduces causally when available cash falls to 10% of initial capital or marked gross exceeds equity, and targets a 20% reserve without rebuying. Funding precedes exact-time fills; terminal fills use the true final-close time, normal friction and shared volume limits. No collateral check is weakened and no capital is injected.

BH-A terminates into unresolved-obligation valuation in 5/10 base folds and 6/10 in each stressed case. From default, no trades occur; subsequent prices and funding value residual liabilities only. The complete calendars and actual equity remain in [daily records](bh-lifecycle/daily-returns.csv), [terminal states](bh-lifecycle/terminal-states.json) and [lifecycle panels](bh-lifecycle/figures/base-lifecycle.png). Its full-calendar investable return is undefined, not zero. Across the ten separately funded 10,000-USDT accounts, base terminal valuations sum to 101,878.91 USDT; that includes unresolved contracts and is **not** a realizable 1.88% investment return or a continuously executable BH index.

BH-B completes all 30 cost/fold paths with paid exits. Its 600-day compounded index returns −3.22% at base costs, −4.46% at doubled costs and −5.63% under execution stress; maximum drawdowns are 55.45%, 55.70% and 55.58%. The base annual arithmetic mean is +8.15% despite the negative compounded result: high volatility and geometric drag matter. Base aggregate fees are 80.56 USDT and funding −380.20 USDT across the ten fixed-capital fold accounts. A 20% collateral buffer prevents observed admission defaults but does not make the holding policy meet the original 20% drawdown gate.

The [same-calendar comparison](bh-lifecycle/comparison/summary.csv) reuses all four original rank streams and CASH. The declared family remains 30; 15 BH-A contrasts are explicitly `NONINVESTABLE_TERMINATED_BENCHMARK`, while 15 BH-B comparisons use 20,000 paired block resamples and HAC with family correction. Every BH-B paired mean interval spans zero. Rank 3's +2.63% base compounded return exceeds BH-B descriptively, but its original cash-relative and stability gates remain failed; no promotion follows from a weaker benchmark. The [complete evidence](bh-lifecycle/comparison/paired-comparisons.json) and [per-fold obligation valuations](bh-lifecycle/comparison/benchmark-valuation.csv) preserve these distinctions.

All 60 terminal reconciliations and all [3,600 daily reconciliations](bh-lifecycle/daily-audit-summary.json) pass independent FIFO, derivative-cash and funding reconstruction at 0.000001-USDT tolerance. [Per-cell metrics](bh-lifecycle/metrics.csv) retain tails, turnover, holding duration, actual friction, hourly exposure, collateral utilization and triggers. Investment-return metrics are deliberately undefined after default rather than computed from noninvestable liability valuations.

## Fixed-grid incumbent

The [incumbent comparison](incumbent-comparison.json) replays the original NVDA fixed-grid contract on its already consumed 193-day window and original 10 USDT capital, rather than scaling orders mechanically to 10,000 USDT. Baseline terminal equity is 7.583242 USDT (−24.17%, maximum drawdown 26.99%); doubled costs give 5.843080 USDT (−41.57%, maximum drawdown 45.60%). Fees are 0.256898/0.477072 USDT, slippage 2.932230/2.936372 USDT, and funding −0.018030/−0.050676 USDT. Exit failures are 0/52 and 1/49, with 0.04 NVDA residual in the latter case. Both exhaust the original loss budget.

Embedding that unchanged 10-USDT sleeve beside 9,990 idle USDT gives account effects of −0.02417%/−0.04157%, not proof of 10,000-USDT deployable grid capacity. Different symbols and dates prevent paired superiority claims against the BTC/ETH/SOL campaign.

## Provenance and independent validation boundary

The machine-readable [campaign report](results/report.json), [manifest](results/manifest.json), [fold locks](results/folds.json), [all candidate rows](results/candidate-results.csv), [failures](results/failures.json) and [Champion decisions](results/champion-cash-comparison.json) are committed alongside the report. Input identity and source receipts are pinned by the frozen contract. Large OHLCV/funding arrays, per-cell fills and raw responses remain at these artifact locations:

- `D:/Code/FactorLab-local/evidence/p11-03-data-20261129/binance_public_mainnet`
- `D:/Code/FactorLab-local/evidence/p11-03-frozen-20261129`
- `D:/Code/FactorLab-local/evidence/p11-03-wheel-20261129`
- `D:/Code/FactorLab-local/evidence/p11-03-formal-20261129` (retained pre-simulation failure)
- `D:/Code/FactorLab-local/evidence/p11-03-formal-20261129-run2` (completed batch, per-cell execution and audit)

Local artifact paths identify retained storage, not a publicly hosted download. Historical data consumption is explicitly reused/pseudo-OOS. At least 120 complete days after a genuinely frozen final candidate, with sufficient independent tails and all unchanged promotion gates, must be observed before reconsidering deployment. No strategy package is produced from this campaign.

## Supplemental delivery and confirmation state

[Delivery status](delivery-status.json): `HISTORICAL_STUDY_ACCEPTED=true`, `OVERLAY_ABLATION_ACCEPTED=true`, `BENCHMARK_LIFECYCLE_ACCEPTED=true`, `HISTORICAL_RESEARCH_DELIVERY_COMPLETE=true`. `FINANCIAL_CONCLUSION=INCONCLUSIVE_NO_DEPLOYMENT_CANDIDATE`; `CHAMPION_PROMOTED=false`; independent confirmation is `NO_FROZEN_CANDIDATE`, not a frozen candidate waiting 120 days. Original 24 definitions, rankings, ten folds, 600 days, 165 successful cells, 15 failed cells and 13 audit samples remain intact.

The supplements answer the missing economic questions: no overlay has confirmed independent incremental value; volatility-control risk improvement is static exposure reduction in this panel; original BH failures arise from funding-depleted entry-collateral buffers and terminal order admission; reserve-managed BH is executable here but still has roughly 55% drawdown. Neither revised benchmarks nor favorable descriptive overlay results overturn the original selection decision. Historical engineering/research is complete; independent confirmation requires a newly justified candidate and an actual prospective freeze, rather than merely passage of time after this research freeze.

Execution source is `79c26dbdb424efc1e8a3f5926e90f26d1cf7ee55`, with [freeze timestamp](supplement-freeze-record.json), [registered manifest](supplement-manifest.json) and [source review fixes](supplement-source-review.json). F01 took 472.95 seconds including task overhead; F02 took approximately 534 seconds internally. The targeted core/registered regressions passed 136 tests; final overlay/lifecycle metric tests passed 24, and two comparison tests cover origin-inclusive drawdown and full-calendar default handling. Supplemental artifacts, per-cell fills, snapshots and daily audits remain at `D:/Code/FactorLab-local/evidence/p11-03-supplement-20261129/`. All compute was local CPU, with 0 Colab CU.

Research boundaries:
- 不操作 Azure 正在运行的交易实例。
- 不运行真实资金交易。
- 不重复创建研究框架。
- 不使用未来数据。
- 不伪造独立 OOS。
- 不静默删除亏损路径或异常样本。
- 不将模拟路径统计显著性等同于金融有效性。
- Colab 使用既有额度控制和释放流程，不擅自购买计算资源。
- 不得降低原定标准以制造优胜策略。
- 不得在 Azure 生产执行节点运行历史回测、蒙特卡洛或模型训练。
- 不自动合并。
- 不得仅将剩余任务记录为 TODO 后结束。

## Reproduction

Acquire public GET-only inputs with `tools/research/acquire_multi_mechanism_data.py`. Prepare explicit inputs using:

```sh
python -I tools/research/run_multi_mechanism_study.py --stage freeze --config configs/research/p11_03_multi_mechanism_frozen.json --data <public-data-root> --output <new-input-directory>
```

Frozen inputs use `definition.json` plus `data.npz`. Build the commit-pinned research wheel with `tools/research/build_research_wheel.py`, install it in an isolated research environment, and submit an allowlisted `multi_mechanism` task with `parameters={"stage":"history"}`, `device="cpu"` and those two named inputs. Existing registered Monte Carlo tasks and numerical engines handle supported accelerator work; historical Paper execution is CPU-only.

For the supplements, build/install the wheel at the pinned execution commit, use the saved supplemental definitions and original `data.npz`, then run:

```sh
python -I -m factorlab.experiments.research_batch local --manifest <frozen-inputs>/manifest.json --output <new-output> --commit 79c26dbdb424efc1e8a3f5926e90f26d1cf7ee55
python tools/research/audit_p11_03_overlays.py --source <new-output>/overlay-ablation --definition <frozen-inputs>/overlay.json --data <frozen-inputs>/data.npz --output <new-audit.json>
python tools/research/compare_p11_03_benchmarks.py --original <original-campaign> --supplement <new-output>/bh-lifecycle --output <new-comparison> --contract configs/research/p11_03_f02_comparison_frozen.json
python tools/research/plot_multi_mechanism_study.py --source <new-output>/overlay-ablation --output <figures> --supplement overlay
python tools/research/plot_multi_mechanism_study.py --source <new-output>/bh-lifecycle --output <figures> --supplement bh
```

F02's runner writes independent audits for every daily mark and terminal state automatically. New output directories preserve failed or terminated paths from prior runs.
