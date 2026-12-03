# Private research signal packages

`ResearchSignalStrategy` adapts an externally supplied signal callable to the existing
`FACTORLAB_DECISION_V2` boundary. It returns `quantity_deltas`: the callable's actual
orders determine the intents, not a second sizing calculation from target weights.
The normal execution owner still applies account risk, instrument quantity steps,
quotes, financing eligibility and durable order handling.

## Source and release boundary

Keep proprietary source, configuration, model artifacts, research data and finished
ZIPs outside the public checkout. Public tests use independently written synthetic
signals. A source allowlist selects the executable closure explicitly; it is not a
recursive archive of the research directory. UTF-8 Python, JSON configuration, and
LICENSE/NOTICE resources retain their relative paths inside the private package.
Include applicable original copyright notices without assigning a new license to
source whose redistribution rights have not been established.

The builder calls the existing `build_package`; installation uses `install_package`
and `LoadedStrategy.from_strategy_package` with the same trust and deployment requirements
as other V2 packages. It does not register an account, allocate capital, approve
shorting, submit orders or replace a running instance.

## Build

Run in an environment with FactorLab installed:

```sh
python tools/build_signal_package.py \
  --source /private/runtime-source \
  --allowlist /private/runtime-files.json \
  --configuration /private/deployment.json \
  --signal-module signal_entry \
  --account-id offline-validation --capital 1000 \
  --code-commit FULL_40_CHARACTER_COMMIT \
  --evidence /private/evidence.json \
  --destination /private/releases/strategy.zip
```

For multiple releases, `python tools/build_signal_package.py --build-plan /private/releases.json`
accepts a nonempty JSON array of `build_signal_package` keyword-argument mappings.
Each includes its own configuration, source allowlist, dependencies, evidence and
destination. Source and destination paths are relative to the build-plan file.
The result lists package identities and destinations; installation remains explicit.

`configs/strategies/frozen_sleeves/{v11900,k11709,z7780,d12086}.json` are
single-release build-plan templates for the four frozen entries. Copy them outside
the checkout and replace source/destination paths and `FULL_40_CHARACTER_COMMIT`
with the release's actual 40-character commit. Retain the supplied private parameter
resource and explicit source closure. Their identity symbol mappings and
`offline-validation` binding describe frozen-snapshot validation, not an approved
broker deployment. Before deployment, supply the official asset mapping, account
binding and authorized market/reference sources. Select `signal_parameters.pool_mode`
as `expanded` or `native_pools`, and `case` as `normal` or `stress`; validate each
selected combination against its corresponding reference, not another pool's targets.

For another compatible version, add its private source and frozen parameter resource,
copy a build-plan entry, and set its version, entry, closure, numerical dependencies,
ordered inputs, trading subset and validated history/order policy. Run source parity
first, then build, install and exercise the resulting ZIP with identical account and
market inputs. No executor or registry extension is needed.

`runtime-files.json` is an array of relative paths. Select every imported private
module, required package initializer, file-relative JSON configuration and license.
Exclude research data, ledgers, validation scripts, training and matching engines.
The destination must not already exist.

Configuration requires:

- `strategy_id`, `version`, `branch`, `state_version`;
- `input_columns`, `trade_symbols`, and a bijective `symbol_mapping` from research
  identifiers to official asset symbols;
- an explicitly validated `history_limit` (1–1000), `benchmark_series`, and
  `reference_source` for nontradable input columns;
- `execution`, supplied from deployment-approved capabilities, not inferred from
  research leverage settings;
- optional `partial_history_symbols` and `feed`.

Trade symbols become `spec.symbols`. Other input columns become read-only reference
streams with adjusted daily bars; they cannot create execution intents. Aggregate
reference history is bounded at 16,384 observations. The benchmark is supplied under
its declared identity, independently of executable assets. A declared warmup is not
proof of equivalence to the complete historical prefix.

## Declarative source import

`python tools/import_signal_source.py /private/import.json` stages an explicit
source closure into a new directory without executing it. The recipe supplies
`private_source`, `source_files`, `signal_module`, `destination` and optional
`transformations`. Paths are relative to the recipe. Each transformation contains
`file`, `old`, and `new`; the exact old text must occur once, including its newline
encoding. Changed delivery layouts fail before the destination is created.

Use these explicit edits for entry compatibility, such as exposing a pool
constructor parameter or removing research-only process-environment assignments.
Do not change signal formulas. Preserve the original delivery and validate the
staged entry independently. Thread limits belong to the existing worker host
environment; private imports cannot mutate it after isolation is installed.
The resulting directory is the ordinary builder's `private_source`.

## Target-only sleeve entries

Set `signal_interface` to `sleeve_signal` and select the class with
`--signal-function SleeveSignal`. The constructor receives `(version, close,
volume, benchmark, **signal_parameters)`; its `calculate` method receives
`(signal_date, execution_date, quantities, nav, peak, margin_call, state)`.
The result contains `target_weights`, `state`, `market_state`, `signal_time`,
and `target_execution_time`. A decision must explicitly cover the trading pool;
`None` is a nondecision, whereas an all-zero mapping requests liquidation.

`order_conversion` supplies the frozen parent order policy to
`target_weights_to_orders`: `factory_version`, `rebalance_band`, `positive_band`,
`volume_fraction`, and `minimum_quantity`. Zero targets bypass the weight band
but remain subject to prior-session volume participation. Only a resulting
full-position order receives the exact execution-position close conversion.
The V2 decision includes `order_sequence` in original research order.

Composition adapters can override
`ResearchSignalStrategy.calculate_signal(close, volume, opening, benchmark,
holdings, nav, checkpoint, signal_date, execution)` and return the ordered-callable
result shape. The enclosing `decide` retains causal input reconstruction, account
valuation, split conversion, exact-close handling and V2 ordering. This hook does
not change the target-only sleeve interface or transfer account execution authority.

Constructor parameters must select the pool during feature construction and
weight calculation. Filtering expanded targets after calculation does not
implement native-pool semantics. Both paths require separate validation.

Use `--dependencies /private/dependencies.json` to declare an array of exact
`name==version` requirements. Research-only data readers and backtest engines do
not belong in the signal environment. Dependency installation remains separate
from immutable package installation.

## Offline resource qualification

Prepare real V2 event files using the existing storage JSON codec and an external
plan containing `version`, `package` and `event` for each release. Paths are relative
to that plan. Keep the plan, events, archives and results outside the checkout.
`tools/measure_signal_resources.py --plan PLAN --output REPORT --workspace WORK --rounds 20`
runs installed releases serially, persists/reopens checkpoints with SQLite and
records worker receipts and post-reap process/cgroup memory. Its checkpoint replay
assumes a single sleeve's same-week nondecision semantics; it is not a portfolio
transition validator. The measurement host does not read Parquet or import the
research numerical stack.

On Linux with root or delegated cgroup v2 access, run the measurement command under
`tools/run_resources_cgroup.py --output CGROUP_REPORT -- PYTHON VALIDATOR ARGS`.
The fresh child group enforces 1 GiB memory, zero swap, a two-CPU quota and affinity;
it includes the measurement host and all inherited workers. The wrapper records
kernel peak/current memory and OOM counters after exit. Use an independent offline
environment, not a running executor's service group. Worker stage receipts expose
process high-water marks, not independent interval RSS peaks; Linux units are
identified in `resources.max_rss_unit`. Linux stage snapshots also expose current
`rss_bytes`, `pss_bytes` and `uss_bytes` from the worker's fixed read-only
`smaps_rollup` handle; USS is `Private_Clean + Private_Dirty`, excluding private
hugetlb pages. This does not grant private strategy code access to `/proc`.
Windows stage snapshots separately name working-set and committed-memory counters.
Nested execution stages use `factorlab.strategies.resource_measurement.stage(name)`
and share the current worker receipt; without an observer this is a no-op context.
Failure frames omit local variables.

## Production data providers

For Alpaca read-only references, declare `reference_source=ALPACA:<history feed>`
with the exact configured historical feed. Daily references support
`price_basis=yahoo_ratio` through the existing `prepare_history` raw/all acquisition
path; intraday references require raw prices. Reference payloads preserve raw
OHLCV, `adjusted_*`, `adjust_ratio`, `adjustment_basis`, `adjusted_source`,
`adjusted_feed`, and `adjustment`. Observation time is the later raw/adjusted arrival
time, and both bars must be complete and end at the required official session.
Reference assets remain outside the tradable symbol declaration.

Other reference sources continue through an injected `reference_provider`, including
`DataHubReferences`. The benchmark remains independent through `benchmark_provider`
or the existing `benchmark_source` configuration. Supply the original total-return
series with its exact identity and provenance; an ETF or price index is not a
replacement. Deployment requires historical-feed authorization, official asset
mapping, and a configured benchmark source covering the requested sessions.
For the independent Yahoo provider, set host `benchmark_source` to
`{"provider": "yahoo", "series_id": "^SP500TR"}`; local snapshot configurations
continue to use their existing path/source fields.

## Callable and event contract

The private callable has the following interface:

```python
calculate_signal(version, branch, close, volume, opening, benchmark,
                 holdings, nav, state, signal_date, execution_date)
```

It returns `target_weights` (mapping or `None`), `orders` (ordered records containing
`ticker`, positive `amount`, and `BUY`/`SELL` direction), `state`, `market_state`,
`signal_time`, and `execution_time`. Orders are in adjusted share units. `None`
means no rebalance; a zero target is distinct from an omitted target. The adapter
preserves the order records in private checkpoint diagnostics and converts the
orders, not the targets, to signed raw-share deltas. A deployment may explicitly
set `raw_quantity_step` (a positive decimal string) to truncate aggregate raw-share
deltas toward zero before V2 capability validation. This is required when a
whole-share declaration would otherwise reject fractional raw deltas before the
executor sees them. Original weights, ordered signal records and signal state
remain unchanged. Report this deployment conversion separately from signal parity;
the common executor still enforces its instrument rules and risk limits.

The event uses existing V2 trading-symbol and reference envelopes. Bar payloads
supply `session`, `adjusted_close`, `adjusted_volume`, and `adjusted_open`; `None`
retains missing values. Observation knowledge times must be causal. Context contains:

- the exchange calendar, coverage bounds, and `execution_session`;
- `factors` keyed by official trading symbol, using adjusted/raw price ratios;
- `benchmark[benchmark_series]` with exact `series_id` and dated observation history.

Allocation projections supply `cash`, signed instance-owned `positions`,
`margin_call`, and `nav_adjustment`. Cash retains settled instance economics; it is
not account buying power or another instance's capital. `nav_adjustment` is the
signed value of outstanding simulated financing obligations at the account
observation time, using the existing economic-charge journal. It affects research
NAV but never increases spendable cash. A matching broker settlement replaces the
simulated obligation and flows through cash, rather than being charged twice.
The adapter derives previous-close NAV from cash, this adjustment and adjusted
position values. It initializes peak from actual NAV, then carries forward the
high-water mark and callable state. `margin_call` is true when official account
equity is below official maintenance margin; missing required broker facts block
the event.

The host schedules every session open so a margin-call signal is not suppressed by
a weekly-only host schedule. The callable retains responsibility for its original
weekly decision gate. The previous exchange session determines the signal cutoff.

Private imports occur only during a decision inside the existing fresh worker;
discovery does not install private import hooks. Legacy absolute private imports
are resolved inside that worker, not in the host process. Credentials are not
passed to the strategy.

## Independent shadow portfolios

`build_signal_package(runtime="portfolio", ...)` selects the public
`PortfolioSignalStrategy` runtime while retaining the same private source allowlist,
V2 package, event and execution contracts. The default runtime remains `single`.
The private entry is a `SleeveSignal` constructor. Each sleeve's `calculate` call
receives its own adjusted-share holdings, NAV, peak, margin state and checkpoint.
Only the composite's final signed target is converted to real-account orders.

The configuration's `portfolio` mapping contains:

- `variant`, `method`, and ordered `symbols` matching `trade_symbols`;
- ordered `sleeves`, each containing `version`, `signal_parameters` and
  `order_conversion` accepted by the single-strategy contract;
- optional `account_policy` (`ShadowPolicy` fields) and `target_limits`
  (`combine_targets` keyword parameters).

`portfolio_configurations` produces independent expanded/native-pool and
equal/dynamic configurations from these sleeve declarations. Pool selection is a
constructor parameter, not an output filter. Portfolio budget changes weight
signals; they do not transfer cash between independently compounding shadows.

The composite checkpoint owns all shadow accounts and strategy states, latest
valid targets, pending simulated instructions, completed-return history and budget
watermarks. It commits atomically with the V2 decision receipt. Newly completed
sessions settle before the next decision; execution-day returns never enter that
decision's budget. A restart resumes from the saved accounting date, and an
outstanding real receipt is dispatched without recomputing shadow activity.
If downtime crosses an unplanned rebalance, private sessions advance in order and
the latest valid composite target is converted once at the current executable
session. Historical broker orders are not submitted.

The research account policy is separate from official broker admission. Its
opening gross/effective limits and close maintenance rule must not replace the
broker's buying power, quantity rules or margin checks. Shadow fills never submit
broker orders and are not rewritten using actual net inventory or actual fills.

## Frozen models and validation

Train models only offline. Where compatible, reuse the existing causal monthly
Ridge artifact trainer and inference machinery. Freeze the original algorithm and
parameters, retain model knowledge cutoffs, and fail when required coverage is
missing; never silently fit a replacement model in the execution worker.

Validate the original research entry independently before testing the lightweight
entry. Replay identical holdings, NAV, peak, dates and market data through the
installed ZIP and `LoadedStrategy`, comparing signed targets, ordered research
orders and state with original tolerances. Also test nondecision days, forced
margin decisions, restart checkpoints, adjustment conversions and different capital
sizes. Historical snapshot reproduction does not establish point-in-time data
validity, unbiased universe selection, or production promotion eligibility.
