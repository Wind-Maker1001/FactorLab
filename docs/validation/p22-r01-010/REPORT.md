# P22-R01-010 — stable rolling covariance

## Root cause

The original kernel computes E[XY] − E[X]E[Y]. Its operands can be order one while their difference is 1e-18, below binary64 resolution. The same failure occurs in Pandas rolling covariance; matching that implementation is not a numerical correctness oracle.

## Implementation and current evidence

The candidate uses centered prefix moments in a two-stack queue. Expiration selects a saved prefix rather than subtracting an expired observation's contribution. Each input is added at most twice; total work is O(NM), with O(W) per-column scratch reused across assets. Strict C++17 compilation follows the existing optional Zig/ctypes cache pattern. The compiler is not a production dependency; absent compiler emits an explicit performance warning and selects a centered two-pass reference.

Final source regression passed 84 tests, including the original counterexample, 20,000-observation histories, a 1e100 sample leaving a near-constant window and independent review's exponent-boundary cases. Historical bitwise-Pandas assertions for affected outputs were replaced with strict numerical comparisons; unaffected values and zero-target masks retain exact checks. Review identified and corrected reference overflow and duplicate-column issues; see REVIEW.md.

Performance and representative financial comparisons completed successfully; their final records are bound to fixed implementation commit `13f0f0039122ad3bf3d8731e659b2a84178a8ba2`. Additional consumer regression passed 84 tests. The wheel built from that commit passed 34 installed-package tests on Python 3.13 and 34 on Python 3.14, with interpreter isolation and checkout Python paths disabled. Its covariance C++ source is included in the wheel. Linux x86-64 strict cross-compilation succeeded; the acceptance receipt distinguishes that build evidence from Linux runtime execution.

The original input now returns `1.0000000544584414e-18`, versus high-precision `1.0000000544584412e-18`, rather than zero. The correction preserves the full-window sample financial definition and does not add a mandatory production compiler. See NUMERICAL_VALIDATION.md for error interpretation, PERFORMANCE.md for measured latency/memory and IMPACT.md for historical evidence boundaries. The independent review and fixed-commit installed acceptance support closing P22-R01-010; the original DEFERRED decision is retained in its finding history.
