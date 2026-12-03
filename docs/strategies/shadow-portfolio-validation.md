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

The recorded [shared-VM baseline](../validation/p16-03/REPORT.md#pre-acquisition-resource-baseline)
from 2026-12-01 measured 930,168,832 bytes physical RAM, 494,538,752 bytes
available and 329,895,936 bytes swap in use. Alpaca, Binance execution and the
TradFi observer reported current memory of 71,241,728, 93,454,336 and 27,680,768
bytes respectively. Their lifetime peaks were not simultaneous. This historical
available-memory observation is context for a smaller execution budget, not a
reservation or a current production baseline.

The later [production investigation](../validation/p16-04/REPORT.md#warmup-performance-investigation)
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
