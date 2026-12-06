# Independent scientific review

An independent read-only review examined the econometric contracts, estimators, event influence construction and numerical tests. It identified and prompted these corrections before installed-worker acceptance:

- Estimated-beta provenance now rejects an empty source identity, availability before the estimation-window end, and missing decision timestamps. Window endpoints and actual availability remain distinct.
- CUSUM uses whitened residuals. Its IID reference p-value/critical values are suppressed for HC/HAC coefficient inference; the statistic is descriptive under uncalibrated heteroskedasticity or serial dependence.
- Few-cluster panel results no longer evaluate standard errors or confidence intervals that are deliberately ineligible.

The independent event arithmetic checks include a separately calculated Bartlett sandwich and OLS reference. They validate arithmetic, not general repeated-event sampling calibration. Calendar-HAC inference requires the declared lag to cover temporal dependence; it is not arbitrary-length issuer clustering. Shared dates and overlapping fitted-model influence terms are combined on the supplied session calendar. Insufficient separated event blocks suppress inference.

A subsequent event-boundary review found that market-adjusted studies incorrectly required the unused estimation window to fit inside the calendar. Both the boundary requirement and estimation-index construction now apply only to market-model studies; a calendar-start regression checks directly computed AR/CAR and preserves the market-model exclusion. This correction follows the installed evidence pinned to commit 66ce5e01; those receipts describe the earlier core wheel.

Final independent source review of commit `5d6e3a5cfadc761ddcd2238d9c24a362fcf59ca4` found no verified defects in the bounded increment. It confirmed that both estimation-calendar qualification and estimation-index construction are conditional on market-model, while the new regression checks calendar-start acceptance, zero estimation observations, independently calculated AR/CAR and continued market-model exclusion. Announcement mapping, event-window coverage and missing-event-return rejection are unchanged. The focused 11-test receipt and isolated installed-wheel boundary receipt are retained separately.

The reviewer found no further verified shared-date/nuisance covariance defect. Real R2 remains DATA_LIMITED rather than being replaced by conditional-universe evidence; real R3 remains DATA_LIMITED rather than treating accession acceptance as the first earnings announcement.

Integration review also prompted complete-family Holm collection, explicit retention and enforcement of descriptive-only inference, and preservation of candidate/source audits through installed inputs. Result collection distinguishes completed aggregate outputs without a scalar model status from genuinely missing artifacts. Installed-worker and real-study evidence is recorded in REPORT.md and the machine-readable receipts; this review does not promote historical reuse to prospective evidence.
