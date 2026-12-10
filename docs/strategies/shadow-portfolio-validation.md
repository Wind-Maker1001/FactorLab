# Shadow portfolio validation

## Independent continuous accounting

Four configurations were evaluated: `expanded_equal`, `expanded_dynamic`,
`native_pools_equal`, and `native_pools_dynamic`. Each contains four independently
compounding research accounts initialized at USD 300,000. Actual net broker
inventory and returns do not feed these accounts. Archived targets and returns
were used only as expected results, not as calculation inputs.

| Causal input history | Sessions per configuration | Composite decisions | Maximum shadow NAV error (USD) | Maximum daily return error | Maximum net target error | Maximum budget error |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Complete available prefix | 130 | 28 | 2.33e-10 | 8.88e-16 | 5.27e-16 | 1.67e-15 |
| Latest 252 sessions | 70 | 15 | 2.91e-10 | 1.33e-15 | 3.47e-16 | 1.61e-15 |

The 130-session run retained at most 126 completed return observations and a
maximum JSON checkpoint of 31,386 bytes. The bounded run generated its own
account and strategy checkpoints, including the dynamic-budget activation window.
The public single-sleeve bounded-history evidence is separate from this continuous
accounting comparison.

Archived allocation comparison covered 209 decisions per configuration; maximum
budget discrepancy was 9.99e-16 and net-target discrepancy 3.33e-16. The original
expanded-dynamic reconstructed sequence contained 2,889 orders across 209 decisions;
ticker, direction, ordering and quantity matched the shared conversion exactly.
Eight independent account ledgers, expanded/native pools times four sleeves,
matched 130 sessions of archived executed fills with identical quantities and
maximum NAV discrepancy 1.75e-10 USD. This last comparison tests accounting rather
than order admission.

## Recovery and package execution

Eighteen targeted tests cover accounting, budgets, independent state, four-release
construction, the common V2 bridge and SQLite decision recovery. Recovery tests
close and reopen the durable store after committed decisions and execution failure;
receipts are reused without recalculating shadow activity or duplicating settlement.

All four installed configurations advanced through three sessions using a fresh
isolated worker each time and only the serialized checkpoint between calls. At
that stage checkpoints were 10.7–11.7 KB and the largest encoded event was
3,606,361 bytes. A controlled synthetic-return fixture separately exercised the
first isolated SciPy optimization; it is not historical continuous-return evidence.

The import optimization was compared using the original and optimized installed
expanded-dynamic packages on identical three-session real inputs. Full checkpoints,
net intents and ordered symbol sequences were exactly equal. All four installed
variants also advanced the genuine 2019-04-08 through 2019-04-10 window from
independently calculated checkpoints. Their final complete portfolio states
matched the bounded continuous calculation exactly, including accounts, pending
instructions, strategy states and budgets. Worker processes were reaped after
each event; no live child remained at the host event boundaries.

## Memory diagnosis and Windows measurements

The original one-GiB Windows Job test failed during the first decision. The
single-sleeve diagnostic traced an eager `scipy.stats.rankdata` import in the
research source through `stats._mgc` and `ndimage` to an array-API decorator.
The source entry replaces the ranking function with its delivered fast ranking
implementation, so the eager statistical import was unused. The import recipe
moves `rankdata` loading inside the original ranking function instead of changing
ranking calculations, precision or optimization parameters.

After that change, a host that also loaded pandas and Parquet readers completed
three ordinary portfolio decisions but failed during dynamic-budget activation.
The data readers were then moved outside the measured execution host: prepared
causal V2 events are replayed using the existing installer, loader and fresh worker.

| Measurement | Process-tree peak committed bytes | Outcome |
| --- | ---: | --- |
| Original source, research-reader host, no effective memory cap | 1,870,114,816 | Baseline measurement only |
| Delayed import, research-reader host, 1 GiB hard cap | 1,107,292,160 | MemoryError at budget activation |
| Delayed import, lightweight host, three ordinary real sessions, 1 GiB hard cap | 958,705,664 | Passed |
| Delayed import, lightweight host, real 2019-04-08 budget activation, 1 GiB hard cap | 1,101,041,664 | Worker exited without a decision |

The first baseline used an incorrect Job flag and did not enforce its intended
memory cap. Subsequent hard-cap runs use `JOB_OBJECT_LIMIT_JOB_MEMORY` (`0x200`).
Reported Windows peak committed memory can exceed the configured threshold at a
failed allocation boundary; it is not a physical-RAM or RSS measurement.

The successful lightweight run used two logical CPUs, took 47.90 seconds for its
three-session scenario, and recorded a single-process commit peak of 885,784,576
bytes and host peak working set of 90,652,672 bytes. Its approximately 109.7 MiB
commit headroom applies only to that measured tree, not to production coexistence.

## Ubuntu and production resource acceptance

The Linux measurements below used the public `loader.py`, `worker.py` and
`resource_measurement.py` from P17-01 PR #333 HEAD
`1b7eff1bfa6f034799e322c1809188e7ad43af2a`. The portfolio branch is now based on
its merged main revision `2ff8398`, including the final Windows Python 3.14
native-call audit compatibility fix. Public worker files are inherited unchanged
from main. Shared thread configuration, nested receipts and resident measurements
are reused; there is no portfolio-specific thread limiter or substitute solver.

The first Ubuntu 24.04 x64 expanded-dynamic genuine budget-window replay passed
with `cpu.max=200000 100000`, two-CPU affinity, `memory.max=1073741824` and
`memory.swap.max=0`. Its three decisions took 7.20 seconds wall time and 6.77 seconds
cgroup CPU time; `memory.peak` was 211,001,344 bytes (201.2 MiB). All memory-limit
and OOM event counters were zero, no process remained in the group, and final
charged memory was 38,727,680 bytes, including retained file-cache charges.
Cross-platform final state comparison found 13 floating-point differences, all
at most 5.56e-17, rather than bitwise equality; Windows before/after thread-fix
state comparison was exactly equal.

All four variants passed that same genuine three-session window under these limits:

| Configuration | Cgroup peak bytes | Three-session wall seconds | Cgroup CPU seconds |
| --- | ---: | ---: | ---: |
| expanded_equal | 174,374,912 | 6.32 | 6.12 |
| expanded_dynamic | 211,001,344 | 7.20 | 6.77 |
| native_pools_equal | 170,520,576 | 3.97 | 3.75 |
| native_pools_dynamic | 169,787,392 | 4.09 | 3.95 |

Each group reported zero memory-limit/OOM events, zero swap usage and no remaining
process. These measurements include the execution host and fresh descendant workers.

SQLite restart recovery also passed both crash points under the same Linux limits:
after initial pending instructions and after daily settlement. The tests close and
reopen the durable store, reuse the committed decision and outstanding execution,
and verify that shadow calculations are not duplicated. The two tests took 0.73
seconds; the enclosing group peaked at 88,625,152 bytes, used 0.562 seconds CPU,
reported zero memory-limit/OOM events and swap usage, and had no remaining process.
These are controlled recovery tests, separate from genuine-market replay evidence.

Complete final-state comparisons against all four Windows reference windows found
exact equality for expanded-equal and both native-pool variants. Expanded-dynamic
had only the floating-point differences quantified above; independent account
states and pending research instructions were unchanged.

A diagnostic replay of the real 2019-04-08 budget event measured retained objects
at explicit boundaries, outside isolated-worker acceptance. The two private
feature caches held 4,612,860 bytes of unique underlying array storage after each
sleeve, rather than accumulating four complete feature sets. Before budget import,
USS was 104,546,304 bytes; after `scipy.optimize` import it was 116,662,272, and
after the solve 116,973,568. Private committed memory increased from 125,280,256
to 193,560,576 bytes during the solve without a corresponding resident increase;
explicit garbage collection did not reduce it. The genuine history contained
65 rows and four columns (2,080 bytes), with a 128-byte covariance matrix.
Twenty standalone solves took 0.0282 seconds. These observations do not identify
the native allocation responsible for the commit increase.

The sanitized loader environment was found to discard numerical thread limits
set by the host. A controlled import-and-solve diagnostic reproduced the resulting
native allocation difference on the same genuine 65-by-four return history:

| Boundary | Default-thread private commit (bytes) | Explicit-one-thread private commit (bytes) |
| --- | ---: | ---: |
| NumPy loaded | 795,406,336 | 19,820,544 |
| SciPy optimize loaded | 1,635,631,104 | 84,316,160 |
| Twenty original budget solves completed | 1,703,473,152 | 151,805,952 |

The default-thread process reached 53 threads and only 81,842,176 bytes USS after
solving. Both runs produced exactly the same reported four budget weights. This
isolates numerical-library thread configuration as a major cause of Windows
committed-memory pressure, rather than the small covariance optimization itself.
The loader now fixes all four numerical thread limits to one before worker startup,
without inheriting arbitrary host environment values. The isolated-worker test sets
host limits to 32 and verifies worker limits remain one while credentials and
`PYTHONPATH` remain absent. The genuine three-session budget window then passed the
two-CPU, one-GiB Windows Job cap: tree peak committed memory was 255,889,408 bytes,
single-process peak 191,885,312 bytes and wall time 12.41 seconds. The previously
failing window reached 1,101,041,664 bytes before exiting without a decision.
No optimizer replacement or reduced precision has been introduced.

The instrumented Ubuntu budget decision preserved its complete final state exactly
relative to the uninstrumented Linux replay. Shared worker stages measured request
decode at 62.7 ms, dependency preparation at 172.2 ms, portfolio restoration at
0.604 ms, and four account settlements at 0.939 ms combined. The four sequential
sleeve calculations took 355.6, 301.5, 313.6 and 331.2 ms. Budget update including
first SciPy import took 331.1 ms; netting took 0.058 ms and response serialization
0.491 ms. Worker RSS high-water increased from 112,447,488 bytes before account
work to 125,624,320 after all four sleeves and 151,969,792 after budget update.
These are cumulative process high-water marks, not retained-object or individual
stage allocation sizes. The complete execute-decision stage took 1.763 seconds.

All four three-session cold-start scenarios also passed: cgroup peaks ranged from
170,053,632 to 173,813,760 bytes and total window wall time from 4.00 to 6.59 seconds.
No memory-limit/OOM event or surviving process was recorded.

Twenty repetitions of the genuine three-session budget window in one host completed
60 fresh-worker decisions in 137.26 seconds, with 133.96 seconds cgroup CPU and a
315,629,568-byte cgroup peak. The slowest decision call was 2.954 seconds. All memory
limit/OOM counters and swap usage remained zero, every post-reap boundary had no
child, and the final state exactly matched the single-window Linux result. Host
USS rose from 81,408,000 bytes after the first window to 93,310,976 after the twentieth;
the validator retains all 60 detailed receipts, so this is not a bounded-report
production host growth measurement. Final cgroup charges were 117,063,680 bytes
with no remaining process, including cached file charges.

The other three variants also completed twenty restored three-session windows each,
using the same public worker revision and hard limits:

| Configuration | Decisions | Cgroup peak bytes | Total wall seconds | Slowest decision seconds |
| --- | ---: | ---: | ---: | ---: |
| expanded_equal | 60 | 267,497,472 | 124.19 | 2.508 |
| expanded_dynamic | 60 | 315,629,568 | 137.26 | 2.954 |
| native_pools_equal | 60 | 198,987,776 | 75.52 | 1.237 |
| native_pools_dynamic | 60 | 252,444,672 | 79.04 | 1.534 |

Across all 240 decisions, each invocation used a fresh worker and only the serialized
checkpoint from the preceding event. Each repetition restored the original genuine
window checkpoint, rather than manufacturing later historical events. All four final
states exactly matched their corresponding single-window Linux states. Every
post-reap boundary had no child; every cgroup ended empty with zero memory-limit/OOM
counters and zero swap usage. Detailed receipts remain retained by the measurement
host, so the repeated-run peaks include diagnostic report retention.

Linux resident snapshots now read a fixed, read-only `/proc/self/smaps_rollup`
handle opened before the worker filesystem guard. Strategy access to that path
remains denied; all 16 receipt tests passed on Ubuntu, including that denial.
USS is `Private_Clean + Private_Dirty`, excluding private hugetlb pages. The genuine
budget decision measured these current resident values:

| Boundary | RSS bytes | PSS bytes | USS bytes |
| --- | ---: | ---: | ---: |
| Framework imported, before request decode | 20,574,208 | 13,679,616 | 11,051,008 |
| Request decoded | 60,977,152 | 54,049,792 | 51,388,416 |
| Numerical dependencies prepared | 106,369,024 | 98,017,280 | 94,035,968 |
| Before account restoration | 112,689,152 | 104,307,712 | 100,294,656 |
| Four accounts settled | 112,861,184 | 104,479,744 | 100,466,688 |
| Four sleeves calculated | 125,960,192 | 117,578,752 | 113,565,696 |
| Budget updated, including first SciPy import | 152,383,488 | 143,906,816 | 139,862,016 |

Restoration had no observed resident increase; settlement increased USS by 172,032
bytes. These boundary differences are not per-object allocation attribution. The
shared input/dependency baseline dominates the four-account bookkeeping footprint.

The recorded [shared-VM baseline](https://github.com/Wind-Maker1001/FactorLab/blob/0e10f13a98041b7838d89bd208f95cd20cf72fca/docs/validation/p16-03/REPORT.md#pre-acquisition-resource-baseline)
from 2026-12-01 measured 930,168,832 bytes physical RAM, 494,538,752 bytes
available and 329,895,936 bytes swap in use. Alpaca, Binance execution and the
TradFi observer reported current memory of 71,241,728, 93,454,336 and 27,680,768
bytes respectively. Their lifetime peaks were not simultaneous. This historical
available-memory observation is context for a smaller execution budget, not a
reservation or a current production baseline.

The later [production investigation](https://github.com/Wind-Maker1001/FactorLab/blob/0e10f13a98041b7838d89bd208f95cd20cf72fca/docs/validation/p16-04/REPORT.md#warmup-performance-investigation)
recorded approximately 512 MiB available and 454 MiB swap occupied after removing
a diagnostic that retained all decoded checkpoints. Four subsequent samples showed
1–2% I/O wait and 94–96% idle CPU. The earlier 170 MiB available / approximately
1 GiB swap observation was confounded by that diagnostic. These 2026-12-02 samples
have no synchronized Alpaca/management peak or verified cgroup limits; they do not
establish a reservable portfolio allowance. Binance's separately recorded Owner
lifetime peak was 384 MiB, with 105.9 MiB swap peak, rather than a concurrent stack
measurement. A production memory allowance remains to be established from a shared
measurement window that retains existing service and worker headroom.

Production coexistence with Binance, Alpaca and management components is the
P17-05 acceptance responsibility. Provide measured portfolio consumption and
available budget to that test; passing an isolated worker limit is not a claim
that the complete production stack fits one GiB or its one-minute scheduling budget.

## P17-04: continuous financial reproduction

### Frozen accounts and interpretation

The full-universe equal and dynamic portfolios each ran three independent windows,
with USD 300,000 initial cash, zero positions and no capital carried between windows.
Frozen sleeves were trend v11900, swing k11709, quiet z7780 and mixed d12086.
Only normal costs were used. Signals consumed the complete available causal history
from 2014-01-02; the prior session's close informed execution at the next open.
The actual portfolio's evolving holdings and NAV informed its orders. Four shadow
accounts compounded independently; delivered ledgers were comparison evidence only.

| Window | Sessions | Portfolio | Terminal NAV (USD) | Return (%) | CAGR (%) | Max drawdown (%) | Sharpe |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 2017-01-03–2018-12-31 | 502 | Equal | 377,984.91 | 25.9950 | 12.2992 | −14.4923 | 0.7863 |
| 2017-01-03–2018-12-31 | 502 | Dynamic | 386,570.05 | 28.8567 | 13.5724 | −13.3623 | 0.9225 |
| 2019-01-02–2022-12-30 | 1,008 | Equal | 551,117.44 | 83.7058 | 16.4208 | −20.0988 | 0.9716 |
| 2019-01-02–2022-12-30 | 1,008 | Dynamic | 501,900.84 | 67.3003 | 13.7298 | −16.9474 | 0.9665 |
| 2023-01-03–2025-12-31 | 752 | Equal | 558,352.71 | 86.1176 | 23.1424 | −19.3422 | 1.1896 |
| 2023-01-03–2025-12-31 | 752 | Dynamic | 534,719.39 | 78.2398 | 21.3705 | −16.9562 | 1.2254 |

The [compact evidence receipt](https://github.com/Wind-Maker1001/FactorLab/blob/0e10f13a98041b7838d89bd208f95cd20cf72fca/docs/validation/p17-04/evidence.json) retains exact
summary values, tolerances, maxima, environment and performance provenance.
Financial reproduction is accepted for **A, adjusted-share research accounting**.
Agreement of financial calculations is not evidence of investment effectiveness.
Dynamic budgeting reduced volatility, maximum drawdown and total normal costs in
all three windows, but improved absolute return only in the early window.
Development return fell 16.4055 percentage points while Sharpe was almost unchanged;
recent return fell 7.8778 points while Sharpe improved. Early return rose 2.8617
points. These results do not support general dominance over equal allocation.
The windows are existing research periods, not independent out-of-sample evidence;
neither parameters nor windows were reselected from these results.

Annualization uses 252 sessions, zero risk-free rate, sample standard deviation and
covariance, full-sample downside RMS for Sortino, and arithmetic daily regression
intercept times 252 for alpha. Drawdown above includes initial capital. The original
reported convention and the existing metric function's convention are also retained
separately in the detailed results. Benchmark returns use the original S&P 500
total-return series.

### Differences and attribution

All six accounts matched the delivered records under the following **absolute**
tolerances; there was no relative-tolerance allowance. Row counts, dates, ticker,
effect and sequence matched exactly for the compared tables. Only shared columns
were compared: the original allocation table's extra per-sleeve gross diagnostics
and excluded BA column were not silently treated as observed output.

| Comparison | Absolute tolerance | Largest observed absolute error |
| --- | ---: | ---: |
| Daily NAV, USD | 1e-5 | 1.5133991837501526e-9 |
| Daily cash, USD | 1e-5 | 2.6193447411060333e-9 |
| Daily fee/slippage/financing/borrow, USD | 1e-5 | 2.7853275241795927e-12 |
| Daily return and gross/net/effective exposure | 1e-9 | 7.549516567451064e-15 |
| Target weights | 1e-9 | 9.159339953157541e-16 |
| Fill quantities and daily holdings, adjusted shares | 1e-5 | 1.318767317570746e-11 |
| Fill open/execution prices, USD per adjusted share | 1e-5 | 0 |
| Fill turnover/fee/slippage, USD | 1e-5 | 4.383764462545514e-10 |
| Budget weights | 1e-9 | 2.1649348980190553e-15 |
| Shared allocation exposure diagnostics | 1e-9 | 7.549516567451064e-15 |
| Daily security PnL less financing/borrow versus NAV change, USD | 1e-5 | 3.80168785341084e-10 |

No compared layer has a first divergence above its tolerance. Targets/allocation
contain 105, 209 and 157 decisions per portfolio; fills contain 1,993/1,946,
3,108/2,968 and 2,887/2,752 equal/dynamic legs across the three windows.

Security PnL is end market value minus beginning market value, minus signed fill
consideration and fees. Fill prices already include slippage; it is not subtracted
again. Financing and borrow remain separate deductions. Annual security PnL plus
those separate deductions reconciles to terminal minus initial NAV. This differs
from a security-concentration convention that allocates financing and borrow to
individual securities. The theoretical budget-weighted shadow returns retain an
explicit actual-minus-theoretical interaction residual; they are not exact realized
sleeve attribution. Final shadow sessions were settled without an invented next-day
signal. Research order instructions are not a public durable rejection/pending-order
ledger; instruction counts minus split fill legs do not measure rejected orders.

### B remains DATA_LIMITED

**B, dividend-cash-flow / real-share public execution, is DATA_LIMITED.** Existing
Yahoo assets include reconstructed as-traded prices and adjustment factors, but
1,078 dividend events across the three windows lack payment dates. The retained
`execution-assets/gaps.csv` identifies symbols, fields and event-date ranges in
97 grouped gap records. Distribution, spin-off and instrument-identity continuity
also need suitable evidence. A does not substitute for B. No payment dates or
corporate actions were fabricated and no adjusted-price proxy B accounts were run.
B's missing data does not block the independent A delivery.

[P17-05](https://github.com/Wind-Maker1001/FactorLab/blob/9b209bb2fc5deeacca1574f5f46486314efc1463/docs/validation/p17-05/REPORT.md) retains full B as DATA_LIMITED and
separates source-backed retrospective split-unit checks from dividend lifecycle
admission. Current Alpaca deployment identities are V69/V179/V182 and the lifecycle
package, not the P17 four-sleeve portfolio. Controlled public composition/risk and
recovery checks do not imply P17 production execution or whole-VM coexistence.

TODO: Obtain complete qualified cash-payment, nominal-price and corporate-action
evidence before accepting B. Qualify US entitlement chronology without rewriting
issuer record dates, and establish simultaneous complete-stack resource and
one-minute scheduling evidence before approving additional production capacity.

### Retained artifacts and reproduction

The authorized research archive retains the full ledgers, frozen source, input
market data and scripts outside Git. Its `analysis/` directory contains `REPORT.md`,
`summary.csv`/`summary.json`, per-security daily and total PnL, annual attribution,
shadow metrics/correlations, budget distributions, theoretical contributions with
residuals, three overview PNGs and their chart-data CSVs. `layer-comparison.json`
retains per-account/per-column errors. `final-verification.json` records readability,
summary/chart/attribution checks and environment; `date-regression.json` records the
mixed-date Parquet regression. The complete payload is not duplicated in Git.

At archive root, `six-a/commands.json` records the original six commands;
`early-datefix-commands.json` records the two successful early replacements. Final
early account directories have the `-datefix` suffix; development/recent use the
original directory names. Failed first-attempt directories remain evidence, not
final accounts. Read these commands to reproduce rather than rerunning a whole
study to inspect a result. Each replay command invokes the archived
`scripts/representative.py` with:

```text
python -I <archive>/scripts/representative.py
  --checkout <source-checkout> --source <frozen-signal-source>
  --market <original-market> --delivery <original-delivery>
  --panel-cache <archive>/shared-panel
  --window {early,development,recent}
  --variant {expanded_equal,expanded_dynamic}
  --sessions 0 --output <new-empty-output-directory>
```

This is a wrapped argument list, not a shell line-continuation recipe. The archived
command JSON files contain executable argument arrays and original paths. Output
creation refuses replacement of an existing directory. Existing `scripts/analyze.py`,
`compare_layers.py` and `figures.py` generate the retained tables and figures;
analysis creation also requires a fresh destination. This uses
`PortfolioSignalStrategy.calculate_signal` and `ShadowAccount.session`, not a new
production runtime or a newly registered research consumer.

The only replay repair normalized `date`, `signal_date` and
`allocation_information_date` to pandas datetimes before Parquet serialization.
The early runs had reached final serialization with mixed strings/Timestamps.
Both accounts were rerun independently after that repair; no original financial
state was injected. A targeted regression executed the actual table-writer block
with mixed dates, nullable allocation date, unchanged signed quantities and an
empty table, then read the Parquet back. Thirteen existing shadow-account, budget,
state and recovery tests passed in 5.76 seconds. Finalization read every final
Parquet, checked six summary rows against detailed metrics, reconciled security and
annual attribution, checked chart NAV/drawdown/exposure/budget data and decoded all
three PNGs. Figures were also visually inspected. No six-account or 20-year replay
was repeated for finalization.

### P17-06 performance evidence, not an optimization

Research source HEAD was `bbc0db9ae55714ba3efee2791de0fa02165a302e`.
The workstation was an i7-14700K / 64 GB Windows 11 build 26340 system, Python
3.13.9 x64; final environment packages were NumPy 2.4.6, pandas 3.1.0, SciPy 1.17.1,
PyArrow 22.0.0, psutil 7.2.2 and matplotlib 3.11.2. Matplotlib was added for reporting,
not replay. `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS` and
`NUMEXPR_NUM_THREADS` were each 1. Six independent processes shared read-only mmap
market arrays; the early repair rerun used only two processes. No production worker
was launched per historical session.

The first batch took 4,168.85 seconds (69.48 minutes), including two early accounts
that failed at final serialization. **This is an initial-run record, not a repaired,
all-success, directly comparable formal performance benchmark.** Successful early
reruns took 2,152.44 and 2,108.43 seconds (35.87/35.14 minutes), with different
concurrency. Final account peak working sets ranged from 172,105,728 to 276,410,368
bytes; independent lifetime peaks are not simultaneous tree usage. The finalization
storage snapshot was 18,668,082 bytes (17.80 MiB), including failed attempts and
profiling but excluding existing source/market assets and Python dependencies;
later small closeout receipts are outside that snapshot.

An eight-session development-window cProfile run recorded 55.6654 seconds total
self time under instrumentation and concurrent workload:

| Nested function | Calls | Self seconds | Cumulative seconds |
| --- | ---: | ---: | ---: |
| SleeveSignal constructor | 32 | 0.001904 | 54.390923 |
| rolling_features | 32 | 0.212373 | 33.317213 |
| pandas Rolling.cov outer wrapper | 1,408 | 0.003930 | 32.165315 |
| pandas Rolling.cov inner wrapper | 1,408 | 0.007807 | 32.161385 |

Cumulative time includes descendants: constructor → feature computation → covariance
wrappers are nested, not additive. In particular, 54.39 seconds is not constructor
self time, and the two covariance rows are not two independent 32-second costs.
The constructor clears the feature caches and recalculates the growing historical
prefix four times per session. Equal/dynamic processes also independently repeat
the same shadow computations. Those are retained hotspots, not changes made here.

| Four-sleeve observation date | Full-prefix seconds | Latest-252 seconds | Reduction |
| --- | ---: | ---: | ---: |
| 2018-12-28 | 4.3199 | 2.8278 | 34.54% |
| 2022-12-29 | 5.6880 | 2.8319 | 50.21% |
| 2025-12-30 | 6.8419 | 2.8788 | 57.92% |

Across these 12 endpoint comparisons the maximum target error was 4.44e-16;
returned state and checked feature NaN masks agreed. Together with the earlier
70-session bounded-history evidence this supports further investigation, not a
claim of full long-window continuous equivalence or a measured production speedup.
P14/P15 feature reuse cannot simply replace these frozen strategies with a different
native strategy. Current long runs retained full prefixes and duplicated shadows.

P17-06 can use the archived `profile-full-prefix.pstats`, `history-profile.json`,
`scripts/profile_history.py`, thread configuration and command arrays. To reproduce
the profile, use `python -I -m cProfile -o <new-profile.pstats>` before the same
archived replay script and arguments, selecting development/dynamic, `--sessions 8`
and a fresh output directory. Profile time is not directly comparable with the
unprofiled 70-session 258.645-second representative run.

P17-06 uses main `44d5269c017f6181ddb517455dad1cbe5c16e300` and the repaired
archived runner. Its initial unprofiled eight-session development/dynamic baseline
took 31.6695 seconds within the replay and peaked at 148,271,104 bytes working set;
all reported daily financial fields matched the archived delivery within the
original absolute tolerances. The maintained Python 3.13 environment uses NumPy
2.3.4, pandas 2.3.3 and SciPy 1.16.3, unlike the historical environment above;
comparative runs must use this same environment. Private reproduction and resource
receipts live under `p17-06/`, beside the existing private P17-04 archive.

The research-only `FrozenFeatureSession` now reuses the input ownership machinery
of `FeatureSession` and retains original frozen-kernel tensor outputs in memory.
Each kernel/ordered-pool pair computes once per input-revision scope; consumers
receive only their causal prefix. NumPy views are read-only and pandas objects are
caller-owned. No history truncation, covariance estimator replacement, shadow-path
sharing or production runtime change is involved. Tensor covariance results do not
fit Registry V2's scalar-factor contract, so they are not serialized through it.

The initial eight-session optimized account used two kernel computations and 62
memory hits, retaining 23,943,257 feature bytes. All eight financial tables,
decision sequences and terminal state matched the short baseline under the
original absolute tolerances. Four synthetic regression cases cover prefix/future
invariance, missingness, reordered pools, parameter and input-revision isolation,
and consumer mutation. Private frozen-kernel validation additionally passed 28
prefix and future-perturbation checks over the actual archived implementations.
The initial optimized replay took 13.2118 seconds while other baseline workers
were active; this is development feedback, not a formal speedup measurement.

The repaired three-worker baseline completed all six accounts successfully in
7,077.2300 seconds of campaign wall time. Per-process launch-to-exit wall times
were 1,135.4687 / 1,147.2114 seconds (early equal/dynamic), 2,854.6361 /
2,781.5994 seconds (development equal/dynamic), and 2,711.8350 / 4,222.5920
seconds (recent equal/dynamic). These are concurrent process durations, not
additive campaign time. Commands and process CPU/I/O receipts are retained in
private `p17-06/baseline-six-workers3/`. The matched optimized campaign uses the
same interpreter, three-worker scheduling order, inputs and numerical threads.

The matched optimized campaign completed all six accounts in 3,954.0313 seconds
(1.7899 times faster than the baseline campaign). All twelve complete financial
comparisons passed: each optimized account against both the same-environment
baseline and the archived P17-04 account. Comparisons cover eight tables, ordered
decisions and terminal state using the original absolute tolerances. Decimal cost
basis values stored as JSON strings are compared numerically at USD 1e-5 rather
than as discrete text; actual discrete state and order fields remain exact.
Private `p17-06/six-financial-comparisons.json` indexes the detailed receipts.

P17-06's [performance report](https://github.com/Wind-Maker1001/FactorLab/blob/9b209bb2fc5deeacca1574f5f46486314efc1463/docs/validation/p17-06/REPORT.md) records the matched
campaigns, three paired short repeats, twelve continuous financial comparisons,
decision-level future perturbation, daily security-PnL reconciliation and 95
passing regressions. A separate short three-process Windows Job experiment measured
393,818,112 peak committed bytes. Full-campaign simultaneous memory and long-lived
memory growth remain unmeasured; individual account working-set peaks must not be
presented as simultaneous tree memory. Further inherited-policy feature reuse is
deferred rather than introducing a new covariance/native framework.
