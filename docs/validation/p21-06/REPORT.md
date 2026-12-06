# P21-06 market economics

## Economic boundary

The research layer associates existing venue-qualified `exchange_history.Contract`
identities with effective-dated economic terms. It does not add production markets,
execution adapters, capital permissions, account balances or liquidation execution.

A base asset match is necessary, not sufficient, for economic comparability. Terms
also identify margin and settlement assets, multiplier currency, quantity unit,
listing/expiry, status, increments and settlement rule. An observed current rule
has no historical effective interval unless separate evidence establishes one.

The pinned Gate and Bitget observations remain **DATA_LIMITED**: historical contract
rules, settlement marks, actual account funding payments, historical execution
costs, historical FX and publication availability are not established. Public
funding observations are real settlement-rate observations, not confirmed
position-specific account payments.

## Implementation and evidence

- Source-qualified immutable-store loading, economics terms, Decimal unit/PnL
  mathematics, FX decomposition and unknown-aware NAV reconciliation are implemented.
- The carry consumer uses independent invocations of the existing shared-account
  replay, not a second ledger. Entry collateral is the existing unlevered research
  policy, not a reconstruction of either venue's margin tiers.
- Every scenario declares its fee, impact, financing, borrowing and interest
  assumptions. Explicit zero costs define a counterfactual, not missing historical
  costs filled with zero. The actual historical all-in net return is unknown.
- Registered CPU execution, explicit partition binding and portable preparation
  reuse `factorlab-research` admission, isolation and tracking.

The economic mathematics, source loader, fixed-event study and registered execution
suite passed 30 tests. Independent review corrections and regression cases are in
[REVIEW.md](REVIEW.md). The compatibility run passed 170 tests and exposed four
outdated generic registration fixtures: those fixtures supplied empty definitions
to specialized protocols. The registration test now exercises structural validation
and CPU restrictions; specialized input binding is exercised by consumer integration.

## Real-sample result

[RESULTS.json](RESULTS.json) records all 24 cases. Each venue retains 2,160 hourly
bars and all 270/268 observed funding events; 225 timestamps are shared. Observation
covers 2026-09-07 through 2026-12-06 exclusive. Entry begins at 01:00 UTC on the
first day so the existing replay has a completed prior bar for its execution input.
Each venue has 10,000 USDT prefunded independently, with baseline exposure 0.01 BTC.

For Gate long / Bitget short, the explicit zero-cost counterfactual ends at
20,002.511481 USDT: price PnL is 0.101 USDT and observed-event scenario funding is
2.410481 USDT. With 5 bp fees, 3 bp impact, 5% financing and 3% short borrowing,
scenario NAV is 19,977.059723 USDT (-0.114701% of total prefunded capital).
Financing plus borrowing contributes 24.168581 USDT of cost and fees 0.801177 USDT;
impact is embedded in price PnL, not deducted again. Doubling costs produces
19,951.609965 USDT. Halving/doubling exposure produces 19,988.529862 and
19,954.119446 USDT respectively under baseline costs.

Only the explicit 1.00-to-0.98 USD/USDT sensitivity produces a USD valuation:
19,577.518529 USD for the same baseline-cost hedge. Other cases retain unknown USD
NAV. These numbers are scenario estimates, not measured historical net returns or
executable arbitrage profits. There is no terminal liquidation, so exit costs are
not included. The reference-price child decomposition uses a venue perpetual,
not a spot/index basis observation.

Maximum native-account NAV and funding reconstruction residuals are both zero.
The source execution computed 24 cases in 14.192 seconds, with 183,947,264 bytes
peak process working set and a 6,552,017-byte detailed study artifact. These are
single-process measurements, not scheduler startup or isolated installed-worker
measurements. Historical rules, payments, costs and FX remain unknown regardless
of the arithmetic closure.

The installed wheel pinned to `e7622dc19c4aac74102f05c85909ce3d17db64cc`
passed registered validation, admission and local worker execution with `PYTHONPATH`
unset. The runner and immutable tracker recorded SUCCEEDED; financial qualification
remained DATA_LIMITED. Worker execution took 20.219 seconds and the complete runner
20.922 seconds. Computation took 13.287 seconds with 177,147,904 bytes peak working
set. [INSTALLED_RESULTS.json](INSTALLED_RESULTS.json) independently passed the same
zero-residual acceptance checks. The dedicated virtual environment installed the
wheel's declared research extras. The registration structural suite passed all 30
cases after fixture correction.

## Other instruments

Deliverable futures need evidenced expiry, delivery/settlement and roll cashflows;
options additionally need right, strike, exercise style and exercise/assignment
terms; fixed income needs contractual cashflow schedules, day count and accrued
interest. These are distinct economics extensions, not meanings to infer from a
symbol. No supplied option or bond research input requires a pricing-library or
runtime dependency in this study. Inverse contract mathematics is supported;
the existing linear USDT account replay is not presented as an inverse account.
