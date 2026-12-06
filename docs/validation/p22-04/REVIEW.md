# Methodological review

An independent read of the cohort, probability, survival, rating and portfolio contracts reproduced two label defects before installed acceptance:

- A positive first-event label with competing endpoints matured before the exhaustive competing-endpoint evidence was known. Maturity now includes the coverage certification time. The regression places certification after the training boundary and verifies exclusion from training.
- Bond-specific event filtering also removed issuer-level competing exits. Filtering now applies only to bond-default records; an issuer merger remains a competing event for the instrument cohort.

The review also examined separate event/public clocks, full-horizon negative ascertainment, financial revision selection, independent calibration, first-event survival semantics and issuer-aggregated concentration. Dedicated regression tests cover both confirmed findings in `tests/research/test_credit_cohort.py`.

The probability boundary requires features strictly before the observation instant. Earlier controlled test fixtures used equal-time availability; those fixtures were corrected and an explicit equality-rejection case added. This does not relax the research boundary.

Tracker comparison distinguishes model parameters from evaluation identity: different regularization strengths may compare on the same immutable observations/events and label/split/evaluation contract. Competing endpoints, feature columns, calibration and sample thresholds remain bound.
