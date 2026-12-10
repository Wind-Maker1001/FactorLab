# Target-only signal import validation

## Frozen-source and order comparison

The four frozen sleeves were evaluated using archived account snapshots, original
adjusted market panels and the supplied independent signal source. No matching or
historical account engine was run. Qlib and sklearn imports were rejected during
evaluation. The shared order converter was compared against reconstructed original
orders, preserving direction, quantity, dates and sequence.

| Window | Cost case | Sleeves | Account days | Signal decisions | Orders |
| --- | --- | ---: | ---: | ---: | ---: |
| early | normal | 4 | 2,008 | 420 | 5,196 |
| development | normal | 4 | 4,032 | 836 | 7,744 |
| recent | normal | 4 | 3,008 | 628 | 7,197 |
| recent | stress | 4 | 3,008 | 628 | 6,461 |
| Total | | | 12,056 | 2,512 | 26,598 |

All comparisons passed. Maximum target-weight absolute error was
`1.1102230246251565e-16`; acceptance used the supplied `atol=rtol=2e-9`.
Ordered quantities were compared with `atol=1e-7, rtol=1e-10`; nonnumeric order
fields and row order were compared without tolerance.

The supplier's 3,140-signal evidence includes an additional combined strategy.
It is not the count of the four-sleeve validation above. Archived-account signal
parity and archived-order parity do not establish independently generated continuous
execution returns.

## Bounded history

Static examination of the four active inheritance chains found finite price
features with a maximum dependency of 252 sessions, including the signal session.
The longest dependencies are the trend parent's 252-session benchmark maximum and
the mixed parent's 252-session nonmissing-count gate. Nested rolling features were
included in this analysis. Holdings, NAV, peak and scheduling state remain separate
path-dependent inputs and cannot be reconstructed from a price window.

A preliminary 300-session comparison covered 64 decisions across all 16 groups;
maximum weight discrepancy from complete historical prefixes was about `1.16e-15`.
The 300-session strategy declaration exceeded the existing combined quote/bar
observation budget and was rejected. That declaration is not an executable release
configuration. The 252-session configuration passed all 2,512 decision-by-decision
comparisons across the 16 groups against complete historical prefixes. Maximum
bounded-versus-full weight discrepancy was `2.831068712794149e-15`, below the
`2e-9` acceptance tolerance. Orders generated from those bounded weights also
matched all 26,598 reconstructed instructions with the quantity tolerances above;
order membership, direction and sequence were unchanged.

## Runtime dependencies and closure

The frozen numerical environment is NumPy 2.4.6, pandas 3.1.0 and SciPy 1.17.1.
PyArrow 22.0.0 is used only by external research validation readers. The exercised
four-version/two-pool private closure contains 71 Python/JSON files totaling
1,572,174 bytes before archive compression. This is below the existing 4 MiB package
limit. It excludes market panels and ledgers; imported auxiliary modules are not
executed as backtests.

The native-pool constructor uses 13/4/7/14 pool members for trend/swing/quiet/mixed,
respectively, while retaining all 39 feature columns and complete 38-symbol target
mappings. Each version was compared directly with its frozen native factory at
2017-01-03, 2020-06-01 and 2025-06-02, using empty holdings and identical 252-session
inputs. All 12 representative target comparisons were exact.

## Installed packages and resource qualification

All four 252-session releases were built, installed and executed through the
ordinary isolated loader. Their 2017-01-03 orders matched the original quantities
and sequence. A fresh worker resumed each checkpoint without repeating the weekly
decision; maintenance input produced explicit zero targets. Further installed-package
checks passed with long and short holdings, volume-capped liquidation, an explicit
10-for-1 intervening split and a total-return adjustment factor of 0.5. Switching
back to the empty account reproduced its original decision and checkpoint, without
retaining the held account's maintenance state. The importer, runtime,
order conversion and package integration suite passed 60 tests.

Each archive is about 1.60 MB, the representative event is about 3.61 MB and returned
checkpoints range from 1,900 to 3,106 bytes. On the Windows validation machine,
first-decision worker execution stages took 4.62–6.86 seconds and dependency
preparation took 2.04–2.39 seconds. These are local measurements, not Azure timings.
Windows stage receipts now distinguish working set and committed memory; neither
is reported as Linux maximum RSS.

The initial 300-session build failed its declaration budget; no protocol limit was
increased. Execute sleeves serially through fresh workers, not four resident workers.

### Windows hard limit

A two-logical-CPU affinity and a Windows Job Object `JOB_OBJECT_LIMIT_JOB_MEMORY`
limit of 1,073,741,824 bytes were applied to the validation host and all inherited
fresh workers. The first installed sleeve decision failed with `MemoryError` after
15.50 seconds. Job-reported peak committed memory was 1,107,353,600 bytes for the
process tree and 1,016,623,104 bytes for one process; host peak working set was
139,333,632 bytes. Job accounting is committed memory, not Linux resident memory;
this is a failed Windows constrained run, not a Linux capacity result. Later
versions and repeated decisions were not reached in this run.

A second run removed Parquet/data-reader imports from the measurement host and
consumed prebuilt real 252-session events instead. It still failed during private
entry import: `batch_replay` imported `scipy.stats.rankdata`, which transitively
loaded `scipy.stats._mgc`, `scipy.ndimage` and an array-API decorator. This happened
before constructing the sleeve features. The delivered entry replaces that rank
function with its frozen `fast_rank`; delaying the unused statistics import until
the legacy function is actually called preserves both implementations and avoids
loading it for these sleeves. Original archives remain unchanged.

The separately staged lazy-import releases passed the same two-CPU, 1 GiB Windows
Job limit: four versions, three serial rounds, 12 full decisions plus 12 checkpoint
resumptions. Tree peak committed memory was 951,234,560 bytes (907.17 MiB), leaving
116.83 MiB within that Job limit; single-process peak commitment was 884,551,680
bytes. This headroom is for the measured adapter host/worker tree only, not for
additional production services. All 12 ordered outputs matched their original
reconstructed instructions (`atol=1e-7, rtol=1e-10`).

The complete probe took 79.23 seconds. Initial host RSS was 29,171,712 bytes; after
the first four-version round it was 62,525,440, after the second 69,607,424 and after
the third 72,069,120. Final RSS was 72,806,400 bytes, with no remaining child PIDs at
any post-decision checkpoint. This short run shows worker exit and host allocator
warmup; it is not a long-duration zero-growth result. Full-call wall times were
3.32–6.05 seconds including describe/cold start; worker CPU times were 1.47–2.27
seconds and decision execution stages 0.76–1.01 seconds. SQLite saves took
0.70–16.35 ms and close/reopen/recovery 0.55–1.65 ms; the four-checkpoint database
occupied 28,672 bytes. This is an isolated SQLite checkpoint round-trip probe using
the existing JSON codec, not final executor lifecycle integration.

A fixed-runtime 20-round run completed 80 full decisions and 80 checkpoint
resumptions in 650.07 seconds under the same limit. Tree peak commitment was
956,190,720 bytes (911.89 MiB), single-process peak 884,285,440 bytes, and host peak
working set 89,010,176 bytes. Every post-reap snapshot had no child PIDs. Host RSS
rose from 29,319,168 bytes idle to 63,496,192 after round one, 73,166,848 after round
three and 76,906,496 after round twenty; final RSS was 77,770,752 bytes. The probe
retains all worker receipts in its growing report, so this host increase is not an
isolated allocator-leak measurement. Full-call wall time ranged from 3.52 to 12.35
seconds and decision-worker CPU time from 1.66 to 4.11 seconds. SQLite save and
recovery ranged from 0.71–17.71 ms and 0.51–2.06 ms respectively; the database
remained 28,672 bytes. These results precede the fixed numerical-thread environment
change and must remain identified separately from subsequent measurements.

After fixing the isolated worker environment to set the four numerical thread
limits explicitly to one, the matching Windows 20-round probe passed all 80
full decisions and 80 checkpoint resumptions. Tree peak commitment fell from
956,190,720 to 182,661,120 bytes (174.20 MiB), an 80.9% reduction; single-process
peak commitment was 110,219,264 bytes. Total wall time fell from 650.07 to 329.40
seconds. Host peak working set was 88,764,416 bytes and final RSS 77,893,632 bytes,
with no child PIDs at any post-reap snapshot. Full-call wall time was 2.17–3.40
seconds and decision-worker CPU time 1.08–1.42 seconds. SQLite saves took
0.497–14.55 ms and recoveries 0.352–0.932 ms; the database remained 28,672 bytes.
The fixed constants preserve environment sanitization;
private source does not set thread limits or receive arbitrary host variables.

### Ubuntu 24.04 process-tree hard limit

The independent Ubuntu 24.04 x64 environment used the WSL2 Linux 6.6.87.2 kernel,
Python 3.13 and the frozen numerical pins above. Its fresh cgroup enforced
`memory.max=1073741824`, `memory.swap.max=0`, `cpu.max=200000 100000` and CPU affinity
`[0,1]`. This run included the fixed single-thread OpenBLAS/MKL/OMP/NumExpr worker
environment, retaining the existing environment allowlist rather than inheriting
host settings. It used the four installed lazy-import releases and real
252-session events, not research readers or substitute workloads.

Twenty serial rounds completed 80 full decisions and 80 SQLite-restored same-week
nondecisions in 153.44 seconds. Kernel process-tree peak memory was 262,901,760 bytes
(250.72 MiB), total cgroup CPU time 147.60 seconds, swap usage zero, and all memory
`max`, `oom` and `oom_kill` counters zero. Every post-decision snapshot had no child
PIDs; the final cgroup process list was empty. After host exit, cgroup memory was
81,141,760 bytes: cgroup memory includes retained file cache and kernel charges,
so an empty process list does not imply `memory.current=0`.

Idle host RSS was 21,872,640 bytes. Round-end RSS was 62,132,224 after round one,
81,420,288 after round three and 90,681,344 after round twenty; the largest round-end
RSS was 98,041,856. As in the Windows probe, the host retains the growing measurement
report. Cold describe-plus-decision calls took 0.97–1.28 seconds, dependency
preparation 0.118–0.166 seconds and feature/decision execution 0.391–0.487 seconds.
Decision-worker CPU time was 0.609–0.718 seconds. SQLite saves took 0.158–11.03 ms,
recovery 0.080–0.714 ms, and the database occupied 28,672 bytes. The 773.28 MiB
difference between the enforced limit and measured peak is isolated-test headroom,
not an allocation for production services or an Azure latency prediction.

### Existing service baseline

The existing [P11-04 production observations](https://github.com/Wind-Maker1001/FactorLab/blob/0e10f13a98041b7838d89bd208f95cd20cf72fca/docs/validation/p11-04/REPORT.md)
recorded 908,368 KiB physical RAM, 484,616 KiB available and 460,932 KiB swap occupied
on 2026-11-29. Concurrent service `MemoryCurrent` values were 36,999,168 bytes
(Alpaca), 68,763,648 (Binance) and 21,004,288 (public observer). Their independently
recorded peaks are not a simultaneous peak and must not be added. Across 22.966
hours, available RAM ranged from 365,556 to 555,200 KiB and every comparable sample
interval contained paging. That available-memory range is historical headroom,
not a reservation for this adapter. Integration must include OS/agents, service
bursts, swap/PSI and CPU-credit conditions, not only the three process values.

### Resource closeout boundary

The Windows and Ubuntu hard-limit, serial repetition, SQLite recovery and worker
reclamation measurements above complete the single-sleeve resource probes.
Historical production service availability is not reserved adapter headroom.
Final four-shadow-account, dynamic-budget and production-service coexistence
qualification belongs to the subsequent integration acceptance; these single-sleeve
measurements do not authorize production deployment.
