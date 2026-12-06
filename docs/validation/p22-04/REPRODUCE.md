# Reproduction

Build the implementation commit with the existing provenance-aware wheel builder. Use a fresh environment with the existing `research` and `research-econometrics` extras; install the built wheel, not an editable source checkout.

```sh
python tools/research/build_research_wheel.py --repository . --commit <full-implementation-commit> --output <new-wheel-directory>
<clean-python> -m pip install '<wheel-path>[research,research-econometrics]'
python tools/research/p22_04_prepare.py --output <inputs> --audit docs/validation/p22-04/data-audit.json --commit <full-implementation-commit>
```

The preparation command generates 720 explicitly controlled observations, separate event evidence, five probability specifications, and bounded survival, rating, financial and expected-loss examples. The real audit remains separate and does not generate model negatives. The checked-in audit is a frozen projection of the evidence examination, not a replacement for its underlying original sources.

From a directory outside the checkout, with no source `PYTHONPATH`:

```sh
<clean-python> -I -m factorlab.experiments.research_batch capabilities --json
<clean-python> -I -m factorlab.experiments.research_batch describe credit_risk --json
<clean-python> -I -m factorlab.experiments.research_batch validate --manifest <inputs>/manifest.json --json
<clean-python> -I -m factorlab.experiments.research_batch plan --manifest <inputs>/manifest.json --json
<clean-python> -I -m factorlab.experiments.research_batch local --manifest <inputs>/manifest.json --output <new-results>
<clean-python> -I -m factorlab.experiments.research_batch results --tracker <new-results>/tracker --json
<clean-python> -I -m factorlab.experiments.research_batch result controlled-logistic --tracker <new-results>/tracker --json
<clean-python> -I -m factorlab.experiments.research_batch compare --run-id controlled-logistic --run-id controlled-logistic-l2 --tracker <new-results>/tracker --json
<clean-python> -I -m factorlab.experiments.research_batch reproduce controlled-logistic --tracker <new-results>/tracker --json
```

Calibration changes deliberately change comparison identity. Compare the two uncalibrated Logistic runs to examine regularization on a common test cohort. The reproduction receipt retains immutable input hashes, the full original definition, source commit, environment and artifacts.

Focused numerical and temporal regressions:

```sh
python -m pytest tests/research/test_credit_cohort.py tests/research/test_credit_probability.py tests/research/test_credit_risk_independent.py tests/research/test_credit_runner.py -q
```
