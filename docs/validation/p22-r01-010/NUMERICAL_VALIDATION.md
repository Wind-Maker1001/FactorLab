# Numerical contract and independent validation

## Contract

Inputs are an N×M float64 asset matrix and N-element market vector. Time is axis zero. Window W requires W finite pairs, and covariance divides the centered cross-product by W−1. W=1 and incomplete windows produce NaN. Either NaN or infinity invalidates the corresponding pair. There is no forward filling, calendar compression, future observation, clipping of covariance or change of asset order. Pandas adapters outer-align calendar labels before calculating, including Series results and rolling matrix layout.

Because minimum observations equal window length, an asset's eligible covariance window contains exactly the same observations as both its own and the market's variance window. A missing asset observation invalidates its covariance even if market variance exists. Beta division, zero-variance treatment, clipping limits and residual-volatility formulas retain their existing financial definitions.

## Algorithm

For each stack prefix, retain count n, origins ox/oy, mean offsets mx/my and centered cross-product C. Adding a finite pair updates offsets with Welford's centered recurrence. Combining disjoint prefixes A/B uses

`C = CA + CB + (meanBx−meanAx)(meanBy−meanAy) nA nB / (nA+nB)`.

Mean differences are evaluated as origin differences plus offset differences; no order-one raw product is subtracted from another order-one product. Origins are local to each aggregate, not a global shift intended to hide a particular counterexample.

The queue consists of incoming and outgoing stacks. When the outgoing stack empties, rebuild its prefixes in reverse order from the incoming observations. Expiration simply chooses the previous prefix. Every observation is incorporated at most twice; no inverse moment update and no historical error survives an observation's complete departure through an inverse subtraction. O(NM) amortized time and O(W) scratch per reused asset workspace follow directly.

Native accumulators require extended exponent range (`LDBL_MAX_EXP >= 2048`). Windows x86-64 Zig explicitly uses `-mlong-double-80`; Linux x86-64 uses the ABI default. Strict floating-point options disable fast-math and contraction. The Python double-pass path uses power-of-two normalization, compensated `math.fsum`, window-local centering and floating-point rescaling to prevent intermediate overflow when the final covariance is representable. Unrepresentable output overflows to infinity consistently with native float64 conversion.

## Independent oracles and tolerances

`tests/research/test_stable_covariance.py` uses Decimal arithmetic over the actual binary64 inputs, not decimal approximations of their intended source values. The evidence driver uses 120 digits. A separate two-pass implementation is compared with the streaming algorithm. Pandas is retained only as the old baseline and for label/layout compatibility.

Errors include absolute error, relative error for nonzero covariance and condition-scaled error `abs(error)/(sqrt(varX)*sqrt(varY))`. The latter is essential for near-zero cross-covariance: relative error of an almost cancelling cross-product is inherently ill-conditioned. It does not imply relative accuracy across every adversarial full-float64-range cancellation. In particular, mixed axes spanning approximately 1e616 can hide order-one covariance among enormous cancelling terms; finite-precision central moments do not promise exact recovery there. The original near-constant case is well-conditioned self-covariance and must pass relative tolerance with zero absolute tolerance, so returning zero cannot pass.

Coverage includes constants, original near-constant input, offsets 0/1/1e12, fluctuations down to 1e-150 and up to 1e150, positive/negative/zero covariance, irregular and differently positioned NaN/Inf, insufficient samples, 42/63-day windows, multiple assets, contiguous/Fortran/strided layouts, 20,000 observations, a 1e100 outlier leaving a near-constant window, translation/scaling/symmetry/self-variance, and float64 exponent-boundary examples identified during review. Duplicate-column matrix and outer calendar alignment regressions are explicit tests.

## Selection

The old noncentered algorithm loses the original covariance completely. Straight add/remove Welford also fails the stringent near-constant comparison and leaves severe residual error after a large observation departs. The two-stack method avoids that inverse-deletion failure. Machine-readable results are in `numerical.json`; directed tests are in `regression.xml`.

Existing Pandas rolling covariance shares the defect. NumPy/SciPy centered batch covariance offers no drop-in O(NM) rolling covariance with this window contract; using it per window would be O(NMW). The existing optional Zig toolchain therefore supplies the small native kernel rather than adding a mandatory numerical dependency or new compilation framework.
