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

TODO: Record completed contract/import corrections and their cold-process
verification, followed by the final installed-wheel acceptance results.
