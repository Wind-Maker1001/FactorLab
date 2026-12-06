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

## Validation evidence

- Python 3.13 affected-contract regression: 215 passed, including 36 fixed-income
  tests, existing research CLI, data-version, evaluation and workload contracts.
- Both Python 3.13 and 3.14 completed 66 independent formula, finite-difference
  and QuantLib comparisons with no tolerance failures; see
  [NUMERICAL_VALIDATION.md](NUMERICAL_VALIDATION.md).
- Commit-pinned wheel acceptance on both interpreters executed discovery,
  validation, planning, both research tasks and Tracker result/reproduction
  queries. Each retained CONTROLLED and DATA_LIMITED qualifications separately.
- Independent financial/code review found and corrected two defects; an additional
  zero-discount-time YTM degeneracy was corrected during boundary validation.
  See [REVIEW.md](REVIEW.md).

Final installed-wheel acceptance passed on both interpreters at implementation
commit `0906c7d71a8f37cdc4688c2b2bf79b78c8dbe43e`, after the zero-time YTM fix;
all 36 fixed-income tests passed on each. See
[INSTALLED_ACCEPTANCE.md](INSTALLED_ACCEPTANCE.md) for measured time/memory and
links to the complete machine-readable receipts.

The controlled USD portfolio has PV 3547.989575882731, effective duration
3.900385909329739 and DV01 1.3838528548221802 USD/bp. Full revaluation gives
-135.06096702674876 USD for a +100bp parallel shift and +141.83552589506704 USD
for -100bp. These are invented-contract sensitivity results, not historical
returns. The separate DATA_LIMITED task retains no numerical risk metrics.

[DEPENDENCIES.md](DEPENDENCIES.md) records library selection, license terms,
Python compatibility and dependency footprints. No production runtime dependency
is added. No deployment, merge or CI restoration is part of this change.
