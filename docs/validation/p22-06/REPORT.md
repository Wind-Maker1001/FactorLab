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

TODO: Record the installed positive comparison and independent review outcome.

Final integrated regression: 201 passed in 15.66 seconds. Newly registered entry
discovery is covered without adding a second enumeration. A final fetch found no
new origin/main commits beyond the branch baseline. No financial algorithm,
execution algorithm, manifest schema or existing command format was changed.
