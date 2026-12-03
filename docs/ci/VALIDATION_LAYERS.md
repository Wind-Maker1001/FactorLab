# Software and historical validation

GitHub CI workflows, trusted merge publication, risk selection and shard controls
are retired. Changes use necessary local regression, code review and actual
integration acceptance, without replacement approval gates.

Run selected tests with `python -m pytest <test paths>`. For parallel execution,
use pytest-xdist (`-n <workers> --dist=loadscope`). The local software acceptance
entrypoint remains `python tools/ci/run_checks.py --suite software --output <new directory>`.
Install pinned environments with `python tools/ci/environment.py --profile <profile> --install`.
Production acceptance, disaster recovery and P18 probes remain separate tools.

Current-software validation and historical certification are separate contracts.
Replaying genuine archives or an approved append-only migration is required for
historical certification; creating replacement pins is forbidden. Historical
failures and `CI_BASELINE_FAILURE_MATRIX.csv` remain unchanged.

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

Current software PASS does not turn historical failures into PASS. Preserve
frozen historical nonzero outcomes; genuine archive replay or separately
authorized versioned migration is needed for historical acceptance.

Historical sources: [archive index](../validation/history/README.md), original `docs/ci/CI_BASELINE_AUDIT.md`, `docs/ci/CI_OPTIMIZATION_ACCEPTANCE_ZH.md`, `docs/ci/SOURCE_SCOPE_SECURITY_REVIEW.md` and `docs/migration/INDEPENDENT_CI_REPORT.md` at `433cd82`.
