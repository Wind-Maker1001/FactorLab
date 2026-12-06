# Economic definitions

## Units and contracts

Let signed native quantity be q, multiplier m, and price P quote units per base
unit. Native quantity units are explicit: contract count, base or quote face.

| Product/native unit | Base exposure | Quote notional | PnL |
|---|---|---|---|
| Linear/contracts | q m | abs(q m) P | q m (P1-P0), quote |
| Linear/base | q | abs(q) P | q (P1-P0), quote |
| Inverse/contracts | q m/P | abs(q m) | q m (1/P0-1/P1), base |
| Inverse/quote | q/P | abs(q) | q (1/P0-1/P1), base |

Linear m is base/contract; inverse m is quote/contract. Holding fixed base quantity
is not holding fixed inverse-contract face. Conversion functions require positive
prices; unsupported fixed-unit PnL combinations reject rather than quietly change
the economic position. Base-to-native conversion is the inverse at the same price.

`normalize_market_quantity` standardizes one volume or OI observation only with
historically qualified terms and a conversion price. A current multiplier can be
used in an explicitly labeled sensitivity calculation, but does not qualify a
historical volume. Quote turnover/base quantity conversions using a sampled price
are not certified turnover-weighted executed volumes. No cross-venue raw-count
aggregation is defined. Missing conversion evidence stays unqualified.

Prices and quantities round on the actual tick/lot lattice, including steps such
as 0.25. Rounding direction is explicit. Minimum-notional tests operate in quote
currency; an unavailable minimum is unknown, not zero.

## Settlement and holding costs

A signed funding scenario payment is -Q P r for a linear position in base units Q.
The observed per-event rate r is not a rate per fixed eight hours. Each event
retains its exact UTC time and rate. The study uses the existing replay convention:
funding precedes trades at an identical timestamp. Inception-flat events remain
in the report with zero scenario payment; events beyond the declared account
window remain visible with unknown payment and are not included in window PnL.
Missing events are not synthesized. Observed-only sums do not prove complete
actual funding income.

When supplied, an observed settlement mark takes precedence. Otherwise the price
is the latest completed hourly candle close; it is labeled a proxy. No intra-hour
close is used before its candle completes. At inception with no preceding close,
the initial open is a flat-position proxy only. Public-rate scenario calculations
are not exchange-confirmed `FundingEvent` records.

Transaction fees are nonnegative and deducted once. Impact is embedded in replay
fill prices: `reference_price_pnl - impact = actual_fill_price_pnl`. It is not
subtracted again from actual-fill PnL. Funding is signed; financing/borrowing costs
are nonnegative, interest income positive. Scenario financing integrates each
observed open-price notional over its actual elapsed interval / (365*86400).
Borrowing applies only to shorts in the declared sensitivity; it is not an
assertion that a perpetual short actually requires a spot borrow.

## Closed attribution

For one native settlement currency and zero external flow:

`account_NAV1 - endowed_capital = actual_fill_price_PnL + funding - fees`.

The independent check reconstructs price PnL using existing `account_fill` with
fees excluded from basis, then compares it with existing replay NAV. Float export
rounding is tolerated at 1e-7 native currency units. Financing, borrowing and
interest produce a separate economic-value projection, not another cash ledger:

`economic_NAV1 = account_NAV1 - financing - borrowing + interest`.

The price parent can be decomposed into a common-underlying reference and a
spread/basis residual. These are children, never extra top-level PnL. The real
sample uses first-venue perpetual price as the observable reference; it is not
called spot/index basis. Entry rounding remains explicit in the residual.

For a native value V and reporting FX X (report units/native unit):

`Δ(VX) = ΔV*X0 + V0*ΔX + ΔV*ΔX`.

The generic decomposition exposes the interaction separately. The study allocates
the interaction to asset PnL: `asset = ΔV*X1`, `FX = V0*ΔX`. These sum to reporting
value change. FX observations identify source, source version, effective time and
availability; unmatched times or unavailable knowledge return unknown. Stablecoin
parity is never inferred. Explicit FX scenarios are sensitivities, not historical
FX observations. Finite Decimal arithmetic comparisons use a declared tolerance
when cancellation changes the final context digit.

## Capital and comparison

Each venue starts with separately endowed capital. No balance transfers, shared
collateral, cross-venue margin offset or transfer financing are modeled. Daily
observations retain native account NAV, fees and funding; scientific qualification
remains DATA_LIMITED even when the numerical scenario reconciles.

A portfolio-risk consumer must match currency, return interval/calendar, valuation,
and availability before using net returns. These public datasets do not certify
historical publication availability, so they are not automatically promoted to
P21-02 point-in-time allocation inputs. Hourly volume is not P21-03 executable
depth or an impact calibration. P19-09 stress adapters remain the place for native
strategy stress; economics exports do not fabricate missing stress evidence.
