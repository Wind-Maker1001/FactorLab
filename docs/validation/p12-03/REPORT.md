# Backtest and numerical-kernel performance

## Reproduction

Baseline: `89f2f67`. Intel Core i7-14700KF (28 logical processors), 64 GiB RAM, NVIDIA RTX 2070 8 GiB (driver 617.42), Windows 11 build 26340. Python 3.13.9, NumPy 2.3.4, Pandas 2.3.3, SciPy 1.16.3, Zig 0.15.2. BLAS/OpenMP/NumExpr threads are fixed to one before importing numerical libraries. Historical inputs are the preserved `Qlib_v182_v179` parquet fixtures; the historical replay window is 2006-11-20 through 2026-11-20. Tier-2 uses the same calibration window, 252 historical warmup sessions, a 252-session simulated horizon, synchronous moving-block bootstrap, seed 1729, and paired V69/V179/V182 strategy evaluation.

Run `tools/research/benchmark_p12_03.py --package <Qlib_v182_v179> --output <new-directory> --workload tier2 --paths 64 --repeats 3`. Profiling is a separate invocation with `--profile`, not part of timing samples. Outputs retain each result for financial differential comparison.

## Initial measured hotspots

A four-path Tier-2 cProfile run took 1.381 seconds. Pandas row-wise 75th-percentile calculation consumed 0.480 seconds (34.8% cumulative); the Ridge forecasting function consumed 0.292 seconds (21.1%), including repeated 63-session beta, 28-session mean and 5-session residual reductions. Target computation consumed 0.157 seconds (11.4%). These are cumulative, potentially overlapping call-tree times, not additive self-time percentages.

The existing implementation already shares indicators across the three paired strategies and already provides native/CUDA Grid kernels and memory-mapped cross-sectional replay inputs. Those facilities are the reuse baseline, not newly introduced optimizations.

## Final measurements

Three interleaved baseline/optimized runs use identical inputs, seed, horizon and single-thread numerical settings. A separate 16-Worker research study was active on the host; these are shared-host observations. Raw times and host CPU ranges are retained in `measurements.json`.

| Workload | Before median seconds (range) | After median seconds (range) | Median change |
|---|---:|---:|---:|
| Tier-2, 64 paired paths | 15.452 (15.270–16.094) | 7.623 (7.460–10.941) | 50.7% faster |
| 20-year independent historical replay | 13.895 (8.839–20.671) | 9.315 (4.564–12.872) | 33.0% faster |
| P11 multi-mechanism execution kernel, 1008 sessions | 0.204 (0.198–0.214) | 0.210 (0.208–0.228) | unchanged kernel; timing noise |
| Existing native Grid, 64 paths × 3 level settings | 0.0020 (0.0020–0.0021) | 0.0028 (0.0019–0.0040) | unchanged kernel; below useful timing scale |

Tier-2 median CPU time decreased from 10.141 to 5.172 seconds (49.0%); historical replay decreased from 9.938 to 6.813 seconds (31.4%). Tier-2 throughput increased from 4.14 to 8.40 paths/second. Median process peak working set was 159.98 → 159.09 MiB for Tier-2 and 164.79 → 164.71 MiB for history: the 30% memory-reduction target was not achieved. The interpreter/dependency footprint dominates these workloads. Window views avoid copying input histories; centered beta workspaces are overwritten and released before fitting rather than retaining multiple full window products.

## Change size

Numerical/runtime sources: +51 / −24 lines, net +27. New benchmark driver: 234 lines; new regression tests: 46 lines. Remaining additions are measured evidence and this report, not new runtime infrastructure.

## Implementation and correctness

The row-quantile kernel sorts the small cross section in one batch, excludes NaNs, preserves empty-history results and matches NumPy linear interpolation arithmetic. Ridge uses window views with centered covariance reductions, preserving the original variance threshold and label maturity boundaries rather than replacing them with cancellation-prone raw cumulative moments. Historical replay selects ticker columns once and reuses each day's marked notionals; sell-before-buy execution, fill admission, fees, price precision modes and cash updates are unchanged.

All three final repeats compare complete outputs exactly against the frozen baseline. Historical comparison includes daily cash/NAV, fills, orders, targets, attribution, metrics and accounting audit. Tier-2 comparisons cover all three paired strategies, plus eight-path tests of correlated GBM, Student-t GARCH and regime-conditioned bootstrap with SNDK included. Python 3.13: 66 related regression tests passed; Python 3.14: seven new kernel tests passed. Tests cover missing cross-sectional history, ties, flat markets and future-data isolation; the existing independent sklearn Ridge comparison remains passing. Real order and Decimal accounting precision were not changed.

The P11 benchmark is a deterministic kernel workload using retained historical bars and causal momentum targets, not a rerun of a complete P11 campaign. The historical workload uses the existing native V69 adapter and independent Qlib-compatible replay engine, not every externally installed Qlib package. No full campaign speedup is claimed from those kernel measurements.

## Parallel scaling and remaining opportunities

Windows spawn, 64 paths, eight paths per task, three runs each:

| Workers | Median seconds | Speedup / efficiency versus one spawned worker | Peak family RSS MiB |
|---|---:|---:|---:|
| 1 | 9.887 | 1.00 / 100% | 300.2 |
| 2 | 7.738 | 1.28 / 63.9% | 440.1 |
| 4 | 8.432 | 1.17 / 29.3% | 717.1 |

Pool creation and imported numerical libraries overwhelm small batches; more workers are not a general optimization. Existing long-lived production study pools and mapped cross-sectional inputs should be reused. These observations do not select an optimal Worker count for an idle machine or the P/E core split. Process-tree RSS is sampled at 50 ms and double-counts shared pages; process peak working set is the OS lifetime peak, including preparation. Timing includes sampling and pool startup, but excludes result artifact writes and financial comparisons.

The P11 profile exposes account reads/Decimal broker work, which overlaps the production execution architecture boundary; this change does not bypass those semantics. Grid already spends only milliseconds in the native batch path. No new SQLite, logging or request-isolation shortcut was introduced. Further gains should target larger sustained pool workloads, mapped calibration inputs when measured IPC warrants them, and strategy target generation in historical replay. Linux/Colab performance was not measured in this run.

Evidence: raw repeated measurements, model/scaling outputs, before/after function profiles and retained input manifest accompany this report. Run `--baseline-ref 89f2f67` to reproduce old kernels, then run the new kernels with `--compare <baseline-output>`; comparison occurs outside the timed region. `--workers N` explicitly measures Windows-compatible spawn. `--profile` disables memory sampling to keep monitor work out of the function profile.
