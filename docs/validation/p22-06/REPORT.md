# Machine-readable research interfaces

## Compatibility and performance validation

Baseline: `913a874e` (origin/main).

The Tracker page query filters in the existing SQLite index and loads at most
`limit` authoritative run records. Its cursor is the last returned run ID, in
ascending ID order, not chronological order. A read-only Tracker opens SQLite
with `mode=ro` and does not create store directories or an index.

Execution defaults are shared by discovery, admission and execution through
`research_workloads.execution_defaults`.

TODO: Complete capability and input contracts, structured validation, data
matching, CLI result queries and comparison diagnostics before publishing the
interface contract.

TODO: Run installed-wheel Runner/Tracker acceptance, real data matching,
compatibility regressions, bounded-read and process-resource measurements, and
independent review. No acceptance or performance result is claimed yet.
