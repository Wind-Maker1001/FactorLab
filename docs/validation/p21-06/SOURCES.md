# Market-economics source evidence

## Pinned observed inputs

| Venue-qualified symbol | Immutable version | Hourly bars | Funding events |
|---|---|---:|---:|
| `GATE__BTC_USDT` | `df85bdfacc731debd7801fb89a2de1aa993bc35baffaffc71848fffc424590e8` | 2160 | 270 |
| `BITGET__BTCUSDT` | `8cb44525122304fc062cea330a971ef9be1262d8921e02aa8b78423b0c04084d` | 2160 | 268 |

Both bar series run from 2026-09-07 00:00 UTC through 2026-12-05 23:00 UTC. The funding series share 225 exact timestamps; their remaining events are retained independently. Funding rates are fractions per actual observed settlement, not annualized or normalized to an assumed eight-hour schedule. Settlement mark prices are absent in both pinned datasets. Bar closes are trade prices, not substitute historical settlement marks.

The immutable manifests record acquisition-only knowledge, unknown historical publication times, and receipt presence without row-level receipt binding. Incremental qualification counters describe the last acquisition batch, not total version coverage; the counts above come from all selected partitions. Current contract discovery does not establish historical listing coverage or historical rule validity.

## Current contract-rule evidence

The archived successful contract-discovery responses provide the following current snapshots. Values below are normalized evidence summaries, not redistributed response bodies.

| Field | Gate BTC_USDT | Bitget BTCUSDT |
|---|---|---|
| Latest retained observation (UTC) | 2026-12-06 11:24:37.247479 | 2026-12-06 11:31:51.869883 |
| Linear multiplier | 0.0001 BTC per contract (`quanto_multiplier`) | 1 BTC per native base quantity unit |
| Order quantity unit | Contracts | BTC base quantity |
| Quantity increment | 1 contract (`enable_decimal=false`) | 0.0001 BTC (`sizeMultiplier`) |
| Minimum quantity | 1 contract (`order_size_min`) | 0.0001 BTC (`minTradeNum`) |
| Price increment | 0.1 USDT (`order_price_round`) | 0.1 USDT (`priceEndStep × 10^-pricePlace`) |
| Minimum notional | Not evidenced by selected fields | 5 USDT (`minTradeUSDT`) |
| Historical validity | Unverified; no validity interval | Unverified; no validity interval |

Gate's `mark_price_round` is not the order price tick. Bitget's `sizeMultiplier` is an order lot increment, not a contract multiplier: multiplying its already-base-denominated candle volume by that field would corrupt units.

Latest normalized evidence is identified by these archived response SHA-256 values:

- Gate: `75d9ad39fb474c941f9042656f79389c89354d4944e98dc11888376268e008d6`; receipt `7f499bbecd390b40e39c0ae1dd29a0db7ddcd18cddb110c0983f816237b7b2fd`.
- Bitget: `2bff012c6c0369284cd430ccecaa127fb0197fa5ce30fabd65904e2e0dbeec08`; receipt `39ccde17b583e8c1c441f031809f26473af454017dfbdbe174231ba8369426a1`.

Sources: Gate [`GET /futures/{settle}/contracts/{contract}`](https://www.gate.com/docs/developers/apiv4/en/#get-a-single-contract), accessed through `https://api.gateio.ws/api/v4/futures/usdt/contracts/BTC_USDT`; Bitget [Get Contract Config](https://www.bitget.com/api-doc/contract/market/Get-All-Symbols-Contracts), accessed through `https://api.bitget.com/api/v2/mix/market/contracts` with explicit symbol and product type. These links identify source semantics; the retained acquisition receipts establish the observations above.

## Source-semantics audit

The source audit baseline is TalyxTerminal commit `da1c4dac5793f6de7370727bc425b3a2823d6586`, specifically `modules/market/backend/sources/gate_files.py`, `okx_files.py`, and `crypto.py`. Relevant findings:

- Gate futures archive quantities count contracts and require the contract multiplier to become base quantity. Gate spot turnover divided by close is an estimate, not an observed base-volume field; that spot interpretation is not used here.
- OKX swap archives distinguish contract-count `vol` from base-denominated `vol_ccy` and quote turnover. Contract-count quantities cannot be treated as base quantity; inverse conversion additionally depends on price. OKX is a semantics reference, not a third venue in these pinned inputs.
- Bitget REST/CCXT candles are base-denominated. Its funding history uses newest-first `pageNo`; the audited adapter's hard page limit is not evidence of exhaustive history. These pinned inputs are consumed as observed events rather than inferred schedules.
- Missing historical marks, missing historical trading-rule intervals, and acquisition-only knowledge remain separate evidence boundaries. Neither current fee fields nor current rule observations establish historical account-specific execution costs.

## Portable replay and use

`load_venue(root, version, symbol)` consumes an explicit immutable version and venue-qualified symbol through the existing research adapter. Partition digests are verified by the store reader. When archived contract receipts are available, their digests are verified and normalized current-rule evidence is attached. A portable store containing the manifest and selected partitions remains readable without acquisition archives; its current-rule evidence is `UNKNOWN`, not silently reconstructed from current online values. Current rules always have `historical_verified=false` and no effective validity interval.

Public API availability does not grant unrestricted redistribution, display, or commercial-use rights. This document includes source references, derived counts, and normalized rule summaries only; it does not include raw vendor responses, acquisition archives, or private storage paths.
