# AUDIT-R08 execution efficiency and cash accounting

Baseline: `0fbbd4e8d78c810c9cd4357ecaf0f60a86bd2857`.

## Cash commitments (AUD-B-012)

Cash-funded admission and sizing share `_cash_commitments`. With fee factor `f`, broker-visible remaining buy notional `B`, absent local remaining buy notional `L`, official settlement cash `C`, and official frozen cash `F`, committed cash is `max(F, B*f) + L*f`. Fundable new notional is `max(0, C - committed)/f`, additionally capped by the strategy's funded cash.

Broker-visible local orders are identified by original client ID and use the original reservation price when their intents match. Other external orders and non-buy/other-asset freezes remain in `F`; they cannot absorb an unsubmitted local reservation. A submitted original ID absent from the official snapshot is not proof of overlap: its reservation remains local, and unknown outcomes retain the existing admission block. No overlap is inferred solely from equal amounts. Pending reservation calculation uses the existing active-order index; economic cash postings still retain historical fills.

Alpaca supplies a different balance contract: its `AssetBalance.reserved` is a local projection. The existing `official_order_ids` identifies which projected orders are broker-confirmed; `official_available` provides the cash-funded official ceiling. For this contract `F=max(0,C-official_available)`, nonofficial projected orders remain additive local commitments, and candidate exclusion removes its local projection without releasing an official freeze. A known MARKET order that has left the active local index retains its original reservation price through an indexed identity lookup when an older official snapshot still reports it open.

The directed cash suite passed **22 tests**, covering mixed freezes, fees, overlap, candidate exclusion, partial release, known MARKET pricing after terminal transitions, repeated reopen/recovery, and exact affordability/rejection boundaries.

## Transaction scope and canceled recovery (AUD-B-016)

The account-owned, event-writer-backed creation path now observes account and margin-asset facts before its rolled-back preparation transaction. Alpaca creation reuses the existing `observe_recovery` order/activity/account bundle instead of issuing independent per-order reads and then repeating full account recovery. Writer-backed reconciliation also uses an adapter's existing batch lookup when no observation bundle is supplied. Observations remain individually durable through the existing event writer; intent-before-POST, identity and exact cumulative economic posting are unchanged.

The legacy path continues to use SQLite write transactions as account serialization. Removing those locks around HTTP without independent cross-process ownership would weaken safety. That path is intentionally retained rather than adding a new locking framework. TODO: shortening its remaining HTTP-held transactions requires an explicit independent account-ownership contract across all legacy mutation entry points.

Canceled orders remain eligible for recovery on subsequent turns, including completed/abandoned plans. No time-based finality, permanent canceled exclusion or busy-timeout increase is introduced.

The same existing fake Alpaca HTTP transport, three canceled historical orders, and a new writer-backed direct plan produced the following comparison against the baseline executor:

| Actual affected-path measurement | Before | After |
| --- | ---: | ---: |
| HTTP requests | 15 | 6 |
| Original-ID order GETs | 6 | 0 |
| Fill-activity GETs | 5 | 2 |
| HTTP callbacks inside portfolio write transaction | 6 | 0 |
| Independent `BEGIN IMMEDIATE` attempts returning BUSY during HTTP | 6 | 0 |
| POSTs | 0 | 0 |

Requests fell 60%; no HTTP interval remains inside the portfolio writer transaction on this path. The contention probe uses a separate real SQLite connection with timeout zero at every HTTP callback. This measures elimination of HTTP-held lock time without artificial sleeps or extrapolated network latency. It is not a complete execution-engine lock-time or VM-capacity claim. `measurements.json` holds endpoint counts; `measure_execution.py` reproduces the comparison by loading only the baseline executor source alongside the same fixtures. Persisted-plan retries skip new admission prefetch while retaining full immutable-request comparison.

## Alpaca observation boundary (AUD-B-014)

The direct adapter's `priced-event:` cursor advances when constructing an observation, not when a durable external consumer acknowledges it. It is not a durable acknowledged-delivery interface. Current `stream.trade_updates` ignores the returned event; `PaperAcceptance` uses persisted order rows and activities; disaster recovery reads authoritative cumulative facts. Formal `AlpacaPortfolioAdapter` accounting uses immutable execution activities plus the PortfolioStore cumulative baseline independently of this cursor. No new incremental consumer requiring acknowledgments was identified; no cursor redesign is introduced.

## CHINA_ASHARE independent cash truth

The fixture is a generic USD paper cash account, initial cash 10000, price 100, order quantity 2 and fee rate 0.001. It is not a complete A-share exchange/lot/currency simulator.

| Stage | Economic cash | Pending buy freeze | Owned shares |
| --- | ---: | ---: | ---: |
| Initial | 10000 | 0 | 0 |
| Reserve BUY 2 | 10000 | 200.20 | 0 |
| Fill 0.5 | 9949.95 | 150.15 | 0.5 |
| Cancel remaining | 9949.95 | 0 | 0.5 |
| Late fill remaining 1.5 | 9799.80 | 0 | 2 |

First execution costs `0.5*100 + 0.05`; late execution costs `(2-0.5)*100 + (0.20-0.05)`. Cancellation releases only a reservation; it is not an economic refund. Final conservation is `cash 9799.80 + inventory 2*100 = NAV 9999.80 = initial 10000 - fees 0.20`. A-share T+1 resale eligibility/settlement does not eliminate the purchase principal debit; this generic fixture does not implement that eligibility calendar.

The defect was `PaperBroker._account_fill` routing CHINA_ASHARE to futures realized-PnL accounting, deducting only fees. The cash-market classification is corrected; the original cash assertion remains. Strengthened lifecycle tests cover phase balances, freeze release, duplicate replay, NAV and sale proceeds. The paper-control/equity-margin suites passed **78 tests**; before the fix the targeted lifecycle pair had **2 A-share failures and 8 passes**.

## Verification

- Linux/WSL2 `FactorLab-Research`, isolated Python environment: `PYTHONPATH=src python -m pytest -q tests/trading/test_sqlite_diagnostics.py` — **8 passed in 1.44s**, including all **6 datagram cases** previously skipped on Windows (BEGIN/BODY/COMMIT × rollback-success/failure).
- Account-owner transaction tests allow a second SQLite connection to acquire `BEGIN IMMEDIATE` from the account callback, verify failed writer admission leaves no outbox, and recover canceled orders through both bundled and batch paths before accepting a later exact fill once.
- The initial expanded Windows matrix produced **645 passed, 6 skipped, 8 failed**. All eight failures were missing `websockets` in the test interpreter, before fixture behavior executed. The dependency was installed into a separate R08 environment and supplied on the test import path. The final integrated rerun passed **662 tests, with 6 Windows-only skips, in 177.58s**; those same six datagram cases passed separately under WSL2.
- Independent high-effort review examined correctness, removed behavior, Python semantics, call boundaries, conventions and an independent sweep. The final result was **no surviving findings**. Review-driven corrections retain indexed original MARKET reservation prices after local terminal transitions and avoid new admission prefetch on persisted-plan retries. The final Alpaca projection-provenance calculation was independently reviewed.

The integrated matrix uses the 23 files listed in `docs/validation/audit-r02/VALIDATION.md`, plus `tests/trading/test_execution_cash_commitments.py`, `test_portfolio_allocations.py`, `test_paper_control.py` and `test_paper_equity_margin.py`, with `PYTHONPATH=src python -m pytest -q`.

To reproduce the deterministic request/lock measurement, export `src/factorlab/trading/portfolio_execution.py` from the baseline commit to a temporary `.py` file, then run:

```sh
PYTHONPATH=src python docs/validation/audit-r08/measure_execution.py --baseline-source /path/to/baseline.py --history-size 3
```

All checks use fake venues and local SQLite, without trading credentials or live orders. The existing 2-vCPU/1-GiB execution budget and one-minute minimum strategy period are unchanged.
