# Single-period PortfolioOptimizer

```python
import pandas as pd
from factorlab.portfolio import OptimizationInput, OptimizerConfig, PortfolioOptimizer

covariance = pd.DataFrame([[0.0001, 0], [0, 0.0004]],
                          index=['A', 'B'], columns=['A', 'B'])
result = PortfolioOptimizer(OptimizerConfig(max_weight=0.9)).optimize(
    OptimizationInput(symbols=('A', 'B'), decision_time='2026-01-05',
                      covariance=covariance, covariance_as_of='2026-01-04'))
```

## Objectives and units

All risk uses simple decimal returns over `return_period`; weights are NAV fractions.
`investment` is an exact security budget and cash is `1-investment`. Cash has zero
stochastic risk in this one-period model, not an inferred risk-free yield.

| Objective | Minimized quantity |
|---|---|
| `equal` | No solve: exact equal allocation times investment |
| `score` | No solve: exact nonnegative score proportions times investment |
| `minimum_variance` | `wᵀΣw` |
| `mean_variance` | `risk_aversion/2 * wᵀΣw - μᵀw` |
| `minimum_active_variance` | `(w-wb)ᵀΣ(w-wb)` |
| `active_mean_variance` | `risk_aversion/2 * (w-wb)ᵀΣ(w-wb) - μᵀw` |

The last linear term is equivalent to `-μᵀ(w-wb)` up to a fixed constant. Both mean
objectives require explicit `expected_returns` and `expected_return_definition`.
The active mean objective additionally requires `ReturnCalibration(method,
trained_through, return_period, parameters)`, identifying the score calibration or
direct forecast model. The cutoff must not exceed the decision. Supplying metadata
is a caller declaration, not a statistical validation of the calibration.
Uncalibrated scores are never scaled into returns or used in mean objectives.
Original mean-variance callers retain their existing definition-string contract.

Equal/score allocations are not projected onto a feasible set. If their exact
weights violate any constraint, optimization fails. Every objective requires risk
so a successful result always reports estimated variance.

## Risk estimators and time

Supply exactly one of:

- Labeled `covariance` with `covariance_as_of`.
- Complete `returns` with at least two ordered unique timestamps; this retains
  the original sample covariance with `ddof=1`.
- `risk_model`, a `DenseRisk` or `StatisticalRisk` produced by `estimate_risk` or
  explicitly constructed with `RiskMetadata`.

Risk asset labels cover precisely the union of target `symbols` and explicit
benchmark symbols. All risk observations/as-ofs must be no later than the decision;
periods must agree. Naive optimizer timestamps mean UTC, aware timestamps are
converted to UTC. `ExecutionFeedback` continues to use its existing naive local
A-share clock: callers must prepare one consistent clock convention before entry.
Time cutoffs do not certify vendor historical availability.

```python
from factorlab.portfolio import estimate_risk

risk = estimate_risk(training_returns, method='pca', factors=5,
                     as_of=decision_time, return_period='daily')
```

The caller chooses the training window explicitly; no implicit rolling selection
or annualization occurs. Estimators center every asset:

| Method | Covariance normalization | Target / representation |
|---|---|---|
| `sample` | `n-1` | Sample covariance |
| `fixed` | `n-1` | `(1-a)S+a diag(S)`, `shrinkage=a` |
| `ledoit_wolf` | `n` | sklearn LW 2004, target `trace(S)/p * I` |
| `oas` | `n` | sklearn OAS large-p approximation, same identity target |
| `pca` | `n-1` | `B F Bᵀ + diag(D)` from thin SVD |

sklearn OAS omits the original Chen et al. finite-dimensional `2/p` corrections.
Its version is recorded as `sklearn-<version>:oas-large-p`; it is not the Qlib
v0.9.7 implementation, whose executable formula differs from its own documentation.
LW/OAS use the existing research extra, with no new solver dependency.

Missing data defaults to rejection. Explicit `missing='complete_rows'` drops whole
rows with NaN, recording the count and actual training start/end; infinity always
fails. Pairwise covariance, zero filling, and hidden ridge are not used. Metadata
includes method/version, as-of, asset order, observation count, training interval,
ddof, centering, missing policy, shrinkage coefficient and target.

PCA has `1 <= factors <= min(n-1,p)`. `B` contains orthonormal statistical asset
loadings, `F=diag(s²/(n-1))`, and `D` is each reconstructed residual's variance
using the same `n-1`. Residual cross-covariance is discarded, not claimed to vanish
empirically. Factors are not fundamental/economic styles. SVD signs are canonical;
equal-eigenvalue subspace rotations can still differ across numerical libraries.
`matvec`, `variance`, and the optimizer use the decomposition directly. `to_dense`
is explicit. Thin SVD can itself require quadratic memory when both dimensions
are large; SLSQP/HiGHS also retain their own dense solver/constraint costs.

Supplied dense covariance and factor covariance are checked for symmetry and PSD.
Roundoff tolerance is `1e-10*max(abs(matrix))`; within tolerance, symmetrization and
negative eigenvalue clipping are numerical normalization. Material indefiniteness
fails. Singular and zero risk are legal. Optimizer `shrinkage=a` remains an optional
additional diagonal shrink of the supplied risk, including structured risk without
densification; leave it zero when the input is already the desired estimator.

## Benchmark, exposures, holdings and constraints

`benchmark_weights` is a long-only labeled Series with sum at most one, explicit
`benchmark_as_of` and `benchmark_definition`. Omitted risk-universe assets have zero
benchmark weight; benchmark-only assets have fixed zero target weight and retain
all active-risk cross terms. Benchmarks are never renormalized or rescaled to the
security budget. Include nonzero benchmark components even when not investable.

- `max_weight` and `investment` retain their original meanings.
- `minimum_weights` are partial security floors, not exact no-trade weights.
- `locked_weights` are exact partial weights, require actual `previous_weights`,
  and must agree with them. Include untradeable holdings among target symbols;
  an out-of-universe locked holding fails rather than being liquidated.
- `benchmark_weight_deviation` bounds every security's absolute active weight,
  including benchmark-only assets.
- `industries` labels every risk asset. `industry_bounds` constrain target industry
  NAV fractions; `industry_deviation` intersects them with symmetric deviations
  around benchmark industry exposure. When benchmark weights are present, exposure
  is derived from them and supplied `benchmark_industries` must agree. Legacy
  explicit industry benchmark exposures remain supported without weight input.
- `exposures` is a risk-asset × named-exposure DataFrame, with
  `exposures_as_of` and `exposures_definition` specifying units and provenance.
  `exposure_bounds` bounds `Eᵀw`; `active_exposure_bounds` bounds `Eᵀ(w-wb)`.
  These permit signed style values and industry dummy columns without interpreting
  PCA factors as styles. Industry constraints use the same interval assembly.
- `beta_bounds` constrains portfolio Beta. Either supply labeled `betas` with
  `beta_as_of` and `beta_definition`, or provide a benchmark and derive asset Beta
  as `Σwb/(wbᵀΣwb)`. Zero benchmark variance rejects the latter definition.
- `tracking_error_limit` bounds same-period `sqrt((w-wb)ᵀΣ(w-wb))`.

Turnover is `sum(abs(target_security_weight-actual_previous_security_weight))`,
excluding cash. An internal switch counts as 2; cash entry counts as 1. Securities
only in previous holdings are liquidated and counted; absent target previous weights
mean zero. A turnover limit requires explicitly supplied previous holdings (an empty
Series means cash). Never substitute previous targets for actual post-fill holdings.
`ExecutionFeedback` continues to obtain these from the existing account snapshot
and to supply share-lock floors; explicit exact locks can be supplied separately.

## Results and failure semantics

Results retain target/cash weights, absolute variance/volatility, turnover, industry
exposures, constraint checks, library versions and canonical config/input identities.
With a benchmark they also expose union-indexed active weights, active variance and
period TE. `annualized_tracking_error` exists only with explicit `periods_per_year`.
Results include portfolio Beta and absolute/active linear exposures when available.
Result Series/mappings are caller-owned values; numerical ties need not yield unique
weights or bitwise identical answers across library versions.

HiGHS checks the original linear feasible set. SLSQP uses analytical gradients and
positive objective scaling. A TE cap first solves minimum active variance in that
same linear set, then adds the original nonlinear cap for the requested objective.
No cap or turnover constraint is removed on failure. No clipping, rounding,
small-weight deletion or renormalization is performed. Final raw weights are
revalidated against every original constraint within the absolute weight/TE
`tolerance` (default `1e-8`).

`OptimizationError.status` is `invalid_input`, `infeasible`, or `solver_failed`.
`diagnostics` includes named linear bounds, holding bounds/budget and available solver
status or minimum attainable TE; it is not a claimed minimal infeasible subsystem.
A failure returns no target. The optimizer does not submit orders or estimate fills.

## Frozen risk comparison

`factorlab.experiments.structured_risk_study.compare_risk_models` accepts predeclared
decision templates and reuses `ExecutionFeedback`, the existing incremental A-share
account, execution-risk attribution, SearchEvidence, paired HAC, Stationary Bootstrap
and Holm correction. Only risk estimates change across sample/fixed/LW/OAS/PCA arms;
all use the same forecasts, calendar, constraints, execution rules and costs.
Failed arms stay in the search family and stop without fallback or manufactured
subsequent returns. The report retains target/fill deviations and explicit costs,
not unconstrained shadow prices. Synthetic runs are engineering evidence only;
nonempty real-data qualification gaps return `DATA_LIMITED` before execution.
Public cross-platform/model comparison orchestration remains a separate concern.

See [P20-04 validation](https://github.com/Wind-Maker1001/FactorLab/blob/e7ef844b9c6a2230e86caee437426fdb26b29dcd/docs/validation/p20-04/REPORT.md) for data qualification,
numerical differential tests and actual bounded performance measurements.

NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED
