# Reproduction

Use Python 3.13 or 3.14 with the `research-econometrics` extra, plus pytest for numerical tests. `dependency-metadata.json` records the installed dependency/license closure. The registered installed runs use commit `66ce5e01b0bb65ae1705460329ff1dda0052931b`; subsequent evidence collection does not refit or select models.

```bash
python -m pytest tests/research/test_financial_econometrics_estimators.py tests/research/test_financial_econometrics_events.py tests/research/test_financial_econometrics_runner.py tests/research/test_financial_econometrics_collection.py tests/research/test_model_robustness.py -q
python tools/research/build_research_wheel.py --commit 66ce5e01b0bb65ae1705460329ff1dda0052931b --output <new-wheel-directory>
python tools/research/p22_03_acceptance.py --source <prepared-study-inputs> --output <new-manifest-directory> --commit 66ce5e01b0bb65ae1705460329ff1dda0052931b
python -I -m factorlab.experiments.research_batch validate --manifest <new-manifest-directory>/manifest.json
python -I -m factorlab.experiments.research_batch plan --manifest <new-manifest-directory>/manifest.json
python -I -m factorlab.experiments.research_batch local --manifest <new-manifest-directory>/manifest.json --output <new-batch-directory> --wheel <wheel-file>
python tools/research/p22_03_results.py --manifest <new-manifest-directory>/manifest.json --batch <new-batch-directory> --output <new-collection-directory>
python tools/research/p22_03_receipts.py --batch <new-batch-directory> --output <receipt-file>
```

## P22-06 merge compatibility

Merge commit `5d3b1799d0f70dd7738997b946597c0698aff5d5` includes main `d850de3aab1221e5fb4f67d03a8aff9c08d28dca`. Build/install its wheel as above, then query the installed formal interface:

```bash
python -I -m factorlab.experiments.research_batch capabilities --json
python -I -m factorlab.experiments.research_batch describe financial_econometrics --json
python -m pytest tests/research/test_research_discovery.py tests/research/test_financial_econometrics_runner.py -q
```

The bounded installed acceptance replaces describe's placeholder inputs with a controlled 32-row OLS CSV and version-1 definition, pins the manifest to this merge commit, then uses existing `validate`, `plan` and `local --wheel` commands. Its Tracker and standard bundle receipt is `merge-installed.json`. It is a single new engineering fixture, not a historical-study rerun.

## Final event-boundary increment

The historical commands above intentionally pin the original study evidence. To build the corrected event implementation, use the full commit `5d6e3a5cfadc761ddcd2238d9c24a362fcf59ca4` with `build_research_wheel.py`. Install its wheel using `uv pip install --python <environment-python> --no-deps --reinstall <wheel-file>`; these uv-created environments do not include pip. Run the focused source regression with:

```bash
python -m pytest tests/research/test_financial_econometrics_events.py tests/research/test_financial_econometrics_runner.py -q --junitxml=docs/validation/p22-03/event-boundary-tests.xml
```

The isolated installed API check uses a 12-session controlled calendar, an announcement one hour after session 5 opens, complete event returns at sessions 4–6, estimation window `(-30,-6)` and event window `(-1,1)`. Issuer returns are `0.001*i` and market returns `0.0002*i`. Market-adjusted CAR must equal `0.012`, while market-model must retain `window_outside_calendar`. Execute the API call with `python -I` so the repository cannot shadow the installed package. The receipt is `event-boundary-installed.json`; no historical study is rerun.

Study input preparation is implemented in `tools/research/p22_03_studies.py`; use its `--help` for source-root arguments. It reads the version-bound archive inputs described in `DATA.md` and does not download or estimate models. Keep original version/partition identities and candidate exclusions. All preparation and collection output directories must be new. The source archives are required to reproduce R1; the repository retains protocol, source identities, exclusions and numerical outputs rather than duplicating the underlying datasets.

The registered consumer's `definition.json` and `study.json` are retained by the existing Runner/Tracker and standard `report.json`/`samples.npz` bundle. `research_batch unpack --source <batch-directory> --output <new-unpacked-directory>` restores the bundle using the existing validated unpacker. R2 and real R3 remain DATA_LIMITED after reproduction; controlled fixtures are not empirical substitutes.
