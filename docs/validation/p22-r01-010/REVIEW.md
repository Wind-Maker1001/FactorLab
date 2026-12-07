# Independent review

Independent mathematical and code review examined static source material for the queue algorithm, Pandas adapters and native loader, separately from the implementation's own Decimal and financial comparisons.

## Findings and corrections

1. **Reference origin subtraction overflow.** Finite inputs `[-1e308,1e308]` against `[-1e-308,1e-308]` have finite covariance near 2, but directly subtracting the first x can overflow. Reference now normalizes each axis by a power of two before centering.
2. **Reference numerator overflow.** Self-covariance of `[1e154,-1e154,0,0]` is representable although its unnormalized product sum overflows. Normalization and division before final rescaling correct this. Tests compare with Decimal using relative error and zero absolute tolerance.
3. **Final rescaling exception.** `math.ldexp` raises for an unrepresentable covariance while native float64 conversion yields infinity. Reference uses NumPy floating-point rescaling with matching overflow semantics; a dedicated test requires infinity from both paths.
4. **Duplicate matrix columns.** Selecting a market input by a duplicate label produces a DataFrame instead of a Series. Matrix construction now selects columns positionally; the duplicate-column result is checked against Pandas layout.

The native compiler explicitly establishes extended-range accumulation through a compile-time exponent assertion and Windows x86-64 long-double option. This prevents compiler-specific exponent range from silently changing the finite-output contract.

The mathematical review found queue expiration, saved-prefix selection, counts and centered merging consistent. Native-loader review found no further concrete publication, ctypes ABI or cache defect in the supplied implementation.

## Numerical interpretation

Review also identified an ill-conditioned mixed-scale window, x=`[1e308,1e-308,-1e-308]`, y=`[0,1e308,-1e308]`. Its tiny cross-covariance relative to enormous marginal variances cannot be promised relative accuracy by these finite-precision moment algorithms. The numerical contract therefore reports both relative and variance-condition-scaled error; it does not assert exact arithmetic for arbitrary cancellation across the entire float64 exponent range. This is distinct from the well-conditioned near-constant self-covariance defect under repair.

## Regression record

The first numerical suite passed 28 tests. Combined regression initially exposed two obsolete bitwise-Pandas assertions; a later run exposed portfolio weights depending on the same corrected arithmetic. Only affected values use strict numeric tolerances; unrelated factors, market primitives, zero-target masks and native/Python account equivalence retain exact checks. Final directed source regression passed 84 tests, including the added review counterexamples. Additional financial/backend consumer regression passed 84 tests. The fixed-commit installed wheel passed 34 tests on Python 3.13 and 34 on Python 3.14; both imported from site-packages with checkout paths disabled. XML evidence and `installed-acceptance.json` identify these runs. Initial additional-consumer attempts required installing the existing YAML/calendar dependencies; the completed run passed with 24 existing Pandas concatenation FutureWarnings.
