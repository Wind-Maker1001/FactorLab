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

Base: `3b4472a5e4e9c3985dcadaa0f035521d44c4b7ac`. Windows 11 build 26340,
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

The first account pair has exact financial summary equality, including terminal
cash/collateral, residual positions, fees, funding, counts, risk, attribution,
exposure and capacity. Repeated measurements and allocation results are pending.

| First account pair | Full | Summary |
|---|---:|---:|
| End-to-end seconds | 28.129 | 13.640 |
| Computation seconds | 27.386 | 13.463 |
| Peak private bytes | 159,977,472 | 125,128,704 |
| Serialized result bytes | 32,802,061 | 19,296 |
| Financial report bytes | 28,573 | 28,573 |

Historical compact output preserves the original reduction order using packed
float64 samples for fees, turnover, exposure and symbol PnL. Accounting
reconciliation also uses the original column-aligned row sums and cumulative sum,
not a numerically different online approximation. The complete twenty-year
V69/V179/V182 comparison now matches full output exactly, including attribution,
accounting residuals and both benchmark metric dictionaries. Interleaved final
performance samples are collected separately from correctness and allocation runs.

## Financial verification

Initial account output-mode, legacy execution and economic-validation tests:
33 passed. Cross-mode tests observe submitted intents and broker events without
requiring production trace retention, and compare terminal state, execution
identity, funding/default behavior, counts and financial summaries exactly.

## Remaining bottlenecks

Research retention does not prune broker order/confirmation/funding state or change
`read_account()` traversal. Native signal construction and financial computation
remain necessary. Full traces still incur their existing reporting cost. Gains
are workload-specific rather than a general numeric-kernel speedup claim.
