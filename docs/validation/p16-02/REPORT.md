# P16-02: Binance margin portfolio execution

## Current state

Implementation is in progress. Financial validation, official Demo signed-order evidence and constrained-resource measurements are pending.

## Baseline and reuse

The branch starts from `a230ced8`. PR #306 supplies research-to-V2 execution integration. PR #308 supplies shared fill accounting, separate short-sale proceeds, broker equity and independent reserves; its published main synchronization `abeab45f9e1260c9fddcd19862d8ab9a0115e2ac` has been incorporated into the dependency merge.

Reuse `PortfolioExecutor`, `PortfolioStore`, `CapitalPolicy`, public account/order contracts, SQLite confirmations, `attribute_margin` and actual funding attribution. `attribute_margin` already apportions official one-way position initial margin only after aggregate owned quantities reconcile; those internal estimates are not official sleeve balances. Equity short collateral and restricted short-sale proceeds are not perpetual-futures margin rules.

## Implementation and validation in progress

An opt-in futures policy now authorizes shared signed planning without equity collateral assumptions. Confirmed-close reversal and partial-fill recovery reuse the original executor state machine. Official maintenance and position margin ratios are projected from account facts. Internal strategy margin, reserve, gross and leverage ceilings are checked separately from official available margin. Account net and leverage ceilings extend existing portfolio risk configuration.

Initial offline verification: `tests/trading/test_futures_signed_portfolio.py`: 7 passed in 1.63 s. Covers long, short, equal long/short, both reversal directions with partial close and SQLite restart, zero versus omitted target, and unavailable official margin. Independent fake exchange tracks wallet and realized PnL without using the production accounting function. Shared occupied-capital, Alpaca signed and portfolio-account HTTP regression: 67 passed in 20.47 s.

Demo V2 acceptance now persists MARKET capital reference prices separately from order limit prices; futures target decisions persist original signed deltas and decision equity for shared phased execution. Generated children acquire ownership from their persisted portfolio plan before exchange queries or submission. The expanded signed futures, V2, MARKET capital-journal and existing instance suite passed 23 tests in 4.12 s. It independently checks short PnL/fees, actual funding deduplication, extreme-loss exits, pending short reservations, same-direction ownership, UNKNOWN recovery and account net/leverage blocking. Account portfolio ceilings return persisted blocking reasons rather than raising admission exceptions. After integrating the isolated MARKET gate, adding opening-fee reservation and partial-short cancellation coverage, the four focused futures/MARKET suites passed 25 tests in 5.05 s. Canceling the unfilled remainder releases its budget reservation while preserving confirmed short inventory and its official position margin; no replacement POST is generated.

## Remaining integration gaps

- The isolated MARKET instance gate and its protocol tests from P16-03 commit `695d561e84c892a116478af43ce41844fe610872` are integrated. MARKET keeps internal GTC without sending `timeInForce`; instance qualification remains GTC-only. IOC/FOK/GTX are not enabled pending verified exchange support.
- Independent `adapter.exchange_intervention_facts()` persistence and immutable facts from P16-03 commit `59ca4bd693880643b7796ccdbe9fcff4e2344114` are integrated with direct portfolio-adapter forwarding. Acquired `INSURANCE_CLEAR` income retains account/event/symbol/time/source, amount/asset and raw-evidence linkage; conflicting event identities fail rather than overwrite evidence. No order association is invented. Liquidation/ADL classification still awaits verified official markers: `INSURANCE_CLEAR` alone does not establish a specific liquidation or ADL. Unexplained position changes remain ownership mismatches, not fabricated fills.
- Official short-open/close reconciliation is blocked on P16-01's existing owner: account/market connectivity is restored, but duplicate FILLED delivery through recovery and REST with distinct event IDs causes `GridConfirmationConflict` in an existing funding instance. Its idempotent-projection fix must be deployed and admitted before any new short. Existing DOGE/XRP inventory is excluded from this validation; a fresh account-bound budget and minimum-notional/fee allowance are still required.
- Constrained-resource measurements and broader regression remain pending.

## Integration boundaries

P16-02 owns portfolio planning, internal capital and margin attribution, risk and recovery, including `demo_instance_execution.py` and `demo_portfolio_adapter.py`. P16-03 owns market observations, exchange request/response protocols and actual fill/fee facts. Existing margin facts and funding events/coverage remain the shared interfaces. MARKET reservation prices must come from existing executable quotes and risk facts, not a fabricated limit price.

Official Demo writes must use the existing P16-01 account owner with its existing account-bound budget and journals. No additional execution owner or reset budget is part of this work.

## Owner-run official validation entry

Use the existing `DemoInstanceOwner.execution` V2 adapter and `DemoInstanceOwner.poll()` scheduler, not a standalone session or direct REST script. The validation instance must already have a funded allocation, declared shorting and an explicit futures policy. Preserve existing account risk limits when adding its instance policy. Select a symbol with no other owner inventory or live order; record fresh exchange rules, executable quotes, official account facts and remaining authorization before selecting size.

Submit an ordinary V2 `target_quantities` receipt for the minimum compliant negative quantity, with a unique instance/package/event/input identity. Advance only through the existing owner. After its outbox decision completes and the official fill/owned quantity agree, submit a second receipt targeting exactly zero. The generated closing child must be BUY/reduce-only; do not submit a second opening receipt after an uncertain acknowledgement. Capture original client/exchange order IDs, actual fills/fees, official position and open-order reconciliation, and pre/post wallet/equity/initial/maintenance margin.

Size from the current LOT_SIZE minimum/step and MIN_NOTIONAL against the permitted LIMIT price; round quantity upward to the valid step and recheck at dispatch. Required authorization includes two POST attempts and both opening and closing notional, plus any cancellation allowance required by the existing campaign contract. Reserve opening initial margin, independent risk reserve and both expected execution fees inside the sleeve; actual costs come from fills, not this estimate. Concrete USDT amounts remain unset until the existing owner supplies current symbol/rules/quotes and the remaining budget. Never use existing DOGE/XRP positions to satisfy the close.

Integrated intervention facts plus signed futures/V2/MARKET regression: 28 passed in 4.95 s.

Additional regression: existing Demo fresh-capital, pending rejection, budget migration, instance/exit and strategy-budget contracts passed 50 tests in 9.31 s. Futures rejection/cancellation coverage passed 19 tests in 3.02 s. V2 zero-target closure with deliberately incomplete funding coverage passed with the signed suite (24 tests in 4.31 s); funding coverage remains required for nonzero weighted sizing and risk-increasing admission, not owned exits.

Offline review entry: `python -m pytest -q tests/trading/test_futures_signed_portfolio.py tests/integrations/test_demo_signed_portfolio.py tests/integrations/test_demo_market_capital_budget.py tests/integrations/test_p16_instance_market.py`. Shared executor/equity-margin regression passed 149 tests in 14.02 s.
