# Research catalog interface (version 1)

The catalog is a rebuildable SQLite discovery index over explicitly registered
sources. Source receipts remain authoritative (`authority: SOURCE_RECEIPTS`).
Discovery and historical reuse are not new independent out-of-sample evidence,
financial verification, or formal admission. No command below executes research.

The `research-catalog` namespace manages experiment-result indexes. The separate
`catalog` namespace manages data assets; its register/refresh/rebuild/access/roots
commands retain their data semantics. `--catalog` selects the database appropriate
to the action: data/match/supply use data assets, while results/result/compare/
reproduce/reuse use experiment results. These indexes have separate databases and
authoritative sources; neither is a replacement for the other.

## Registry and identities

`research-catalog configure --catalog catalog.sqlite --registry registry.json` creates the
catalog if needed. The registry has this shape (paths are illustrative):

```json
{
  "interface_version": 1,
  "roots": [{"id": "research", "path": "research"}],
  "sources": [
    {"id": "batch-a", "kind": "tracker", "root": "research", "path": "batch-a/tracker"},
    {"id": "study-report", "kind": "report", "root": "research", "path": "study/report.json"},
    {"id": "maintenance", "kind": "maintenance", "root": "research", "path": "maintenance.sqlite"}
  ]
}
```

Root paths resolve against the process working directory, not the registry's
parent. Each source path resolves beneath its named root; an escaping resolved
path is rejected. There are **no recursive scans**, inferred roots, directory
wildcards, source auto-discovery, or traversal of referenced publications.

Root/source IDs use ASCII letters, digits, underscores and hyphens, at most 128
characters. Source IDs must be unique; a resolved source locator cannot belong
to two IDs. These are operator-assigned namespace identities, not financial
provenance or content attestations. Configuration adds/updates supplied sources;
omitting a previously registered source does not unregister it. Changing its
kind requires a new ID.

| Kind | Exact registered locator | Indexed identity and evidence |
| --- | --- | --- |
| `tracker` | Existing Tracker directory with `index.sqlite3` | Native run ID; verified run and bound experiment receipt SHA-256 values. Global run identity is `{store_id, run_id}`. |
| `report` | One existing UTF-8 JSON, `.md` or `.markdown` file | `record_kind: report`; record ID is `report:` plus SHA-256 of the canonical JSON-encoded resolved locator. Evidence contains source locator and file SHA-256. JSON is retained under `summary.report`, Markdown under `summary.text`. |
| `maintenance` | One existing file named `maintenance.sqlite` | Native `occurrences`, `nodes`, then `jobs` rows, keyset-ordered by `id`, `(occurrence,name)`, and `id`. Kinds are `maintenance_occurrence`, `maintenance_node`, `maintenance_job`; record IDs hash `[resolved locator, table, native IDs]` with the kind prefix. Evidence preserves table, native IDs, row SHA-256 and node job ID. |

Report and maintenance records do not acquire invented Tracker experiments,
runs, or execution qualification. Their locator-derived record IDs change on
relocation. Maintenance projections decode native `context`, `receipt`, and
`work` JSON, expose state as status and reason as failure reason. JSON report
objects additionally project `status`, `qualification`, `hypothesis`, `reason`,
and `financial_status` when present.

Reconfiguring an existing source ID to a new locator is supported only for a
Tracker with cached anchors. Configure streams every cached run anchor in
record-ID order against the new store's validated, experiment-bound receipts;
each run SHA-256 must match. Missing anchors/non-Tracker relocation produces
`MIGRATION_UNPROVABLE`; mismatching anchors produce `MIGRATION_CONFLICT`.
A successful relocation marks the source stale; refresh it before relying on
coverage. Matching anchors establish continuity of those receipts, not full
store equality or financial provenance.

## CLI and JSON contract

Use `factorlab-research` (or `python -m
factorlab.experiments.research_batch`). Catalog commands require `--catalog`
without `--tracker`. Successful catalog commands print JSON even without
`--json`; use `--json` for structured argument/input/storage errors and exit 2:
`{interface_version:1, ok:false, errors:[{code,path,message,context}]}`.
Argument errors use `/cli`; catalog operation errors use `/catalog`.

```sh
factorlab-research research-catalog configure --catalog catalog.sqlite --registry registry.json --json
factorlab-research research-catalog refresh --catalog catalog.sqlite --max-records 1000 --max-bytes 8388608 --json
factorlab-research research-catalog status --catalog catalog.sqlite --json
factorlab-research results --catalog catalog.sqlite --limit 50 --json
factorlab-research results --catalog catalog.sqlite --store-id batch-a --model ridge --status SUCCEEDED --qualification REAL_CANDIDATE --filter 'parameter.alpha=1.0' --filter 'factor_id="REV1"' --json
factorlab-research results --catalog catalog.sqlite --filter 'dataset={"source":"synthetic"}' --filter 'metric.rank_ic=0.02' --json
factorlab-research results --catalog catalog.sqlite --limit 50 --after "$CURSOR" --json
factorlab-research result run-1 --catalog catalog.sqlite --store-id batch-a --json
factorlab-research reproduce run-1 --catalog catalog.sqlite --store-id batch-a --json
factorlab-research compare --catalog catalog.sqlite --run-ref batch-a:run-1 --run-ref batch-b:run-2 --json
factorlab-research reuse --catalog catalog.sqlite --run-ref batch-a:run-1 --run-ref batch-b:run-2 --json
factorlab-research research-catalog rebuild --catalog catalog.sqlite --max-records 1000 --max-bytes 8388608 --json
```

Examples use shell single-quoting for JSON. Replace illustrative IDs with returned
references. `--run-ref STORE:RUN` splits at the first colon; references must be
distinct. Compare takes 2–100 references; reuse takes exactly two. `--run-id`
belongs to single-Tracker comparison and is rejected in catalog mode.

`results` returns `interface_version`, `records`, `next_cursor`, `coverage`,
`complete`, `authority`, and `independence`. Each record contains `reference`,
`summary`, and `evidence`. References always include `store_id`, `record_id`,
`record_kind`; only native runs also include `run_id`. `result`, `reproduce`,
`compare`, and `reuse` require native Tracker runs, not report/maintenance IDs.
They re-read authoritative run/definition receipts and reject a mismatch with
cached hashes (`STALE_RECEIPT`). Reproduce returns `executes:false` and recorded
reproduction metadata, not an execution or a guarantee of successful replay.

### Filters

Repeat `--filter KEY=JSON`; values parse as JSON, falling back to literal strings
when parsing fails. Repeated keys use the last value. Dedicated `--store-id`,
`--model`, `--status`, `--qualification` options must agree with corresponding
filters. All filters are conjunctive exact equality unless stated below; absent
fields match JSON null filters; null and absent are not distinguished by SQL projection predicates. There are no ranges, sorting options, or OR expressions.

| Filter keys | Actual projection/semantics |
| --- | --- |
| `store_id`, `model`, `status`, `qualification`, `entry`, `record_kind` | Indexed columns; qualification is run evidence qualification, otherwise projected report qualification; entry is research entry. |
| `parameters`, `dataset`, `windows`, `label`, `costs`, `code` | Whole top-level summary value; objects/arrays compare serialized JSON, not subset matching. |
| `parameter.NAME` | Exact `summary.parameters.NAME`; NAME contains only ASCII letters, digits, `_`, `-`. |
| `metric.NAME` | Portfolio metric, falling back to prediction metric when null/missing; same NAME syntax. |
| `factor_id` | Any factor object's `factor_id`. |
| `factor.version`, `factor.definition_hash` | Any factor object's named field; separate factor filters need not match the same array element. Other `factor.*` fields are unsupported. |
| `hypothesis` | Projected report hypothesis, falling back to `financial_qualification.estimand`. |
| `failure_reason` | `validation.reason`. |
| `reason` | First non-null of top-level `failure_reason`, top-level `reason`, `validation.reason`. |
| `financial_status` | Projected report financial status, falling back to `financial_results.summary.financial_status`. |
| `financial_qualification` | Any explicitly recorded research qualification in the protocol, validation, report or study; report sources use top-level `qualification`. |
| `text` | Case-insensitive literal substring of serialized summary JSON; string length 1–512. |

Unsupported keys/invalid field names produce `INVALID_FILTER`. Structured
filter equality uses canonical sorted-key compact JSON on the supplied value;
it does not normalize arbitrary embedded report object serialization.

## Coverage, refresh and bounded reads

Results order is `(store_id, record_id)`, with limit 1–1000 (default 50).
`next_cursor` is opaque and binds catalog identity, generation, filters and
observed coverage. Continuation also rechecks the immediately preceding filtered
page's observed file states (at most 1000 records); changes expire the token.
This does not watch all earlier pages or unreturned records. Keep filters unchanged between pages. Configure and every
refresh/rebuild increment generation, including no-op refreshes; coverage
changes also expire cursors (`CURSOR_EXPIRED`). Malformed tokens produce
`INVALID_CURSOR`. Restart pagination rather than combining generations.

Coverage is only `EXPLICIT_REGISTERED_SOURCES`, never all research on a machine.
States are `NEVER_REFRESHED`, `STALE`, `REFRESHING`,
`CURRENT_AS_OF_REFRESH`, `UNAVAILABLE`, and `CORRUPT`. Results recheck source
file existence and index/file size/mtime stamps (including SQLite WAL when
present); `research-catalog status` reports stored states rather than this live coverage
projection. Returned Tracker rows also stat their recorded run/experiment and projected-summary references; changed or missing files set `evidence_current:false` and stale coverage without opening their contents. Other rows use `evidence_current:null`. These observations do not replace checksum verification on authoritative operations.
`CURRENT_AS_OF_REFRESH` is not a live source snapshot guarantee.

**Cached rows remain visible when coverage is stale, unavailable, corrupt, or
partial.** Inspect coverage and per-source errors even when records are returned.
`complete` means every registered source is current-as-of-refresh; it does not
mean pagination is exhausted (use `next_cursor`) or evidence is financially
qualified. Refresh reports also include processed records, changed entries and
serialized summary bytes.

Refresh uses existing source indexes read-only; it never repairs a Tracker index
or replaces missing authority with cached data. Tracker index/receipt mismatch
is `SOURCE_INDEX_STALE`. Each source page is transactional: a page failure rolls
back that page, retains previous cached entries and records a qualified source
error. I/O failures mark `UNAVAILABLE`; invalid source data marks `CORRUPT`.
A source changing during a page produces `SOURCE_CHANGED` rather than publishing
that page as current.

Defaults are 1000 records and 8,388,608 summary bytes per refresh. Record budget
must be 1–10,000; byte budget must be at least 262,144. Each metadata read,
source projection and cached summary is bounded at 262,144 bytes; oversized
records are rejected, not stripped of qualifications. Page admission reserves
this per-record bound while accounting consumed serialized summaries; the byte
budget is not a total disk-I/O or SQLite-memory bound. Sources prioritize unfinished refreshes and never-refreshed registrations, then oldest refresh time and ID, with at most one page per source per invocation (page limit at most 1000). Completed sources undergo bounded receipt reconciliation on subsequent refreshes; unchanged receipt and observed-summary identities reuse the cached financial projection rather than reopening artifacts.
When incomplete, invoke refresh again: unchanged source stamps resume stored
keyset continuations; changed stamps restart that source. Entries absent from
the new source cycle are deleted only when its last page completes.

Rebuild resets stamps/continuations and starts new cycles under the same budgets;
it does not clear cached rows first. Continue a partial rebuild with **refresh**,
not repeated rebuild, which would restart it. Neither refresh nor rebuild grants
new evidence authority or performs source-index reconstruction.

Tracker financial projections open only known `report.json`/`study.json`
references, with bounded known summary fields; four registered entries
(`cross_strategy`, `model_drift`, `market_economics`, `strategy_package_replay`)
may additionally project a bounded sibling `study.json`. Other filenames remain
`ARTIFACT_REFERENCE_ONLY`; missing/oversized summaries carry `UNAVAILABLE` or
`EXCEEDS_SUMMARY_BYTE_LIMIT`. Discovery does not open raw prediction matrices,
path samples, account histories, arbitrary artifact trees, or maintenance-linked
publications. Inspect these bounded outputs rather than loading raw large data.

## Comparison and conservative reuse

Compare returns rows plus `comparable` and structured `issues`, not rankings.
For Runner records carrying `validation.research_entry`, the exhaustive capability
map is `research_tasks.COMPARISON_CAPABILITIES`: `credit_risk` supports completed
PD temporal holdout only; `cross_strategy` supports completed methods with recorded
sample/evaluation identities. The other 24 registered entries are unsupported,
even if a caller supplies identity-shaped fields. Unknown entries are rejected.
Generic Tracker records without entry metadata retain their existing comparison contract.
It requires succeeded runs with known matching dataset, label, costs,
walk-forward protocol, test window, evidence qualification, evaluated sample
hash and evaluation identity. Financial evaluation additionally needs benchmark
and capital definition; exact prediction-only costs
`{"mode":"NOT_APPLICABLE_PREDICTION"}` do not assert account performance.
Unknown identities and differences produce `comparable:false` with field-qualified
issues; receipt/storage failures refuse the operation rather than substituting
cache values. Integrity hashes are not trusted financial attestations.

Runner strict reuse is currently unsupported: its parent command and environment
are not a worker execution proof, and its external results directory has no verified
directory-content receipt. New Runner records declare `validation.strict_reuse.supported:false`.
Reuse reports that declaration and every other evidence gap in `evidence_gaps`,
including when the outcome is `NOT_IDENTICAL`; the CLI emits the full report.
No historical provenance, hashes, or outcomes are upgraded.

Reuse compares exact definitions, code/environment dictionaries, command argv,
`validation.randomness_identity`, recorded sample/evaluation identity and evidence qualification. JSON types and missing/null identity fields remain distinct. It requires explicit clean code (`code.dirty:false`) and
`validation.execution_identity` equal to `{"code":run.code,"command":run.command}`;
a declared repository commit alone is insufficient. This reader contract does not
add missing provenance to historical receipts or change execution producers.
Missing commit/tree, Python/dependencies/device, randomness, input SHA-256,
sample hash, evaluation, known qualification or financial protocol are explicit
evidence gaps. Financial evaluations require benchmark and capital definition;
explicit prediction-only costs do not require those account identities. Embedded definition sources must
match their pinned UTF-8 content hashes.

Output names, SHA-256 values and measured sizes must agree; paths alone do not
define content equality. Verification is restricted to regular files with a
**single total 262,144-byte budget across both runs**, exposed as
`verification_bytes` and `verification_byte_limit`. Missing outputs/checksums,
unavailable bytes, oversized output sets, inconsistent sizes and integrity
mismatches remain explicit gaps. No unbounded large artifact verification occurs.

Outcomes are `NOT_IDENTICAL` when differences exist, otherwise `UNPROVABLE` when
gaps exist, otherwise `PROVEN_IDENTICAL`; `automatic_reuse` is always false.
The assessment establishes the recorded execution/output identity, not new
financial qualification or independent evidence. Historical receipts lacking the
explicit proof fields remain unprovable.

Performance evidence belongs with the separately maintained validation report;
these budgets define interface behavior, not measured throughput.

NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED
