# Financial econometrics statistical contract

Numerical regression passed; installed-worker evidence is recorded in REPORT.md as it is completed.

## Estimands and information

Research distinguishes contemporaneous association, availability-safe prediction, and causal identification. Fixed effects do not supply causal identification. Historical reuse remains exploratory even when its estimation protocol is frozen before the new fit.

Inputs bind immutable source identities and declared entity/session keys, outcomes, regressors, controls, return definition/currency, weights, per-regressor availability, decision times, sample/estimation/evaluation windows and exclusion reasons. A reconstructed panel is not a second source database. Historical filing acceptance establishes access to that filing, not necessarily the first earnings announcement. Restated snapshots do not establish historical point-in-time availability.

## Inference

OLS uses mature statsmodels solvers. Covariance kernels, lags, finite-sample corrections and reference distributions are explicit output, not implementation defaults left implicit. Fama–MacBeth averages valid period coefficients without compressing missing calendar slots for temporal inference. Characteristic slopes and two-pass estimated-beta risk premia are distinct estimands. Generated-beta uncertainty and weak identification are not resolved by ordinary second-stage standard errors.

Panel estimation uses linearmodels, with identified effects, absorbed columns and actual entity/time cluster counts retained. Unsupported small-cluster inference must not emit precise significance claims. Identification failure is a retained result, not a request to silently drop a target regressor or change estimator.

Event outputs retain AR, CAR, AAR and CAAR and distinguish event-level estimates from dependence-aware aggregate inference. The latter must include fitted market-model estimation uncertainty and preserve shared-date and repeated-issuer dependence. Missing event/estimation observations and ambiguous announcement precision have explicit eligibility outcomes.

## Numerical definitions

For declared positive weights, let `Xw = sqrt(W) X`, `yw = sqrt(W) y` and `B = inverse(Xw'Xw)`. OLS/WLS uses the mature QR fit. HC0 is `B sum(s_t s_t') B`, with `s_t = Xw_t * residualw_t`; HC1 multiplies by `n/(n-k)`. HC2/HC3 use statsmodels leverage corrections. HAC uses Bartlett weights `1-l/(L+1)` and no finite-sample multiplier. Missing declared calendar slots contribute zero scores; lags are not recomputed after deletion. Robust coefficient intervals use normal reference; conventional OLS intervals use residual Student-t degrees of freedom. CUSUM significance is not calibrated by selecting robust coefficient standard errors, so HC/HAC fits retain only its descriptive statistic.

Fama–MacBeth fits `y_it = a_t + x_it' lambda_t + error_it` separately each declared period. The reported slope is the mean of estimable `lambda_t`; the covariance is the Bartlett covariance of centered period coefficients with absent slots preserved and denominators equal to actual valid counts. Existing moving-block inference preserves the same missing-slot calendar. Its per-output coefficient adjustment is separate from cross-study frozen test families. Estimated-beta inputs must bind source, historical window and actual availability; no first-stage/Shanken correction is claimed.

Panels fit `y_it = a + x_it' beta + entity_i + time_t + error_it` with only the requested effects. linearmodels supplies weighted absorption and clustered covariance, including two-way entity-plus-time-minus-intersection clustering. The default support threshold is 30 clusters in every declared dimension; falling below it retains estimates but suppresses covariance, standard errors, intervals and p-values. This threshold is a conservative qualification rule, not a theorem that 30 clusters guarantees validity.

Event market-adjusted AR is `r_it-r_mt`; market-model AR is `r_it-a_hat_i-b_hat_i*r_mt`. CAR sums eligible event-window AR; AAR averages equally over included events at each relative session, and CAAR sums AAR. For a market-model event, influence includes both its event residual and the negative estimation-window regression contribution weighted by the event-window design sum. Contributions from all events/issuers are added on each common calendar session before mature Bartlett HAC covariance. This preserves shared-date and overlapping-estimation terms under the declared finite-lag weak-dependence assumption; it is not unrestricted issuer clustering. Few separated event blocks suppress aggregate significance.

Outcome availability is distinct from regressor availability. An explicit estimation cutoff excludes unmatured outcomes and unavailable regressors. Retrospective rolling models report availability no earlier than their latest bound outcome timestamp; absent outcome timing is explicitly unverified and cannot certify a decision-time model. R1 rolling output therefore becomes available after its forward-return horizon, not at the origin timestamp.

## Test families

Hypothesis identities, outcomes, controls, windows, contrasts and family membership freeze before new estimation. Missing/failed tests remain in the original denominator; Holm adjustment reuses the existing fixed-family helper. Diagnostic and robustness contrasts cannot replace the original primary test.

## Numerical evidence

Analytic and independently calculated numerical fixtures are distinct from same-backend integration comparisons. Controlled event data certify engineering only. Real research conclusions require their own source and timing qualification.
