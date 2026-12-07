# Cash-funded portfolio execution

A complete weight vector is an immutable rebalance input. Weights are never normalized or redistributed after an execution failure. Sizing uses official NAV and explicit settlement cash, not margin buying power. Economic exposure multipliers affect reporting, not sizing; a leveraged ETF is bought at its nominal target weight.

## Identities, ownership and recovery

`PortfolioExecutor.create` records account, strategy, version, trading session, complete weights, owned instruments and explicitly adopted initial inventory. Account/strategy/session/signal identity is immutable across version changes. An explicit stable `rebalance_id` permits distinct intraday decisions. All owners of an account share one `PortfolioStore`; observed account positions do not prove ownership. External holdings and orders are retained, and discrepancies block the affected instrument.

`run_once` performs one event-driven phase without waiting for fills. Reductions must be confirmed terminal before increases are planned. Child intents and submission markers are committed before POST. Recovery queries original identities account-wide, including canceled predecessors. `OrderAbsent` is an authoritative lookup miss, not permission to resubmit after a POST attempt. Only durable adapter-journal evidence represented by `SubmissionNotAttempted` permits a first POST to resume. Unknown outcomes retain reservations and block additional risk. Cancellation never authorizes replacement over unconfirmed fills.

The adapter supplies incremental fill prices with cumulative quantities through `OrderEvent`. A terminal or abandoned plan reconciles genuine late fills without preparing another child, changing the completed target or entering submission. Newly observed fills invalidate stale account observations; reconcile before reading admission facts.

`ExecutionQuote` binds symbol, bid/ask, UTC event/receipt times, session and source. Signal-dependent callers supply `not_before`; stale or missing quotes block dependent instruments. `InstrumentRules` supplies quantity step, minimum reasonable notional, tradability and TIF. Limit buys are cash-funded at the ask; sells are bounded by strategy inventory. Quote refresh after recovery and final account admission does not change a persisted order's quantity or limit.

## Extended-hours recovery

Alpaca opt-in execution records `extended_hours` and the versioned `fill_phase_policy` in the original plan request. Child intents retain that policy across restart and configuration changes. Disabled extended-hours fields are omitted from serialized order intents, preserving legacy journal bytes and hashes; old payloads decode with the disabled default.

Decision scheduling and order reconciliation are independent. Original extended-hours orders reconcile even outside a decision phase. The trading-date lifecycle ends at that date's 20:00 America/New_York boundary; crossing civil midnight does not expire a night DAY order. At expiry, the existing executor freezes the plan before canceling original identities. Uncertain outcomes retain their existing reservations and block another plan.

Confirmed extended-hours execution activities carry their individual economic timestamps and exact notionals alongside the cumulative observation. Financing history replays those activities at execution time, not at the later order-update time, without reposting repeated cumulative observations. Corporate-action receipts retain their existing dated journal. T+1 settlement does not create a second cash ledger: official account cash and buying power remain the admission facts.

## Shared capital policy

`capital_policy.configure(account_id=..., currency=..., budget=..., fee_rate=...)` explicitly enables immutable static budgeting and exclusive symbol admission. It does not grant exchange authorization. The fee rate is an explicit reservation upper bound, not an estimate from fills.

Use `allocate` for initial cash and explicitly owned inventory, then `capital_policy.bind` for the execution owner. V2 `binding.instance_id` is that owner; `binding.strategy_id` remains the logical strategy. `qualify(spec, binding)` validates demand and reserves symbols atomically without allocating funds. Pausing retains allocations and claims while original-order reconciliation continues.

Direct orders reserve cash in the transaction inserting their original identities. Oversized requests roll back claims, plans and orders. `plan_identity` exposes the account/owner/session/signal hash without regenerating decisions from changed positions.

`reconcile(account_id)` imports original-order observations without creating plans, submitting or canceling. It writes the journal and can release authoritative terminal reservations while paused; it is not a read-only snapshot.

`expire(identity)` freezes a plan before canceling original children. It remains `WAITING` until all outcomes are authoritative, then returns `COMPLETE`. Exchange lookup misses do not release reservations. Repeated expiration preserves `EXPIRED_REBALANCE`, ownership, fills and child identities. `abandon` uses the same cleanup with `ABANDONED_REBALANCE`.

`capital_policy.snapshot` exposes allocation, cash, reservations and pause state. `risk_snapshot(executor, account_id, official_equity=...)` reads one official account observation and the journal without recovery or report writes. Binance occupied margin comes from official position initial margin, not purchase notional. Funding attribution uses historical ownership and cumulative fills; ambiguous same-timestamp fills, missing coverage or unknown owners leave NAV unknown and block additional funded risk. Confirmed debits tighten admission; credits do not expand static authorization.

`set_limits(account_id, owner, RiskLimits(...))` installs immutable tighter gross caps. Unfilled buys remain gross risk until confirmed terminal. `propose(account_id, optimizer, OptimizationInput(...))` returns a recommendation without changing allocations.

## Existing journals

`adopt_allocation(..., capital=..., current_cash=..., official_equity=..., receipt_id=...)` attaches a cash-funded owner using confirmed cash and marked capital. Initial contributions are reconstructed from historical net cash flow; calling `allocate` with current cash would double-debit fills. An identical receipt is idempotent; changed financial inputs are rejected.

`adopt_existing(receipt_id=..., account_id=..., sleeves=..., official_equity=...)` atomically imports identified original journals. Each sleeve supplies owner/logical strategy, allocation, capital, initial cash/inventory, symbols, creation/session identity, original orders/events and source receipt. The receipt declares `history_complete=True` and complete order/event IDs. Preserve cumulative quantities, notionals, fees and any corporate-action payloads/IDs together. Pending orders retain identities and reservations; completed plans cannot regenerate orders. Binance additionally requires complete original funding coverage. Adoption never synthesizes missing history or changes initial cash to conceal a difference.

## Accounting and integration

`build_portfolio_report` uses original intents, cumulative confirmations, official holdings/equity and separately identified research adjustments. It reconstructs owned weighted-average cost and realized/unrealized PnL without assigning external inventory to the strategy. Official cash/equity remain unmodified. A research receivable settling into official cash is not a second income event.

Gross turnover is buy plus sell notional divided by final official equity. Slippage is signed execution cost relative to the recorded quote before tick rounding. Weight tracking error is the Euclidean distance across security and cash weights, not a time-series return statistic. Initial capital is explicit or the first observed official NAV.

The Alpaca bridge consumes official execution activities independently of its event-consumer cursor and binds quotes through explicit instrument/vendor mapping. Activity publication lag blocks recovery rather than fabricating fill prices. `TradingController` retains its local-paper boundary. Shared capital, adoption, migration, funding, outbox and accounting modules remain one implementation for both integrations; broker networking and market-data acquisition are separate.

## Original v69 order semantics

Native weekly orders use the previous completed session's adjusted close and volume. Preserve the 0.005 weight-change deadband, zero-target liquidation and quantity cap of 0.001 times previous adjusted volume, including liquidation. Convert adjusted shares using the matching adjustment ratio. Execution constraints may reduce an order; they must not regenerate size from current-price target weights or apply a second exposure multiplier.

`adjusted_order_deltas` translates native orders into signed real shares. `create(quantity_deltas=..., signal_inputs=...)` persists original quantities/provenance and bypasses weight sizing. Remaining quantity deducts only this plan's confirmed fills; predecessor late fills cannot reverse direction. `create_strategy_plan` atomically commits original orders, checkpoint, adjustment ratios and caller-supplied history identity. A suppressed weekly decision creates no plan. Generic target rebalancing remains a distinct API, not the native v69 generator.

## Paper acceptance reproduction

```sh
python -m factorlab.integrations.alpaca.portfolio_acceptance \
  --state-dir <private-directory> --credentials-file <dpapi-file> --phase <phase>
```

Explicitly authorized Paper campaigns invoke `open`, `recover`, `rotate`, `cleanup` in separate processes with the same state directory. Targets are 0.01%/0.01%, then 0.005%/0.015%, then zero; these are software test targets, not strategy signals. Trade updates drive transitions without order polling. Official raw IEX quotes and regular-session calendar are required. Credentials and state remain private. Cash reconciliation preserves execution-exact amounts beside cent-precision official cash.

The historical completed campaign demonstrated simultaneous holdings, sell-before-buy rotation, terminal replay and owned cleanup; an earlier interrupted opening was separately cleaned up and was not counted as completed opening/rotation. Complete facts, intermediate failures and receipts are in the [historical archive](validation/history/README.md), under original paths `docs/alp-e03-portfolio-execution.md` and `docs/validation/alp-e03/` at source commit `433cd82`. A successful Paper campaign does not qualify a financial strategy.
