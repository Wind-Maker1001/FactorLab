# CI-05: minimal CI environments and installation benchmarks

## Dependency boundaries

CI environments remain requirements-based. `py314-core.txt` and `dev.txt` preserve their existing dependency sets through smaller included files; project extras and execution locks remain unchanged.

| Environment | Required capabilities | Excluded capabilities |
| --- | --- | --- |
| `fast` | Research models, numeric/Parquet/configuration, cross-market, pytest | Suppliers, scalable-compute tools, lint/coverage/build tools |
| `current`, `targeted` | Full current-test dependency capabilities, including suppliers and research execution tools | Lint, coverage, build tools |
| `locking` | NumPy, pandas, timezone data, pytest | ML/research models, suppliers, Parquet, build tools |
| `package` | Pinned build, setuptools, wheel | Research/runtime/test tools |
| `package-smoke` | Research runtime, including four-model demo | pytest, coverage, suppliers, scalable-compute tools |
| `runtime-binance` | Existing minimal Binance execution requirements and pytest | Numeric/research/supplier tools |
| `runtime-alpaca` | Existing Alpaca execution lock, trading calendar, pytest | ML/research/supplier tools |
| `runtime-cloud`, `runtime-dr` | Combined execution backends and pytest | ML/research/supplier tools |

Fast genuinely executes model training and cannot be reduced to numeric-only dependencies. The package import sweep and offline four-model CLI demo remain separate wheel/sdist installation validations; the demo requires LightGBM and XGBoost. Lock acceptance imports its prediction fixtures, requiring NumPy/pandas even though its locking implementation is standard-library code.

`targeted` deliberately uses `current` until a trusted test selection can establish a narrower complete dependency set. No test is deselected to make a profile installable. Runtime profiles are CI test environments, not modifications to deployed execution environments.

## Baseline

Measured source: scheduled full validation [46430592487](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46430592487), commit `3b4472a5e4e9c3985dcadaa0f035521d44c4b7ac`, 2026-11-30.

- Windows Current dependency installation: 89–160 seconds, followed by 8–12 seconds installing/checking the project.
- Lock acceptance dependency installation: Windows 74 seconds; Linux 51 seconds.
- Package main environment: Windows 91 seconds, before isolated wheel/sdist validation environments.
- Cache inventory observed on 2026-12-02: five main-scoped entries, approximately 295–825 MB each. Current-style pip caches are about 387 MB; the Linux setup-python cache is about 825 MB.
- Current Windows 3.13 shard 0 missed its exact cache key and downloaded its dependencies again. PR Extended Current, Locking and Package have no explicit cache restore; Fast/Targeted restore only.

## Cache and installation interface

`python tools/ci/environment.py --profile locking --installer uv --github-output "$GITHUB_OUTPUT"` emits `cache-key` and `cache-path` without installing. After a cache restore, repeat with `--install`. `--python` selects the target interpreter; its actual OS, architecture and Python minor version determine the key. `--uv` selects a pinned installer executable.

Keys hash the selected requirements and all transitive `-r`/`-c` inputs, not every unrelated environment file or the entire package metadata. Installer, OS, architecture and Python minor version are separated. Cached contents are downloaded distributions, never virtual environments or previous test results.

Candidate PR jobs must use `actions/cache/restore` only. Main-scoped writes must remain in the existing trusted full-validation producer after successful validation. A cache miss follows the same normal online install path. Production workflow wiring belongs to CI-06; this change adds an isolated benchmark workflow, not a replacement PR/full workflow.

## Measurement protocol

`tools/ci/benchmark_environment.py` compares pip and uv with independent initially empty caches. Each cold/hot measurement creates a fresh pip-seeded venv, installs requirements, runs `pip check`, records installed distributions and disk usage, and deletes the venv. Hot measurements reuse only the installer's populated download cache. Preparation time includes venv creation, dependency installation and compatibility checking; tests are timed separately. Download-cache restoration and installer bootstrap are reported separately, not hidden inside install timings.

The hosted benchmark matrix covers Windows/Linux with Python 3.13/3.14. Raw records and actual module-test JUnit/logs are uploaded together per runner. Performance results and build/cache experiments will be added after those executions finish.

## Validation status

The environment helper's dependency selection/cache invalidation tests pass locally on Python 3.13. Fresh isolated `runtime-binance`, `runtime-alpaca`, `runtime-cloud` and `runtime-dr` installations all pass `pip check` and their selected real execution/lifecycle/recovery modules: respectively 60, 101, 43 and 23 tests, with zero failures, errors or skips. Results are recorded in `runtime-validation-windows-py313.json`. Hosted installation, module-test, package-smoke and comparative performance measurements are in progress.

Draft PR: [325](https://github.com/Wind-Maker1001/FactorLab/pull/325). Initial hosted benchmark: [46706875207](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46706875207).
