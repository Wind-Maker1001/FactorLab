# Installed-wheel acceptance

## Codex round 2: backend identity

The isolated installed Runner used implementation commit `43e293cdec971556bc760fe0464bdbda36f9894d`. Five registered training tasks and five corresponding inference tasks succeeded: LightGBM classifier, XGBoost classifier, unregularized Logistic, L2 Logistic and Ridge. Reloaded scores match the compatible inference receipts; binary receipts retain their actual registered model and `binary_probability` semantics. Ridge retains its original ranking semantics and score 1.38.

Two additional Runner inference tasks deliberately supplied LightGBM bytes under an XGBoost specification and vice versa, with the same effective options, seed, threads and features. Both failed with `Binary estimator differs from named registration`; neither emitted a prediction receipt. These are expected rejection outcomes, not numerical fitting failures. `review-r2-installed.json` records the exact commit, compatible results and both rejections.

Python 3.13 targeted tests passed 9 cases; Python 3.14 passed 4 cases. Independent bounded review found no remaining concrete defect. Historical artifact fields and regression parameter comparison remain unchanged; no historical data or broad test evidence was replaced.

## Codex round 1

The fix wheel was built from full commit `7b1ab61a95f64cb2e028dac6f989e981b18db7c6`, installed non-editably into the research environment, and run outside the checkout with isolated Python. Five registered tasks completed successfully: lifecycle train with validation, checkpoint-backed probability inference, sufficient independent-event PD, insufficient shared-event PD, and legal empty PD. Tracker result queries completed for inference and all three credit outcomes.

The lifecycle training context records `binary_log_loss`; checkpoint inference retains `binary_probability` semantics and returns probability **0.9029276245766303** on the controlled target. Source tests additionally cover unregularized/L2 Logistic, both registered tree classifiers, unsupported loss and validation metric rejection, and the existing maintenance training/freeze/load/inference path.

For every credit role, the sufficient input has 40 observations / 40 issuers / 20 positive rows / **20 independent event groups**, and fitting completes. The shared-event input has the same observation and positive-row counts but **one independent event group** per role; frozen minimum 20 remains unchanged and the result is DATA_LIMITED. Empty input reports zero for every count and DATA_LIMITED, with no fabricated predictions. `review-r1-installed.json` retains the exact fixed commit and probability receipt.

The first installed harness completed lifecycle train/infer but reused a filename for the credit definition and manifest. Its corrected rerun used distinct filenames and a fresh output directory with the same pinned wheel; this failed attempt is retained in `failures.json`.

Incremental regression evidence: Python 3.13 **43 passed, 5 deselected**, 11.42 seconds; Python 3.14 new boundaries **11 passed, 19 deselected**, 8.67 seconds. Four additional binary lifecycle cases passed after strengthening explicit loss/metric and semantics rejection assertions. Original evidence below remains unchanged.

## Original installed acceptance

The implementation wheel was built from commit `8bca39bd` with the existing commit-pinned wheel builder, installed non-editably into a fresh Python 3.13 environment, and executed outside the source checkout with Python isolated mode (`-I`). Existing research extras were installed before the wheel. No production dependency or execution service was added.

All ten registered CPU tasks succeeded. The batch took **75.598 seconds**, including worker startup and immutable Tracker receipts. Each task requested a 4096 MiB admission budget and a 180-second timeout; this is a resource limit, not measured peak memory.

The installed capabilities, describe, validate and plan commands completed before execution. The installed results, result, compare and reproduce commands completed afterwards. Comparison of unregularized and L2 Logistic returned `comparable: true` with common data/event hashes, target, horizon, mature test sample and evaluation identity. Original definitions and model options remain in the reproduction receipts.

## Probability paths

The controlled cohort contains 720 distinct issuers and 147 events. Train/calibration/test each contain 240 issuers, with respectively 40/52/55 events and 200/188/185 nonevents. Features precede observations; training and calibration labels mature before their next role begins. Test evaluation is later than all test horizons. Seed is 2204.

| Controlled model | ROC-AUC | Average precision | Brier | Log loss | Mean PD | Consumer seconds |
|---|---:|---:|---:|---:|---:|---:|
| Logistic, unregularized | 0.815037 | 0.586029 | 0.137637 | 0.421328 | 0.198593 | 4.739 |
| Logistic, L2 C=0.5 | 0.814742 | 0.584087 | 0.138396 | 0.423967 | 0.196016 | 2.233 |
| Logistic, L2 + sigmoid | 0.814742 | 0.584087 | 0.136439 | 0.420557 | 0.233530 | 2.318 |
| LightGBM + sigmoid | 0.831400 | 0.626078 | 0.136034 | 0.426312 | 0.223363 | 4.004 |
| XGBoost + sigmoid | 0.797592 | 0.523131 | 0.145536 | 0.448611 | 0.221987 | 3.057 |

The common test event rate is 0.229167. Average precision is the stated PR summary, not trapezoidal PR integration. Study artifacts also contain calibration-bin data, risk groups, KS and time-window summaries. These generated-data results validate execution and numerical paths, not real credit forecasting performance or model superiority.

## Other methods

- Real cohort audit: **DATA_LIMITED**, 45 candidate issuers, no complete issuer follow-up and no qualified negatives. No real probability model was fitted.
- Survival: eight explicitly controlled first-event observations, including competing events and right censoring. All-cause survival ends at 0.45; target cumulative incidence ends at 0.275. The quantities are deliberately different. Predictive concordance/IPCW evaluation remains DATA_LIMITED because the installed mature library does not provide the requested evaluator; no binary surrogate or handwritten survival metric is substituted.
- Rating migration: three complete A-origin pairs give A→A=2/3 and A→D=1/3; the D-origin pair remains D with probability one. The fixed horizon is 365 days.
- Portfolio: explicitly assumed CNY EAD 300, EL 24, issuer-aggregated HHI 5/9. The predefined doubled-PD scenario gives EL 48. These are assumptions, not observed recovery or lending exposure.
- Financial: current ratio 2, liabilities/assets 0.5, EBIT/assets 0.15 and public-manufacturing Altman Z 3.035. The score is not a PD.

## Regression evidence

The corrected Python 3.13 credit suite passed **41 tests in 12.15 seconds**; two statsmodels tail-variance warnings remain visible. Python 3.14 temporal/probability/Tracker tests passed **30 tests in 13.26 seconds**. The existing model regression/factory/training/tree suite passed **766 tests in 31.90 seconds**. The independent-review record describes the two confirmed defects and their regression coverage.

The production requirement remains `tzdata`; numerical libraries use the existing optional research extras. Exact installed distribution versions and sanitized task measurements are retained in `installed-summary.json`. Generated logs and full local Tracker databases stay outside the repository.
