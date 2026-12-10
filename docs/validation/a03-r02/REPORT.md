# Calendar-preserving HAC inference

## Statistical contract and correction

Baseline: `17b5133206ae5f8faab80544da85ebce491c253c`.

`summarize_daily(daily, groups)` accepts daily metric rows containing `fold`,
`date`, `rank_ic`, `observations`, `top_bottom_raw_price_change`, and the requested
group columns. Each summary group must contain one row per fold/date trading
slot. `paired_daily(daily)` also uses `model_id`; model/fold/date keys must be
unique. Rows are ordered by fold/date, not by incoming DataFrame position.

The supplied rows declare the complete trading-slot calendar. Missing metrics
occupy NaN slots; weekends, holidays and other non-trading dates are not added.
Completely omitted trading dates cannot be reconstructed reliably from date
labels: callers must retain those slots explicitly, including dates missing for
both paired models. A bare sequence passed to `hac_mean_se` likewise declares
consecutive trading slots; its pandas index does not imply a natural-day grid.
Each fold is an independent segment. For the helper's optional `segments`, each
adjacent label change begins a new segment, even if a previous label recurs.

Previously, both summary callers dropped missing observations, and both copies
of `hac_mean_se` discarded nonfinite values. If surviving observations were
numbered j=0,...,n-1, Bartlett lag was measured by the compressed distance |j-k|.
The old formula was algebraically:

```
SE_old² = [sum(u_j²) + 2 sum_h (1-h/(L+1)) sum_j u_j u_(j-h)] / n²
```

The correction uses original trading-slot positions t=0,...,T-1. With n observed
values, mean m over observed values only, and score u_t=x_t-m for observed slots
and u_t=0 for missing slots:

```
K(t,s) = max(0, 1-|t-s|/(L+1)) if t,s are in the same contiguous segment
         0 otherwise
SE² = sum_t sum_s K(t,s) u_t u_s / n²
```

The denominator is the square of the valid observation count, not T² or the
number of valid lag pairs. There is no finite-sample correction. The bandwidth
remains L even if the sequence or segment is shorter. Zero score contribution
for a missing observation is not an imputed zero IC or return.

The existing `mean_uncertainty` Bartlett covariance calculation is now a shared
internal primitive. Both public helper import paths use it without running a
Bootstrap. `mean_uncertainty` retains its coverage/minimum-sample requirements,
normal confidence intervals and p-values, degenerate-variance status, and block
Bootstrap behavior. Simple helper calls retain None for fewer than two valid
observations and zero for constant sequences. Invalid lag values and infinite
observations are rejected using the existing inference input validation.

Summary output columns are unchanged. Means, ICIR, positive ratios and counts
still use observed metrics. Paired differences use matching fold/date labels
and only jointly observed values; any one-sided or joint missingness remains a
NaN difference slot. Neither model is shifted to find another observation.

## Synthetic counterexample and independent oracle

For `[0.8, -0.4, NaN, NaN, NaN, 0.2, -0.6]`, L=20:

| Quantity | Result |
| --- | ---: |
| Valid observations | 4 |
| Supplied trading slots | 7 |
| Compressed helper SE | 0.08309489698388176 |
| Calendar-preserving SE | 0.09880235200593546 |

Both summary and paired-against-zero entrypoints now reproduce the latter.
The compressed result understates SE by approximately 15.9% in this example;
other dependence and missingness patterns can increase or decrease SE.

`tests/research/test_calendar_hac.py` defines an independent oracle by enumerating
all pairs of observed original positions, applying the Bartlett kernel and
contiguous-segment membership directly, and summing with `math.fsum`. It does
not call the production covariance primitive. Tests cover complete sequences,
a single interior gap, consecutive gaps, endpoint gaps, asymmetric paired gaps,
jointly missing slots, unordered input, missing rows on one paired side,
independent folds with repeated dates, recurring segment labels, all-missing,
insufficient and empty inputs, constants and zero variance, L=0/1/3/4/20,
valid counts and normal confidence intervals. Complete-input calculations agree
with the same Bartlett definition used before the correction.

## Targeted validation

Python 3.14 isolated environment; imports resolved to the worktree's `src`.

```
PYTHONPATH=src python -m pytest -q \
  tests/research/test_calendar_hac.py \
  tests/research/test_model_robustness.py \
  tests/research/test_audit_inference_boundaries.py \
  tests/research/test_real_model_study.py \
  tests/research/test_research_evaluation.py \
  tests/research/test_cross_strategy_study.py \
  tests/research/test_cross_strategy_risk.py
```

Result: **169 passed in 14.89s**. This batch preceded the four additional
empty-sequence parameter cases. Final calendar-specific rerun:
`PYTHONPATH=src python -m pytest -q tests/research/test_calendar_hac.py` —
**52 passed in 1.73s**. Across both runs, **173 distinct selected cases passed**.

The existing cross-strategy comparison passes aligned net differences directly
to the shared helper; it does not drop missing slots in this call chain and
requires no business-call change. Its targeted study/risk regressions passed.

## Historical interpretation and scope

Affected behavior is the public daily summary/pair path and simple HAC helper
calls with missing trading slots, plus summary/pair aggregation across independent
folds. The already calendar-preserving `mean_uncertainty` estimand is unchanged.
This synthetic correction does not identify a particular historical financial
result as affected, nor establish when the defect was introduced. Historical
impact requires examining the actual consumer, supplied calendar, missingness,
and segmentation. No historical study rerun is part of this correction.

DSR, PSR, multiplicity, Bootstrap definitions and turnover business callers are
unchanged. Validation is targeted rather than the complete default suite.
