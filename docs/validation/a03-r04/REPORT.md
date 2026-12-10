# A03-R04 default offline suite remediation

Baseline: `17b5133206ae5f8faab80544da85ebce491c253c`.

AUDIT-03 collected 14,399 entries, deselected five and selected 14,394 nodes. Its 14,395 JUnit executions recorded 14,270 passed, 85 failed, five errors and 35 skipped. Selected nodes and JUnit executions are separate counting conventions; the original audit evidence is unchanged.

## Dataset Registry example (AUDIT03-F005)

The shipped example omitted the mandatory `DiscoveryConfig` argument to `generate_candidates`. It now supplies the synthetic development interval `2051-01-02` through `2051-06-30` and seed 17. Candidate selection, Registry registration, snapshot freezing and DatasetBuilder responsibilities are unchanged.

All 67 Dataset Registry tests passed. Two complete example executions each produced 1,710 dataset rows, identical dataset and snapshot identity hashes, and identical complete model result dictionaries. Each of the four models produced 690 prediction rows across two train-only folds with a nonzero discovered-feature contribution.

Reproduce with `python -m pytest tests/research/test_dataset_registry_v2.py -q` and two executions of `python -m examples.research.dataset_registry_v2_demo --output <fresh-directory>`, comparing dataset/snapshot identities and model results rather than elapsed-time measurements.

## Original-node closure

`test-triage.json` retains all 90 original identities and original root-cause observations. Final dispositions are 23 product-fix nodes, 50 corrected-test-contract nodes, ten environment-completion nodes and seven external A03-R01 turnover nodes. Every non-environment R04 node has a matching successful original-node JUnit record. `targeted-results.json` preserves portable per-node results extracted from the named XML artifacts, including unsuccessful intermediate runs when cited. Per-node reproduction commands are in the ledger. These targeted batches overlap and must not be summed as unique coverage.

### Worker isolation and runtime transitions

Failure receipts established that numerical libraries were initializing after the worker installed its audit guard. The existing preimport detector now recognizes the actual deployed research/factor/runtime imports and initializes the required SciPy optimization path before isolation. Separately, importing `alpha_discovery` scoring functions previously imported publication-only `automatic.write_json`, pulling in the model stack and scikit-learn. Scikit-learn then attempted `os.putenv('KMP_DUPLICATE_LIB_OK', 'True')` inside isolation. The six publication functions now import their writer locally, avoiding this unrelated initialization on scoring import.

Denied operations retain diagnostic receipts identifying event, resource, process, working directory, arguments and existing allowed roots. No filesystem root or prohibited operation was allowed. The handoff/package/supplier batch passed 28 tests; the runtime-transition and research-to-execution batch passed six, and the five composed-prediction cases passed after the factor import correction. All three original SWITCHING nodes passed without a sleep, timeout extension or execution-state change. The evidence supports import initialization as the cause, not a race diagnosis.

### Historical migration fixtures

The isolated interpreter fixtures placed dependencies in a sibling directory outside their allowed interpreter prefix. Dependencies are now hardlinked into each interpreter's own site-packages, retaining the guard policy.

Eight further failures came from treating evolving checkout source as the exact historical source admitted by migration policy. Fixtures now pin the corresponding historical software revisions. The idle-receive revision's AST matches the expected receive/event-storage transformation exactly; imported recovery computation still changes identity, and economic upgrades still require a new package binding. No production audited hash was added. The complete migration file passed **90 tests**.

### Explicit inputs, recovery and admission

Maintenance orchestration doubles previously emitted artifacts and success state without mandatory immutable Runner recovery receipts. They now supply synthetic installed-build metadata and invoke the real installed-commit comparison, source identity, task identity, start and finish receipt machinery. The Ridge interruption/recovery cases passed. All seven model lifecycle/delivery tests passed after binding feature availability and training/inference clocks explicitly. The installed-commit mismatch rejection remains covered; the build-provenance/comparison batch passed 22 tests after installing the declared wheel build dependency.

Other fixture corrections supply required DiscoveryConfig dates/seeds, explicit baseline configuration and rules, supported market/instrument identities, the supplier's complete frozen three-symbol universe, and a future event relative to the fixture interval. The frozen factor identity/discovery batch passed 51 tests. Historical identity computation is retained while adapting its obsolete execution default.

HTTP and training doubles patch the current defining modules. Order uncertainty doubles accept the current read callback, and manually constructed hosts initialize their existing completed-bar field cache. Dividend fixtures provide the unique official announcement associating pre-ex-date ownership with the payable receipt; all eight portfolio/dynamic-capital tests passed without changing entitlement, cash allocation or recovery behavior.

Cross-volume relative-path fixtures place test inputs on the checkout volume while retaining real repository provenance and alternate-working-directory assertions. Console tests use independent synthetic files rather than removed historical research artifacts. Funding tests retain exact observation comparisons and explicitly verify the nullable rate-type field. Factor sign, diagnostic pointers and rejection wording follow the current contracts. Comparison reloads execution inputs and correctly refuses unqualified market data; sealed predictions do not grant admission. The contract/safety batch passed 321 tests.

### Declared environment dependencies

`py7zr==1.1.4` is already declared in `requirements/ci-research-tools.txt`, included by `requirements/dev.txt`; its original node passed after installation. `linearmodels` is declared in the research-econometrics extra. The nine successful installed-state nodes reuse AUDIT-03 REPORT lines 29 and 85. The full test environment also needed the already-declared supplier dependencies and `wheel==0.45.1` for supplier fixtures and no-isolation wheel builds. No dependency declaration or minimal production execution dependency changed, and no dependency test was made optional.

## Verification environment and integration boundary

Targeted runs used Windows, Python 3.14 and the isolated full test environment, with `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1` and `MKL_NUM_THREADS=1`. XML artifact basenames in the ledger identify the retained local run receipts; portable node outcomes are included alongside this report.

The seven turnover nodes remain explicitly `external_task_pending` for A03-R01 merged verification. A03-R02 owns calendar HAC and A03-R03 owns Alpaca recovery performance. After A03-R01 through A03-R04 merge, run the default offline software suite once with two workers, loadscope scheduling and single-threaded BLAS, preserving selected-node and JUnit counts separately. This report establishes targeted R04 closure, not a pre-merge full-suite result.
