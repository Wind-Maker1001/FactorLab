# CI-05: minimal CI environments and installation benchmarks

## Dependency boundaries

CI environments remain requirements-based. `py314-core.txt` and `dev.txt` preserve their existing dependency sets through smaller included files; project extras and execution locks remain unchanged.

| Environment | Required capabilities | Excluded capabilities |
| --- | --- | --- |
| `fast` | Research models, numeric/Parquet/configuration, cross-market, BaoStock test import, pytest | AkShare/PDF suppliers, scalable-compute tools, lint/coverage/build tools |
| `current`, `targeted` | Full current-test dependency capabilities, including suppliers, research execution tools and setuptools package discovery | Lint, coverage, build frontend and wheel tools |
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

## Production integration contract

Install `uv==0.9.5` into the pip-equipped job interpreter, then install the selected profile:

```sh
python -m pip install uv==0.9.5
python tools/ci/environment.py --profile current --installer uv --install
```

Use `fast`, `current`, `targeted`, `locking` or `package` for the corresponding validation job. The helper defaults to the invoking interpreter and `uv` on PATH; `--python` and `--uv` select explicit executables. Existing `pip freeze` and `pip check` consumers still require pip. Default to cold installation rather than archive restoration; cache metadata generation is unnecessary when no cache is restored.

After installing `package`, build with `python -m build --no-isolation`. Pass the uv executable through the existing `packaging_ci.py --uv` interface for independent wheel/sdist installation validation; retain the sdist consumer's internal isolated build. Remove duplicate outer distribution inspection only when the existing inner inspection still runs. Preserve the production executor's checkout-local pytest temporary directory: the relative-path fixture requires temporary files and checkout on the same filesystem on Windows.

## Measurement protocol

`tools/ci/benchmark_environment.py` compares pip and uv with independent initially empty caches. Each cold/hot measurement creates a fresh pip-seeded venv, installs requirements, runs `pip check`, records installed distributions and disk usage, and deletes the venv. Hot measurements reuse only the installer's populated download cache. Preparation time includes venv creation, dependency installation and compatibility checking; tests are timed separately. Download-cache restoration and installer bootstrap are reported separately, not hidden inside install timings. In corrected hosted run `46709137410`, the uv bootstrap step takes seven seconds on each Windows runner and three seconds on each Linux runner (GitHub step timestamp resolution). Adding that one-time cost to the initial same-environment cold uv measurements still reduces preparation relative to cold pip by 55.5–73.0% across the four combinations; these figures exclude checkout and interpreter setup, which both installer paths require.

The hosted benchmark matrix covers Windows/Linux with Python 3.13/3.14. Raw records and actual module-test JUnit/logs are uploaded together per runner. Completed measurements below retain failed test outcomes as failures, independently of successful installation timings.

## Initial hosted installer measurements

Linux Python 3.13, run `46706875207`, seconds including venv creation, dependency installation and `pip check`:

| Environment | pip cold | pip hot | uv cold | uv hot |
| --- | ---: | ---: | ---: | ---: |
| Complete original dependency set | 50.71 | 35.18 | 10.69 | 2.59 |
| Current without lint/coverage/build | 43.89 | 34.57 | 10.93 | 2.89 |
| Package build tools | 3.41 | 3.19 | 2.20 | 2.13 |

The same initial run measured the following complete-environment paths across all four runner combinations:

| Runner / Python | pip cold | pip hot | uv cold | uv hot |
| --- | ---: | ---: | ---: | ---: |
| Windows / 3.13 | 61.60 | 52.44 | 19.93 | 6.79 |
| Windows / 3.14 | 51.46 | 47.43 | 15.92 | 5.81 |
| Linux / 3.13 | 50.71 | 35.18 | 10.69 | 2.59 |
| Linux / 3.14 | 54.86 | 48.30 | 13.66 | 3.72 |

Thus uv cold preparation reduces the same full dependency baseline by 67.6–78.9%, without requiring any cache restore. These are environment-preparation measurements, not whole-workflow speedups. Complete/Current installs and their selected real module tests pass. The original Fast/Locking profiles failed real test collection and their timings are not used as acceptable-environment results. Download-cache restoration, archive transfer and uv bootstrap are excluded from this table. Linux cold uv is already fast enough that restoring a large archive may erase its cache benefit; cache adoption awaits the archive experiment rather than assuming every hit is useful.

## Corrected hosted Linux Python 3.13

Run `46709137410` completes successfully for Linux 3.13, including actual Fast, representative Current, runtime and isolated package validation.

| Environment | pip cold | pip hot | uv cold | uv hot |
| --- | ---: | ---: | ---: | ---: |
| Complete original dependency set | 50.15 | 35.54 | 11.71 | 2.62 |
| Fast | 32.02 | 24.52 | 6.86 | 2.21 |
| Current | 50.21 | 35.63 | 10.76 | 2.60 |
| Locking | 16.40 | 14.99 | 3.18 | 2.23 |
| Package build tools | 3.49 | 3.43 | 2.27 | 2.17 |

Fast collects 1,154 tests with zero errors/failures; its six skips are native Windows handle tests, also skipped in the full-environment Locking baseline on Linux. Current's representative integration/security set passes 596 tests without skips. Binance/Alpaca/cloud/DR profiles pass 60/101/44/24 tests without skips. These representative Current checks do not replace the existing exhaustive candidate Current shards.

Linux archive costs reject wholesale uv cache restoration: Current's archive is 1.888 GB with 31.90-second local restoration, versus 10.76-second cold preparation; Fast is 1.500 GB with 17.73-second restoration versus 6.86-second cold preparation. Locking restoration is 4.98 seconds versus 3.18-second cold preparation. Package gains only 0.10 seconds from a warm cache before its 0.31-second restoration. All these paths favor cold uv installation even before network transfer is counted. Raw evidence: `corrected-linux-py313.json`.

Both Linux distribution installations pass all-module import, CLI/demo and publication/archive-attack validation. Standard/controlled build times are 6.12/4.06 seconds, with the same execution-order qualification as the Windows experiment.

## Completed corrected four-platform matrix

Run [46709137410](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46709137410), seconds:

| Runner / Python | Environment | pip cold | pip hot | uv cold | uv hot |
| --- | --- | ---: | ---: | ---: | ---: |
| Windows / 3.13 | Full | 64.42 | 53.01 | 18.19 | 6.31 |
| Windows / 3.13 | Fast | 36.66 | 32.17 | 7.70 | 4.19 |
| Windows / 3.13 | Current | 61.27 | 50.77 | 17.17 | 6.81 |
| Windows / 3.13 | Locking | 25.56 | 23.21 | 5.94 | 4.07 |
| Windows / 3.13 | Package | 5.84 | 5.28 | 3.78 | 3.39 |
| Windows / 3.14 | Full | 59.56 | 45.75 | 15.97 | 5.99 |
| Windows / 3.14 | Fast | 30.62 | 26.50 | 6.64 | 3.94 |
| Windows / 3.14 | Current | 51.96 | 42.15 | 15.67 | 5.62 |
| Windows / 3.14 | Locking | 20.77 | 19.13 | 5.13 | 3.58 |
| Windows / 3.14 | Package | 4.96 | 4.66 | 3.45 | 3.13 |
| Linux / 3.14 | Full | 58.34 | 48.63 | 13.48 | 3.99 |
| Linux / 3.14 | Fast | 39.26 | 33.56 | 9.46 | 3.26 |
| Linux / 3.14 | Current | 54.71 | 46.14 | 13.27 | 3.71 |
| Linux / 3.14 | Locking | 22.70 | 21.59 | 4.36 | 3.23 |
| Linux / 3.14 | Package | 4.97 | 4.74 | 3.30 | 3.17 |

Linux 3.13 is tabulated above. All installs and `pip check` executions pass. All four combinations pass representative Current (595 Windows / 596 Linux tests), Locking (18 tests; six native Windows cases skipped only on Linux), runtime suites and both isolated distribution validations. Linux Fast passes 1,154 collected tests with the same six native skips. Windows Fast has one failure under both installers: `test_relative_import_paths_use_repository_root_from_another_cwd` calls `os.path.relpath` between the runner's `C:` temporary directory and `D:` checkout. It is not a missing dependency. The benchmark now places pytest temporary files on the checkout filesystem; a focused hosted follow-up reruns Fast and the final Current definition without repeating expensive cache archives. The run as a whole is therefore not reported as passing.

Counting each runner's measured uv bootstrap, corrected Full cold preparation improves by 60.8–71.8% against pip cold. Every measured uv hot preparation is below seven seconds before archive restoration; cold uv plus bootstrap remains below 26 seconds. This meets the environment-preparation targets without restoring the large cache. Current timings here precede its added setuptools dependency; the focused follow-up measures the final definition.

Across all four runners, every uv profile's hot preparation plus local archive restoration exceeds its cold preparation. Current uv archives range from 432–1,889 MB and restore in 23.40–36.18 seconds; its cold preparation is only 10.76–17.17 seconds. Windows Package restoration saves no time even for its small archive. These measurements reject wholesale cache restoration, not the possibility of a future targeted cache with measured positive end-to-end return.

Controlled versus isolated build times are 11.23/15.52 seconds on Windows 3.13, 11.48/13.52 on Windows 3.14 and 5.14/7.03 on Linux 3.14. Both resulting distribution kinds pass independent installed validation on all runners. Build-order/cache qualifications still apply. Additional raw records are `ci05-*-corrected.json`; Linux 3.13 retains `corrected-linux-py313.json`.

## Corrected Windows measurements and cache decision

Windows Python 3.13, fresh environments; all installations, dependency checks and the Locking module tests pass:

| Environment | pip cold | pip hot | uv cold | uv hot |
| --- | ---: | ---: | ---: | ---: |
| Locking | 53.04 | 52.73 | 22.80 | 10.15 |
| Package build tools | 14.52 | 11.78 | 9.36 | 7.77 |

Local gzip-level-1 cache archives show why caching must be conditional:

| Environment / installer | Archive MB | Save seconds | Restore seconds | Hot preparation + restore |
| --- | ---: | ---: | ---: | ---: |
| Locking / pip | 74.83 | 2.54 | 1.63 | 54.36 |
| Locking / uv | 85.14 | 14.10 | 30.26 | 40.41 |
| Package / pip | 1.68 | 0.11 | 0.38 | 12.16 |
| Package / uv | 1.83 | 0.76 | 2.07 | 9.84 |

These are local archive costs, not GitHub zstd cache/network measurements. Even without network transfer, restoring Locking's expanded uv cache loses against its 22.80-second cold install. Package uv restoration also loses against cold installation. **Do not enable those archive restores on this evidence.** Prefer uv cold installation for these small profiles; the helper still exposes keys for profiles/platforms where end-to-end restoration proves beneficial. Compared with pip cold installation of the same sufficient Locking environment, uv cold reduces preparation by 57.0%; Package's smaller environment has less installer overhead to remove. Raw records: `corrected-windows-py313.json`.

## Build and package validation

On Windows Python 3.13, building wheel and sdist with normal isolation took 44.04 seconds; using explicitly installed `ci-package` build tools and `--no-isolation` took 34.59 seconds (21.5% less). This comparison runs isolated first and controlled second, so it includes an order/warm-cache effect and is not by itself a cold-cache speedup estimate. Explicit pinned build dependencies are already needed by the minimal Package environment. Raw results: `build-windows-py313.json`.

Both resulting distribution kinds passed independent clean-environment installation, dependency checking, all-module imports, CLI help, the four-model offline demo and publication scanning. With uv and its existing local download cache, installation took 3.96 seconds for the wheel and 16.69 seconds for the sdist, including the sdist's own isolated build. Each still gets its own environment and real validation; no cached test result is reused.

## Wheelhouse experiment

On Windows Python 3.13, producing the corrected sufficient Locking wheelhouse from an empty pip cache took 12.37 seconds. Its uncompressed transfer archive was 74.32 MB; local archive creation/restoration took 0.142/0.179 seconds. Fresh offline pip installation plus `pip check` took 45.74 seconds. Thus producer + archive + local restoration + consumer installation already costs 58.43 seconds before artifact upload/download and venv creation. This is not adopted as a shared artifact path; comparison with the measured ordinary installer hot path remains necessary. Raw measurement: `wheelhouse-windows-py313.json`.

## Exhaustive Current dependency collection

The final minimal Current environment successfully collects the entire existing Current selection on Windows Python 3.13: **11,310 selected tests**, out of 11,497 items with 187 existing deselections. The existing historical layer records 185 historical collected tests and one historical collection error; `full_regression_selection_changed` is false. Collection completes with exit code zero. Direct execution of `test_delivery.py` outside the normal Current harness initially produced three passes and two failures: the isolated subprocess requires the candidate package to be installed, and the historical protected-content test references an unavailable old Git object. After installing the candidate package, a scoped invocation of the whole-collection Current plugin was rejected for incomplete historical inventory before any test ran. The focused follow-up executes all four delivery node IDs recorded as Current by the successful exhaustive collection: all four pass in 47.93 seconds with the candidate package installed. Tests and historical classification remain unchanged. A real collection initially exposed `test_delivery.py`'s direct setuptools package-discovery dependency, so the final profile retains pinned setuptools while excluding the build frontend and wheel tools. The earlier Current performance samples precede this small added dependency and are identified by their recorded requirement hashes; they are not measurements of the final Current definition.

The final Current definition, including setuptools, also completes a fresh local Windows Python 3.13 uv benchmark: cold preparation 55.00 seconds, hot preparation 20.62 seconds, and all 595 representative integration/security tests pass without skips or errors. Its environment occupies approximately 1.07 GB. This local cold path exceeds the 30-second aspiration; the warm path meets it. Local workstation measurements are not substituted for hosted-runner timings. Raw record: `final-current-windows-py313.json`.

## Validation status

The environment helper's dependency selection/cache invalidation tests pass locally on Python 3.13. Fresh isolated `runtime-binance`, `runtime-alpaca`, `runtime-cloud` and `runtime-dr` installations all pass `pip check` and their selected real execution/lifecycle/recovery modules: respectively 60, 101, 43 and 23 tests, with zero failures, errors or skips. Results are recorded in `runtime-validation-windows-py313.json`. The corrected four-platform hosted matrix is complete, with Windows Fast's cross-drive temporary-path failure recorded above. Final run [46717028443](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46717028443) succeeds on all four platforms with the corrected temporary-directory setup and final Current profile. Both installers pass Fast's 1,154 collected tests (zero skips on Windows; six native Windows skips on Linux) and representative Current's 595 Windows / 596 Linux tests without failures, errors or skips. Both distribution validations also pass. The Windows cross-drive failure is resolved without changing or deselecting tests. Final raw performance records are `ci05-*-final.json`.

| Runner / Python | Profile | pip cold | pip hot | uv cold | uv hot |
| --- | --- | ---: | ---: | ---: | ---: |
| Windows / 3.13 | Fast | 37.30 | 34.17 | 10.32 | 4.14 |
| Windows / 3.13 | Current | 59.52 | 51.37 | 17.70 | 6.19 |
| Windows / 3.14 | Fast | 40.37 | 32.96 | 8.80 | 4.87 |
| Windows / 3.14 | Current | 62.14 | 51.20 | 19.03 | 6.56 |
| Linux / 3.13 | Fast | 34.74 | 28.57 | 9.32 | 2.68 |
| Linux / 3.13 | Current | 50.54 | 40.50 | 12.93 | 3.12 |
| Linux / 3.14 | Fast | 38.58 | 34.53 | 8.74 | 3.30 |
| Linux / 3.14 | Current | 59.00 | 48.23 | 13.98 | 3.74 |

All final uv preparation measurements are below 20 seconds cold and seven seconds warm, excluding bootstrap and archive restoration. Final Current cold preparation reduces the same sufficient pip environment by 69.4–76.3%. These representative execution checks and exhaustive dependency collection preserve, rather than replace, the production exhaustive Current candidate tests.

A local Fast subprocess/security recheck with pip seeded passes 464 tests. The remaining configuration test also passes with same-drive temporary storage. Its initial local failure was caused by the checkout being on `D:` while pytest temporary files were on `T:` (`os.path.relpath` rejects cross-drive paths), not by a missing dependency. Existing execution tools still invoke `python -m pip freeze`, so uv must be used as the installer in a pip-equipped interpreter, not as an unseeded replacement venv.

Draft PR: [325](https://github.com/Wind-Maker1001/FactorLab/pull/325). Initial hosted benchmark: [46706875207](https://github.com/Wind-Maker1001/FactorLab/actions/runs/46706875207).
