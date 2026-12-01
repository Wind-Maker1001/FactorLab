# Unified market factor computation

## Formula ownership and consumers

The hourly family retains its 42 identifiers and `cross_sectional_v1` implementation identity. Its formulas now live in `factorlab.factors.market`; `cross_sectional_factors.factors` adapts observed panels and available funding to `FactorRegistrySnapshot.compute_market`. Multi-mechanism targets use `factorlab.compute.operators` for market primitives. Alpha discovery uses the same return, beta and residual operators, and calls the registered family for its controls. Allocation and account state are not cached.

| Operation | Mathematical/data contract | Consumers and distinctions |
|---|---|---|
| Multi-period return, momentum | `close[t]/close[t-h]-1`, no fill; endpoint observations required | Hourly cross-sectional and multi-mechanism; legacy daily HFQ factors retain their original implementation and identity |
| Moving mean | Full trailing observed-calendar window, including current observation | Multi-mechanism price means; Tier-2 28/63/126/200-session means use the compiled array adapter |
| Variance, covariance | Sample moments, ddof=1; pairwise missing preparation and original Pandas reduction order | Hourly market beta, strategy covariance inputs and Tier-2 arrays; proposed-allocation covariance projection remains strategy-owned |
| Volatility | Sample standard deviation of simple returns, full window | Hourly risk momentum/volatility and multi-mechanism; no implicit annualization; strategy annualization remains 365×24 |
| Beta | Rolling sample covariance divided by market variance; zero variance missing | Hourly benchmark is the contemporaneously eligible equal-weight market; Tier-2 benchmarks and clipped beta are distinct |
| Residual return | Return minus coefficient times market return | Hourly/Alpha use beta shifted one hour; Tier-2 uses contemporaneous clipped beta and remains a separate definition |
| Skip momentum | `close.shift(24)/close.shift(h)-1` | Frozen hourly family; not equivalent to an ordinary h-hour return |
| Drawdown | Price divided by rolling maximum minus one | Hourly full windows; Tier-2 market drawdown permits 126 observations in a 252-session window |
| Market breadth | Positive one-hour returns divided by observed eligible returns | Separate hourly market state; Alpha uses positive 168-hour returns, Tier-2 uses price above MA28; these are intentionally not merged |
| Volume anomaly | 24-hour mean volume / 2h-hour mean volume; nonzero denominator | Hourly relative-volume factors; Alpha quote-volume ratio uses a shifted reference window and is distinct |
| Volume/amount change | Rolling h-hour total divided by its h-hour lag minus one | Base-asset volume and USDT quote amount are not interchangeable |
| Funding aggregation | Difference of cumulative observed settlements; settlement time strictly before decision | Hourly factor adapter supplies known/cumulative values; multi-mechanism funding filter consumes already-published rates, not future settlement totals |
| Rank/standardization | Decision-local eligible cross-section; frozen tie/winsor rules | Existing `factors.preprocess` remains authoritative; funding extremes retain 0.1/0.9 inclusive boundaries |

Raw hourly prices are USDT, volume is base-asset quantity and quote volume is USDT. Signals are indexed by bar open and become usable only after that bar closes; settlements at the next opening instant are excluded. Missing hours are not compressed or imputed. Rolling residual dependencies include both beta estimation and residual aggregation warmup. Price-deviation factors retain full-history recomputation because their rolling price-variance floating state is not captured by a finite overlap.

## Execution boundary

The new closed `FactorDefinition.market` factory reconstructs trusted metadata; arbitrary callable registration remains forbidden. Hourly definitions use an explicit complete-universe adapter, not the existing stock-local daily shard plan. Legacy builtin/expression/alias hash serialization is unchanged. Cache kernel names and canonical frozen specifications continue to identify the same existing formulas.

`compute.rolling` contains the original Tier-2 compiled rolling and covariance operations, extracted without changing the arithmetic. `tier2_indicators.prepare`, native account compilation, strict floating-point flags, Ridge and scheduling are unchanged. CPU reference and compiled rolling paths are explicit; no financial GPU backend is introduced.

## Cache persistence

New generation receipts reference logical monthly partitions in coalesced immutable Parquet artifacts, with one row group per month. Verified unchanged prefix descriptors are reused, so append/revision generations do not rewrite complete historical matrices. Reads decode only referenced row groups while verifying each referenced artifact's complete checksum once; legacy single-file receipts and independent-month artifacts remain readable. Full-history numerical kernels still calculate from the beginning, but may reuse verified unchanged output prefixes and publish only the affected suffix. Publication retains the family lock, artifact checksums, sealed receipt and atomic head update. Old versions and referenced objects are retained.

`ResearchPreparation` is an explicit run-lifetime scope for verified source-partition reuse, keyed by resolved source root, artifact path and content digest. Public loaded panels remain caller-owned. `PreparedMarketPanel` snapshots requested aligned fields once and returns caller-owned copies; it is used by Alpha market preparation. Neither facility introduces a global mutable cache.

## Differential evidence

The initial existing cache/registry regression run passed 50 tests. Frozen-revision comparisons in `test_unified_market_compute.py` compare all 42 factor outputs and all 24 candidate weights against `345dde2` with exact equality; the first complete run passed. A partition append test verifies identical prefix descriptors, reduced written bytes and the established incremental tolerance (`rtol=1e-10`, `atol=1e-12`). Existing revision, future perturbation, missing-hour, corruption, concurrent publication and copy-isolation coverage remains applicable.

The real frozen version `be05950d3c545b451d421ef536074dd787ffea4278248d63b875542b335dde62` additionally passed exact comparisons against `345dde2` for all 42 factors on the full 30-requested-asset history, all 24 candidates on BTC/ETH/BNB during 2024, and all seven Alpha/control score outputs plus volatility, beta and breadth. Reproduce with `tools/research/validate_unified_market_compute.py --data ROOT --config docs/validation/p15-02/benchmark_config.json --output NEW_DIRECTORY`.

The native-enabled environment (Python 3.14, Pandas 2.3.3, NumPy 2.3.4) passed 38 focused tests, including native threshold-neighbor, missing/constant/near-constant, capacity and trace tests. `validate_p14_01.py --paths 32` passed all 768 real-calibration paths across six models, two seeds and two execution stress configurations, with exact financial summaries and daily traces. Its driver now explicitly replaces worker backend selections before comparing the reference/native paths and supports isolated invocation.

The combined registry, dataset, partitioned execution, cache/data-version, cross-sectional, multi-mechanism, Alpha and native Tier-2 regression suite passed **238 tests** in the native-enabled environment before the coalesced row-group storage change. After the coalesced row-group storage change and object-column dtype preservation, all **16 focused cache/market tests passed** in 8.64 seconds, including the additional exact hot-read breadth round trip.

## Performance evidence

`cache_measurements.json` records three repetitions with explicit run-scoped source reuse and single-threaded numerical libraries. Times include loading, alignment, input identity and storage; fresh-process hot is a single sample per workload.

| Workload | Uncached | Cold | Hot | Fresh-process hot | Incremental |
|---|---:|---:|---:|---:|---:|
| Full 42-factor family | 5.626 s | 18.073 s | 7.512 s | 13.422 s | 12.043 s |
| 24 shared candidates | 5.099 s | 4.543 s | 3.905 s | 11.327 s | 4.339 s |

The shared-candidate hot path reduces median end-to-end time by 23.4%. Its uncached baseline retains the existing per-candidate execution, so this measures the complete shared preparation/cache path, not an isolated new-operator speedup. The incremental candidate window has unchanged observations: all 245,952 feature rows are reused and zero feature bytes are written. The full factor family does not achieve faster incremental preparation than uncached full calculation; complete output reading, verification and identity costs remain material. These costs are not bypassed or traded for reduced precision. Exact cold/hot/fresh comparisons and the established incremental tolerance passed throughout.

`tier2_measurements.json` records three alternating frozen/current pairs over six real-calibration models, 192 paths per mode per repetition. Median frozen-native/current-native/Python-reference times are 2.269/2.271/10.300 seconds. The current adapter is 1.00089 times the frozen native time and retains 4.54× speedup over Python, with exact financial outputs for every pair.

Reproduce cache measurements with `benchmark_research_feature_cache.py`, the frozen version and parent in `benchmark_config.json`, `--workloads factors shared --repeats 3 --reuse-source`, the recorded eligibility configuration and BTC/ETH/BNB 2024 signal window. Reproduce paired native measurements with `benchmark_unified_tier2.py --package PACKAGE --output NEW_DIRECTORY`. Full timings and I/O counters are retained in the accompanying JSON files.

The integrated six-model reduced study (`benchmark_p14_01_study.py --workers 20 --reduced`) completed in 12.709 seconds, plus 0.180 seconds preparation. It exercises the existing study scheduler with two seeds and 64/128-path scales capped at 256; exact baseline/current performance comparison is provided by the paired single-worker measurements above, not inferred from this standalone study timing.
