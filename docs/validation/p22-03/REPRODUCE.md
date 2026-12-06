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

Study input preparation is implemented in `tools/research/p22_03_studies.py`; use its `--help` for source-root arguments. It reads the version-bound archive inputs described in `DATA.md` and does not download or estimate models. Keep original version/partition identities and candidate exclusions. All preparation and collection output directories must be new. The source archives are required to reproduce R1; the repository retains protocol, source identities, exclusions and numerical outputs rather than duplicating the underlying datasets.

The registered consumer's `definition.json` and `study.json` are retained by the existing Runner/Tracker and standard `report.json`/`samples.npz` bundle. `research_batch unpack --source <batch-directory> --output <new-unpacked-directory>` restores the bundle using the existing validated unpacker. R2 and real R3 remain DATA_LIMITED after reproduction; controlled fixtures are not empirical substitutes.
