# Runtime liveness and data contracts

Baseline: `1d748a7b` (#331).

## Confirmed defect: TradFi public-response recovery

A truncated JSON response from the public book-ticker endpoint escaped the observer's transport-recovery boundary and terminated its loop. A deterministic two-response regression failed with `JSONDecodeError` before the second observation. The correction classifies this external decoding failure with existing market acquisition failures: persist the failed sample, retain disconnected state, and retry on the ordinary poll cadence. No worker, monitor, order path or new retry loop is introduced.

The regression requires the next valid response to produce one durable disconnect and recovery, two samples with exactly one failed acquisition, and normal quote projection while the Execute health file remains absent. The pre-fix regression failed with the expected external `JSONDecodeError`; after correction all six TradFi observer regressions passed in 1.92 seconds.

## Confirmed defect: terminal required fields reported as pending

A strict historical consumer remained `WAITING_DATA/WARMUP_BAR_FIELDS_PENDING` even when exact official acquisition evidence confirmed its required field unavailable. The existing parametrized gate regression reproduced this distinction failure (one failed, four passed). The gate now uses the existing evidence classifier for every missing field: pending remains waiting; a confirmed unavailable non-nullable field produces instance-scoped `BLOCKED/WARMUP_BAR_FIELDS_UNAVAILABLE` with symbol and field identities. Nullable declarations and frozen batches retain their prior behavior. The same normal scheduling path re-evaluates blocked input and resumes automatically when a real field becomes available; no cursor reset or deployment transition is added. All 69 warmup, real official-conflict and asynchronous collection regressions passed in 9.51 seconds, including correction and automatic continuation.

## Confirmed defect: unsupported interval admitted into shared collection

A protocol-valid 61- or 120-second closed-bar interval passed Demo capital admission, although the shared collector only supports its existing `INTERVALS` mapping and subsequently indexes that mapping. The complete execution-admission regression failed because no refusal was raised. Demo qualification now rejects unsupported closed-bar intervals before capital qualification or instance metadata writes, using the collector's existing mapping. The regression also confirms no capital admission or binding receipt precedes rejection and preserves normal 60-second admission and idempotent execution receipts. All 34 execution, Owner and Alpaca cloud-runtime regressions passed in 2.57 seconds.

## Retained behavior and unresolved audit observations

- Alpaca transport/stream failures already reconnect with capped backoff; account polling remains interleaved with idle trade receives. Its malformed-bar Worker test represents a terminal contract error, not sufficient evidence for an automatic retry mechanism. No blanket exception retry or Worker resurrection was added.
- Binance account uncertainty, unreconciled funds and order ownership retain their existing account-wide barriers. Historical replay remains independent of live quote recovery as implemented by #331.
- TODO: Resolve permanently absent historical bar ranges through an explicit acquisition outcome contract. Timestamp-gap collection currently has no durable terminal empty-range outcome; this change does not synthesize candles, shorten the warmup window or reinterpret an empty response as permanent absence. No production sample of this condition was established in this audit.
- TODO: Qualify forecast warmup batch membership against the consumer's knowledge-time contract before changing it. The current filter uses `effective_at` (next settlement), not `payload.exchange_observed_at`; Funding Carry declares only closed bars and funding settlements and is unaffected. No frozen batch or financial calculation was changed for this unqualified case.
- P18-03 identified the running TradFi process still referencing an older Execute state-root path. Deployment configuration reconciliation belongs to the coordinated deployment, not an independent runtime switch here.

## Coordination and verification boundary

P18-02 owns identity, compute-closure, package recovery and runtime migration changes. The three modified runtime modules and unchanged protocol/storage schema were communicated for combined identity qualification. P18-03 owns combined lifecycle/resource validation and deployment coordination; it received the deterministic recovery assertions and current production configuration observation. The focused test groups above total 109 passing cases. VM services were not switched by this change; combined lifecycle and resource results are to be recorded against the actual combined candidate by P18-03.

Preserved constraints: frozen economic observations and event identities; original checkpoints and ledgers; account reconciliation and uncertain-order barriers; Funding Carry mathematics, fixed 30-symbol research universe, 99% completeness and liquidity eligibility. Existing #331 nullable-history, official-revision and precise async request mechanisms remain the implementation baseline.
