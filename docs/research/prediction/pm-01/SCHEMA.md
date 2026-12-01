# Prediction public-data contract v1

Use `factorlab.prediction.schema` independently of execution runtimes. `python -m factorlab.prediction --help` lists finite public-data jobs. All JSONL records have `kind` plus dataclass fields; Decimal values serialize as decimal strings. Identity is `(source.platform, contract_id, outcome, token_id)`, not a display question. Kalshi token IDs are absent; the outcome remains required for asset identity.

`Source` carries endpoint, original-response SHA-256, actual local `received_at`, optional `platform_at` and `event_at`, collection and schema versions. Missing timestamps remain null. Historical retrieval time is not the historical arrival time. Raw content lives at `raw/{raw_sha256}.bin`; HTTP receipts live in `requests.jsonl`. The source fingerprint refers to the full response, even for fixtures extracted as individual objects.

## Meaning of records

- Event: native event and series identity, title, categories, status, creation and close instants.
- Contract: native market/condition identity, outcomes and token mapping, status, currency, native price unit, tick and quantity information. `price_ranges` preserves a piecewise tick grid; `tick_size=null` does not imply no tick restriction. `minimum_order_size` is not quantity precision. `resolution_metadata` preserves platform-specific settlement attributes.
- ResolutionRule: unmodified primary and secondary text, stated resolution source, content-addressed version. The version denotes the observed text, not a claim that all historical amendments were retrieved.
- OrderBookSnapshot: all returned price levels with outcome, token, bid/ask, payout-fraction price, quantity and `derived`. `observation` distinguishes periodic REST observations from WebSocket snapshots. Quantities are contracts/shares, not currency notional.
- OrderBookDelta: price-level `set` (absolute remaining quantity; zero deletes) or `add` (signed quantity change), with optional sequence. Start a new synchronization epoch after a transport gap. A stream without exchange sequence numbers cannot prove that no messages were lost.
- Trade: actual reported trade, trade identity, outcome, price, quantity, aggressor direction when supplied, event timestamp. Polymarket V2 lacks a native fill ID in the observed response; `content:` IDs identify a returned-row fingerprint and cannot distinguish identical distinct fills. Kalshi normalized trades are quoted in the YES coordinate; `aggressor_side` uses native single-book bid/ask vocabulary.
- PriceObservation: price-history sample, not a trade or executable quote. CLOB history's documented unspecified price construction is retained as `clob_price_history_unspecified`.
- FeeSchedule: observed parameters, optional formula and effective date. A current schedule with unknown effective date is not a historical fee schedule.
- Settlement: reported state/result/time, and YES payout when explicitly identifiable. A closed market is not automatically settled; probabilities of zero or one do not establish the result. Null payouts do not mean refunds or zero proceeds.

## Platform semantics

Polymarket CLOB returns native token bids and asks; outcome mapping comes from the Gamma outcome/token arrays, never index assumptions. Nonbinary labels remain unmodified. Quotes use USDC for the sampled legacy CTF markets. Protocol V2 collateral must be verified before ingesting V2 markets; the current provider is scoped to Gamma `clobTokenIds` legacy markets.

Kalshi `orderbook_fp.yes_dollars` and `no_dollars` contain bids only. NO bid `(p,q)` implies YES ask `(1-p,q)` and vice versa. These asks carry `derived=true`; do not count them as independent orders or double liquidity. `_dollars` are fixed-point dollars, not integer cents. `_fp` quantities retain fractional precision. `price_ranges` is the authoritative per-market price grid. Quantity precision/support must not be inferred solely from how many decimals one response displays.

## Storage and recovery

`Store.page` atomically writes normalized records and the next cursor. Metadata is versioned by semantic content; trade IDs are deduplicated per platform/contract; historical price samples by semantic content and event time. REST snapshots retain their actual observation time. Restarted observations record the unobserved interval rather than filling it. Metadata cursors resume a finite crawl; after a completed census, a fresh refresh should use a new collection root so a dynamic listing is not mistaken for an immutable universe.

Full data belongs in ignored `results/prediction/`. Export with:

```sh
python -m factorlab.prediction --root results/prediction export results/prediction/normalized.jsonl
```

Fixtures in `tests/prediction/fixtures` are small real response selections with source manifests. They are interface examples, not a substitute for an empirical sample. PM-02 consumes original rules and outcome identities; PM-03 must separate historical prices from depth observations; PM-04 may consume archived WebSocket frames and normalized snapshots/deltas without importing execution adapters.
