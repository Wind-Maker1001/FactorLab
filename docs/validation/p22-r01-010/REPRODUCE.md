# Reproduce

These are historical acceptance commands: run them in the original implementation checkout identified by the acceptance receipts, with separately authorized inputs. The covariance driver is preserved in FactorLab-Research `archives/engineering/integrated_research/P22/`; its P12/P13 calibration helpers are in `archives/engineering/research_workflows/`. Current public mathematical tests do not require these retired drivers.

Use a fresh Python 3.13 or 3.14 environment. Install the repository's `dev`, `research`, `monte-carlo-native` and `cross-market` extras for the complete directed checks. The compiler extra is optional for production; omit it to exercise the warned centered reference. Set OMP/OPENBLAS/MKL/NUMEXPR thread counts to 1 for measurements.

```bash
python -m pip install '.[dev,research,monte-carlo-native,cross-market]'
python -m pytest tests/research/test_stable_covariance.py \
  tests/research/test_tier2_indicators.py \
  tests/research/test_unified_market_compute.py \
  tests/research/test_cross_strategy_risk.py -q
python -m pytest tests/research/test_v179_v182_equivalence.py \
  tests/research/test_ridge_month_coverage.py \
  tests/research/test_maintenance_ridge.py tests/research/test_compute.py -q
python tools/research/validate_p22_r01_010.py --section numerical --output numerical.json
python tools/research/validate_p22_r01_010.py --section performance --output performance.json
python tools/research/validate_p22_r01_010.py --section impact \
  --package /path/to/Qlib_v182_v179 --output impact.json
```

The retained P14 package used here is `T:/FactorLab_Audit_Temp/p10-04/packages/v179_v182/Qlib_v182_v179`. The impact driver uses P14's existing calibration helper; it creates only one path for each of two models. Use a new output location to preserve prior records.

The performance driver launches isolated worker subprocesses. Cold-start staging is deleted after child exit, not while Windows still holds its DLL loaded. No process polling is needed.

## Fixed-commit installed wheel

Build from the implementation commit identified in `installed-acceptance.json`, then install the resulting wheel into an environment rather than using an editable checkout:

```bash
python -m build --wheel --outdir /path/to/dist
python -m pip install --no-deps --force-reinstall /path/to/dist/factorlab-*.whl
python -I -c "import factorlab.compute.rolling as r; print(r.__file__)"
python -I -m pytest tests/research/test_stable_covariance.py \
  --import-mode=importlib -o pythonpath= -q
```

`-I` and the empty pytest pythonpath override ensure the installed package, not checkout `src`, supplies the implementation. The test includes a missing-compiler simulation and verifies it emits a performance warning while preserving the original tiny nonzero covariance. Native and reference exponent-boundary behavior, duplicate-column layout and calendar alignment are exercised in the same installed suite.

For Linux x86-64 compilation using the existing Zig toolchain, use the same strict options with `-target x86_64-linux-gnu -fPIC -shared`. Linux execution requires a Linux environment; cross-compilation evidence is distinguished from runtime evidence in the acceptance receipt.
