# Registered asset discovery and bounded supply

The catalog is a rebuildable SQLite cache of explicitly registered inventories and
version manifests, not a data reader or a qualification authority. No database
server is required. DataHub retains explicit source routing; GovernanceStore and
DataVersionStore retain their existing evidence and publication contracts.

## Register and query

```sh
factorlab-research catalog register --catalog INDEX.sqlite --root-id local-files --root-kind inventory_v2 --source INVENTORY_DIRECTORY --json
factorlab-research catalog register --catalog INDEX.sqlite --root-id market --root-kind version_store --source STORE --json
factorlab-research catalog refresh --catalog INDEX.sqlite --json
factorlab-research data --catalog INDEX.sqlite --data-type bars_1h --limit 20 --json
factorlab-research match --catalog INDEX.sqlite --requirements demand.json --json
factorlab-research catalog access --catalog INDEX.sqlite --asset-id ASSET_ID --json
factorlab-research catalog rebuild --catalog INDEX.sqlite --json
```

Registration kinds are `inventory` (the existing source/asset/table CSV),
`inventory_v2`, `catalog` (the existing sources manifest and dataset registry),
`csmar` (native catalog), `version_store`, and `governance`. `--data-version`
pins a registered research version; without it, refresh follows that store's
LATEST pointer. Ordinary queries do not refresh roots, inspect payloads, or
initiate network requests. Missing indexes are input errors, not evidence of no assets.

Relative payload locators require `--asset-root` unless the origin contract provides
an authoritative root (research and governance versions). `--asset-root` relocates
those locators without changing asset identity.
Re-register the same root ID and refresh to change a declared location. Changed
registrations invalidate previous indexed records until the replacement imports
successfully; unchanged registrations retain cached records when their origin is offline. Absolute-only
raw catalogs require an explicit relative locator before relocation; basename
similarity is not proof of identity. Offline roots preserve records and expose
unavailability. A changed manifest is imported transactionally; a corrupt online
manifest fails rather than being treated as an empty source.

Access checks open only the selected files or ZIP members and record the check time.
A readable byte proves access, not valid schema, continuous coverage or financial
eligibility. Rebuild and changed-manifest imports discard derived access checks;
repeat an explicit check when current access matters. File size/mtime is a refresh
hint, not content identity. Reader-bound manifests and consumed objects retain
normal integrity verification.

## Structured requirements

```json
{
  "data_type": "bars_1h",
  "symbols": ["BTCUSDT"],
  "fields": ["open_time", "close"],
  "frequency": "1h",
  "start": "2026-01-31T22:00:00Z",
  "end": "2026-02-01T02:00:00Z",
  "end_exclusive": true,
  "accessibility": "READABLE"
}
```

Optional constraints include `source`, `actual_source`, `market`, `asset_class`,
`security_ids`, `version`, `units` (field-to-unit mapping), `price_adjustment`,
`purpose`, `license`, and `historical_pit`. Unknown metadata stays unconfirmed;
source names and local possession do not establish access rights. Existing
`license_scope_assessment.csv` and `license_evidence.json` records join only by
an exact nonempty source identifier and remain separate declared evidence under
`rights`; they do not override a license or grant new permission. Unit or price
basis differences are reported, never automatically converted. Uses not listed
in declared allowed purposes remain restricted or unknown.

Catalog matching considers all registered candidates selected by the query filters;
`limit` and `offset` bound displayed candidate groups, not source partitions used
for coverage. Compatible partitions must share source, version, dataset and semantic
contracts. Different providers and vintages are not fused or ranked. Results retain
all diagnostics and explicit version/location bindings; `usable=null` and
`automatic_selection=false` do not grant execution or financial admission.

For regularly sampled observations, explicit gaps and per-security coverage are
required. Observed first/last dates alone do not prove completeness. Funding is an
irregular event stream, not a fixed settlement grid. Historical knowledge, raw price,
HFQ and research-use qualifications remain separate. Newly published research
partitions include their actual field schema; old versions with no schema declaration
remain unknown rather than being rewritten or rescanned.

Legacy `--inventory` and `--version-store` queries retain selected-page matching.
Legacy date-only boundaries mean UTC midnight and inclusive endpoints; declare
`end_exclusive=true` for a half-open catalog request. Timestamp boundaries require
explicit offsets. The optional MCP `data` tool accepts `catalog` and uses this same
read-only service; index mutation and data acquisition are explicit CLI/API operations.

## Minimal supply

```sh
factorlab-research supply-plan --version-store STORE --data-source BINANCE --requirements demand.json --json > plan.json
factorlab-research supply-execute --supply-plan plan.json --output NEW_EVIDENCE_DIRECTORY --catalog INDEX.sqlite --json
```

Supply requires explicit symbols and completed UTC hour-aligned `[start,end)`
boundaries. Its executable demand accepts `data_type` or `datasets` (`bars_1h`,
`funding`), fields, frequency and the existing raw-USDT price basis. Unsupported
semantic or entitlement constraints block the plan instead of being ignored.
A plan pins the selected parent, current version and exact request. A changed plan
or active version must be replanned. No-op execution creates no output, downloads
nothing and publishes no version.

Binance supply reuses the installed public collector, archived successful requests,
normalizers and immutable version publisher. Endpoint-fixed returned fields are
listed in each action; there is no implicit provider fallback. Successful request
coverage and observed gaps are reported separately. A previously successful empty
or partial window is not repeatedly downloaded. Missing metadata or historical
qualification cannot be repaired by fetching the same observations again.

Other sources retain their existing licensed importer/cache paths and report why
a bounded execution binding is unavailable. The catalog never expands paid access,
selects credentials, or schedules a collector. New observations refresh only affected
registered version-store roots. Raw receipts and private locators belong in local
evidence, not public result bundles.
