# Historical replay and signal performance

## Reproduction and inputs

Baseline: `433cd82`, including P12-03. Intel Core i7-14700KF, 28 logical processors, 64 GiB RAM, Windows 11 build 26340; Python 3.13.9, NumPy 2.3.4, Pandas 2.3.3. BLAS/OpenMP/NumExpr threads are fixed to one. No GPU is used.

Input: retained `Qlib_v182_v179` parquet fixtures, 2006-11-20 through 2026-11-20, including the explicit S&P 500 Total Return benchmark. Each run constructs and executes all three native V69/V179/V182 providers, including offline causal Ridge preparation, weekly account-dependent signals, independent execution, daily accounting, attribution and risk metrics. It is a complete historical comparison workload, not a target-function microbenchmark.

Run from the repository root:

```sh
python tools/research/benchmark_p13_02.py --workload history --data <Qlib_v182_v179> --output <new-directory> --repeats 1
```

Add `--baseline-ref 433cd82` for the frozen replay and native strategy implementations. Add `--compare <baseline-output>` for exact complete-result comparison outside the computation timer. Profiling is a separate invocation with `--profile`. Execute three pairs, reversing baseline/optimized order in the middle pair. Fresh processes are used for each sample. `measurements.json` retains every sample, environment and input location. Large pickled financial references remain in `D:/Code/FactorLab-local/scratch/p13-02`.

## Measured hotspots and changes

Initial complete V69 profiling took 8.783 seconds, including 8.418 seconds in replay and 3.025 seconds in state-dependent targets. It recorded 18,531,349 calls. Daily Series valuation, repeated quote masks and indexed quantity-history writes were frequent costs.

After initial array changes, the complete three-strategy profile recorded 107,583,557 calls in 77.925 seconds. V179/V182 targets took 59.784 cumulative seconds over 2,088 decisions. Their common V125 prefix ran 4,176 times and consumed 49.678 cumulative seconds: growth and defensive sleeves each recomputed the same current-state prefix. Provider construction consumed 10.830 cumulative seconds, including offline Ridge preparation. These overlapping instrumented call-tree times are not additive or timing samples.

The implementation:

- Selects price/volume arrays once, computes weekly admission masks and daily marked notionals numerically, and materializes quantity history after execution.
- Uses small NumPy masks within the existing V69 entry/stay/exit chain, preserving float arithmetic order and symbol alignment.
- Extracts the existing V150 entry, V161 risk and V165 reserve adjustments so V179/V182 can derive both sleeves from one current-state V125 allocation. Sensitivity overrides use the same sleeve calculation. Intermediate decomposition remains available for auditing.
- Computes active-score filtering only in rules that consume it.

No state-dependent decision is precomputed across account states. No process orchestration, shared-input transport, production execution protocol, broker precision or ledger is changed. Existing P12 quantile/Ridge kernels are not reimplemented. The measured opportunity is repeated Pandas work, so no new native kernel or dependency is necessary.

## Paired end-to-end measurements

Three interleaved pairs were measured after coordinating with the other research benchmark. The host still averaged 46.2–47.2% total CPU utilization; these are shared-host observations. Each sample performs the same full three-strategy research workload and compares every returned financial field exactly.

| Measurement | Before median (range), seconds | After median (range), seconds | Reduction |
|---|---:|---:|---:|
| Complete three-strategy computation | 56.627 (56.180–57.857) | 28.191 (28.067–29.740) | 50.2% |
| Process CPU during computation | 53.344 (52.578–54.094) | 26.125 (26.031–26.750) | 51.0% |
| Task including preparation, comparison and result handling | 57.163 (56.698–58.402) | 28.426 (28.284–30.054) | 50.3% |

Task timing starts after interpreter imports and ends before the final measurement JSON write. Financial comparison is excluded from computation timing but included in task timing. Input loading is included in task timing. Peak process working set remains approximately 219 MB in both versions; no memory-reduction claim is made. Throughput for this fixed full-trace historical workload increases approximately 2.01×, not a claim about factor-matrix throughput.

Earlier uncoordinated baseline observations ranged from 36.982 to 82.408 seconds and are excluded from the paired performance conclusion. Their complete retained outputs supply the financial reference.

## Financial and boundary validation

All six paired runs match the frozen full results exactly: targets, orders, fills, daily NAV/cash/fees/exposure/returns, attribution, benchmark risk metrics and accounting audit. No floating-point tolerance is needed for this historical comparison.

Related frozen-strategy/planner/replay tests passed: 69 tests with two unrelated Monte Carlo/shared-simulation tests deselected. Following sleeve extraction, all 28 V179/V182 financial, causality and historical regressions passed. Final targeted validation passed 12 tests covering both shared sleeves, blend sensitivity overrides, three price modes and reversed execution-symbol order. Nine additional frozen-oracle cases pass at entry/stay/weak-exit thresholds and the immediately adjacent representable floats.

The valuation regression independently reconstructs cash and inventory from actual delayed/partial fills and compares every daily value/NAV with Pandas accounting arithmetic, including unheld missing prices and float64/Qlib float32/open-high-mid price modes. Existing frozen regressions also cover omitted SNDK, market regimes, monthly model maturity, holidays and restart behavior.

## Output modes and remaining scope

The measured task retains full targets, orders, fills and financial audits. The existing P11 `capture_details=False` suppresses some snapshots/constraints but deliberately still retains fills and audit events. `economic_summary()` consumes the fill count, and order identity includes fill/audit counts; dropping those lists without replacement would alter the interface and potentially execution identity. This change does not silently redefine that contract. Summary trajectory/default equivalence is already tested in `test_cross_sectional_execution.py`; more compact output remains separate work.

The P11 normalized dataset referenced by the frozen contract is absent. Real P11 factor/portfolio and parameter-scan measurements are deferred; the benchmark driver exposes their existing loaders, but they have not been run here. No synthetic workload substitutes for those measurements, and the 2× batch-factor goal is not established. Reacquisition requires a separate data decision.

Remaining historical costs include the rest of the V100–V165 Pandas overlays and independent provider indicator/Ridge construction. Cross-strategy feature reuse must preserve each provider's omission/model semantics and should be measured on an actual shared-input research caller before changing its API. P13-01 owns worker/import/transport optimization. This delivery demonstrates the historical replay improvement; it does not claim all P13-02 factor/output-mode work complete.
