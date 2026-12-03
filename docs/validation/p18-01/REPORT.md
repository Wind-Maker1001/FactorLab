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
- Historical timestamp gaps now use persistent, request-bound backoff after an empty official result or acquisition failure: 60 seconds initially, doubling to a 900-second cap. A single bounded SQLite row per symbol/interval records exact range, attempt count, outcome and next attempt. Pending async results are not marked complete; ordinary live collection and field-repair receipts remain separate. The affected warmup exposes `WARMUP_HISTORY_ACQUISITION_RETRY` with request and retry evidence and re-evaluates normally after real bars arrive. Empty means unavailable in that response, not permanently nonexistent: no candle is synthesized, no window shortened and no completeness gate relaxed. Permanently absent data therefore remains explicitly blocked with bounded low-frequency probing rather than claiming normal progress.
- Historical forecast omission was reproduced with a 00:30 knowledge time and 04:00 settlement in a 00:00–01:00 batch: the old path delivered no observation. Forecast batch membership now uses existing `observed_at` knowledge time; settlement observations retain `effective_at`. Exchange observation time is not substituted for the actual knowledge cutoff. Tests cover `(start,end]`, future knowledge exclusion and duplicate delivery prevention; frozen stored chunks retain their payloads. New batch storage records its forecast time basis without passing this operational marker into strategy events; pre-existing batches retain legacy selection so interruption cannot silently change their supplemental stream. Funding Carry declares only closed bars and funding settlements and its calculation is unchanged.
- P18-03 identified the running TradFi process still referencing an older Execute state-root path. Deployment configuration reconciliation belongs to the coordinated deployment, not an independent runtime switch here.

## Coordination and verification boundary

P18-02 owns identity, compute-closure, package recovery and runtime migration changes. The five differing runtime modules and bounded operational acquisition table were communicated for combined identity qualification; protocol and financial schemas are unchanged. P18-03 owns combined lifecycle/resource validation and deployment coordination; it received the deterministic recovery assertions and current production configuration observation. The initial focused groups total 109 passing cases. After adding forecast membership and durable range recovery, the affected history/real-conflict/async/shared-incremental group passed 75 tests in 18.67 seconds, including restart-persistent retry timing, the 15-minute cap and symbol/interval isolation. The actual collector lifecycle regressions additionally passed three tests in 0.60 seconds: empty result suppresses immediate retry, another symbol continues, retry deadline survives reopening, pending remains incomplete, real bars at the retry boundary resume the original warmup cursor, and frozen input/bar payloads are retained. The final history/official-conflict/async/shared-incremental/collector group passed 82 tests in 11.49 seconds, including legacy-batch selection preservation. The expanded Funding Carry/execution/Owner/TradFi group passed 36 tests in 11.44 seconds. VM services were not switched by this change; combined lifecycle and resource results are to be recorded against the actual combined candidate by P18-03.

## Combined validation and migration qualification

P18-03 integrated `fc8773da` into combined candidate `f8ee05fe90368afb6e4fe7e4e1ca287051d01192`: Windows Python 3.13 passed 132 tests in 12.76 seconds; Linux passed the same 132 in 73.79 seconds under CPUQuota=200%, CPUs=0-1, MemoryMax=1 GiB and MemorySwapMax=0. Peak cgroup memory was 204,550,144 bytes; memory-limit, OOM, OOM-kill and CPU-throttle counters were zero. These are P18-01+03 functional/resource results, not P18-02 migration admission.

The generic baseline-to-candidate compatibility probe explicitly rejects `unproved runtime compatibility: sources`. Five exact source differences remain: bar acquisition, history warmup, instance execution, instance host and TradFi observer. No blanket source exemption is admitted. TODO: qualify the actual installed Funding Carry package against exact source pairs and its frozen dependency environment before deployment.

An additional source-boundary comparison executed the actual FundingCarryStrategy with its frozen configuration, all 30 symbols, a 24-hour historical bar window and one settlement per symbol in separate baseline/candidate processes using the same sealed interpreter. All 31 complete input events, 31 complete decisions and final checkpoint matched byte-for-byte, with zero historical targets/orders/cancellations. This uses NumPy 2.4.6/Pandas 3.1.0 and is source-boundary evidence only. Read-only inspection confirmed the official nullable package `8e0d5f755d8c6698e7869c9f510756a40af21d777efcbbb1d27a965e8bb011e1` exists under the current Execute state root, and the official interpreter provides its frozen NumPy 2.3.4/Pandas 2.3.3. New forecast batching intentionally changes semantics and must not receive generic all-input equivalence admission.

The source-boundary entry point is retained as `tools/ci/p18_funding_host_boundary_probe.py`. It requires explicit source, either research configuration (`--config`) or a complete package manifest (`--package-manifest`), and a new output directory; no production paths are defaulted. Manifest mode binds the exact package identity and full constructor configuration, including account, version, budget and executable symbols; the output retains that configuration alongside complete events, decisions and checkpoint. The official package declares 26 executable symbols while retaining the frozen 30-symbol research universe. The earlier 31-event comparison used research-configuration mode, not that installed-package configuration. Reproduce the actual-configuration comparison in its frozen dependency environment in separate processes:

```sh
"$PYTHON" -I -B tools/ci/p18_funding_host_boundary_probe.py --source-root "$BASELINE_SRC" --package-manifest "$PACKAGE_MANIFEST" --output-dir "$EVIDENCE_DIR/baseline"
"$PYTHON" -I -B tools/ci/p18_funding_host_boundary_probe.py --source-root "$CANDIDATE_SRC" --package-manifest "$PACKAGE_MANIFEST" --output-dir "$EVIDENCE_DIR/candidate"
cmp "$EVIDENCE_DIR/baseline/host-boundary.json" "$EVIDENCE_DIR/candidate/host-boundary.json"
```

### Legacy batch restart proof

`tools/ci/p18_legacy_reopen_probe.py` was executed in two independent Linux processes using the same read-only interpreter (Python isolated mode, bytecode writes disabled). Baseline source was `1d748a7b`; replacement source was `fc8773da`. The first process stores a legacy batch without a forecast time-basis marker, freezes a supplemental input and interrupts before stream progress commits. The second process opens that SQLite file under the replacement source, compares the complete recovered chunk against both the persisted input and the captured original serialization, checks unchanged batch payload, and verifies no second delivery on another progression call.

Reproduction, with source roots pinned to those revisions and a new empty evidence directory:

```sh
"$PYTHON" -I -B tools/ci/p18_legacy_reopen_probe.py "$BASELINE_SRC" "$EVIDENCE_DIR" freeze
"$PYTHON" -I -B tools/ci/p18_legacy_reopen_probe.py "$CANDIDATE_SRC" "$EVIDENCE_DIR" resume
```

Actual result: both processes exited 0; the resume process printed `legacy chunk identical across process/runtime restart; duplicate delivery absent`. Retained outputs are `legacy.sqlite3` and `frozen-event.json`. This demonstrates legacy host delivery preservation, not installed-package Worker or cross-version migration admission.

Preserved constraints: frozen economic observations and event identities; original checkpoints and ledgers; account reconciliation and uncertain-order barriers; Funding Carry mathematics, fixed 30-symbol research universe, 99% completeness and liquidity eligibility. Existing #331 nullable-history, official-revision and precise async request mechanisms remain the implementation baseline.
