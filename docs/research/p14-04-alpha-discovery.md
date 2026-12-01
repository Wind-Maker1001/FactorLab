# P14-04: conditional alpha discovery on reacquired perpetual histories

## Financial question and experiment boundary

Can asset-specific information diffusion, crowded-position unwinds, or isolated liquidity shocks add tradable value beyond their simpler mechanism controls? The three hypotheses below were specified before new factor outcomes were computed. None passed the frozen validation selection. Their subsequent test and account paths are fixed rejected-candidate diagnostics, not retrospectively selected finalists.

The conclusion is **NO_QUALIFIED_CANDIDATE**. Positive standalone returns do not establish incremental alpha. No strategy is proposed for official paper trading; existing paper accounts are unchanged.

The evidence is **HISTORICAL_REUSE_NOT_FRESH_OOS**. Research: [2023-11-01, 2024-11-01); validation: [2024-11-08, 2025-05-01); test: [2025-05-08, 2026-11-01), UTC. Seven-day gaps exceed the three-day label horizon. Labels mature strictly before window ends. The test contains 542 daily account returns and was revealed only after the immutable empty validation-selection lock. Earlier P11 studies already consumed this history; acquiring it again does not make it unseen. Independent confirmation would require a separately frozen prospective experiment and the existing fresh-data requirements.

## Data actually acquired

The original study input directory was unavailable. The existing public mainnet collector newly acquired the original named 30-asset survey over [2022-11-01, 2026-11-01), including a year of warmup. It issued 918 requests: 917 HTTP 200 responses and one FTM kline transport failure. FTM's 1,500 partial bars and error are retained. ARB and SUI begin after the requested start. A separate [2026-11-01, 2026-11-02) acquisition supplied the terminal settlement instant: 148/148 HTTP 200 responses. No missing funding rate or mark was replaced with zero.

This is not a reproduction of the P11 input bytes. The frozen contract records the new file identities and collector receipts. P14-03 also published a reusable copy with terminal append, version `be05950d3c545b451d421ef536074dd787ffea4278248d63b875542b335dde62`; the experiment itself retains its original frozen main/terminal bindings.

Eligibility uses 1,440 trailing observed hours, 720-hour liquidity/completeness and 600 million USDT trailing quote volume, without using current trading status to admit historical dates. The survey is not a complete historical listing inventory. There are 27 conditionally executable assets after metadata/exit qualification; the full source and execution denominators, including excluded names, are in the result JSON files. Current order rules are explicit execution assumptions, not certified historical rules. Stock execution-only bundles were not repurposed as signal inputs.

## Fixed mechanisms and complete denominator

Each candidate has one definition, one positive direction, one cross-sectional rank transform, one three-day forecast horizon and one portfolio policy. There is no parameter sweep or fitted sign reversal.

| Candidate | Economic hypothesis | Exact distinguishing feature | Primary control |
|---|---|---|---|
| Residual continuation | Asset-specific information diffuses gradually | Sum hourly residuals over hours −168 through −25, standardized by 720-hour residual volatility; each residual uses the beta estimated one hour earlier | 168-hour skip momentum |
| Crowding failed trend | Expensive positioning unwinds after prices turn against the crowded side | Negative centered funding-sum rank × absolute centered residual-return rank, active only when signs disagree | Negative 168-hour funding sum: short expensive / long cheap |
| Isolated liquidity reversal | An isolated volume shock reverses outside broad directional liquidation | Negative standardized 24-hour residual return × positive log volume surprise, active only at market breadth 0.3–0.7 | Unconditional 24-hour residual reversal |

The old funding×momentum score remains a nonselectable diagnostic. Simple momentum, volatility overlays, funding extremes, generic reversal and neutrality repair were not renamed as discoveries. All three hypotheses and four control scores are retained, including failures.

The primary family is **3 candidates × 4 endpoints = 12 tests per window**: IC, RankIC, top-minus-bottom return and net excess over the mechanism control. Missing/invalid tests do not reduce this denominator. Controls are not selectable candidates. All seven scores have three descriptive/statistical endpoints; only the three candidate rows enter the declared primary family. Account diagnostics cover three candidates, three corresponding controls and two investable allocation benchmarks: eight fixed paths per cost case. Cash is an explicit zero-return screen benchmark.

Inference uses 20-lag HAC, 2,000 moving-block bootstrap replications with 20-day blocks, 95% intervals and Holm adjustment. Sparse/undefined group returns remain missing. This matters for conditional scores: an all-zero conditional signal does not justify ranking arbitrary tied assets. Dates with fewer than three distinct scores hold cash; quintile diagnostics keep ties together.

## Validation decision

At base costs, approximate validation returns were +7.77% residual continuation, +15.20% crowding and +3.08% isolated reversal. Their respective controls returned +12.11%, +16.11% and −3.18%. All candidate incremental-return Holm p-values were 1.0. Residual continuation's validation RankIC was negative; conditional reversal's RankIC was defined on only 12.94% of dates. Crowding's full quintile spread was available on only 50% of dates.

The frozen selector admitted **0/3 candidates**. The lock predates test disclosure. Controls with attractive realized results were not promoted after looking at them.

## Historical test: executable accounts

All paths start with 10,000 USDT, gross target 0.8, five names per signed side, three-day rebalancing, no external cash injections, 5 bp fees and 3 bp adverse slippage. Signals use completed bars and execute at the following open. Funding precedes same-time fills; the actual terminal settlement is included. Shared-account entry collateral, cash reserves, lot/tick/minimum-order rules, volume participation, order fills and terminal liquidation use the existing account engine. Target neutrality is not asserted to be exact realized neutrality.

| Account | Net return | Annualized | Sharpe | Max drawdown | Trading cost, USDT | Signed funding, USDT |
|---|---:|---:|---:|---:|---:|---:|
| Residual continuation | +11.15% | +7.38% | 0.49 | 18.27% | 1,667.76 | −179.50 |
| Skip-momentum control | +7.70% | +5.12% | 0.37 | 19.76% | 1,564.35 | −147.31 |
| Crowding failed trend | +14.72% | +9.69% | 0.66 | 10.24% | 1,376.72 | +392.82 |
| Simple funding-cost control | +39.79% | +25.30% | 1.46 | 5.96% | 1,055.33 | +942.63 |
| Isolated liquidity reversal | −7.84% | −5.35% | −1.25 | 11.29% | 822.70 | +35.10 |
| Residual-reversal control | −27.20% | −19.25% | −1.13 | 43.69% | 1,695.15 | +103.47 |
| Dynamic equal weight | −40.81% | −29.75% | −0.54 | 57.19% | 24.34 | −101.12 |
| Dynamic inverse volatility | −33.42% | −23.96% | −0.44 | 53.34% | 35.31 | −82.40 |

Trading cost is fees plus separately measured execution-price slippage, not a second subtraction from NAV. Signed funding is positive when credited. Annualized excess over equal weight is +37.13, +39.45 and +24.41 percentage points for the three candidates, respectively. This comparison against a losing long-only benchmark does not establish alpha; the matched mechanism controls are the more informative comparison.

All eight base accounts liquidated, with no defaults. Independent signed cash/funding/collateral and FIFO audits passed; NAV attribution discrepancies were at most 1.37e−12 USDT. Actual fills, account snapshots, constraints and order/audit events remain in the registered batch captures. The public result tables preserve daily NAV and contribution summaries.

### Risk, concentration and uncertainty

| Candidate | Daily VaR95 loss | Daily CVaR95 loss | Traded notional / initial capital | Mean gross | Market beta | Largest absolute contribution share |
|---|---:|---:|---:|---:|---:|---:|
| Residual continuation | 1.31% | 1.98% | 194.85× | 0.785 | −0.001 | 15.41% (INJ) |
| Crowding failed trend | 1.09% | 1.67% | 160.90× | 0.779 | −0.020 | 14.88% (APT) |
| Isolated liquidity reversal | 0.33% | 0.62% | 95.94× | 0.141 | +0.004 | 13.58% (NEAR) |

VaR uses linear quantiles; CVaR integrates fractional worst-tail mass. These are historical one-day loss summaries, not forecasts of account ruin. The leverage is below 1× gross; high turnover, rather than leverage, is the main direct cost burden. The sparse reversal's low drawdown partly reflects extensive cash time.

The fixed daily notional screen produced test returns +8.83%, +13.53% and −7.48%, respectively. It is deliberately distinct from account NAV: it omits collateral, order rounding and intraday execution. Doubling costs reduced these to −5.43%, +0.93% and −14.86%. Their control-relative mean-return 95% block-bootstrap intervals were, in daily units, [−0.0464%, +0.0708%], [−0.0851%, +0.0301%] and [−0.0364%, +0.1531%]. All three incremental Holm p-values were 1.0.

The authoritative account-return comparison gives the same statistical conclusion. Mean daily excess over the matched control is +0.00573%, −0.03667% and +0.03948%, respectively. Corresponding 95% moving-block bootstrap intervals are [−0.05318%, +0.06744%], [−0.08529%, +0.02979%] and [−0.04045%, +0.14699%]. All account incremental Holm p-values are 1.0; these fixed diagnostic comparisons do not reopen validation selection.

Removing the largest absolute-contribution asset without reallocating its sleeve is a concentration diagnostic, not a redesigned neutral strategy. The screen returned +25.74% ex-INJ for residual continuation, +27.91% ex-APT for crowding and −3.27% ex-NEAR for reversal. Matched controls returned +16.14%, +48.50% and −21.14%. The largest absolute contributors were loss contributors: removal improves returns, but does not establish robust positive incremental value. Full exclusions and fixed 90-day/year stability records are retained.

## Mechanism classifications

- **Residual continuation: uncertain, not qualified.** Positive historical net return and near-zero market beta, but no corrected incremental prediction or return evidence, weak validation ranking and strong cost sensitivity. Failure modes include residual-beta instability, idiosyncratic jumps and repeated false continuation.
- **Crowding failed trend: no demonstrated incremental alpha.** It is profitable historically, but inferior to the predeclared simpler funding-cost control in both validation and test, with higher trading costs and less funding income. A complicated crowding interaction is not justified by its positive standalone return. Funding regime shifts, abrupt repricing and settlement costs can invalidate it.
- **Isolated liquidity reversal: ineffective under this fixed policy.** The account loses money, statistical coverage is sparse and transaction costs consume the small gross opportunity. Beating a worse losing reversal control is not a deployable edge. Broad liquidations and sparse market-neutral entry opportunities are material failure scenarios.
- **Simple funding-cost control: historical diagnostic only.** Its strong test result is not a newly selected discovery. Funding families were already investigated in P11-05; promoting this realized winner would change the selection experiment after disclosure.

No candidate reaches the financial threshold for tail Monte Carlo or paper deployment. Running more simulations on the rejected mechanisms would not repair the missing incremental evidence. No new cloud strategy is deployed.

## Reproduction

The commands below describe historical reproduction at execution commit `0244403a50f26094f0ab150659f265832b06c85d`; check out that commit, including its metadata repair utility, before running them. Current Alpha orchestration lives in `factorlab.research.alpha_workflow`, with `tools/research/run_alpha_discovery.py` retained as a compatibility CLI. Current exports include `data_shape` directly and apply the requested predeclared cost case, so they go straight to the registered batch without metadata repair. Exported definitions retain the study's original freeze commit.

The registered `alpha_discovery` callable is `execute(parameters, inputs, output, *, commit)`. Parameters name one stage (`freeze`, `screen`, `test`, `account`, `export`), with `candidate` required for account and optional `case`/`window` defaulting to `base`/`test`. Named file inputs are `config` and `data` (the qualification manifest) for freeze, or `study` (the frozen contract) and `data` for later stages; `terminal_funding` names the optional terminal qualification manifest. Declare consumed sibling files as `data_*`, `terminal_*`, and `study_*`. Later stages copy declared study artifacts into their new output directory rather than modifying the input study. Source and input hash checks remain in force; migration does not reissue historical financial evidence.

Definitions and thresholds: `configs/research/p14_04_alpha_discovery.json`. Public numerical records: `results/p14-04-alpha-discovery/`; the frozen contract supplies source/input hashes. Execution source commit: `0244403a50f26094f0ab150659f265832b06c85d`.

Supply private runtime locations as environment variables: `MAIN_DATA` is the completed collector's `binance_public_mainnet` root; `TERMINAL_DATA` is the adjacent one-day funding root; `STUDY`, `BUNDLE` and `BATCH` are new output directories. Preserve the original normalized bytes and raw receipts.

```sh
python -I tools/research/run_alpha_discovery.py --stage freeze --config configs/research/p14_04_alpha_discovery.json --data "$MAIN_DATA" --terminal-funding "$TERMINAL_DATA" --output "$STUDY"
python -I tools/research/run_alpha_discovery.py --stage screen --output "$STUDY"
python -I tools/research/run_alpha_discovery.py --stage test --output "$STUDY"
python -I tools/research/run_alpha_discovery.py --stage export --output "$STUDY" --case base
python -I tools/research/complete_alpha_batch_metadata.py --source "$STUDY/batch-input-test-base" --output "$BUNDLE" --case base
factorlab-research local --manifest "$BUNDLE/manifest.json" --output "$BATCH"
python -I tools/research/report_alpha_discovery.py --study "$STUDY" --batch "$BATCH" --output "$NEW_REPORT_OUTPUT"
```

Build/install the pinned wheel with `tools/research/build_research_wheel.py --commit <execution-commit> --output <new-wheel-directory>` before the registered batch. Use the pinned Python 3.14 numerical requirements and registered batch dependencies. The original export omitted the admission-only `data_shape`; the first batch failed before any account path ran. `complete_alpha_batch_metadata.py` adds dimensions to a new bundle, retaining unchanged arrays, targets, sample and economic rules. Both the failure and corrected execution records are retained; this is not another financial trial. For account stress cases, the same bundle utility applies `double_cost` or `execution_stress` from the predeclared cases to a fresh output directory.

Tests exercise future-data perturbation, funding publication at the next open, flat-signal cash allocation, inherited-position funding before exits, missing held-price rejection, the complete corrected screening family and registered account capture. No historical winner is converted into a deployment candidate.

## Predeclared account stresses

The same frozen signals and target schedules were replayed under doubled fees/slippage, then under doubled fees/slippage plus half volume participation, half fill ratio and a one-bar execution delay. These change realized holdings and subsequent collateral, not just a terminal cost deduction.

| Account | Base net return | Double-cost net return | Execution-stress net return | Stress max drawdown |
|---|---:|---:|---:|---:|
| Residual continuation | +11.15% | −2.50% | −3.36% | 20.46% |
| Skip-momentum control | +7.70% | −4.48% | −3.99% | 19.61% |
| Crowding failed trend | +14.72% | +1.94% | −3.52% | 13.31% |
| Simple funding-cost control | +39.79% | +29.25% | +25.02% | 6.56% |
| Isolated liquidity reversal | −7.84% | −15.00% | −14.22% | 16.81% |
| Residual-reversal control | −27.20% | −37.02% | −31.58% | 44.69% |
| Dynamic equal weight | −40.81% | −40.94% | −27.94% | 58.68% |
| Dynamic inverse volatility | −33.42% | −33.65% | −20.44% | 54.69% |

All 24 account paths completed, liquidated and passed independent audits, with no defaults. Stressed attribution discrepancies are below 2e−12 USDT. Neither execution stress nor increased costs preserve positive standalone returns for any new candidate. The execution-stress path is not uniformly worse than double cost: delayed/partial fills can avoid losses as well as miss gains, particularly for long-only allocations and reversal. It is one fixed adverse execution scenario, not a mathematical lower bound. Full per-case costs, funding, daily returns, uncertainty and stability are under `accounts/base`, `accounts/double_cost` and `accounts/execution_stress`.
