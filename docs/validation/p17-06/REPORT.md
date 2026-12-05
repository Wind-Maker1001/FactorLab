# Frozen portfolio replay feature lifecycle

## Method and boundary

The six accounts retain v11900, k11709, z7780 and d12086, original normal costs,
ordered expanded pools, USD 300,000 initial cash and zero holdings. Each window
starts independently; causal market history starts on 2014-01-02. Windows contain
502, 1,008 and 752 sessions for 2017–2018, 2019–2022 and 2023–2025 respectively,
each with equal and dynamic budgets.

The measured source baseline is main `44d5269c017f6181ddb517455dad1cbe5c16e300`.
Historical P17-04 used `bbc0db9ae55714ba3efee2791de0fa02165a302e`; its mixed-outcome
4,168.85-second batch is not the performance denominator. A repaired all-success
baseline was run on current main before comparison. Both new campaigns use Python
3.13, NumPy 2.3.4, pandas 2.3.3 and SciPy 1.16.3 on the same Windows workstation.
OMP, OpenBLAS, MKL and NumExpr thread limits are all one. Three processes consume
read-only mmap inputs with the same submission order and fresh output directories.
The previous date-normalization repair remains in the external replay runner.

## Root cause and implementation

`PortfolioSignalStrategy.calculate_signal` constructs each frozen sleeve for each
session. The external `SleeveSignal` constructor clears `return_rules.FEATURES`
and `iterate_400.CACHE`: their original keys do not bind actual price values, so
removing the clears would incorrectly share revisions. Full causal prefixes are
recomputed four times per day and independently in each portfolio process.

The new research-only `FrozenFeatureSession` owns an immutable input scope through
the existing `FeatureSession` machinery. It computes each original kernel once
per ordered pool and returns only the requested prefix. Array slices are read-only;
pandas results are caller-owned because frozen consumers can mutate selections.
The benchmark is separately owned and calendar-aligned. Different revisions or
parameters require separate sessions or named kernel definitions. No input hashing
or disk serialization occurs per day. Covariance tensors stay in memory: Registry
V2's scalar-factor interface is not a suitable tensor transport. No new persistent
cache protocol is introduced.

`tools/replay_frozen_features.py` applies this lifecycle only around the two external
market kernels while invoking the repaired account runner. Original constructors,
account-dependent decisions, policies and order conversion still execute. Original
covariance rolling windows, ddof, zero-filled return sample, minimum observations,
asset order and estimator are untouched. No blanket 252-session truncation, new
risk estimator or native kernel is used.

The eight-session case computes two kernel results with 62 memory hits, retaining
23,943,257 feature bytes. Across portfolios, raw mmap panels share OS-backed input
storage, but feature results are presently process-local. Shadow accounts are not
memoized: holdings, peaks, strategy budget state and margin-call feedback continue
to execute independently, as do actual portfolio cash, orders, fills and budgets.
Archived ledgers are comparison evidence only, never calculation input.

## Financial and causal evidence

All six optimized continuous accounts pass against both the current-environment
baseline and P17-04's archived final accounts: twelve account comparisons covering
all eight financial tables, ordered decision records and terminal state. Amounts,
NAV, fees, cash, shares and Decimal cost basis use absolute 1e-5; returns, exposures,
targets and budgets use absolute 1e-9. Discrete dates, securities, directions,
statuses and state structures remain exact. Decimal basis is serialized as a
string but compared as a monetary number, not a discrete label. No relative
tolerance is added.

Daily security-level mark-to-market minus trade consideration and fees reconciles
NAV changes after separately subtracting financing and borrow at absolute USD
1e-5. Portfolio interaction remains distinct from financing and borrow; it is not
absorbed into security returns.

The actual frozen market kernels pass 28 prefix/future checks over two ordered
pools and three long-history cutoffs, including truncation, replaced future rows,
missing future observations and outliers. Comparisons preserve NaN masks and use
rtol=0, atol=1e-12. Synthetic regression covers pool ordering, kernel parameters,
input revisions, input ownership, caller mutation and prefix boundaries. There is
no persistent disk hit or restore claim: each fresh process recomputes its scope,
and warm hits refer only to the in-process feature session.

## End-to-end measurement

| Window / budget | Baseline seconds | Optimized seconds |
| --- | ---: | ---: |
| 2017–2018 equal | 1,135.469 | 619.969 |
| 2017–2018 dynamic | 1,147.211 | 621.096 |
| 2019–2022 equal | 2,854.636 | 1,959.016 |
| 2019–2022 dynamic | 2,781.599 | 1,947.612 |
| 2023–2025 equal | 2,711.835 | 2,083.904 |
| 2023–2025 dynamic | 4,222.592 | 1,995.013 |
| Complete three-worker batch | **7,077.230** | **3,954.031** |

The observed full-batch speedup is **1.79×**. Account durations overlap and must not
be added to obtain campaign wall time. Each full campaign is a single all-success
measurement, not a repeated long-window median. Separate paired short repeats
provide a stability check without redundantly rerunning the full historical study.
Three alternating-order eight-session pairs measured baseline replay times of
38.8741, 38.4109 and 38.5237 seconds, versus optimized times of 13.4348, 13.6208
and 8.9692 seconds. Medians are 38.5237 and 13.4348 seconds (2.87×); the variation
is retained, not replaced by the fastest run. These short medians are not the
full-window speedup. The daily security-PnL reconciliation maximum across all six
accounts is USD 5.239e-10. The feature/cache/causal pytest suite passed 95 tests
with three xdist workers.

## Remaining computation and production relationship

An instrumented optimized eight-session profile records 21.912 seconds total.
The 32 frozen constructors account for 20.429 seconds cumulatively. Within their
inherited policy chain, `predict_residual` is called 32 times and accounts for
8.652 seconds; DataFrame quantile is called 32 times and accounts for 3.857 seconds.
These nested times are not additive. The original covariance repetition is no
longer the dominant lifecycle issue. Further speedup would require auditing and
separating additional inherited policy features, including frozen monthly Ridge
predictions, rather than accelerating covariance with a new native framework.

No production strategy bridge, Worker lifecycle, deployment, active strategy
package or financial state changes. Research tensors are not introduced into the
2-vCPU/1-GiB execution environment. P17-05's execution qualification is independent
of this offline optimization; this work does not lift the execution feature freeze.

The executable account future-perturbation test replaced every future open,
close, volume and benchmark observation after the eight-session cutoff, then
reran the public research adapter. All eight tables, decisions and terminal state
matched the unperturbed short account at the original tolerances.

A separate three-process eight-session experiment spanning all three windows
measured a Windows Job peak of 393,818,112 committed bytes for the host and its
process tree, including exited children; peak individual process commitment was
186,187,776 bytes. This is committed memory, not RSS, and is a short resource
experiment, not a simultaneous full-campaign peak. Full-campaign individual
working-set peaks are retained with CPU and I/O counters in the compact evidence.
Private artifacts occupied 22,393,280 bytes at closeout, excluding reused input
panels and dependencies. Features remain process-local, with no disk-cache hit or
cross-portfolio feature-sharing claim.

TODO: measure full-campaign simultaneous process-tree memory and long-lived feature
memory growth if extending this implementation; initial full campaigns captured
individual working-set peaks, not those quantities. Further inherited-policy
feature reuse and repeated full-campaign timing remain deferred. The observed
1.79× batch improvement does not establish a mandatory 2× threshold or justify a
new native kernel.

## Reproduction

The existing private `p17-06/` evidence directory retains repaired baseline and
optimized command arrays, eight financial tables per account, decision JSON,
terminal state, process CPU/I/O receipts, profiles and causal comparisons. Large
market inputs and historical outputs remain outside Git and are not duplicated.

Use `python -I tools/replay_frozen_features.py --replay-script <repaired-runner.py>`
with the archived `--checkout`, `--source`, `--market`, `--delivery`, `--panel-cache`,
`--window`, `--variant`, `--sessions 0` and a fresh `--output`. Set checkout to this
revision, keep the same interpreter and numerical threads for the unmodified
repaired-runner baseline, and use the recorded three-worker submission order for
batch comparison. The runner/source are executable trusted research artifacts.
