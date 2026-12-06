# Transaction costs and evidence semantics

## Signed amounts

Let side `s=+1` for buys and `s=-1` for sells, `q` the incremental executed base quantity, `m` the explicit contract multiplier, `p_d` the historical decision reference, `p_a` a verifiable arrival/execution reference and `p_f` the fill price. Positive cost is adverse; a negative price cost is price improvement.

- Filled price cost: `s*q*m*(p_f-p_d)`.
- Decision-to-arrival price component: `s*q*m*(p_a-p_d)`.
- Arrival-to-fill price component: `s*q*m*(p_f-p_a)`.
- Explicit execution cost: filled price cost plus separately recorded fee.
- Counterfactual opportunity cost: `s*q_remaining*m*(p_e-p_d)` at the horizon declared no later than the decision. This is not a cash loss. An evidence cut containing later fills is rejected rather than valuing the wrong remaining quantity.

Fill costs aggregate by summation; VWAP is `sum(q*p_f)/sum(q)`. Order price-cost bps are `10000*price_cost/(sum(q)*m*p_d)`. Group weighted bps use the summed known costs divided by summed corresponding decision notionals, not the mean of order bps. Zero filled notional has no bps. Opportunity amounts are separate from filled costs and fees. Currency totals never cross currencies, instruments, accounts or multipliers implicitly.

`OrderEvent` quantities, fees and optional notionals are cumulative. Identical event-ID repeats are ignored; conflicts, regressions and overfills fail. Incremental prices reconstruct notional only when the input explicitly declares complete fill history; completeness defaults to false. Otherwise an authoritative cumulative notional can identify VWAP and aggregate price cost and is extended by subsequent observed incremental fills; status-only confirmations preserve it. A last incremental price cannot price a missing prefix. `fills.jsonl` retains event linkage and observed cumulative quantities/fees; an unresolved initial prefix has null incremental quantity, fee and costs rather than a fabricated fill. Detail buffers share the per-order event budget. Cumulative quantity and fee remain identifiable independently. An absent confirmation is UNKNOWN, not a zero fill. An authoritative unfilled confirmation can establish a zero fill. Fees with unknown maker/taker classification remain unclassified; maker/taker totals are UNKNOWN when any fill role is unknown.

## Benchmarks and clocks

Every supplied benchmark has an observation time and source. Decision references must already exist at the decision. Limit and reservation prices, current snapshot quotes, wall-clock time of analysis and later market data do not establish historical benchmarks.

The Demo adapter links an order through its original decision outbox receipt and frozen input identity to the closed bar carried by that decision. The bar-event time is the strategy-declared reference time, not the local CPU completion timestamp. It is not used to manufacture submission latency. Funding captures retain `reference_price` as a modeled execution reference; they do not establish signal decision prices.

Three latency fields describe local timestamps: decision to submission, submission to local acknowledgment, and acknowledgment to local receipt of the first fill. Exchange fill event time is a separate field. These fields never claim exchange matching latency. A missing endpoint makes the latency UNKNOWN.

JSON `null` means UNKNOWN, not zero. Group `known_counts` accompanies each known subtotal; order rate denominators are observed orders or known statuses as named. Partial-order rate counts orders ever observed at an intermediate filled quantity, even if later completed. Its denominator contains only orders whose partial-history state is identified: a witnessed partial fill or an explicitly complete history. Missing prefixes do not establish the absence of partial fills. Group VWAP uses matching identified notionals and quantities, divided by the group's contract multiplier. Rejections and cancellations may coexist with other financial observations; they do not imply a realized loss. Quantiles are nearest-rank over identified order bps, and the tail mean uses the worst `ceil(5%*n)` observations, not interpolated CVaR.

## NAV and economic charges

TCA does not post ledger entries. Actual NAV already reflects execution prices and posted fees; price-cost explanations are not debited again. Funding amounts use the ledger's signed cash-flow convention (positive received), separately from positive-paid execution costs. Financing, borrow and regulatory charges require their own receipt identity; an unidentified charge is not allocated to a strategy or relabeled as funding.

Funding replay `unfilled` is pre-admission target-sizing shortfall, not an unfilled portion of the admitted wallet order. It is retained under `unsubmitted_target_shortfall_quantity`; broker order fill rates use original submitted quantities.

## Impact and capacity

`impact_fraction=Y*sigma*sqrt(Q/V)`. `sigma` is fractional volatility for the declared horizon, and Q and V have identical base-unit or quote-notional units. Y is dimensionless and carries calibration evidence or `SCENARIO_ASSUMPTION`. The historical experiment estimates one-hour sigma and one-hour volume from lagged 168 hourly observations (minimum 24); multiple fills of the same instrument at the same timestamp share bucket participation before applying the nonlinear model.

Capital variants rerun the existing constrained wallet replay, retaining fee, slippage, participation, lot size, minimum notional and capital-reserve semantics. The subsequent impact experiment subtracts only incremental assumed impact from that variant's terminal NAV while holding its fills, inventory and funding fixed. It is not an impacted margin/default replay or a real market-impact calibration. The zero-Y row is the unchanged net replay baseline.

Historical volume is a scenario proxy, not available depth. Demo matching cannot identify the market response to a real order. Capacity is conditional on the declared target schedule, observed historical inputs and replay constraints, not a certified deployable capital limit.

## Bounded analysis

Source databases use SQLite URI `mode=ro` plus `query_only` and a read transaction. No `PaperStore` constructor runs on evidence. A disposable disk projection indexes confirmations by order; disk-backed sorting provides exact quantiles without a global Python order/event cache. SQLite page caches are 4 MiB per projection/report database. Duplicate tracking is capped at 10,000 observations per order by default; oversized orders fail explicitly. Legacy JSON snapshots have a 32 MiB byte budget; normalized JSONL orders and Demo outbox records have 8 MiB row budgets. Funding capture intent arrays have a 32 MiB file budget. Working memory is bounded by these configured records, the per-order event budget and database caches; disk usage grows with evidence and output. No execution telemetry, polling, daemon, production dependency or synchronous trading path is added.
