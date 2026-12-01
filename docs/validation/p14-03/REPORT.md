# P14-03: real research supply and shared feature reuse

## Input recovery

The executed P11-05 freeze contract was recovered from Git snapshot `433cd82`, but its original normalized inputs and raw request archive were not recovered from the inspected local roots and historical archive inventories. The archive drive alias refers to the same storage, not a second backup. Newly acquired observations have new identities; these measurements are not an original P11/P13 workload reproduction.

The external `P14-03/binance-hourly` store contains immutable monthly Parquet objects and source snapshots. Version `8c8f6eff169ae73b1779c9cc6b6508e2b93e1ceb102275ff617d0820590be5c3` contains 997,839 hourly bars and 127,591 observed funding settlements over 30 requested symbols, with a requested window of 2022-11-01 through 2026-11-01 exclusive. The collection made 918 attempts: 917 HTTP 200 responses and one FTM kline transport failure. FTM's partial history and listing/exit differences remain explicit. Version `be05950d3c545b451d421ef536074dd787ffea4278248d63b875542b335dde62` appends the terminal day through 2026-11-02 exclusive.

The [asset inventory](../../data/DATA_ASSET_INVENTORY.md#p14-03版本化公开小时研究数据) and [workflow](../../RESEARCH_WORKFLOW.md#real-hourly-data-and-shared-market-features) describe ingestion, pinned DataHub access, research-panel loading and shared-feature preparation. Present rules and acquisition receipts do not establish historical knowledge time or independent OOS.

## Measured end-to-end cost

`tools/research/benchmark_research_feature_cache.py` includes source partition loading and verification, alignment, consumed-input identity construction, calculation and cache I/O. Network acquisition is excluded. Numerical libraries use one thread. Timings below are median wall seconds over three repetitions; the new-process hot sample is one separate process. The host was shared with concurrent research recalculation, not an exclusive timing environment.

| Real workload | No cache | Cold | Hot | New-process hot |
|---|---:|---:|---:|---:|
| 2 assets × 768 hours, 42 factors | 0.126 | 1.203 | 0.332 | 0.373 |
| Same small panel, one candidate | 0.054 | 0.255 | 0.108 | 0.257 |
| Same small panel, 24 candidates | 0.417 | 0.827 | 0.372 | 0.480 |
| 30 requested assets, full observed history, 42 factors | 11.126 | 17.513 | 11.626 | 12.112 |
| Full source load, BTC/ETH/BNB 2024 signals, one candidate | 13.966 | 13.679 | 14.820 | 8.522 |
| Same source/signal window, 24 candidates | 15.874 | 15.237 | 14.624 | 16.358 |

The small benchmark retained 11,760,078 cache bytes; the broad benchmark retained 987,619,761 bytes across independent repetition roots. Immutable generations are retained; cleanup is explicit at experiment/cache-root granularity. The broad shared-candidate hot median improved about 7.9%, not 70%; broad factor preparation did not improve. Source loading and verified artifact I/O dominate these workloads. These results do not establish 2× research throughput.

Cold and hot outputs, including a fresh process, were checked exactly against uncached outputs. The original 42-factor and 24-candidate formulas were also compared exactly on the small real panel before introducing the numerical-history policy below. Incremental comparisons use `rtol=1e-10, atol=1e-12`; price-deviation kernels retain full-history recomputation because truncated price-level rolling variance exceeded that tolerance. Other finite rolling dependencies include composed residual/Beta warmup.

The terminal-day append was additionally measured once on the 30-symbol source with the numerical-history policy above. Uncached full preparation took 17.017 seconds, cold 30.569, hot 18.570, new-process hot 19.625 and incremental 29.562. All 42 hot entries hit; incremental processing reused 1,402,560 output rows and computed 84,397 rows versus 1,473,696 for full calculation (94.3% fewer computed rows). Incremental output passed the stated tolerance against full calculation, but rewriting immutable complete feature artifacts and loading inputs outweighed the saved calculation. This run retained 963,106,995 bytes including both full and incremental roots.

Raw machine measurements remain externally under `P14-03/feature-benchmark-v1`, `P14-03/feature-benchmark-v2` and `P14-03/feature-benchmark-v3`; cached feature matrices and benchmark reference objects are not repository assets.

## Causality and reuse

Validation completed with 19 targeted cache/data-version tests and 63 existing DataHub, cross-sectional factor/study and multi-mechanism signal/risk regressions passing.

Tests exercise all 42 factors, 24-candidate primitive sharing, historical price/eligibility/funding revisions, future perturbation, missing hours, asset/semantic isolation, concurrent publication, corrupted artifacts, zero-compute reuse under a new receipt identity and market breadth. Funding/account-dependent allocation decisions are recalculated, not persisted as shared market features. Data tests exercise append/revision, observed gaps versus successful request coverage, no-HTTP covered updates, replay, archived-source relocation, partition integrity and pinned DataHub queries rejecting unsupported historical knowledge.
