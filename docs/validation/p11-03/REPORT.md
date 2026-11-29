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

**INCONCLUSIVE; no deployment candidate.** The frozen selection policies do not establish a net advantage over cash. The highest validation-ranked policy loses 4.45% across 600 historical test days; only rank 3 earns a positive compounded return, and its paired, family-adjusted uncertainty interval includes zero. Selecting rank 3 after seeing that outcome would be another search, not an independent confirmation. Post-freeze independent OOS is `INSUFFICIENT_FRESH_OOS`.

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

Risk-overlay candidates are risk controls, not established new alpha sources. All active families share a volatility ceiling. The implemented `vol_target` allocation is broad-market rather than a same-base paired trend overlay, so its result cannot establish the incremental value of that overlay. TODO: A future separately frozen experiment must supply same-base paired overlay controls before making incremental overlay claims; do not revise this campaign after inspecting its tests.

## Dependence, statistical uncertainty and conditional risk

Ranks 1 and 2 have approximately 0.97 common-calendar daily-return correlation, despite different validation ranks. [Correlation figure](figures/correlation.png) and [matrix](figures/correlation-table.csv) show this redundancy. Among mechanism histories, breakout neighborhoods have correlation 0.910 over 240 common observations and conditional joint lower-tail correlation 0.818 from eight joint-tail observations. Other pairs often have no common selected dates or too few joint-tail observations; null is not zero dependence. Full counts and tail diagnostics remain in [dependence.csv](results/risk/dependence.csv).

The conservative multiplicity family is 1,920. Each paired test uses 384,000 moving-block bootstrap replicates and existing HAC evidence. Rank 3's annual mean improvement is +2.40 percentage points, but its family-adjusted daily mean interval spans approximately −0.104% to +0.164%, and its risk-adjusted score interval spans −0.496 to +0.397. It also misses the 60% positive-block condition. All four rank policies are rejected by the unchanged Champion Selector. The recorded bootstrap boundary diagnostic is `insufficient_bootstrap_tail_resolution` because the floating-point tail count evaluates to 4.9999999999954525 rather than 5; no promotion conclusion depends on this conservative boundary rejection.

Existing GBM, moving-block bootstrap, regime and jump engines fit the initial training net-return series only. GBM/MBB/jump each converge for 21 candidate histories; regime converges for 11 and retains `insufficient_training_support` for 10. Five independent seeds and the frozen half-width/change conditions govern stopping. The [model-separated risk figure](figures/conditional-risk.png), [scenario table](results/risk/scenarios.csv) and [risk contract/results](results/risk/risk.json) retain path counts, devices and uncertainty.

These are one-day conditional net-return distribution simulations, not a rerun of dynamic trading, exchange liquidity or future funding. Their intervals measure Monte Carlo error, not uncertainty about the historical training distribution or independent financial validity. Jump probability is a stress assumption, not an estimated event frequency. Repeated simulation does not create additional historical tail observations. No matched accelerator speedup justified offloading this approximately 148-second CPU workload; Colab use is 0 CU against the 10 CU ceiling.

## Execution failures and independent financial audit

All 15 failed cells are BH in folds 02, 03, 05, 09 and 10, in all three cost cases. The fully invested fixed-quantity perpetual control can exhaust PaperBroker's entry-notional collateral after losses/funding; the broker then rejects a fill with `InsufficientCollateral`. These paths remain failed, not deleted, zero-filled or treated as completed profitable controls. BH's five successful base folds average −10.43%, but that surviving subset is not a valid full-calendar benchmark. TODO: A future frozen BH contract needs an explicit collateral-management/default lifecycle; changing it now would create a different control. Neither matched BH superiority nor matched incumbent superiority is established here.

The existing independent FIFO helper plus separately reconstructed funding settlements reconciles 13 saved test cells: seeded random samples, best/worst terminal returns and execution-stress cases. Every sampled terminal NAV and funding balance agrees within 0.000001 USDT; [audit records](results/independent-audit.json) retain each difference. This confirms sampled bookkeeping, not population profitability or every unsampled execution. Purposeful tail samples are not used to estimate event probabilities.

The first registered launch failed before simulation because the isolated environment lacked declared `psutil` metadata. Its failed directory remains retained; installing the declared research extras allowed the same frozen inputs to run in a new directory. No financial thresholds or candidate definitions changed.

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

## Reproduction

Acquire public GET-only inputs with `tools/research/acquire_multi_mechanism_data.py`. Prepare explicit inputs using:

```sh
python -I tools/research/run_multi_mechanism_study.py --stage freeze --config configs/research/p11_03_multi_mechanism_frozen.json --data <public-data-root> --output <new-input-directory>
```

Frozen inputs use `definition.json` plus `data.npz`. Build the commit-pinned research wheel with `tools/research/build_research_wheel.py`, install it in an isolated research environment, and submit an allowlisted `multi_mechanism` task with `parameters={"stage":"history"}`, `device="cpu"` and those two named inputs. Existing registered Monte Carlo tasks and numerical engines handle supported accelerator work; historical Paper execution is CPU-only.
