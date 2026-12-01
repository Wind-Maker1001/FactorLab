# PM-01 — Public prediction-market data coverage

## Findings

The public REST data is sufficient for exploratory event-price and contemporaneous depth research. It is **not a historical executable order-book dataset**. Current snapshots, sampled historical prices and reported trades are stored separately. No historical queue state, continuous historical depth, historical message arrival time or counterfactual fills are manufactured.

The initial acquisition's actual UTC receipt timestamps are 2026-11-30 18:06–18:14. These machine-recorded times, not the report date, govern the evidence. Full local evidence is under the Git-ignored `results/prediction/`: `prediction.sqlite`, `normalized.jsonl`, `requests.jsonl`, `raw/`, `quality.json`, `capabilities.json`, `study_selection.json`, and archived official documentation in `docs/`. Small portable examples and their provenance manifest are committed under `tests/prediction/fixtures/`. The [public contract](SCHEMA.md) is shared across research consumers.

## Acquisition and observed coverage

The initial listing traversed 20 pages of 100 markets per platform. Polymarket uses offset pagination; Kalshi uses opaque cursors and excludes multivariate markets for this listing. Additional closed/historical pages and targeted economic/crypto series were collected. These listings remain truncated: **the numbers below are observed unique markets, not total platform market counts**, and no exchange-wide coverage percentage can be calculated from them.

| Observed data | Polymarket | Kalshi |
|---|---:|---:|
| Unique contracts | 2,100 | 2,451 |
| Active contracts | 2,000 | 2,351 |
| Closed / finalized contracts | 100 closed | 100 finalized |
| Active share of observed contracts | 95.24% | 95.92% |
| Closed/finalized share | 4.76% closed; settlement not inferred | 4.08% finalized |
| Normalized Event records | 642 | 100 |
| Rule records | 2,100 | 2,451 |
| Current fee schedules | 1,807 | 347 |
| Historical price observations | 12,214 | — |
| Reported trades | 300 | 134 |
| REST depth observations | 30 | 18 |

Historical Polymarket price observations span **2026-10-30 20:00:24 to 2026-11-30 18:07:18 UTC**. The requested `interval=max,fidelity=60` returned roughly a month, not the market's entire existence. The historical-price API does not define these samples precisely enough to label them executed trades or executable quotes. The separately retrieved public V2 trades span 2026-11-20 22:15:04 to 2026-11-30 17:14:47 UTC. Kalshi's collected live/historical trades span **2026-09-26 17:54:19.107799 to 2026-11-27 11:46:56.099212 UTC**. These are sample extrema, not continuous interval coverage.

### Classification

Title-based case-insensitive substring classification is multi-label and exploratory; it is not a platform taxonomy. Reproduce it with `quality.categories`. Counts therefore need not sum to the contract total.

| Heuristic class | Polymarket | Kalshi |
|---|---:|---:|
| Macro (CPI/GDP/inflation/unemployment) | 114 | 55 |
| Fed/rates | 18 | 0 |
| Crypto | 116 | 201 |
| Candidates/elections | 349 | 3 |
| Cumulative-time wording | 714 | 2 |
| Numeric-threshold wording | 264 | 1,165 |
| Other | 754 | 1,081 |

The Kalshi heuristic misses terse Fed contract titles; actual KXFED series samples are present. Their series metadata, rather than the title heuristic, establishes the topic. Series metadata also supplies category and settlement-source material that is not necessarily repeated in market responses. Raw API taxonomy and rule fields remain available for richer classification.

## Capability evidence

`VERIFIED` means a real request returned the relevant payload, not merely that documentation advertises the feature. Endpoint success does not imply every market or history range is populated. `DOCUMENTED` features were read in official documentation but not established through successful live observation. `UNAVAILABLE` denotes the attempted path's observed failure, not a claim that every alternative is impossible.

| Capability | Polymarket | Kalshi |
|---|---|---|
| Public market metadata, status, dates and outcome IDs | VERIFIED: Gamma `/markets` | VERIFIED: `/markets`, fixed-point fields |
| Event metadata | VERIFIED embedded events; standalone `/events?limit=100` returned 406 | VERIFIED `/events?with_nested_markets=true`; ordinary events exclude multivariate events |
| Series | VERIFIED `/series` | VERIFIED `/series` and five series details |
| Rules | VERIFIED descriptions and raw resolution metadata | VERIFIED primary/secondary rules where supplied; 100 archived markets had empty primary rules |
| Current full returned depth | VERIFIED `/book`, native token bids/asks | VERIFIED `/markets/{ticker}/orderbook`, YES/NO bid levels and quantities |
| Historical price samples | VERIFIED `/prices-history` | DOCUMENTED candlesticks; not collected as trades |
| Public trades | V1 `/trades` returned 410; replacement V2 `/v2/trades` VERIFIED, including condition filters | VERIFIED `/markets/trades` and `/historical/trades` |
| Closed/finalized metadata | VERIFIED 100 closed; no result inferred from prices | VERIFIED 100 finalized historical markets |
| Fee parameters | VERIFIED Gamma feeSchedule and CLOB `/fee-rate` | VERIFIED series fee type/multiplier; fee-change endpoint returned empty array |
| Price tick / size | VERIFIED current tick and minimum order size; quantity step unknown | VERIFIED piecewise `price_ranges` and `_fp` quantities; market-specific fractional eligibility not inferred |
| Pagination | VERIFIED 20 pages via offset | VERIFIED 20 pages via cursor |
| Invalid-input responses | VERIFIED invalid token 404; legacy trades 410 | VERIFIED depth=101 gives 400 |
| Rate-limit behavior | DOCUMENTED; no deliberate saturation | DOCUMENTED; no deliberate saturation |
| Public market WebSocket | DOCUMENTED anonymous channel; attempted capture produced no connection or snapshot: UNAVAILABLE in this run | DOCUMENTED handshake requires authentication; no credentials supplied, no usable connection: AUTH_REQUIRED by documentation, transport failure observed |
| Full historical order books | UNAVAILABLE from the verified paths; no complete archive established | UNAVAILABLE from the verified paths; historical trades/candles are not historical depth |

HTTP evidence contains 139 successful responses and one each 400, 404, 406 and 410 in the frozen REST sample. Windows transport retains response bytes and Retry-After but does not retain every HTTP header; observed error responses were empty through this transport. Error-body schema details therefore remain DOCUMENTED rather than VERIFIED. Ordinary direct-network curl failed to connect; the existing Windows HTTP transport worked without changing network configuration or bypassing access controls.

Polymarket's current docs explicitly migrate the public trade feed to V2. An obsolete endpoint returning 410 is not a reason to conclude that public trades require credentials. The V2 feed's row fingerprint is stored as `Trade.trade_id` prefixed `content:` because its returned schema lacks a native per-fill ID. Equal returned rows are deduplicated; identical distinct fills cannot be distinguished from this schema alone. Raw transaction hashes and full rows remain in the archive.

### Documented operational limits

Polymarket documents sliding-window IP limits and delayed/queued throttling: Gamma `/markets` 300 requests/10 seconds, `/events` 500/10 seconds, CLOB `/book` 1,500/10 seconds, `/prices-history` 1,000/10 seconds and Data V2 `/trades` 300/10 seconds. These are documented ceilings, not measured throughput. Kalshi's authenticated tiers use token budgets (usually 10 tokens/request); unauthenticated public requests have separate IP limits, so authenticated tier rates must not be substituted for this collector's public allowance. Its documented 429 responses have no Retry-After and require exponential backoff. This collector stops failed page jobs with the last committed cursor intact rather than issuing repeated requests; continuation is explicit.

Polymarket's public WS requires application-level `PING` every ten seconds; it supplies book snapshots, absolute price-level changes, last-trade, tick-size and optional lifecycle messages. The collector archives all received frames and normalizes book/price-change records only after the token's snapshot. Reconnect clears synchronization and requires another snapshot. Kalshi documents authenticated snapshots and sequence-numbered deltas; no authenticated stream or reconnect success was verified here. Neither the Polymarket decoder's unit tests nor a synthetic sequence-gap test are counted as live feed verification.

## Data quality and financial meaning

- **Depth availability:** all 48 selected REST requests yielded nonempty books: 0/30 and 0/18 missing/empty. This conditional success rate does not estimate availability over all listed markets. Native price-level counts were Polymarket min/median/p95/max **86/139/234/234**, Kalshi **24/32.5/35/35**. Derived complementary asks are excluded from native counts.
- **Timestamps:** Polymarket had 19,293 present and 19,293 absent event/platform timestamp slots; Kalshi 5,136 present and 6,066 absent. No future or malformed timestamps were found among present slots. Absence is recorded, not replaced with receipt time. The two optional fields have different applicability, so these absence counts are not a universal error rate.
- **Latency:** REST request elapsed time median/p95/max was **1.344/2.715/25.109 seconds**, including local transport startup. Polymarket snapshot timestamp age median/p95/max was **3.477/29.021/32.945 seconds**. Snapshot age includes possible exchange staleness and is not one-way network latency. Kalshi REST books supplied no source timestamp, so that latency is unknown.
- **Observation intervals:** repeated per-token REST receipt spacing median/p95 was **10.965/12.096 seconds** for Polymarket and **9.450/9.973 seconds** for Kalshi. These are collector observations, not exchange update intervals. The short WebSocket trials produced no usable update stream, so no live exchange update distribution is claimed.
- **Deduplication and restart:** the listing run suppressed 1,457 semantically repeated embedded metadata records, mainly shared events. Both platforms completed two observation rounds and a separately re-entered third round, recording one unobserved restart gap each. SQLite atomically commits records and the page cursor. Targeted tests exercise incomplete-page rollback, cursor resume, semantic deduplication, sequence gaps and zero-size level deletion. The live restart exercise is not evidence of continuity across a disconnection.
- **Rules:** nonempty primary text was **2,100/2,100 (100%)** and **2,351/2,451 (95.92%)**. Polymarket explicitly populated resolution-source fields in 1,144 observed rules; additional sources may be embedded in the text. Kalshi sources may live in series documents and are not falsely synthesized into market fields. Nonempty text does not establish exhaustive exceptional-resolution terms. Version hashes identify the observed rule text; historical rule amendment completeness is unknown.
- **Storage:** the frozen database occupies **37,810,176 bytes**, and raw responses **46,083,730 bytes**, excluding archived documentation and the JSONL export. Raw bootstrap growth over the measured 477.882-second request span was **96,433 bytes/s**. This combines metadata catalog and historical backfill, not a steady-state stream rate; extrapolating it to daily costs would be misleading. CLI jobs have explicit finite request/page/round budgets, process pages incrementally and do not accumulate unlimited in-memory books or verbose logs.

### Direction, units and fees

Kalshi returns YES bids and NO bids, not two bid/ask books. A NO bid `(p,q)` implies a YES ask `(1-p,q)` with unchanged quantity; normalized asks carry `derived=true`. Do not add both sides as independent liquidity. `_dollars` values are dollar fractions, not cents, and quantities are decimal contracts. Piecewise `price_ranges` are retained rather than collapsed into a false single tick. Polymarket uses each actual outcome token's bid/ask levels; no positional assumption about YES/NO order is made.

The observed Polymarket legacy CTF contracts quote USDC, Kalshi USD. They are not made interchangeable collateral. Protocol-V2 collateral is outside this sampled provider scope. Current Polymarket fee documentation specifies taker-only `C * feeRate * p * (1-p)`, rounded to five decimals, minimum 0.00001 USDC, with category-specific rates. Current schedules do not establish historical effective fees. Kalshi's empty fee-change result does not establish zero fees or a complete fee history. Kalshi's current [fee-rounding documentation](https://docs.kalshi.com/getting_started/fee_rounding.md) describes per-fill model fees rounded up to six dollar decimals, balance alignment at $0.0001 for direct members or $0.01 for non-direct members, and an order-level rounding accumulator/rebate across maker and taker fills. This is not equivalent to simply rounding a whole order's fee to cents. Polymarket's fee deduction asset on buys and precise per-fill versus per-order rounding scope remain unestablished by the collected pages. Unknown historical fees and exceptional payouts must remain explicit inputs to economic research rather than defaulting to zero.

## Candidate events and downstream use

The selection was fixed before downloading historical price values (`study_selection.json`). The Fed-count family is Polymarket event **51456**, contracts **616902–616914** (0–11 and 12+ cuts in 2026). It supplies a meaningful related-event historical sample without manufacturing NO prices by complement. Other observed families include Democratic nomination event **30829**, presidential-party event **33228**, cumulative-time wording and crypto thresholds.

Cross-platform candidates include Polymarket **565064/565065** versus Kalshi **KXPRESPARTY-2028-R/D**. Both describe 2028 presidential parties, but their actual rules must be compared before declaring payoff equivalence. Kalshi **KXFED** target-rate markets and Polymarket annual cut-count markets share a topic, not an identical predicate. CPI/GDP and BTC/ETH series provide additional thematic research inputs, not automatic arbitrage pairs. Formal logical validation belongs to the consuming research layer.

Historical samples support exploratory price relationships. Actual REST snapshots support contemporaneous displayed-capacity estimates, subject to asynchronous acquisition and fees. Strict historical execution replay needs continuous historical depth, source sequencing and gap handling, actual historical receive times, fee versions, rule versions and settlement completeness. None may be reconstructed by relabeling hourly prices, trades or current snapshots.

## Reproduction

Run in an existing research Python environment; no execution environment or service needs changes:

```sh
python -m factorlab.prediction --root results/prediction --transport powershell metadata --platform polymarket --pages 20
python -m factorlab.prediction --root results/prediction --transport powershell metadata --platform kalshi --pages 20
python -m factorlab.prediction.study results/prediction
python -m factorlab.prediction.supplement results/prediction
python -m factorlab.prediction.alignment results/prediction
python -m factorlab.prediction --root results/prediction quality
python -m factorlab.prediction --root results/prediction export results/prediction/normalized.jsonl
python -m pytest tests/prediction -q
```

The targeted suite passed **13 tests on the existing Python 3.13 research environment**, including real response normalization, complementary-book direction and quantities, rule versions, unsupported collateral, timestamp units, trade direction, transactional rollback and pagination resume. The broad listing, selected histories and REST book observations above were actually run against public production data endpoints.

Default transport is urllib; Windows `powershell` is optional. Interrupted listing jobs resume from their committed cursor; `metadata --refresh` starts a new listing pass with deduplication. `observe` and `stream` accept explicit bounds. The initial representative selection uses observed native IDs and is not a rolling discovery strategy. Full data stays local and ignored; committed fixtures preserve a small reproducible interface sample.

## Official sources

Documentation was fetched and archived separately from endpoint verification:

- [Polymarket APIs and authentication](https://docs.polymarket.com/getting-started/api.md)
- [Polymarket public market feeds](https://docs.polymarket.com/market-data/realtime-data.md)
- [Polymarket V2 trade feed](https://docs.polymarket.com/api-reference/feeds/list-trades.md)
- [Polymarket price history](https://docs.polymarket.com/api-reference/markets/get-prices-history.md)
- [Polymarket rate limits](https://docs.polymarket.com/api-reference/rate-limits.md)
- [Polymarket geographic restrictions](https://docs.polymarket.com/api-reference/geoblock.md)
- [Polymarket fees](https://docs.polymarket.com/trading/fees.md)
- [Kalshi order books](https://docs.kalshi.com/getting_started/orderbook_responses.md)
- [Kalshi fixed-point migration](https://docs.kalshi.com/getting_started/fixed_point_migration.md)
- [Kalshi historical data](https://docs.kalshi.com/getting_started/historical_data.md)
- [Kalshi rate limits](https://docs.kalshi.com/getting_started/rate_limits.md)
- [Kalshi WebSocket connection and authentication](https://docs.kalshi.com/websockets/websocket-connection.md)
- [Kalshi order-book updates](https://docs.kalshi.com/websockets/orderbook-updates.md)

Only documented public reads were made. Public endpoint availability is not permission to redistribute all platform content or to trade from restricted jurisdictions; no trading, authenticated account access or bypass mechanisms are part of this collector.
