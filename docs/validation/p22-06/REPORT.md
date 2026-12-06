# Machine-readable research interfaces

## Compatibility and performance validation

Baseline: `913a874e` (origin/main).

The Tracker page query filters in the existing SQLite index and loads at most
`limit` authoritative run records. Its cursor is the last returned run ID, in
ascending ID order, not chronological order. A read-only Tracker opens SQLite
with `mode=ro` and does not create store directories or an index.

Execution defaults are shared by discovery, admission and execution through
`research_workloads.execution_defaults`.

Discovery, structured manifest diagnostics, metadata data matching, CLI result
queries and financial comparison diagnostics are implemented. Initial integrated
local regression: 148 passed in 11.47 seconds. This includes existing Runner,
Tracker and DataVersionStore tests plus the new interface tests.

First installed-wheel acceptance completed through the actual registered
`cross_strategy` Runner, using explicitly synthetic observations. Submission took
6.403 seconds; the two-record query took 0.256 seconds and returned 10,481 bytes.
Existing successful records, DATA_LIMITED results and a failed dispatch state were
queried without execution. These measurements precede the independent-review
corrections and are not the final performance baseline.

Independent review identified and corrected heavy imports during capability
invocation, incorrect adapter format declarations and unstructured resource
refusal. Capability invocation now has a cold-process numerical-import regression.

## Installed acceptance

The corrected wheel pins commit `89261b5d9c5eae12468eaefa15bba24354a9aab9`.
The existing Gate/Bitget immutable inputs completed `market_economics` through
the installed Runner. Task, experiment and run ID are `carry-economics`;
execution is SUCCEEDED and financial qualification remains DATA_LIMITED.
`real-submission.json` records the exact versions and qualification. A first
attempt lacking the entry's declared research dependencies produced a genuine
FAILED record; installing those dependencies allowed a new execution directory
to succeed. Existing failed state queries preserve that failure without rerunning.

Funding-only matching uses the native `GATE__BTC_USDT` identity, not an inferred
cross-provider alias. Both selected monthly partitions report
HISTORICAL_QUALIFICATION_INSUFFICIENT and independently retain unknown field
schema. No source or historical qualification is substituted. See
`funding-match.json` and `diagnostics.json` for installed CLI outputs.

## Final measurements

Windows 11, CPython 3.13.9; isolated installed CLI invocation. The measurement
wrapper executes the unchanged CLI module and reads the interpreter's own peak
working set before exit. It excludes Runner worker descendants. The initial
launcher-only measurements above were superseded by this method.

| Command | Seconds | JSON bytes | Peak interpreter MiB |
| --- | ---: | ---: | ---: |
| capabilities | 0.317 | 81,193 | 23.07 |
| funding match, limit 2 | 0.294 | 4,458 | 23.07 |
| results, limit 2 | 0.318 | 30,545 | 24.72 |
| result | 0.297 | 15,023 | 23.38 |
| real-data local submission | 18.185 | 63 | 55.79 |

`measurements.json` contains measured values, exit codes and memory scope.
The 6.5 MB economics study is returned as EXCEEDS_SUMMARY_BYTE_LIMIT with its
artifact reference. The compact report still reports DATA_LIMITED. The bounded
index regression includes 10,000 unselected indexed records without authoritative
JSON and a 1 GiB trajectory artifact; querying one selected record succeeds
without opening either unselected records or that trajectory.

## Comparison and compatibility

Two actual repeated synthetic allocation executions were queried together.
Both succeeded, but the retained Runner records lack test window, sample hash,
evaluation benchmark and capital definition, so comparison correctly refuses
financial comparability. Identical inputs alone do not repair those missing
facts. Unit coverage also exercises an eligible fully specified prediction
comparison and field-level incompatible financial identities.

The remaining acceptance uses newly generated controlled synthetic records.
A metadata-only search of 12 existing P21 Tracker stores (23 run records) found
no successful record carrying sample identity, benchmark and capital definition.
New cross-strategy receipts now bind the effective existing allocation protocol,
input coverage, actual evaluated timestamps and explicit equal-weight benchmark.
Numeric comparison metrics are copied from the actual study inference, not
recomputed or supplied by the acceptance script. Historical receipts are untouched.

### Installed positive comparison completed

A provenance-pinned wheel from `549f867f7e31bdf25ec6a1517a64f1ef428fe246`
was installed and executed two new formal `cross_strategy` tasks through the
existing Runner/Tracker: `controlled-allocation` and `controlled-replication`.
The controlled fixture explicitly fixes initial capital 10,000 USD, investment
95%, transfer cost 5 bps, 252 periods/year, methods equal/minimum_variance and
its inference/rebalancing parameters. Evidence is SYNTHETIC, with the study's
CONDITIONAL_SYNTHETIC qualification retained in evaluation and financial protocol.

The experiment definition retains input coverage in its Test window and the
effective allocation protocol. Terminal evaluation records the actual daily
result windows for each method, an input-and-evaluated-timestamp sample hash,
the actual equal method benchmark, protocol identity, capital/currency and costs.
No existing record was edited or upgraded.

The **installed CLI returned comparable=true with no issues**. For each run,
all six scalar study-inference metrics were checked for exact equality against
both the original `study.json` and immutable Tracker terminal record. They include
the actual volatility and mean-net differences and inference statistics; no
metrics were recomputed by the acceptance script. The installed CLI also queried
the old repeated-run pair and the existing real Gate/Bitget Tracker records;
both returned comparable=false with missing-financial-identity diagnostics.
The real pair also retains its RUNNING start receipt as a separate reason for
refusal. Completed Gate/Bitget research was not rerun.

Two-task execution took 9.584 seconds; successful comparison took 0.300 seconds,
returned 12,600 bytes and used 22.98 MiB peak interpreter memory, excluding workers.
`positive_comparison.py` reproduces the new-only execution and verification;
`positive-comparison.json` retains identities, metrics, checks and legacy refusal.

Only the new receipt mapping test and related Tracker discovery/comparison tests
were run: **12 passed in 4.25 seconds**. The prior 201-test suite was not repeated.
Independent read-only review of the new mapping and acceptance path found no
confirmed correctness defect. The remaining installed positive comparison
acceptance is complete; READY_FOR_MERGE.

Final integrated regression: 201 passed in 15.66 seconds. Newly registered entry
discovery is covered without adding a second enumeration. A final fetch found no
new origin/main commits beyond the branch baseline. No financial algorithm,
execution algorithm, manifest schema or existing command format was changed.
