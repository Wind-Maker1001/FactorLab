# Independent review

Date: 2026-12-06.

A separate read-only review examined the economic primitives, loader, carry
consumer, runner registration and fixed-event tests. It traced settlement ordering
against the existing replay and checked unit, FX, cost and price-attribution
boundaries. It did not execute duplicate tests.

Confirmed issues and corrections:

| Issue | Correction | Regression evidence |
|---|---|---|
| All-empty funding input lost its columns | Preserve the empty event schema; historical payments remain unknown | `test_empty_funding_keeps_unknown_historical_cashflows` |
| Independent funding sum included events outside the account window | Preserve those records with unknown payment, exclude from window attribution | `test_settlement_mark_and_outside_window_are_preserved` |
| Supplied settlement marks were ignored | Prefer observed marks; use explicitly labeled completed-bar proxy only when absent | Same fixed-event test |
| Equal sparse grids could change the replay's terminal duration | Require a complete, hour-aligned common grid; do not fill gaps | `test_sparse_grids_and_swapped_identities_rejected` |
| Venue bindings could disagree with declared position order | Validate venue-qualified symbol and loaded ordered identities | Same identity test |

A provisional concern that actual published bars lacked `close_time` was withdrawn:
the real-data computation reached export. The consumer nevertheless now derives
completed-hour availability directly from its hourly input contract, which also
supports the loader's minimal synthetic schema.

Reconciliation residuals are reported observations and asserted in acceptance
tests, not runtime invariant/failsafe branches. The mathematical suite uses
independent Fraction arithmetic and fixed numeric expectations; the account
comparison reuses the established account engine and separately reconstructs PnL.
