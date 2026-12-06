# P22-07: optional local research MCP

The adapter uses the same registered research services, batch Runner and immutable
Tracker as `factorlab-research`. Its purpose is to measure interface utility,
not replace the CLI or introduce an Agent platform.

Implementation adds a client-owned stdio endpoint and extracts shared CLI
planning, state, data and result-query orchestration. Submission remains the
existing synchronous local batch operation. No durable asynchronous submission,
restart ownership or cancellation API is added.

The final Windows Python 3.14 targeted regression passed 146 tests, covering MCP,
shared services, data/discovery, Tracker, batch execution and strategy-package
trust boundaries. The final e665ee30 installed-wheel MCP/service regression passed
9 tests on Python 3.13; Python 3.14 installed stdio tests also passed. An earlier
affected regression passed 32 tests and broader targeted run passed 136 tests.
Independent source re-review confirmed the malformed-inventory and benchmark
timeout-accounting fixes, with no remaining concrete defect in that recheck.

The first real CLI pilot reached submission but failed before recording either
task because the workload environment lacked scikit-learn. Its client exit status
was zero; the research state was FAILED. That pilot remains separate from the
fresh paired measurement after correcting the workload environment. It is not a
successful research acceptance run.

The corrected commit-efefc1ab installed wheel passed all 9 affected MCP/service
tests on both Python 3.13 and 3.14. Its protocol tests inspect the actual listed
schema: entry is optional, the object is closed, and list/all are rejected rather
than treated as aliases. The earlier installed-wheel Python 3.13 stdio protocol
regression passed 3 tests. Before
installing the optional dependencies, the clean Python 3.13 core environment
reported MCP absent, discovered all 24 registered entries, and returned exit 2
with the optional-extra installation diagnostic from the MCP entry point.
These observations cover Windows; Linux execution remains unmeasured.

The fresh CLI workflow completed both tasks and the full query/comparison/
reproduction sequence. The paired MCP session timed out at 900 seconds before
submission; aggregate token usage is UNKNOWN because no final usage record was
emitted. This is not a successful MCP end-to-end acceptance or a demonstrated
cost improvement. See [actual Agent evidence](AGENT_MEASUREMENT.md). A clarified
discover description did not resolve the first bounded probe. Final installed
commit e665ee30 splits discover/describe and uses a portable data schema. A second
180-second probe successfully listed/described/matched but timed out awaiting a
visible validation result. Further paid repetitions stopped. A corrected full
pair, MCP Runner acceptance and cross-arm numerical verification are NOT complete;
this Draft is an experimental adapter, not a completed positive MCP acceptance.
CLI remains the primary research interface.

TODO: localize the missing client-visible validate response in the existing
client/model/stdio path before any further paid full-pair acceptance. Do not
promote MCP readiness or efficiency claims without completing Runner submission,
state/results/comparison/reproduction and cross-arm financial verification.

The reported CLI status defect is also fixed: missing or malformed state with
`status --json` returns RESEARCH_INPUT_ERROR at /source and exits 2, matching MCP
error semantics without creating records. The six shared-service tests passed,
including both new status cases. See [resource observations](RESOURCES.md) for installed stdio startup,
process-tree memory and optional dependency boundaries.
