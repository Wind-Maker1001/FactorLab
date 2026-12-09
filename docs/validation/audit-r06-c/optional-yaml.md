# Optional PyYAML import boundary

PR #416 P2 follow-up, baseline `af883ac4`.

Only `config/__init__.py` production behavior changes: loading `config.inference` no longer initializes the YAML loader; requesting either loader export still returns the actual original function. There are no dependency metadata or algorithm changes.

## Focused source regressions

```sh
PYTHONPATH=src D:/Code/FactorLab-worktrees/_runtimes/audit-r07-tests/Scripts/python.exe -m pytest \
  tests/research/test_config_import_boundary.py tests/research/test_config.py \
  tests/research/test_config_roots.py tests/research/test_model_robustness.py \
  tests/research/test_audit_inference_boundaries.py -q \
  --junitxml=docs/validation/audit-r06-c/optional-yaml-tests.xml
```

Result: **134 passed in 15.22s**. The import-boundary regression starts a new isolated Python process and makes `yaml` unavailable even if installed in the test runtime. It asserts configuration/metrics imports do not initialize the loader and performs numeric and bootstrap calculations. Existing tests retain strict configuration, root-resolution and inference validation coverage.

## Real installed-wheel validation

The following steps completed successfully using a fresh external directory `T:/TEMP/factorlab-r06c-p2-LRMlNi`. `runtime` was the Python 3.14 executable above; no system site-packages were enabled in the new venv.

```sh
root=T:/TEMP/factorlab-r06c-p2-LRMlNi
"$runtime" -m pip wheel --no-deps --no-build-isolation --wheel-dir "$root/wheel" .
"$runtime" -m venv "$root/env"
"$root/env/Scripts/python.exe" -m pip install \
  'numpy>=1.26.4,<2.4' 'pandas>=2.2.3,<3' 'scipy>=1.13.1,<1.17' \
  "$root"/wheel/factorlab-*.whl
cp docs/validation/audit-r06-c/optional-yaml-wheel.py "$root/optional-yaml-wheel.py"
cd "$root"
./env/Scripts/python.exe -I optional-yaml-wheel.py numeric numeric.json
./env/Scripts/python.exe -m pip install 'PyYAML>=6.0.2,<7'
./env/Scripts/python.exe -I optional-yaml-wheel.py config config.json
```

Both phases returned **PASS**. Versions: NumPy 2.3.5, Pandas 2.3.3, SciPy 1.16.3; PyYAML absent in numeric phase, then PyYAML 6.0.4 in config phase. Module location is asserted within the new venv, and isolated mode excludes source/PYTHONPATH injection. The numeric phase checks both `find_spec('yaml') is None` and missing PyYAML distribution metadata.

Representative operations cover `metrics.cumulative_return`, `metrics.risk.annualized_volatility`, `metrics.robustness.mean_uncertainty` (HAC and MBB), fixed-family Holm adjustment and the inference overlap-lag constraint. After PyYAML installation, the original `load_config` public entrypoint loads a valid configuration; star imports/function identities, configuration type, explicit-root resolution, installed-root rejection and unregistered-factor rejection pass. Numeric results match between phases.

Raw outputs copied unchanged to `optional-yaml-numeric.json` / `optional-yaml-config.json`. The installed validation script is retained beside this document.

## Architecture and review

`optional-yaml-architecture.json` records the one import edge changing from package initialization to lazy public attribute access. All-import graph edges and SCC membership stay unchanged because delayed imports already count in that model. The final graph and source-size measurement include this fix (11 additional production lines; whole PR net +188).

Independent review found zero verified new correctness defects; see the follow-up section of `independent-review.md`. No initial 628-test rerun was performed.
