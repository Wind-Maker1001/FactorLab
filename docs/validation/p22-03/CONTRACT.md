# Financial econometrics statistical contract

Status: implementation in progress; numerical and installed-worker acceptance pending.

## Estimands and information

Research distinguishes contemporaneous association, availability-safe prediction, and causal identification. Fixed effects do not supply causal identification. Historical reuse remains exploratory even when its estimation protocol is frozen before the new fit.

Inputs bind immutable source identities and declared entity/session keys, outcomes, regressors, controls, return definition/currency, weights, per-regressor availability, decision times, sample/estimation/evaluation windows and exclusion reasons. A reconstructed panel is not a second source database. Historical filing acceptance establishes access to that filing, not necessarily the first earnings announcement. Restated snapshots do not establish historical point-in-time availability.

## Inference

OLS uses mature statsmodels solvers. Covariance kernels, lags, finite-sample corrections and reference distributions are explicit output, not implementation defaults left implicit. Fama–MacBeth averages valid period coefficients without compressing missing calendar slots for temporal inference. Characteristic slopes and two-pass estimated-beta risk premia are distinct estimands. Generated-beta uncertainty and weak identification are not resolved by ordinary second-stage standard errors.

Panel estimation uses linearmodels, with identified effects, absorbed columns and actual entity/time cluster counts retained. Unsupported small-cluster inference must not emit precise significance claims. Identification failure is a retained result, not a request to silently drop a target regressor or change estimator.

Event outputs retain AR, CAR, AAR and CAAR and distinguish event-level estimates from dependence-aware aggregate inference. The latter must include fitted market-model estimation uncertainty and preserve shared-date and repeated-issuer dependence. Missing event/estimation observations and ambiguous announcement precision have explicit eligibility outcomes.

## Test families

Hypothesis identities, outcomes, controls, windows, contrasts and family membership freeze before new estimation. Missing/failed tests remain in the original denominator; Holm adjustment reuses the existing fixed-family helper. Diagnostic and robustness contrasts cannot replace the original primary test.

## Numerical evidence

Analytic and independently calculated numerical fixtures are distinct from same-backend integration comparisons. Controlled event data certify engineering only. Real research conclusions require their own source and timing qualification.
