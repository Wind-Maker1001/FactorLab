# CI-02 — Runtime impact selection

Baseline analyzer: `f67751d25dc48d6760b3d1c290a8be2924219d91`.
First-round analyzer: `ec3b4236`. Second-round analyzer: `1874a178`.

## Runtime dependency selection

Read/execute sinks replace arbitrary string, basename and substring references. Before/after dependency graphs are unioned, preserving deleted and renamed dependencies. Git blobs, syntax and path-dependent facts are reused within a trusted analyzer process. Ordinary documentation, serialized records without consumers, and write-only report destinations do not independently request software regression.

Unknown executable-source loaders no longer receive an unconditional edge from every repository Python file. Actual imported calls, source paths, literal source, parameter/default bindings, and module arguments still create dependencies. A loader's physical directory is not a user-plugin boundary. Coverage falls back through direct targets, module contracts and actual imported package contracts before unclassified executable changes require full regression.

The targeted runner binds the trusted Git candidate, environment and V3 execution evidence, verifies actual test phases, and applies the shared `tools/ci/platform_contract.py` applicability contract. Full Windows x64 rows on Python 3.13/3.14 mean complete non-historical execution even when their target list is empty; the targeted executor rejects those rows. Linux/ARM capability rows remain targeted. Full plans retain Linux execution of the POSIX mailbox nodes when their feature exists in either tree; deletion cannot waive them.

The graph reaches the original Grid capacity tests from all ten trading/strategy/funding/native entrypoints. Their three 2004-point profiles (`C`, `ATR`, `B`) remain intact.

## Executable-source and configuration audit

The reviewed executable sources have different contracts:

- **User/release code:** `strategies/custom.py` reads the configured strategy file; `signal_runtime.py` loads the selected private signal package; Binance `strategy_worker.py` loads a verified release-manifest entrypoint. These sources may be outside the loader directory.
- **Named verified files:** preservation/research security scripts load pinned checker bytes; fixture-equivalence tests load specified test source; migration evidence tests load frozen verifiers; Alpaca/Binance preparation tests load named tools and generated releases; current execution and lock probes load named sibling/control files.
- **Historical code:** research boundary, preflight and benchmark tools load specific Git revision/path pairs or retained external snapshots. Unresolved historical bytes do not imply execution of every current repository module.
- **Generated/AST code:** migration tests extract functions from the imported runtime probe; model equivalence uses literal callers; signal/Colab tests generate source; the stochastic baseline extracts an inspected function; security tests execute selected workflow scalars. Imported constants and AST transformations retain their source-module provenance.
- **Package-wide loading:** `tools/migration/installed_smoke.py` intentionally imports the installed `factorlab` distribution. Its provider scope is `src/factorlab/`, not all tools and tests.

Transition constants and literal pytest parameter rows bind actual file-read sinks. Runtime qualification consumes `source_pairs`, package identities and closure restrictions; those operational integrity reads remain dependencies. Historical Binance transition records without proven runtime consumers no longer force an unrelated Alpaca/ML/Grid full regression merely because they are JSON.

Research specifications are distinguished from runtime configuration. `p16_liquidity_carry.freeze(protocol_path)` consumes its supplied protocol and `original_config`; textual links are not executable edges. Temporary-protocol behavioral tests do not prove that a tracked specification is consumed.

The three audited strategy report writers (`dual_ma_cli`, `exploratory_real`, `real_comparison`) emit package source-hash inventories as output metadata. Only their reviewed `source_sha256` comprehensions and `dual_ma_cli.code_hashes` assignment are excluded from operational input edges. Source reads used in actual hash comparisons remain dependencies.

The standalone `tools/p11_02_input_evidence.py` has no directory-domain contract. Its fallback now follows actual imported Alpaca market-data and frozen-strategy contracts, rather than requiring full regression for an unclassified top-level tool. Its historical case still selects all eligible test files through the resulting consumer graph; removing the full flag does not establish minimum test coverage.

## Eight original merge-parent replays

`replay.json` records the exact merge/base/head identities and three analyzer versions. Original and first-round results were reused from the committed first-round evidence after checking baseline revision, merge parents, Python version string, file-counting model and shard model. They were **not rerun** during recovery and their timings are historical observations, not newly paired measurements.

| PR | Merge | Files: original → round one → round two | Modeled jobs: original → round one → round two | Cold seconds: original / round one / round two | Round-two reused seconds |
|---|---|---|---|---|---|
| #315 | a08b5b1a | 626 → 626 → 238 | 15 → 13 → 4 | 39.049 / 20.665 / 22.673 | not retained |
| #322 | f67751d2 | 635 → 351 → 340 | 15 → 6 → 4 | 40.368 / 16.657 / 15.182 | not retained |
| #282 | 9038a24e | 633 → 221 → 633 | 15 → 6 → 6 | 41.160 / 21.113 / 17.967 | not retained |
| #319 | 07bd0a1b | 632 → 632 → 632 | 15 → 15 → 15 | 34.847 / 13.686 / 16.828 | not retained |
| #314 | c16500c9 | 627 → 627 → 367 | 15 → 13 → 4 | 31.749 / 24.841 / 28.371¹ | 3.968 |
| #308 | 0440b9d7 | 619 → 352 → 333 | 15 → 6 → 4 | 34.639 / 21.338 / 22.071 | 4.700 |
| #296 | 1a4619df | 600 → 600 → 600 | 15 → 15 → 13 | 38.914 / 19.803 / 17.900 | 3.513 |
| #303 | d725a402 | 607 → 607 → 607 | 15 → 6 → 6 | 34.070 / 21.087 / 12.568 | 2.550 |

¹ #314 cold analysis was run under `cProfile`; profiler overhead makes it unsuitable for a speedup comparison. All round-two timings used one replay worker on a shared host, not an isolated performance environment. The cold-analysis target of 10 seconds was not reached.

File counts are tracked `test_*.py` files minus whole-file historical collection blockers, not actual collected parametrized cases. Job counts use the original workflow's explicit three-shard model: four fixed jobs, full current shards/coverage, locking, package and review. They are not integrated hosted job totals. File/node distinctions are represented separately in the JSON; actual collected-node counts are `null`, not inferred from file inventories. The resumed four cases have zero explicit node selectors; that does not mean zero tests.

The first four completed round-two cases were recovered from the legacy runner's stdout without rerunning them. Their millisecond-rounded cold times, file/job counts and identities are preserved. Detailed target lists and warm durations were not written by that runner and cannot be recovered from the output. The legacy runner prints a completed case only after cold/warm plan equality succeeds. The remaining four cases retain complete plans, reasons, stage timings and equality evidence in the checkpoint.

Workflow-control changes retain full regression for #319. `MANIFEST.in` retains full regression and packaging/review coverage for #296. The migration/research JSON blanket full reasons are removed for #315/#314. #282 and #303 still reach all eligible files despite not requiring full current execution; their broad actual/static consumer closure remains visible rather than being relabeled as a precision success.

## Replay bottleneck and recovery

The interrupted replay was CPU-bound rather than blocked in Git: at the diagnostic snapshot it had approximately 316 CPU seconds over 335 elapsed seconds, with no child process. It repeatedly ran the unchanged original and first-round analyzers and persisted nothing until all eight cases finished. Four completed cases were captured before stopping it.

The revised replay:

- reuses the committed original/round-one summaries with identity and counting-model checks;
- emits inventory, cold/warm, graph, and Git subprocess stage timings;
- atomically saves every completed case and resumes only missing cases;
- supports one or two independent worker processes, defaulting to one;
- requires a single worker for a profile and labels concurrent runs as accuracy evidence, not serial performance measurements.

Only one worker was used because another validation workload held the exclusive performance window. No parallel business tests or remote CI were started.

The single #314 profile recorded 68.37 million calls in 28.358 seconds: dependency graphs 26.935 seconds, SourceFacts construction 11.303 seconds, AST parsing 6.277 seconds, symbolic routing 3.501 seconds, and wildcard matching 1.985 seconds (nested times overlap). All six Git subprocess calls, including blob batches, totaled 1.000 seconds. The resumed stage counter initially covered only `check_output` calls (0.442 seconds for #314); the final runner also instruments batch `subprocess.run` reads. Python graph work dominates. No isolated low-cost change accounts for the gap to 10 seconds; further analyzer optimization is deferred rather than blocking delivery.

Reproduce or resume using the same output path:

```sh
python tools/ci/replay_pr_impact.py --repository . \
  --baseline-revision f67751d25dc48d6760b3d1c290a8be2924219d91 \
  --historical-evidence docs/validation/ci-02/replay.json \
  --output replay-checkpoint.json --workers 1
```

An existing checkpoint skips completed merge-parent identities. Use a new output path for a fresh current-analyzer measurement. Historical timings remain labeled as reused measurements.

## Validation and integration

The final selector suite passed 72 tests in 34.82 seconds. Earlier combined selector/targeted execution validation passed 121 tests; trusted risk/gate validation passed 11 tests. Five replay-specific tests passed in 8.61 seconds, exercising interruption persistence, completed-case skipping, historical parent mismatch rejection, reuse of first-round rather than previous-current results, and timing of direct Git batches as well as `check_output` calls. Business regressions were not repeated for the replay-only changes.

Local pytest used the existing test environment; replay and profiling used dedicated CPython 3.13.9 Windows x64. Historical Python version strings match. Host contention is not controlled across historical and current runs.

Workflow integration consumes the unchanged selection interface and shared platform mapping. TODO: Enable Fast/Targeted subtraction only after successful same-candidate, Python/OS/architecture, dependency and thread-condition receipts establish equivalent actual execution. Static inventory overlap is insufficient; Windows Fast cannot discharge Linux-only nodes. TODO: Replace the baseline modeled job count with integrated dispatch counts when that execution-receipt contract is available.
