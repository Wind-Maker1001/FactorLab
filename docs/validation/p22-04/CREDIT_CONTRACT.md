# Credit research contract

## Identity and clocks

The research unit is an issuer at an observation instant. Bond-default targets additionally require an instrument identity and evidenced issuer mapping. A ticker is not an issuer identity; a parent's filing can contain subsidiary facts without making their reporting entities interchangeable. Event-group identifiers prevent related legal entities from being reported as independent default episodes.

Timestamps carry explicit timezones. Observation and prediction intervals are left-closed/right-open. Historical qualification requires a sourced effective interval containing the observation and evidence available strictly before it. Current membership cannot establish that interval retrospectively.

Financial facts preserve reporting entity, concept, unit, reporting context, period, accession and source. A period end is not an announcement. A regulator's acceptance is distinct from earliest public disclosure. A conservatively chosen availability proxy must remain labeled as an assumption and must not support finer-grained research. Current companyfacts values qualify historically only through the existing SEC original-filing verification contract. Original and amended filings remain separate versions; facts available at or after the observation are excluded.

`select_financial_facts` consumes explicitly evidenced projections, retaining separate units and contexts. It does not consolidate entities, convert units or manufacture missing ratios. Selection alone does not certify the supplied evidence; the SEC adapter and source audit establish original-filing identity upstream.

## Endpoints and ascertainment

The label definition selects exactly one of company default, bond default, bankruptcy or financial distress. Suspension, delisting, merger, privatization and other exits remain distinct typed events. Chapter 11 filing is not proof of a contractual payment default. Paying one bond is not evidence that an issuer has no other defaults.

Each event requires issuer/event/group identity, occurrence time, public time and source. Bond events also require instrument identity. Observation rows carry separately evidenced eligibility, feature availability and endpoint-specific follow-up. Follow-up means exhaustive ascertainment for the declared event types over a continuous interval, not merely a later annual filing or lack of an event row.

A negative requires coverage from the observation through the complete horizon and an available follow-up evidence record. Missing or shorter coverage remains unknown/right-censored, never zero. A positive requires the specified endpoint during the horizon and mature public evidence. Maturity is conservatively no earlier than the full horizon and event public time. Prevalent endpoints are excluded from first-event cohorts. Positive labels without competitors can be established from a verified event without pretending that other issuers have complete follow-up.

Competing-event use requires the explicit `first_event` estimand. Default and later bankruptcy are not automatically competing events; definitions must specify which first events are mutually exclusive. Earlier competing exits are not binary negatives. Same-instant different endpoints require adjudication rather than arbitrary row ordering. A competing-risk positive additionally requires complete ascertainment to rule out earlier competing endpoints.

## Temporal evaluation

Training, calibration and final testing are disjoint chronological roles. Training labels mature strictly before training ends; calibration labels mature strictly before calibration ends. Final labels mature by the declared evaluation-as-of instant. Boundary-crossing horizons are purged. Estimators and feature preprocessing fit only on training; calibration uses a separately labeled later segment; test data cannot select either estimator or calibrator. Sample sufficiency is a frozen, explicit research-design input, not inferred from a successful fit.

Feature availability must precede each observation. Admission reports observation rows, distinct issuers, positive observation rows and distinct nonblank positive event groups separately. Every frozen `min_*_events` threshold counts independent event groups, never positive rows; unknown group identities contribute zero. All three chronological roles use that same definition. The PD consumer rejects issuer, event-group or supplied `entity_group_id` overlap between any two roles; repeated snapshots within a role cannot create new independent events. A controlled cohort is engineering evidence, not predictive validation. DATA_LIMITED is a completed qualification result and must not be converted to a model-success claim.

## Checkpoint model identity

Binary checkpoint identity includes the actual estimator backend (`model_name`), registered model/version, effective parameters (including Logistic penalty), feature order and seed. Shared wrapper classes do not establish interchangeable model identity. Standalone lifecycle loading and maintenance bundle loading use the same backend/registration predicate; inference provenance must match the declared registered binary model. Existing regression and historical checkpoint bytes are unchanged.

## Probability and statistical interpretation

Risk ranking and absolute PD calibration are separate. Report ROC-AUC and average precision (the chosen PR-AUC summary), Brier, logarithmic loss, reliability bins, risk groups and applicable score-distribution KS with event prevalence and denominators. A single-class test cannot establish ROC or two-sample KS discrimination. No target AUC determines completion. Calibration curves retain bin counts; sparse bins cannot establish calibration quality. Window reports retain inadequate windows rather than dropping them from stability evidence.

Survival inputs declare origin, entry, exit duration, cause and censoring. Delayed entry changes the risk set. Cause-specific Cox coefficients are hazard associations, not PDs. With competing events, an event-specific cumulative incidence is not 1 minus a Kaplan–Meier estimate that censors competitors. Censoring and competing exits remain visible, and observed follow-up support limits evaluation.

Rating scales and agencies must not be mixed. Fixed-horizon migration requires complete endpoint observations and explicit default/withdrawal/unknown treatment; absent ratings do not mean unchanged ratings. Model-score bins are not external ratings.

## Portfolio quantities

EL is the sum of aligned-horizon PD × LGD × EAD. LGD and EAD each require an independent source or an explicit user-assumption designation. Currency, horizon and scenario identities stay attached. Predefined PD shocks are assumptions, not forecasts of stress behavior. Concentration and expected loss do not establish a correlated loss distribution, regulatory capital or realized recovery.

## Reuse boundary

Credit research uses the existing DataHub, immutable source/version evidence, registered models, Research Runner, ExperimentTracker and model lifecycle. It introduces neither a credit database nor a training scheduler/service. Research libraries remain optional; trading execution and production dependencies are unchanged.
