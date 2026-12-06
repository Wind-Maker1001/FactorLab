# Independent numerical validation

Each interpreter completed 66 comparisons with no tolerance failures. Exact
actual/expected values and per-comparison tolerances are recorded in
`numerical-py313.json` and `numerical-py314.json`.

The comparisons are independent in three ways:

- A geometric coupon sum prices a par bond, and a single-power formula prices a
  zero bond; neither calls the project cashflow discounting implementation for
  the expected value.
- Central price differences verify analytic modified duration and convexity at
  negative and positive yields. These use a 1 bp step with absolute duration
  tolerance 1e-6 and convexity tolerance 1e-5. Unit tests separately validate
  money DV01 and summed key-rate versus parallel exposures.
- QuantLib 1.40 computes coupon schedules, accrued amounts, yield NPV, modified
  duration, convexity and log-linear discount interpolation. All four coupon
  frequencies (annual, semiannual, quarterly, monthly) and all four supported
  accrual bases are compared for total coupons and settlement accrued interest.
  Settlement exclusion, null-calendar payments, ACT/365F yield time and nominal
  semiannual compounding are matched explicitly for yield-risk comparisons.

The QuantLib binding overload for duration requires the scalar yield/day-counter
signature when supplying both settlement and NPV dates. The validation script
uses that signature; this avoids accidentally testing a different NPV date.

| Environment | Comparison wall time | Peak process working set |
| --- | ---: | ---: |
| CPython 3.13.9 Windows AMD64 | 2.304 s | 100,470,784 bytes |
| CPython 3.14.0 Windows AMD64 | 3.048 s | 103,153,664 bytes |

These timings cover comparison work after reference-library imports. Peak working
set includes the process and imported libraries; it is not an incremental-memory
estimate. Numerical dependency versions are QuantLib 1.40, SciPy 1.16.3,
NumPy 2.3.5 and psutil 7.2.2.

QuantLib is a reference for matching contracts, not a way to certify unsupported
street-yield variants, irregular coupons or market provenance. All these tests
are controlled numerical evidence. Installation-state research and data
qualification are recorded separately.
