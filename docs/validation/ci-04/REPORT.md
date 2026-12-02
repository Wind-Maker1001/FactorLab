# CI-04 slow-test and computation performance investigation

## Baseline

Subject: `f67751d2`.

The historical reference is successful PR validation run [46685498462](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46685498462). Its Python 3.13 shard 0 ran on Windows Server 2025, runner image `windows-2025-vs2026` version `20261123.321.1`. The following are measured pytest phase durations, not estimates:

| Test | Phase | Seconds |
| --- | --- | ---: |
| `test_grid_batch_dynamic.py::test_continuous_history_order_capacity[ATR]` | call | 267.66 |
| `test_grid_batch_dynamic.py::test_breakout_rebuild_and_old_order_fill[arithmetic]` | call | 98.13 |
| `cross_market/test_research.py::test_us_four_models_topk_execution_e2e` | call | 87.06 |
| `test_grid_batch_dynamic.py::test_continuous_history_order_capacity[B]` | call | 63.76 |
| `market_structure/test_delivery.py::test_full_three_frequency_synthetic_run_and_all_contract_states` | setup | 48.62 |
| `test_demo_grid_performance.py::test_r08_tail_risk_and_stress_smoke` | call | 38.77 |
| `test_factor_candidates.py::test_selection_is_train_only_and_deterministic` | call | 30.96 |
| `test_factor_candidates.py::test_selection_is_train_only_and_deterministic` | setup | 25.27 |
| `test_factor_discovery_integration.py::test_actual_40_record_full_loop_and_artifacts_verified` | setup | 21.53 |
| `test_factor_discovery_integration.py::test_actual_repeat_same_hashes_normalized_asts_and_numerical_outputs` | call | 21.38 |
| `test_factor_ablation.py::test_all_arms_actual_fit_inputs_reload_and_fixed_parity[ridge]` | call | 21.00 |
| `test_factor_ablation.py::test_all_arms_actual_fit_inputs_reload_and_fixed_parity[xgboost]` | call | 18.86 |
| `test_factor_ablation.py::test_all_arms_actual_fit_inputs_reload_and_fixed_parity[lightgbm]` | call | 18.63 |
| `test_grid_batch_dynamic.py::test_continuous_history_order_capacity[C]` | call | 18.46 |
| `test_factor_ablation.py::test_all_arms_actual_fit_inputs_reload_and_fixed_parity[factor_score]` | call | 18.45 |

The seven-point breakout test is the first native Grid invocation in its file. Native compilation is lazy and included in that call's pytest duration; separate cold compilation from warmed computation before attributing its 98.13 seconds to the simulation algorithm.

## Investigation status

Original-subject Grid dynamic baseline completed: **21 passed in 410.65 seconds**. ATR capacity took 307.36 seconds, B 81.91 seconds, C 18.13 seconds; warmed arithmetic breakout took 0.08 seconds. The capacity workload remains 2,004 observations with more than 1,000 order proposals; ATR additionally requires more than 100 rebuilds. No tolerance or economic assertion has been changed.

The same 2,004-point ATR native simulation, including input preparation and result extraction with tracing enabled, measured 0.296809 / 0.263217 / 0.305498 seconds over three consecutive calls (median 0.296809 seconds). The second and third calls performed no process file reads or writes. These measurements locate the capacity bottleneck in the Paper reference path, not the native state machine. Independent Paper cProfile completed in 376.985 seconds (366.281 CPU seconds), with 273,724,549 calls. Profiled time is not mixed with normal wall-clock baselines. There were 12,023 saves (240.370 cumulative seconds), including 205.075 seconds rebuilding the serialized full-history snapshot. The 24,043 authority calculations consumed 82.917 cumulative seconds and issued 48,176,160 hash updates. Peak process working set was 228,372,480 bytes; process file read/write counts and bytes were zero. The dominant complexity is repeated full-history snapshot serialization and authority hashing, not disk latency. These cumulative costs overlap their callers and must not be added to parent times.

All six JUnit artifacts have been aggregated. Each node below has two observations (Python 3.13 and 3.14); JUnit includes setup/teardown in its test-case duration, unlike the phase table above.

| Node | Cumulative seconds |
| --- | ---: |
| Grid continuous history ATR | 459.445 |
| Runtime migration external | 178.716 |
| Runtime migration v69 | 155.600 |
| Runtime migration v179 | 147.022 |
| Runtime migration v182 | 144.671 |
| Grid breakout arithmetic | 143.787 |
| US four-model TopK E2E | 141.824 |
| Grid parameter study trace without fills | 138.059 |
| Grid funding own mark/prefill, rate0 | 120.061 |
| CLI phase2 walk-forward/compare | 110.254 |
| Grid continuous history B | 102.887 |
| Runtime migration binance-frozen | 101.560 |
| Factor candidate deterministic selection | 90.125 |
| Market structure three-frequency delivery | 84.593 |

A second real CI sample, run [46688320602](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46688320602), confirms the ranking rather than relying on one run: six-artifact cumulative ATR capacity was 648.693 seconds, B 146.943 seconds, C 39.664 seconds, candidate selection 88.319 seconds and market-structure delivery 66.699 seconds. First breakout arithmetic again included cold native compilation (151.748 cumulative seconds).

Local environment: Python 3.13.9 (MSC v.1944 AMD64), Windows 11 Pro 10.0.26340, Intel64 Family 6 Model 183 Stepping 1, 20 physical / 28 logical CPUs, 68,523,327,488 bytes RAM. Independent robustness research processes were reported active from 2026-12-02 01:56, overlapping the later short diagnostics. Those timings are shared-machine observations, not exclusive-machine measurements. The pending full-focus comparison must record competing load and must not label a coordination window as machine isolation. TODO: Complete repeated full-focus baseline/optimized distributions and dependency/thread configuration capture.

## Incremental persistence implementation

Continuous-capacity Paper stores now separate historical order/confirmation rows from the hot account snapshot. Unchanged immutable records are not re-encoded or rewritten. The `snapshot` SQL view reconstructs the complete legacy account projection for existing readers, and its update trigger preserves direct snapshot-update behavior. Existing snapshots and their continuous-capacity policy marker migrate in the same transaction; individual commands retain their original transaction, journal and rollback boundaries. Bounded stores retain their existing physical layout.

Grid checkpoint version 5 hashes cached 64-record pages instead of repeatedly hashing all serialized historical bytes. Version 4 checkpoints remain readable and are validated with their original authority algorithm before the next command writes version 5. Account identity, cash, positions, quotes, sequence and journal cursor remain bound to the authority digest.

Targeted migration/reopen, SQL projection/update, cross-store invalidation, incremental write counts, record deletion/reordering and rollback regressions have been added. Combined storage, legacy-checkpoint upgrade, historical-authority tamper detection, Paper control and Grid transaction regressions: **62 passed in 5.34 seconds**. Short Grid dynamic parity plus initial storage regressions: **22 passed, 3 capacity cases deselected in 6.05 seconds**. Full-scale capacity measurements remain separate from these short correctness runs. Additional dynamic parity, large financing snapshot capture/replay/restart and pair-batch evidence regressions passed **20 tests in 4.19 seconds**, excluding only the three full-capacity cases. Authority-page boundary regressions cover record changes at positions 63/64/129, dictionary reordering and deletion, comparing cached digests with clean recomputation; the expanded incremental suite passed **10 tests in 0.54 seconds**.

Optimized production Paper ATR completed three unchanged 2,004-point traced simulations in **23.024 / 28.375 / 40.940 seconds** (median **28.375**, range **23.024–40.940**); CPU times were 22.688 / 27.859 / 39.547 seconds. Each repetition performed zero process file reads/writes. Process peak working set reached 252,243,968 bytes over the three repetitions. Relative to the original unprofiled ATR test call of 307.36 seconds, the optimized production median is 10.83× lower, but this is a preliminary cross-run comparison: repeated baseline production timings and complete focus-suite comparison remain pending. All three optimized repetitions matched the original Paper terminal, trace, fills and events arrays exactly. The increasing CPU time across repetitions is recorded rather than attributed solely to external contention. Original profiled time (376.985 seconds) is not used as the speedup denominator.

Cross-connection regressions exposed stale-history writes, non-atomic reads of core/history, and saves from connections opened before migration. Saves now refresh their history cache against the committed revision, standalone incremental loads use a single read transaction, and existing bounded connections adopt persisted continuous capacity before saving. Standalone saves acquire the write transaction before checking persisted policy, so migration cannot race that decision. The expanded storage/Paper transaction suite passed **65 tests in 5.74 seconds** after this change; combined migration and cross-market accounting/rejection coverage also passed **104 tests in 7.99 seconds**.

A bounded redundancy diagnostic (64 factors, 10 dates × 24 symbols, summary-only) made 467,200 profiled calls in 0.648 seconds, including 40,321 `array_equal` calls consuming 0.225 cumulative seconds. Pair coverage, evidence accumulation and exact-duplicate comparisons are now vectorized; temporary exact comparisons are bounded to 64 pairs. Numerically unstable pairs retain the existing paired-observation Pearson recomputation.

Same-input comparisons against the baseline implementation preserved summary and daily DataFrames exactly, including duplicate columns, missing masks, infinite values, unpaired extremes, near-constant variation and zero-pair inputs. Three unprofiled repetitions on the bounded diagnostic gave:

| Diagnostic | Original seconds | Optimized seconds | Median speedup |
| --- | --- | --- | ---: |
| Complete, daily output | 0.531 / 0.512 / 0.523 | 0.0621 / 0.0613 / 0.0619 | 8.45× |
| Complete, summary only | 0.505 / 0.486 / 0.472 | 0.0212 / 0.0221 / 0.0212 | 22.87× |
| Missing/extreme, daily output | 0.560 / 0.531 / 0.547 | 0.1116 / 0.1141 / 0.1139 | 4.80× |
| Missing/extreme, summary only | 0.497 / 0.501 / 0.500 | 0.0731 / 0.0731 / 0.0704 | 6.85× |

Optimized summary-only profiling made 24,818 calls in 0.038 seconds. These short diagnostic timings are hotspot evidence, not full-suite or isolated-machine capacity results; full-scale measurements must run without competing benchmark workloads. TODO: Complete repeated full-focus timings and research/model/market-structure analysis.

## Full-focus first repetition

The first optimized focus run completed in 535.000 seconds process wall time (pytest 532.49 seconds): **145 passed, 2 failed**. Both failures are protected-history comparisons whose referenced Git objects are missing locally: discovery baseline `48ea4dd8c1876c1515f3172c9bb2e812f20ebe82` and market-structure baseline `39eecf869c9c2075ba3f6e3c76aeba3338c63432`. Fetching the historical objects failed with remote `upload-pack: not our ref 39eecf869c9c2075ba3f6e3c76aeba3338c63432`. The assertions have not been disabled or rewritten. Subsequent repetitions stopped on this failure, so this is not a completed three-repeat result.

Actual call durations in that run: ATR capacity 41.81 seconds, B capacity 12.77 seconds, C capacity 5.57 seconds and US four-model E2E 17.09 seconds; market-structure module setup was 28.50 seconds. All three original-scale capacity economic assertions passed. TODO: Restore the required historical objects without changing their identity, rerun the two protected-content checks, and complete comparable original/optimized focus repetitions.

## Fixture and secondary-path investigation

Candidate generation, discovery integration and market-structure delivery already use module-scoped fixtures; widening their scope is not an identified saving. Discovery repeat execution, future-label perturbation and model-arm fits verify different contracts, so they remain intact. The five-year pilot explicitly overrides provider retry count to zero: default provider backoff is not its measured root cause and has not been changed.

One 30-minute market-structure observation produced 163 values in 0.142 profiled seconds (211,025 calls): aggregation consumed 0.027 cumulative seconds, two membership calls 0.016 and market context 0.009. This sample does not establish a dominant AsOfStore bottleneck; no temporal-selection cache has been introduced. Full delivery still covers all three frequencies, six sessions and independent conservation/receipt checks.

The extended public `tools/research/profile_grid_batch.py` can record unchanged full-scale ATR/B/C input results, wall/CPU time, process memory/I/O and optional profiles. Its 2,004-point native ATR output reproduced the saved original native terminal, trace, fills and events exactly. This validates the workload reconstruction, not an optimized Paper speedup.

## Cross-market execution

A model-free bounded execution diagnostic (20 identities, 19 June 2024 sessions, 77 trades) took 0.824 profiled seconds and 1,349,282 calls. Pandas indexing consumed 0.446 cumulative seconds; validation constructed 840 iterable row selections and repeated conversions. The execution loop now reads its two valuation fields through scalar indexing, retaining finite/positive checks and held-before-target rejection order. It builds daily indexed groups only for the requested sessions after the original whole-input duplicate check. Original unprofiled repetitions were 0.3811 / 0.3040 / 0.3874 seconds; optimized repetitions were 0.0679 / 0.0763 / 0.0695 seconds (median 5.48× faster). NAV, trades, positions, rejections and corporate-action outputs matched the baseline exactly. Optimized profiling made 301,089 calls in 0.158 seconds. Three targeted causal timestamp, unfunded-sale-fee and coverage/valuation regressions passed in 3.95 seconds. TODO: Complete broader execution regressions and full E2E measurements.

## Trigger recommendations

Keep these original-scale capacity nodes distinct from short economic contracts:

- `tests/research/test_grid_batch_dynamic.py::test_continuous_history_order_capacity[C]`
- `tests/research/test_grid_batch_dynamic.py::test_continuous_history_order_capacity[ATR]`
- `tests/research/test_grid_batch_dynamic.py::test_continuous_history_order_capacity[B]`

Run all three for changes reaching Paper storage, controller transactions, broker accounting, Grid strategy/execution, funding-adaptive policy or batch simulation/input/native kernels; also retain a scheduled/manual full-pressure route. Use actual production-consumer dependency closure, not only changes to the test file. Each case retains 2,004 observations and its independent proposal/rebuild assertions.

Keep short Paper/native parity, fees, funding, fills, conservation and checkpoint/migration contracts in ordinary relevant-change validation. Cold native compilation explains the first breakout test's historical duration and is not grounds for dropping that contract. Candidate/discovery determinism, future perturbation and train/OOS boundaries are independent evidence, not redundant merely because they execute similar pipelines. Market-structure delivery and V179/V182 migration contracts likewise retain their economic assertions. Broader stress/long-history separation should be based on their full measured runtimes and consumer paths, not test-name heuristics. These recommendations do not change selectors, sharders or workflows.
