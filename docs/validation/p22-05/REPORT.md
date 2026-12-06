# P22-05 fixed-income research

The numerical layer implements restricted bullet fixed/zero bonds, explicit
payment calendars and day-count contracts, accrued interest, yield/curve pricing,
Brent YTM inversion, duration/convexity/DV01, log-discount curves, restricted
bootstrap, node/parallel/twist scenarios and single-currency portfolio risk.
The registered `fixed_income` study extends the existing Runner/Tracker and
machine-readable discovery path; controlled scenario results use ResearchEvaluation.

Actual market research is DATA_LIMITED: the inspected existing source inventories
do not bind qualified curve observations and bond contracts. The data-audit task
and controlled engineering task are deliberately separate. See
[DATA_QUALIFICATION.md](DATA_QUALIFICATION.md) for the question, source evidence and
missing inputs, and [NUMERICAL_CONTRACT.md](NUMERICAL_CONTRACT.md) for conventions
and explicit rejection boundaries.

## Evidence recorded so far

- Python 3.13专项 tests: 35 passed, including workflow, calendar-boundary,
  pre-valuation-admission and Tracker-metric regressions.
- Independent formula, finite-difference and QuantLib comparisons completed on
  Python 3.13; detailed tolerances and results are in `numerical-py313.json`.
- Python 3.14 validation receipts are recorded separately.
- An initial broad regression using an older shared installed distribution had
  175 passes and four subprocess CLI failures: that installed package predates
  P22-06 discovery/results commands. Installed-wheel acceptance must use the new
  isolated environments rather than that stale package.
- Independent financial/code review found and corrected two defects; see
  [REVIEW.md](REVIEW.md).

Installed-wheel Runner/Tracker acceptance and final affected-contract regression
are pending the commit-pinned build. This report will be updated with those actual
outcomes and resource measurements.

[DEPENDENCIES.md](DEPENDENCIES.md) records library selection, license terms,
Python compatibility and dependency footprints. No production runtime dependency
is added. No deployment, merge or CI restoration is part of this change.
