# P19-03 — Stationary Bootstrap

## Algorithm and integration

`MonteCarloConfig(model="stationary_bootstrap", mean_block_length=L)` adds CPU stationary resampling to the existing `MonteCarloRunner`, input/result types, point-in-time preparation, path reductions, exact VaR/CVaR and optional disk-backed output. `L` is a finite real number at least one, independent of the integer MBB `block_size`; it may exceed the history length. The history must be nonempty, finite, aligned simple returns >= -1. The existing timestamp order, observation <= availability <= as_of checks apply unchanged. A single-observation history is valid. Missing or infinite returns are rejected rather than dropped, concatenated or imputed.

For each path, the initial index is uniform over all historical slots. At every subsequent step restart with probability `p=1/L` at another uniformly drawn slot; otherwise advance one slot modulo the history length. Independent Bernoulli restarts are exactly the memoryless representation of positive-integer Geometric(p) block lengths, with expectation L. The final block is censored by the requested horizon, not replaced with IID draws. Every column uses the same time index; joint historical rows, not independently sampled asset blocks, are retained.

The implementation scans restart positions with NumPy `maximum.accumulate` and gathers circular indices, vectorized over time with one loop over paths. Temporary arrays are bounded by the existing simulation batch plan. Optional full histories retain host arrays as before; the existing disk-backed route retains exact summary statistics without full histories. CPU-only capability is declared through existing compute resolution: `auto` chooses CPU, explicit GPU requires the existing `allow_fallback` policy. There is no new GPU/native dependency or separate Monte Carlo engine.

Risk definitions remain initial-wealth-inclusive positive maximum drawdown, `loss = 1 - terminal_NAV / initial_NAV`, linear VaR and fractional-boundary worst-tail CVaR. Frozen strategy NAV resampling is not a replay of a dynamic strategy on regenerated market paths. Existing grid/Tier-2 execution and public registered-task scheduling are not extended by this study.

### Randomness

New streams are `Generator(PCG64(SeedSequence(seed, spawn_key=(absolute_path_id,))))`, versioned as `stationary-v1`. Each path draws horizon-length restart uniforms and start-index candidates. `run(..., first_path=k)` assigns absolute identities for sharded execution; batch boundaries and worker order do not alter a path. Stationary portfolio aggregation uses a fixed per-row NumPy sum, avoiding batch-dependent BLAS reduction choices. Reproduction requires the same NumPy version and inputs. Simulation and inference seeds remain separate; inference uses the existing robustness identity-derived child seed.

GBM/MBB retain their `RandomState` generators and draw order. Their existing batch-plan-dependent reproducibility contract is unchanged. Twelve differential cases against main `d4d13f6e` (two models, three batch plans, two seeds) match exactly for portfolio/asset histories, terminal wealth, drawdowns, financial summaries, sample identity and RNG metadata. `statistical-validation.json` contains the comparisons.

### Confidence intervals

`metrics.robustness.bootstrap_uncertainty` accepts a scalar statistic of a one- or multi-column historical sample. It reuses robustness numeric validation, child seeds, linear percentile bounds and the existing 95% minimum valid-replicate rule. Stationary, non-circular MBB and IID modes use synchronized slot indices. NaN calendar slots are retained; the statistic must explicitly define its missing/degenerate policy and return NaN when undefined. This does not change `RobustnessOptions`, the original `mean_uncertainty` MBB sequence, or its inference protocol.

Historical-statistic percentile intervals and conditional Monte Carlo error intervals answer different questions. The study uses the former for annualized Sharpe and existing `reliability.quantile_interval` for finite-simulation VaR error. The callable interface also supports existing mean, drawdown, VaR and CVaR statistics without creating a second risk module.

## Independent statistical validation

Primary algorithmic source: Politis and Romano (1994), *The Stationary Bootstrap*, JASA 89(428), 1303–1313, [DOI](https://doi.org/10.1080/01621459.1994.10476870). The original abstract specifies weakly dependent stationary observations and geometric-length random blocks; bibliographic details are also recorded in the [author's publication list](https://mathweb.ucsd.edu/~politis/DPpublication.html). No asymptotic theorem is used to assert finite-sample 95% coverage.

The [requested reference](https://github.com/DaruFinance/quant-research-framework/blob/main/backtester/bootstrap.py) was inspected but not copied. Its finite block budget followed by an IID remainder changes the target law when exhausted; its comment that a mean block >= history length collapses to IID is incorrect. Neither behavior is adopted.

`tools/research/validate_stationary_bootstrap.py` supplies an independent scalar reference that explicitly draws `rng.geometric(p)` and concatenates circular blocks until the horizon is filled. In addition to distributional tests, the conditional variance of a resampled mean is computed independently from circular empirical autocovariances:

`Var(mean*) = [m*gamma(0) + 2*sum_{k=1}^{m-1}(m-k)*(1-p)^k*gamma_circular(k)] / m^2`.

A restart may randomly choose the next consecutive row. Consequently observed index-run breaks have probability `q=p*(1-1/N)`, not p. The geometric experiment corrects for this rather than treating every observed continuation as evidence of no restart.

At L=8, 500,000 independent explicit geometric draws average **7.991508**. With N=101 and 800,000 sampled slots, the observable contiguous-run mean is **8.015889**, versus **8.08** expected, and the maximum marginal frequency error is **0.00023526**. Circular wraparound, L=1 IID behavior and very large L are separately tested.

AR(1), phi=0.8, stationary variance one, resampled length 512:

| Mean block L | Production mean variance | Independent geometric reference | Exact conditional variance | Measured lag-1 autocovariance ratio | Expected |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.00193920 | 0.00185154 | 0.00192724 | 0.000264 | 0 |
| 5 | 0.00852511 | 0.00895202 | 0.00871414 | 0.630644 | 0.634658 |
| 20 | 0.01461138 | 0.01420085 | 0.01448713 | 0.749115 | 0.753657 |
| 60 | 0.01774323 | 0.01662703 | 0.01734673 | 0.776923 | 0.780101 |

Lag-3/8 results are retained in the JSON. An independent repeated-history experiment (100 AR(1) histories, 399 resamples per interval) gives nominal-95% mean-CI coverage **49%, 78%, 88%, 86%** at L=1,5,20,60. The standard error at nominal coverage is 2.18 percentage points. These are finite-sample results, not a calibration guarantee: IID severely understates dependence here, and increasing L from 20 to 60 does not improve measured coverage.

## Real-history experiment

The source is the existing `Qlib_v182_v179` frozen package under `T:/FactorLab_Audit_Temp/p10-04/packages/v179_v182/`. Inputs are V179/V182 `accounts/*/target/normal/daily.parquet` (`net_daily`, including the initial return from USD 300,000), and QQQ/AAPL/JPM adjusted close histories from `fixtures/target`. All three comparisons share **2023-01-03–2026-11-23** with no missing-calendar compression. The market portfolio is equally weighted and rebalanced each step. Frozen strategy returns already include original execution economics; the bootstrap adds no new execution/cost model.

Point-in-time semantics are retrospective and conservative: observations retain historical session labels, but every row's `available_at` is the study snapshot ingestion UTC time, also used as `as_of`. Source acquisition is not backdated to historical close. The frozen target is `HISTORICAL_REUSE_PSEUDO_OOS`, not fresh OOS. Input hashes and the source file list are retained with measurements.

A 256-path pilot used three seeds and L=20. Maximum generation time was 0.350 s. For V179 stationary seed 17, VaR95 was -0.5034 with conditional simulation interval [-0.6785,-0.3299], motivating a fourfold increase rather than an unbounded campaign. The pilot's reused Windows peak-memory collector returned null; the main campaign uses native process peak working set through psutil instead.

The completed campaign comprises **63 cases**, each with **1,024 paths of 977 steps**: IID plus MBB/stationary L=5,20,60, three seeds (17,43,101), three datasets, one numerical thread, batch 64 and 1 GiB host-memory planning budget. Each case runs in a new process and uses the existing `probe_resources(include_gpu=False)` interface. Measurements are in `comparison/measurements.json`; pilot results are in `pilot/measurements.json`. The experiment ran locally on Windows x64, Python 3.13.9, NumPy 2.3.5, Pandas 2.3.3 and SciPy 1.16.3. No production VM was used. The workload fits local CPU resources; no Colab allocation or new public task registration was needed. Existing Colab-interface regression tests passed.

### Risk sensitivity at L=20

Values below average the three independent seed estimates. Return and loss figures are fractions of initial wealth, not annualized percentages. Negative VaR/CVaR means even the corresponding lower-return tail is profitable over this historical 977-session horizon; it is not floored at zero.

| Dataset | Method | Mean net return | VaR95 | CVaR95 | Mean max drawdown | Across-seed SD of VaR95 |
|---|---|---:|---:|---:|---:|---:|
| V179 | IID | 2.0336 | -0.7311 | -0.5306 | 0.1502 | 0.0168 |
| V179 | MBB | 2.1787 | -0.5851 | -0.3754 | 0.1636 | 0.0435 |
| V179 | Stationary | 2.0543 | -0.5141 | -0.3230 | 0.1667 | 0.0534 |
| V182 | IID | 1.9239 | -0.6836 | -0.4963 | 0.1488 | 0.0236 |
| V182 | MBB | 2.0485 | -0.5500 | -0.3392 | 0.1631 | 0.0581 |
| V182 | Stationary | 1.9388 | -0.4904 | -0.3079 | 0.1660 | 0.0556 |
| Equal-weight market | IID | 1.9192 | -0.5211 | -0.3351 | 0.1847 | 0.0248 |
| Equal-weight market | MBB | 1.9144 | -0.6613 | -0.4722 | 0.1864 | 0.0264 |
| Equal-weight market | Stationary | 1.8405 | -0.6737 | -0.4872 | 0.1966 | 0.0445 |

Cross-seed SD is descriptive simulation dispersion, not a confidence interval or a paired-method significance test. Identical seed labels do not imply identical random paths across different algorithms.

Seed 17 illustrates the distribution and interval differences; all seeds and lengths remain in the JSON. Sharpe uses sqrt(252)*daily mean/sample SD and zero risk-free rate. Its intervals resample the full historical length through the robustness interface, separately from risk-path generation.

| Dataset | Method | Sharpe 95% percentile CI | Net-return q05 / q50 / q95 | Max-drawdown q50 / q95 |
|---|---|---|---|---|
| V179 | IID | [0.765, 2.687] | 0.721 / 1.836 / 3.773 | 0.143 / 0.237 |
| V179 | MBB | [0.584, 2.876] | 0.635 / 1.914 / 4.320 | 0.154 / 0.269 |
| V179 | Stationary | [0.619, 2.776] | 0.561 / 1.847 / 4.341 | 0.156 / 0.259 |
| V182 | IID | [0.719, 2.674] | 0.677 / 1.746 / 3.508 | 0.141 / 0.236 |
| V182 | MBB | [0.570, 2.876] | 0.616 / 1.802 / 4.045 | 0.153 / 0.267 |
| V182 | Stationary | [0.622, 2.764] | 0.536 / 1.749 / 3.997 | 0.156 / 0.255 |
| Equal-weight market | IID | [0.502, 2.487] | 0.545 / 1.739 / 3.896 | 0.177 / 0.293 |
| Equal-weight market | MBB | [0.616, 2.598] | 0.683 / 1.797 / 3.484 | 0.176 / 0.271 |
| Equal-weight market | Stationary | [0.609, 2.546] | 0.685 / 1.738 / 3.461 | 0.185 / 0.299 |

Stationary VaR95 changes with L=5 / 20 / 60: V179 **-0.6930 / -0.5141 / -0.4832**; V182 **-0.6520 / -0.4904 / -0.4578**; equal-weight market **-0.5611 / -0.6737 / -0.8477**. The direction is dataset-dependent, not uniformly more conservative. Corresponding CVaR95 values are V179 **-0.4811 / -0.3230 / -0.2927**, V182 **-0.4482 / -0.3079 / -0.2903**, market **-0.3459 / -0.4872 / -0.6684**.

For seed 17, original lag-1 normalized autocovariance is -0.02052 for V179; IID/MBB20/stationary20 give -0.00095/-0.02121/-0.01805. The equal-weight market original is -0.02357; the three estimates are 0.00021/-0.01454/-0.02460. These estimators demean each sampled path before pooling covariance and normalize by the pooled full-path variance; lag-5 and lag-20 values are also recorded. Pooled three-asset correlation matrices at seed 17 differ from their original by at most 0.00175 (IID), 0.01418 (MBB20), and 0.00530 (stationary20). This checks synchronized joint sampling, not exact correlation equality for each path.

### Measured CPU cost and memory

Generation plus existing result statistics took **19.450 s summed over 63 cases**, with no case above **0.438 s**. This excludes per-case process startup and separately timed Sharpe inference; both simulation and inference/total timings are retained per case. Fresh-process peak working set, including imports, input loading, saved portfolio/asset histories and inference, ranged from **180.76 to 236.00 MiB**. The host-memory budget is a preflight workspace estimate, not an OS-enforced RSS cap.

| Dataset | IID mean seconds | MBB20 mean seconds | Stationary20 mean seconds |
|---|---:|---:|---:|
| V179 | 0.345 | 0.270 | 0.323 |
| V182 | 0.288 | 0.239 | 0.285 |
| Equal-weight market | 0.401 | 0.288 | 0.418 |

These are one pass of three seed repetitions per configuration, not isolated microbenchmark speedup claims. Saved histories are enabled for all methods to measure Sharpe/dependence consistently. The array CPU implementation is sufficient at this scale; these measurements do not justify a new CUDA or native kernel. Remaining finite-simulation tail error is recorded through per-case VaR rank intervals; the campaign stops after establishing sensitivity rather than pursuing unsupported high-precision tails.

## Regression evidence

The final combined affected suite passed **291 tests in 73.61 s**, without skips: stationary-bootstrap, Monte Carlo, tail reliability, compute, model robustness, Grid Monte Carlo, P10-04 external validation, Tier-2 parallel and Colab-job tests. JUnit evidence is `regression-tests.xml`. Initial collection attempts lacked PyYAML and scikit-learn; installing those existing regression dependencies resolved the collection errors. Serial/process-sharded and batch-size tests check exact financial equality, not only equal sampled indices. Tests also cover JSON serialization of accepted NumPy-scalar configuration values, one-observation histories, NaN rejection in simulation versus explicit calendar-slot handling in inference, constant/total-loss/extreme returns, PIT rejection and GPU fallback policy. A final 100-path, nine-case real-input smoke run passed after switching per-case subprocess transport to temporary files; the complete numerical campaign remains the 1,024-path evidence above.

```sh
python -m pytest -q tests/research/test_stationary_bootstrap.py \
  tests/research/test_monte_carlo.py tests/research/test_mc_tail_reliability.py \
  tests/research/test_compute.py tests/research/test_model_robustness.py \
  tests/research/test_grid_monte_carlo.py tests/research/test_p10_04_external_validation.py \
  tests/research/test_tier2_parallel.py tests/research/test_colab_job.py
```

## Reproduction

Use a Python 3.13 research environment with the checkout installed, NumPy/Pandas/SciPy/PyArrow, psutil/threadpoolctl and the regression dependencies declared by the existing project extras. Output directories below must be new. `PACKAGE` is the `Qlib_v182_v179` root described above; raw market/account files are not redistributed in this report.

```sh
python -I tools/research/validate_stationary_bootstrap.py \
  --baseline d4d13f6e --output NEW/statistical-validation.json
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python -I -m factorlab.experiments.stationary_bootstrap_study \
  --package PACKAGE --output NEW/comparison --paths 1024 \
  --seeds 17 43 101 --lengths 5 20 60 --batch-size 64 \
  --threads 1 --memory-mb 1024 --as-of 2026-12-03T20:27:50.495991
```

Reusing the recorded snapshot cutoff reproduces the study's PIT receipt; a fresh ingestion should use the default current UTC cutoff. This is not a claim that frozen data was available on its historical session dates. On Colab, use the same installed library and explicit input files under the existing resource/environment controls; public dispatch registration remains outside this change.

## Interpretation and remaining limitations

Stationary resampling assumes a stable, weakly dependent data-generating process over the supplied historical window. Structural breaks, changing volatility/exposure and repeated historical selection are not repaired by random block lengths. L controls dependence attenuation; it is not automatically optimized or evidence that stationary resampling is more accurate than MBB. Historical one-step returns cannot exceed observed support, although repeated extreme observations can create cumulative paths not previously seen. Percentile intervals can under-cover in finite samples, especially for dependent or nonsmooth tail statistics. Cross-asset empirical correlations are preserved in expectation through synchronized rows, not exactly in every finite resample.
