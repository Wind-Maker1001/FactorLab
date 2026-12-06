# Independent correctness review

A separate read-only review inspected capability discovery, actual adapter
contracts, JSON resource planning, data matching and Tracker query changes.

Confirmed issues:

1. Calling capabilities, rather than merely importing its module, loaded the
   numerical environment through example validation. Parameter-only validation
   must be available without importing numerical workload modules.
2. Generic `.json` data placeholders were invalid for NPY/NPZ research consumers;
   transport-allowed extensions must not be advertised as adapter input formats.
3. Expected resource refusal escaped `plan --json` as a traceback rather than a
   task-located result.

Resource refusal now has a RuntimeError-compatible typed boundary and the JSON
plan reports each refused task, requested resource fields and reason. Legacy
plan output and exception behavior are retained.

Parameter validators now share the lightweight contract implementation, and a
cold subprocess calls capabilities while asserting NumPy, pandas and SciPy remain
unloaded. Adapter-specific formats and structural examples now distinguish NPY,
NPZ, CSV, Parquet and version manifests from the upload extension allowlist.
Integrated regression after these corrections: 201 passed in 15.66 seconds.
The corrected provenance-pinned installed wheel completed the synthetic
cross-strategy Runner and read-only query acceptance.

The corrected installed wheel also completed the actual pinned Gate/Bitget
market-economics task. Its DATA_LIMITED qualification and oversized-study
reference survived result queries. Interpreter-local peak-memory measurement
replaced the initial virtual-environment launcher measurement. Exact retained
measurements and compact public evidence accompany REPORT.md.

Repeated historical cross-strategy runs remain correctly refused comparison
because their records lack complete financial identity.

## Positive comparison follow-up

Independent read-only review inspected the new cross-strategy receipt mapping,
underlying allocation study, Tracker contracts and installed acceptance path.
No correctness defect was confirmed. In particular, per-method evaluation windows
come from each actual result's daily timestamps, rather than input coverage;
benchmark, effective capital and protocol come from the executed study; and
scalar metrics are copied from its inference. Input/sample identity remains
bound without editing historical receipts.

Installed acceptance pinned to commit
`549f867f7e31bdf25ec6a1517a64f1ef428fe246` completed two new synthetic tasks,
compared successfully, and verified six metrics per run against study and Tracker
records. The old incomplete pair was still refused. Targeted regression passed
12 tests in 4.25 seconds. REPORT.md and positive-comparison.json retain the results.
