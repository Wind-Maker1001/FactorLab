# Immutable engineering vintages

`GovernanceStore` archives existing DataHub table reads with explicit source,
version, kind, symbol and capture window. The optional `GovernedTableAdapter`
exposes a selected vintage through the unchanged `DataHub.read` API. No default
source selection, fusion, consumer signature or financial admission changes.

```python
from pathlib import Path
from factorlab.data.evidence import snapshot_file
from factorlab.data.governance import GovernanceStore
from factorlab.data.governed_adapter import GovernedTableAdapter
from factorlab.data.hub import DataHub

store = GovernanceStore(Path("governance_archive"))
# hub is an existing DataHub bound to a LocalParquet ProviderAdapter.
# manifest and stocks_file are the ORIGINAL verified bundle files.
artifacts = tuple(snapshot_file(p, "licensed-local-source", acquired_at)
                  for p in (manifest, stocks_file))
store.capture(hub, "local", "daily_bars", version="revision-1",
              symbol="600000.SH", start="2024-01-02", end="2024-01-08",
              artifacts=artifacts, acquired_at=acquired_at)
archived = DataHub({"selected": GovernedTableAdapter(
    store, source="local", kind="daily_bars", version="revision-1")})
result = archived.read("selected", "daily_bars", symbol="600000.SH",
                       start="2024-01-02", end="2024-01-08")
```

`capture(..., predecessor="revision-1", version="revision-2")` records a new
revision. The predecessor must exist in the same source/kind/symbol namespace.
Version names are labels, not chronological or priority rules. Reusing a version
is rejected even for identical content. Original artifacts and normalized table
bytes are content-addressed; reads verify both. The capture window is explicit:
queries outside it refuse rather than pretending that missing rows prove absence.

CSMAR capture requires the exact original source archives pinned by the selected
replay references. LocalParquet capture requires its verified manifest and the
selected stock or benchmark Parquet file. Unrelated artifacts, manifest-only
captures and unsupported source bindings refuse. Vendor parsing remains in the
existing readers. Store the archive outside mutable supplier input directories.
Hashes bind local evidence; they do not authenticate a vendor or certify facts.

## Historical knowledge

The four times are distinct:

| Time | Table vintages | Corporate-action vintages |
|---|---|---|
| `effective_at` | existing row `date` | `effective_date` |
| `announced_at` | UNKNOWN | existing event `announced_at` |
| `provider_available_at` | UNKNOWN | existing event `available_at` |
| `acquired_at` | explicit capture acquisition metadata, plus original artifact acquisition | original snapshot acquisition |

An acquired file is not proof that its contents were available on the effective
date. CSMAR Dalyr and static LocalParquet bundles have no historical availability
contract, so governed table queries with `knowledge_as_of` raise
`UnsupportedQueryError`. Earlier acquisition or a predecessor label does not
change this. Retrospective reads always require an explicit version.

For actual event-level knowledge evidence, use
`GovernedCorporateActionAdapter.capture(snapshot, root)`, then reopen with
`GovernedCorporateActionAdapter(root, generation=adapter.generation)`. This reuses
`publish_snapshot`, `load_snapshot`, `validate_snapshot` and `select_events`.
The content-addressed generation preserves original artifacts and all revisions;
DataHub returns only events known at the requested cutoff. A revision must satisfy
both announcement and provider-availability times. Date-only times retain the
existing Shanghai end-of-day convention. All known revisions remain explicit,
including rescheduled events; this is not an automatically resolved final-state
table. Coverage and candidate statuses retain their original meaning.

Historical ST, suspension and membership observations must not be treated as
historical knowledge just because they have effective dates. CSMAR status tables
can be archived retrospectively; sources lacking a bound historical availability
contract do not gain one through governance. Existing membership/status adapters
remain unchanged and continue rejecting unsupported knowledge queries.

## Conflict diagnostics and explicit selection

```python
conflicts = store.diagnose("local", "revision-1", "other", "revision-a",
                           "daily_bars", symbol="600000.SH",
                           start="2024-01-02", end="2024-01-08")
```

Comparisons use exact values, not a guessed tolerance, currency conversion or
vendor priority. Each conflict contains the date/security key, field, `VALUE`,
`STATUS` or `MISSING` type, and both source/version/value/evidence references.
Status fields include `trade_status`, `is_st` and `is_member`. Missing on both
sides is not evidence of agreement about an unobserved event. Diagnostic results
are not merged data: select the desired source/version explicitly in an adapter.
Only compare fields with independently established matching units and semantics.

All paths remain **NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED /
FORMAL_ADMISSION_BLOCKED**. Historical event filtering is engineering behavior,
not PIT certification. In particular, storing a proposed dividend, bonus issue
or capitalization event does not promote it to an approved or implemented fact.

## Price consumption and evidence-qualified use

`PRICE_CONSUMPTION_V1` separates `OBSERVED_RAW`, `ADJUSTED_CANDIDATE`, `SUPPLIER_FILLED`, `MODEL_VALUATION_ASSUMPTION`, `UNKNOWN`, `CONFLICT`; quantity/amount use `NOT_PRICE` and independent units. `require_fields` binds source/version, exact field/security/date coverage, units, evidence and permitted purpose. Research qualification is not formal financial admission or PIT/HFQ certification. Acquisition time never fills historical `available_at`.

BigQuant002408.SZ has exactly four retrospective `EXECUTION / CNY/share / OBSERVED_RAW` OHLC sessions:2023-04-24,04-25,05-05,05-08 (16 objects). Exchange decimals, issuer identity and source bytes bind this qualification. Volume,amount,limits,other dates/securities and BOOK_VALUATION remain outside it. `available_at=null`: historical cutoffs reject even those four. A current dictionary does not prove historical batch applicability. G04 remains blocked; no whole-fold extension.243 sessions×128 identities=31,104 is maximum key space, not required trade count;30,486 source rows,30,394 complete candidates,92 missing suspension prices and6,272 frozen targets have distinct denominators. TODO: obtain exact batch semantics, revision/availability evidence and replacement-source intersection before extending consumption.

`LAST_OBSERVED_RAW_CLOSE_CARRY_ON_CONFIRMED_SUSPENSION` v1 marks only explicitly covered dates with existing positive holdings, never trades. For002408.SZ on2023-04-26/27/28 and05-04 the prior observed close is7.12; raw_close stays null, valuation is a separate MODEL_VALUATION_ASSUMPTION/nontradable object. Tender7.14 and later6.76 are not suspension raw prices. Four dates/two accounts yield8 assumption account-days;212 extension sessions per account are not212 suspension days. The saved243-session account paths retained numeric NAV because old marks already used7.12; this is semantic qualification, not three-fold model recovery.

000540.SZ's native status2 must not be dropped or globally unknown→false. Official *ST timing does not alone establish opening trade permission or a particular fill; positive limit-down volume does not guarantee queue execution. Other missing-price intervals require their own evidence, not an extrapolation of002408.

## Dividends, receivables and settlement

Later P9-C03 obtained nine implementation announcements and reconstructed14 frozen account-event registration-close quantities. Scoped gross entitlements are FactorScore12,754.22CNY and Ridge14,052.50CNY, independent accounts rather than one combined portfolio. Scheduled-date gross transfer is a labelled cash-only, non-reinvestment scenario, not actual settlement. Actual-payment subledger0 means no verified posting, not no dividends; tax/net cash remain null. Nine events do not close all-category completeness for513 positive-holding intervals/89 securities.300482's0.50CNY/share entitlement differs from0.4963373 reference-price adjustment after repurchase exclusion.

Ex-date accrual and payment receivable transfer cannot recognize income twice. Cash is not added again to adjusted-price returns. Date labels do not establish exact public-before-open timing, and new cash does not rerun frozen trades. TODO: obtain actual settlement/tax and complete holding-interval event/revision evidence before investor total-return claims. TOTAL_RETURN_UNAVAILABLE/null is neither zero nor an engineering execution failure.

## Historical sources

See [history archive](../validation/history/README.md), literal original paths at `433cd82`:

- `docs/validation/p10-g01/REPORT.md`
- `docs/validation/p10-g02/REPORT.md`
- `docs/validation/p10-g03/REPORT.md`
- `docs/validation/p10-g04/REPORT.md`
- `docs/validation/p10-e01/REPORT.md`
- `docs/validation/p9-d01/REPORT.md`
- `docs/validation/p9-d02/REPORT.md`
- `docs/validation/p9-c02/REPORT.md`
- `docs/validation/p9-c03/REPORT.md`
