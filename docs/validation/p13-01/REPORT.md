# Parallel research throughput and memory

## Reproduction and measurement

Baseline: `433cd82900689424b43b44fca2cd8dc4dcdc123a`, including P12-03. Windows 11, Intel i7-14700KF, 64 GiB RAM, Python 3.13.9. Tier-2 inputs are the retained `Qlib_v182_v179` historical parquet fixtures, 2006-11-20–2026-11-20 calibration, 252-session historical warmup and 252-session simulated horizon. The initial comparison uses synchronous moving-block bootstrap, seed 1729, SNDK omitted, and all three paired strategies.

`tools/research/benchmark_p13_01.py --package <package> --output <new-directory> --paths 1024` measures cold and sustained batches in one pool per worker configuration. `--mode mapped --compare <baseline-directory>` checks all pathwise outputs outside the timed interval. `--limit-baseline` isolates shared-input/scheduling changes from runtime BLAS limiting; the old worker is loaded from the fixed Git revision. Task serialization is measured separately. Output writes are timed separately and included in `complete_seconds`; numerical comparison is excluded. The process sampler runs at 200 ms.

Windows private commit and private resident working set (USS) are separate quantities. RSS minus USS is shareable residency, not uniquely owned physical memory. Family RSS sums working sets and double-counts shared physical pages. The evidence does not label that sum as deduplicated physical memory.

## Initial diagnosis

Before changes, 1024 paths with eight workers took 18.707 seconds cold and 13.555 seconds sustained. Sixteen tasks serialized 13,284,208 bytes in 7.5–9.0 ms. Worker CPU totals were 56.672 and 56.594 seconds; sustained chunk service times ranged from 5.339 to 6.935 seconds. Family peak private commit was 1,304,330,240 bytes and peak USS was 894,529,536 bytes. Host CPU utilization was 44.1–64.0%; this initial shared-host run is diagnostic, not the final controlled speedup comparison.

This makes Python pickling time alone an insufficient explanation for large throughput gains. Startup dependencies, worker scheduling and service-time imbalance require separate measurement. The existing Tier-2 pool already persists across model/seed/execution batches. Cross-sectional replay already stages NPY mappings, caches loaded inputs per worker and bounds pending futures at twice the worker count.

A fixed single-thread import measurement attributed approximately 56 MB private commit to the worker's NumPy/Pandas dependency set and 104 MB after loading Tier-1/statistical dependencies. Moving unused dependencies to their actual callers reduced Tier-2 module import private commit to 56,012,800 bytes with no SciPy modules loaded. This is an import-footprint result, not yet a claim of 30% whole-task peak memory reduction.

## Changes and financial equivalence

A study-scoped Tier-2 pool stages immutable calibration arrays once as read-only NPY mappings. Tasks carry calibration identity, path ranges, model, seed and financial execution parameters. Worker-local caches retain mappings across batches; the pool exits before its temporary input directory is removed. Dynamic completion-order collection keeps at most twice the worker count in flight and restores original path order before statistical summarization. The existing pool factory supplies spawn and runtime BLAS controls. Market generators, strategy kernels, sampling and statistical formulas are unchanged.

The initial mapped 1024-path run matched all three baseline strategy outputs exactly in both repeats. The complete-study regression compares convergence prefixes, expanded paths, model comparison, calibration sensitivity, execution stresses and financial statistics against direct serial workers. Twenty-eight related regressions passed, including both SNDK settings, multiple calibration inputs, model/seed/cost isolation, a complete-study statistical differential, the twice-worker in-flight bound and cleanup after worker failure.

## Worker scaling

1024 paths, two successive batches per pool, one observation for each cold/sustained state. Both variants use single-thread numerical libraries. Every mapped financial result matches its frozen-baseline counterpart exactly.

| Workers | Baseline cold / sustained seconds | Mapped cold / sustained seconds |
|---|---:|---:|
| 1 | 33.672 / 31.710 | 35.815 / 34.925 |
| 4 | 11.322 / 8.887 | 10.744 / 9.766 |
| 8 | 8.427 / 5.068 | 6.780 / 5.253 |
| 12 | 8.067 / 3.893 | 6.194 / 3.834 |
| 16 | 8.944 / 3.158 | 6.130 / 3.165 |
| 20 | 10.098 / 3.050 | 6.615 / 3.007 |
| 28 | 12.809 / 3.137 | 7.589 / 2.913 |

This curve supports startup improvements, not a 1.5–2× sustained throughput claim. Twenty workers provide a useful large-batch test configuration without paying for eight additional processes to gain only about 3% sustained throughput in this sample. The existing production default remains unchanged. Windows CPU-set topology reports eight dual-thread cores in efficiency class 1 (logical processors 0–15) and twelve single-thread cores in class 0 (16–27). Default scheduling remains enabled in this curve; topology alone does not establish optimal affinity.

Some scaling resource samplers stopped early on Windows `AccessDenied` while querying exiting processes. Their observed memory peaks are incomplete and are not used to establish the memory-reduction target. Subsequent sampling records inaccessible-process samples explicitly and continues sampling other processes. The accompanying timing/financial results completed successfully.

## Large batches and complete task

Twenty workers; each pair uses the same financial inputs and seed. Times below include output writes and, for the cold batch, input staging/pool construction. Financial differential comparison is outside batch timing.

| Paths | Baseline cold / sustained seconds | Mapped cold / sustained seconds | Sustained paths/second, before → after |
|---|---:|---:|---:|
| 4096 | 18.660 / 11.848 | 14.670 / 11.428 | 346.65 → 359.94 |
| 10000 | 35.555 / 27.415 | 29.855 / 27.100 | 365.80 → 371.01 |

The full study driver `tools/research/benchmark_p13_01_study.py` exercises six market models, two seeds, three historical calibration windows, progressive 64/128-path prefixes, a 256-path expansion, and both execution-cost scenarios at the original 252-session horizon and 999 bootstrap resamples. The complete study took 45.051 → 42.016 seconds (6.7% less), plus 0.009/0.008 seconds to write results. These complete-study times include calibration fitting, input staging, spawn, computation, statistics and pool shutdown; initial market loading/calibration-dataset preparation precedes them. All financial fields match exactly. This is a complete reduced-path study, not a full default campaign at every default scale.

### CPU, memory and IPC

10000 paths, twenty workers:

| Metric | Baseline | Mapped |
|---|---:|---:|
| Peak family private commit, MB | 3040.83 | 2124.39 |
| Peak family private resident working set, MB | 2095.46 | 1316.89 |
| Peak family RSS, MB, shared pages counted per process | 3119.23 | 2017.94 |
| Peak family shareable residency, MB, not deduplicated | 1028.80 | 706.08 |
| Sustained worker computation CPU seconds | 444.55 | 451.80 |
| Serialized task payload per batch, bytes | 33,235,544 | 69,784 |

Private commit decreased **30.1%**, private residency **37.2%**, and submitted task payload **99.79%**. These memory samples cover both batches and shutdown; neither 10000-path run had inaccessible-process samples. For 4096 paths private commit decreased from 2993.14 to 2072.62 MB (30.8%); two inaccessible-process samples in the baseline are explicitly retained and excluded from complete-family peak aggregation, rather than silently treated as zero.

Mapping load service time summed across workers was 1.729 seconds cold and 0.00052 seconds sustained for 10000 paths, demonstrating per-worker calibration reuse. Worker CPU consumption did not fall: the existing numerical kernels still dominate. Return-observation service time sums across overlapping workers and includes parent scheduling; it is not an additive wall-time component or an isolated pipe-transfer measurement. Queue telemetry likewise includes spawn/import and waiting when applicable. Pure serialization occupied about 11–14 ms for the old 10000-path payload; removing those bytes cannot explain a large sustained compute speedup.

The 1.5–2× sustained throughput target was **not achieved**. Cold startup, memory ownership and task transport improved while stable computation remained essentially unchanged. Single-/four-worker stable batches in the scaling run were slower after mapping (34.925/9.766 versus 31.710/8.887 seconds); shared-input memory savings are not a general small-pool speedup. No numerical shortcut or financial change was introduced to obtain a target number.

Host activity remains material: the large-batch sampler observed 47–100% total host CPU. Concurrent research measurements were coordinated, but a short single-process profiling task overlapped part of this window and unrelated host load was not eliminated. These are workstation observations, not isolated-machine confidence intervals. The evidence retains each cold/sustained observation rather than presenting two different states as repeated estimates of the same quantity.

## Remaining measured work and boundaries

- FIXME: P11 real account batch scaling cannot be rerun from the retained evidence: the original local public-panel/target/reference bundles were deleted. Existing cross-sectional mapped-input regressions remain applicable; old public benchmark summary statistics and synthetic account paths are not new real-workload performance evidence.
- Existing strategy computation remains the dominant sustained cost; further numerical optimization belongs to the historical/factor kernel work, not a new scheduler.

### Hybrid-core placement and task granularity

`--cpu-affinity` restricts only the benchmark process and its inherited worker affinity. A 1024-path mapped run on one logical processor per P core (0/2/4/6/8/10/12/14) took 5.624 seconds cold and 3.626 sustained. Eight E-core processors (16–23) took 17.454/15.200 seconds. Sustained worker CPU totals were 25.891 and 56.594 seconds, respectively; effective worker CPU utilization was about 7.14 versus 3.72 cores. Host utilization ranged 59.3–75.2% and 43.5–53.6%. These observations expose both per-core compute differences and scheduling/contention, not an isolated hardware-only 4.2× P/E speed ratio. Both runs match frozen financial outputs exactly. The production pool does not force affinity.

With twenty configured workers but 128 paths per task, 1024 paths provide only eight tasks and eight active worker PIDs. That run took 16.133/12.845 seconds cold/sustained, compared with 6.615/3.007 for the finer default configuration in the earlier scaling window. This is an underfilled-pool diagnostic, not a same-placement causal estimate of chunk-size speedup; host and placement differ between windows. Its financial outputs also match exactly. Configured logical-worker count alone is not a sufficient concurrency or load-balancing measure.

Runtime changes: +158 / −48 lines, net +110, across Tier-2 orchestration and its study-scoped mapped-input helper. Necessary regression coverage adds 123 lines. The two reproducible benchmark drivers add 257 lines; report/evidence text is separate. Shared pool/BLAS helpers and cross-sectional scheduling are reused without modifications.

The benchmark output directories retain `measurements.json`, per-worker resource samples and exact pathwise outputs. The complete-study driver emits its configuration, complete-task measurements and both financial results. Generated evidence remains local under the repository's evidence policy; the tables above retain the measured conclusions.
