# Compact research output and financial statistics

## Scope and consumers

Output retention changes research reporting, not signal generation, matching,
precision, collateral, funding, liquidation, or production journals.

| Data | Calculation consumer | Retention consumer |
|---|---|---|
| Cash, inventory, pending and confirmed orders | Execution, collateral and account-dependent signals | Terminal state in summary; account histories in full |
| Broker event acknowledgement and execution sequence | Account application and order identity | Counts in summary; complete audit in full |
| Opening/reserve account views | Lifecycle policy decisions | Computed in every mode; retained in full or delivered to an observer |
| First default time | Investable/valuation-only return boundary | Preserved independently of snapshots in every mode |
| NAV and eligible return observations | Exact risk, benchmark statistics and drawdown | Minimal numeric samples internally; daily table in standard/full |
| Successful fills and unfilled attempts | Counts, fees, slippage and turnover | Accumulated in summary; fill rows in standard/full |
| Symbol PnL and funding | Attribution and reconciliation | Necessary numeric accumulations in every mode |
| Per-step constraints and account snapshots | Debugging and full audit | Full only, except standard key risk events |
| Per-path grid vectors | Quantiles and paired parameter comparisons | Existing compact arrays, not replaced by a trace framework |

Cross-sectional validation workers consume summary results and return scalar
financial statistics, retention metadata and target/window/case identity. Capture
tasks preserve full output. Checkpoint input binding includes the retention schema;
`save_replay` refuses compact output rather than creating empty audit artifacts.
Independent historical consumers needing daily NAV, fills or targets continue to
use their existing default full results.

## Compatibility

Omitted output selection preserves existing replay behavior, including the legacy
`capture_details=False` contract. Explicit summary, standard and full account modes
share the same execution sequence. Order IDs use independent fill/audit counts,
including skipped-order events. A nonretaining broker callback still acknowledges
events; production broker journals and retained order state are unchanged.

The registered grid scan already produces exact compact metric arrays. Those arrays
remain the statistical input to paired comparisons; they are not described as a
complete order audit. Exact quantiles and CVaR retain numerical samples rather than
using approximate streaming estimators.

## Reproduction

Base: `3b4472a5e4e9c3985dcadaa0f035521d44c4b7ac`. Final timing samples used
implementation commit `9bfe0d3e8c5067f81a577f0d8816edcafbde00d0` plus the
exposure-vectorization and end-to-end measurement-boundary edits included in this
change. The recorded commit field identifies HEAD, not a clean-tree measurement.
Windows 11 build 26340,
Python 3.13.9, NumPy 2.3.4, Pandas 2.3.3. Numerical library threads are fixed to one.

Input: retained `Qlib_v182_v179` equities package, including the explicit S&P 500
Total Return benchmark. Historical replay constructs and executes native
V69/V179/V182 providers over 2006-11-20 through 2026-11-20. Account screening uses
12 independent parameterizations over the final 1,008 historical sessions, with
engineering exchange rules and account constraints. This is not the missing
original normalized P11 factor/funding dataset or P11 financial reproduction.

```sh
python tools/research/benchmark_p14_02.py --workload account --level full --accounts 12 --data <Qlib_v182_v179> --output <new-full-directory>
python tools/research/benchmark_p14_02.py --workload account --level summary --accounts 12 --data <Qlib_v182_v179> --output <new-summary-directory> --compare <full-directory>
python tools/research/benchmark_p14_02.py --workload history --level full --data <Qlib_v182_v179> --output <new-full-history-directory>
```

Each invocation is a fresh process. `--allocations` is a separate instrumented run,
not a timing sample. Measurement records process peak private commit, peak working
set, OS write bytes, serialized result bytes, financial report bytes, CPU and wall
time. Financial comparison is outside computation timing. Private commit is not
reported as working-set RSS. The account batch serializes and releases each result
before the next account; it does not artificially accumulate full traces.

## Measurements

Three interleaved full/summary pairs and one standard sample per workload were
measured after coordinating with the concurrent Tier-2 benchmark. Host CPU still
averaged 49.5–57.6%; these are shared-host measurements. Raw samples are in
[`measurements.json`](measurements.json). Every measured financial summary matches
its workload's full reference exactly, including terminal cash/collateral,
positions, costs, counts, risk, attribution, exposure and accounting residuals.

| Twelve-account scan | Full median (range) | Summary median (range) | Reduction |
|---|---:|---:|---:|
| End-to-end seconds | 21.428 (18.957–22.003) | 10.690 (9.996–10.709) | 50.1% |
| Computation seconds | 20.903 (18.484–21.467) | 10.532 (9.856–10.577) | 49.6% |
| Peak private bytes | 160,600,064 | 125,034,496 | 22.1% |
| OS write bytes | 35,209,381 | 48,129 | 99.86% |
| Serialized result bytes | 35,180,548 | 19,296 | 99.95% |
| Financial report bytes | 28,573 | 28,573 | 0% |

Standard takes 11.031 seconds, peaks at 132,222,976 private bytes, and retains
5,147,273 result bytes. Summary reduces memory below full, but does not reach the
30–50% private-memory reference target on this serial batch; broker state and
input/import footprint remain necessary.

| Twenty-year V69/V179/V182 replay | Full median (range) | Summary median (range) | Reduction |
|---|---:|---:|---:|
| End-to-end seconds | 17.407 (16.917–18.154) | 16.893 (16.249–17.313) | 3.0% |
| Computation seconds | 17.293 (16.801–18.043) | 16.776 (16.140–17.212) | 3.0% |
| Peak private bytes | 235,933,696 | 231,923,712 | 1.7% |
| OS write bytes | 2,420,462 | 18,959 | 99.2% |
| Serialized result bytes | 2,410,991 | 9,488 | 99.6% |
| Financial report bytes | 9,211 | 9,211 | 0% |

Standard takes 17.266 seconds, peaks at 234,823,680 private bytes, and retains
2,159,489 result bytes. Historical runtime differences are within observed spread:
there is no demonstrated material speed or memory improvement for this workload.
Provider/model preparation dominates; compact retention primarily saves output.
Financial report size deliberately does not shrink: all summary statistics remain.

Historical compact output preserves the original reduction order using packed
float64 samples for fees, turnover, exposure and symbol PnL. Accounting
reconciliation also uses the original column-aligned row sums and cumulative sum,
not a numerically different online approximation. The complete twenty-year
V69/V179/V182 comparison now matches full output exactly, including attribution,
accounting residuals and both benchmark metric dictionaries. Interleaved final
performance samples are collected separately from correctness and allocation runs.

## Financial verification

The integrated replay, account, registered scan, manifest, worker, dispatch and
V179/V182 regression suite passes 236 tests with RuntimeWarning treated as an
error. Cross-mode tests observe submitted intents and broker events without
requiring production trace retention, and compare terminal state, execution
identity, funding/default behavior, counts and financial summaries exactly.
Compact historical results are explicitly rejected by full-reference acceptance.

Separate allocation instrumentation on the 12-account workload measured maximum
live traced blocks of 582,529 for full and 200,197 for summary (65.6% fewer), with
traced peak allocation bytes of 62,938,422 and 37,729,353 (40.1% lower). These are
live allocation snapshots and traced peak bytes, not a count of every allocation
performed during the task; instrumented timings are excluded from speed claims.
The account allocation samples precede final explicit-order capture additions.
Historical allocation samples on the final implementation measure maximum live
traced blocks of 277,527 for full and 276,799 for summary (0.26% fewer), and peak
traced bytes of 72,333,459 and 72,308,502 (0.03% lower). Both historical allocation
runs also match the full financial reference exactly. This corroborates the
historical workload's model/provider-dominated memory footprint.

After the integrated suite, focused compact-account and historical regressions
pass 45 tests, including three output levels for collateral-admission refusal
counts.

## Remaining bottlenecks

Research retention does not prune broker order/confirmation/funding state or change
`read_account()` traversal. Native signal construction and financial computation
remain necessary. Full traces still incur their existing reporting cost. Gains
are workload-specific rather than a general numeric-kernel speedup claim.
