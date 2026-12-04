# P19-R01 — Integrated evidence and research entry

## Scope and state

Original baseline: `20472893ad236c88bce02388889b0f9f94c73cf6`; continuation synchronized main through `f2f25f7b`, including P19-07/08/09. Public integration and the frozen traded-Grid account, reused-parameter and cost-stress campaigns are complete. The recovered event-level nonfeedback funding overlay is also complete; this closes the requested P19-R01 engineering and integrated financial assessment. No new financial strategy search or production execution is part of this study.

| Capability | PR | Current use |
|---|---|---|
| P19-01 selection bias, PSR/DSR/PBO, minimum lengths | [347](https://github.com/Wind-Maker1001/FactorLab/pull/347) | Reuse P14 candidate diagnosis; validation-family diagnosis in regime entry |
| P19-02 causal invariants | [345](https://github.com/Wind-Maker1001/FactorLab/pull/345) | Existing timing tests and research contracts; not a financial profitability test |
| P19-03 stationary bootstrap | [346](https://github.com/Wind-Maker1001/FactorLab/pull/346) | Reuse frozen V179/V182 return resampling; paired regime inference |
| P19-04 full-strategy market permutation | [352](https://github.com/Wind-Maker1001/FactorLab/pull/352) | Reuse dynamic equity/Grid permutation results; no larger-budget rescue |
| P19-05 OI and on-chain observations | [348](https://github.com/Wind-Maker1001/FactorLab/pull/348) | Retain retrospective qualification, not strict historical PIT signals |
| P19-06 frozen state-conditioned optimization | [356](https://github.com/Wind-Maker1001/FactorLab/pull/356) | Public CPU task adapter; existing historical accounts retained unchanged |
| P19-08 parameter surfaces and frozen objectives | [360](https://github.com/Wind-Maker1001/FactorLab/pull/360) | Generic offline surface/stability/objective CPU entry; existing financial campaign reused |
| P19-09 native strategy stress | [361](https://github.com/Wind-Maker1001/FactorLab/pull/361) | Native equity/Grid/frozen-funding and explicitly fixed-intent carry stress CPU entry |
| P19-07 optimized full-account replay | Merged in main | Existing optimized runner, bounded one/two workers, summary/audit output; exact equivalence evidence reused |

## Public research workflow

`factorlab-research` is the existing `factorlab.experiments.research_batch:main` CLI. `stationary_bootstrap`, `overfitting` and `permutation_replay` remain registered once. The new `regime_optimization` entry calls the existing `regime_optimization_study.run_study`; it does not implement another backtester or selector.

A regime task accepts optional `workers: 1|2` and `output_level: "summary"|"audit"` parameters (defaults one worker/summary), `device: "cpu"` (or `auto`), and named inputs `definition`, `data`, `data_0`, … . `definition` is the complete frozen protocol; `data` is `data/versions/<data_version>.json`; every selected-symbol partition in that version must be explicitly supplied. The adapter rejects missing/extra partitions and a mismatched version. Input paths retain the existing portable, bounded manifest rules. The existing resource admission, isolated worker, deadline, result bundle and ExperimentTracker lifecycle are reused. ResearchEvaluation retains the actual validation search family, not an invented global tuning count. Synthetic diagnostic qualification is carried into both evaluation and tracker evidence.

For a commit-pinned installed research wheel:

```bash
python tools/research/prepare_regime_entry_smoke.py \
  --output <new-input-directory> --commit <full-wheel-commit> \
  --specification configs/research/p19_06_regime_optimization.json
factorlab-research validate --manifest <new-input-directory>/manifest.json
factorlab-research plan --manifest <new-input-directory>/manifest.json
factorlab-research dispatch --manifest <new-input-directory>/manifest.json \
  --output <new-output-directory>
```

The preparation command creates deterministic **CONDITIONAL_SYNTHETIC** bars, funding, execution rules, immutable data version and protocol before outcomes. It runs neither the old historical campaign nor its 100/20 synthetic repetitions. Each new run requires a new output directory. Full task outputs contain `study/selection-lock.json`, all validation candidate panels/selections/diagnoses, all five test-account arms and `study/inference.json`. Batch-level `tracker/` records inputs, definition, source commit, windows, costs, status and reproduction command. Reports serialize unavailable statistics as null while preserving their diagnostic status.

The focused adapter, orchestration, workload, batch and dispatch suite passed **104 tests in 24.25 seconds**. It includes real execute_task, both Grid and signal nonzero fills, all five continuous eight-day test accounts, complete candidate panels, synthetic-qualified ResearchEvaluation and the existing tracker lifecycle. A wheel built from commit `2566b7083db9726a6ef95dd4e9620a8f65fdacd9` also completed the real public `dispatch` path in 22.654 seconds: dispatch SUCCEEDED, task COMPLETED, qualification CONDITIONAL_SYNTHETIC. Every Grid and signal A/B/C/D/STATIC arm retained eight daily observations and seven fills. The isolated installed worker used the declared research extras; the initial environment admission failed for missing `nvidia-ml-py`, before account execution, and succeeded after installing those extras. The compact [entry acceptance receipt](entry-acceptance.json) records this engineering run separately from historical financial evidence.

### Parameter robustness and native stress entries

`parameter_robustness` consumes exactly `definition` and `data`, with empty task parameters. `data` is the existing `surface_json` interchange. Its frozen definition supplies `surface_input: "data"`, complete `context` and `candidates`, `axes`, `stability`, `objectives`, `search_id` and `scope`. Each objective supplies `objective_id`, metric `terms`, optional `constraints` and `SCALAR`/`PARETO` mode. Context/candidate identities must match the complete submitted surface. The adapter reuses `FrozenObjective`, `diagnose_stability` and `objective_search_evidence`, retaining failed candidates and separating DIAGNOSTIC topology from SEARCH selection. It writes `definition.json`, `surface.json`, `stability.json`, `selections.json` and `search.json`. Source receipts are opaque provenance, not filesystem dependencies. This entry performs no account replay. It does not expose P19-08's campaign-specific runner, whose exact P19-06 account requirements and Test execution are not a generic surface interface.

`strategy_stress` consumes a frozen `definition` and every input referenced by its named strategy declarations, with no extra or hidden files and empty task parameters. Definition fields are `schema_version: 1`, `qualification`, `study` and `strategies`. Study fields map to existing `StressStudy`, with explicit `scenarios` (baseline first), seed, path identities, workers and memory/bootstrap controls. Each strategy declares `type` and `annualization`. Native `grid` binds named `bars`/`rules`, `execution` and `config`; native `funding_carry` binds symbol-to-input bar/funding mappings, named `rules`/`weights`, `execution`, `start`, `end` and **`estimand: "fixed_intent"`**. Frozen weights measure execution sensitivity, not stress-induced strategy signal recomputation. `independent` declares named `source_definition`/`data` inputs in the existing portable equity format, native `version` (V69/V179/V182), and annualization. It inherits source windows/costs and rebuilds the installed native provider on each transformed market; external-package fallback is excluded. `frozen_funding` declares `panel` (named immutable version marker plus all selected-symbol partitions), `data_version`, `symbols`, named `config`, a half-open `start`/`end` and annualization. It reuses `FrozenFundingIntent` to recompute the frozen 168-hour funding signal on each transformed market, with existing eligibility, portfolio and execution rules. The shared immutable-version binder verifies the complete input closure, including ancillary partitions; implicit collector directories are not accepted.

The stress entry uses existing native replay adapters and `run_stress_study`. Study worker budgets must fit the outer task budget; admission also accounts for loaded inputs, workers and retained scenario/path accounts. `study/` contains full scenario declarations, incremental run outcomes, result/inference and daily/fill parquet for completed accounts. Unsupported/failed scenarios remain in their declared family. The input qualification is retained in both the task report and study receipt rather than relabeling synthetic acceptance as historical evidence. Both new entries use the existing tracker and dispatch lifecycle.

Prepare a bounded synthetic acceptance manifest, then use the same validate/plan/dispatch commands above:

```bash
python tools/research/prepare_robustness_stress_smoke.py \
  --output <new-input-directory> --commit <full-wheel-commit>
```

This fixture has three neighboring parameter candidates, two frozen objectives, and an 80-day native fixed-intent account with baseline/doubled-fee scenarios. It does not replay the historical financial campaign or enlarge any existing significance budget. The integrated continuation suite passed **226 tests in 40.73 seconds**, including real public `execute_task`, tracker qualification, native V69/V179/V182/Grid/funding execution, frozen funding signal recomputation and complete immutable-partition binding. The first installed 08/09 acceptance succeeded in 8.813 seconds at commit `1adbe2ff`. The final historical reused-surface and native fixed-schedule stress dispatch at `306f37df4f6d71cf410e390419525fca10bf81c2` succeeded in 21.075 seconds, with both tasks SUCCEEDED and all four native stress runs COMPLETED; [follow-up evidence](traded-grid-followup.json) retains the placement, tracker outcomes, complete objective ledger and inference.

### Frozen-schedule Grid stress

Grid stress optionally binds named `budget_schedule` parquet and `seed_prices` JSON inputs with `estimand: "fixed_schedule_execution"`. These reuse the existing scheduled BudgetGrid factory and preserve the frozen causal decision schedule while perturbing execution costs/capacity. Market transformations are unsupported for this estimand: a fixed schedule does not recompute market-conditioned states. The execution `market` explicitly distinguishes futures from endowed equity accounting. This composition supports the R04B protocol's predeclared fee/slippage 8/12-bp sensitivity without another selector or backtester.

## P19-07/08/09 evidence reconciliation

P19-07 establishes replay equivalence, not new financial evidence. The original 5,880-hour account improved from 577.039 to 11.971 seconds (48.20×), while preserving its zero fills and expiry/pause lifecycle. All ten held-out Grid/signal accounts and the selection lock match P19-06. Two workers reduced five long accounts from 59.922 to 38.481 seconds (1.56×); the 66.05-second complete-study result reused validation and is not a fresh campaign benchmark. See [P19-07](../p19-07/REPORT.md).

P19-08's three Grid and two dual-MA candidates do not establish an improvement from stability or composite objectives. Grid original/stable/composite coincide at +0.05692%; Pareto gives +0.02440%. Signal original/composite return −2.33024%, versus −4.41165% for stable/Pareto. Stable regions include an inactive plateau and losing candidates. Forty candidate-policy attempts remain in trial accounting. Exactly zero composite differences have degenerate inference, not significance; nonzero stable/Pareto contrasts have Holm p=1. The high conditional Grid DSR occurs with 61 observations and two fills, far below approximately 1,012 MinBTL observations. See [P19-08](../p19-08/REPORT.md).

P19-09 retains 66 unique runs: 40 completed and 26 unsupported. V179 joint execution reduces return from 186.9814% to 144.5100%; downside-jump drawdown increases from 15.2525% to 22.7271%. Its Grid account loses 36.4013% baseline and 47.9568% under volatility stress; higher slippage preventing its sole fill is execution discontinuity, not improved skill. Carry capacity, joint execution and funding reversal return −7.3242%, −11.5035% and −30.3283%. Within the complete 63-comparison Holm family, only fee 2×/4× and slippage contrasts for V179 and Carry reject the primary two-sided HAC null. Large economic deterioration elsewhere is not automatically a corrected statistical discovery. Carry fees-2× (+33.2598%) differs from the earlier double-cost account (+29.2454%): these are distinct execution scenarios. See [P19-09](../p19-09/REPORT.md).

The Grid accounts in P19-06, P19-08, P19-09 and the frozen R04B campaign have distinct geometry, lifecycle and windows. Their fill counts and losses must not be combined as repeated estimates of one configuration. V179 stress inference is not V69/V182 stress evidence; the dual-MA surface is not P14 or equity parameter evidence. The rejected P14 search remains closed, retrospective OI remains non-PIT, and historical Carry reuse adds no prospective observation days.

## Financial evidence reused, not rediscovered

### Representative equities

Sources: [data qualification](../../research/empirical-data-qualification.md), [P10-04](../p10-04/REPORT.md), [P19-03](../p19-03/REPORT.md), [P19-04](../p19-04/REPORT.md). Target history: 2023-01-03–2026-11-23, eight names, 10 bp per side; classification **HISTORICAL_REUSE_PSEUDO_OOS**.

| Strategy | Net return | CAGR | Sharpe | SNDK share of dollar profit |
|---|---:|---:|---:|---:|
| V69 | 38.83% | 8.83% | 1.84 | 56.1% |
| V179 | 186.98% | 31.25% | 1.78 | 68.9% |
| V182 | 177.19% | 30.08% | 1.75 | 65.3% |
| S&P total return | 98.78% | 19.39% | 1.24 | — |

V179/V182 ex-SNDK returns are 68.62%/70.05%, below S&P 98.78% and 70%-QQQ 93.22%. V179 twenty-year return falls from 748.20% to 397.09% ex-SNDK; CAGR falls from 11.30% at 10 bp to 8.56% at 30 bp, 5.88% at 50 bp and 3.73% under adverse intraday execution. The economic mechanism is plausible, but concentrated outcomes and execution sensitivity weaken generalization. V182 has not established superiority to V179; the champion result remains INCONCLUSIVE with V69 retained.

P19-03 resamples 977 frozen net-return sessions, not the dynamic strategy. At mean block length 20, mean maximum drawdown rises from IID 15.02% to stationary 16.67% for V179 and from 14.88% to 16.60% for V182. Seed-17 stationary Sharpe percentile intervals are [0.619, 2.776] / [0.622, 2.764]. They are sampling intervals under reused paths, not independent OOS evidence or parameter-surface proof.

P19-04 instead reruns the actual frozen strategies on permuted OHLCV. V179 return p-values are 0.1485 joint / 0.1584 independent; V182 0.1980 / 0.1782. All study-family Holm p-values are 1. Positive historical returns therefore do not establish timing-structure advantage against these nulls. There is no reason to add permutations to pursue significance. The existing 100 paths per null have minimum attainable p=1/101, above the first Holm threshold 0.05/20 for the full study family (also above 0.05/16 for the equity family); they cannot support a corrected discovery at that resolution. This limits the old campaign's detection budget, not its already-negative conclusion. A genuinely new confirmatory family would require its own predeclared adequate path count; no budget expansion is performed for these results. V69 was not in these P19-03/04 campaigns; no statistics are imputed to it. P19-01's P14 candidate DSR/PBO must not be transferred to these strategies. Parameter stability, state-specific robustness and genuinely independent forward performance remain unestablished by this evidence.

### P14-04 Alpha candidates

Sources: [Alpha study](../../research/p14-04-alpha-discovery.md), [P19-01](../p19-01/REPORT.md). **NO_QUALIFIED_CANDIDATE**, 0/3 validation admissions. Test has 542 daily returns, 2025-05-08–2026-10-31; historical reuse, not fresh OOS.

| Candidate | Base return | Sharpe | Drawdown | Double cost | Execution stress |
|---|---:|---:|---:|---:|---:|
| Residual continuation | 11.15% | 0.49 | 18.27% | −2.50% | −3.36% |
| Crowding failed trend | 14.72% | 0.66 | 10.24% | 1.94% | −3.52% |
| Isolated liquidity reversal | −7.84% | −1.25 | 11.29% | −15.00% | −14.22% |

Matched controls return 7.70% (skip momentum), 39.79% (simple funding), and −27.20% (residual reversal). All paired incremental moving-block intervals include zero and all three Holm p-values are 1. Beating losing directional equal-weight/inverse-volatility accounts does not establish exposure-matched Alpha. Mechanisms are plausible hypotheses, but residual is uncertain and cost-sensitive, crowding loses to the simpler control, liquidity is losing and sparse. Stable parameters, state-independent skill and fresh OOS are not established; no renewed search is authorized by these results.

| Cost case | DSR: residual / crowding / liquidity | PBO |
|---|---|---:|
| Base | 0.30371 / 0.38237 / 0.00627 | 0.742857 |
| Double cost | 0.06502 / 0.09334 / 0.0000241 | 0.742857 |
| Execution stress | 0.09831 / 0.09022 / 0.0000954 | 0.914286 |

MinTRL for annual target Sharpe 1 is unreachable for every candidate/cost case. Selection-only MinBTL for three independent trials is 265.45556 daily observations; exceeding it is not skill evidence. BHY reduces both positive base Sharpes to zero. The three-candidate median convention has random-rank PBO baseline 2/3, not universally 1/2. These are scoped diagnoses, not a reconstruction of missing earlier searches.

### Frozen Funding Carry

Source: [Funding Carry study](../../research/p15-r01-funding-carry.md). Base/double-cost/stress retained returns are 39.787227% / 29.245388% / 25.017261%; base Sharpe 1.46, drawdown 5.96%, daily CVaR95 1.45%. Actual-price P&L 3650.011941 USDT plus funding 942.627684 less fees 613.916882 gives net P&L 3978.722742. Execution shortfall 441.412470 is already embedded, not an additional subtraction.

Funding persistence has corrected mechanism evidence, but price P&L is 3.87 times funding income: the return is not pure carry collection. Beta-neutral control's 45.32% did not survive the 31-test Holm family. Capacity returns of 43.13% at 100,000 USDT and 20.32% at 1,000,000 USDT preclude linear scaling. Mean actual gross/net exposures are 0.78418/0.00410. Mechanism plausibility and historical economic performance coexist with execution sensitivity and selection/state uncertainty. Historical reuse adds **zero new prospective observation days**. The forward protocol stays unchanged; the old report's zero complete fresh days is not a claim about today's accrued count.

### P19-06 state-conditioned accounts

Source: [frozen study](../p19-06/REPORT.md). Two folds, one continuous account per arm across 245 test days, 2024-03-01–2024-10-31; **HISTORICAL_REUSE_PSEUDO_OOS**, current exchange-rule assumptions conditional.

Ordinary-signal A/B/C/D/STATIC returns: 5.077% / 2.196% / 2.260% / 1.178% / 4.475%. D−A mean daily net return −0.00015711; HAC 95% [−0.00035895, 0.00004474], one-sided p=0.93644, primary Holm p=1. Stationary interval [−0.00039207, 0.00004957]. D has lower exposure but worse return and drawdown than A/STATIC. This is negative evidence for the declared conditioning benefit, not a prompt to rescue thresholds.

Grid A/B/C/D/STATIC have **zero fills, zero fees/funding/exposure**, terminal equity 10,000 USDT. Orders expire after 100 bars without eligible close quotes, then a later breakout permanently pauses the account. Sharpe is undefined, HAC DEGENERATE_VARIANCE; zero-width bootstrap intervals do not imply effectiveness. The revealed Test is unchanged. State-conditioning is causally implemented and synthetic known-advantage controls are detectable, but financial benefit in traded historical Grid remains unanswered.

### OI and on-chain

Source: [P19-05](../p19-05/REPORT.md). Three fixed OI hypotheses (24h change, OI×price, OI×funding), no sweep; IC intervals all include zero. Reliable historical publication times are absent, so retrospective OI/on-chain snapshots are not strict historical PIT signals and do not enter the regime classifier. Economic interpretations do not supply missing timing or independent strategy evidence.

## Candidate ledger and evidence retention

The full issued candidate identities remain authoritative at their original source, including failures, incomplete searches, duplicated effective maps and negative results. This index is not an invented cross-study trial denominator.

| Search scope | Declared candidates / retained sources |
|---|---|
| P14-04 | Three selectable candidates named above; four endpoints each = 12 primary tests per window. Four controls/nonselectable scores retained. Three cost replays are not three new candidate searches. Original account exports: `results/p14-04-alpha-discovery/accounts/{base,double_cost,execution_stress}` in the external research archive. |
| P19-01 | Fixed three-candidate P14 family only; `../p19-01/historical.json` retains unavailable/failed outcomes. No global earlier-search count inferred. |
| P19-05 | Three fixed OI hypotheses; original report/artifacts retain all outcomes. |
| P19-06 Grid | Per fold: 3 fixed + 27 trend + 3 risk declarations; 31/32 effective replays. `historical/grid/{f1,f2}/{fixed,trend,risk}/{declared-search.json,selection.json,candidate_daily.csv,overfitting.json}` under P19-06 evidence. |
| P19-06 signal | Per fold: 2 fixed + 8 trend + 3 risk; 11/12 effective replays; same per-family layout under `historical/signal/`. |
| P19-R01 entry smoke | Separate synthetic protocol; full declarations and candidate daily panels retained in its external task output, not mixed with financial-history selections. |

The compact [regime-candidate-ledger.csv](regime-candidate-ledger.csv) indexes **all 92 declared P19-06 candidates** (66 Grid, 26 signal), including selected and nonselected rows, zero-fill results and source pointers to complete parameter maps and final status. Rebuild it without account replay:

```bash
python -I tools/research/summarize_regime_candidates.py \
  --source docs/validation/p19-06/historical \
  --output <new-ledger.csv>
```

No repeated historical campaign is run here. Existing P19-03/04/06 results answer their stated questions; another identical simulation would add no information. Missing global selection ledgers, dependence on SNDK, undefined zero-trade statistics and absent fresh OOS remain explicit rather than replaced by larger budgets.

## Independent traded Grid preparation

The identified object is original R04B **B/geometric NVDAUSDT**, [2026-05-14, 2026-08-12) UTC, 2,160 hourly bars. Previously observed: 17 fills, 8 normal cycles, NAV 1004.949997 from 1000 USDT; cycle P&L +5.115978 and residual −0.165981. This known-opportunity window is a **conditional historical study**, not new OOS. It is selected from pre-existing traded-account evidence, not a new window sweep.

Source snapshot identity: run `bde00b2f948842e2b8c2a00465a9f8c6`, data version `352d960fad24e50f1423ff173d838a994a29603d2629652f46c7edc76e5e2a83`, bars SHA-256 `16aa66258880efdace966880f59691a29cb74f4f87428240a5ef247ad044a2ab`. Raw monthly bodies and certified snapshot remain external; no duplicate payloads are committed. Existing P19-06 BTC/ETH version `8c8f6eff169ae73b1779c9cc6b6508e2b93e1ceb102275ff617d0820590be5c3` is a different study input and must not replace this NVDA snapshot.

P19-04 reused these source bars but a different `mc05_grid_tail.json` account without R04B's expiry reseeding. Its observed return was zero; both permutation nulls gave p=0.8218, with 124/200 paths also returning zero and study-family Holm p=1. Those zero-fill results do not reproduce or contradict the separately identified R04B B/geometric traded account. They supply no conditioning-benefit evidence.

The broader [Grid evidence](../../research/grid-funding-execution-evidence.md) prevents treating that positive window as validation of the strategy: its separate funding overlay reduces geometric base P&L to 4.282894 USDT, while the second historical window loses 8.849017 USDT base / 9.031718 stress despite positive adjusted cycle contributions. Both windows lag their causal inventory controls. Grid oscillation capture is economically coherent, but residual inventory, lifecycle and execution regimes dominate account profitability; stable parameters and independent OOS advantage are not established.

Chosen economic boundary: preserve original **unfunded economics plus a separate funding sensitivity overlay**; no funding feedback into the reproduced account. A separate funded-feedback experiment would need its own future declaration. The frozen account campaign is complete; its exact configuration, data and reproduction are recorded in [GRID_PROTOCOL.md](GRID_PROTOCOL.md).

### Frozen R04B account result

Training-only thresholds were trend 0.0233628930 and volatility 0.00439475764. Validation supports all three trend states (UP 127, DOWN 190, RANGE 403 hours) and 186 HIGH-volatility hours. The locked fixed entry is 0.75, trend map is (0.75, 0.75, 0.75), HIGH risk is 0.5 and STATIC scale is 1.0. All 33 declared candidates (3 fixed + 27 trend + 3 risk) remain in the [candidate ledger](traded-grid-candidates.csv); 31 distinct validation accounts were required. The [complete 30-day candidate panel](traded-grid-validation-daily.csv) preserves duplicated identities. No new Test ran before the selection lock.

All five continuous Test arms have exactly the same daily result: **+0.1155013%**, terminal NAV **1001.15501255 USDT**, two buy fills, no realized gross profit, terminal inventory **0.14 base** and unrealized P&L **1.16677176 USDT**. Fees are 0.01175921 and embedded slippage 0.01762824 USDT; maximum drawdown is 0.0611101%. Thus the positive mark-to-market result is not completed-cycle profit. Sharpe 3.1655 annualizes only 30 days and two executions. D−A and all five secondary differences are zero: HAC reports DEGENERATE_VARIANCE with unavailable p-values; stationary intervals [0,0] reflect identical paths, not effectiveness or statistical equivalence. Conditioning improvement is **not established**. Original P19-06 zero-fill Test results remain unchanged.

The installed optimized runner completed all accounts and inference in **51.834 seconds**, two workers/audit, parent peak RSS 165.88 MiB (not summed process memory). Its outer dispatch then failed its output-file check because the preparation manifest declared directory `study` as an output file. The preparation now declares concrete files. A single installed synthetic public dispatch using those same six output declarations succeeded in **14.983 seconds**, with worker/tracker success and all declared files delivered; [delivery receipt](traded-grid-delivery.json) records the commit-pinned wheel and exact paths. This acceptance does not repeat historical accounts. The completed accounts are retained rather than repeated to repair that packaging outcome. [Compact evidence](traded-grid-evidence.json) records both COMPLETED study and FAILED outer dispatch faithfully.

### Reused validation surface and locked execution stress

The three existing fixed-entry validation accounts feed the public parameter-robustness entry without replay. Reused P19-08 stability thresholds admit all three as one local region; its representative is 0.5. The original mean-daily objective selects 0.75, while the existing composite and Pareto rules select 0.5; the Pareto front is {0.5, 0.75}. These are **post-disclosure validation diagnostics**, not new frozen-Test selection: no new Test accounts or claim of improvement is attached to those objective choices. Their full three-candidate × three-objective ledger is retained in the follow-up receipt.

The predeclared 8/12-bp fee/slippage stress uses frozen A and D decision schedules, not market-transformed state recomputation. Both stress accounts retain two fills and 0.14 base residual inventory; return falls from **0.1155013% to 0.1125611%**, costs rise from **0.02938745 to 0.05878901 USDT**, and drawdown rises from 0.0611101% to 0.0625108%. Baseline daily equity and returns reconcile to the original completed accounts within recorded floating-point tolerances. The native stress inference reports **INSUFFICIENT_DATES** at 30 slots and unavailable corrected p-values; no budget or observation window is enlarged. This small friction loss does not resolve residual-inventory or historical-selection risk.

### Recovered nonfeedback funding overlay

The actual 279-event calendar (278 Regular, one Special) was recovered from the retained real input `docs/validation/p7-r09/R04B-base-baseline-funding-settlements.csv`, introduced in `ac3505faa13f2cc9533fb13ba16551c4d521cd36` and present at archive source commit `433cd82`. The [historical archive index](../history/README.md) identifies this retained input; `433cd82:docs/validation/p7-r05/sources.json` records the original Binance fundingRate acquisition and the same Special identity. Recovery used these existing repository/history records, without reacquisition or reconstruction from aggregate P&L. Only time, historical mark, rate and type are consumed: the old account's quantity and funding columns are ignored.

The frozen Test contains **90 Regular events and no Special event**. Actual fills reconstruct 0.14-base terminal inventory in every arm; 46 settlements have nonzero pre-settlement holdings, but all 46 historical rates are zero. Thus each arm's computed Regular funding is **0 USDT**, and the explicit Special-applicable scenario is identical: the sole recovered Special event, 2026-06-04 00:00:00.007 UTC (rate −0.00116812, mark 214.27), is outside Test. Adjusted terminal NAV is **1001.155012548704 USDT**, adjusted profit **1.155012548704 USDT**, return **0.1155012548704%** in both scenarios. This is a computed zero cashflow, not missing data or a substitution of the old account's +4.282894-USDT result.

The existing Decimal `position_settlements` and `account_overlay` algorithms use actual fill event times, settle before exact-tie fills and reconcile reconstructed holdings to saved hourly inventory. Tie cashflow sensitivity is zero. Hourly overlay drawdown is **0.0770699%**, unchanged by funding; this differs from the primary daily-sampled 0.0611101% drawdown because of sampling frequency. No account is replayed and no funding enters original cash, decisions, parameters or primary inference. The [source-bound receipt](traded-grid-funding.json) and [new-account event ledger](traded-grid-funding-events.csv) retain all five arms and both scenarios. The focused funding suite passed **10 tests in 1.16 seconds**, including ignored old-account fields, exact-tie ordering and nonzero Regular/Special arithmetic.

The final changed-workload suite passed **31 tests in 30.56 seconds**, covering public regime/robustness/stress execution, tracker qualification, frozen funding partition binding and rejection of market transformations for fixed Grid schedules. This complements the earlier 226-test integration run. Installed historical follow-up acceptance verifies actual account execution and baseline reconciliation rather than mocked dispatch.

## Performance and next use

P19-06's resumed history campaign took 2,889.15 seconds, peak 256.25 MiB, excluding reused earlier validation work. Each 245-day Grid account took 524–584 seconds versus 0.256–0.275 seconds for a signal account. The immutable schedule already avoids copying/hashing all schedule rows per event. Reusing exact completed validation accounts and retaining declared duplicate identities avoids redundant execution without hiding trials. Grid event/account cost remains the major replay bottleneck; no accelerator is added here.

All nine capabilities now contribute either an executable existing research path or explicitly qualified reusable evidence. Optimized complete-account replay removes the earlier Grid throughput barrier without changing its financial conclusions. Causal timing, scoped selection-bias diagnosis, synchronized stationary resampling, full-strategy permutations, qualified derivative observations, state conditioning, parameter/objective diagnosis and native execution stress share the existing local workflow. No production execution, deployment, CI restoration or next-stage framework is introduced.

| Strategy | Integrated financial disposition |
|---|---|
| V69 | Retained historical comparator; its account return does not inherit V179/V182 resampling, permutation or historical stress inference. |
| V179 | High historical return remains SNDK-concentrated, friction-sensitive and unconfirmed by dynamic permutation; no global search-denominator or fresh-OOS correction is supplied. |
| V182 | No demonstrated superiority to V179; ex-SNDK results weaken and V179 stress cannot be imputed. |
| Historical Grid | Exact configuration distinctions matter. Frozen traded conditioning adds no account improvement; local stability and small friction sensitivity do not establish independently profitable cycle capture. |
| Frozen Funding Carry | Historical economics combine price and carry, with material capacity/funding-direction fragility. The forward observation protocol is unchanged; this campaign adds zero prospective days. |
| P14 Alpha | Zero of three admissions; matched-control uncertainty and cost sensitivity remain negative/inconclusive. No reopened parameter search. |

Historical search ledgers, trustworthy historical publication vintages and genuinely new forward observations are not produced by more replay. The available evidence supports continued offline diagnosis, not strategy promotion. The recovered funding calculation closes the final outstanding computation; its zero Test contribution does not change the negative conditioning conclusion or supply new OOS evidence.
