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

TODO: Complete final installed-wheel acceptance, real version matching and
submission, comparable-pair evidence, and final process-resource measurements.
The first Windows measurement captured the virtual-environment launcher rather
than its interpreter child; those peak-memory values are not valid interpreter
memory measurements.
