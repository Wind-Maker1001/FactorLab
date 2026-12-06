# P22-07: optional local research MCP

The adapter uses the same registered research services, batch Runner and immutable
Tracker as `factorlab-research`. Its purpose is to measure interface utility,
not replace the CLI or introduce an Agent platform.

Implementation adds a client-owned stdio endpoint and extracts shared CLI
planning, state, data and result-query orchestration. Submission remains the
existing synchronous local batch operation. No durable asynchronous submission,
restart ownership or cancellation API is added.

The latest affected data-discovery, shared-service and MCP regression run passed
32 tests on Windows Python 3.14. An earlier broader targeted run passed 136 tests.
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
discover description addresses observed optional-argument confusion; a complete
fresh pair and cross-arm numerical verification remain required.

The reported CLI status defect is also fixed: missing or malformed state with
`status --json` returns RESEARCH_INPUT_ERROR at /source and exits 2, matching MCP
error semantics without creating records. The six shared-service tests passed,
including both new status cases. See [resource observations](RESOURCES.md) for installed stdio startup,
process-tree memory and optional dependency boundaries.
