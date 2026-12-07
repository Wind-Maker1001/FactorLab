# Historical input qualification

The prepared fixed retrospective sample contains MSFT, COST and PEP over 2011
sessions, 2018-01-02 through 2025-12-31. It includes 98 cash-dividend events.
The actual trading window starts after a 61-session observation warmup. Formal
XNYS sessions come from exchange-calendars 4.13.4; the calendar extends beyond the
last price date for settlement scheduling. Commission is an explicit research
assumption of 2 bps each side, not a claim about historical broker tariffs.

Original Yahoo chart responses supply `indicators.quote` OHLCV. The preparation
tool does not consume the adjusted Qlib panel or scale prices by `adjclose/close`.
The original source receipt's method describes that upstream adjusted panel, not
this tool's quote basis; the original receipt is preserved rather than rewritten.
Independent raw-response inspection confirms the distinction: on 2018-01-02,
MSFT quote close is 85.94999695 versus adjclose 78.40058899, COST is 188.32000732
versus 163.15565491, and PEP is 118.05999756 versus 89.69093323. Using adjclose here
would embed distributions while the account also receives explicit cash dividends.
CompaniesMarketCap's split histories state the most recent splits as 2003-02-18
(MSFT), 2000-01-14 (COST) and 1996-05-29 (PEP), before the research interval. No
in-window split reconstruction or split-driven share adjustment is applied.
Nasdaq dividend responses provide actual ex-dates, amounts and payment dates,
including COST special distributions. No payment date is inferred from ex-date.

SPY's quote close supplies an explicitly price-only benchmark: dividends are not
reinvested into the benchmark. This is not a total-return benchmark. The strategy
account separately recognizes its own dividend entitlements and payments through
the existing corporate-action engine.

Every input retains actual acquisition clocks. Formal closes and action-date
opens are separately declared reconstructed replay clocks. Current Yahoo metadata
provides explicitly ex-post instrument identity evidence. This convenience sample
of surviving equities has no PIT universe or independent prospective qualification.
Original response and provenance hashes enter the immutable Runner inputs.

Sources:
- [MSFT dividends](https://api.nasdaq.com/api/quote/MSFT/dividends?assetclass=stocks)
- [COST dividends](https://api.nasdaq.com/api/quote/COST/dividends?assetclass=stocks)
- [PEP dividends](https://api.nasdaq.com/api/quote/PEP/dividends?assetclass=stocks)
- [MSFT split history](https://companiesmarketcap.com/microsoft/stock-splits/)
- [COST split history](https://companiesmarketcap.com/costco/stock-splits/)
- [PEP split history](https://companiesmarketcap.com/pepsico/stock-splits/)

The first installed-wheel admission attempt retained every candidate as
`NOT_COMPUTABLE`: Runner's manifest parser did not yet allow the explicit
`historical_provenance` input. This exposed a missing parser integration despite
passing direct-replay tests. The parser whitelist is now extended, with a targeted
manifest regression test. The failed-attempt ledgers remain separate from later
campaigns; no completed return series is attributed to them.

The subsequent wheel campaign passed manifest admission but stopped before task
execution: Tracker rejected the distinct `HISTORICAL_REUSE` qualification. Tracker
now accepts and preserves that label without granting `VERIFIED` admission. The
study helper also retains dispatch-level pre-task errors in candidate reasons.
The failed campaign remains a failed campaign, not financial-performance evidence.

A later campaign reached the decision worker but failed its filesystem guard:
the isolated environment referenced dependencies in another environment through a
`.pth` file. Dependencies are now localized under the isolated environment root;
the worker guard and production isolation remain unchanged. This failed campaign
is retained separately.

TODO: Bind the successful installed-wheel campaign and its machine-readable
financial/resource receipts after the Tracker regression and new wheel build.
