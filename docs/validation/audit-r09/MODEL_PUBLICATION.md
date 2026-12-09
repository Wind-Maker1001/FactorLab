# AUD-F-008 — trusted model publication

## Disposition: contract clarification; no new publication mechanism

`ResearchModel.load` accepts trusted pickle artifacts only. A post-unpickle class/fitted-state check is not an untrusted-content sandbox; no `find_class` allowlist is introduced.

The walk-forward consumer saves the already-selected fold model synchronously to its model directory and immediately hashes the saved bytes. Fold-specific filenames distinguish its outputs. Concurrent research jobs must own distinct model directories; same-destination concurrent calls to `ResearchModel.save` are not a supported publication contract. Its API documentation now explicitly distinguishes atomic reader visibility from competing-writer coordination. The fixed temporary filename is retained within that single-writer boundary.

Versioned forward-model bundles already implement a different, stronger publication contract: exclusive per-version lock creation, a UUID staging directory created exclusively, complete file writes and an atomic directory rename. A competing publisher is rejected as `BundleExistsError`; existing versions cannot be overwritten. Trusted bundle loading verifies complete model bytes and metadata before unpickling. This existing machinery is not replaced or broadened.

No formal consumer requiring concurrent `ResearchModel.save` calls to the same destination was identified. Consequently no two-writer support is added to that API and no new concurrency framework or pickle policy is introduced.
