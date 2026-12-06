# Reproduce fixed-income research

Use CPython 3.13 or 3.14. Keep the source checkout, installed environment, inputs
and run directory distinct. QuantLib is required only for independent validation,
not for the registered task. Commands below use `python` from the selected
environment and an absolute `REPO` path. Output paths must be new.

## Build and install

Select the tested implementation commit recorded in `installed-py313.json` or
`installed-py314.json` as `COMMIT`; a later documentation-only commit does not
change the tested code. From the repository:

```sh
python "$REPO/tools/research/build_research_wheel.py" --repository "$REPO" --commit "$COMMIT" --output "$WHEEL_DIR"
python -m pip install "$WHEEL_DIR/factorlab-0.1.0.dev0-py3-none-any.whl[research-portfolio]"
```

The build tool requires `build`; its isolated backend pins setuptools and wheel.
`research-portfolio` is an existing extra; no new base dependency is introduced.
Equivalent `uv pip install --python <environment-python>` is supported.

## Prepare and execute through the installed CLI

```sh
python -I "$REPO/tools/research/prepare_fixed_income.py" --commit "$COMMIT" --output "$INPUT"
factorlab-research capabilities --json
factorlab-research describe fixed_income --json
factorlab-research validate --manifest "$INPUT/manifest.json" --json
factorlab-research plan --manifest "$INPUT/manifest.json" --json
factorlab-research local --manifest "$INPUT/manifest.json" --output "$RUN"
factorlab-research results --tracker "$RUN/tracker" --limit 20 --json
factorlab-research result "$RUN_ID" --tracker "$RUN/tracker" --json
factorlab-research reproduce "$RUN_ID" --tracker "$RUN/tracker" --json
```

The manifest pins its full source commit, task definitions and explicit input
files. The controlled task includes three USD bonds and parallel up/down,
steepening, flattening and 3Y node shocks. The qualification task records the
existing-data audit without creating market values. Both execute successfully;
their financial qualifications must remain CONTROLLED and DATA_LIMITED respectively.
A successful process is not evidence of an admitted market curve.

For an automated installed acceptance that executes CLI subprocesses with a
working directory outside the source tree, records every command and queries
Tracker and reproduction metadata:

```sh
python -I "$REPO/tools/research/accept_fixed_income.py" --input "$INPUT" --output "$ACCEPTANCE" --receipt "$RECEIPT"
```

It uses `python -I -m factorlab.experiments.research_batch`, the same implementation
as the installed `factorlab-research` console entry. Worker peak memory and study
wall/CPU times appear in the receipt. CLI wall times include interpreter and
subprocess startup. Tracker retains negative scenario P&L, currency, qualification
and the study artifact.

## Independent numerics and regression

In a separate validation environment, install `QuantLib==1.40`, `pytest>=8.3.5,<9`
and the existing research dependencies. Do not add QuantLib to the project wheel.

```sh
python -I "$REPO/tools/research/validate_fixed_income.py" --output "$NUMERICAL_RECEIPT"
python -I "$REPO/tools/research/audit_fixed_income_dependencies.py" --output "$DEPENDENCY_RECEIPT"
python -m pytest tests/research/test_fixed_income.py tests/research/test_fixed_income_workflow.py -q
python -m pytest tests/research/test_research_batch.py tests/research/test_research_cli_inputs.py tests/research/test_research_discovery.py tests/research/test_research_workloads.py tests/research/test_research_evaluation.py tests/research/test_research_query_cli.py tests/research/test_research_data_versions.py tests/research/test_registered_research.py -q
```

The broad regression needs the existing `pyarrow>=17,<23` data-version and
`scikit-learn>=1.6,<1.8` model/evaluation test dependencies.
CLI subprocess regressions use the installed distribution, so install the tested
wheel rather than relying on pytest's source-tree path. Dependency auditing reads
PyPI metadata only; it does not acquire financial data. Existing-data qualification
is documented in [DATA_QUALIFICATION.md](DATA_QUALIFICATION.md).
