# CI-05: minimal CI environments and installation benchmarks

## Dependency boundaries

CI environments remain requirements-based. `py314-core.txt` and `dev.txt` preserve their existing dependency sets through smaller included files; project extras and execution locks remain unchanged.

| Environment | Required capabilities | Excluded capabilities |
| --- | --- | --- |
| `fast` | Research models, numeric/Parquet/configuration, cross-market, BaoStock test import, pytest | AkShare/PDF suppliers, scalable-compute tools, lint/coverage/build tools |
| `current`, `targeted` | Full current-test dependency capabilities, including suppliers and research execution tools | Lint, coverage, build tools |
| `locking` | NumPy, pandas, SciPy, sklearn, timezone data, PyYAML, pytest | Tree-model libraries, suppliers, Parquet, plotting, build tools |
| `package` | Pinned build, setuptools, wheel | Research/runtime/test tools |
| `package-smoke` | Research runtime, including four-model demo | pytest, coverage, suppliers, scalable-compute tools |
| `runtime-binance` | Existing minimal Binance execution requirements and pytest | Numeric/research/supplier tools |
| `runtime-alpaca` | Existing Alpaca execution lock, trading calendar, pytest | ML/research/supplier tools |
| `runtime-cloud`, `runtime-dr` | Combined execution backends and pytest | ML/research/supplier tools |

Fast genuinely executes model training and cannot be reduced to numeric-only dependencies. The package import sweep and offline four-model CLI demo remain separate wheel/sdist installation validations; the demo requires LightGBM and XGBoost. Lock acceptance imports its prediction fixtures and the eager `forward` package initializer, requiring NumPy/pandas, PyYAML and SciPy/sklearn even though its locking implementation is standard-library code. A TODO records this pre-existing coupling; CI-05 does not replace package imports with test-only workarounds.

The initial Linux 3.13 full matrix exposed two insufficient profiles through real test collection: Fast's configuration module directly imports BaoStock/requests, while Locking reaches PyYAML and statistical models through package initialization. Those dependencies were added rather than skipping the tests. Initial failed records remain distinct from corrected-profile measurements.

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

## Build and package validation

On Windows Python 3.13, building wheel and sdist with normal isolation took 44.04 seconds; using explicitly installed `ci-package` build tools and `--no-isolation` took 34.59 seconds (21.5% less). This comparison runs isolated first and controlled second, so it includes an order/warm-cache effect and is not by itself a cold-cache speedup estimate. Explicit pinned build dependencies are already needed by the minimal Package environment. Raw results: `build-windows-py313.json`.

Both resulting distribution kinds passed independent clean-environment installation, dependency checking, all-module imports, CLI help, the four-model offline demo and publication scanning. With uv and its existing local download cache, installation took 3.96 seconds for the wheel and 16.69 seconds for the sdist, including the sdist's own isolated build. Each still gets its own environment and real validation; no cached test result is reused.

## Wheelhouse experiment

On Windows Python 3.13, producing the Locking wheelhouse from an empty pip cache took 11.24 seconds. Its uncompressed transfer archive was 26.57 MB; local archive creation/restoration took 0.086/0.114 seconds. Fresh offline pip installation plus `pip check` took 23.70 seconds. Thus producer + archive + local restoration + consumer installation already costs 35.14 seconds before artifact upload/download and venv creation. This is not adopted as a shared artifact path; comparison with the measured ordinary installer hot path remains necessary. Raw measurement: `wheelhouse-windows-py313.json`.

## Validation status

The environment helper's dependency selection/cache invalidation tests pass locally on Python 3.13. Fresh isolated `runtime-binance`, `runtime-alpaca`, `runtime-cloud` and `runtime-dr` installations all pass `pip check` and their selected real execution/lifecycle/recovery modules: respectively 60, 101, 43 and 23 tests, with zero failures, errors or skips. Results are recorded in `runtime-validation-windows-py313.json`. Hosted installation, module-test, package-smoke and comparative performance measurements are in progress.

Draft PR: [325](https://github.com/Wind-Maker1001/FactorLab/pull/325). Initial hosted benchmark: [46706875207](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46706875207).
