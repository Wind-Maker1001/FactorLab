# Software and historical validation

`integration_checks.py --suite current` runs every configured offline test
except the exact 186 records in the unchanged `CI_BASELINE_FAILURE_MATRIX.csv`.
The plugin refuses selection drift. It emits a complete node inventory and
does not classify newly failing tests as historical. A relative configuration
test, a concurrency test, source integrity, CN/US, all four models, accounting,
financial refusal and exploratory isolation therefore remain current software.
The older core/cross-market/financial-gates selections remain useful targeted
checks; their overlap is not a unique-case total or exhaustive acceptance.

`--suite legacy` still runs the full original configured project with no
additional deselection, ignore option, xfail, continue-on-error or exit-code
override. Its actual historical FAIL/ERROR, collection errors, JUnit and exit
code remain observable. The two network tests retain their original offline
exclusion. The old matrix and original failure observations are not rewritten.

Use `python tools/ci/validation_v2.py --historical-only --full <historical
output> --current <verified-current output> --additional-current
<verified-other-python output> --output <new output directory>` for the Full
workflow's partitioned evidence. Omit `--historical-only` when `--full` contains
an actual complete legacy run. The comparator checks original coverage,
historical outcomes and executed inputs independently of selection; its result
is not human approval or historical certification.

Current-software validation and historical certification are separate contracts.
Replaying genuine archives or an approved append-only migration is required for
historical certification; creating replacement pins is forbidden.

## Trusted targeted subsets

Risk-selected files use the matrix and selector loaded beside the trusted CI
controller, never the candidate's copies. Every collected node outside the exact
historical subset must complete setup, call and teardown successfully. Missing
historical nodes, unexplained deselection, new failures, skipped/xfail phases and
collection errors fail the targeted check. Whole-file historical collection
blockers require byte equality with the trusted file before isolation, so changes
to such a file cannot hide newly introduced tests.

The V2 execution inventory and targeted receipt list isolated history as
`BLOCKED` with the trusted matrix digest. A targeted `PASS` describes current
software execution only, not historical certification. An entirely historical
selection can have pytest's original no-tests exit code 5; the receipt retains
that code and accepts only the exact, exhaustive historical partition with no
current nodes or execution errors. Legacy execution and its failures are unchanged.

Deployment of controller changes requires `ci-control-review` and the trusted
merge gate. Candidate controller results do not approve their own deployment.

## Configuration path contract

An explicit `repo_root` must be absolute and name an existing directory. It
controls relative config and artifact paths, including when the config itself
is absolute. From source, relative configs use the checkout containing the
loaded module, including from outside that checkout. An absolute config in a
different source checkout selects that checkout. Other absolute configs retain
the module source root as their relative artifact base. If a relative config
is called from a different source checkout, the loader rejects the ambiguous
roots and asks for an absolute config or explicit root.

In a wheel, a standalone absolute config uses its parent as the artifact base;
an absolute config inside a source checkout uses that checkout. Relative wheel
configs require an explicit absolute root. The loader never searches arbitrary
repositories for a matching filename or falls back to the process cwd. Existing
CSI500 YAML files, schemas, financial gates and backtest contracts are unchanged.
The module identifies its source root only at the canonical
`src/factorlab/config/loader.py` location. A wheel installed in an environment
inside a checkout does not inherit that checkout as its own source root.

PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED / NO LIVE MONEY

## Historical verifier prerequisites

TODO: reconcile the historical verifier loader's required `.github/workflows/market-admission.yml` with its retirement from the current checkout. At `433cd82`, this missing trusted workflow blocks the verifier setup; document archival does not restore or re-sign that trust root. Do not convert those setup errors to skips or successful certification.

The actual-7z evidence test requires `py7zr` in the test environment; absence is a failed dependency prerequisite, not a passing archive audit.

## Trusted CI boundary

The PR controller comes from the trusted base. Isolated `merge-tree --write-tree` and deterministic two-parent `commit-tree` bind event Base/Head; jobs independently reconstruct the subject. Dynamic merge refs do not select validation objects. Receipts bind subject,HEAD,base,event SHA,run ID and attempt; new PR aggregation requires all six shards from the same attempt. Actual started/completed/JUnit sets must be disjoint and exactly cover the current-node set. Missing, cancelled, failed or drifting evidence blocks acceptance.

Control changes require `ci-control-review` and designated GitHub App `FactorLab trusted merge gate` (integration5670895). Candidate workflows cannot approve their own deployment. PR execution has no write credentials; `ci-merge-publisher` publishes only the exact PR head without executing PR code. Trusted Full may save dependency-download cache; PR Fast restores only. Never cache research execution state, results or credentials. Public artifacts use reviewed diagnostic receipts rather than raw supplier/account/environment logs.

Current software PASS does not turn historical failures into PASS. Preserve frozen historical nonzero outcomes; genuine archive replay or separately authorized versioned migration is needed for historical acceptance. Synthetic controller receipts, real shard execution, trusted integration, release checks and financial admission are distinct observations.

Historical sources: [archive index](../validation/history/README.md), original `docs/ci/CI_BASELINE_AUDIT.md`, `docs/ci/CI_OPTIMIZATION_ACCEPTANCE_ZH.md`, `docs/ci/SOURCE_SCOPE_SECURITY_REVIEW.md` and `docs/migration/INDEPENDENT_CI_REPORT.md` at `433cd82`.
