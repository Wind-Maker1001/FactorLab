# Reproduction

## Codex round 2

Build and install the fixed implementation wheel using the existing builder. From outside the checkout:

```sh
<installed-python> -I <checkout>/tools/research/p22_04_backend_acceptance.py --output <new-backend-acceptance-directory> --commit <full-backend-fix-commit>
```

The registered Runner trains and infers LightGBM, XGBoost, unregularized Logistic, L2 Logistic and Ridge. Correct loads preserve probabilities/scores; two separate inference batches deliberately swap the tree-backend specification while retaining all other parameters and checkpoint bytes. Both must fail before writing a prediction receipt. The machine-readable acceptance file separates these expected identity rejections from successful compatible tasks.

Targeted regressions:

```sh
python -m pytest tests/test_model_lifecycle_tasks.py tests/research/test_maintenance_models.py -q -k 'shared_binary or logistic_penalty or binary_lifecycle or train_reload or binary_maintenance'
```

## Codex round 1

Build the full fix commit with the same wheel builder below and install it into the research environment. From outside the source checkout, run:

```sh
<installed-python> -I <checkout>/tools/research/p22_04_review_acceptance.py --output <new-acceptance-directory> --commit <full-fix-commit>
```

This executes registered lifecycle training with validation, transports and reloads its checkpoint, executes registered probability inference, and queries the Tracker. A separate credit batch fits twenty independent event groups per role, blocks twenty positive rows sharing one group per role, and completes an empty PD cohort as DATA_LIMITED. Every stage uses the fixed wheel commit. The output `acceptance.json` preserves stage and sample evidence; source imports are disabled by isolated mode.

The targeted source regressions are the credit Runner/cohort, model lifecycle and maintenance model tests; exclude the unrelated fixed/neural checkpoint parametrization. Existing broad model and original installed evidence need not be rerun.

## Original acceptance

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
