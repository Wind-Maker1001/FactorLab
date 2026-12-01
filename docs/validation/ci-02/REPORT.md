# CI-02 — Runtime impact selection

Baseline: `f67751d25dc48d6760b3d1c290a8be2924219d91`.

## Replay baseline

The original analyzer was replayed against the original merge-parent pairs, rather than synthetic changes or today's checkout. Counts below are risk reasons, not executed tests.

| PR | Merge | Current | Locking | Package | Review | Analysis seconds |
|---|---|---:|---:|---:|---:|---:|
| #315 | a08b5b1a | 8035 | 7999 | 872 | 872 | 43.791 |
| #322 | f67751d2 | 4230 | 4212 | 414 | 414 | 40.460 |
| #282 | 9038a24e | 437 | 435 | 63 | 63 | 41.518 |
| #319 | 07bd0a1b | 35 | 35 | 3 | 3 | 40.736 |
| #314 | c16500c9 | 9010 | 8974 | 896 | 896 | 40.619 |
| #308 | 0440b9d7 | 10915 | 10871 | 1014 | 1014 | 39.580 |
| #296 | 1a4619df | 153741 | 152916 | 21648 | 21648 | 43.720 |
| #303 | d725a402 | 6555 | 6525 | 728 | 728 | 37.953 |

The #315 replay reproduces the reported 8035/7999/872/872 amplification exactly.

## Runtime dependency selection

Runtime read/execute sinks now replace arbitrary string/basename/substring references. Before/after graphs are unioned before traversal. Ordinary documentation, log text and write-only report destinations do not create input edges. Git blob reads, syntax and path-dependent facts are reused within a trusted analyzer process. Targeted selection can represent test nodes and environment-specific capability targets.

Trusted targeted executor regression: 48 tests passed, including actual parametrized-node execution, environment binding, and rejection of full rows misrouted to the targeted executor.

Direct selector regression: 61 tests passed after indexed sink routing, named compiled-source handling, bounded import-name adapter propagation, and mandatory POSIX execution for full plans, including reader defaults, callable reexports, `joinpath`, keyword input paths, cross-directory dynamic module arguments, and same-file test callers. The preceding combined run passed 111 tests and exposed two dynamic-loader fixtures that imported but never called their loader; those fixtures now exercise actual calls and pass.

Full regression rows retain Windows x64 on Python 3.13 and 3.14. Empty targets on a full row mean the complete non-historical inventory, not zero execution. The targeted executor rejects a full row so a dispatch error cannot turn that requirement into an empty successful run. Linux/ARM capability rows are targeted acceptance environments, not additional full-regression requirements. Full plans require Ubuntu 3.13 x64 execution of the two POSIX mailbox nodes whenever their file exists in the trusted base or candidate, independently of changed-path consumers. Deleting an existing file cannot remove that requirement; if neither tree has introduced the feature, no such row is required. Lock acceptance uses Python 3.13 to match its existing execution environment.

The dependency graph reaches `tests/research/test_grid_batch_dynamic.py` from all ten capacity entrypoints: trading storage/control/paper, Grid strategy/execution, funding adaptation, and grid simulation paper/native/inputs/kernel. Selecting that file preserves all three original 2004-point capacity profiles (`C`, `ATR`, `B`); no duplicate manual dependency edges are needed.

Workflow consumer integration: PR #326, commit `85cd2314`. Cross-module validation passed: 22 workflow-plan tests and direct environment-target checks cover Windows full rows alongside Linux x64 node targets and ARM parameterized-node targets. Full rows are rejected by the targeted executor. These are dispatch contracts, not hosted execution or additional business-test results.

An intermediate same-Python replay exposed a cold-analysis regression: the first four cases took 100–131 seconds versus 29–36 seconds for the original analyzer. That run was stopped rather than treated as final evidence. Redundant eager helper-body traversal has been removed in favor of the existing symbolic call-routing machinery. Profiling then identified approximately 4.88 million recursive routing calls; routing now follows only functions that can reach parameterized read/execute sinks, with per-owner call/read indexes. Named literal source passed through `compile` is parsed statically rather than treated as unrestricted execution.

The revised Alpaca replay measured 20.124 seconds cold and 5.179 seconds with process-local cache reuse, with identical plans. A dependency-chain trace identifies remaining conservative research selection through unresolved executable-source loaders, rather than basename/string matching. Unresolved loader inputs are not bounded by the loader's physical directory. Import-name adapters retain their declared mapping and parameter fallback instead of becoming wholly unknown loaders.

## Same-interpreter replay

Exact merge/base/head identities and reason counts are in `replay.json`. Reproduce with Python 3.13:

```sh
python tools/ci/replay_pr_impact.py --repository . --baseline-revision f67751d25dc48d6760b3d1c290a8be2924219d91 --output replay.json
```

| PR | Main-workflow modeled jobs | Selected files | Cold seconds, before → after | Reused seconds |
|---|---|---|---|---:|
| #315 | 15 → 13 | 626 → 626 | 39.049 → 20.665 | 4.940 |
| #322 | 15 → 6 | 635 → 351 | 40.368 → 16.657 | 2.937 |
| #282 | 15 → 6 | 633 → 221 | 41.160 → 21.113 | 3.476 |
| #319 | 15 → 15 | 632 → 632 | 34.847 → 13.686 | 4.202 |
| #314 | 15 → 13 | 627 → 627 | 31.749 → 24.841 | 4.780 |
| #308 | 15 → 6 | 619 → 352 | 34.639 → 21.338 | 6.940 |
| #296 | 15 → 15 | 600 → 600 | 38.914 → 19.803 | 4.899 |
| #303 | 15 → 6 | 607 → 607 | 34.070 → 21.087 | 6.238 |

The replay snapshot precedes the mandatory Linux POSIX-row addition; its cold/warm timings measure dependency analysis, not that subsequent dispatch rule. Jobs model the baseline main workflow with three shards per Python, not hosted execution or specialized-workflow totals. Files are tracked test files minus whole-file historical blockers, not collected cases. Whole-file historical blockers are excluded from both baseline and targeted file counts; selection of such a file does not count as execution. Reused plans equal cold plans.

Four historical PRs no longer require full current execution. P16-01 retains full regression because two migration transition JSON files have no proven test consumer; the research configuration PR retains it for two configuration inputs. Workflow control changes and MANIFEST changes retain their required full coverage. Unresolved executable-source loaders still conservatively connect providers across domains: the replay demonstrates reduced amplification, not minimum possible selection for those cases.

The shared platform applicability mapping comes from PR #327, commit `131a2cc0`; the selector imports its stdlib-only contract rather than maintaining duplicate POSIX node constants.

Platform-evidence integration retains node-aware applicability and V3 execution evidence from the shared platform contract. The first-round combined targeted-runner and workflow-gate regression passed all 68 tests, including actual subprocess execution and exact platform exclusions.

## Executable-source and input audit

The second round distinguishes executable provenance from an unresolved loader's existence. An unresolved loader no longer creates an edge from every tracked Python file. Actual imported-call arguments, parameter/default bindings, literal source, and file-source paths still create edges; unknown arguments at an actual call retain their open scope. Loader-directory location is not a plugin boundary.

The audited sources fall into these contracts:

- User/release code: `strategies/custom.py` reads the configured strategy file; `signal_runtime.py` loads the selected private signal package; Binance `strategy_worker.py` loads the verified release manifest entrypoint. These inputs can be outside the loader directory.
- Current verified files: preservation/research security scripts load pinned checker bytes; fixture-equivalence checks load the specified test source; migration evidence tests load their frozen verifier; Alpaca/Binance preparation tests load their tools and generated release; current execution and lock probes load named sibling/control files.
- Historical sources: research boundary, preflight and benchmark tools load specified Git revision/path pairs or retained external snapshots. Their unresolved historical bytes do not imply that every current repository module is executed.
- Generated/AST sources: migration admission tests extract functions from the imported runtime probe; model equivalence uses literal frozen callers; signal/Colab tests use generated test sources; stochastic baseline extracts an inspected function; security tests execute selected workflow scalars. Imported constants and AST transformations retain their source module provenance.
- Package-wide loading: `tools/migration/installed_smoke.py` deliberately imports the installed `factorlab` distribution. Its explicit provider scope includes `src/factorlab/`, not repository tools or tests.

Transition-file constants and literal pytest parameter rows now bind real read sinks. In particular, recovery tests reading imported transition paths select those exact input files, rather than relying on a filename association. Runtime migration qualification consumes `source_pairs`, package identity and closure restrictions; these operational identity checks remain inputs. A serialized file without an executable/configuration consumer no longer independently forces current, locking, packaging or manual-review acceptance.

Research specifications are not interchangeable with runtime configuration. `p16_liquidity_carry.freeze(protocol_path)` reads its supplied protocol and `original_config`; textual links in specifications do not constitute executable edges. Temporary-protocol behavioral tests do not by themselves prove that a tracked protocol is consumed.

Local second-round validation: 121 selector/targeted-executor tests passed in 121.95 seconds before the final four provenance regressions; the expanded selector suite passed all 67 tests in 34.15 seconds. The dedicated Python 3.13 runtime has no pytest installation, so these local pytest runs used the existing test environment; historical analyzer timings use the dedicated Python 3.13 interpreter.

The three audited strategy report writers (`dual_ma_cli`, `exploratory_real`, `real_comparison`) emit package source-hash inventories as report metadata. Their specific `source_sha256` comprehensions and `dual_ma_cli.code_hashes` assignment no longer imply execution of every enumerated business module. Actual source reads in operational hash comparisons remain dependency sinks. This adapter is restricted to the audited report expressions, not all hashing or enumeration.

A standalone tool without a directory-domain contract falls back to the tests of its actual imported package contracts before full regression. This resolves the #282 `tools/p11_02_input_evidence.py` unclassified-code fallback; the evidence collector imports Alpaca market-data and frozen-strategy contracts rather than an unbounded cross-domain runtime.

TODO: Fast/Targeted execution de-duplication requires successful same-candidate, Python/OS/architecture, dependency and thread-condition evidence. Workflow integration has not enabled subtraction while the collection/condition receipts are incomplete. Windows Fast cannot discharge Linux-only node requirements.

TODO: Replace the baseline workflow job model with the integrated dispatch model once its execution-receipt contract is available. Historical file counts and explicit node target counts are not actual parametrized pytest collection counts.
