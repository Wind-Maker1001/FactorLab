# Unified strategy management V2

This document defines the public boundary. `FACTORLAB_DECISION_V1` and
`factorlab.demo.evaluate/v1` retain their existing payloads, bindings and validation.
V2 is opt-in; passing a V2 decision to a V1 runtime is an error.

## Opt-in Alpaca trading phases

Alpaca phase scheduling uses a separate policy; omitting it retains regular-session
scheduling, prior-close signal cutoffs and existing event/checkpoint identities.
For example:

```python
schedule = {
    'kind': 'interval', 'interval_seconds': 60,
    'phase_policy': {'version': 'EXH_V1', 'decision_phases': ['OVERNIGHT']},
}
execution = {
    'order_types': ['LIMIT'], 'time_in_force': ['DAY'],
    'shorting': False, 'fractional_quantities': True, 'reduce_only': False,
    'extended_hours': True,
    'fill_phase_policy': {
        'version': 'EXH_V1',
        'allowed_phases': ['OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET'],
    },
}
```

Calendar events `phase_open` and `trading_day_open` use the same explicit phase
policy. `session_open`, `natural_week_open`, and interval schedules without that
policy retain RTH meaning. New events use an `exh-v1` identity namespace.
At a transition between two permitted decision phases, interval scheduling delivers
the preceding phase's final complete bucket until the new phase's first full
bucket closes. It does not extend decision permission into a prohibited phase or
carry a bucket into a different trading date.

`data.phase_feeds` maps phase names to explicitly selected live feeds;
`data.phase_history_feeds` independently selects minute-history sources. Historical
sources cannot be `overnight`. These opt-in mappings do not replace legacy
`data.feed` declarations or grant market-data entitlements. Direct-order decisions
must carry the same `extended_hours` flag as their execution declaration.

Decision eligibility does not constrain an order's subsequent fills. Alpaca's
extended DAY order can remain eligible until 20:00 New York time on its trading
date, including subsequent phases. The initial interface therefore requires the
full four-phase fill envelope; narrower promises are rejected rather than
approximated by non-atomic cancellation. It supports LIMIT DAY through the strategy
interface; this does not imply that other documented broker combinations are
supported by the strategy executor.

A trading date begins at 20:00 on the preceding civil date; Sunday overnight belongs
to Monday when Monday is a trading session. Settlement dates are separate business
dates, not UTC midnight or reconciliation dates. NMS exchange maintenance at
20:00–21:00 does not close Alpaca's ATS-eligible overnight path. Feed coverage and
account/security permission remain independent of calendar availability.

Official rules: [24/5 Trading](https://docs.alpaca.markets/us/docs/245-trading-for-trading-api.md),
[NMS 23/5](https://docs.alpaca.markets/us/docs/nms-exchanges-235-overnight-dec-6-2026-faq.md).

## Identity and authority

A `StrategyBinding` has five required string fields:

```python
market: str       # trading.contracts.Market.value
account_id: str   # opaque configured account identity, never a credential
instance_id: str  # durable instance identity, independent of package/version
allocation_id: str # stable execution-allocation identity, not an amount
strategy_id: str
```

`instance_id` is unique in a deployment database. Market, account and strategy
identity cannot change for a registered instance. A new binding requires a new
instance. Package versions are immutable and may be shared by multiple instances;
execution receipts, state and order ownership may not. Allocation identity is
immutable for an instance; its configured budget may change through the account
owner's allocation mechanism. Multiple instances may trade the same symbol.
Every receipt and order attribution carries instance and allocation identity;
symbol identity alone never establishes ownership. The execution adapter enforces
account policy on opposing exposures, reduce-only constraints and allocation-level
close attribution against the single account ledger. Shared-symbol registration
does not imply permission for internal netting or opposing strategy positions.

The market adapter resolves account identities and checks execution authority.
Neither a package nor a strategy decision grants authority or allocates funds.

## Account capital policy

The common `CapitalPolicy` governs both Binance Demo and Alpaca Paper over the
existing portfolio journal. `configure(..., mode='SHARED_SAME_DIRECTION')` explicitly
enables funded instances to share same-direction inventory. New accounts and old
databases default to `EXCLUSIVE`; omitting `mode` on configuration replay preserves
the persisted mode. Currency, account budget and fee rate remain static. Changing
to exclusive rejects competing owners and unfinished or uncertain orders; it never
selects a surviving instance or reallocates inventory.

Use the public policy boundary instead of inferring policy from database tables:

- `is_configured(account_id)` distinguishes unconfigured legacy execution.
- `mode(account_id)` returns `CapitalPolicyMode`; an unconfigured account raises
  `KeyError`.
- `qualify(spec, binding)` atomically binds the funded instance and claims its
  declared symbols. `ownership(account_id, symbol=None)` returns registered owners
  with instance, allocation and logical-strategy identities.
- `validate_shared_symbol(account_id, strategy_id, symbol)` checks funded binding,
  policy eligibility, current inventory and outstanding opening-order direction.
  Qualification does not import historical inventory; original-journal adoption
  requires the existing explicit migration receipt and reconciliation process.
- `claim(account_id, strategy_id, symbol)`, `release(...)` and
  `transfer_flat_ownership(account_id, from_strategy, to_strategy, symbols)`
  participate in the caller's portfolio write transaction. Release requires flat
  instance inventory and no live or uncertain symbol orders, preserves economic
  history and allocation identity, and does not require other instances to flatten.
  Transfer updates policy admission only; the executor owns inventory/history
  transfer in the same transaction.
- `limits` / `set_limits` govern an instance; `symbol_limit` /
  `set_symbol_limit` query or tighten the aggregate symbol ceiling.
  `validate_orders` checks instance order/position/budget limits, aggregate symbol
  exposure and account exposure before reservation and submission.

A symbol's default aggregate ceiling is the minimum participating instance
position limit, not the sum of allocations. It is persistent: joining can tighten
it, leaving cannot raise it, and an explicit ceiling can only tighten it further.
Fee-inclusive cash reservations remain separate from gross notional exposure.
Confirmed inventory and remaining order quantities count once; matching local and
broker orders are identified by their original client order ID. Pending closing
orders do not release exposure before confirmation, and sharing permits neither
opposing instance inventory nor internal netting. Market-specific admission and
risk guards remain in force.

For derivatives, `risk_snapshot(...).margin_attribution` identifies proportional
instance allocations of official position initial margin, including the allocation
basis, estimated status and any unattributed symbols. These are not official
instance balances. Incomplete margin or funding evidence leaves dependent NAV and
remaining-budget fields unknown; account availability remains the official fact.

## Strategy declaration

`factorlab.strategies.protocol` exports `StrategySpecV2` and `DecisionV2` in
addition to the unchanged V1 classes. The new protocol constant is
`FACTORLAB_DECISION_V2`.

```python
StrategySpecV2(
    strategy_id: str,
    version: str,
    market: str,
    account_id: str,
    symbols: list[str],
    decision_kind: str,
    data: dict,
    schedule: dict,
    state: dict,
    capital: dict,
    execution: dict,
)
```

The declaration describes strategy requirements. `instance_id` is supplied by the
host binding, not baked into reusable strategy source.

- `decision_kind`: `target_weight`, `target_weights`, `target_quantities`,
  `quantity_deltas`, or `orders`.
- `data`: `data_types: list[str]`, `history_limit: int`,
  `historical_observations: bool`. Types are `closed_bar`, `quote`, `order_event`,
  `funding_forecast`, `funding_settlement`, `volatility`.
  Optional `warmup_bars` declares an initial state-building window independently
  of the live `history_limit`; it requires historical observations and closed
  bars. `warmup_batch_bars` defaults to 24 and bounds each historical batch.
  A historical event has `historical: true`: update checkpoint state, but return
  no targets, orders, or cancellations. The runtime rejects execution proposals
  and does not dispatch historical receipts, including after recovery. Observation
  availability remains the actual acquisition time, not the historical bar close.
- `schedule`: exactly one of
  `{"kind": "interval", "interval_seconds": int}` or
  `{"kind": "calendar", "calendar_id": str, "timezone": str, "event": str}`.
  A calendar is resolved by the host; the protocol does not implement calendars.
- `state`: `version: str`, `migration: "reset" | "preserve" | "migrate"`,
  `from_versions: list[str]`. `preserve` requires the same schema version;
  `migrate` requires a declared source version and the migration method below.
  `reset` explicitly starts with an empty state.
- `capital`: `currency: str`, `requested: Decimal`. This is a requirement, not an
  allocation; the adapter decides whether configured capital covers it.
- `execution`: `order_types: list[str]`, `time_in_force: list[str]`,
  `shorting: bool`, `fractional_quantities: bool`, `reduce_only: bool`.
  Adapters reject unsupported requirements before activation.

Empty symbol sets, duplicate symbols, undeclared capabilities, nonfinite Decimal
amounts and invalid scheduling requirements are rejected at the public boundary.
The adapter determines symbol tradability, quantity/price steps, leverage,
notional constraints and market-specific financial eligibility.

## Decision and serialization

```python
DecisionV2(
    kind: str,
    targets: dict[str, Decimal] = {},
    orders: tuple[OrderIntent, ...] = (),
    cancellations: tuple[dict, ...] = (),
    state: dict = {},
)
```

`kind` must match the declaration. Default containers above describe values, not
shared mutable Python defaults.

- `target_weight`: exactly one symbol in `targets`; value in `[0, 1]`.
- `target_weights`: weights for one or more declared symbols. Signed values
  require declared and adapter-approved shorting. Adapter capital/leverage
  constraints apply to the portfolio; this protocol does not assume net exposure
  is the risk budget.
- `target_quantities`: absolute desired signed position quantities.
- `quantity_deltas`: signed changes to current quantities. A delta is applied
  once per durable decision identity, never again on replay.
- An empty `targets` map means no position intent. Omitted symbols are unchanged;
  an explicit zero target flattens that symbol. Zero delta changes nothing.
- `orders`: uses existing `factorlab.trading.contracts.OrderIntent`. No new order
  state machine is introduced. Target modes cannot also emit direct orders.
- Cancellations are `{"symbol": str, "client_order_id": str}` and are available
  in `orders` mode only. The adapter verifies ownership by account and instance;
  cancellation IDs alone never authorize canceling another instance's order.
- All symbol references must belong to the declaration; order market must match
  the binding. Client order IDs and cancellation identities cannot be duplicated
  within a decision.
- `state` is a JSON object, not an account snapshot or trading ledger.

V2 payloads include `protocol: "FACTORLAB_DECISION_V2"`. Decimal values and
OrderIntent use the existing `trading.storage.dumps/decode` wire encoding;
Decimal is never converted to a float. Spec and decision payload helpers build
explicit nested maps, so new strategy dataclasses need not be added to the
trading-core type registry. V1 helpers retain their exact output shape.

## Runtime event

```python
{
    "protocol": "FACTORLAB_DECISION_V2",
    "binding": {"market": ..., "account_id": ..., "instance_id": ...,
                "allocation_id": ..., "strategy_id": ...},
    "event_id": str,
    "event_time": datetime,       # UTC, causal decision time
    "data_type": str,
    "symbols": {
        symbol: {
            "watermark": str,
            "observations": {
                data_type: {"observed_at": datetime, "effective_at": datetime,
                            "source": str, "payload": dict}
            },
            "history": {data_type: list[dict]},
        }
    },
    "account": dict,
    "allocation": dict,
}
```

Each history entry uses the same observation shape. Closed-bar payloads use the
existing bar field names; actual funding settlements use existing FundingEvent
fields. Forecast funding and settled funding are distinct data types, never a
single overwritten rate. Volatility payloads identify their estimator and
window. `observed_at` must not be later than decision time; future `effective_at`
is allowed for forecasts, not evidence of a realized settlement. A host supplies
only information causally available at event time.

An optional `context` data object carries adapter-specific projections such as
`context.native_v69`. It uses the same typed JSON boundary, participates in the
input identity, and cannot carry host objects, stores, callbacks or credentials.

The host supplies read-only account/allocation projections, with no controller,
store, transport, credentials or trading callback. An event can update a subset
of symbols; unchanged observations retain explicit watermarks. Durable decision
identity is `(instance_id, package_id, event_id)`; conflicting content under the
same identity is rejected, not silently reused.

## Strategy lifecycle

```python
class UnifiedStrategyV2(Protocol):
    def describe(self) -> StrategySpecV2: ...
    def decide(self, event: dict, state: dict) -> DecisionV2: ...
    def migrate_state(self, state: dict, from_version: str) -> dict: ...
```

`migrate_state` is required only for `migration="migrate"`. All three operations
run through the existing isolated loader/worker. A migration receipt binds the
instance, switch, source/target package, schema versions and input state. The
result is committed once and reused across recovery; switching away and back
creates a new switch and does not reuse an older source state.

## Reusable mathematical decisions

Strategy reuse does not make a target independent of account state. A shared
mathematical decision consumes causal market features and the calling allocation's
holdings; it returns target weights without moving cash, placing orders or
acknowledging fills. Entry/stay bands, new-position confirmation and defensive
entry sizing must be evaluated separately when allocations have different fills.
Only features with identical universe, omission, adjustment, benchmark and model
maturity semantics may be shared across those evaluations.

The native V69/V179/V182 classes remain the strategy entry points. Their ordered
float64 mathematical primitives are also used by Python research simulation.
Compiled account backends implement the same declared predicates, caps and
reduction order independently and are checked against complete target/account
traces. A compiled backend is not an alternative strategy registration or an
execution authority. Its independent implementation is retained to avoid Python
callbacks inside the account loop.

For a new strategy, the minimum research boundary is causal feature input,
explicit allocation-held state and target output. The existing provider/planner
owns timing and conversion to orders; deployment still implements the existing
`describe`/`decide` protocol and declares its state and execution requirements.
There is no additional strategy lifecycle interface.

Portfolio construction must identify whether its state means previous requested
targets or actual executed holdings. Neutrality, gross budget, cash reserve and
turnover constraints are financial policies, not interchangeable normalizations.
A frozen research policy remains a separate reference when repaired eligibility
or neutrality would change the original economic experiment.

## Packages

Public module: `factorlab.strategies.package`.

Existing package build/install/load behavior is extracted, not reimplemented.
Schema 1 identities remain unchanged. Schema 2 requires:

```python
schema_version = 2
interface = "FACTORLAB_DECISION_V2"
strategy_id: str
strategy_version: str
market: str
account_id: str
symbols: list[str]
requirements: dict  # data, schedule, state, capital, execution as above
execution_mode: str # decision_kind
```

Existing `code_commit`, `entrypoint`, `files`, `configuration`, `dependencies`,
`evidence`, `migration`, and `package_id` retain their meanings. Top-level
`migration` remains the position-draining policy (`wait_flat` or `reduce_only`),
not JSON state migration. A V2 package does not carry the old singular `symbol`
or Demo-only `environment`; its adapter validates the market/account binding.
Package ID covers the full manifest except `package_id` itself. In manifest JSON,
`requirements.capital.requested` is a decimal string; `manifest_spec` reconstructs
its Decimal value. JSON state remains ordinary JSON. Runtime spec/decision
payloads use the existing typed Decimal wire encoding.

Public functions retain `build_package(source, manifest, destination)`,
`install_package(archive, releases)`, `load_package(path)` and
`validate_manifest(manifest)`. Each accepts keyword-only `qualify=None` for a
market qualification callback after structural validation. Qualification never
changes the manifest or content identity.

The Binance `strategy_package` module retains old imports/signatures and applies
Binance qualification. Public loader code imports the public package module,
not Binance code. Legacy Demo qualification remains unchanged; qualification of
V2 dynamic symbols is supplied by the Binance symbol registry adapter.

## Deployment and execution adapters

Public module: `factorlab.strategies.deployment`, extending the existing store and
controller. Existing Binance imports remain compatibility exports.

```python
DeploymentStore(path)  # legacy-compatible default view
store.register_instance(binding: dict, *, fallback_package_id: str | None = None)
store.for_instance(instance_id: str) -> DeploymentStore  # caller closes the view
store.instances() -> list[dict]
store.register_package(manifest) -> None

# All methods below act only on the selected instance.
view.snapshot() -> dict
view.pending() -> dict | None
view.summary() -> dict
view.request(manifest, candidate, *, mode="hot", boot="unknown") -> int
view.rollback(reason, *, expected=None, expected_active=None)
view.record_order(client_id, package_id, event_id, *, reduce_only=False)
view.order(client_id) -> dict | None
view.commit_decision(package_id, event_id, input_identity, decision,
                     *, event, expected_checkpoint, expected_watermark=...) -> dict
view.activation_callback() -> dict | None
view.checkpoint() -> dict
view.deployment_id_for(package_id, prefix) -> str

DeploymentController(view, adapter, *, load_strategy=None).step() -> dict
InstanceDecisionRuntime(strategy, view, adapter, *, allocation).decide(event) -> dict
InstanceDecisionRuntime(strategy, view, adapter, *, allocation).recover() -> None
```

`register_instance` is idempotent only for identical binding and fallback.
New instances start with `active=stable=previous=None` until first activation;
only the legacy default starts with `legacy-grid`. A failure without a previous
or configured fallback package leaves the instance inactive/blocked, never
activates an unrelated legacy strategy.

`InstanceDecisionRuntime` is exported from `factorlab.strategies.decision_runtime`.
It persists a decision before dispatch, advances its checkpoint atomically, and
recovers unacknowledged receipts before accepting another event. A receipt contains
`binding`, `package_id`, `event_id`, `input_identity`, `event`, and `decision`.
`decision` is the versioned payload map, with Decimal targets and existing
OrderIntent objects reconstructed by the shared wire decoder. The decision key is
`(binding.instance_id, package_id, event_id)`; `input_identity` binds the complete
event, not just prices. The executor returns normally only after every child
intent is durably owned by the existing execution core. This acknowledges intent
acceptance, not order completion or fill confirmation. Uncertain and nonterminal
orders remain with that core and block deployment through reconciliation. If
child intent persistence is incomplete, the executor raises; recovery reuses the
same receipt and stable child IDs. An unfinished dispatch must recover before a switch or
rollback is requested. The commit transaction rejects a new event while an earlier
receipt remains unacknowledged. Runtime commits bind both the checkpoint's typed
content and its watermark, including decisions that leave state unchanged. Event
identities ignore mapping insertion order while retaining value types. Schema 3
transactionally upgrades existing V2 receipt identities from their retained typed
events, updating both the identity column and receipt payload without changing
decision keys or dispatch acknowledgements. V1 identities remain unchanged.
`record_order` rejects a client ID already attributed to another registered
instance in the same market/account; different accounts have separate namespaces.
`load_strategy(package_id)` is required for nonlegacy deployment controllers and
returns an isolated `LoadedStrategy` for state migration.

### Native deployment adoption

`view.adopt_existing(manifest, checkpoint, watermark, evidence, *, verify)` adopts
an unchanged existing native runtime without a switch or position drain. It is
restricted to a pristine registered V2 instance. The required host verifier is
called as `verify(manifest, binding, checkpoint, watermark, evidence)` and raises
if native code, account journal, frozen checkpoint or watermark do not match.
Evidence is ordinary JSON and requires `journal_id` and a 64-character lowercase
`source_code_sha256`; adapters may add original plan/snapshot identities. The
verifier must validate these against host-owned records, not trust the strings.

Adoption and the complete request identity are committed atomically. Exact
redelivery returns current state without rewinding a checkpoint or rerunning
verification; changed requests are rejected. A later real version change still
requires the normal switch saga. The API does not create an account ledger,
change order IDs, cancel outstanding orders or allocate capital.

The adapter preserves the existing `boot_id`, `quiesce`, `reconcile`, `watermark`,
`cancel`, `reduce`, `prepare`, `activated` boundary. Every adapter is bound to a
single instance, and its reconciliation view includes only that instance's
orders and owned allocations. An unresolved account-wide inconsistency may
block execution; it does not reassign order ownership. Shared account funds,
net positions, reservations and risk stay with the existing account execution
owner. Quiescing an instance cannot pause the account or another instance.

Activation commits the active version and a durable `activated(version)` callback
receipt together. The callback must be idempotent across retries and crashes.
Controller steps acquire a nonblocking OS lock per database/instance before reading
switch or callback state, holding it through host side effects and acknowledgement.
A competing step returns the current snapshot without invoking the adapter; other
instances remain independent. Process exit releases the lock. Host callbacks must
not synchronously wait for a competing controller step to make progress.
A failed callback retains its exception class in `activation_callback()['reason']`;
the next controller step retries it, including after restart. Until acknowledgement,
new decisions, switches and rollbacks are blocked. The switch's terminal status
records the committed version change, not completion of the host callback.

A separate decision execution interface consumes the persisted receipt:

```python
class DecisionExecutionAdapter(Protocol):
    def qualify(self, spec, binding, allocation) -> None: ...
    def execute(self, receipt: dict) -> None: ...
```

The adapter uses the existing controller and journal to give a receipt's intents
stable IDs. `execute` must be restartable: a partially executed multi-symbol
decision resumes outstanding intents, not a second whole portfolio delta.
The public layer does not create additional Session/Gateway/account owners.

## Database compatibility

The original `deployment`, `switches`, `switch_events`, `strategy_orders`,
`decisions`, and `deployment_bindings` SQL layouts are preserved for the legacy
view because existing release code issues positional INSERTs and `id=1`
updates directly. Nonlegacy instance state uses instance-keyed companion tables
in the same database and the same controller/store code path; this is not a
second saga implementation. Shared packages retain content-addressed identity.

Migration records the legacy instance and schema version transactionally without
rewriting its state, orders, switch IDs or deployment bindings. New companion
keys and the pending-switch unique index are instance-scoped. Restarting a
migration cannot create duplicate default instances or discard history. Public
nonlegacy consumers use methods, not SQL against legacy tables.

## Research package handoff and local execution

`factorlab_research.funding_carry.package.build_research_package` in FactorLab-Research converts an
explicitly supported frozen research identity into this existing package format.
The Funding Carry adapter uses `target_weights`, declares shorting, and keeps
causal warm-up in its versioned JSON state. Construction verifies original
configuration and artifact receipts; it neither grants allocation rights nor
routes a promotion. See [the research workflow](RESEARCH_WORKFLOW.md#frozen-research-to-a-v2-strategy-package)
for the build/install command.

A signal-only Shadow calls the installed strategy through the same Worker and
persists its event, input identity and returned state without an execution
adapter. `factorlab.trading.paper_strategy_execution.PaperStrategyExecution`
can instead consume `InstanceDecisionRuntime` receipts on a dedicated local
PaperBroker account. The host supplies its immutable binding, quantity steps,
capital cap and simulated quote callback. Receipt/fill persistence is atomic;
missing targets preserve inventory, explicit zeros close it, and no terminal
liquidation is inferred.

This local model is `injected_quote_full_fill`. It is not the research engine's
fee/slippage/capacity/reserve model and is not an official exchange fill. Keep
its execution results separate from frozen research returns. Confirmed
`FundingEvent` accounting is also separate from settlement observations used by
the signal.

Binance's existing V2 Demo execution adapter rejects shorting under its
cash-funded PortfolioExecutor. A signed declaration passing the protocol does
not override that capability check. Alpaca account/asset shorting checks likewise
remain authoritative; equity financing is not perpetual funding. Software
validation and an experimental Shadow do not confer financial qualification.

## Champion routing

V2 promotion schema: `FACTORLAB_CHAMPION_PROMOTION_V2`.

```python
{
    "schema": "FACTORLAB_CHAMPION_PROMOTION_V2",
    "binding": StrategyBinding,
    "selection_id": str,
    "decision": "PROMOTE",
    "qualified": True,
    "strictly_better": True,
    "expected_active": str | None,
    "package_id": str,
    "evidence": dict,
}
```

`factorlab.strategies.promotion.route_promotion(store, promotion, manifest,
mode="hot", boot="unknown")` requests a switch and returns its ID; `mode` and
`boot` are keyword-only arguments. This router resolves exactly one instance and rejects binding, package,
evidence or active-baseline mismatches. Deduplication is instance-scoped. Market
adapters validate native selection evidence and execution eligibility before
creating this envelope. Existing V1 Binance selection adaptation stays intact.
