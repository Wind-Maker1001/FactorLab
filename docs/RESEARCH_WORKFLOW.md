# Offline research workflow

`NO LIVE MONEY / PIT_UNVERIFIED / HFQ_UNVERIFIED / FORMAL_ADMISSION_BLOCKED`

Use `factorlab-research` for registered research submission, resource admission,
isolated execution and result bundles. Its existing version-1 manifest remains the
submission contract; financial definitions remain separate pinned inputs.
`tools/research/workflow.py` retains the daily-research specification, local binding,
report and explicit replay protocol. Both use the same immutable ExperimentTracker
and shared start/terminal lifecycle implementation.

## Current entry points

| Entry | Purpose |
| --- | --- |
| `factorlab` | Daily demo and configuration-driven research commands |
| `factorlab-research` | Registered tasks, Runner, batch/dispatch, discovery and recorded results; `python -m factorlab.experiments.research_batch` invokes the same entry |
| `ResearchPipeline` | [Python composition API](research-pipeline.md), not another CLI spelling |
| `tools/research/workflow.py` | Existing daily workflow and explicit replay protocol |
| `factorlab-maintenance` | [Periodic maintenance](research/maintenance.md), recovery and lifecycle tasks |
| `factorlab-research-mcp` | Optional local stdio adapter to the same research contracts; requires `research-mcp` |

Specific study parameters and results belong in Research or historical storage;
these public interfaces remain in FactorLab. See the [repository boundary](research/repository-boundary.md).

## Machine-readable discovery

Use `factorlab-research capabilities --json` and `describe ENTRY --json` for the
current registered contracts, then `data`/`match` with an explicit existing
inventory, version store or registered SQLite catalog. The
[asset discovery and bounded supply guide](data/ASSET_DISCOVERY.md) describes
cross-partition matching, explicit access checks and pinned incremental supply;
ordinary discovery never acquires data or selects a provider.
`validate --json` returns field-located diagnostics;
`plan --json` retains the existing admission calculation. Read-only `status`,
`results`, `result`, `compare` and `reproduce` consume recorded evidence without
executing research. Queries default to `--limit 50`, `--max-records 1000` and
`--max-bytes 8388608`; use `--after` for the supported continuation and
`--run-ref`/`--run-id` for explicit run selection. Bind the intended `--tracker`
or registered `--registry`/`--store-id`; query results describe recorded evidence,
not financial admission. Discovery does not acquire data, publish a strategy,
change production state or authorize remote spending. Dispatch and remote
execution retain their explicit resource/budget inputs.

The optional local stdio MCP adapter uses the same contracts, Runner and Tracker;
the CLI does not require it. Historical CLI/MCP acceptance guides are located
through the [history index](validation/history/README.md), not used as a second
current interface specification.

## Registered research consumers

| Entry | Financial implementation | Portable inputs |
|---|---|---|
| `factor_research` | Existing cross-sectional factor study; qualify/freeze/universe/factors stages | Definition plus collector manifest and explicitly named panel files |
| `research_alpha_discovery` (installed Research provider) | Frozen Alpha freeze/screen/test/account/export stages | Install FactorLab-Research; use its Funding Carry project config and explicitly bound main/terminal data |
| `strategy_replay` | Native V69/V179/V182 providers and independent backtester | Definition and numeric MarketPanel NPZ |
| `strategy_package_replay` | Trusted V2 package decisions connected to existing daily equity accounts | Pinned package ID, explicit market tables and bounded reference observations; [contract](https://github.com/Wind-Maker1001/FactorLab/blob/5c14609d6023033626ac9a1eb2abdcbf75aea579/docs/validation/p22-01/CONTRACT.md) |
| `tier2_mc` | Existing historical calibration and persistent Tier2StudyPool | Definition and numeric MarketPanel NPZ |
| `multi_mechanism` / `cross_sectional_replay` | Fixed-target shared-account replay | Existing frozen definition and NPZ |
| `research_grid_scan` / `research_static_grid` (installed Research provider) | Grid project scans and generated-path recipes | Install FactorLab-Research with its `grid` extra; supply its Grid project definition and explicit NPY inputs where required |
| `financial_econometrics` | OLS/rolling, Fama–MacBeth, panel and announcement event studies | Pinned definition plus explicit parquet/CSV tables; event/calendar tables for events |
| `credit_risk` | Evidence-gated cohort audit and PD; independently declared survival, ratings, financial and portfolio analyses | Versioned definition plus parquet/CSV data; audit accepts optional events/financials, PD accepts optional events |

Econometric workers use the optional `research-econometrics` extra, not production
execution dependencies. Definitions freeze the complete hypothesis family and
retain unsuccessful estimations. See [P22-03](https://github.com/Wind-Maker1001/FactorLab/blob/5c14609d6023033626ac9a1eb2abdcbf75aea579/docs/validation/p22-03/CONTRACT.md) for
statistical and temporal qualification.

Credit definitions freeze the endpoint, horizon, label definition, cohort/data versions
and evidence `as_of`. PD additionally freezes train/calibration/test boundaries,
evaluation availability, features, calibration/evaluation methods and positive
minimum issuer/event/non-event counts for each temporal role. Labels are derived
from eligibility, original feature availability and endpoint follow-up evidence;
a declared `QUALIFIED` value cannot bypass those gates. Insufficient evidence or
role counts produce `DATA_LIMITED` without fitting. Controlled cohorts remain
engineering evidence. Survival inputs declare their own origin, delayed entry,
duration and censoring contract rather than inheriting qualification from a binary
PD cohort. Credit workers use the existing `research` and `research-econometrics`
extras. Comparable completed PD runs bind the actual Test sample and frozen
endpoint, temporal, calibration and evaluation identities; audits and data-limited
runs do not supply prediction-comparison evidence.

The original six entry names and their numerical backends remain supported. New
historical consumers are CPU-only; placement is not permission to change a
financial implementation. Strategy replay retains summary/standard/full. Factor,
Alpha stage and Tier-2 adapters retain their existing compact study evidence;
unsupported retention requests are rejected.

```sh
factorlab-research validate --manifest inputs/manifest.json
factorlab-research plan --manifest inputs/manifest.json
factorlab-research local --manifest inputs/manifest.json --output new-results
```

Each submitted task has start and terminal records under `new-results/tracker`,
including not-started budget outcomes and failed/timed-out workers. The parent
records the actual worker environment when available. A financial report remains
in its task result directory and is hash-bound by the terminal record. Saved
reproduction commands allocate a fresh batch result directory. Completion does
not promote a candidate or make unrelated research protocols comparable.

Collector directory bindings are marker files, not directory uploads: `data`
points to `qualification_manifest.json`; `data_*` inputs name every consumed
bar/funding/rules file. Alpha `study` points to the frozen `contract.json`;
`study_*` artifacts are copied into the new task result directory. Original study
files are not modified. Manifest containment and file-format restrictions apply
to every declared input. Old one-off study tooling is reproducible at its frozen
Git commit, not maintained as a second orchestration implementation.

## Installed-worker regression evidence

This section and the funding-carry observation below describe historical study
evidence, not the current recommended workload or newly certified results.
The [original workflow snapshot](https://github.com/Wind-Maker1001/FactorLab/blob/25b3004eb7050bf23e7e52bb3f3c031349b1f118/docs/RESEARCH_WORKFLOW.md)
retains its parameters and reproduction identity. Specific study definitions,
results and operational notes belong to the [later Research migration scope](research/repository-boundary.md#完整模型策略解耦待办);
the still-coupled public entries are not migrated by this documentation change.

The commit-pinned wheel at `be13702` completed a 15-task real-data batch through
`validate`, `plan` and `local` on Python 3.14:

- An eight-symbol historical factor panel covering 2023–2025, with ten folds,
  `momentum_168` and `funding_level`, rank transformation and one-day labels.
- Native V69/V179/V182 history over 2006-11-20–2026-11-20. Financial summaries,
  accounting audits and benchmark metrics were identical under summary,
  standard and full retention.
- Dynamic Tier-2 `sync_mbb`: 1,024 declared and 1,024 successful paired paths,
  252 steps, seed 1729, four workers and block size 20. The effective calibration
  contained 4,220 observations from 2010-02-12 through 2026-11-20. This is a
  bounded regression study, not the full default Monte Carlo campaign.
- Nine P14-04 compatibility account replays: `crowding_failed_trend`, matched
  control `negative_funding_sum_168` and benchmark `DYNAMIC_EQUAL_WEIGHT`, each
  under base, double-cost and execution-stress conditions. All nine account
  summaries exactly matched original issued evidence. A further three-task batch
  reproduced the candidate's base account summary under summary/standard/full
  retention and worker counts one and two.
- A frozen historical-price parameter scan through the existing `grid_scan` entry.

The generated archive was unpacked into a new directory; all 15 terminal records
and 60 report/status/log/environment hash receipts verified against the unpacked
files. Absolute paths in immutable receipts retain their original execution
location; relocated files are found using the batch outcome task ID and artifact
name, without rewriting issued records.

P14-04 compatibility definitions reference the original freeze at
`0244403a50f26094f0ab150659f265832b06c85d`; only the derived replay definitions
bind the new implementation. The original selection remains
`NO_QUALIFIED_CANDIDATE`; the matched control is not a selectable candidate.

## Funding-carry prospective observation

[P15-R01](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/research/p15-r01-funding-carry.md) uses the versioned public-data collector and original shared-account engine. Its isolated daily controller, `tools/research/run_funding_carry.py tick` in FactorLab-Research, binds immutable input vintages, reconstructs a fixed-inception non-liquidating account and its dynamic benchmarks, and evaluates complete UTC days. Candidate consideration requires at least 120 genuinely new days; historical reuse and warmup do not contribute to that count.

## Research output retention

The shared USD-M research replay and independent historical backtester accept
`output_level="summary"`, `"standard"`, or `"full"`. Omitting it retains the existing
public output. In particular, legacy `capture_details=False` still retains fills,
audit events, and daily accounting; it is not the new summary mode. Choose either
that flag or an explicit output level, not both.

| Consumer | Required retention | Evidence |
|---|---|---|
| Cross-sectional validation ranking and parameter screening | Summary | Terminal account, exact risk statistics, costs, counts, exposure, turnover, attribution and failure state |
| NAV analysis and ordinary execution research | Standard | Daily NAV and order/fill history, plus key account risk events where applicable |
| Financial replay acceptance, target-weight reports and execution audit | Full | Existing complete decision, execution and account evidence |
| Installed Research `research_grid_scan` | Existing compact per-path metrics | Exact metric vectors and paired statistics; not an execution audit |

Summary removes reporting histories, not financial calculations. Execution still
uses current cash/positions, policy account views, pending orders and confirmed
broker events. Observers continue to receive their account views even when those
views are not retained. Counts and execution identities do not depend on retained
list lengths. Exact quantiles/CVaR and calendar-sensitive inference retain the
necessary numerical observations; they are not approximated.

Explicit results carry an `output_policy` descriptor. Summary is research evidence,
not a substitute for a full replay or a complete audit. `save_replay` rejects
compact account results. Existing full-evidence workflow commands below do not
change their acceptance contract. Cross-sectional screening preserves the existing
input bindings and candidate identities and records its summary policy in the
checkpoint contract.

In a `factorlab-research` manifest, the registered shared-account consumer uses
`entry="multi_mechanism"` with
`parameters={"stage":"cross_sectional_replay","workers":1,"output_level":"summary"}`.
Standard/full additionally persist their captured tables under numbered `captures`
paths; the per-path report binds each capture to its registered replay identity.
Other multi-mechanism stages retain their existing full contracts. Registered
`research_grid_scan` from FactorLab-Research accepts explicit summary only; it rejects standard/full because its
existing compact vectors cannot provide those histories.

For account summaries, turnover is executed notional divided by initial capital;
maximum drawdown includes initial capital as the initial NAV peak. Risk statistics
use the existing crypto daily 365-day convention over eligible investable returns,
with the default/valuation boundary retained separately. Historical replay keeps
its existing benchmark and annualization conventions.

See [the retention measurements](https://github.com/Wind-Maker1001/FactorLab/blob/0e10f13a98041b7838d89bd208f95cd20cf72fca/docs/validation/p14-02/REPORT.md) for workload-specific
memory, allocation, time, disk and financial-equivalence results.

## Run a complete local example

From the checkout, with the existing research dependencies installed:

```sh
python -I examples/research_workflow.py --output '<NEW_PRIVATE_ABSOLUTE_DIRECTORY>'
```

The example declares its synthetic fees and six strategy parameter sets locally; it needs no historical research configuration or FactorLab-Research installation. It generates synthetic observations for two securities, prepares the existing D01 input contract, executes a custom daily strategy twice and a six-strategy independent-account study, compares compatible runs, verifies identities, and replays both engines. `example-receipt.json` lists the outcomes. Each execution has its own `REPORT.md`, typed evaluation JSON, signals, NAV, trades, rejections, and artifact SHA256 receipts. Generated weekdays are not a certified exchange calendar; every run remains `SYNTHETIC`.

## Three separate kinds of input

1. **Data preparation configuration** belongs to the existing data-preparation tools. D01 pins its upstream manifest, snapshot, preparation config and quality report. The workflow consumes that contract, not a new data format.
2. **Portable research specification** binds `schema_version`, task, logical data ID and manifest SHA256, provenance category, parameters, windows, fees, fixed execution constraints, and research/admission boundary. The runnable example writes `custom.json` and `multi.json`, bound to its freshly prepared synthetic D01 manifest.
3. **Runtime binding** supplies this machine's absolute local paths. It is saved as an artifact, but is not the portable data identity. Output/store paths are CLI arguments. Relocating identical inputs does not change their research identity.

A custom runtime JSON has exactly:

```json
{
  "research_root": "D:/private/d01-original",
  "source_root": "D:/private/csmar-prepared-original",
  "strategy_file": "D:/FactorLab/examples/custom_strategy/ma_strategy.py"
}
```

For `p6_r01`, omit `strategy_file`. Unknown or duplicate fields, unsupported task types, unsupported execution/admission settings and invalid types are rejected. Strategy constructor parameters are checked by the existing trusted-local strategy loader. Custom Python executes with the caller's privileges; only use trusted source.

Custom daily research preserves the original engine's `adj_close` requirement and constant adjustment-ratio restriction. It validates the D01 manifest chain first and then reads the genuine adjusted field from the hash-verified upstream snapshot. It never aliases raw prices to adjusted prices. An upstream snapshot that violates this existing engine restriction produces a precise failed receipt, not a replacement calculation. The synthetic example is the runnable reference for this route.

The `p6_r01` task uses D01/DataHub and the existing `account_batch` → six-strategy comparator. Declare each account's symbol, industry, year, research range, warmup and observed query endpoints explicitly. Query endpoints must retain every observed session in that range; gaps remain rejected. Accounts reset independently and summaries are descriptive, not a shared-capital portfolio. The provided two-account example is not the historical 54-account batch. The original frozen historical runner and its equality check remain separate and unchanged.

## Commands

```sh
python -I tools/research/workflow.py run --config '<RESEARCH_JSON>' --runtime '<RUNTIME_JSON>' --output '<NEW_OUTPUT>' --store '<TRACKER_ROOT>' --experiment-id study-a --run-id run-a
python -I tools/research/workflow.py inspect --store '<TRACKER_ROOT>' --run-id run-a
python -I tools/research/workflow.py compare --store '<TRACKER_ROOT>' --run-ids run-a run-b
python -I tools/research/workflow.py verify --store '<TRACKER_ROOT>' --run-id run-a
python -I tools/research/workflow.py replay --store '<TRACKER_ROOT>' --run-id run-a --runtime '<RUNTIME_JSON>' --output '<NEW_REPLAY_OUTPUT>' --new-run-id replay-a
```

`verify --runtime '<RELOCATED_RUNTIME_JSON>'` verifies byte-identical relocated inputs. Verification checks immutable tracker bindings, every saved artifact hash, portable configuration, source content, recorded commit/tree, Python/dependency versions, current manifest chain, custom source identity and actual consumed sample identity. Use the checkout commit recorded in the run; changing code is not replaying the same experiment. Paths, platform strings, output directories and elapsed times are not treated as numerical identities.

Replay is explicit and uses only local bindings; it does not download missing data. It compares every saved deterministic signal/ledger/table and typed evaluation result using `rtol=1e-10`, `atol=1e-12`. It reserves a new run ID and output directory; a mismatch is recorded as `FAILED / REPLAY_MISMATCH`, never a verified replay. Unavailable/null metrics must remain unavailable/null.

`inspect` and `compare` directly reuse ExperimentTracker, including its pre-existing records. `compare` requires successful compatible runs with matching data, sample, test windows, costs, evaluation contract and qualification. Historical records lacking those comparison identities remain rejected. Unified verification/replay supports only this explicitly versioned workflow format; existing tracker `reproduction()` and custom `replay_custom_run()` remain available for their historical formats.

## Lifecycle and immutability

The same Tracker stores `<run-id>-start` and `<run-id>` as immutable records. The existing Tracker status enum is unchanged; `validation.lifecycle` holds precise workflow state, reason, stage, timestamps and unfinished stages:

| Detailed state | Tracker state | Meaning |
|---|---|---|
| RUNNING | RUNNING | Started; absence of a terminal record means unfinished, not successful |
| DATA_UNAVAILABLE | NOT_RUN | Required local input missing before execution |
| INPUT_REJECTED | FAILED | Input/config binding or evidence identity rejected |
| EXECUTION_FAILED | FAILED | Existing engine or artifact production failed |
| REPORT_FAILED | FAILED | Report could not be produced |
| REPLAY_MISMATCH | FAILED | Replay execution completed but deterministic results differ |
| COMPLETED | SUCCEEDED | Engineering execution completed, including negative research outcomes |

CLI exit code is 0 for a completed operation and 2 for rejected/unsuccessful operations. Failure receipts preserve their actual stage and reason. Existing IDs or output directories are never overwritten. A hard interruption can leave only the start receipt: inspect `<run-id>-start` to diagnose an unfinished run. Experiment JSON is authoritative; the existing Tracker can rebuild its disposable index.

## Real hourly data and shared market features

The Binance observed-history route remains separate from the D01 daily workflow above. Select an immutable version from an external research data store; do not substitute it into a historical frozen contract. Recovery and coverage evidence are recorded in [the data inventory](https://github.com/Wind-Maker1001/FactorLab/blob/32ec677f6ae02249ab8a3a2ae6121451b9a33d6b/docs/data/DATA_ASSET_INVENTORY.md).

```sh
python -I tools/research/update_research_data.py update --root '<EXTERNAL_STORE>' --collect --symbols BTCUSDT ETHUSDT --start 2025-01-01T00:00:00Z --end 2025-02-02T00:00:00Z
python -I tools/research/update_research_data.py update --root '<EXTERNAL_STORE>' --input '<COMPLETED_COLLECTOR_ROOT>'
python -I tools/research/update_research_data.py check --root '<EXTERNAL_STORE>' --version '<VERSION_ID>'
python -I tools/research/prepare_shared_features.py --data '<EXTERNAL_STORE>' --version '<VERSION_ID>' --cache '<EXTERNAL_FEATURE_CACHE>' --config '<RESEARCH_CONFIG_WITH_UNIVERSE>' --output '<NEW_PREPARATION_RECEIPT_JSON>' --factors momentum_24 volatility_168 beta_720 --breadth
```

Preparation uses the selected configuration's eligibility parameters. Short datasets may produce no valid long-window values; the preparation receipt records actual nonmissing counts. Original P11 factor-family definitions remain unchanged; the optional breadth state belongs only to separately identified experiments.

Programmatic consumers can retrieve cached results without an intermediate copied factor dataset:

```python
from factorlab.research.cross_sectional_data import load_public_panel, eligibility, settled_funding
from factorlab.research.cross_sectional_factors import definitions, factors
from factorlab.research.feature_cache import FeatureCache
from factorlab.research.multi_mechanism_signals import candidates, target_weights_batch

panel = load_public_panel(data_root, version=version_id)
cache = FeatureCache(cache_root, dataset_version=panel.data_version['version_id'],
                     context=panel.source_identity)
allowed = eligibility(panel, **universe_parameters)
raw_features = factors(panel, allowed, definitions(), cache=cache)
close = panel.field('close')
known_funding, _ = settled_funding(panel, close.index)
# This consumer requires a complete common hourly price panel.
targets = target_weights_batch(close, candidates(), known_funding.reindex_like(close), cache=cache)
```

`run_factor_study(..., feature_cache=cache)` also accepts the same explicitly bound cache and records cache evidence with the study. Candidate allocations, projected portfolio risk, holdings, training-fitted directions and future labels are not cached market features. Changing published funding can therefore change a funding-filter allocation while reusing unchanged price primitives.

Cache entries bind the dataset version, semantic source/calendar/frequency context, ordered assets, definition/version/parameters and consumed input partitions, including eligibility. Incremental reuse compares consumed monthly input identities and recomputes changed suffixes with dependency-derived warmup; nested beta/residual windows require more than a single visible horizon. Missing hours remain missing. Funding alignment preserves strictly prior settlements at the after-close decision instant. Version labels alone never prove unchanged prefixes or historical availability.

A session fingerprints its consumed panel once and shares rolling dependencies. Persistent hits validate only the artifacts read; there is no additional whole-warehouse integrity sweep. Entries and data generations are immutable. Retain data versions referenced by experiments; cache retention is explicit at experiment/cache-root granularity rather than automatic deletion of potentially referenced generations.

The historical measured comparisons are reproducible from the original FactorLab checkout `3e5f93c06aa9b2eb881ebd79c3881194ccbb3b82` with authorized inputs; the benchmark source is preserved in FactorLab-Research at `archives/engineering/research_workflows/snapshot/tools/research/benchmark_research_feature_cache.py` (preservation commit `857fcc77b802df1a534e4d461597c793c5324c43`). In that checkout, use `tools/research/benchmark_research_feature_cache.py` with explicit `--version`, optional `--parent-version`, new external `--cache`/`--output` roots and a `--shared-load` description. Its cold/hot/fresh-process, single/shared-candidate and full/incremental comparisons include loading, alignment, identity preparation and cache I/O. Exact comparisons apply to same-input full/hot output; bounded-overlap incremental calculations use `rtol=1e-10`, `atol=1e-12`. Network acquisition is reported separately from offline factor timing. Tiny panels can cost less to compute than to deserialize; cache-hit counts alone are not a speedup claim.

Alpaca research continues to use `MarketDataService.history/query/prepare_history` and `MarketCache.update`, with explicit instrument mapping, feed, adjustment and calendar identities. Raw updates revalidate the configured tail; adjusted histories require full-window refresh. Do not relabel single-exchange IEX volume as consolidated market volume or acquisition timestamps as verified historical knowledge times.

## Frozen research to a V2 strategy package

In FactorLab-Research, `tools/strategies/research_package.py` exports an explicitly supported research
strategy through the existing content-addressed StrategyPackage. The first
adapter is the P14-04 `negative_funding_sum_168` control; other research runners
are not implicitly executable strategies.

Supply the original frozen contract and artifact receipts. A receipt file maps
logical names to `{"path": "...", "sha256": "..."}`. Relative paths are resolved
against that receipt file. P14-04's `config_sha256` hashes the original JSON
bytes: include those bytes as the `research-config` receipt, not a reformatted
copy. Include the completed account result and a `research-audit` receipt whose
JSON maps `negative_funding_sum_168` to an object with `"passed": true`.
Alternatively, bind a successful Tracker run with the exact frozen parameters.
Audit success means accounting integrity, not financial qualification. Local
paths are consumed during construction, not embedded in the portable evidence.

```sh
python -I tools/strategies/research_package.py --contract '<FROZEN_CONTRACT_JSON>' --artifacts '<RECEIPTS_JSON>' --strategy-id negative_funding_sum_168 --strategy-version 1 --account-id '<INDEPENDENT_ACCOUNT_ID>' --code-commit '<IMPLEMENTATION_COMMIT>' --output '<NEW_PACKAGE_ZIP>' --install-root '<RELEASES_DIRECTORY>'
```

The package binds research and implementation commits separately, the original
configuration and consumed-input identities, and verified result artifacts.
Optional `--tracker` and `--run-id` additionally bind an existing successful run
with identical research parameters. A completed negative financial result is
valid software evidence, not a promotion. Building or installing grants no
account authorization or capital allocation.

The Funding Carry adapter preserves signed multi-asset targets, the frozen
eligibility and rebalance rules, and bounded causal warm-up state. Shared
research source bytes are included in the package inventory and checked against
the installed runtime before loading the bundled adapter. NumPy and pandas
versions are pinned; use the existing numeric-strategy environment rather than
assuming the minimal Binance execution installation contains them.

The [local Shadow and Paper execution guide](strategy-management-v2.md#research-package-handoff-and-local-execution)
describes the adapter, its persistent broker and the assumptions governing comparisons.

`tools/strategies/compare_execution.py --input '<COMPARISON_JSON>' --output
'<NEW_REPORT_JSON>'` compares explicitly identified research and execution
sources over a common causal window. It separates signal, target-portfolio and
ledger returns, costs, funding and execution diagnostics. Unknown quantities
remain null. Optional Tracker arguments append the report as a new immutable
run; the existing strict research `compare` compatibility rules are unchanged.
For account-replay CSVs, explicitly set `time_column="timestamp"` and
`fee_column="fees"` in the `daily_csv` source specification. Declare
`timestamp_position="start"` or `"end"` and `period_seconds` from that export's
valuation clock; column names alone do not establish interval semantics.

To onboard another research strategy, implement the existing V2 interface using
its shared research kernel, declare its causal data and state requirements, and
register an explicit handoff builder. Bind its immutable configuration, research
artifacts and execution qualification; then compare direct research decisions
with installed Worker decisions before execution admission. Keep account
binding, allocation and adapter qualification in the existing host. Do not
interpret an arbitrary research runner or successful package installation as
execution authorization.

## Financial meaning

Reports distinguish net-cost price returns, unavailable total returns, descriptive statistics, simulated execution and formal admission. `TOTAL_RETURN_UNAVAILABLE / null` is neither zero nor a failed engineering run. In particular, bounded P6-E01 dividend entitlements are not added to NAV or reinterpreted as annual total return. Completing this workflow does not resolve PIT/HFQ evidence gaps or authorize live money.
