# P16-02: Binance margin portfolio execution

## Core implementation

The existing draft PR #312 contains the Binance increments. Latest `origin/main`, including merged shared accounting PR #308 (`0440b9d7`), is integrated without conflicts. Its accounting implementation is reused, not reimplemented. PR #306's state-only historical warmup correction `467c86af8f1c0c49ae8c8c1dbfd5a7b58535e400` is also integrated. Its owner confirmed the later main synchronization changes no consumer code. The remaining diff against main includes the still-unmerged #306 dependency, not a duplicate copy of #308 accounting.

Signed planning, phased confirmed-close reversals, fill accounting, SQLite recovery, capital allocation and risk admission reuse `PortfolioExecutor`, `PortfolioStore`, `CapitalPolicy` and the existing V2 protocol. The opt-in futures policy is distinct from equity short collateral. Official equity/available/initial/maintenance margin remain exchange facts; sleeve margin attribution, static capital budgets and independent reserves remain internal estimates. Exchange leverage does not automatically enlarge funded gross exposure.

V2 target weights, target quantities and quantity deltas freeze signed deltas at acceptance. Explicit zero closes; omitted symbols remain unchanged. Native MARKET orders persist a separate capital reference price, never a fabricated limit price. Generated children restore ownership from their persisted plan. Partial fills, cancellations, rejection and UNKNOWN recovery preserve original order identities and confirmed inventory.

P16-03's isolated MARKET gate (`695d561e`) and immutable intervention facts (`59ca4bd6`) are integrated. Their owner confirmed these contracts have not subsequently changed. TIF qualification remains GTC-only; MARKET omits exchange `timeInForce`.

## Offline engineering acceptance

- Post-main shared execution/allocation/equity-margin and existing Demo fresh-capital/pending rejection/budget migration/instance/exit/strategy-budget regression: **199 passed**, 25.41 s.
- Integrated intervention/signed futures/V2/MARKET regression: **28 passed**, 4.95 s.
- Previously pending MARKET/instance/migration combination: **56 passed**, 1212.29 s. Its completion notification is now collected, rather than inferred from partial progress output.
- Independent exchange arithmetic covers wallet, signed mark PnL, realized PnL, actual fees, positive/negative funding deduplication, margin occupancy and confirmed release. No short-sale notional is credited to the futures wallet.
- Zero-target owned exits succeed with incomplete funding coverage; nonzero weighted sizing and opening admission retain their funding reconciliation requirement.
- New capacity workload exercises 30 signed symbols through ten alternating rebalances with SQLite reopen after each first execution turn, checking final holdings, official margin and wallet independently.

The further pre-main migration/dynamic-capital/futures combination also completed: **61 passed in 1256.61 s**. All previously pending migration runs are now collected. Final warmup/capacity regression passed **8 tests in 75.89 s**. The post-main constrained run including real V2 Workers passed **30 tests in 56.86 s**.

## Official Demo execution evidence

**Short round trip not yet executed.** P16-01 deployed its original-owner terminal-confirmation repair at **2026-12-01 11:22:03 UTC**, after exact admission of both original packages. At 11:22:53 UTC funding was RUNNING, XRP READY, pending/outstanding empty and UNKNOWN zero. Original DOGE 104 inventory and the original XRP NEW order were preserved; cumulative POST remained seven. The original automatic rollback was closed through its recorded recovery path. These are recovery facts, not P16-02 short-trade evidence. The owner is now performing network/restart fault validation, so new short execution must not overlap that window. P16-02 capability changes have not been deployed/admitted to that owner; its feature deployment and existing-owner admission must follow before the minimal official short round trip. No competing owner or standalone REST writer is introduced. Existing DOGE/XRP inventory cannot be borrowed for this validation.

The official entry is the existing `DemoInstanceOwner.execution` V2 adapter and `DemoInstanceOwner.poll()` scheduler. Use an already funded validation allocation with explicit futures policy and shorting declaration; preserve other risk limits. Select a symbol without another owner's position or live order. Record fresh rules, executable quotes, official account facts and remaining original authorization, then choose the minimum compliant negative target quantity. After confirmed opening fill and reconciled ownership, submit a separate zero target; its closing child must be BUY/reduce-only. UNKNOWN outcomes must be recovered under the original identity.

Retain original client/exchange order IDs, actual quantities/fees, before/after wallet/equity/initial/maintenance margin, positions and open orders. Round opening quantity upward to valid LOT_SIZE/minimum-notional constraints. Account for both POST attempts, both notionals, fees and the existing exit reservation; concrete amounts require current owner facts, not historical budgets. Do not create a separate approval process or induce liquidation.

## Resource constraints

### Local hard-constrained measurement

`python -m tools.evidence.p16_capacity` uses a Windows Job Object with affinity CPUs 0/1 and an aggregate committed-memory hard limit of **1,073,741,824 bytes**, inherited by subprocesses. The first run included signed/V2/MARKET/intervention tests and the 30-symbol/ten-rebalance recovery workload: **29 passed in 51.50 s**; wall time **51.982 s**; peak process commit **41,291,776 bytes**; peak aggregate job commit **52,031,488 bytes**. Coordinator RSS changed from **21,893,120** to **22,175,744 bytes**. These are offline Job measurements, not cloud coexistence or a long-duration service leak verdict. The post-main follow-up includes the actual two-instance V2 strategy Worker load/decision/recovery test under the same hard limits: **30 passed in 56.86 s**, wall time **57.369 s**, peak individual process commit across the job **47,198,208 bytes**, peak aggregate job commit **78,098,432 bytes**. Coordinator RSS changed from **21,929,984** to **22,212,608 bytes**. This captures short-lived Workers inside the aggregate job even when minute-scale cloud sampling misses them; the process maximum is not an attributed Worker-only RSS.

A final run adds Job accounting of aggregate CPU across **6 processes**: **30 passed in 48.12 s**, wall **48.615 s**, user CPU **32.875 s**, kernel CPU **8.796875 s**, peak aggregate commit **78,413,824 bytes**, maximum process commit **47,296,512 bytes**. CPU consumption is about **0.857 CPU cores on average** across the measured wall interval. Machine-readable results are retained in `capacity-evidence.json`.

The final reconciliation/classified-force-order workload is now included under the same hard limits: **41 passed in 48.43 s**, wall **48.773 s**, user CPU **37.515625 s**, kernel CPU **3.4375 s**, six processes, peak aggregate commit **78,852,096 bytes** and maximum process commit **47,783,936 bytes**. Coordinator RSS changed from **22,204,416 to 22,495,232 bytes**. This verifies the added mismatch-evidence/restart path within the constrained workload, without attributing the job-wide maximum to an individual Worker.

### Azure coexistence and retained growth evidence

Read-only host measurement finds **2 CPUs**, **887 MiB visible RAM**, 442 MiB available and 440 MiB swap used. Binance Execute, Alpaca Paper and the TradFi observer are simultaneously running. Cgroup observations on 2026-12-01:

| Service | Current charged bytes | Lifetime peak charged bytes |
|---|---:|---:|
| Binance Execute | 87,445,504 | 115,195,904 |
| Alpaca Paper | 79,855,616 | 244,043,776 |
| TradFi observer | 25,952,256 | 114,028,544 |

Current combined cgroup charge is **193,253,376 bytes**. Peaks occur at different times and are not a simultaneous sum. Existing retained capacity evidence covers **2,890 samples**, 2026-11-28 21:49:26 UTC through 2026-12-01 11:12:48 UTC. Host mean busy CPU is **4.342%**, maximum sampled interval **29.536%**; minimum available memory **365,556 KiB**; OOM counter increase **0**. Swap traffic is present and must not be described as swap-free operation.

Analyze memory within PID lifetimes: one 40,122-second Alpaca segment grew from **75,928 to 117,468 KiB RSS**, maximum **125,876 KiB**; other longer segments declined (e.g. 64,057 seconds: **102,504 to 51,584 KiB**). Restarts prevent treating the overall endpoints as one continuous process. Existing minute-scale samples observed **no Worker descendants**, so they do not establish Worker high-water memory. The constrained Worker run addresses offline aggregate peak; direct individual Worker peak and a stable combined long-run acceptance remain open.

No services were stopped or restarted for these observations. A subsequent read-only observation finds Binance Execute failed since **2026-12-01 11:25:02 UTC**, while Alpaca remains active with its current lifetime starting **11:02:08 UTC**. The Binance owner identified a real RATE_LIMIT recovery-order failure and is validating its recovery repair; the 24-hour validation window has not started, and this recovery does not deploy P16-02 capability. Earlier simultaneous-service samples therefore remain historical evidence, not current uninterrupted coexistence acceptance. No Worker telemetry matched the queried service journals or the retained Binance and Alpaca `instance_decisions.result` / `instance_switch_events.payload` records in their active deployment databases. Existing Worker self-receipts expose Linux `max_rss` in KiB, but individual receipts still need to be recovered from retained execution evidence. Azure offline representative-load execution and 30-symbol market collection must avoid competing with the existing account owner; public-market cold collection is currently paused for owner rate-limit diagnosis.

## Liquidation and ADL boundary

`exchange_intervention_facts()` persists immutable `INSURANCE_CLEAR` income evidence and is forwarded by the portfolio adapter. Account/type/transaction identity conflicts fail rather than overwrite evidence. Facts retain amount/asset, exchange time/source and raw-evidence linkage; absent order association stays absent. These records are not fills or funding and do not by themselves prove liquidation or ADL.

Known owned fills support ordinary close accounting. Unexplained external position changes retain the ownership-mismatch freeze; they are not assigned invented order IDs. P16-03's minimal `3f2a8446` classification/acquisition increment is integrated. The official connector's `force_orders` contract explicitly distinguishes `autoCloseType=LIQUIDATION` and `ADL`; no client-ID prefix inference is needed. Sources: [official endpoint/query contract](https://github.com/binance/binance-futures-connector-python/blob/a6bfbbf10fe2c1b4eb76fc24ffb82eb94bf9df89/binance/um_futures/account.py), [official USD-M response model](https://github.com/binance/binance-connector-python/blob/da0538e188d5d367cbe947dc49aa23aa5781fef5/clients/derivatives_trading_usds_futures/src/binance_sdk_derivatives_trading_usds_futures/rest_api/models/users_force_orders_response_inner.py).

`force_orders_window(*, start_time, end_time, symbol=None, max_requests=256)` acquires both categories over explicit inclusive UTC/epoch-ms bounds. Saturated 100-row windows are bisected; saturated milliseconds or request exhaustion fail without declaring coverage. Facts and completed leaves persist atomically, allowing restart over unfinished ranges. Official order ID, client ID, query class and raw response are retained; forced-order amount/asset remain absent, not invented income. Protocol-format offline classification/paging/conflict/restart tests plus signed execution/V2/MARKET regression: **34 passed in 14.48 s**. The `60ad7696` follow-up is integrated: `force_orders_coverage(*, symbol=None)` exposes exact account-wide or symbol scope; `force_orders_window(..., refresh=True)` explicitly re-reads the requested creation-time window and preserves distinct `updateTime` revisions. Default snapshot coverage does not promise live synchronization. NEW→FILLED with updateTime beyond the creation window, scope separation and the joint execution suites passed **35 tests in 5.20 s**.

Normal owned close fills remain normal close accounting; typed forced-order facts identify liquidation/ADL, while unassociated external changes remain unclassified. On a futures ownership mismatch, the shared executor now consumes acquired intervention facts into the existing persisted plan's `position_intervention_evidence`, scoped to the exact account and symbol. The mismatch remains frozen, including for INSURANCE_CLEAR; evidence does not establish the cause of a quantity discrepancy or book a fill, fee, cash movement or margin release. Restart regressions cover LIQUIDATION, ADL, INSURANCE_CLEAR and unknown changes, exclude foreign-account/symbol facts, and preserve original holdings/cash and submission count. The combined consumption/protocol/signed/V2 suite passed **36 tests in 5.27 s**. No official liquidation/ADL event has been evidenced, and none will be deliberately induced. The earlier WAF-blocked documentation page is not cited as protocol evidence.

## Remaining actual blockers

- The existing Binance owner is failed following a real RATE_LIMIT recovery-order fault. P16-01 is validating the recovery repair and original-package compatibility before restarting its validation window; the 24-hour window has not started. P16-02 feature deployment/admission and official minimal short-open/close reconciliation follow that owner recovery, not the earlier terminal-confirmation deployment.
- Official liquidation/ADL occurrence is not claimed. Explicit classified acquisition, snapshot coverage, refresh and offline recovery are implemented and verified; any acquired forced order still needs actual fill/fee reconciliation before accounting.
- Complete individual Worker peak and stable long-run coexistence evidence before declaring full resource acceptance. Previously pending migrations and constrained Worker runs have completed.

Keep PR #312 draft until these acceptance gaps are resolved; do not merge automatically.
