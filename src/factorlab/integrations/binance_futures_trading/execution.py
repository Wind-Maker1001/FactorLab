"""Demo execution admission over offline injection or a separately authorized boundary."""
from contextlib import contextmanager
from dataclasses import dataclass, field

from factorlab.errors import DataQualityError
from factorlab.trading import FundingEvent
from factorlab.trading.contracts import ZERO, funding_identity_key
from .adapter import FuturesAdapter, _to_ms
from .gateway import FuturesPaperGateway
from .protocol import Environment, OfflineTransport, SafetyBlocked, WRITE_PATHS, READ_PATHS
from .rules import RuleObservation, SUPPORTED_NETWORK_FILTERS, order_parameters, symbol_row
from .network import DemoNetworkTransport, DemoNetworkAuthorization, demo_network_permitted


class DemoExecutionAuthorization:
    """Process-local opt-in for injected Demo writes, never network permission."""
    def __reduce__(self):
        raise TypeError('execution authorization cannot be serialized')


@dataclass(frozen=True, kw_only=True)
class DemoExecutionTransport(OfflineTransport):
    """No sockets, URLs or redirects: the delegate must be an offline transport."""
    delegate: OfflineTransport = field(repr=False)
    authorization: DemoExecutionAuthorization | None = field(default=None, repr=False)
    environment: Environment = field(default=Environment.DEMO, init=False)

    def __post_init__(self):
        if not isinstance(self.delegate, OfflineTransport):
            raise SafetyBlocked('Demo execution requires offline injection')
        if self.authorization is not None and type(self.authorization) is not DemoExecutionAuthorization:
            raise SafetyBlocked('process-local Demo authorization required')

    @property
    def host(self):
        return Environment.DEMO.host

    def __call__(self, request, timeout):
        if request.environment is not Environment.DEMO:
            raise SafetyBlocked('Demo execution cannot use production requests')
        if request.method == 'GET' and request.path in READ_PATHS:
            return self.delegate(request, timeout)
        if (request.method, request.path) not in WRITE_PATHS:
            raise SafetyBlocked('Demo endpoint not allowlisted')
        if type(self.authorization) is not DemoExecutionAuthorization:
            raise SafetyBlocked('Demo injected writes disabled by default')
        return self.delegate(request, timeout)


@dataclass(frozen=True)
class DemoRuleObservation:
    """Rules and account identity acquired together from the Demo client."""
    rules: RuleObservation
    account_id: str
    client: object = field(default=None, repr=False, compare=False)


def demo_symbol_info(info, symbol):
    if not isinstance(info, dict):
        raise DataQualityError('malformed exchangeInfo')
    return symbol_row(info.get('symbols'), symbol)


def read_demo_symbol(client, symbol):
    info = client.request('GET', '/fapi/v1/exchangeInfo', signed=False)
    return demo_symbol_info(info, symbol)


def observe_demo_rules(adapter, symbol='NVDAUSDT', *, source_version, on_symbol=None):
    client = adapter.client
    if client.environment is not Environment.DEMO:
        raise SafetyBlocked('Demo rules require Demo client')
    symbol_info = read_demo_symbol(client, symbol)
    if on_symbol is not None:
        on_symbol(symbol_info)
    brackets = client.request('GET', '/fapi/v1/leverageBracket', {'symbol': symbol})
    bracket = symbol_row([brackets] if isinstance(brackets, dict) else brackets, symbol)
    rules = RuleObservation.from_exchange(symbol_info, bracket, adapter.clock(), source_version)
    observation = DemoRuleObservation(rules, adapter.account_id, client)
    original = getattr(adapter, '_rule_observation', None)
    if original is None or original.rules.symbol == symbol:
        adapter._rule_observation = observation
    if not hasattr(adapter, '_rule_observations'):
        adapter._rule_observations = {}
    adapter._rule_observations[symbol] = observation
    return observation


class DemoFuturesAdapter(FuturesAdapter):
    """Reuse persisted identities/state machine with separately admitted Demo IO."""
    def __init__(self, client, store, **kwargs):
        if (client.environment is not Environment.DEMO
                or not (isinstance(client.transport, DemoExecutionTransport) or type(client.transport) is DemoNetworkTransport)
                or client.credentials is None
                or client.credentials.environment is not Environment.DEMO):
            raise SafetyBlocked('isolated Demo credentials and injected execution transport required')
        super().__init__(client, store, account_id=Environment.DEMO.account_id, **kwargs)
        self._admitted_intent = None
        self._admitted_cancel_id = None
        self._initial_facts = None
        self.db.execute('CREATE TABLE IF NOT EXISTS demo_quote_receipts (id TEXT PRIMARY KEY, policy TEXT NOT NULL, receipt TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS demo_cancel_attempts (id TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE IF NOT EXISTS demo_quote_rejections (id TEXT PRIMARY KEY, receipt TEXT NOT NULL)')

    @contextmanager
    def _initial_reconciliation(self, facts):
        """Supply the wallet seed to the controller's synchronous startup reconcile."""
        self._initial_facts = facts
        try:
            yield
        finally:
            self._initial_facts = None

    def reconcile(self, *, full_history=False):
        facts, self._initial_facts = self._initial_facts, None
        return self._reconcile(initial_facts=facts, full_history=full_history, sync_funding=True)

    def submit_order(self, intent):
        if intent is not self._admitted_intent:
            raise SafetyBlocked('Demo submission requires shared controller and rule admission')
        transport = self.client.transport
        if type(transport) is DemoNetworkTransport:
            transport._admission['request'] = ('POST', order_parameters(intent), self.account_id)
        try:
            return super().submit_order(intent)
        finally:
            if type(transport) is DemoNetworkTransport:
                transport._admission.clear()

    def cancel_order(self, client_order_id):
        transport = self.client.transport
        if type(transport) is DemoNetworkTransport:
            if not demo_network_permitted(self.client):
                raise SafetyBlocked('Demo network authorization required')
            if self._admitted_cancel_id != client_order_id:
                raise SafetyBlocked('Demo cancellation requires shared controller admission')
            order = self.order(client_order_id)
            authorization = transport.authorization_for(order.intent.instrument_id, client_order_id)
            plan = authorization.plan
            if (plan.account_id != self.account_id or order.intent.instrument_id != plan.symbol
                    or not (client_order_id.startswith(plan.client_id_prefix)
                            or client_order_id in authorization.cancellation_ids)):
                raise SafetyBlocked('cancel outside approved identity scope')
            params = dict(symbol=plan.symbol, origClientOrderId=client_order_id)
            transport._admission['request'] = ('DELETE', params, self.account_id)
        elif type(transport.authorization) is not DemoExecutionAuthorization:
            raise SafetyBlocked('Demo injected writes disabled by default')
        if type(transport) is DemoNetworkTransport and plan.quote_policy is not None:
            with self.store.transaction():
                if self.db.execute('SELECT 1 FROM demo_cancel_attempts WHERE id=?', (client_order_id,)).fetchone():
                    transport._admission.clear()
                    raise SafetyBlocked('bounded DELETE opportunity already consumed; GET reconcile only')
                self.db.execute('INSERT INTO demo_cancel_attempts VALUES(?)', (client_order_id,))
        try:
            return super().cancel_order(client_order_id)
        finally:
            if type(transport) is DemoNetworkTransport:
                transport._admission.clear()


class DemoExecutionGateway(FuturesPaperGateway):
    """Existing shared controller/risk ledger, not a second economic ledger."""
    def __init__(self, adapter, observation, instruments, balances, **kwargs):
        if not isinstance(adapter, DemoFuturesAdapter):
            raise SafetyBlocked('Demo adapter required')
        if (not isinstance(observation, DemoRuleObservation)
                or observation.account_id != adapter.account_id):
            raise SafetyBlocked('Demo account-bound rule observation required')
        if type(adapter.client.transport) is DemoNetworkTransport:
            if (observation.client is not adapter.client
                    or getattr(adapter, '_rule_observation', None) is not observation):
                raise SafetyBlocked('current-process Demo rules acquisition required')
        super().__init__(adapter, observation.rules, instruments, balances, **kwargs)
        self._initial_equity = None
        self._controller = None
        self._bounded_observation = None
        self.quote_receipt = None
        self.symbol_contexts = {}

    def register_symbol(self, context):
        observation = context.observation
        if (observation.account_id != self.adapter.account_id
                or observation.client is not self.adapter.client
                or self.adapter._rule_observations.get(context.symbol) is not observation):
            raise SafetyBlocked('current account-bound Demo symbol observation required')
        self.symbol_contexts[context.symbol] = context

    def execution_rules(self, symbol):
        context = self.symbol_contexts.get(symbol)
        if context is None:
            if symbol != self.rules.symbol:
                raise SafetyBlocked('order symbol differs from observed Demo rules')
            return super().execution_rules(symbol)
        return context.rules, context.leverage, context.leverage

    def prepare_bounded_quote(self, observation):
        from .bounded_quote import bounded_quote
        transport = self.adapter.client.transport
        if type(transport) is not DemoNetworkTransport or transport.authorization is None:
            raise SafetyBlocked('bounded quote requires independently authorized Demo plan')
        plan = transport.authorization.plan
        if plan.quote_policy is None:
            raise SafetyBlocked('bounded policy required')
        key = plan.quote_policy.client_order_id
        if (self.adapter.db.execute('SELECT 1 FROM futures_orders WHERE id=?', (key,)).fetchone()
                or self.adapter.db.execute('SELECT 1 FROM demo_quote_receipts WHERE id=?', (key,)).fetchone()):
            raise SafetyBlocked('bounded identity already consumed; GET reconcile only')
        if plan.quote_policy.fee_rate < self.state.fee_rate:
            raise SafetyBlocked('bounded fee reserve below shared gateway fee rate')
        try:
            intent, receipt = bounded_quote(plan, observation, facts=self.adapter.facts, rules=self.rules, now=self.clock())
        except SafetyBlocked as error:
            self.quote_receipt = error.receipt
            import json
            with self.adapter.store.transaction():
                self.adapter.db.execute('INSERT INTO demo_quote_rejections VALUES(?,?) '
                    'ON CONFLICT(id) DO UPDATE SET receipt=excluded.receipt',
                    (key, json.dumps(error.receipt, sort_keys=True)))
            raise
        self._bounded_observation = observation
        self.quote_receipt = receipt
        return intent

    def _accepts_network_transport(self, client):
        return type(client.transport) is DemoNetworkTransport

    def _funding_consistent(self):
        coverage = self.adapter.funding_coverage()
        if coverage is None or not coverage['complete']:
            return False
        adapter_funding = self.adapter.funding_events()
        if len(adapter_funding) != len(self.state.funding_events):
            return False
        totals = {}
        for event in adapter_funding:
            booked = self.state.funding_events.get(event.event_id)
            if booked is None or funding_identity_key(booked) != funding_identity_key(event):
                return False
            totals[event.asset] = totals.get(event.asset, ZERO) + event.amount
        for currency in set(totals) | set(self.state.funding):
            if totals.get(currency, ZERO) != self.state.funding.get(currency, ZERO):
                return False
        return True

    def read_account(self, *, exclude_order_id=None):
        from dataclasses import replace
        from factorlab.trading.contracts import TERMINAL
        facts = self.adapter.facts
        if facts is None:
            raise SafetyBlocked('Demo account evidence required')
        if not facts.shared().assets:
            raise SafetyBlocked('UNKNOWN Demo wallet or available balance')
        orders = tuple(r.snapshot for key, r in self.state.orders.items()
                       if key != exclude_order_id and r.snapshot.status not in TERMINAL)
        local = super().read_account(exclude_order_id=exclude_order_id)
        remote_index = self.adapter.order_consistency_index()
        consistent = set(remote_index) == set(self.state.orders)
        if consistent:
            for key, record in self.state.orders.items():
                r_status, r_filled, r_fee, r_req, _ = remote_index[key]
                local_order = record.snapshot
                if (local_order.reconcile_required or r_req
                        or (local_order.status, local_order.cumulative_filled_quantity, local_order.cumulative_fee)
                        != (r_status, r_filled, r_fee)):
                    consistent = False
                    break
        if consistent:
            consistent = self._funding_consistent()
        remote = facts.shared(orders, reconciled=self.state.reconciled and self.adapter.reconciled and consistent)
        from factorlab.trading.contracts import AssetBalance
        assets = tuple(AssetBalance(a.currency, a.total,
            a.total - min(a.available, next(b.available for b in remote.assets if b.currency == a.currency)))
            for a in local.assets)
        return replace(remote, assets=assets, positions=local.positions, open_orders=local.open_orders,
                       observed_at=local.observed_at, official_observed_at=remote.observed_at,
                       official_positions=remote.positions)

    def recover(self, controller, *, initial_facts=None):
        # No order identity means there are no order deltas to import or replay.
        # Confirmed funding settlements are still synchronized and replayed atomically.
        empty_orders = (not self.state.orders and self.adapter.db.execute(
            'SELECT 1 FROM futures_orders LIMIT 1').fetchone() is None)
        if empty_orders:
            if initial_facts is not None:
                self.adapter._validate_network_identity()
                if initial_facts is not self.adapter.facts:
                    raise SafetyBlocked('initial Demo facts require an unchanged empty order journal')
                self.adapter._require_fresh_account_read(
                    initial_facts.observed_at, initial_facts.read_started_monotonic, self.adapter.clock())
                self.adapter.sync_funding(end_time=initial_facts.observed_at)
                with self.adapter._initial_reconciliation(initial_facts):
                    return controller.reconcile()
            now_ms = _to_ms(self.adapter.clock())
            previous_cash = dict(self.state.cash)
            need_sync = (
                type(self.adapter.client.transport) is not DemoNetworkTransport
                or not self.adapter._funding_synced
                or self.adapter._last_funding_sync_ms != now_ms
                or bool(self.state.positions)
                or bool(self.adapter.funding_events())
            )
            if need_sync:
                self.adapter.sync_funding(end_time=now_ms)
            account = controller.reconcile()
            if not need_sync and (self.state.cash != previous_cash or bool(self.state.positions)):
                self.adapter.sync_funding()
                account = controller.reconcile()
            return account
        return super().recover(controller)

    def reconcile(self):
        """Import authenticated account authority after all execution deltas are booked."""
        exchange = self._consume_reusable_exchange()
        remote_index = self.adapter.order_consistency_index()
        if set(remote_index) != set(self.state.orders):
            self.state.reconciled = False
            return self.read_account()
        for key, record in tuple(self.state.orders.items()):
            _, r_filled, r_fee, _, _ = remote_index[key]
            if (r_filled, r_fee) != (
                    record.snapshot.cumulative_filled_quantity, record.snapshot.cumulative_fee):
                self.state.reconciled = False
                return self.read_account()
        if not self._funding_consistent():
            self._replay_funding()
            if not self._funding_consistent():
                self.state.reconciled = False
                return self.read_account()
        from dataclasses import replace
        for key, record in tuple(self.state.orders.items()):
            r_status, r_filled, r_fee, r_req, r_ex_id = remote_index[key]
            snap = record.snapshot
            if (snap.status != r_status or snap.cumulative_filled_quantity != r_filled
                    or snap.cumulative_fee != r_fee or snap.reconcile_required != r_req
                    or snap.exchange_order_id != r_ex_id):
                self.state.orders[key] = replace(record, snapshot=self.adapter.order(key))
        self.state.cash = {a.currency: a.total for a in exchange.assets}
        self.state.positions = {p.instrument_id: p for p in exchange.positions}
        self.state.reconciled = exchange.reconciled
        return self.read_account()

    def apply(self, event):
        """Book exchange-confirmed fees or funding settlements rather than estimates."""
        if isinstance(event, FundingEvent):
            return self.apply_funding(event)
        from factorlab.trading.state import advance
        if not self.record_event(event):
            return False
        record = self.state.orders[event.client_order_id]
        updated = advance(record, event)
        delta = updated.snapshot.cumulative_filled_quantity - record.snapshot.cumulative_filled_quantity
        fee = updated.snapshot.cumulative_fee - record.snapshot.cumulative_fee
        if delta:
            self._account_fill(record.snapshot.intent, delta, event.fill_price, fee)
        self.state.orders[event.client_order_id] = updated
        self.state.confirmations[event.client_order_id] = event
        return True

    def bind_controller(self, controller):
        from factorlab.trading.control import TradingController
        if not isinstance(controller, TradingController) or controller.broker is not self:
            raise SafetyBlocked('existing shared controller binding required')
        self._controller = controller

    def submit_order(self, intent):
        if not self.read_account().reconciled:
            raise SafetyBlocked('RECONCILE_REQUIRED: confirmed Demo account projection required')
        rules, _, _ = self.execution_rules(intent.instrument_id)
        transport = self.adapter.client.transport
        plan = None
        if type(transport) is DemoNetworkTransport:
            plan = transport.authorization_for(intent.instrument_id, intent.client_order_id).plan
            self._network_admission(intent)
        elif type(self.adapter.client.transport.authorization) is not DemoExecutionAuthorization:
            raise SafetyBlocked('Demo injected writes disabled by default')
        if plan is not None and plan.quote_policy is not None:
            import json
            policy = plan.quote_policy
            self.quote_receipt['dispatch'] = 'POSSIBLE_DISPATCH_GET_ONLY'
            with self.adapter.store.transaction():
                if self.adapter.db.execute('SELECT 1 FROM demo_quote_receipts WHERE id=?', (intent.client_order_id,)).fetchone():
                    raise SafetyBlocked('bounded POST opportunity already consumed')
                self.adapter.db.execute('INSERT INTO demo_quote_receipts VALUES(?,?,?)',
                    (intent.client_order_id, policy.digest, json.dumps(self.quote_receipt, sort_keys=True)))
        if plan is not None and plan.quote_policy is not None:
            from .bounded_quote import bounded_quote
            approved_plan = plan
            def dispatch_guard():
                if transport.authorization_for(intent.instrument_id, intent.client_order_id).plan != approved_plan:
                    raise SafetyBlocked('bounded execution plan changed at dispatch')
                expected, _ = bounded_quote(approved_plan, self._bounded_observation,
                    facts=self.adapter.facts, rules=rules, now=self.clock())
                if expected != intent:
                    raise SafetyBlocked('bounded identity changed at dispatch')
                if self.state.kill_switch:
                    raise SafetyBlocked('KILL_SWITCH: no new Demo orders')
            self.adapter.client.transport._admission['bounded_guard'] = dispatch_guard
        self.adapter._admitted_intent = intent
        try:
            return super().submit_order(intent)
        finally:
            self.adapter._admitted_intent = None

    def cancel_order(self, client_order_id):
        if type(self.adapter.client.transport) is not DemoNetworkTransport:
            return super().cancel_order(client_order_id)
        controller = self._controller
        if (controller is None or controller.broker is not self
                or controller._admitted_cancel_id != client_order_id):
            raise SafetyBlocked('Demo cancellation requires shared controller admission')
        self.adapter._admitted_cancel_id = client_order_id
        try:
            return super().cancel_order(client_order_id)
        finally:
            self.adapter._admitted_cancel_id = None

    def fill(self, *args, **kwargs):
        raise SafetyBlocked('Demo fills require exchange confirmation')

    def reject(self, *args, **kwargs):
        raise SafetyBlocked('Demo rejection requires exchange confirmation')

    def fresh_mark_price(self, symbol):
        """Read an official mark with the same five-second bound as admission."""
        from decimal import Decimal, DecimalException
        from datetime import timedelta
        from .account import instant
        mark = self.adapter.client.request('GET', '/fapi/v1/premiumIndex', {'symbol': symbol}, signed=False)
        try:
            if (mark.get('symbol') != symbol or type(mark.get('time')) is not int
                    or not timedelta(0) <= self.clock() - instant(mark['time']) <= timedelta(seconds=5)):
                raise SafetyBlocked('UNKNOWN or stale Demo mark')
            reference = Decimal(mark['markPrice'])
            if not reference.is_finite() or reference <= 0:
                raise SafetyBlocked('UNKNOWN or stale Demo mark')
        except (AttributeError, KeyError, TypeError, ValueError, DecimalException, OverflowError, DataQualityError):
            raise SafetyBlocked('UNKNOWN or stale Demo mark') from None
        return reference

    def check_price_band(self, symbol, price, reference, *, quote_price=None):
        """Shared check for replacement planning and formal POST admission."""
        from decimal import Decimal
        rules, _, _ = self.execution_rules(symbol)
        band = rules.filters.get('PERCENT_PRICE', {})
        if any(band.get(k) is None for k in ('multiplierUp', 'multiplierDown')):
            raise SafetyBlocked('UNKNOWN price band')
        low, high = reference * Decimal(band['multiplierDown']), reference * Decimal(band['multiplierUp'])
        from .protocol import OrderAdmissionRejected
        evidence = dict(symbol=symbol, price=price, reference=reference, lower=low, upper=high,
                        rules_version=rules.source_version)
        price = price if price is not None else high
        if not reference.is_finite() or reference <= 0:
            raise SafetyBlocked('UNKNOWN or stale Demo mark')
        if not low <= price <= high:
            raise OrderAdmissionRejected('Demo price band', evidence=evidence)
        quote = self.state.quotes.get(symbol)
        if quote_price is None:
            quote_price = quote.price if quote is not None else None
        if quote_price is None:
            raise SafetyBlocked('UNKNOWN Demo quote')
        if not low <= quote_price <= high:
            raise OrderAdmissionRejected('Demo quote outside mark band',
                                         evidence=dict(evidence, quote_price=quote_price))

    def _network_admission(self, intent):
        from decimal import Decimal
        from datetime import timedelta
        from factorlab.trading.contracts import TERMINAL
        adapter, state = self.adapter, self.state
        transport = adapter.client.transport
        if not demo_network_permitted(adapter.client):
            raise SafetyBlocked('Demo network authorization missing or expired')
        plan = transport.authorization_for(intent.instrument_id, intent.client_order_id).plan
        if plan.account_id != adapter.account_id or state.account_id != adapter.account_id:
            raise SafetyBlocked('execution plan account mismatch')
        if self._controller is None or self._controller.broker is not self:
            raise SafetyBlocked('shared controller binding required')
        if self._controller._admitted_intent is not intent:
            raise SafetyBlocked('order must pass shared controller risk admission')
        if state.kill_switch:
            raise SafetyBlocked('KILL_SWITCH: no new Demo orders')
        if (intent.instrument_id != plan.symbol or intent.order_type.value not in plan.order_types or intent.quantity > plan.max_quantity
                or not intent.client_order_id.startswith(plan.client_id_prefix)):
            raise SafetyBlocked('order outside execution plan')
        rules, _, _ = self.execution_rules(intent.instrument_id)
        observation = (self.symbol_contexts[intent.instrument_id].observation
            if intent.instrument_id in self.symbol_contexts
            else getattr(adapter, '_rule_observation', None))
        if observation is None or observation.client is not adapter.client or observation.rules is not rules:
            raise SafetyBlocked('current Demo rules binding required')
        facts = adapter.facts
        if facts is None or facts.account_id != adapter.account_id:
            raise SafetyBlocked('Demo account evidence required')
        if facts.can_trade is not True:
            raise SafetyBlocked('UNKNOWN or blocked account trading eligibility')
        if facts.quantitative is not None and facts.quantitative.applicable_locks(intent.instrument_id):
            raise SafetyBlocked('applicable quantitative trading lock')
        if facts.quantitative is None or facts.quantitative.error:
            raise SafetyBlocked('quantitative observation UNKNOWN; refresh account evidence')
        if not timedelta(0) <= self.clock() - facts.observed_at <= timedelta(seconds=5):
            raise SafetyBlocked('STALE_ACCOUNT')
        if plan.quote_policy is not None:
            from .bounded_quote import bounded_quote
            if self._bounded_observation is None:
                raise SafetyBlocked('immutable bounded observation required')
            expected, receipt = bounded_quote(plan, self._bounded_observation,
                facts=facts, rules=rules, now=self.clock())
            if expected != intent:
                raise SafetyBlocked('bounded exact intent mismatch')
            if self.quote_receipt['plan_digest'] != receipt['plan_digest']:
                raise SafetyBlocked('bounded approved plan changed')
            reference = self._bounded_observation.mark
            quote = state.quotes.get(plan.symbol)
            if quote is None or quote.price != max(self._bounded_observation.ask, reference):
                raise SafetyBlocked('shared quote differs from bounded observation')
            self.quote_receipt = receipt
        else:
            reference = self.fresh_mark_price(plan.symbol)
        filters = rules.filters
        if set(filters) - SUPPORTED_NETWORK_FILTERS:
            raise SafetyBlocked('unsupported exchange filter')
        if filters.get('POSITION_RISK_CONTROL', {}).get('positionControlSide') not in (None, 'NONE'):
            raise SafetyBlocked('position risk restriction')
        self.check_price_band(plan.symbol, intent.limit_price, reference)
        price = intent.limit_price if intent.limit_price is not None else (
            reference * Decimal(filters['PERCENT_PRICE']['multiplierUp']))
        quote = state.quotes.get(plan.symbol)
        reservation_price = max(price, quote.price)
        if transport.write_guard is not None:
            reservation_price = max(reservation_price, reference)
        notional = intent.quantity * reservation_price
        if notional > plan.max_notional:
            raise SafetyBlocked('plan notional limit')
        rows = [adapter.order(row[0]) for row in adapter.db.execute('SELECT id FROM futures_orders')]
        scoped = [o for o in rows if o.intent.client_order_id.startswith(plan.client_id_prefix)]
        if len(scoped) >= plan.max_orders:
            raise SafetyBlocked('plan total order limit')
        pending = [o for o in rows if o.status not in TERMINAL]
        exchange_limit = filters.get('MAX_NUM_ORDERS', {}).get('limit')
        if exchange_limit is None:
            raise SafetyBlocked('UNKNOWN exchange order limit')
        symbol_pending = [o for o in pending if o.intent.instrument_id == intent.instrument_id]
        if len(symbol_pending) >= min(plan.max_open_orders, int(exchange_limit)):
            raise SafetyBlocked('plan open order limit')
        funds = facts.usdt()
        keys = ('walletBalance', 'unrealizedProfit', 'initialMargin', 'availableBalance')
        if any(funds[k] is None for k in keys):
            raise SafetyBlocked('UNKNOWN account equity or margin')
        equity = funds['walletBalance'] + funds['unrealizedProfit']
        if self._initial_equity is None:
            self._initial_equity = equity
        local_pnl = sum((p.quantity * (p.mark_price - p.entry_price)
                         for p in state.positions.values()), Decimal('0'))
        local_equity = (sum((a.total for a in self.read_account().assets), Decimal('0'))
                        + min(local_pnl, funds['unrealizedProfit']))
        if self._initial_equity - min(equity, local_equity) >= plan.max_loss:
            raise SafetyBlocked('plan virtual loss limit')
        # Full notional reservation is conservative for the one-way supported path.
        reserved = sum(((o.intent.quantity - o.cumulative_filled_quantity)
                        * max(o.intent.limit_price or state.quotes[o.intent.instrument_id].price,
                              state.quotes[o.intent.instrument_id].price) for o in pending if not o.intent.reduce_only), Decimal('0'))
        collateral = sum((abs(p.quantity) * max(p.entry_price, p.mark_price)
                          for p in state.positions.values()), Decimal('0'))
        from factorlab.trading.control import inventory_effect
        held = next((position.quantity for position in facts.shared().positions
                     if position.instrument_id == intent.instrument_id), Decimal('0'))
        from .demo_allocations import DemoAllocations
        owners = DemoAllocations(self._controller)
        owner = owners.owner(intent.client_order_id)
        pending_owners = {o.intent.client_order_id: owners.owner(o.intent.client_order_id) for o in pending}
        own = owners.inventory(owner[0], intent.instrument_id) if owner is not None else None
        for order in symbol_pending:
            remaining = order.intent.quantity - order.cumulative_filled_quantity
            if ((held > 0 and order.intent.side.value == 'SELL')
                    or (held < 0 and order.intent.side.value == 'BUY')):
                held = max(Decimal('0'), held - remaining) if held > 0 else min(Decimal('0'), held + remaining)
            other_owner = pending_owners[order.intent.client_order_id]
            if own is not None and other_owner is not None and other_owner[:2] == owner[:2]:
                if ((own > 0 and order.intent.side.value == 'SELL')
                        or (own < 0 and order.intent.side.value == 'BUY')):
                    own = max(Decimal('0'), own - remaining) if own > 0 else min(Decimal('0'), own + remaining)
        if own is not None:
            held = min(held, own) if held > 0 and own > 0 else max(held, own) if held < 0 and own < 0 else Decimal('0')
        reducing = facts.hedge_mode is False and inventory_effect(
            intent.side, intent.quantity, held) in ('REDUCE', 'CLOSE')
        if intent.reduce_only and not reducing:
            raise SafetyBlocked('confirmed Demo remaining inventory must cover reduce-only order')
        additional_margin = Decimal('0') if reducing else notional
        if additional_margin:
            account_usage = max(funds['initialMargin'], collateral) + reserved + additional_margin
            if account_usage > self._controller.limits.account_budget:
                raise SafetyBlocked('account margin limit')
            shared = self._controller.store.event_payload('demo:static-shared-account:v1')
            if owner is not None:
                scoped_collateral = sum((abs(owners.inventory(owner[0], symbol)) * max(p.entry_price, p.mark_price)
                    for symbol, p in state.positions.items()), Decimal('0'))
                scoped_pending = [o for o in pending
                    if pending_owners[o.intent.client_order_id] is not None
                    and pending_owners[o.intent.client_order_id][:2] == owner[:2]]
            elif shared is not None:
                import json
                from factorlab.trading.storage import decode
                declaration = decode(json.loads(shared))
                symbols = declaration['grid'] if plan.symbol in declaration['grid'] else declaration['portfolio']
                scoped_collateral = sum((abs(p.quantity) * max(p.entry_price, p.mark_price)
                    for symbol, p in state.positions.items() if symbol in symbols), Decimal('0'))
                scoped_pending = [o for o in pending if o.intent.instrument_id in symbols]
            else:
                scoped_collateral, scoped_pending = max(funds['initialMargin'], collateral), pending
            scoped_reserved = sum(((o.intent.quantity - o.cumulative_filled_quantity)
                * max(o.intent.limit_price or state.quotes[o.intent.instrument_id].price,
                      state.quotes[o.intent.instrument_id].price)
                for o in scoped_pending if not o.intent.reduce_only), Decimal('0'))
            if scoped_collateral + scoped_reserved + additional_margin > plan.max_margin:
                raise SafetyBlocked('plan margin limit')
