# Official Demo Futures execution contract

**NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED**

The P7-D02 contract supports offline construction and response injection for
official Demo Trading. P7-D03A adds a separate fixed-host network boundary that
requires process-local authorization and complete bounded-plan admission. The
Windows CLI creates that authorization from an explicit, account-bound Demo budget.
`DemoExecutionTransport` is an `OfflineTransport`: its delegate must also be an
offline transport. Its fixed host identity is `https://demo-fapi.binance.com`,
but it never constructs a URL, opens a socket or follows a redirect.

## Construction and admission

1. Bind `Credentials` and `FuturesClient` to `Environment.DEMO`.
2. Inject an offline delegate into `DemoExecutionTransport`. Writes are disabled
   unless a new process-local `DemoExecutionAuthorization()` is supplied. This
   object grants only injected writes and cannot be pickled. Neither environment
   variables nor stored account state can create it.
3. Construct `DemoFuturesAdapter` with the existing `PaperStore` protocol journal.
   The inherited identity check binds Demo, account alias and API-key digest.
4. Acquire rules with `observe_demo_rules(adapter, source_version=...)`. Both
   exchangeInfo and account leverage brackets use that same Demo client. Production
   observations and PAPER_SIMULATION account assumptions are not used.
5. Construct `DemoExecutionGateway` with that account-bound observation and inject
   it into the existing `TradingController`. Use explicit shared risk limits and
   the existing quote and account reconciliation paths before submission.

The supported instrument is NVDAUSDT, with MARKET/LIMIT BUY/SELL, client-ID order
query, open-order query and cancellation. Existing Decimal validation, quantity,
price and notional filters, brackets, available margin, one-way mode, leverage
configuration, five-second account freshness and shared risk limits remain active.
Missing required evidence rejects admission. The test fixtures represent injected
Demo responses, not verified online account conditions. A custom human-readable
source label cannot substitute for querying the Demo client.

Direct Demo adapter submission is blocked outside gateway admission. The original
FuturesAdapter submit/cancel offline-transport checks are retained, with an exact-type
DemoNetworkTransport extension requiring independent active authorization and a
one-use approved request. The ordinary
read-only network transport still rejects POST/DELETE/PUT, including in Demo.
Production requests cannot pass the Demo transport, and production credentials
cannot construct its client. The authorization is never a production capability.

## Original capital history import

Use `capital-history-import --source <local-file>` with the existing Demo CLI
account arguments to initialize the original 7 USDT grid and 20 USDT portfolio
allocations. The source file uses `factorlab.trading.storage.dumps` encoding so
Decimal amounts and original timestamps retain their types. Its top-level fields
are `receipt_id`, `manifest`, `sleeves`, and the explicit Decimal `fee_rate`.

The manifest identifies the original account, declares `history_complete: true`,
and maps every original allocation ID to its economic identity. Each sleeve
supplies its original instance, logical strategy, allocation, capital, initial
cash/inventory, owned symbols, creation time and trading session. Grid evidence
includes the complete deployment journal IDs and order IDs; portfolio evidence
includes the complete task journal IDs. Both require independently supplied
complete order/event ID lists in `source_receipt`, plus `history_complete: true`.
Current journal scans alone are not evidence that the source history is complete.

Import reconciles through official reads and does not authorize network writes.
All sleeves must export successfully before adoption. The first complete export
is frozen under the original receipt; interrupted startup reuses it rather than
reconstructing economic history from current balances. Existing order ownership
must agree with the imported instance and allocation. Startup resumes the same
receipt and original order IDs; official account equity is a risk input, not a
source of additional allocation cash.

## Dynamic symbol discovery

第一阶段以离线及官方只读能力验证为主，正式云端执行交由最终集成部署任务，不制造不必要的验收交易。

独立 worktree、独立 PR，不自动合并。

不新增第二个账户执行所有者，不为每个标的创建一套交易引擎。

The account-bound registry accepts `PERPETUAL` and `TRADIFI_PERPETUAL`
contracts only after checking trading status, LIMIT/GTC support, supported filters,
and the account's observed leverage/margin configuration. Discovery grants no
capital or network write permission.

A public read of `https://demo-fapi.binance.com/fapi/v1/exchangeInfo` on
2026-11-26 returned these candidate rules:

| Symbol | Contract type | Status | Price tick | Quantity step | Minimum notional (USDT) |
| --- | --- | --- | --- | --- | --- |
| BTCUSDT | PERPETUAL | TRADING | 0.10 | 0.0001 | 50 |
| ETHUSDT | PERPETUAL | TRADING | 0.01 | 0.001 | 20 |
| NVDAUSDT | TRADIFI_PERPETUAL | TRADING | 0.01000 | 0.01 | 5 |
| QQQUSDT | TRADIFI_PERPETUAL | TRADING | 0.01000 | 0.01 | 5 |
| SPYUSDT | TRADIFI_PERPETUAL | TRADING | 0.01000 | 0.01 | 5 |

The response's `serverTime` was `1794563888939`; execution must reacquire fresh
rules and account evidence rather than use this snapshot. In particular, the
existing 7 USDT grid allocation cannot fund a BTC or ETH minimum-size opening,
and the 20 USDT portfolio allocation cannot fund a BTC opening. Adding a symbol
must not increase either allocation.

Legacy portfolio recovery attributes orders from the original persisted task
batches, retaining their client IDs and allocation. A matching `pf` prefix alone
does not establish ownership. Symbol-bound capabilities and receipt sinks share
the original transport; portfolio acquisition, submission and cancellation do not
change the NVDA session's symbol, configuration or gateway rules. Configuration
POSTs and portfolio order POSTs consume the same cumulative account budget.

Instance exit-budget holds belong to original entry IDs, not to the identity of
one future strategy decision. Reductions release only holds attributable to the
same instance, allocation and symbol. FIFO determines budget attribution only;
it does not transfer inventory between strategies. A partial reduction retains
the remaining hold and its exit POST slot, so splitting an exit requires spare
POST capacity. Submitted notional uses the actual reduction price. An exhausted
budget rejects the dispatch atomically without releasing the hold. Neither an
unfilled cancellation nor a lost acknowledgement refunds a consumed POST.

## State and recovery

The existing adapter journal persists clientOrderId before dispatch. A lost submit
or cancel response leaves UNKNOWN / RECONCILE_REQUIRED. The controller and adapter
refuse blind resubmission; recovery uses GET order queries, account reconciliation
and cumulative trade/fee evidence. The existing gateway imports confirmed orphan
identities and replays only unbooked fill deltas into the shared controller ledger.
No second economic ledger is added.

Identical REST confirmations now restore an UNKNOWN record as well as deduplicate
its event. An explicit locally recorded rejection with no exchange order ID is
not queried as if it were a previously accepted order. Uncertain orders are still
queried and never inferred to be rejected from ORDER_NOT_FOUND.

## Windows Demo CLI

Run `factorlab-demo setup` after installing FactorLab on Windows. For a source
checkout, set `PYTHONPATH` to `src` and use
`python -m factorlab.integrations.binance_futures_trading.demo_cli` in place of
`factorlab-demo`. Setup first reads the current user's saved Demo key pair,
then tries `BINANCE_DEMO_API_KEY` and `BINANCE_DEMO_API_SECRET`, and finally
opens a masked local input window. It verifies the key on the official Demo
host and stores the pair and private account binding in Windows Credential
Manager. Subsequent commands read the key from there. Use `credentials-update`
to change the secret for the same API key. A different API key needs an explicit
`credentials-delete` followed by `setup`. Deletion stops writes and removes both
Credential Manager entries. Local order history remains under
`%LOCALAPPDATA%\FactorLab\BinanceDemo` and is reopened when the same key is set up
again.

| Command | Operation |
| --- | --- |
| `factorlab-demo status` | Read account balances, positions, active orders and local order status after GET reconciliation. |
| `factorlab-demo recover` | Reopen the existing journals and reconcile using GET only. |
| `factorlab-demo tradfi-sign --accept-agreement` | Explicitly accept the Binance TradFi-Perps agreement for the saved Demo account. This sends one signed request to the Demo agreement endpoint and records the result. |
| `factorlab-demo smoke-test` | Spend the single local acceptance budget. Start flat and submit one `0.04` BUY LIMIT at the fresh ask. Cancel an active known order once, then reconcile again in a separate process. |
| `factorlab-demo smoke-test --approval-id UUID` | Run a separately approved acceptance test under its own one-time budget. Reusing the UUID preserves the existing outcome and refuses a new submission. |
| `factorlab-demo smoke-test --approval-id UUID --require-tradfi-signed --close-after-fill` | Require a successful agreement receipt for this account and also authorize one reduce-only SELL LIMIT for this test's confirmed fill. The original quantity, exposure and time limits apply. |
| `factorlab-demo enable-demo --seconds 3600 --orders 4 --max-loss 1` | Enable an explicit one-hour budget of four POST attempts and a 1 USDT loss threshold. The lifetime quantity, exposure and one-open-order rules apply within the campaign. |
| `factorlab-demo update-budget --total-orders 100000 --total-notional 500000 --max-loss 250` | Enlarge an existing continuous Demo authorization's cumulative limits atomically. Preserve consumed attempts, account identity and independent control states; recover the original opening equity from the earliest same-journal campaign and audit before/after values. An identical request is a no-op. The next reconciled window adopts the new budget version without rewriting historical campaigns. This command does not resume a stopped or halted strategy. |
| `factorlab-demo buy-limit 0.04` | Submit a LIMIT from the latest best ask through the active budget and shared controller. |
| `factorlab-demo reduce-limit 0.04` | Submit a reduce-only SELL LIMIT from the latest best bid against the confirmed long. |
| `factorlab-demo cancel CLIENT_ORDER_ID` | Spend the active campaign's single cancel attempt for that known order. |
| `factorlab-demo stop` | Disable the current campaign's writes immediately. `disable-demo` and `kill` are aliases. Existing orders and positions stay recoverable through GET. |

The CLI is limited to one-way `NVDAUSDT`, quantity and net long position up to
`0.04`, up to `7 USDT` of notional and margin, and one open order. Orders must
still satisfy current exchange filters and account settings. A campaign's expiry,
opening equity and consumed writes survive restart. The CLI reconstructs the
in-process capability only for an active campaign and matching account. An HTTP
400 stops the run and retains the sanitized response. An uncertain write spends
its attempt and is recovered by querying the same client ID. A GTC order may
stay active after a stop, expiry, or an uncertain response. Inspect the reported
orders and positions after any incomplete run.

The agreement is an account operation separate from the order budget. Run
`tradfi-sign` only after reviewing Binance's agreement. Normal startup, order
rejection and recovery never trigger it. Repeating the command returns the
stored response. The [Binance API reference](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/trade#futures-tradfi-perps-contract-user-data)
documents the endpoint and its Production host. The CLI only uses the official
Demo host and retains the actual Demo response.

## P7-D03A network admission

`DemoNetworkTransport` is separate from the offline delegate contract. Its URL is
constructed from the literal official Demo host, and `_NoRedirect` disables HTTP
redirects. Only the existing order POST and specified-order DELETE may pass the
write boundary. Account configuration, transfers and withdrawals remain absent.

`DemoExecutionPlan` requires a Demo credential-bound account, NVDAUSDT, immutable
MARKET/LIMIT type set, positive Decimal quantity/notional/loss/margin limits,
positive order/open-order/time limits, UTC expiry, client-ID prefix and explicit
cleanup/recovery policies. The direct constructor requires explicit limits. The
Windows CLI uses its documented risk limits with an explicitly enabled campaign
or the one-time smoke budget.

`DemoNetworkAuthorization(plan)` is independent of offline authorization and
cannot be serialized. It expires by both wall-clock deadline and monotonic elapsed
time. For an enabled Windows Demo campaign, the CLI checks the persistent budget
and account on startup before creating a new capability.
Bind the existing controller using `gateway.bind_controller(controller)`; its
process-local admitted intent proves the shared risk path was traversed. Rules
must be the current process's account-bound observation from the same Demo client.

Before dispatch, admission requires explicit canTrade and observes quantitative
lock events: ACCOUNT or order-symbol isLocked=true blocks, false records only
that named indicator as NOT_LOCKED, and valid omitted indicators are NOT_REPORTED
without independently blocking Demo. No global unlocked certificate is required.
Failed, malformed or conflicting observations remain UNKNOWN and use existing
classified errors, cooldown and reconciliation; failure is not an absent lock.
Admission also checks fresh one-way account evidence, Demo mark price, percent-price
bands, position-risk restriction, order count, conservative aggregate collateral,
virtual loss and every required plan bound. Existing exchange filters, brackets,
mode/configuration and shared risk checks still apply. The adapter supplies a
one-use exact-parameter approval only after these checks; its existing journal
commits order identity before HTTP dispatch. The transport checks the signed key's
account digest and exact approved request before opening a connection.

Cleanup is not automatic: stop new orders, reconcile unknown IDs via GET, then
cancel only explicitly known plan orders while the capability remains active.
After expiry or revocation, GET recovery remains available but all writes,
including cleanup cancellations, need a newly reviewed bounded approval. Loss and
margin limits gate new submissions; they are not guaranteed loss stops between
observations. No background liquidation or automatic closing order is introduced.

## Closed-bar strategy composition

`DemoStrategyRuntime(session, strategy, client_id_prefix=campaign['prefix'] + '-',
expect=expect)` connects `DualMAStrategy` or `FrozenModelStrategy` to the existing
`DemoSession`. Pass the session and `expect` callback yielded by `open_session()`
under an explicitly approved active campaign. The controller-only constructor
remains available for injected offline execution.

Call `recover()` before execution, feed confirmed `closed_bar()` observations,
then feed a strictly later, fresh `Quote` through `quote()`. These are the event
entry points; the caller owns event delivery and session serialization. Bar prices
never generate fills. Orders use LIMIT GTC at the fresh ask for BUY and fresh bid
for reduce-only SELL. Target sizing uses the same prepared book as submission.

The runtime commits the signal-to-order decision before calling the shared
submission path outside the strategy transaction. Recovery never submits a
replacement, including when interruption occurred after the decision commit but
before dispatch: that signal is spent rather than risking a duplicate order.
A restored deployment must match its persisted identity; the caller must recreate
any separately approved capability in the new process. Consumed campaign POST
attempts remain in the existing persistent authorization journal.

Target sizing shares the Paper runner's pure long-only calculation, using Demo
wallet equity, reported available balance, confirmed position and exchange lot
constraints. Shared admission remains conservative about local reservations.
REST reconciliation updates the shared cash/position projection from exchange
facts, including external account changes, after missing trade deltas have been
booked. Actual confirmed fees are journaled independently of the local fee budget.
Synthetic `fill()` and `reject()` are blocked on the Demo gateway.

`pause()` persists an operator pause; `resume()` reconciles before enabling
new decisions. `stop()` persists a terminal deployment stop without cancelling
orders or closing positions. Recovery and restart preserve operator pause/stop.
`disconnect()` suspends new orders until GET recovery; `recover()` queries existing
identities and books missing deltas without replacement POSTs. `kill()` changes only local state
and blocks every strategy-generated order, including reductions. It neither
cancels nor liquidates. Explicit cancellation still requires the existing
independent write authorization. A bar-sequence gap pauses execution.

Offline execution evidence is retained under `docs/validation/p7-m02a/`.
For an online session, supply actual account identity, strategy/model bundle and
source/interval binding, client-ID prefix, allowed order types, quantity,
notional, total/open-order, loss, margin and time limits, UTC expiry, and explicit
cleanup/recovery policies. Review those values and grant an independent bounded
Demo network authorization; offline execution approval is not that authorization.

## P7-D03B minimum online integration

A separate authorization is required before online writes:

1. Review the Demo-only boundary and approve every plan limit, unique ID prefix,
   expiry, cleanup and recovery policy. Create a new process-local network capability
   only in that authorized session. Do not reuse the offline delegate as a network
   client; production writes remain unconditionally blocked.
2. In one bounded session, load existing Demo credentials securely, synchronize
   time and fetch Demo NVDAUSDT exchangeInfo, position mode, symbol configuration,
   leverage brackets, available margin and existing orders. UNKNOWN blocks entry.
3. Confirm test quantity, price, notional ceiling, maximum order count and cleanup
   plan with the user. Start with one LIMIT order and query/cancel by the same ID;
   only perform MARKET execution under the separately authorized bounded plan.
4. Verify partial/final fills and fees from Demo order/trade reads, then restart
   and reconcile without replacement orders. Retain capability/status evidence
   only, never raw private payloads, credentials or signed URLs.

P7-D02 engineering acceptance does not claim an online Demo placement, cancellation,
fill, account-specific permission check or financial admission.

## P7-M02B account and plan review

Run the one-shot official Demo preflight with the existing Demo environment
variables. Add `--credential-dialog` to enter an existing pair into the local
masked window. The report includes selected account facts for the operator.

```console
python -m factorlab.integrations.binance_futures_trading.demo_preflight --credential-dialog
```

The preflight synchronizes time, reads exchange rules and authenticated account
facts, and observes the Demo mark and top of book. A successful signed GET verifies
USER_DATA access. Account `canTrade` and the key's TRADE permission are separate.
The latter is UNKNOWN through these reads. Omitted quantitative indicators in a
valid response are NOT_REPORTED. The report distinguishes an applicable lock from
an unknown or conflicting response. See the
[P7-M02B observation and plan worksheet](validation/history/README.md)（原路径：`docs/validation/p7-m02b/README.md`）.

For a complete proposal, construct the existing `DemoExecutionPlan` with the
reviewed limits and pass it to `inspect_demo(credential, plan=plan, limit_price=...)`.
The first-order estimate uses the observed Demo ask for a proposed opening BUY.
LIMIT needs an explicit price for review. The checker uses the exchange quantity
grid and minimum notional, then checks the larger reservation used by the gateway
against the plan. It also checks configured leverage against the applicable tier.
The controller will apply its own risk limits and fee reserve at execution.

### GET recovery with the existing journals

Use the original protocol and controller `PaperStore` instances and the same
Demo credential pair. After time sync, construct the adapter with
`DemoNetworkTransport()` and acquire a fresh `observe_demo_rules(adapter, ...)`.
Reopen the gateway and controller with the persisted account, instrument mapping
and fee rate. Then call `gateway.recover(controller)`. The shared store normally
contains the last quote. Supply a fresh Demo quote through `controller.quote()`
if recovery must import an orphan protocol order and the shared quote is absent.

Recovery queries the journaled client order IDs and the trades that explain any
new cumulative fill. It books missing quantity and actual fees into the shared
ledger and refreshes the account projection. An unknown order remains subject to
reconciliation. An authorized Demo cancellation goes through
`controller.cancel(client_order_id)` after the known order has been reconciled.
