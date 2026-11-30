# Strategy decisions and backtest financial contracts

## Scope

Baseline: `345dde2`. Strategy mathematics, portfolio construction and research
financial statistics are consolidated without merging execution engines. Existing
V1/V2 decisions, order contracts, capital policy, production account journals and
summary/standard/full retention remain the public boundaries.

## Mathematical and execution boundaries

Historical replay already uses native strategy providers; Alpaca packages reach
those same classes through their research-unit planners. Tier-2 Python additionally
maintains V69, V100–V165 and V179/V182 blend rules inside its account loop. The
compiled Tier-2 implementation independently expresses those rules for performance.
Market features may be reused, but each evaluation must receive the particular
account's holdings: entry/stay hysteresis, weak exits, new-entry confirmation and
half-entry sizing are not market-only signals.

The signed cross-sectional constructor and the long-only optimizer have different
state and feasibility contracts. Previous requested targets and membership ages
are not the actual holdings required by optimizer turnover constraints. The frozen
constructor remains an active economic reference; replacing it with repaired
neutrality behavior would change the experiment.

## Financial contract

- Signal knowledge and execution time remain separate. Historical equity and
  A-share orders execute after their causal signal; signed research uses the next
  open with its declared delay. Supplied target rows are rebalance attempts, so
  adding rows can change retries following partial fills.
- Target weights, absolute quantities and quantity deltas retain their existing
  V2 meanings. An omitted symbol, explicit zero and zero delta are distinct.
- Research account models own rounding, capacity, slippage, costs and execution
  sequencing. A-share lots/T+1 and USD-M entry-notional collateral are not a
  common cash-purchase model. Currency balances are not implicitly converted.
- Confirmed USD-M funding is signed cash settlement on inherited inventory before
  same-time orders. Fees and funding remain separate account facts.
- NAV, gross marked exposure, signed net exposure and entry collateral are
  distinct. Default liabilities and valuation-only returns remain observable;
  they are not investable risk observations.
- Risk statistics retain their observation domain, annualization, minimum sample,
  degrees of freedom, downside definition and missing-data policy. Full absolute
  traded notional is not silently converted to half-turnover.
- Retention selection does not participate in decision or account state. Full
  remains necessary for complete execution audit and frozen-result acceptance.

## Implementation and evidence

The repaired cross-sectional construction now lives in `portfolio.construction`;
research imports remain compatible. Alpha-discovery, benchmark and remediation
consumers use the portfolio implementation directly, and remediation provenance
includes its actual source. The old research implementation bodies were removed.
The frozen economic constructor and optimizer constraint solver remain distinct.
Twenty-eight complete target-path comparisons against the baseline matched exactly,
including shortages, ties, missing inputs and holding/adjustment controls. The
related focused portfolio/remediation/campaign suites passed 44 tests.

Shared ordered array rules now serve native strategies and Tier-2 Python rather
than separately maintaining band, confirmation, giveback, Ridge confirmation,
dual-strength, tilt, defensive-entry, tail-budget, reserve and blend predicates.
The original configurable policy branches and causal model checks remain. The
existing frozen-strategy and native Tier-2 suites passed 61 tests; five additional
rule tests cover independent holdings and threshold/tie/missing-risk boundaries.

`metrics.risk` now supplies origin-inclusive compounding, signed drawdown,
zero-hurdle downside RMS and sample beta to historical, crypto and supplement
consumers. Their annualization, sample requirements, return eligibility and ratio
operation order remain separate. Independent-reference numerical differential
coverage passed 182 tests; related existing metric suites passed 34 tests.

The full 2006-11-20–2026-11-20 historical comparison against `345dde2`
passed with exact complete-result equality for V69, V179 and V182: each has 5,032
daily rows and 1,044 target rows, with respectively 1,645, 3,821 and 3,814 fills.
Targets, orders, fills, daily cash/NAV/fees/exposure/returns, attribution, both
benchmark metric dictionaries and account audits match, without tolerance.
Standard and Summary financial reports also match the baseline Full exactly.
Runs use Python 3.14.0, NumPy 2.3.4 and Pandas 2.3.3.

The initial shared-host Full timing sample is 60.184 → 59.878 computation seconds
and 30.625 → 22.234 process CPU seconds. Concurrent validation workloads and host
contention prevent interpreting these single wall-time samples as a speedup.
The complete six-model Tier-2 study also matches every financial field exactly:
three calibration windows, five seeds, convergence prefixes through 4,096,
10,000-path expansion and execution stresses. At eight workers its initial
shared-host wall time is 478.542 → 403.011 seconds. These observations include
concurrent correctness work and do not isolate the mathematical extraction's
performance effect; the compiled account implementation is unchanged.

The first standalone same-path campaign failed before comparison because its
wrapper supplied `indicator_backend` twice after worker backend selection had
become explicit. The driver now overrides both backend keywords consistently;
the repaired campaign passed all 768 identical generated paths across six models,
two seeds and normal/stressed costs and capacity. For each path, all three
accounts' target weights, holdings, signed fill quantities, fill fees, cash, NAV,
drawdown, exposure and cumulative fees/fills match the native backend exactly.
No tolerance was used. All 24 retained cross-sectional account cases passed:
eight accounts under base costs, doubled costs and execution stress. Complete Full
captures match both the baseline and retained evidence exactly; Summary, Standard
and Full agree on financial reports, with Standard execution artifacts and terminal
state matching Full. All ten complete target paths reconstructed through both
source trees also match each other and the retained study exactly. The initial
target-reconstruction attempt omitted the original study entrypoint's derived
`data_range`; supplying that same argument repaired the validation driver without
changing strategy or financial behavior.
Prior P13/P14 reports are reference material, not verification of this change.

The integrated financial and runtime selection passed 158 tests with
`RuntimeWarning` treated as an error. It covers retained-account modes, historical
replay/acceptance, alpha discovery, signed execution, economics, optimizer,
independent and broker-backed Grid, funding/numeric boundaries, registered scans
and Alpaca V69/V179/V182/runtime compatibility. A distribution wheel built
successfully; isolated imports directly from that wheel load both native strategy
providers, shared target mathematics, portfolio construction, alpha discovery and
risk statistics, including the retained frozen-construction dependency.

## Reuse map and extension contract

| Previous implementation | Actual consumers | Shared implementation |
| --- | --- | --- |
| Native V69 band/exit/confirmation and Tier-2 nested rules | Historical replay, native planners, Alpaca adapters, Tier-2 Python | `strategies.target_math`, composed by the existing native classes and account loop |
| Native V100–V165 and V179/V182 blend arithmetic plus Tier-2 copies | V179/V182 historical/runtime providers and Tier-2 Python | Ordered target primitives in `strategies.target_math` |
| Repaired research construction function bodies | Alpha discovery, cross-sectional benchmarks and remediation | `portfolio.construction`; research module retains compatibility exports |
| Repeated compounding, drawdown, downside and beta arithmetic | Historical replay, cross-sectional neutrality and supplement statistics | `metrics.risk` primitives with caller-owned observation policy |

A new strategy implements the existing V1 or V2 strategy protocol, not another
registry. Its decision receives causally available features and that account's
state, then returns the existing target/decision type. Shared V69-family arithmetic
uses aligned float64 vectors in its declared eight-symbol order, a valid-price
mask and the particular account's held quantities; callers own feature preparation
and policy composition. A signed portfolio constructor instead receives aligned
scores, volatility and beta with explicit budget, selection and holding controls.
Its prior requested targets are construction state, not filled inventory. Order
planning converts decisions through existing order/capital contracts; the account
backend alone determines fills and updates cash, positions and NAV.

The compiled Tier-2 rules remain an independently implemented optimized backend,
verified through identical-path account traces rather than Python callbacks. The
frozen constructor remains an active economic reference, the optimizer retains
its constrained long-only solver and receipts, and production Decimal account
boundaries remain separate from float64 research mathematics. Native pandas and
Tier-2 nonfinite-feature policies and compact/full-universe reduction order are
explicit caller choices; consolidation does not normalize those financial inputs.

## Sequential paired measurement

After the concurrent correctness campaigns ended, fresh processes ran baseline
then current over the same three-strategy, twenty-year Full workload, with numerical
libraries fixed to one thread. Financial reports matched exactly.

| Measurement | Baseline | Current |
| --- | ---: | ---: |
| Computation seconds | 24.132 | 13.524 |
| Process CPU seconds | 23.484 | 13.141 |
| Total task seconds | 24.304 | 13.637 |
| Peak private bytes | 242,634,752 | 243,482,624 |
| Peak working-set bytes | 222,412,800 | 222,404,608 |
| Serialized result bytes | 2,410,991 | 2,410,991 |
| Observed host CPU percent | 19.6 | 18.9 |

This pair measured 44.0% less computation wall time and 44.0% less process CPU;
private-memory peaks were essentially unchanged. It is one sequential baseline-first
sample, not an order-balanced statistical estimate. The earlier shared-host samples
are retained above as separate observations. Both runs used Python 3.14.0,
NumPy 2.3.4, Pandas 2.3.3 and Windows 11. The baseline executed an export of
`345dde2`; current executed this change's uncommitted source. The benchmark's Git
field records the worktree HEAD (`345dde2`) for both, not the current source state.
The optimized Tier-2 kernel is unchanged and its complete-study timing remains the
shared-host observation reported above.

## Runtime migration rejection regression

Extracting `strategies.target_math` adds that module to the V69/V179/V182 compute
closures. P11-04 qualification correctly rejects this unqualified current candidate
at the closure gate, before checking exact historical source pairs. The installed
runtime test now asserts the exact added module, no removed modules and its source
identity before requiring the closure rejection. The external-package case retains
its unchanged-closure and exact-source-pair rejection. Fixed historical endpoints
still qualify positively with the same generated package; package identity,
economic upgrade rejection and deployment binding checks remain exercised.
Migration conditions, qualification hashes and allowlists are unchanged.

Before repair, the five real-package scenarios reproduced three failures and two
passes. After repair, the complete runtime migration suite plus P11-01 runtime and
review-fix admission, P11-04 admission, deployment, package-failure and signal-package
regressions passed **231 tests on Python 3.13** (708.07 seconds) and **231 tests on
Python 3.14** (718.04 seconds).
