"""Restore registered Demo instances inside the existing account supervisor."""
from contextlib import closing
from decimal import Decimal
from dataclasses import replace
import json
from pathlib import Path
from uuid import uuid4

from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.deployment import DeploymentController
from factorlab.strategies.events import StrategyInputUnavailable
from factorlab.strategies.loader import LoadedStrategy, StrategyPackageError, StrategyWorkerError
from factorlab.strategies.model import ModelNotEffective
from factorlab.strategies.reference_data import reference_context
from factorlab.trading import Market
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import decode
from .demo_market_feed import INTERVALS, SOURCE
from .demo_instance_capability import DemoInstanceCapability
from .demo_instance_owner import DemoInstanceOwner
from .demo_runtime import durable_control_state, portfolio_path
from .protocol import SafetyBlocked


class DemoInstanceHost:
    def __init__(self, session, runtime, registry, releases, directory, stack, control):
        self.session, self.runtime, self.registry = session, runtime, registry
        self.releases, self.stack, self.control = Path(releases), stack, control
        self.boot_id = uuid4().hex
        self.controllers, self.adapters = {}, {}
        self.instance_status = {}
        self._completed_bar_field_scans = {}
        path = portfolio_path(directory)
        from .demo_legacy_migration import account_history_source, start_account_history
        if not path.is_file() and account_history_source(session) is None:
            raise SafetyBlocked('existing account portfolio capital journal required')
        capital = stack.enter_context(closing(PortfolioStore(path)))
        self.owner = DemoInstanceOwner.open(session, capital,
            capability=DemoInstanceCapability(session, runtime, dispatch_gate=self.dispatch_gate))
        from factorlab.strategies.confirmation_replay import ConfirmationReplayIndex
        self.confirmations = ConfirmationReplayIndex(session.controller.store)
        from .demo_fresh_capital import source
        self.fresh_capital = source(session, capital)
        if self.fresh_capital is None:
            start_account_history(session, self.owner.execution.executor)
        else:
            from .demo_fresh_capital import SOURCE_KEY
            from factorlab.trading.control import RiskLimits
            session.controller.store.record_metadata(SOURCE_KEY, self.fresh_capital)
            self.owner.execution.executor.adapter.funding_since = self.fresh_capital['observed_at']
            session.controller.limits = RiskLimits(**self.fresh_capital['declaration']['risk_limits'])
        from .demo_strategy_context import DemoStrategyContext
        self.context = DemoStrategyContext(self.owner.execution.store)
        self.owner.execution.store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_inputs ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, event_id TEXT NOT NULL, '
            'payload TEXT NOT NULL, PRIMARY KEY(instance_id,package_id,event_id))')
        self.owner.execution.store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_bars ('
            'symbol TEXT NOT NULL, interval_seconds INTEGER NOT NULL, closed_at TEXT NOT NULL, '
            'payload TEXT NOT NULL, PRIMARY KEY(symbol,interval_seconds,closed_at))')
        self.owner.execution.store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_bar_revisions ('
            'symbol TEXT NOT NULL, interval_seconds INTEGER NOT NULL, closed_at TEXT NOT NULL, '
            'revision_id TEXT NOT NULL, payload TEXT NOT NULL, '
            'PRIMARY KEY(symbol,interval_seconds,closed_at,revision_id))')
        self.owner.execution.store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_order_cursors ('
            'instance_id TEXT NOT NULL, package_id TEXT NOT NULL, cursor INTEGER NOT NULL, '
            'PRIMARY KEY(instance_id,package_id))')
        self.owner.execution.store.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_confirmation_cursors ('
            'account_id TEXT PRIMARY KEY, cursor INTEGER NOT NULL)')
        from .demo_history_warmup import DemoHistoryWarmup
        self.warmup = DemoHistoryWarmup(self)
        self.refresh()

    def _bar_history(self, symbol, bar, limit, *, require_full=False):
        rows = self.owner.execution.store.db.execute(
            'SELECT payload FROM demo_instance_bars WHERE symbol=? AND interval_seconds=? AND closed_at<=? '
            'ORDER BY closed_at DESC LIMIT ?',
            (symbol, bar.interval_seconds, bar.closed_at.isoformat(), limit)).fetchall()
        history = [decode(json.loads(row[0])) for row in reversed(rows)]
        if (not history or history[-1]['closed_at'] != bar.closed_at
                or require_full and len(history) != limit
                or any(previous['closed_at'] != current['opened_at']
                       for previous, current in zip(history, history[1:]))):
            return []
        return history

    def _references(self, declarations, bar, *, at=None, historical=False):
        from factorlab.strategies.events import ReferenceUnavailable

        result = {}
        for symbol, kinds in declarations.items():
            histories = {}
            for kind, requirement in kinds.items():
                limit = requirement['history_limit']
                if kind == 'closed_bar':
                    bars = self._bar_history(symbol, bar, limit, require_full=True)
                    history = [dict(observed_at=value.get('available_at') or value['closed_at'], effective_at=value['closed_at'],
                                    source=SOURCE, payload=dict(value, price_basis='raw'))
                               for value in bars]
                else:
                    options = {}
                    if historical:
                        cutoff = 'forecast_through' if kind == 'funding_forecast' else 'effective_through'
                        options[cutoff] = bar.closed_at
                    history = [value for _, value in self.context.history(
                        symbol, kind, at=at or bar.closed_at, history_limit=limit,
                        source=requirement['source'], **options)]
                if len(history) != limit:
                    raise ReferenceUnavailable(f'INCOMPLETE_REFERENCE:{symbol}:{kind}')
                histories[kind] = history
            result[symbol] = reference_context(histories)
        return result

    def _allocation(self, binding, spec):
        store = self.owner.execution.executor.store
        account, owner = binding['account_id'], binding['instance_id']
        allocation = store.allocation(account, owner)
        fields = spec.data.get('allocation_fields', ())
        if 'currency' in fields:
            allocation['currency'] = 'USDT'
        if 'cash' in fields:
            allocation['cash'] = store.cash(account, owner)
        if 'positions' in fields:
            allocation['positions'] = store.holdings(account, owner)
        return allocation

    def freeze_bar(self, bar, *, transactional=True):
        """Replay the first observation; retain later economic revisions separately."""
        from dataclasses import asdict
        from factorlab.trading.strategy import ClosedBar
        from factorlab.trading.storage import dumps
        from factorlab.trading.realtime import identity
        if not bar.complete or bar.source != SOURCE or bar.closed_at > self.session._now():
            raise SafetyBlocked('confirmed causal Demo bar required')
        store = self.owner.execution.store
        key = (bar.symbol, bar.interval_seconds, bar.closed_at.isoformat())
        payload = asdict(bar)
        from contextlib import nullcontext
        with store.transaction() if transactional else nullcontext():
            row = store.db.execute('SELECT payload FROM demo_instance_bars '
                'WHERE symbol=? AND interval_seconds=? AND closed_at=?', key).fetchone()
            if row is None:
                store.db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)', (*key, dumps(payload)))
                self._completed_bar_field_scans.pop((bar.symbol, bar.interval_seconds), None)
                return bar
            original = ClosedBar(**decode(json.loads(row[0])))
            saved = asdict(original)
            if not bar.same_market_data(original):
                economics = {name: value for name, value in payload.items()
                             if name not in {'available_at', 'received_at', 'acquisition_channel'}}
                evidence = dict(original=saved, revision=payload,
                                observed_at=bar.received_at or self.session._now())
                store.db.execute('INSERT OR IGNORE INTO demo_instance_bar_revisions VALUES(?,?,?,?,?)',
                    (*key, identity(economics), dumps(evidence)))
                return original
            enriched = dict(saved)
            for field in ('quote_volume', 'exchange_closed_at', 'available_at', 'received_at'):
                if enriched[field] is None:
                    enriched[field] = payload[field]
            if enriched != saved:
                store.db.execute('UPDATE demo_instance_bars SET payload=? '
                    'WHERE symbol=? AND interval_seconds=? AND closed_at=?', (dumps(enriched), *key))
                self._completed_bar_field_scans.pop((bar.symbol, bar.interval_seconds), None)
            return ClosedBar(**enriched)

    def closed_bar(self, bar, *, historical=False, replay_acknowledged=True):
        from datetime import timedelta
        from factorlab.strategies.protocol import V2
        from factorlab.trading.realtime import identity
        if self.control.desired() != 'RUNNING' or durable_control_state(self.runtime) is not None:
            return {}
        bar = self.freeze_bar(bar)
        store = self.owner.execution.store
        mark = bar.closed_at.isoformat()
        results = {}
        if historical or self.session._now() - bar.closed_at >= timedelta(seconds=bar.interval_seconds):
            return results
        for instance_id, (runtime, _) in tuple(self.owner.instances.items()):
            spec = runtime.strategy.spec
            if spec.data.get('warmup_bars', 0) and not self.warmup.ready(instance_id, runtime):
                continue
            references = spec.data.get('references', {})
            reference_bar = 'closed_bar' in references.get(bar.symbol, {})
            if (bar.symbol not in spec.symbols and not reference_bar
                    or 'closed_bar' not in spec.data['data_types']
                    or spec.schedule['kind'] != 'interval'
                    or spec.schedule['interval_seconds'] != bar.interval_seconds):
                continue
            event_id = 'bar:' + identity((bar.interval_seconds, mark, sorted(spec.symbols)))
            if (not replay_acknowledged
                    and self.instance_status.get(instance_id, {}).get('state') == 'RUNNING'
                    and runtime.store.db.execute(
                    'SELECT 1 FROM instance_dispatches WHERE instance_id=? AND version=? AND watermark=?',
                    (instance_id, runtime.package_id, event_id)).fetchone() is not None):
                if spec.data.get('warmup_bars', 0):
                    self.warmup.acknowledge_live(instance_id, runtime, bar.closed_at)
                continue
            frozen = store.db.execute('SELECT payload FROM demo_instance_inputs '
                'WHERE instance_id=? AND package_id=? AND event_id=?',
                (instance_id, runtime.package_id, event_id)).fetchone()
            if frozen is not None:
                results[instance_id] = self.deliver(instance_id, decode(json.loads(frozen[0])))
                if results[instance_id] is not None and spec.data.get('warmup_bars', 0):
                    self.warmup.acknowledge_live(instance_id, runtime, bar.closed_at)
                continue
            symbols = {}
            for symbol in spec.symbols:
                history = self._bar_history(symbol, bar, spec.data['history_limit'],
                                            require_full=bool(references or runtime.strategy.binding.get('model')))
                if not history:
                    break
                observations = [dict(observed_at=value.get('available_at') or value['closed_at'], effective_at=value['closed_at'],
                    source=SOURCE, payload=value) for value in history]
                symbols[symbol] = dict(watermark=mark, observations={'closed_bar': observations[-1]},
                    history={'closed_bar': observations})
            if len(symbols) != len(spec.symbols):
                continue
            event_time = self.session._now()
            try:
                reference_inputs = self._references(references, bar, at=event_time)
            except StrategyInputUnavailable as error:
                self.instance_status[instance_id] = dict(state='WAITING_DATA', reason=str(error))
                continue
            declared = set(spec.data['data_types']) - {'closed_bar'}
            supplemental = self.context.symbols(spec.symbols, at=event_time,
                history_limit=spec.data['history_limit'], data_types=declared)
            for symbol, context in symbols.items():
                extra = supplemental[symbol]
                context['observations'].update(extra['observations'])
                context['history'].update(extra['history'])
                if len(context['history']) > 1:
                    context['watermark'] = identity(context['history'])
            binding = runtime.store.binding()
            event = dict(protocol=V2, binding=binding,
                event_id=event_id,
                event_time=event_time, data_type='closed_bar', symbols=symbols,
                account=self.session.status(), allocation=self._allocation(binding, spec))
            if spec.decision_kind in {'target_weight', 'target_weights'}:
                event['valid_until'] = bar.closed_at + timedelta(seconds=bar.interval_seconds)
            if references:
                event['references'] = reference_inputs
            if spec.decision_kind == 'orders':
                from .demo_grid_context import grid_context
                context = grid_context(self, runtime)
                if context is None:
                    continue
                event['context'] = context
            results[instance_id] = self.deliver(instance_id, event)
            if results[instance_id] is not None and spec.data.get('warmup_bars', 0):
                self.warmup.acknowledge_live(instance_id, runtime, bar.closed_at)
        return results

    def deliver(self, instance_id, event):
        """Freeze a causal input before strategy execution; retries retain its projections."""
        from factorlab.strategies.events import validate_event
        from factorlab.trading.storage import dumps
        from factorlab.trading.realtime import PersistenceConflict
        self.dispatch_gate(event['binding'])
        admitted = (self.owner.before_decision(instance_id, historical=True)
                    if event.get('historical', False) else self.owner.before_decision(instance_id))
        if not admitted:
            return None
        runtime, _ = self.owner.instances[instance_id]
        try:
            validate_event(event, runtime.strategy.spec)
        except StrategyInputUnavailable as error:
            self.instance_status[instance_id] = dict(state='WAITING_DATA', reason=str(error))
            return None
        if event['binding'] != runtime.store.binding():
            raise SafetyBlocked('event routed to another instance binding')
        if event['event_time'] > self.session._now():
            raise SafetyBlocked('future instance event')
        store = self.owner.execution.store
        key = (instance_id, runtime.package_id, event['event_id'])
        with store.transaction():
            row = store.db.execute('SELECT payload FROM demo_instance_inputs '
                'WHERE instance_id=? AND package_id=? AND event_id=?', key).fetchone()
            if row is None:
                store.db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)', (*key, dumps(event)))
            else:
                saved = decode(json.loads(row[0]))
                source = lambda value: {k: v for k, v in value.items() if k not in {'account', 'allocation'}}
                if source(saved) != source(event):
                    raise PersistenceConflict('instance market input identity changed')
                event = saved
        for raw, in store.db.execute('SELECT payload FROM demo_instance_outbox WHERE completed=0'):
            receipt = decode(json.loads(raw))['receipt']
            if (receipt['binding']['instance_id'] == instance_id
                    and (receipt['package_id'], receipt['event_id']) != (runtime.package_id, event['event_id'])
                    and (runtime.strategy.spec.decision_kind != 'orders' or receipt['decision']['kind'] != 'orders')):
                from factorlab.strategies.identity import content_identity
                return runtime.store.decision(runtime.package_id, event['event_id'], content_identity(event))
        try:
            replay = (self.confirmations.replay_of(runtime.store, runtime.package_id, event)
                      if runtime.strategy.spec.decision_kind == 'orders' else None)
            result = runtime.decide(event, replay_of=replay) if replay is not None else runtime.decide(event)
        except (StrategyInputUnavailable, ModelNotEffective) as error:
            self.instance_status[instance_id] = dict(state='WAITING_DATA', reason=str(error))
            return None
        except StrategyWorkerError as error:
            self.instance_status[instance_id] = dict(state='STRATEGY_FAILED', reason=type(error).__name__)
            return None
        self.instance_status[instance_id] = dict(state='RUNNING')
        return result

    @staticmethod
    def registered(registry, account_id):
        return [row for row in registry.instances() if row['binding'] is not None
                and row['binding']['market'] == Market.BINANCE_USDM.value
                and row['binding']['account_id'] == account_id]

    def dispatch_gate(self, binding):
        if durable_control_state(self.runtime) is not None or self.control.desired() != 'RUNNING':
            raise SafetyBlocked('account execution is not running')

    def load(self, view, version):
        manifest = view.manifest(version)
        options = {'demo_validation': True} if manifest.get('validation_scope') == 'DEMO_ONLY' else {}
        return LoadedStrategy.from_strategy_package(self.releases / version,
            manifest=manifest, trusted=True, **options)

    def refresh(self):
        store = self.owner.execution.executor.store
        account = self.session.adapter.account_id
        amounts = [store.allocation(account, owner)['capital'] for owner, in store.db.execute(
            'SELECT strategy FROM portfolio_allocations WHERE account=?', (account,))]
        total = sum(amounts, Decimal(0))
        if self.fresh_capital is not None:
            budget, = store.db.execute('SELECT budget FROM capital_accounts WHERE account=?',
                                       (account,)).fetchone()
            if total > Decimal(budget):
                raise SafetyBlocked('funded instances exceed authorized account capital')
        else:
            if total > Decimal(27):
                raise SafetyBlocked('funded instances exceed original 7/20 USDT account capital')
            if amounts:
                limits = self.session.controller.limits
                self.session.controller.limits = replace(limits, max_order_notional=max(amounts),
                    max_instrument_exposure=total, account_budget=total)
        if amounts:
            self.session.shared_account = True
        for row in self.registered(self.registry, self.session.adapter.account_id):
            instance_id = row['instance_id']
            if instance_id in self.controllers or store.capital_balance(account, instance_id)[3]:
                continue
            view = self.stack.enter_context(closing(self.registry.for_instance(instance_id)))
            adapter = DemoInstanceDeployment(self, view)
            controller = DeploymentController(view, adapter,
                load_strategy=lambda version, view=view: self.load(view, version))
            adapter.controller = controller
            self.controllers[instance_id], self.adapters[instance_id] = controller, adapter
            active = view.snapshot()['active']
            if active is not None and view.pending() is None:
                try:
                    adapter.prepare(active)
                except StrategyPackageError as error:
                    self.instance_status[instance_id] = dict(state='PACKAGE_UNAVAILABLE',
                                                             reason=type(error).__name__)
                    if (view.snapshot()['previous'] is not None
                            and view.pending() is None and view.activation_callback() is None
                            and not view.outstanding(active)):
                        view.rollback('PACKAGE_UNAVAILABLE', expected_active=active)
                else:
                    self.install(adapter)

    def install(self, adapter):
        runtime = adapter.decision_runtime
        instance_id = adapter.view.instance_id
        if instance_id in self.owner.instances:
            self.owner.instances[instance_id] = runtime, adapter.controller
        else:
            self.owner.attach(runtime, adapter.controller)
        self.instance_status[instance_id] = dict(state='READY')

    def collect_order_events(self):
        """Deliver original confirmations only to their persisted instance owner."""
        from dataclasses import asdict
        from factorlab.trading.contracts import OrderEvent
        from factorlab.trading.storage import dumps
        from factorlab.strategies.protocol import V2
        from factorlab.trading.realtime import identity
        if self.control.desired() != 'RUNNING' or durable_control_state(self.runtime) is not None:
            return
        store = self.owner.execution.store
        self._collect_local_rejections()
        for instance_id, (runtime, _) in tuple(self.owner.instances.items()):
            if 'order_event' not in runtime.strategy.spec.data['data_types']:
                continue
            binding = runtime.store.binding()
            key = instance_id, runtime.package_id
            saved = store.db.execute('SELECT cursor FROM demo_instance_order_cursors '
                'WHERE instance_id=? AND package_id=?', key).fetchone()
            cursor = 0 if saved is None else saved[0]
            native_clients = None
            if runtime.strategy.spec.decision_kind == 'orders':
                from .demo_grid_context import native_orders
                native_clients = set(native_orders(store, binding, runtime.package_id).values())
            rows = store.db.execute('SELECT rowid,payload FROM events WHERE rowid>? ORDER BY rowid',
                                    (cursor,)).fetchall()
            for position, raw in rows:
                report = decode(json.loads(raw))
                if isinstance(report, OrderEvent):
                    owner = self.owner.execution.owners.owner(report.client_order_id)
                    if (owner is not None and owner[:2] == (instance_id, binding['allocation_id'])
                            and (native_clients is None or report.client_order_id in native_clients)):
                        symbol = owner[2]
                        event_id = 'order:' + identity(report.event_id)
                        frozen = store.db.execute('SELECT payload FROM demo_instance_inputs '
                            'WHERE instance_id=? AND package_id=? AND event_id=?', (*key, event_id)).fetchone()
                        if frozen is None:
                            at = self.session._now()
                            observation = dict(observed_at=at, effective_at=report.event_time,
                                source=report.source, payload=decode(json.loads(dumps(asdict(report)))))
                            event = dict(protocol=V2, binding=binding, event_id=event_id,
                                event_time=at, data_type='order_event',
                                symbols={symbol: dict(watermark=report.event_id,
                                    observations={'order_event': observation}, history={})},
                                account=self.session.status(), allocation=self._allocation(binding, runtime.strategy.spec))
                            if runtime.strategy.spec.decision_kind == 'orders':
                                from .demo_grid_context import grid_context
                                context = grid_context(self, runtime)
                                if context is None:
                                    break
                                event['context'] = context
                        else:
                            event = decode(json.loads(frozen[0]))
                        if self.deliver(instance_id, event) is None:
                            break
                store.db.execute('INSERT INTO demo_instance_order_cursors VALUES(?,?,?) '
                    'ON CONFLICT(instance_id,package_id) DO UPDATE SET cursor=excluded.cursor',
                    (*key, position))

    def _collect_local_rejections(self):
        store = self.owner.execution.store
        capital = self.owner.execution.executor.store
        account = self.session.adapter.account_id
        saved = store.db.execute('SELECT cursor FROM demo_instance_confirmation_cursors '
                                 'WHERE account_id=?', (account,)).fetchone()
        cursor = 0 if saved is None else saved[0]
        rows = capital.db.execute('SELECT rowid,payload FROM portfolio_confirmations '
                                  'WHERE account=? AND rowid>? ORDER BY rowid', (account, cursor)).fetchall()
        with store.transaction():
            for position, raw in rows:
                report = decode(json.loads(raw))
                if (report.event_id.startswith('portfolio-risk-rejection:')
                        and self.owner.execution.owners.owner(report.client_order_id) is not None):
                    store.record_metadata(report.event_id, report)
                store.db.execute('INSERT INTO demo_instance_confirmation_cursors VALUES(?,?) '
                    'ON CONFLICT(account_id) DO UPDATE SET cursor=excluded.cursor', (account, position))

    def collect_funding(self):
        from datetime import datetime, timezone
        from factorlab.errors import DataQualityError
        from .demo_market_feed import FeedPaused
        from .protocol import ExchangeError

        sources = self.owner.market_sources
        if sources is None:
            return
        funding_kinds = {'funding_settlement', 'funding_forecast'}
        traded, references, settlement_limits, warmup_starts, warmup_ends = {}, {}, {}, {}, {}
        now_ms = int(self.session._now().timestamp() * 1000)
        for instance_id, (runtime, _) in self.owner.instances.items():
            spec = runtime.strategy.spec
            declared = funding_kinds.intersection(spec.data['data_types'])
            if spec.data.get('warmup_bars', 0):
                width_ms = spec.schedule['interval_seconds'] * 1000
                start_ms = max(0, now_ms // width_ms * width_ms
                               - spec.data['warmup_bars'] * width_ms)
                pending = self.owner.execution.store.db.execute(
                    'SELECT cursor_at FROM demo_history_warmup '
                    'WHERE instance_id=? AND package_id=?',
                    (instance_id, runtime.package_id)).fetchone()
                if pending is not None:
                    from datetime import datetime
                    cursor_ms = round(datetime.fromisoformat(pending[0]).timestamp() * 1000)
                    start_ms = min(start_ms, cursor_ms)
                for symbol in set(spec.symbols) | set(spec.data.get('references', {})):
                    warmup_starts[symbol] = min(warmup_starts.get(symbol, start_ms), start_ms)
                    end_ms = now_ms // width_ms * width_ms
                    warmup_ends[symbol] = max(warmup_ends.get(symbol, end_ms), end_ms)
            if declared:
                for symbol in spec.symbols:
                    traded.setdefault(symbol, set()).update(declared)
            for symbol, streams in spec.data.get('references', {}).items():
                declared = funding_kinds.intersection(streams)
                if declared:
                    references.setdefault(symbol, set()).update(declared)
                if 'funding_settlement' in declared:
                    settlement_limits[symbol] = max(settlement_limits.get(symbol, 0),
                        streams['funding_settlement']['history_limit'])
        store = self.owner.execution.store
        for symbol in sorted(traded.keys() | references.keys()):
            rows = store.db.execute('SELECT payload FROM demo_strategy_observations '
                "WHERE symbol=? AND kind='funding_settlement'", (symbol,))
            latest = max((decode(json.loads(raw))['effective_at'] for raw, in rows), default=None)
            after = None if latest is None else round(latest.timestamp() * 1000) + 1
            required_start = warmup_starts.get(symbol)
            required_kinds = references.get(symbol, set()) | traded.get(symbol, set())
            kinds_covered = required_kinds <= self.warmup.funding_coverage_kinds.get(symbol, frozenset())
            if required_start is not None and (
                    not kinds_covered or symbol not in self.warmup.funding_starts
                    or self.warmup.funding_starts[symbol] > required_start):
                self.warmup.funding_ready.discard(symbol)
                after = required_start
            required_end = warmup_ends.get(symbol)
            if required_end is not None and self.warmup.funding_ends.get(symbol, -1) < required_end:
                self.warmup.funding_ready.discard(symbol)
                if symbol in self.warmup.funding_ends:
                    covered_end = self.warmup.funding_ends[symbol]
                    after = covered_end if after is None else min(after, covered_end)
            bootstrap_limit = settlement_limits.get(symbol, 0)
            bootstrap_pending = (required_start is not None and bootstrap_limit and
                len(self.context.history(symbol, 'funding_settlement', at=self.session._now(),
                    history_limit=bootstrap_limit, source=SOURCE,
                    effective_through=datetime.fromtimestamp(required_start / 1000, timezone.utc))) < bootstrap_limit)
            forward_ready = (kinds_covered and required_start is not None and symbol in self.warmup.funding_starts
                             and self.warmup.funding_starts[symbol] <= required_start
                             and self.warmup.funding_ends.get(symbol, -1) >= required_end)
            if bootstrap_pending:
                self.warmup.funding_ready.discard(symbol)
            try:
                if bootstrap_pending and forward_ready:
                    observations = sources.funding(symbol, after=None, before=required_start,
                        kinds={'funding_settlement'}, limit=bootstrap_limit)
                elif symbol in references:
                    kinds = references[symbol] | traded.get(symbol, set())
                    limit = 1000 if symbol in traded or symbol in warmup_starts else settlement_limits.get(symbol, 1)
                    if 'funding_settlement' in kinds:
                        history = self.context.history(symbol, 'funding_settlement',
                            at=self.session._now(), history_limit=limit, source=SOURCE)
                        if len(history) < limit and symbol not in warmup_starts:
                            after = None
                    observations = sources.funding(symbol, after=after, kinds=kinds, limit=limit)
                else:
                    observations = sources.funding(symbol, after=after)
            except ExchangeError as error:
                if error.code != -1121:
                    raise
                continue
            except (DataQualityError, FeedPaused, TimeoutError, ConnectionError):
                continue
            if observations is not None:
                self.context.observe_batch(symbol, observations.observations)
                if required_start is not None:
                    if (observations.before is None and observations.after is not None
                            and required_kinds <= observations.kinds):
                        acquired_start = observations.after
                        if kinds_covered:
                            self.warmup.funding_starts[symbol] = min(
                                self.warmup.funding_starts[symbol], acquired_start)
                            self.warmup.funding_ends[symbol] = max(
                                self.warmup.funding_ends[symbol], observations.through)
                        else:
                            self.warmup.funding_starts[symbol] = acquired_start
                            self.warmup.funding_ends[symbol] = observations.through
                        self.warmup.funding_coverage_kinds[symbol] = frozenset(required_kinds)
                        kinds_covered = True
                    complete = (kinds_covered and symbol in self.warmup.funding_starts
                                and self.warmup.funding_starts[symbol] <= required_start
                                and self.warmup.funding_ends.get(symbol, -1) >= required_end)
                    if bootstrap_limit:
                        complete = complete and len(self.context.history(symbol, 'funding_settlement',
                            at=self.session._now(), history_limit=bootstrap_limit, source=SOURCE,
                            effective_through=datetime.fromtimestamp(required_start / 1000, timezone.utc))) >= bootstrap_limit
                    if complete:
                        self.warmup.funding_ready.add(symbol)
                    else:
                        self.warmup.funding_ready.discard(symbol)
                else:
                    self.warmup.funding_ready.add(symbol)

    def _warmup_bar_windows(self):
        from datetime import datetime, timedelta
        windows = {}
        now = self.session._now()
        for instance_id, (runtime, _) in tuple(self.owner.instances.items()):
            spec = runtime.strategy.spec
            count = spec.data.get('warmup_bars', 0)
            if not count:
                continue
            seconds = spec.schedule['interval_seconds']
            width = timedelta(seconds=seconds)
            boundary = now - timedelta(seconds=now.timestamp() % seconds)
            row = self.owner.execution.store.db.execute(
                'SELECT cursor_at,end_at FROM demo_history_warmup '
                'WHERE instance_id=? AND package_id=?', (instance_id, runtime.package_id)).fetchone()
            if row is None:
                cursor, end = boundary - count * width, boundary
            else:
                cursor, end = map(datetime.fromisoformat, row)
                if cursor == end and end < boundary - width:
                    end = boundary - width
            if cursor == end:
                continue
            for symbol in spec.symbols:
                windows.setdefault((symbol, seconds), []).append((cursor, end))
            for symbol, streams in spec.data.get('references', {}).items():
                if 'closed_bar' in streams:
                    first = cursor - (streams['closed_bar']['history_limit'] - 1) * width
                    windows.setdefault((symbol, seconds), []).append((first, end))
        return windows

    def _bar_field_request(self, symbol, seconds, fields, windows):
        from datetime import datetime, timedelta
        from factorlab.strategies.identity import content_identity

        store = self.owner.execution.store
        key = symbol, seconds
        signature = tuple(fields), tuple(sorted(windows))
        if (not store.db.in_transaction
                and self._completed_bar_field_scans.get(key) == signature):
            return None
        for start, end in signature[1]:
            missing = ' OR '.join(
                "NOT EXISTS (SELECT 1 FROM json_each(payload,'$.map') AS field "
                "WHERE json_extract(field.value,'$[0]')=? "
                "AND json_extract(field.value,'$[1]') IS NOT NULL)" for _ in fields)
            rows = store.db.execute('SELECT closed_at,payload FROM demo_instance_bars '
                'WHERE symbol=? AND interval_seconds=? AND closed_at>? AND closed_at<=? '
                'AND (' + missing + ') ORDER BY closed_at',
                (symbol, seconds, start.isoformat(), end.isoformat(), *fields))
            pending = []
            for closed_at, raw in rows:
                payload = decode(json.loads(raw))
                receipt = 'bar-field-acquisition-v2:' + content_identity((symbol, seconds, fields, payload))
                closed = datetime.fromisoformat(closed_at)
                if store.event_payload(receipt) is not None:
                    if pending:
                        break
                    continue
                if pending and (closed != pending[-1][0] + timedelta(seconds=seconds) or len(pending) == 499):
                    break
                pending.append((closed, receipt))
            if pending:
                opened = pending[0][0] - timedelta(seconds=seconds)
                return round(opened.timestamp()*1000), len(pending), tuple(receipt for _, receipt in pending)
        if not store.db.in_transaction:
            self._completed_bar_field_scans[key] = signature
        return None

    def historical_bar_field_unavailable(self, payload, fields, field):
        """Recognize an official acquisition that cannot enrich this original bar."""
        from factorlab.strategies.identity import content_identity
        from factorlab.trading.strategy import ClosedBar
        store = self.owner.execution.store
        receipt = 'bar-field-acquisition-v2:' + content_identity(
            (payload['symbol'], payload['interval_seconds'], fields, payload))
        raw = store.event_payload(receipt)
        if raw is None:
            return False
        acquisition = decode(json.loads(raw))
        if (acquisition['symbol'] != payload['symbol']
                or acquisition['interval_seconds'] != payload['interval_seconds']
                or acquisition['fields'] != fields):
            return False
        if acquisition['status'] == 'NO_DATA':
            return True
        if acquisition['status'] != 'RETURNED':
            return False
        result = acquisition['result']
        if (result['opened_at'] != payload['opened_at']
                or result['closed_at'] != payload['closed_at']):
            return False
        original = ClosedBar(**payload)
        rows = store.db.execute('SELECT payload FROM demo_instance_bar_revisions '
            'WHERE symbol=? AND interval_seconds=? AND closed_at=?',
            (original.symbol, original.interval_seconds, original.closed_at.isoformat()))
        for revision_raw, in rows:
            evidence = decode(json.loads(revision_raw))
            revision = ClosedBar(**evidence['revision'])
            if (ClosedBar(**evidence['original']) == original
                    and revision.source == SOURCE and revision.complete
                    and revision.symbol == original.symbol
                    and revision.interval_seconds == original.interval_seconds
                    and revision.opened_at == result['opened_at']
                    and revision.closed_at == result['closed_at']
                    and not revision.same_market_data(original)
                    and all(getattr(revision, name) == value
                            for name, value in result['fields'].items())):
                return True
        return result['fields'][field] is None

    def _complete_bar_field_request(self, symbol, seconds, fields, request, bars):
        from factorlab.errors import DataQualityError
        if bars is None:
            return
        after, limit, receipts = request
        by_open = {round(bar.opened_at.timestamp()*1000): bar for bar in bars}
        if len(by_open) != len(bars) or any(
                bar.symbol != symbol or bar.interval_seconds != seconds
                or opened not in range(after, after + limit*seconds*1000, seconds*1000)
                for opened, bar in by_open.items()):
            raise DataQualityError('bar field acquisition request mismatch')
        store = self.owner.execution.store
        self._completed_bar_field_scans.pop((symbol, seconds), None)
        with store.transaction():
            for bar in bars:
                self.freeze_bar(bar, transactional=False)
            for index, receipt in enumerate(receipts):
                bar = by_open.get(after + index*seconds*1000)
                store.record_metadata(receipt, dict(symbol=symbol, interval_seconds=seconds,
                    after=after, limit=limit, fields=fields,
                    status='RETURNED' if bar is not None else 'NO_DATA',
                    result=None if bar is None else dict(opened_at=bar.opened_at,
                        closed_at=bar.closed_at, fields={field: getattr(bar, field) for field in fields})))

    def _bar_request(self, symbol, seconds, latest, history_limit, *, require_full, windows=()):
        from datetime import datetime, timedelta
        width = timedelta(seconds=seconds)
        for cursor, end in sorted(windows):
            expected = cursor + width
            rows = self.owner.execution.store.db.execute(
                'SELECT closed_at FROM demo_instance_bars WHERE symbol=? AND interval_seconds=? '
                'AND closed_at>? AND closed_at<=? ORDER BY closed_at',
                (symbol, seconds, cursor.isoformat(), end.isoformat()))
            for closed_at, in rows:
                present = datetime.fromisoformat(closed_at)
                if present != expected:
                    count = min(history_limit, (present - expected) // width)
                    return round((expected - width).timestamp() * 1000), count
                expected += width
            if expected <= end:
                count = min(history_limit, (end - expected) // width + 1)
                return round((expected - width).timestamp() * 1000), count
        if latest is None:
            return None, history_limit
        after = round(latest.closed_at.timestamp() * 1000)
        if not require_full:
            return after, history_limit
        width = timedelta(seconds=seconds)
        first = latest.closed_at - (history_limit - 1) * width
        rows = self.owner.execution.store.db.execute(
            'SELECT closed_at FROM demo_instance_bars WHERE symbol=? AND interval_seconds=? '
            'AND closed_at>=? AND closed_at<=?',
            (symbol, seconds, first.isoformat(), latest.closed_at.isoformat()))
        present = {closed_at for closed_at, in rows}
        gap_start, gap_count = None, 0
        for index in range(history_limit):
            closed_at = first + index * width
            if closed_at.isoformat() not in present:
                if gap_start is None:
                    gap_start = closed_at - width
                gap_count += 1
            elif gap_start is not None:
                break
        if gap_start is not None:
            return round(gap_start.timestamp() * 1000), gap_count
        return after, history_limit

    def _prune_bar_history(self, requirements):
        from datetime import datetime, timedelta
        store = self.owner.execution.store
        retained = self._warmup_bar_windows()
        with store.transaction():
            for (symbol, seconds), count in requirements.items():
                row = store.db.execute('SELECT MAX(closed_at) FROM demo_instance_bars '
                    'WHERE symbol=? AND interval_seconds=?', (symbol, seconds)).fetchone()
                if row[0] is None:
                    continue
                first = datetime.fromisoformat(row[0]) - timedelta(seconds=seconds * (count - 1))
                query = ('DELETE FROM demo_instance_bars WHERE symbol=? AND interval_seconds=? '
                         'AND closed_at<?')
                parameters = [symbol, seconds, first.isoformat()]
                for cursor, end in retained.get((symbol, seconds), ()):
                    query += ' AND NOT (closed_at>? AND closed_at<=?)'
                    parameters.extend((cursor.isoformat(), end.isoformat()))
                store.db.execute(query, parameters)

    def collect_bars(self, *, historical=False):
        from factorlab.errors import DataQualityError
        from factorlab.trading.strategy import ClosedBar
        from .demo_market_feed import FeedPaused
        from .protocol import ExchangeError

        sources = self.owner.market_sources
        if sources is None:
            return
        intervals = {seconds: interval for interval, seconds in INTERVALS.items()}
        requirements, full_history, required_fields = {}, set(), {}
        for runtime, _ in tuple(self.owner.instances.values()):
            spec = runtime.strategy.spec
            if 'closed_bar' not in spec.data['data_types'] or spec.schedule['kind'] != 'interval':
                continue
            seconds = spec.schedule['interval_seconds']
            references = spec.data.get('references', {})
            for symbol in spec.symbols:
                key = symbol, seconds
                required_fields.setdefault(key, set()).update(spec.data.get('required_bar_fields', ()))
                requirements[key] = max(requirements.get(key, 0), spec.data['history_limit'],
                                        spec.data.get('warmup_bars', 0))
                if references or spec.data.get('warmup_bars', 0) or runtime.strategy.binding.get('model'):
                    full_history.add(key)
            for symbol, streams in references.items():
                if 'closed_bar' in streams:
                    key = symbol, seconds
                    requirements[key] = max(requirements.get(key, 0),
                        streams['closed_bar']['history_limit'] + max(0, spec.data.get('warmup_bars', 0) - 1))
                    full_history.add(key)
        store = self.owner.execution.store
        warmup_windows = self._warmup_bar_windows()
        from .demo_bar_acquisition import BarAcquisition
        acquisition = BarAcquisition(store)
        for (symbol, seconds), history_limit in requirements.items():
            row = store.db.execute('SELECT payload FROM demo_instance_bars '
                'WHERE symbol=? AND interval_seconds=? ORDER BY closed_at DESC LIMIT 1',
                (symbol, seconds)).fetchone()
            latest = None if row is None else ClosedBar(**decode(json.loads(row[0])))
            after, request_limit = self._bar_request(symbol, seconds, latest, history_limit,
                require_full=(symbol, seconds) in full_history,
                windows=warmup_windows.get((symbol, seconds), ()))
            repair = None
            fields = sorted(required_fields.get((symbol, seconds), ()))
            if fields:
                from datetime import timedelta
                windows = list(warmup_windows.get((symbol, seconds), ()))
                if latest is not None:
                    windows.append((latest.closed_at - timedelta(seconds=seconds*history_limit), latest.closed_at))
                repair = self._bar_field_request(symbol, seconds, fields, windows)
                if repair is not None:
                    after, request_limit, _ = repair
            historical_request = repair is None and after is not None and any(
                round(start.timestamp() * 1000) <= after
                and after + request_limit * seconds * 1000 <= round(end.timestamp() * 1000)
                for start, end in warmup_windows.get((symbol, seconds), ()))
            if historical_request and not acquisition.ready(
                    symbol, seconds, after, request_limit, self.session._now()):
                continue
            try:
                bars = sources.bars(symbol, intervals[seconds], after=after, history_limit=request_limit)
            except ExchangeError as error:
                if historical_request:
                    acquisition.complete(symbol, seconds, after, request_limit,
                        self.session._now(), 'EXCHANGE_ERROR:' + str(error.code))
                    continue
                if error.code != -1121:
                    raise
                continue
            except (DataQualityError, FeedPaused, TimeoutError, ConnectionError) as error:
                if historical_request:
                    acquisition.complete(symbol, seconds, after, request_limit,
                        self.session._now(), type(error).__name__)
                continue
            if historical_request and bars is not None:
                acquisition.complete(symbol, seconds, after, request_limit,
                    self.session._now(), 'RETURNED' if bars else 'EMPTY')
            if bars is None and repair is not None:
                continue
            if repair is not None:
                self._complete_bar_field_request(symbol, seconds, fields, repair, bars)
                continue
            if bars:
                for bar in bars:
                    self.closed_bar(bar, historical=historical, replay_acknowledged=False)
            elif latest is not None:
                self.closed_bar(latest, historical=historical, replay_acknowledged=False)
        for instance_id, (runtime, _) in tuple(self.owner.instances.items()):
            if runtime.strategy.spec.data.get('warmup_bars', 0):
                self.warmup.step(instance_id, runtime)
        self._prune_bar_history(requirements)

    def step_history(self):
        """Advance state-only history without account or live execution recovery."""
        if durable_control_state(self.runtime) is not None or self.control.desired() != 'RUNNING':
            return
        self.collect_funding()
        self.collect_bars(historical=True)

    def step(self):
        if durable_control_state(self.runtime) is not None or self.control.desired() != 'RUNNING':
            return
        self.refresh()
        for instance_id, controller in tuple(self.controllers.items()):
            if instance_id not in self.owner.instances:
                controller.step()
        from .demo_research_report import observe
        observe(self)
        self.collect_order_events()
        self.collect_funding()
        self.collect_bars()


class DemoInstanceDeployment:
    def __init__(self, host, view):
        self.host, self.view = host, view
        self.boot_id = host.boot_id
        self.decision_runtime = None
        self.controller = None

    def prepare(self, version):
        from .demo_strategy_context import qualify_instance_data

        strategy = self.host.load(self.view, version)
        qualify_instance_data(strategy.spec)
        binding = self.view.binding()
        allocation = self.host.owner.execution.executor.store.allocation(
            binding['account_id'], binding['instance_id'])
        if allocation is None or allocation['allocation_id'] != binding['allocation_id']:
            raise SafetyBlocked('registered instance requires its original funded allocation')
        self.decision_runtime = InstanceDecisionRuntime(strategy, self.view,
            self.host.owner.execution, allocation=allocation)

    def activated(self, version):
        if self.decision_runtime is None or self.decision_runtime.package_id != version:
            self.prepare(version)
        self.host.install(self)

    def _pending(self):
        store = self.host.owner.execution.store
        return [(decision_id, decode(json.loads(raw))) for decision_id, raw in store.db.execute(
            'SELECT id,payload FROM demo_instance_outbox WHERE completed=0 ORDER BY rowid')
            if decode(json.loads(raw))['receipt']['binding']['instance_id'] == self.view.instance_id]

    def quiesce(self):
        owner = self.host.owner
        for decision_id, accepted in self._pending():
            if accepted['receipt']['event'].get('deployment_switch') is None:
                owner._expire_task(decision_id, accepted)

    def reconcile(self):
        session, owner = self.host.session, self.host.owner
        account = session.gateway.recover(session.controller)
        owner.reconcile()
        binding = self.view.binding()
        owners = owner.execution.owners
        positions = [dict(symbol=symbol, quantity=quantity) for symbol, in owners.store.db.execute(
            'SELECT DISTINCT symbol FROM demo_order_owners WHERE instance_id=?', (self.view.instance_id,))
            if (quantity := owners.inventory(self.view.instance_id, symbol))]
        orders = []
        for client_id, in owners.store.db.execute(
                'SELECT client_id FROM demo_order_owners WHERE instance_id=? AND allocation_id=?',
                (self.view.instance_id, binding['allocation_id'])):
            record = session.gateway.state.orders.get(client_id)
            if record is not None:
                orders.append(dict(client_id=client_id, status=record.snapshot.status.value,
                                   reduce_only=record.snapshot.intent.reduce_only))
        status = session.status()
        untracked = [row['clientOrderId'] for row in session.adapter.facts.open_orders
                     if owners.owner(row['clientOrderId']) is None]
        return dict(reconciled=account.reconciled, unknown=status['unknown'], positions=positions,
                    orders=orders, untracked_orders=untracked)

    def watermark(self):
        store = self.host.owner.execution.store
        cursor = store.db.execute('SELECT COALESCE(MAX(rowid),0) FROM events').fetchone()[0]
        return str(cursor)

    def cancel(self, client_id):
        binding = self.view.binding()
        self.host.owner.execution.owners.require_cancel(client_id,
            instance_id=binding['instance_id'], allocation_id=binding['allocation_id'])
        self.host.owner.execution.executor.adapter.cancel_order(client_id)

    def reduce(self, switch_id, version):
        owner = self.host.owner
        pending = self._pending()
        if not pending:
            store = owner.execution.store
            prefix = 'deployment:' + str(switch_id) + ':'
            attempts = sum(1 for raw, in store.db.execute('SELECT payload FROM demo_instance_outbox')
                if (receipt := decode(json.loads(raw))['receipt'])['binding']['instance_id'] == self.view.instance_id
                and receipt['event_id'].startswith(prefix))
            binding = self.view.binding()
            configured = decode(json.loads(store.event_payload('demo:instance:' + binding['instance_id'])))
            receipt = dict(binding=binding, package_id=self.view.snapshot()['active'],
                event_id=prefix + str(attempts), input_identity=prefix + str(attempts),
                event=dict(deployment_switch=switch_id), decision=dict(kind='target_quantities',
                    targets={symbol: Decimal(0) for symbol in configured['symbols']},
                    orders=[], cancellations=[], state={}))
            owner.execution.execute(receipt)
            pending = self._pending()
        for decision_id, accepted in pending:
            if accepted['receipt']['event'].get('deployment_switch') != switch_id:
                raise SafetyBlocked('previous strategy decision must finish cleanup before deployment reduction')
            plan_id = owner.execution.prepare_plan(decision_id, now=self.host.session._now())
            owner.execution.store.record_metadata('demo:deployment-reduction-plan:' + plan_id,
                dict(binding=self.view.binding(), switch_id=switch_id, decision_id=decision_id))
            self._advance(decision_id, accepted)

    def _advance(self, decision_id, accepted):
        from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules
        from factorlab.errors import DataQualityError
        from .demo_market_feed import FeedPaused
        from .protocol import ExchangeError
        session, owner = self.host.session, self.host.owner
        quotes, rules = {}, {}
        symbols = owner._decision_symbols(accepted)
        if owner.market_sources is not None:
            owner.market_sources.require(symbols)
        for symbol in symbols:
            try:
                context = session.symbol_context(symbol)
                payload = None if owner.market_sources is None else owner.market_sources.book(symbol)
                book = session._fresh_book(payload, symbol=symbol)
            except ExchangeError:
                raise
            except (DataQualityError, FeedPaused, TimeoutError, ConnectionError):
                return
            at = session._now()
            quotes[symbol] = ExecutionQuote(symbol, book['bidPrice'], book['askPrice'],
                book['time_utc'], at, accepted['receipt']['event_id'], 'OFFICIAL_DEMO')
            filters = context.rules.filters
            rules[symbol] = InstrumentRules(Decimal(filters['LOT_SIZE']['stepSize']),
                Decimal(filters['MIN_NOTIONAL']['notional']), price_tick=Decimal(filters['PRICE_FILTER']['tickSize']))
        funds = session.adapter.read_facts().usdt()
        owner.execution.advance(decision_id, equity=funds['walletBalance'] + funds['unrealizedProfit'],
                                quotes=quotes, rules=rules, now=session._now())
