# Local stdio research contract

`factorlab-research-mcp` is an optional client-owned stdio process. It uses the
registered research discovery/services, existing isolated batch Runner and
ExperimentTracker. It opens no network listener and installs no resident service.

## Interface

Tool arguments and results are JSON objects. `tools/list` supplies closed input
schemas, required fields, types and pagination bounds. Successful responses carry
`structuredContent` and the same JSON in text content for older clients. Count
both representations when measuring wire overhead. Protocol version negotiation
is handled by the optional Python MCP SDK.

| MCP tool | CLI operations | Arguments / defaults |
|---|---|---|
| `discover` | `capabilities` | Empty object `{}` lists registered contracts |
| `describe` | `describe ENTRY` | Required exact registered `entry`; no list/all aliases |
| `data` | `data`, `match` | Exactly one `inventory` or `version_store`; optional `version`, `source`, `data_type`, `requirements`; `limit=50`, `offset=0` |
| `validate` | `validate --json` | `manifest` |
| `plan` | `plan --json` | `manifest`; existing local resource probe |
| `submit` | `local` | `manifest`, fresh `output`; synchronous local execution |
| `status` | `status --json` | `source` batch directory |
| `results` | `results --json` | `tracker`; `limit=50`, optional `after`, `model`, `status`, `qualification` |
| `result` | `result RUN_ID --json` | `tracker`, `run_id` |
| `compare` | `compare --json` | `tracker`, 2–100 distinct `run_ids` |
| `reproduce` | `reproduce RUN_ID --json` | `tracker`, `run_id`; inspection only |

`dispatch`, remote execution, worker internals, archive management and strategy
registration remain existing CLI/operator operations, not additional MCP tools.
Registered algorithms are discovered dynamically; the transport contains no
algorithm-specific execution branches.

## Errors and evidence

Argument errors return `isError=true`, `ok=false` and `errors` entries containing
`code`, JSON-pointer `path` and `message`. Expected input I/O/service failures use
`RESEARCH_INPUT_ERROR`; invalid tool arguments use `INVALID_ARGUMENT`.
Manifest validation and submission retain existing `valid`, `diagnostics`, codes,
paths and context. An unsuccessful resource plan remains a valid plan with
`runnable=false` and per-task refusal diagnostics. Financial incompatibility is
an ordinary comparison result, not a transport failure.

Task IDs, Tracker experiment IDs and run IDs retain their existing meaning. The
adapter does not invent a separate asynchronous task ID. Execution status is
separate from financial qualification. Negative results, unknowns, DATA_LIMITED
reasons and source restrictions remain unchanged. Metadata matching never admits
data or proves historical knowledge.

## Bounded reads and references

Data pages use `next_offset`; matching covers only that selected page. Tracker
pages use `next_cursor`, supplied on the next call as `after`. Limits are 1–1000;
filters must remain unchanged while traversing. Queries use an existing read-only
Tracker and never create/rebuild an index or rerun an experiment.

Run summaries retain the existing summary byte limits and artifact references.
Large trajectories, source panels, checkpoints and simulation paths are not
returned as generic file contents. Reproduction returns argument arrays for
inspection, not execution. Batch status/planning/submission retain their existing
manifest-sized reports; they are not bulk artifact download interfaces.

## Execution and trust

Submission blocks until the existing local Runner finishes. It enforces existing
manifest containment, installed-build provenance, budgets, task timeouts,
subprocess isolation, output checks, Tracker lifecycle and retention. Protocol
handling can remain responsive while a synchronous operation runs in a worker
thread, but that thread is not a persistent job queue. Cancellation or client
loss does not provide a new cancellation/restart guarantee; query existing
state/Tracker evidence rather than resubmitting. Abrupt process termination can
leave unfinished records, exactly as with interrupted CLI execution.

The process inherits the invoking user's filesystem access and launch environment;
no additional filesystem sandbox or approval gate is introduced. Trusted package
IDs resolve only through the operator-configured existing strategy trust root.
Tool arguments cannot change that root, register arbitrary code, execute shell
or Python, modify trading accounts or deploy strategies. Setting the trust root
authorizes verified trusted Python; it is not a hostile-code sandbox.
