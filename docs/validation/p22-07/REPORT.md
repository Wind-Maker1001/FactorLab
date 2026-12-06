# P22-07: optional local research MCP

The adapter uses the same registered research services, batch Runner and immutable
Tracker as `factorlab-research`. Its purpose is to measure interface utility,
not replace the CLI or introduce an Agent platform.

Implementation adds a client-owned stdio endpoint and extracts shared CLI
planning, state, data and result-query orchestration. Submission remains the
existing synchronous local batch operation. No durable asynchronous submission,
restart ownership or cancellation API is added.

Validation and real Agent paired measurement are pending. Efficiency and
numerical-equivalence conclusions have not yet been issued.
