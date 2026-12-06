# Models and evaluation

## Binary model boundary

The shared model contract distinguishes MSE regression from binary logarithmic loss. Binary models use registered `binary-v1` implementations and preserve TrainingRequest/TrainingResult and frozen feature/input identities. Existing regressors cannot silently accept binary training requests. Logistic uses scikit-learn; LightGBM and XGBoost use their classifier objectives and positive-class probabilities, not regression predictions.

Median imputation and standardization are fitted on training alone. The regularization option is explicit; class weighting is not a prevalence estimate. An imbalance-weighted model requires independent calibration. Sigmoid calibration fits a separate logistic map to calibration probabilities on the logit scale; isotonic uses a monotone calibration-only map. Test outcomes cannot affect either fitted estimator or calibration state. Hyperparameter search is not added here.

The controlled benchmark freezes 240 issuers in each of three chronological roles, a 365-day endpoint and minimum per-role issuers/events/non-events before fitting. Its simulated probabilities are generated from three Gaussian features with seed 2204. The exercise checks numerical probabilities and the Runner pipeline; it provides no estimate of actual issuer predictive performance.

## Metrics

ROC-AUC measures pairwise discrimination; average precision is the reported PR summary (not trapezoidal interpolation through a precision-recall curve). Brier and logarithmic loss score absolute probabilities. Reliability bins preserve count, mean predicted probability and realized event rate; risk groups preserve tied scores rather than arbitrarily splitting equal predictions. The two-sample score KS is distinct from a distribution-free PD-calibration test. Time windows retain their event prevalence and insufficient-class flags.

Issuer/event-group summaries are descriptive dependence diagnostics, not replacements for the primary observation-level estimand. Repeated-issuer observations and related legal-entity events must not inflate independent-event counts. No confidence interval is fabricated from a small or single-class sample. The exact aggregation convention remains in output metadata.

## Financial scores

Ratio inputs require consistent units and explicit semantic-column bindings. Nonpositive denominators and missing necessary inputs remain unscored. Public-manufacturing Altman Z requires an explicit matching domain; financial institutions and private-company variants are not treated as interchangeable. Z is not a calibrated default probability.

## Survival

Elapsed entry and duration share a stated origin and unit. Observed event/censor time must match duration, have provenance and be available by as-of. KM uses delayed entry where supplied. Cause-specific Cox uses Breslow ties and explicit target causes; its coefficients do not constitute PD estimates. Competing incidence uses statsmodels' mature cumulative-incidence implementation, not one minus cause-censored survival. The installed implementation does not support delayed-entry CIF, so that combination remains DATA_LIMITED. It does not emit concordance or IPCW scores from an unimplemented evaluator.

Direct-library tests compare KM, CIF and PHReg results. Zero target events are reported as insufficient, not fitted into a meaningful target-risk model. Real R02 evidence is not promoted into survival inputs merely because some later filings exist.

## Ratings and exposure

Fixed-horizon rating pairs require matching scale, rating knowledge times, sources and complete coverage. Default is absorbing. Withdrawn/unknown endpoints are retained in coverage reports and excluded from transition denominators, never assumed unchanged.

Portfolio EL requires common currency and prediction horizon plus separately identified PD/LGD/EAD sources or explicit user assumptions. Same-issuer bonds aggregate before issuer HHI. Industry, rating and maturity distributions are exposure-weighted. Stress calculations consume predefined scenario PDs and leave LGD/EAD unchanged unless separately supplied in a different study. The controlled numbers are assumptions, not measured credit losses or recoveries.

## Numerical and leakage evidence

The tests compare Logistic probabilities and losses directly to scikit-learn, survival quantities to statsmodels, and EL/financial scores to explicit arithmetic. Test-label perturbations must leave fitted and calibrated predictions unchanged. Counterexamples cover future financial vintages, subsidiary mixing, current membership, missing follow-up, immature training labels, competing exits, equal-time evidence, unknown rating endpoints and issuer concentration across multiple bonds.
