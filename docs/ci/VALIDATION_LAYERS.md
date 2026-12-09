# Software and historical validation

GitHub CI workflows, trusted merge publication, risk selection and shard controls
are retired. Changes use necessary local regression, code review and actual
integration acceptance, without replacement approval gates.

Run selected tests with `python -m pytest <test paths>`. For parallel execution,
use pytest-xdist (`-n <workers> --dist=loadscope`). The local software acceptance
entrypoint remains `python tools/ci/run_checks.py --suite software --output <new directory>`.
Install pinned environments with `python tools/ci/environment.py --profile <profile> --install`.
Production acceptance, disaster recovery and P18 probes remain separate tools.

Both `software` (`runtime` is an alias) and `full` derive current domains from
`[tool.pytest.ini_options].testpaths` in `pyproject.toml`. Root-file globs are
expanded by the runner rather than passed literally to pytest. New configured
domains therefore enter local acceptance without a second directory allowlist.
Software selection retains the explicit `UPSTREAM_BOUND` and `PUBLISHED_HISTORY`
file exclusions, `HISTORY_NODES` deselections, and selected synthetic cases from
mixed historical modules. `full` selects configured domains without those
historical exclusions; `tests/validation` remains explicitly selected separately.
Neither suite overrides pytest's default `not network` marker filter. Network
integration acceptance needs separate explicit authorization and invocation.
A software receipt describes its recorded targets, not unselected historical or
network cases; old receipts retain their original target scope.

Current-software validation and historical certification are separate contracts.
Replaying genuine archives or an approved append-only migration is required for
historical certification; creating replacement pins is forbidden. The original
`CI_BASELINE_FAILURE_MATRIX.csv` and CI timing, replay and shard-control records
are in the [retired CI archive](../validation/history/README.md#retired-ci).

Choose local tests according to the changed behavior. Packaging covers builds,
isolated installation, imports, the CLI and the offline demo. Research tests
cover factors, models, walk-forward, statistics, portfolios and accounting.
Use cross-market tests for adapters and scenario isolation, and financial gate
tests for data qualification and consumer refusals. Incremental results apply
to the tested behavior. V1 retains its fixed scope and authorization.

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

The historical verifier requires the original trusted
`.github/workflows/market-admission.yml`. Its absence at `433cd82` blocks
verifier setup. Record the outcome as blocked until the genuine prerequisites
are available.

The actual-7z evidence test requires `py7zr` in the test environment; absence is a failed dependency prerequisite, not a passing archive audit.

Current software PASS does not turn historical failures into PASS. Preserve
frozen historical nonzero outcomes; genuine archive replay or separately
authorized versioned migration is needed for historical acceptance.

Historical sources: [archive index](../validation/history/README.md), original `docs/ci/CI_BASELINE_AUDIT.md`, `docs/ci/CI_OPTIMIZATION_ACCEPTANCE_ZH.md`, `docs/ci/SOURCE_SCOPE_SECURITY_REVIEW.md` and `docs/migration/INDEPENDENT_CI_REPORT.md` at `433cd82`.
