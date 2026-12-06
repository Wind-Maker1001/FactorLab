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

Repeated actual cross-strategy runs were correctly refused comparison because
the existing records lack complete financial identity. REPORT.md retains the
eligible-pair acceptance TODO rather than treating equal inputs as sufficient.
