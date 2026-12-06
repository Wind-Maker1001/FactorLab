# Existing-data qualification and research question

Research question: what are the parallel and nonparallel interest-rate exposures
of a fixed-exposure government-bond portfolio at a documented curve timestamp?

**Qualification: DATA_LIMITED.** The checked evidence does not bind usable market
curve observations and bond cashflow contracts. No curve strategy return,
market-calibrated portfolio P&L or credit-risk conclusion is reported.

## Checked evidence

| Candidate | Existing evidence | Disposition |
| --- | --- | --- |
| BigQuant | `docs/data/DATA_ASSET_INVENTORY.md` and `docs/validation/tri-source/assets/inventory.csv` include ten ZIP categories, including cbond, future, index and common. The inventory labels filename meaning NAME_HINT_NOT_CERTIFIED_MEANING. | cbond does not establish a sovereign curve; futures/index labels do not establish spot discount factors. No bound curve time, quote convention or underlying bond contract. |
| CSMAR | Asset inventory describes equity daily prices, corporate actions, index constituents/weights and financial statements. Historical catalog pointer: `E:/FactorLabData/candidates/csmar-601857-2018-20261105/inventory/catalog.json`. | No government curve table or consumed bond observations identified in checked evidence. Equity tables cannot substitute for a bond curve. |
| RESSET | Checked `E:/FactorLabData/inventory_v2/files.csv`, `archive_preview.csv` and summary; no RESSET/bond/curve/国债/收益率 match. | NOT_LOCATED_IN_CHECKED_SCOPE, not proof of global absence or denied authorization. This inventory predates later BigQuant/CSMAR additions. |
| Public government curves | No local qualified time/tenor/quote-type panel located in the checked inventories. | No extra download or expanded acquisition performed. |
| P22-03 | `docs/validation/p22-03/DATA.md`: perpetual prices/funding and SEC filing events. | Funding rates are not a sovereign or risk-free discount curve. |
| P22-06 | `docs/validation/p22-06/REPORT.md`: installed Gate/Bitget economics study, DATA_LIMITED. | Operational completion does not establish fixed-income data eligibility. |

This is a bounded inventory audit, not a claim to have searched every storage
location. Inventory field scans do not certify financial semantics or data-use
entitlements. Raw historical paths may have migrated.

## Missing inputs that change admission

A market valuation needs instrument and source/version identity; issuer/currency;
bond issue/maturity/coupon/payment-calendar/day-count contracts; quote timestamp
and availability vintage; tenor coverage; DF/zero/par/forward quote type; units,
compounding and calendar conventions; bootstrap/interpolation method; missing and
duplicate-key diagnostics; and applicable use entitlement. No inspected source
binds all of these. The registered data-audit task records candidates and these
missing requirements rather than fitting an incomplete curve.

The numerical controlled task is separate, explicitly CONTROLLED, with a declared
all-dates calendar and invented flat curve. Its parallel, steepening, flattening
and node shocks test research machinery and cannot answer the market question.
Market valuation through the registered study remains explicitly rejected until
a source adapter supplies the required provenance receipts; this deferred boundary
is marked TODO in the consumer.
