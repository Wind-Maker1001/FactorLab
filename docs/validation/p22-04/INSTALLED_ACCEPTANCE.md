# Installed-wheel acceptance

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
