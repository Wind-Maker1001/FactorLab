# Alpaca signed portfolio example

`strategy.py` emits FACTORLAB_DECISION_V2 target weights. Positive values request long inventory, negative values request short inventory, and explicit zero closes inventory. An omitted symbol is not a liquidation instruction. Strategies do not call broker APIs.

`configuration.json` is an illustrative strategy configuration plus a host configuration fragment, not a complete deployment configuration or a capital allocation. Replace `PAPER_ACCOUNT_ID`, register the package using the existing deployment tooling, and bind the host policy key `long-short-example` to the actual instance ID. Allocate dedicated capital through the existing capital operations before enabling execution. Do not fund this example by changing existing instance allocations implicitly.

The example requests 30% SPY long and 20% IWM short. The supplied 35% single-long concentration and 165%/190% gross/effective ceilings are explicit research limits, not broker facts. Economic multipliers affect exposure, not NAV or official maintenance requirements. The host's account limits, instance limits, asset eligibility, and fresh official buying power all apply. Without an instance equity-margin policy the existing cash-long behavior remains in force.

Shorting requires an eligible margin account and a marginable, shortable, easy-to-borrow asset. This implementation uses whole-share shorts; it does not initiate hard-to-borrow locate workflows. Reversals close the original side first and open the opposite side only after confirmed closure. An uncertain order retains its reservation and identity across restarts.

## Economic costs

The host's optional `financing` configuration enables collection on the existing account tick, without another worker. It requires `currency`, UTC `activity_start`, and positive `lookback_days`. Optional `funding` and `borrow` models each require `annual_rate`, `rate_evidence`, `day_count` and `settlement_quantum`. Rates are explicit research inputs, never inferred from buying power or mislabeled as broker rates. `simulated_cost_models` in this example documents unset inputs; null/empty rates do not enable an estimate.

The lifecycle persists historical sleeve debt, signed ownership, marks and execution cursors. Due intervals resume after restart; confirmed execution timestamps split trade-crossing intervals. The previous-observed-mark model and sub-settlement-unit rounding carry are retained in evidence. Intervals with unexplained economic changes remain identified rather than being attributed from current inventory. Missing historical borrow marks keep the entire interval pending across restart. To supply archived evidence, set `historical_marks[snapshot_id][symbol]` to `{price, observed_at, source}`; `observed_at` must match the original snapshot exactly. The evidence is journaled with the resulting accrual, without rewriting the snapshot or substituting a current quote.

The collector retains official activities and their lifecycle versions, classifies debit `INT` using the official interest contract, and accepts evidenced exact `cost_rules` for other activities. Generic `FEE` is not automatically labeled stock-borrow expense. `receipt_mappings` link official receipt IDs to original simulated `charge_id`/`effective_at`, or to an evidenced `snapshot_id`, `instrument_id`, `obligation_id` and `effective_at`. A booking date alone does not establish the historical liability period. Unmatched receipts remain durably pending and are processed once evidence is available; this is accounting reconciliation, not a trade approval gate.

Use `EconomicCharges.accrue` with explicit principal, annual rate, UTC start/end, ACT/360 or ACT/365F, settlement quantum, historical ownership weights, and source/rate/principal/ownership evidence. Split intervals whenever principal, rate, or ownership changes. The result is a SIMULATED negative asset adjustment, not spendable cash or a broker debit.

Use `attribute_activity` for an identified official debit with explicit economic classification and historical ownership evidence. Debit `INT` is classified as interest under the official activity contract; generic `FEE` still requires an evidenced exact rule before classification as stock-borrow expense. Actual and simulated records representing the same liability must share an obligation ID; the actual record replaces the entire simulated obligation. Use separate obligation IDs for partial settlements. Original attribution is persisted and replayed rather than reconstructed from current positions.

Actual account equity remains authoritative. Short-sale cash is paired with a negative marked position; neither short proceeds nor borrowing creates new allocated capital. Research costs are reported separately from official economics.

## Read-only account evidence

`tools/p11_01_paper_capabilities.py --credential-file <private-file> --symbols SPY IWM TQQQ` reads account, asset, position, open-order and clock facts through GET only. Its output is capability evidence, not trade acceptance. Do not put credentials in the package or repository.
