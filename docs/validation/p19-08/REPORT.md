# P19-08 — Parameter robustness and frozen research objectives

## Research protocol

The protocol is `configs/research/p19_08_parameter_robustness.json`, declared before this campaign computes held-out accounts. Baseline is `20472893`. The methodological reference is QRF revision `9418295328632fbd73759b895cf137eed43f8303`: opt-in in-sample surfaces, additive risk/exposure/turnover preferences and static slices. FactorLab does not copy QRF's duplicated optimizer evaluation or its missing-benchmark-as-zero preference. Completed account receipts are the primary input.

The study reuses P19-06 fixed-candidate validation accounts (January–February and May–June 2024), then selects on the latter window. The July–August 2024 Test is disjoint from both windows. Each selected fixed policy starts one new account at Test inception, with the same 10,000 USDT capital, 3 bps fees, 2 bps adverse slippage, historical funding and no terminal liquidation. This differs from the March-origin continuous Grid account in P19-06, whose zero-fill negative result remains unchanged. Candidate scope is three Grid entry factors and two existing dual-MA horizon pairs; there is no additional dense scan. BTC daily close returns are the declared common benchmark.

This is **historical-reuse pseudo-OOS**: the underlying history and validation candidates have already appeared in prior research. Test is independent of selection within this frozen campaign, not a previously untouched research sample. No Test-driven weight, topology, window, threshold or account-lifecycle changes are permitted.

Four predeclared policies are compared: the original maximum mean daily net return, the stable-region representative, one fixed-scale composite and the normalized Pareto representative. Missing stable regions remain absent, rather than falling back to the peak. The composite scales and weights are in the protocol; extra cost preference penalizes trading costs in addition to already-net return, rather than subtracting fees twice from NAV. Beta is penalized in absolute value. All declared candidate × policy attempts count in the reported family, including failed/unrankable candidates and coincident selected accounts. No winner across these policies is presented as a single trial.

## Definitions and scope

Numeric adjacency follows consecutive declared levels along one active axis; missing candidates do not bridge missing levels. Numeric sensitivity is `|u_i-u_j| / (|T(x_i)-T(x_j)|/scale)`. Category edges are explicitly declared discrete contrasts, not derivatives. Inactive conditional coordinates are null and do not automatically connect across branches. No mixed raw-unit Euclidean distances are used.

For oriented financial utility `u=direction*metric`, local decay is the maximum positive neighbor loss `max_j max(0,u_i-u_j)`. Undefined/failed neighbors reduce coverage, never contribute zero loss. Stable regions are connected components passing the frozen utility, worst sensitivity/contrast, decay and coverage thresholds, with at least two candidates. The representative maximizes neighborhood floor, then minimizes decay, then uses candidate-ID order. A peak maximizes utility with ID-order ties. Cross-window stability reports membership frequency, region Jaccard overlap and per-candidate decay values; absent regions remain absent. Local stability does not establish out-of-sample effectiveness.

Single metric selection retains declared-order ties and raw-unit ranking. Composite terms have explicit directions, units, fixed centers/scales and positive weights; constraints and unavailable required metrics exclude a candidate with reasons. Pareto reuses the existing Grid non-dominated loss algorithm. Its representative minimizes worst normalized loss to the fixed origin, then total loss and declared order. Neither normalization nor selection accepts Test data.

## Historical results

The campaign reused ten existing Validation accounts and executed five Test accounts, producing fifteen surface rows. The original execution took 119.92 seconds. No diagnostic-only candidates, extra parameter levels or weight alternatives were added. Each Grid Test candidate has three fills; the two ordinary-signal candidates have 62 and 28 fills. The source P19-06 train windows and feature warmup remain unchanged; the original account engines produce the net daily paths.

| Strategy / frozen policy | Candidate | Test net return | Annual Sharpe | Max drawdown | Daily CVaR95 | Turnover | Fees / total trading cost (USDT) | Fills |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Grid original | entry 1.0 | 0.05692% | 0.0820 | 2.9544% | 0.7874% | 0.12237 | 0.3671 / 0.6118 | 3 |
| Grid stable region | entry 1.0 | 0.05692% | 0.0820 | 2.9544% | 0.7874% | 0.12237 | 0.3671 / 0.6118 | 3 |
| Grid composite | entry 1.0 | 0.05692% | 0.0820 | 2.9544% | 0.7874% | 0.12237 | 0.3671 / 0.6118 | 3 |
| Grid Pareto | entry 0.5 | 0.02440% | 0.0620 | 1.2808% | 0.3388% | 0.05245 | 0.1573 / 0.2622 | 3 |
| Signal original | 24/168 hours | −2.33024% | −1.1065 | 4.5381% | 1.6437% | 4.85466 | 14.5640 / 24.3149 | 62 |
| Signal stable region | 72/504 hours | −4.41165% | −3.0347 | 5.6841% | 1.4521% | 1.92778 | 5.7833 / 9.6601 | 28 |
| Signal composite | 24/168 hours | −2.33024% | −1.1065 | 4.5381% | 1.6437% | 4.85466 | 14.5640 / 24.3149 | 62 |
| Signal Pareto | 72/504 hours | −4.41165% | −3.0347 | 5.6841% | 1.4521% | 1.92778 | 5.7833 / 9.6601 | 28 |

The Grid peak, stable representative and composite coincide. The lower-exposure Pareto point reduces drawdown and tail loss, but does not improve net return or Sharpe. For ordinary signals, the stable and Pareto representatives lose more than the original/composite candidate. The protocol is retained without changing thresholds or weights to rescue that outcome.

All candidates belong to their strategy's stable component in both Validation windows: membership frequencies and cross-window region Jaccard overlap are 1. Grid first-window returns are identically zero; this financially inactive plateau is locally stable under the declared return-floor rule, not evidence of alpha. At the selected Grid entry 1.0, Validation sensitivity is 0.002127 per normalized-axis unit and local decay 0.001064; Test values are 0.000325 and 0.000163. Signal sensitivity falls from 0.024437 in the selection window to 0.020814 in Test. Both Test signal candidates still meet the frozen stability rule while losing money. The slower signal's zero positive local decay means its neighbor is better, not that its own return is good; the representative rule chooses it on the declared floor/decay tie break. These results demonstrate why a stable region is not out-of-sample validity.

![Grid parameter slices](evidence/plots/grid-entry_factor-0-light.png)

![Signal parameter slices](evidence/plots/signal-horizon_multiplier-1-light.png)

Slices share one y-scale within each strategy, show points without interpolated edges, and ring stable-region members. The Test panel is descriptive and never changes frozen choices. All values, including unavailable statistics, are in `evidence/surface.json` and `evidence/plots/slice-values.csv`.

## Statistical evidence and trial accounting

Each Grid window records 3 candidates × 4 policy declarations = **12 selectable trials**; each signal window records 2 × 4 = **8 trials**. Both inspected Validation windows are retained, totaling 40 scoped candidate-policy attempts on ten distinct account paths. Identical choices and duplicated return paths do not erase preference-selection freedom. No cross-policy winner is selected on Test; the two composite−original contrasts form the primary Holm family, and four stable/Pareto−original contrasts form a separate secondary family. These scoped counts do not pretend to reconstruct all historical tuning before P19-08.

PSR, DSR, MinTRL, MinBTL, normal-Sharpe haircuts, BHY/Holm corrections and CSCV/PBO come from P19-01. The full trial panels preserve duplicate paths. CSCV remains the existing **Sharpe-based return-panel diagnostic**, not a simulation of the composite-objective selector. DSR's empirical Sharpe dispersion and spectral effective-rank sensitivity are likewise conditional on the observed panel; IID Sharpe assumptions are distinct from the paired HAC/block-bootstrap Test analysis.

| Validation scope | Trials | PSR of original representative | DSR, actual-count scenario | PBO | MinBTL observations |
|---|---:|---:|---:|---|---:|
| Grid f1 | 12 | undefined: zero variance | unavailable | unavailable: zero variance | 1011.63 |
| Grid f2 | 12 | 0.98587 | 0.99916 | unavailable: degenerate splits | 1011.63 |
| Signal f1 | 8 | 0.97411 | 0.96079 | 0.45714 | 776.98 |
| Signal f2 | 8 | 0.54154 | 0.61333 | 0.68571 | 776.98 |

There are only 60/61 Validation observations. Grid f2's high conditional PSR/DSR reflects a mostly flat account with two fills and tiny between-candidate Sharpe dispersion; it does not supply the roughly 1,012 observations required by the declared MinBTL benchmark or establish independent replication. Original signal f2 MinTRL is 14,919.88 observations; the slower candidate's MinTRL is undefined because excess Sharpe is nonpositive. Undefined results remain null with reasons in the machine evidence.

Both primary composite−original Test paths coincide exactly. Their mean difference is zero and variance is degenerate; p-values and confidence intervals are unavailable rather than fabricated significance. Signal stable/Pareto−original mean difference is −0.00035631 per day, HAC 95% interval [−0.00178203, 0.00106941], one-sided greater-direction p=0.68787, secondary Holm p=1. Grid Pareto−original mean difference is −0.00001080, HAC interval [−0.00053341, 0.00051181], secondary Holm p=1. No positive-improvement hypothesis is supported.

## Reuse and reproduction

The research interfaces are `research.parameter_surface` (`Candidate`, `SurfaceContext`, `SurfaceRow`, `account_row`, `evaluation_row`, JSON round trip), `research.parameter_stability` (`ParameterAxis`, `StabilityRule`, local/cross-window diagnostics) and `research.objectives` (`ObjectiveTerm`, `MetricConstraint`, `FrozenObjective`, full-family SearchEvidence and trial-panel expansion). A frozen objective binds full candidate coordinates, strategy and complete evaluation context, not merely mutable candidate names. Formal and diagnostic surfaces are diagnosed separately; diagnostic surfaces cannot supply a formal representative.

To preserve the original single-indicator rule, declare one `mean_net_daily_return` term with direction +1, scale 1 and weight 1; declare candidates in their original order. `FrozenObjective.select` returns decomposed scores, exclusions and selection status. Its Pareto mode calls `experiments.grid_parameter_study.nondominated`; no new front algorithm or optimizer is introduced. Existing Grid enumeration, portfolio optimization, WFO training and single-metric entry points are unchanged.

From the repository root using the research Python environment:

```bash
PYTHONPATH=src python -m factorlab.experiments.parameter_robustness_study \
  --data <versioned-binance-hourly-root> \
  --validation-source <completed-p19-06-historical-root> \
  --output <new-empty-output-directory>

PYTHONPATH=src python -m factorlab.experiments.parameter_surface_plot \
  --surface <output>/surface.json --output <output>/plots

PYTHONPATH=src python -m pytest \
  tests/research/test_parameter_robustness.py \
  tests/research/test_grid_parameter_space.py \
  tests/research/test_grid_parameter_study.py \
  tests/research/test_grid_parameter_inference.py \
  tests/research/test_grid_parameter_validation.py \
  tests/research/test_research_evaluation.py \
  tests/research/test_overfitting.py \
  tests/research/test_overfitting_evaluation.py \
  tests/research/test_regime_optimization_selection.py \
  tests/research/test_regime_optimization_replay.py \
  tests/research/test_walk_forward_stage_diagnostics.py -q
```

`protocol.json` is persisted before extraction, and `selection-lock.json` before held-out account execution. An optional `--test-source <completed-p19-08-root>` regenerates diagnostics from existing accounts only after matching the full protocol, candidate declarations, Test interval and every selected policy ID. This was used after strengthening the generic frozen-context API: no accounts were replayed, no protocol parameters or choices changed. `evidence/executed-selection-lock.json` preserves the original lock named in Test receipts; `evidence/selection-lock.json` contains the stronger explicit context/coordinate declarations. `execution-performance.json` records the original 119.92-second replay run; `performance.json` records evidence regeneration and reuse.

The minimal evidence retains strict JSON surfaces, selection locks, four full search/statistical scopes, candidate return panels, Test daily/fill/metric receipts and two static slices. Verbose per-bar budget events and duplicate dark PNGs stay outside this bundle. New APIs remain entirely offline; there are no production resource, CI, execution-engine, registry, database or scheduling changes.

## Verification

The relevant regression run passed **144 tests in 33.14 seconds**. After tightening full-context/coordinate freezing and separating diagnostic candidates, all **23 directed tests passed in 2.64 seconds**, including total-account-loss handling and exact source-protocol/Test-window validation. They cover actual NAV reconciliation, initial-capital drawdown, fractional CVaR, real fill receipts, missing/undefined statistics, immutable candidate declarations, Test rejection, constraints and unit scales, absolute Beta, Pareto tradeoffs, complete objective/weight trial families, sparse/conditional/category topology, log/heterogeneous axis scales, invalid-neighbor coverage and cross-window identities. The historical study completed through both account engines; saved accounts were then reused successfully under the unchanged protocol. Light and dark accent palettes passed the visualization validator; rendered slices were inspected for layout and labels.
