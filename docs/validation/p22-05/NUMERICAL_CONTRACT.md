# Fixed-income numerical contract

## Scope and units

Only non-defaulted bullet fixed-coupon and zero-coupon bonds, with no embedded
options, ex-coupon entitlement, floating reset or amortization, are admitted.
Instrument identity must represent that restricted contract. Irregular first or
last periods are rejected rather than approximated. Face and quantity multiply;
prices are quoted per 100 face, whereas accrued interest, PV, DV01 and scenario
P&L are currency amounts. All rates and shifts are decimal, so 1 bp = 0.0001.

Yield discounting and coupon accrual are separate contracts. Coupons use the
selected accrual basis, including regular-period ACT/ACT ICMA. A yield is annual
nominal compounded 1, 2, 4 or 12 times, with a strictly positive base `1+y/m`.
The discount exponent is `m * year_fraction(settlement, adjusted_payment)` under
an explicit ACT/365F, ACT/360 or Eurobond 30E/360 time basis. This is not an
implicit market-specific street-yield convention. Macaulay duration is the
PV-weighted discount time, modified duration is Macaulay/(1+y/m), and convexity
is `sum(PV*t*(t+1/m))/PV/(1+y/m)^2`. YTM quotes require that same convention.
ACT/ACT ICMA coupon accrual does not imply an ICMA street-yield exponent.

30E/360 means Eurobond, not 30/360 US or 30E/360 ISDA. ACT/ACT ICMA supports
only a single regular reference coupon period at a time. Schedules are anchored
backward from maturity, preserving the anchor day or explicit month-end rule;
issue must fall exactly on the schedule. Coupon accrual is on unadjusted dates.
Principal is paid once, on the adjusted maturity payment date.

## Dates, entitlements and calendars

PaymentCalendar declares complete business dates and inclusive coverage; absence
inside coverage means non-business day. Stock benchmark observations alone do
not establish payment-calendar completeness. The TradingCalendar adapter is
usable only after the caller establishes payment-calendar suitability.
Following, modified following, preceding and unadjusted conventions are explicit;
missing adjustment coverage is an error. Payment adjustment must preserve ordering.

Settlement-date payments are excluded; no ex-coupon trading is modeled. With a
delayed payment, the full unpaid accrued coupon remains accrued until payment;
new-period accrual may coexist. With an early adjusted payment, that coupon is no
longer accrued after payment. Settlement ranges from issue through final adjusted
payment inclusive. At final payment, price and accrued are zero, duration and
convexity undefined, and YTM is unavailable. There is no funding receipt ledger:
all cashflow rows carry SCHEDULED_NOT_OBSERVED.

## Solving

Brent's bracketed solver is used; the caller supplies a bracket wholly inside
y > -m. No search silently widens it. Positive dirty price and remaining flows
are necessary. At least one positive cashflow must have positive discount time;
30E/360 can collapse adjacent calendar dates to zero time, in which case a yield
cannot be identified. A clean price can be negative if dirty remains positive. Invalid
domain, no sign change, overflow and exhausted iteration budget surface as failed
solves. The default bracket is [-0.5, 1.0], absolute yield tolerance 1e-12 and
100 iterations, not a claim that every possible yield lies in that interval.

## Curves

Curves anchor DF(0)=1 and use ACT/365F times from the as-of calendar date.
Intraday cash settlement is outside scope. Timestamps must include offsets and
construction cannot precede quote time. Positive discount factors are required;
monotonicity is not imposed because negative forwards are possible.
Interpolation is linear in log DF; extrapolation is rejected. Zero and forward
rates require explicit simple, periodic or continuous compounding. They are
model estimates, not transaction observations.

Direct construction accepts homogeneous DF or zero-rate quotes with instrument
identities. Bootstrap accepts spot-start deposits (explicit accrual fraction)
and regular par-coupon tenor contracts. Every earlier coupon tenor must already
be calibrated. It does not infer missing calendars, settlement lags, quote type,
stubs or coupon nodes; in particular par yields cannot be relabeled zero rates.
This restricted tenor bootstrap is not a general market-bond bootstrapping engine.

Market qualification is caller-declared numerical metadata, not an admission
certificate. The registered study currently rejects REAL_CANDIDATE valuation
until a source adapter binds licensed market quote, time and instrument receipts.
DATA_LIMITED audits remain executable and do not substitute controlled curves.
The existing DataVersionStore is specialized to normalized bars/funding; its
crypto source contract is not reused as bond provenance. DataHub's explicit-source
routing and knowledge-cutoff semantics remain unchanged: no bond capability is
advertised on an equity/crypto adapter. Existing market-economics quantity and
currency conversions describe linear/inverse trading contracts and Decimal ledger
amounts, not coupon-bearing securities; they are not coerced into bond face,
nominal-yield or payment-calendar contracts. The numerical layer uses floats with
explicit units and independent tolerance checks, not money-ledger arithmetic.

## Risk and portfolios

Yield DV01 is positive money loss per +1 bp tangent; price change is approximately
-DV01 per bp increase. Curve duration/convexity use central full revaluations
under continuous-zero shifts and are distinct from YTM duration. Key-rate DV01
bumps each non-anchor zero node and keeps log-DF interpolation; overlapping
key-rate exposures sum to parallel exposure only to finite-difference accuracy.
Twists are linear from the first to last quoted tenor; negative short and positive
long shifts steepen a flat curve, the inverse flattens it. Scenarios preserve the
valuation time, so P&L excludes carry, roll-down, defaults and realized trading.

Positions are long-only and have unique bond identities. Single-currency amounts
aggregate; multi-currency calls reject rather than invent FX. Yield duration and
convexity are market-value weighted, and monetary DV01 sums. Two-asset matching
solves PV and duration equations and reports long-only feasibility and a local
parallel convexity condition; this is not general immunity to nonparallel changes.
Matched-yield spreads require explicit bond/benchmark and benchmark-curve identities and matching
maturity, timestamp, currency and yield convention. They are not pure credit-risk
attribution, a Z-spread, or default probabilities.
