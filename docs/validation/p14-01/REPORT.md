# P14-01: Tier-2 numerical kernels

## Workload and baseline

The integrated P13 reference is revision `3b4472a`. Measurements use Python 3.13 and retained Qlib history: 2006-11-20–2026-11-20, SNDK omitted, 252 warmup sessions and 252 simulated sessions. Financial references are retained independently of optimized indicator/account execution.

## Initial numerical profile

A worker-side cProfile run over 32 synchronous moving-block bootstrap paths recorded 1.809 seconds total (profiling overhead included). Paired strategy simulation accounted for 1.787 seconds; target construction 0.466 seconds cumulative; rolling covariance 0.311 seconds; Ridge 0.218 seconds. These overlapping cumulative times are not additive. Path generation is not the leading hotspot for this model.

## Implemented numerical paths

Array-only indicator preparation invokes the same compiled Pandas rolling kernels, preserving window bounds, minimum observations, missing-value handling, and variance degrees of freedom while removing Series/DataFrame construction and alignment. The original Pandas implementation remains callable as the financial reference.

The compiled account path uses the existing Zig C++ toolchain, ctypes, cached compilation, and strict floating-point options. Each strategy has its own cash, holdings, and target decisions. Fixed-universe sums preserve NumPy's reduction order; masked sums preserve compressed asset order. Optional daily traces include cash, NAV, drawdown, exposure, cumulative fees/fills, holdings, signed fill quantities, per-fill fees, and target weights.

Synthetic differentials cover both SNDK settings and random, constant, missing-data, and near-constant markets, with exact indicator, financial-summary, and daily-trace equality. The real-input six-model campaign below separately validates frozen generated paths.

## First 10000-path measurement

At 20 workers, the frozen integrated P13 numerical implementation measured 26.792 seconds sustained (373.24 paths/second); optimized mapped execution measured 7.818 seconds (1279.14 paths/second), a 3.43× ratio. Both cold and sustained optimized result sets matched the frozen reference exactly for all 10000 path summaries. The initial frozen run used the legacy benchmark transport with thread limits; the mapped-to-mapped comparison below isolates the numerical change.

## Mapped-to-mapped scaling

Both revisions used the unchanged P13 mapped pool, two batches per fresh pool, identical historical inputs and single-threaded numerical libraries. The table records the second, sustained batch.

| Paths | Workers | P13 seconds | Native seconds | Speedup | P13 worker CPU seconds | Native worker CPU seconds |
|---:|---:|---:|---:|---:|---:|---:|
| 1024 | 1 | 38.354 | 7.963 | 4.82× | 38.05 | 7.88 |
| 1024 | 4 | 10.646 | 2.284 | 4.66× | 41.30 | 8.92 |
| 1024 | 8 | 5.515 | 1.356 | 4.07× | 43.12 | 10.14 |
| 1024 | 12 | 4.075 | 1.124 | 3.63× | 45.50 | 11.48 |
| 1024 | 16 | 3.379 | 1.071 | 3.16× | 46.58 | 12.48 |
| 1024 | 20 | 2.954 | 0.996 | 2.97× | 47.22 | 12.36 |
| 4096 | 20 | 11.971 | 3.477 | 3.44× | 192.75 | 50.84 |
| 10000 | 20 | 26.824 | 8.444 | 3.18× | 466.97 | 118.91 |

All cold and sustained optimized path summaries matched the frozen P13 results exactly. The 10000-path mapped comparison reached 1184.23 paths/second versus 372.80, without changing scheduling or shared-memory code.

At 10000 paths/20 workers, peak sampled process-family private commit was 2007.38 → 2052.67 MiB (+2.3%); private residency (USS) was 1237.15 → 1302.47 MiB (+5.3%). These include parent and workers, sampled every 200 ms; summed RSS is not used as physical-memory evidence.

The six-model differential additionally compared 768 frozen real-calibration paths (two seeds, normal/stressed costs and capacity) with exact daily traces for all three accounts. The initial regression run passed 70 tests.

## Complete default-scale six-model study

Using all six models, three calibration windows, five seeds, convergence prefixes 256/512/1024/2048/4096, 10000-path expansion and execution stresses, the unchanged study driver measured **317.088 seconds for P13 versus 104.408 seconds for native (3.04×)**. Every financial field in the complete study, including tail-risk summaries, intervals, convergence and stress outputs, matched exactly. Preparation took 0.130 and 0.121 seconds respectively. Parent CPU time reported by the study was 81.375 versus 44.078 seconds; this is not worker-family CPU time.

The complete-study sampler recorded peak family private commit 2012.37 → 2055.13 MiB and USS 1247.77 → 1290.19 MiB. Summed per-PID CPU increments over observed samples were 5192.67 → 1471.69 seconds; sampling excludes time before each PID's first observation and after its last observation, so these are observed family CPU increments rather than exact lifetime totals.

## Remaining numerical hotspots

A separate final 32-path diagnostic measured 0.970 seconds unprofiled reference execution versus 0.376 seconds native execution. The line-instrumented native run attributed 0.196 seconds to Ridge inputs/prediction, 0.072 seconds to indicators/residuals, 0.009 seconds to native account targets/execution/valuation/risk, and 0.007 seconds to path generation. Line tracing strongly inflates Python per-line loops, so its reference order/fill/valuation timings are diagnostic only, not additive estimates of uninstrumented throughput. Ridge now dominates numerical service time; its original reductions and solver are unchanged.

Working arrays are bounded to one path per active worker, inside existing bounded chunks; the implementation does not materialize all paths or introduce an additional batching scheduler. Cross-path Ridge batching remains a possible follow-up, but changing reduction order is not needed to achieve the measured improvement.

## RTX 2070 feasibility

The retained CUDA environment executed CuPy 14.2.0 on the RTX 2070. It emitted optional NumPy-ABI import diagnostics and a CUDA-path warning, but the kernel and all recorded transfers completed. This experiment computes a subset (28/63-session means, variance and covariance), not complete strategy features or accounts.

| Paths | CPU subset ms | H2D ms | Kernel ms | D2H plus host ms | End-to-end ms | Device MiB |
|---:|---:|---:|---:|---:|---:|---:|
| 8 | 7.418 | 0.249 | 0.344 | 0.508 | 1.101 | 1.26 |
| 32 | 20.004 | 0.601 | 1.044 | 1.691 | 3.336 | 5.04 |
| 128 | 100.124 | 1.610 | 3.960 | 6.977 | 12.547 | 20.18 |

The table uses the last of three warm measurements; CPU timings are serial subset calculations, not the 20-worker research baseline. CUDA centered-window reductions differed from the reference by up to 1.05e-8, despite identical missing-value masks. No GPU financial backend is enabled: the subset timing does not prove complete-study benefit or unchanged threshold decisions, and Ridge remains the larger hotspot. TODO: A future exact rolling CUDA backend must validate the full indicator graph and account boundaries and demonstrate complete-study benefit before selection. Branch-heavy account execution remains on native CPU.

## Verification and reproduction

The final combined targeted regression run passed **91 tests**, including high opening gaps, cash constraints, missing/zero execution prices, zero/missing volume, normal/stressed capacity, both SNDK policies, missing/constant/near-constant markets, optional-compiler fallback and three nextafter-neighbor threshold cases. A separate two-worker cold-cache compilation/publication test also passed; immutable libraries are published atomically without replacing another worker's loaded DLL. Threshold injection covers breadth, breadth change, Ridge confirmation, score, drawdown, down-jump and trend comparisons. Wheel and source-distribution builds succeeded, and both archives contain `tier2_kernel.cpp`.

Use `tools/research/benchmark_p13_01.py --mode mapped` against the frozen P13 source and this revision for path-size/scaling comparisons. `validate_p14_01.py` performs same-array six-model trace differentials; `benchmark_p14_01_study.py --source <tree> --package <package> --output <new-directory>` runs the default complete study, with `--compare <baseline-directory>` checking every financial field. `profile_p14_01.py` records worker cProfile and diagnostic line stages; select `--account-backend python --indicator-backend reference` for the financial reference. `benchmark_p14_01_cuda.py` is an explicitly nonfinancial feasibility experiment.

Install the existing `monte-carlo-native` extra to enable the Zig account implementation. Without its optional compiler, the declared CPU backend resolves to Python accounts; array indicators remain available. Compilation failures propagate rather than silently falling back. The Python account and original Pandas indicator paths remain directly selectable for differential validation.

Portable timing, study configuration, frozen differential and CUDA measurements are included in `measurements.json`. Regression commands set `PYTHONPATH` to the checkout's `src` so clean-process tests exercise that source rather than an unrelated installed package. An initial invocation without this setting failed the clean-process import test (`ModuleNotFoundError`); the corrected invocation supplies the source path explicitly.

Raw measurements were retained under `D:/Code/FactorLab-local/scratch/p14-01/` in `mapped-{p13,native}-{1024,4096,10000}`, `full-{p13,native}`, `six-model-differential`, `final-{reference,native}-profile`, and `cuda-existing-runtime`. Each driver records configuration and Python/runtime details; full study files retain every financial result.
