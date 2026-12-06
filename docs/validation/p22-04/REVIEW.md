# Methodological review

## Codex round 2: binary backend checkpoint identity

The standalone checkpoint loader compared effective options and feature names, but omitted the actual `BinaryProbabilityModel.model_name`. LightGBM and XGBoost with identical options therefore aliased despite their different estimator backends. Effective identity now validates the actual backend against the named registration and includes `model_name`. The backend predicate is shared with maintenance bundle validation; Logistic penalties remain separate effective parameter identities. No checkpoint serialization format or historical bytes change.

Inference additionally requires binary provenance model/version to match the validated specification. A wrong-backend checkpoint is rejected before a prediction receipt is written, even if its SHA and all other options are correct. Tests exercise both tree-backend swap directions, same-backend probability preservation, unregularized/L2 distinction, mismatched provenance, and unchanged Ridge load/infer plus binary maintenance.

A bounded catalog inspection found that nonbinary shared classes are legacy/training versions of the same named estimator, with their existing parameter/preprocessing identity retained; MLP and GRU have separate concrete classes. No additional confirmed shared-backend alias was found.

An independent bounded read of the factory, shared backend predicate, maintenance bundle, lifecycle loader and new tests found no remaining concrete defect. Existing binary checkpoints already store `model_name`, so the additional check does not require a new historical artifact field.

Python 3.13 targeted regressions: **9 passed, 13 deselected**, 7.06 seconds. Python 3.14: **4 passed, 12 deselected**, 5.64 seconds. Seven and four LightGBM feature-name warnings respectively remain visible. The original broad model, credit and financial evidence is preserved without rerunning the historical suites.

## Codex round 1 repair

The three P2 findings against `f696d698` were reproduced and repaired:

- Admission now binds every frozen minimum-event requirement to distinct nonblank positive event groups. Observation rows and positive rows remain separately visible. Twenty positive observations sharing one group yield one event; twenty distinct groups pass the same unchanged threshold and fit normally.
- Registered binary capabilities select binary log loss for both lifecycle loss and validation metric. Regression defaults remain MSE. Unsupported overrides fail in input validation. Classifier inference requires binary-probability receipt semantics, and regression checkpoints cannot claim those semantics. Existing maintenance jobs exposed an additional freeze limitation: shared model-bundle storage now accepts named binary registrations, preserving backend, parameter, feature and seed identities; regression final-fit does not admit classifiers.
- Empty valid observations retain the derived row schema and zero denominators; both audit and PD complete with DATA_LIMITED through Runner, Tracker and result queries. Required input headers remain mandatory.

The bounded independent review found missing cross-role event identity isolation and one-way inference semantics validation. Both were fixed. The PD consumer rejects cross-role issuer, event group and supplied entity-group overlap. A second independent read found no concrete defect in the added model-storage identity support. Survival, ratings and portfolio empty-input inspection found no additional confirmed defect.

Targeted regressions passed **43 tests**, with five unrelated neural/fixed cases deselected, in **11.42 seconds**. Three LightGBM feature-name warnings remain visible. Earlier 41/30/766-test and ten-task installed acceptance evidence remains valid and has not been replaced by a full historical rerun. Initial new-fixture attempts exposed an unsupported LightGBM parameter in the narrow registered catalog and the maintenance freeze defect; these were respectively corrected and fixed before the passing targeted run.

## Initial implementation review

An independent read of the cohort, probability, survival, rating and portfolio contracts reproduced two label defects before installed acceptance:

- A positive first-event label with competing endpoints matured before the exhaustive competing-endpoint evidence was known. Maturity now includes the coverage certification time. The regression places certification after the training boundary and verifies exclusion from training.
- Bond-specific event filtering also removed issuer-level competing exits. Filtering now applies only to bond-default records; an issuer merger remains a competing event for the instrument cohort.

The review also examined separate event/public clocks, full-horizon negative ascertainment, financial revision selection, independent calibration, first-event survival semantics and issuer-aggregated concentration. Dedicated regression tests cover both confirmed findings in `tests/research/test_credit_cohort.py`.

The probability boundary requires features strictly before the observation instant. Earlier controlled test fixtures used equal-time availability; those fixtures were corrected and an explicit equality-rejection case added. This does not relax the research boundary.

Tracker comparison distinguishes model parameters from evaluation identity: different regularization strengths may compare on the same immutable observations/events and label/split/evaluation contract. Competing endpoints, feature columns, calibration and sample thresholds remain bound.
