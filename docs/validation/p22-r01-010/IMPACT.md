# Financial consumers and historical impact

## Actual call graph

`compute.rolling.covariance` is imported directly by `research/external_validation/tier2_indicators.py`. Its 42-day output enters idiosyncratic residual volatility, the cross-sectional high-volatility flag and V69 targets. Its 63-day output enters clipped Beta, residual returns, 10-day relative return, 42-day residual score and downstream V179/V182 strategy inputs. Tier-2 Monte Carlo's array indicator path therefore inherits this defect.

The original Pandas indicator path in `external_validation/monte_carlo.py` uses the same unstable Pandas formula, rather than an independent centered truth. Both graph entry points now use the corrected primitive. Independent numerical truth remains Decimal/two-pass, not agreement between those two graph entry points.

`compute.operators.beta` and price covariance had the same confirmed Pandas counterexample and now reuse the stable primitive. Consumers include market factors (Beta, lagged residual reversal and idiosyncratic volatility), alpha-discovery residual mechanisms, multi-mechanism portfolio covariance ceilings and Qlib monthly Ridge residual features/labels. Ridge's own estimator, features, label horizon, coefficient clipping and maturity rules are unchanged. Existing Ridge artifacts retain their identity; they are not retrained by this repair.

`research/cross_strategy/diagnostics.py` used Pandas rolling matrix covariance and now builds the same pairwise layout with the corrected primitive. Its nonrolling estimated risk, Euler decomposition, tail metrics and correlation estimators are not replaced. Duplicate asset labels are preserved positionally in the generic covariance matrix adapter.

## Same-class legacy implementations, retained separately

Direct Pandas rolling covariance also occurs in `research/cross_sectional_benchmarks.py`, `cross_sectional_economics.py`, `cross_sectional_remediation.py` and `multi_mechanism_overlay.py`. These are separate benchmark/frozen economic replay paths rather than callers of the array function. Their mathematical implementation shares the counterexample, but this repair does not silently rewrite frozen replay evidence or run those historical studies. TODO: Any future recomputation of these frozen studies must explicitly select corrected covariance and assign a new result identity; their existing historical results remain original evidence. The common live financial operators are corrected without a repository-wide `.cov()` substitution.

## Unaffected implementations

Centered batch `numpy.cov` in Monte Carlo calibration, metrics Beta, parameter-surface statistics, bootstrap influence calculations and risk-budget construction does not use the defective rolling raw-moment subtraction. The cross-strategy study's batch DataFrame covariance and portfolio factor covariance are also not direct consumers.

`tools/research/benchmark_p14_01_cuda.py` is an explicitly nonfinancial experiment. Its kernel calculates per-window means and centered products in O(NMW), not raw-moment subtraction. It is neither selected by `resolve_rolling` nor an enabled financial GPU backend. It remains experimental; no CUDA backend is introduced by this repair.

## Directed financial comparison

`impact.json` compares the unmodified old formula, independent two-pass computation and final native primitive on normal synthetic returns, cancellation-sensitive near-constant returns, retained P14 history warmup and one history-calibrated path each from synchronous moving-block bootstrap and correlated GBM. This is five representative inputs, not a full campaign, 24-variant rerun or replacement of prior P14 evidence.

Comparison includes 42/63-day covariance, Beta, residual return/score, residual volatility, target weights, signed executed quantities, cumulative fill counts, fees and NAV traces. Two-pass/native traces must agree numerically and have exactly identical execution directions and fill counts. Tiny differences in fractional share quantities are measured, not incorrectly required to be bitwise identical.

The warmup-only retained history establishes rolling input impact rather than post-warmup financial outcomes; the two generated historical-calibration paths supply the 252-session account comparisons. Normal market differences are evaluated at their actual absolute scale; near-constant covariance corrections are checked against independent centered arithmetic. Machine-readable per-case values distinguish numeric output corrections from propagated decisions.

Across the five directed inputs, the maximum old/native NAV difference is `4.0745362639427185e-10`; the maximum independent-reference/native difference is `3.4924596548080444e-10`. The independent-reference comparisons preserve every fill direction and cumulative fill count. The near-constant case corrects covariance while all three account traces remain unchanged. These are floating-point-scale normal-market changes and a validated cancellation correction, not evidence for changing a financial estimator.

No prior result is overwritten. The directed historical-calibration inputs provide no evidence requiring a broad historical recomputation. Future reruns identify this source change explicitly rather than claiming old bitwise-Pandas identity.
