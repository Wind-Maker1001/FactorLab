# Alpaca incremental recovery

## Recovery and persistence

The former normal path fetched the complete fill history twice, reapplied order history, and decoded retained fills to calculate every order's execution amounts. Orders with unconsumed pricing events repeated the full fill scan. Snapshot and admission reads also enumerated closed orders.

The implementation separates ingestion progress from both the adapter's priced-event cursor and portfolio cumulative notional. Official fill IDs remain immutable. Activity insertion and exact Decimal cumulative quantity/notional update together; the completed incremental window is committed with its final page. A failed traversal leaves the completed boundary unchanged. Portfolio consumption remains independently replayable after either journal commits.

Normal recovery uses an overlapping event-time window, discovers open orders independently of submission date, and reconciles indexed pending/uncertain/execution-incomplete orders. A fixed-budget historical sweep revisits older publications. It is an eventual-discovery mechanism, not a claim that event-time filtering provides a publication-time change feed. The last committed activity ID resumes the same finite historical traversal after restart; finishing a traversal starts another from the beginning. This does not treat the token as a publication watermark: inserts before its current position are discovered on the next traversal. IDs are not compared as monotonic sequence numbers.

SQLite retains one original activity payload per official ID. Additive columns and indexes provide order/time lookup; exact totals use existing namespaced metadata rather than floating-point SQL sums. Migration is transactional and reads old payloads in batches. Interrupted migration rolls back; reopening repeats it without replacing the database. Existing payloads without a timestamp remain available by identity/order; no execution date is invented.

Daily presentation selects the half-open interval between consecutive America/New_York calendar midnights converted separately to UTC. Lifetime portfolio accounting is not truncated. Runner preliminary recoveries are removed while executor recovery and post-write supervisor recovery remain.

## Lifecycle report projection

Normal Alpaca reports now request a durable compact lifecycle projection. The existing Decimal accounting reducer is reused for newly journaled confirmations; cumulative order economics are persisted separately from the symbol-level inventory/basis and aggregate totals. Full lifetime fill details remain available through the explicit full-history report. New corporate actions or changed initial basis invalidate and rebuild the projection from retained confirmations in bounded batches. Projection progress and derived economics share the caller's SQLite transaction.

This is a shared accounting capability because the actual normal-poll consumer reached the shared lifetime materializer. Binance's default full-report behavior is unchanged. Allocated sleeves use summary cash and indexed active-order reservations, rather than replaying lifetime cash postings to construct report assets. The acceptance campaign explicitly requests full execution details for its cash reconciliation.

The persisted ordering boundary includes applied effective-time corporate actions. A delayed confirmation predating that boundary rebuilds the projection, preserving the full replay's split/basis ordering. Regression fixtures cover this case, transactional interruption, partial-fill increments, reopen, corporate-action invalidation and allocated compact/full equivalence.

## Original-order recovery selection

Alpaca supplies the shared executor with indexed active/uncertain orders plus original client IDs affected by newly ingested activities. PortfolioStore persists its own inspected-ingestion checkpoint, identified by both source row position and immutable fill ID. A restored older source journal that no longer contains that boundary replays from the beginning. The checkpoint is distinct from execution-price and cumulative economic consumption. Local reconciliation commits checkpoint and economics together; writer-backed reconciliation advances only after the selected original observations have been admitted. A crash before progress commit replays the original identities.

This selection retains canceled-order late fills instead of treating every terminal order as permanently consumed. DR uses its already-committed recovery observation without triggering another network traversal. The shared capability is optional; Binance's existing recovery selection remains unchanged. Active reservation, uncertainty and conflict queries use the existing active-order index, with direct identity lookup for broker-open orders absent from that subset.

The latest combined original-recovery, lifecycle, Alpaca DR, shared execution and Binance consumer selection passed **106 tests**, with the separately documented baseline corporate-receipt fixture deselected. The closed canceled-order test injects an interruption after checkpoint write but before portfolio commit, then verifies the late fill is economically applied once on replay.

## Validation evidence

The latest Alpaca recovery/report/runtime/DR selection passed 58 tests. The shared-accounting and Binance selection passed 92 tests with one pre-existing failure and one explicitly deselected pre-existing corporate-receipt fixture failure. The Binance failure reproduced against the unchanged baseline: its timeout double rejected the recovery reader's `read=` keyword before reaching the intended timeout path. Updating that double's signature made the failed test pass. No Binance implementation was changed.

Independent review identified and corrected the delayed-fill/corporate-action ordering boundary, the acceptance consumer's need for full fills, and allocated-sleeve cash replay. Dedicated regressions cover each correction. Additional sweep tests cover restart after every historical page and stale terminal-average refresh.

Retained-history measurements ran on Windows 11, Python 3.14.0 and SQLite 3.50.4, with two warmups and five measured ordinary recoveries per case. The baseline and candidate used the same synthetic transport, exact fill facts and closed original orders. Across 0 / 4 / 16 unconsumed pricing cursors:

| Closed history | Baseline ordinary median range | Candidate ordinary median range | Candidate full traversal (single sample) |
| ---: | ---: | ---: | ---: |
| 2,000 | 2.466–3.129 s | 16.2–16.8 ms | 0.319 s |
| 20,000 | 22.200–26.648 s | 16.1–16.6 ms | 3.081 s |
| 100,000 | 50.623–64.353 s | 14.9–15.0 ms | 15.582 s |

Candidate ordinary recovery returned 100 historical sweep rows with eight requests and four JSON decodes per measured turn; unchanged closed history was not decoded. Full traversal peak traced Python allocation was 34,592 / 50,088 / 53,800 bytes. Restart recovery was 19.0 / 16.6 / 14.7 ms. These are adapter measurements, not complete supervisor-cycle latency. Historical traversal is intentionally history-sized; avoiding durable rewrites of unchanged official orders removed an unnecessary full-traversal write amplification.

`baseline-performance.json` and `candidate-performance.json` retain individual timings, SELECT counts, decoded JSON counts, returned records, traced allocations and process RSS. RSS includes the synthetic broker's resident history, so it is not an isolated adapter working-set measurement. Five samples' recorded `p95_seconds` is their maximum, not a statistically established production percentile.

`pending-performance.json` adds 0 / 4 / 16 old partially filled orders and newly published execution facts, with exact quantity/notional and unchanged pricing-cursor assertions. At fixed pending count, all three history sizes used respectively 8 / 12 / 24 requests and 4 / 68 / 260 JSON decodes. New publication samples and subsequent steady samples are separate. The synthetic server filters its resident history in Python, so wall time includes server-side fixture work. `index-footprint.json` records per-object SQLite bytes and actual order/time/pending query plans. Daily lookup uses the time index and sorts only its selected date interval.

The ordinary provenance-bearing wheel built successfully. Separate clean environments installed `execution-alpaca` and `execution-dual`; installed-package offline recovery, an empty execution plan and repeat compact/full reporting passed. Imports did not load scipy, sklearn, matplotlib, lightgbm, xgboost or torch.

Final Alpaca execution/recovery/report/runtime/DR regression: **155 passed**. Independent review of the original implementation and the indexed-selection follow-up finished with no outstanding findings after corrections.

TODO: measure the complete co-resident supervisor cycle, shared capital/risk history reducers, repeated full `recover_paper` reconstruction, migration interruption under process termination, and a complete backup cycle. The synthetic full-history timings above measure adapter traversal, not full portfolio disaster reconstruction. No publication-lateness guarantee or cross-restart API page-token stability guarantee was established; the bounded historical sweep is eventual traversal under the existing API token contract, not a change feed. Deployment acceptance must exercise interrupted traversal against the supported broker API contract before relying on its discovery-latency bound.

The target remains a co-resident 2-vCPU / 1-GiB Ubuntu execution host. Local measurements are not Azure production capacity certification. Production market-open residency, CPU credits, concurrent management/backup work and a complete backup cycle require deployment-specific observation.
