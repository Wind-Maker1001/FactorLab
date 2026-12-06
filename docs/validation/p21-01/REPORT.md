# PIT financial data and incremental supply

Baseline: `1132935b3937e6d466b8ec6a222416d0fdbd2136`. Evidence date: 2026-12-06.

Data ingestion, historical knowledge qualification, and research conclusions are separate outcomes. This delivery extends DataHub, the existing public receipt client, the research updater and DataVersionStore; it introduces neither a second warehouse nor a scheduler.

## Bounded real-data results

The selected collection is Gate BTC_USDT and Bitget BTCUSDT USDT-linear perpetuals for **[2026-09-07, 2026-12-06) UTC**, plus one SEC issuer and an original/amendment pair. Market collection limits were 400 HTTP requests, 150 MiB new response data and 750 MiB persistent storage. The final receipt/reference accounting is in `resources.json`: 125 receipt descriptors, a conservative 122,040,040-byte response-reference upper bound and 109,466,528 persistent bytes across probes, market stores and SEC. Descriptor counts include cache/re-import descriptors and are not presented as exact network-attempt counts. Stored process measurements retain CPU, wall time and peak RSS; the largest recorded process peak is 304,017,408 bytes. Re-imported source network fields describe their acquisition, not fresh import traffic.

| Actual pinned DataHub observation | Gate | Bitget |
|---|---:|---:|
| Hourly bars | 2,160 | 2,160 |
| Missing hours against selected UTC grid | 0 | 0 |
| Actual funding events | 270 | 268 |

There are 225 common funding timestamps. Mean Gate minus Bitget funding rate is approximately −0.00000874222 per matched settlement. This is an observed-rate comparison, not a tradable carry return: costs, basis, positions, funding schedules and venue risk are not inferred.

Gate's real tail update published an append. Bitget's real revision recovered hours missed at page boundaries; a subsequent one-hour gap acquisition completed the selected grid. Two urllib TLS failures retained successful raw responses and did not publish failed acquisitions; the resumed acquisition reused receipts and used the existing Windows HTTP transport. Version IDs and final results are pinned in `acceptance.json` and `acceptance.py`; earlier immutable versions remain readable.

OKX's contract request returned HTTP 403, so no OKX market-history completeness is claimed. Gate rejected the bounded 2022 candle query with its recent-10,000-point restriction and the old funding query with an explicit 180-day restriction. Bitget returned an old 2022 candle page; that proves a returned page, not complete historical coverage.

### Open interest

`oi-capability.json` records Gate contract-stat responses at 2026-09-07: three hourly observations including native open-interest size and USD notional. The same endpoint returned HTTP 400 for the bounded 2023-01-01 request. This establishes some actual historical capability, not an earliest supported date. The Bitget probe returned a current OI snapshot; the OKX probe was blocked before capability discovery. No snapshot is promoted into historical OI, and these REST observations do not rule out provider archives. TODO: bind and qualify deeper OI archive/history supply before a cross-venue OI research consumer requests it; no OI time series is published by this task's probe.

## SEC acceptance and amendment evidence

CIK **0000040545** supplies 40,899 companyfacts observations. The original accession `0000040545-09-000071` and amendment `0000040545-09-000074` each have 207 numeric facts matching their original, non-dimensional XBRL contexts, units, periods and values. The remaining snapshot facts stay retrospective; matching a selected pair does not certify the whole issuer history.

The full original SGML submission contains hard-folded XML that is not independently parseable. The collector acquires the separate XML filename explicitly listed under that same accession and binds both artifacts; it never repairs or rewrites original bytes. The 2009 amendment uses DEI `DocumentType=10-Q` with `AmendmentFlag=true`; qualification reconciles that with submission-header `10-Q/A`, rather than rejecting it or stripping amendment identity. Both historical xbrl.us and newer SEC DEI namespaces are recognized.

| Strict knowledge cutoff (UTC) | Qualified rows | Accession visibility |
|---|---:|---|
| 2009-11-02 21:05:47 | 0 | Exact original acceptance excluded |
| 2009-11-02 21:05:48 | 207 | Original only |
| 2009-11-06 16:58:11 | 207 | Exact amendment acceptance excluded |
| 2009-11-06 16:58:12 | 414 | Original and amendment retained |

Numeric JSON is decoded without binary-float conversion and values remain exact text with an explicit Decimal restoration type. Fiscal end, filed date, current snapshot and local acquisition never stand in for historical publication. CIK/accession/concept/unit/period/form/fiscal-context identity survives monthly partitioning and revisions. Local `SEC_USER_AGENT` is required; contact information is not stored in source or evidence. Workers sharing the SEC budget directory reserve at most five request starts per second. Temporary HTTP 403/429 and server failures use the existing bounded backoff/Retry-After mechanism.

## Existing financial evidence and P20-04

The retained P20-04 January 2025 BigQuant sample has 18 sessions and 9,000 CSI500 member-weight rows, plus 286,413 industry observations. Weight sums near 1.00005 do not establish units or authorize normalization. Historical vendor availability, industry revisions, stable security identity, corporate-action-complete returns and execution evidence remain separate unresolved requirements; P20-04 remains DATA_LIMITED.

`local-assets.md`, `local-investigation.json` and `local-native-samples.json` bind the catalog-guided investigation. CSMAR financial statements and index weights were each sampled for five physical rows from explicitly selected members. The weight dictionary says percent; the financial `DeclareDate` label denotes correction disclosure, not an ordinary announcement timestamp. Neither fact is generalized to BigQuant or other tables. Existing CNRDS FRDT and DQ-C01 quality reports are reused without a full-archive scan. Native report variants, correction fields, taxonomy and physical rows remain separate. Institutional-use markings do not establish redistribution rights; vendor rows and originals stay local.

## Reproduction

From the repository, with the local asset alias resolved by the operator:

```sh
python -I docs/validation/p21-01/acceptance.py --root LOCAL_P21_ROOT --output acceptance.json
python -I tools/research/update_research_data.py update --root LOCAL_GATE_ROOT --collect --venue gate --instrument BTC_USDT --start 2026-09-07T00:00:00Z --end 2026-12-06T00:00:00Z --max-requests 20 --max-pages 20
python -I tools/research/update_research_data.py update --root LOCAL_BITGET_ROOT --collect --venue bitget --instrument BTCUSDT --start 2026-09-07T00:00:00Z --end 2026-12-06T00:00:00Z --http-transport powershell --max-requests 40 --max-pages 30
python -I tools/research/update_research_data.py update --root LOCAL_SEC_ROOT --sec-manifest LOCAL_SEC_INPUT_JSON
```

`--replay-only` disallows fresh HTTP; `--revise` explicitly refreshes a selected market window. A fresh SEC acquisition uses `--sec-cik 40545`, with `SEC_USER_AGENT` supplied through the environment. The manifest import above needs no network or contact configuration.

The final targeted integration run passed **107 tests** across financial identity/versioning, native sources, SEC access-limit/replay, exchange pagination, DataHub, OI, Binance and structured-risk consumers. Real `--sec-cik 40545 --replay-only` succeeded without HTTP, retaining all observation partitions; its receipt-only child version has `changed_from=null`. A subsequent 38-test DataHub/version/native regression also passed after binding native symbol rules and source quote units. Tests cover aligned Bitget cursors, shifted relative funding pages, staged continuation recovery, inverse-volume semantics, exact precision, amendment cutoffs, duplicate identities and per-instrument provenance in mixed-provider versions. Independent review identified the Bitget cursor/cache and mixed-provider lineage problems, and the real amendment form mismatch; these were corrected with regressions. Source capability observations do not certify historical availability or establish an investment result.
