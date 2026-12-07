# EXH execution validation

## Engineering and financial evidence

The published baseline is #391 → #392 → #393. The initial three-security replay compared normalized minute data and five-minute aggregates at 387 checkpoints across a 24-hour trading date. It reduced serialized response bytes and response rows by approximately 80.5%; it did not exercise a valid strategy every minute.

Closing-phase replay passed four tests in 90.46 seconds: three securities, all four phases and 387 checkpoints, followed by 36 closed-phase revisits without another tail request. A closing refresh occurs after the actual phase end plus the 15-minute revision overlap. Missing minutes remain retriable, and matching stream corrections can still change closed history.

The targeted stream/cache/protocol run passed 18 tests in 7.67 seconds. Its end-to-end test uses local HTTP and WebSocket servers with actual MarketDataClient, AlpacaStream, MarketWorker, SQLite, MarketDataService, cache/provider, StrategyData and persisted AlpacaInstance events. It covers disconnect/reconnect REST recovery, duplicate/late bars and updatedBars, a stream-only gap repair, demand/receipt cursor recovery, child-process exit before atomic cache pointer replacement, orphan reclamation, concurrent old/new provider reads and frozen event replay. These are local protocol fixtures, not official market observations.

The minute acceptance fixture exposed a guarded-Worker dependency defect: phase validation imported the pandas-dependent calendar after the external-IO guard. Phase names now live in a lightweight shared contract, reexported by the calendar; the guard is not relaxed and numerical libraries are not unconditionally preloaded.

The full-day differential completed successfully in 19,215.41 seconds: both groups ran 1,440 loop checkpoints across all four phases and four Host restarts, with equal serialized financial outputs (frozen events, orders, executions, holdings, cash, account, checkpoint and plans). The terminal checkpoint is clamped before DAY expiry, so 1,440 loop iterations must not be described as 1,440 distinct decisions. The tested source was HEAD `da7c721f0e7d699ecb26947674b0543cd1a7bb71` plus the launch-time uncommitted repairs; its source patch and harness were preserved before subsequent adaptations.

Incremental/full requests were 5,996/9,560, response rows 44,130/2,072,160 and serialized response bytes 4,194,548/170,639,132. Incremental tick p50/p95/max were 3.308/4.781/7.948 seconds, with sampled tree RSS peak 477,659,136 bytes. Incremental mean ticks rose from 1.281 seconds in the first 120 checkpoints to 4.832 seconds in the last 120, so history-related growth remains observable. Full p95 was 11.718 seconds; checkpoint 577 had an 8,154.901-second wall-time outlier. Existing Worker telemetry locates 8,151.489 seconds between the parent decision request and the child entry marker; recorded Worker stages total only 0.313 seconds. Adjacent HTTP/row/IO samples are ordinary. The cause of that pre-entry delay remains unknown; it is not evidence of strategy computation or cache processing taking 8,155 seconds, and prevents a fair total-wall-time speedup claim. Both groups submitted 50 orders. Exact distinct-decision counts were not separately exported, and temporary pytest databases were subsequently reclaimed; the 1,440 loop count is retained without upgrading it to a distinct-decision claim. These measurements use Windows, simulated in-process market transport and deterministic fills; they establish neither Linux/Azure capacity nor sustained production scheduling. The free-account adaptations were integrated only after this run and require separate targeted validation.

## Free-account overnight capability

The official [24/5 Trading documentation](https://docs.alpaca.markets/us/docs/245-trading-for-trading-api), retrieved on 2026-12-06, distinguishes data subscriptions from trading permission. Free-plan `overnight` supports latest bars, real-time indicative quotes, 15-minute delayed latest trades and snapshots. Free-plan historical bars/quotes/trades use `boats`, with the request end at least 15 minutes old. A real-time BOATS/SIP HTTP 403 is not evidence of denied overnight trading permission.

A fresh read-only check at 2026-12-06T21:36:21Z agrees with the official clock: Sunday 16:36 EST, before the overnight window. The account is ACTIVE and unblocked; SPY and QQQ are active/tradable with `overnight_tradable` in attributes. Neither response exposes a top-level `overnight_halted` boolean; its absence is not a verified halt-status value. No market-feed requests were made outside the window. The single in-window probe completed at 2026-12-07T01:19:07Z (Beijing 09:19, New York Sunday 20:19), belonging to the December 7 trading date. All four overnight REST endpoints and delayed BOATS minute history returned HTTP 200 for SPY/QQQ. Latest bars opened at 01:03Z and arrived at 01:19:16.641Z (976.641 seconds after opening); trades were approximately 905.702–908.038 seconds old. Snapshot components retained their different event times. Overnight WebSocket connected, authenticated and acknowledged quotes/trades/bars subscriptions; the bounded sample received quote events only, so streamed bars/trades remain unobserved. Quote events led local receipt by approximately 55–61 milliseconds; both timestamps remain unchanged, rather than suppressing the clock discrepancy. These quotes remain indicative, not executable order-book evidence.

The integrated client supports overnight latest bars and snapshots while requiring an explicit BOATS client for delayed history. Four isolated endpoint/provenance/timestamp tests passed in 0.08 seconds. Explicit `autonomous_limit` pricing retains the original strategy limit as reservation price and removes the execution-quote requirement only for declared Alpaca direct LIMIT orders; inventory valuation still uses official marks and capital/risk admission remains active. The integrated free-feed, autonomous-pricing and qualification regression passed 34 tests in 2.07 seconds. The autonomous-pricing patch also passed 18 focused cases in 2.89 seconds in an isolated checkout. Durable-plan cases cover missing official inventory marks, shared-sleeve reservations, unpriced foreign MARKET buys, cross-zero rejection, owned/unowned sells, cash, restart identity and quote-free recovery. Short-eligibility cases call the existing eligibility function directly; the declared-quote case exercises data qualification. These are not official Paper evidence or integrated full-day results. The earlier 125-test run includes overlapping baseline regressions and is not added to the focused count. Trading permission remains unverified until an official order response; the missing isolated test allocation/Owner is separate from data entitlement.

## Official Paper capability

The official read-only observation in `paper-capabilities.json` was acquired at 2026-12-06T20:02Z. Account and asset eligibility do not establish executable market-data entitlement or order capability.

| Capability | Evidence | Result |
|---|---|---|
| Account | ACTIVE, not blocked | Observed |
| SPY/QQQ extended eligibility | `overnight_tradable` asset attribute | Observed |
| SIP/BOATS latest | HTTP 403 | Not authorized in that observation |
| IEX latest | Successful response with stale event time | Not executable in that observation |
| Free overnight latest | Successful response with stale event time; indicative quote semantics | Not an executable quote |
| EXH official order/fill/recovery | No EXH official test order submitted | Unverified |
| Isolated EXH funding/Owner | No current explicit allocation identified | Blocked |

A separate local entry discovery at 2026-12-06T21:05:23Z (Sunday 16:05 EST) occurred before the overnight session. It did not repeat already rejected endpoints. Existing formal strategy allocations exhaust their configured budget; they are not EXH test funds. Historical isolated order journals contain no current funding allocation.

Premarket, postmarket and overnight official execution therefore remain separately unverified. Offline fills must not be presented as official Paper fills.

## Resource applicability

The current available execution environment is Windows. No authorized, accessible isolated Ubuntu 24.04 environment has been identified. Historical cgroup records and production host connection details do not establish a current isolated test entry.

The 2-vCPU/1-GiB Binance + Alpaca + shared-management joint acceptance remains unverified. Windows replay measurements are not Azure capacity results. No production Owner, venv, strategy allocation or risk limit was changed.

## Review and readiness

Initial Codex reviews completed for the aggregate change and both dependent PR differences. They identified phase calendar-event qualification, phase-policy-only routing, retired/blocked market demand, corrective deployment gating, intentional idle health, reconnect history ingestion and delayed economic ACK/fee replay defects. Corresponding repairs are integrated; financing and phase-host regressions passed 42 tests in 13.29 seconds, and subscription/qualification/health regressions passed 13 tests in 6.48 seconds. The final execution review found an autonomous-pricing deadline defect: skipping quote validation also skipped the quote's time-window gate. Submission now checks the original extended trading date's 20:00 New York deadline independently of quote quality at each shared order-admission gate, including final fresh-account admission. The deadline/autonomous/recovery regression passed 29 tests in 3.86 seconds; the focused deadline-fix re-review reported no findings.

Execution/runtime/data prerequisites have been moved into #392. Its own source tree passed 34 free-feed, autonomous-pricing and qualification tests in 4.11 seconds. The assembled #393 production-code delta is financing replay; its incremental recovery/economic-time review reported no findings. The execution/foundation incremental review is complete; its deadline finding is fixed and re-reviewed without remaining findings. All three PRs are ready for engineering review with opt-in/default compatibility preserved. Merge order remains #391 → #392 → #393. Official Paper enablement still requires the isolated allocation/Owner and official lifecycle evidence; constrained production capacity still requires the Ubuntu/Azure joint measurement. Feature scope is frozen; neither merge nor deployment is part of this delivery.
