# P16-03 — Market data and exchange execution

## Data contracts

`ClosedBar.quote_volume` preserves exchange-reported quote volume; missing legacy values remain unknown. `closed_at` is the exclusive bucket boundary; `exchange_closed_at` preserves the inclusive exchange timestamp. `available_at` and `received_at` record acquisition availability and receipt rather than pretending the historical bar was received at its close.

The shared Demo acquisition path projects these fields through the persisted bar payload into V2 observations. Decision time is the actual decision boundary, independent of the historical bar's effective time.

## Implementation and evidence

Base revision: `a230ced8`.

- The underlying order parameter mapper already omits `timeInForce` for MARKET, includes it for LIMIT, and maps one-way reduce-only. Exchange filter validation already covers quantity grids, tick sizes and minimum notional.
- Initial shared bar acquisition now pages the declared historical window, rather than truncating it to 1,000 bars. Market history/funding jobs share four executor workers instead of creating an executor per symbol/stream.
- Focused quote-volume, 1,440-hour pagination/incremental, feed restart, V2 host/context, symbol-context and futures trading regressions: **121 passed in 12.44 seconds** (`python -m pytest tests/integrations/test_p16_market_data.py tests/integrations/test_demo_market_feed.py tests/integrations/test_demo_symbol_collections.py tests/integrations/test_demo_instance_host.py tests/integrations/test_demo_strategy_context.py tests/integrations/test_demo_portfolio_symbol_context.py tests/integrations/test_binance_futures_trading.py -q`).
- Receipt timestamps do not participate in ClosedBar equality, preserving identity-based replay deduplication across later observations of the same exchange bar.
- Shared bar repair now requests only the first contiguous missing range inside the required persisted window; a complete window continues forward from its latest close. Retention keeps the largest active shared window per symbol/interval plus the unconsumed ranges of in-progress warmups. Acknowledged historical batches no longer pin their market-cache rows; durable event/decision records remain separate from this cache retention policy. Gap repair, retention, 30-symbol warmup and host regressions passed **16 tests in 16.89 seconds**.
- TODO: Complete full V2 field propagation coverage, legacy journal replay compatibility and multi-symbol incremental validation.
- V2 now accepts optional `data.warmup_bars` and `data.warmup_batch_bars` (default 24). Historical events carry `historical: true`; the runtime rejects any targets/orders/cancellations before committing them and never calls the execution adapter for historical receipts, including recovery. `DemoHistoryWarmup` persists per-instance/package cursors and advances them after durable decision acknowledgement over shared bars. Live bar decisions wait for warmup readiness. A 30-symbol × 1,440-hour state-only projection test covers 60 bounded batches, cursor reconstruction and subsequent gap recovery; real isolated-Worker tests cover checkpoint replay and rejected execution proposals. The focused V2/warmup/package batch passed **46 tests in 30.02 seconds**. The legacy realtime/V1/feed/warmup batch subsequently passed **135 tests in 42.33 seconds**.
- PR #306 declares `history_limit=1` and accumulates 1,440 hours in its strategy checkpoint. Consumer revision `467c86af` declares a 1,440-bar warmup in 24-bar batches and returns state-only historical decisions. Its isolated integration with public contract revision `cfaf17f2` was reported as **18 passed**, covering Funding Carry, warmup and market data; the consumer revision is not included in this branch.
- The instance submission entry accepts one-way MARKET and LIMIT without changing the legacy entry. Focused admission tests preserve owner/capability checks and confirm that MARKET mapping contains neither price nor timeInForce. These tests and existing capability/session recovery regressions passed **19 tests in 5.33 seconds**. Portfolio capital admission remains a separate integration dependency.
- Historical warmup waits for a completed funding acquisition for every declared traded/reference funding symbol before consuming its first batch. A successful empty public response satisfies acquisition readiness; an outstanding/failed request does not. This readiness is reacquired after process restart so bars cannot race ahead of startup funding collection. Warmup, funding context, symbol collection and host regressions passed **19 tests in 16.84 seconds**.
- TODO: Complete funding/index-price provenance, execution-adapter capability audit and order recovery validation.
- TODO: Record official public-data responses and owner-executed Demo order evidence.
- `tools/measure_p16_demo_market.py` provides credential-free public acquisition measurement on Linux, reusing the official public capture helper and production `read_closed_bars` parser. It uses a new output directory, persists raw responses and parsed bars in SQLite, retains one page at a time, and records wall/CPU time, peak process RSS, endpoint request counts and database size. The fixed cold acquisition needs 152 GETs: 90 Kline pages, 30 premium-index, 30 funding-history, one time and one exchange-info request. It is sequential to avoid competing with the account owner. Admission stops at 160 requests or 600 seconds; an already-started HTTP request has a 15-second timeout. Funding responses are captured as evidence, not treated as account income or asserted complete history.
- TODO: Run the cold acquisition measurement under the owner's 2 vCPU/1 GiB resource boundary; separately measure Worker warmup and steady-state resources. The acquisition tool does not measure a running strategy or impose cgroup limits itself.

## Official Demo validation

Official writes must use the existing account owner and execution path after account recovery, UNKNOWN reconciliation, budgets and campaign authorization have been established. No official order evidence has been collected for this report yet.

Offline regression results, official public-market responses, and official account/order evidence will be recorded separately.
