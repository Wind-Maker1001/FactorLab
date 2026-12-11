"""V2 decisions enter the existing Execute owner's durable outbox."""
from contextlib import nullcontext
from decimal import Decimal as D, ROUND_DOWN
import json

from factorlab.trading import Market, OrderEvent, OrderIntent, OrderStatus, OrderType, Side
from factorlab.trading.contracts import ZERO
from factorlab.trading.control import RiskRejected
from factorlab.trading.portfolio_execution import DirectOrderCapitalRejected
from factorlab.trading.realtime import identity
from factorlab.trading.storage import decode, dumps
from .demo_allocations import DemoAllocations
from .protocol import SafetyBlocked


class DemoInstanceExecutionAdapter:
    def __init__(self, session, *, executor=None):
        self.session = session
        self.executor = executor
        self.store = session.controller.store
        if executor is not None:
            session.controller.demo_portfolio_store = executor.store
            session.controller.demo_account_id = session.adapter.account_id
        self.owners = DemoAllocations(session.controller)
        self.store.db.execute('''CREATE TABLE IF NOT EXISTS demo_instance_outbox (
            id TEXT PRIMARY KEY, payload TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 0)''')
        self.store.db.execute('CREATE INDEX IF NOT EXISTS demo_pending_decisions '
                              'ON demo_instance_outbox(completed) WHERE completed=0')

    def qualify(self, spec, binding, allocation):
        if binding['market'] != Market.BINANCE_USDM.value or binding['account_id'] != self.session.adapter.account_id:
            raise SafetyBlocked('Demo instance market/account mismatch')
        if self.executor is None or getattr(self.executor, 'capital_policy', None) is None:
            raise SafetyBlocked('new Demo instances require the shared capital admission policy')
        if 'closed_bar' in spec.data['data_types'] and spec.schedule['kind'] == 'interval':
            from .demo_market_feed import INTERVALS
            if spec.schedule['interval_seconds'] not in INTERVALS.values():
                raise SafetyBlocked('unsupported Demo closed-bar interval')
        if spec.capital['currency'] != 'USDT':
            raise SafetyBlocked('Demo instance capital must be denominated in USDT')
        policy = self.executor.capital_policy.futures_margin_policy(
            binding['account_id'], binding['instance_id'])
        if spec.execution['shorting'] and (policy is None or not policy.allow_short):
            raise SafetyBlocked('Demo shorting requires an explicit futures margin policy')
        if (set(spec.execution['order_types']) - {'MARKET', 'LIMIT'}
                or set(spec.execution['time_in_force']) - {'GTC'}):
            raise SafetyBlocked('unsupported Demo order type or time in force')
        for symbol in spec.symbols:
            self.session.symbol_context(symbol)
        funded = self.executor.capital_policy.qualify(spec, binding, allocation)
        allocation = dict(instance_id=binding['instance_id'],
                          allocation_id=funded['allocation_id'], budget_usdt=funded['capital'])
        key = 'demo:instance:' + binding['instance_id']
        metadata = dict(binding=binding, symbols=sorted(spec.symbols), allocation=allocation,
                        shorting=spec.execution['shorting'])
        saved = self.store.event_payload(key)
        if saved is None:
            self.store.record_metadata(key, metadata)
        elif decode(json.loads(saved)) != metadata:
            raise ValueError('Demo instance qualification changed')

    def pending_orders(self, account_id):
        """Read unmaterialized intents under the portfolio writer lock."""
        capital = self.executor.store.db
        for raw, in self.store.db.execute('SELECT payload FROM demo_instance_outbox WHERE completed=0'):
            accepted = decode(json.loads(raw))
            binding = accepted['receipt']['binding']
            if binding['account_id'] != account_id:
                continue
            for intent in accepted['intents']:
                if capital.execute('SELECT 1 FROM portfolio_orders WHERE id=?',
                                   (intent.client_order_id,)).fetchone() is None:
                    yield binding['instance_id'], intent, accepted.get('reservation_prices', {}).get(
                        intent.client_order_id, intent.limit_price)

    def pending_commitments(self, account_id):
        """Read the durable acceptance journal while the portfolio writer is locked."""
        commitments = {}
        for owner, intent, price in self.pending_orders(account_id):
            notional = intent.quantity * price if not intent.reduce_only else ZERO
            commitments[owner] = commitments.get(owner, ZERO) + notional
        from factorlab.trading.portfolio_execution import plan_identity
        for decision_id, raw in self.store.db.execute(
                'SELECT id,payload FROM demo_instance_outbox WHERE completed=0'):
            accepted = decode(json.loads(raw))
            binding = accepted['receipt']['binding']
            if binding['account_id'] != account_id or 'quantity_deltas' not in accepted:
                continue
            plan_id = plan_identity(account_id, binding['instance_id'],
                                    accepted['receipt']['event_id'], decision_id)
            if self.executor.store.plan(plan_id) is None:
                owner = binding['instance_id']
                commitments[owner] = commitments.get(owner, ZERO) + sum((
                    abs(delta) * accepted['target_prices'][symbol]
                    for symbol, delta in accepted['quantity_deltas'].items()), ZERO)
        return commitments

    def prepare_plan(self, decision_id, *, now):
        """Recover the same shared execution plan after durable receipt acceptance."""
        if self.executor is None:
            raise SafetyBlocked('shared PortfolioExecutor required')
        with self.executor.store.transaction():
            row = self.store.db.execute(
                'SELECT payload,completed FROM demo_instance_outbox WHERE id=?', (decision_id,)).fetchone()
            if row is None:
                raise SafetyBlocked('unknown accepted Demo decision')
            if row[1] == 2:
                return None
            accepted = decode(json.loads(row[0]))
            receipt = accepted['receipt']
            binding = receipt['binding']
            funded = self.executor.store.allocation(binding['account_id'], binding['instance_id'])
            if funded is None or funded['allocation_id'] != binding['allocation_id']:
                raise SafetyBlocked('instance requires its existing shared capital allocation')
            configured = decode(json.loads(self.store.event_payload('demo:instance:' + binding['instance_id'])))
            from factorlab.time_utils import utc_instant
            event = receipt['event']
            deadlines = [event['valid_until']] if event.get('valid_until') is not None else []
            task = event.get('task')
            if task is not None:
                deadlines.append(task['valid_until'])
            deadline = min(deadlines, key=utc_instant) if deadlines else None
            if 'quantity_deltas' in accepted:
                return self.executor.create(
                    account_id=binding['account_id'], strategy_id=binding['instance_id'],
                    strategy_version=receipt['package_id'], trading_session=receipt['event_id'],
                    weights={}, owned_symbols=configured['symbols'], now=accepted['accepted_at'],
                    rebalance_id=decision_id, quantity_deltas=accepted['quantity_deltas'],
                    submission_deadline=deadline,
                    signal_inputs=dict(input_identity=receipt['input_identity'],
                                       decision_equity=accepted['decision_equity']))
            return self.executor.create(
                account_id=binding['account_id'], strategy_id=binding['instance_id'],
                strategy_version=receipt['package_id'], trading_session=receipt['event_id'],
                weights={}, owned_symbols=configured['symbols'], now=now,
                rebalance_id=decision_id, signal_inputs=dict(input_identity=receipt['input_identity']),
                direct_orders=[(intent, accepted.get('reservation_prices', {}).get(
                    intent.client_order_id, intent.limit_price)) for intent in accepted['intents']],
                concurrent_direct_orders=receipt['decision']['kind'] == 'orders',
                submission_deadline=deadline, record_risk_rejection=True)

    def _prepare_or_reject(self, decision_id, *, now):
        try:
            return self.prepare_plan(decision_id, now=now)
        except (DirectOrderCapitalRejected, RiskRejected) as error:
            capital = self.executor.store
            with capital.transaction():
                raw, = self.store.db.execute('SELECT payload FROM demo_instance_outbox WHERE id=?',
                                             (decision_id,)).fetchone()
                accepted = decode(json.loads(raw))
                protocol_ids = self.session._protocol_ids()
                for intent in accepted['intents']:
                    if intent.client_order_id in protocol_ids or capital.db.execute(
                            'SELECT 1 FROM portfolio_orders WHERE id=?', (intent.client_order_id,)).fetchone():
                        raise SafetyBlocked('capital rejection cannot discard a prepared or dispatched order') from error
                accepted['rejection_reason'] = str(error)
                with self.store.transaction():
                    for intent in accepted['intents']:
                        event_id = 'demo:capital-rejection:' + intent.client_order_id
                        event = OrderEvent(intent.client_order_id, None, OrderStatus.REJECTED,
                                           ZERO, None, now, 'demo-local-capital-rejection', event_id)
                        self.store.record_metadata(event_id, event)
                    self.store.db.execute('UPDATE demo_instance_outbox SET completed=2,payload=? WHERE id=?',
                                          (dumps(accepted), decision_id))
            return None

    def dispatch_blocked(self, decision_id, accepted, *, now, expiry_cleanup=False):
        """Keep submission freezes distinct from resumable natural expiry cleanup."""
        from factorlab.trading.portfolio_execution import plan_identity
        receipt = accepted['receipt']
        binding = receipt['binding']
        plan = self.executor.store.plan(plan_identity(binding['account_id'], binding['instance_id'],
                                                      receipt['event_id'], decision_id))
        if plan is not None:
            if plan.get('retirement_mode') == 'UNSUBMITTED_ONLY':
                return True
            if plan.get('stop_reason') and not expiry_cleanup:
                return True
        event = receipt['event']
        if (receipt['decision']['kind'] in {'target_weight', 'target_weights'}
                and event.get('data_type') == 'closed_bar' and 'quantity_deltas' in accepted
                and event.get('task') is None):
            deadline = event.get('valid_until')
            return deadline is None
        return False

    def advance(self, decision_id, *, equity, quotes, rules, now):
        """Advance one accepted decision on the account owner's execution turn."""
        row = self.store.db.execute(
            'SELECT payload,completed FROM demo_instance_outbox WHERE id=?', (decision_id,)).fetchone()
        accepted = decode(json.loads(row[0]))
        if row[1] or self.dispatch_blocked(decision_id, accepted, now=now):
            return None
        from factorlab.time_utils import utc_instant
        event = accepted['receipt'].get('event', {})
        task = event.get('task')
        deadlines = [event.get('valid_until')]
        if task is not None:
            deadlines.append(task['valid_until'])
        if any(deadline is not None and utc_instant(deadline) <= utc_instant(now)
               for deadline in deadlines):
            return None
        from factorlab.trading.contracts import TERMINAL
        binding = accepted['receipt']['binding']
        for cancellation in accepted['cancellations']:
            client_id = cancellation['client_order_id']
            self.owners.require_cancel(client_id, instance_id=binding['instance_id'],
                                       allocation_id=binding['allocation_id'])
            row = self.executor.store.db.execute(
                'SELECT plan FROM portfolio_orders WHERE id=?', (client_id,)).fetchone()
            if row is None:
                original = next(key for key, raw in self.store.db.execute(
                    'SELECT id,payload FROM demo_instance_outbox ORDER BY rowid')
                    if any(intent.client_order_id == client_id
                           for intent in decode(json.loads(raw))['intents']))
                original_plan = self._prepare_or_reject(original, now=now)
                if original_plan is None:
                    continue
            else:
                original_plan = row[0]
            self.executor.cancel(original_plan, client_id)
            order = next(order for order in self.executor.store.orders(original_plan)
                if order['record'].snapshot.intent.client_order_id == client_id)
            if order['record'].snapshot.status not in TERMINAL or order['uncertain']:
                return None
        plan_id = self._prepare_or_reject(decision_id, now=now)
        if plan_id is None:
            return None
        from dataclasses import replace
        execution_quotes = {symbol: replace(quote, session=accepted['receipt']['event_id'])
                            for symbol, quote in quotes.items()}
        def refresh_quotes():
            refreshed = {}
            for symbol, quote in execution_quotes.items():
                book = self.session._fresh_book(symbol=symbol)
                refreshed[symbol] = replace(quote, bid=book['bidPrice'], ask=book['askPrice'],
                    event_at=book['time_utc'], received_at=self.session._now())
            return refreshed

        result = self.executor.run_once(plan_id, equity=equity, quotes=execution_quotes, rules=rules,
                                        now=now, refresh_quotes=refresh_quotes)
        if result.phase == 'COMPLETE':
            with self.store.transaction():
                self.store.db.execute('UPDATE demo_instance_outbox SET completed=1 WHERE id=?',
                                      (decision_id,))
        return result

    def execute(self, receipt):
        binding = receipt['binding']
        instance = binding['instance_id']
        raw = self.store.event_payload('demo:instance:' + instance)
        if raw is None:
            raise SafetyBlocked('Demo instance is not qualified')
        configured = decode(json.loads(raw))
        if configured['binding'] != binding:
            raise SafetyBlocked('Demo instance binding mismatch')
        decision = receipt['decision']
        key = 'demo:decision:' + identity((instance, receipt['package_id'], receipt['event_id']))
        existing = self.store.db.execute('SELECT payload FROM demo_instance_outbox WHERE id=?', (key,)).fetchone()
        if existing is not None:
            saved = decode(json.loads(existing[0]))
            if saved['receipt'] != receipt:
                raise SafetyBlocked('decision identity has conflicting content')
            return
        for pending, in self.store.db.execute('SELECT payload FROM demo_instance_outbox WHERE completed=0'):
            previous = decode(json.loads(pending))['receipt']
            if (previous['binding']['instance_id'] == instance
                    and (decision['kind'] != 'orders' or previous['decision']['kind'] != 'orders')):
                raise SafetyBlocked('instance must reconcile its previous decision before accepting another')
        symbols = set(configured['symbols'])
        futures_policy = self.executor.capital_policy.futures_margin_policy(binding['account_id'], instance)
        deltas, reservation_prices, target_prices = {}, {}, {}
        decision_equity = None
        if futures_policy is not None:
            account = self.executor.adapter.read_account()
            if not account.reconciled or account.account_id != binding['account_id']:
                raise SafetyBlocked('matching reconciled account required for signed decision')
            holdings = self.executor.store.holdings(binding['account_id'], instance)
            marks = {position.instrument_id: position.mark_price for position in account.positions}
            decision_equity = self.executor.store.cash(binding['account_id'], instance, reserve=False)
            decision_equity += sum((quantity * marks[symbol] for symbol, quantity in holdings.items()
                                    if quantity), ZERO)
            weighted_target = (decision['kind'] in {'target_weight', 'target_weights'}
                               and any(decision['targets'].values()))
            if weighted_target:
                decision_equity += self.executor._funding_adjustment(account, instance)
            if decision_equity <= ZERO and weighted_target:
                raise SafetyBlocked('nonzero weighted targets require positive strategy equity')
        intents = []
        if decision['kind'] == 'orders':
            from .demo_grid_context import native_orders
            existing_native = native_orders(self.store, binding, receipt['package_id'])
            for index, offered in enumerate(decision['orders']):
                if offered.client_order_id in existing_native:
                    raise SafetyBlocked('native order was already accepted by this instance package')
                if offered.instrument_id not in symbols or offered.market is not Market.BINANCE_USDM:
                    raise SafetyBlocked('order outside instance symbol declaration')
                if not configured['shorting'] and offered.side is Side.SELL and not offered.reduce_only:
                    raise SafetyBlocked('instance has not declared shorting')
                from dataclasses import replace
                intents.append(replace(offered, client_order_id='di' + identity((key, index))[:30]))
        else:
            for symbol, target in sorted(decision['targets'].items()):
                if symbol not in symbols:
                    raise SafetyBlocked('target outside instance symbol declaration')
                context = self.session.symbol_context(symbol)
                book = self.session._fresh_book(symbol=symbol)
                own = (holdings.get(symbol, ZERO) if futures_policy is not None
                       else self.owners.inventory(instance, symbol))
                kind = decision['kind']
                if kind in {'target_weight', 'target_weights'}:
                    if receipt['package_id'] == 'mailbox-target-v1':
                        capital = D(receipt['event']['task']['equity_usdt'])
                    elif futures_policy is not None:
                        capital = decision_equity
                    else:
                        capital = self.executor.store.allocation(binding['account_id'], instance)['capital']
                    target = capital * target / book['askPrice']
                elif kind == 'quantity_deltas':
                    target += own
                elif kind != 'target_quantities':
                    raise SafetyBlocked('unsupported instance decision kind')
                if target < 0 and not configured['shorting']:
                    raise SafetyBlocked('instance has not declared shorting')
                step = D(context.rules.filters['LOT_SIZE']['stepSize'])
                target = (target / step).to_integral_value(rounding=ROUND_DOWN) * step
                delta = target - own
                if not delta:
                    continue
                if futures_policy is not None:
                    deltas[symbol] = delta
                    target_prices[symbol] = book['askPrice'] if delta > ZERO else book['bidPrice']
                    continue
                if own and target * own < 0:
                    raise SafetyBlocked('flatten owned inventory before reversing direction')
                side = Side.BUY if delta > 0 else Side.SELL
                reduction = bool(own and delta * own < 0)
                price = self.session.limit_price(context.rules, side, book)
                intents.append(OrderIntent(Market.BINANCE_USDM, symbol, side, OrderType.LIMIT,
                    abs(delta), price, 'di' + identity((key, symbol))[:30],
                    position_side='BOTH', reduce_only=reduction))
        for intent in intents:
            if intent.order_type is OrderType.LIMIT:
                reservation_prices[intent.client_order_id] = intent.limit_price
            else:
                book = self.session._fresh_book(symbol=intent.instrument_id)
                reservation_prices[intent.client_order_id] = (
                    book['askPrice'] if intent.side is Side.BUY else book['bidPrice'])
        extra = dict(reservation_prices=reservation_prices)
        if futures_policy is not None and decision['kind'] != 'orders':
            extra.update(quantity_deltas=deltas, target_prices=target_prices,
                         decision_equity=decision_equity, accepted_at=account.observed_at)
        cancellations = decision['cancellations']
        for cancel in cancellations:
            if cancel['symbol'] not in symbols:
                raise SafetyBlocked('cancellation outside instance symbol declaration')
            self.owners.require_cancel(cancel['client_order_id'], instance_id=instance,
                                       allocation_id=binding['allocation_id'])
        # All acceptance writes are in the controller journal. The portfolio
        # transaction only serializes visibility with cash mutations and plan creation.
        capital = self.executor.store if self.executor is not None else None
        with (capital.transaction() if capital is not None else nullcontext(),
              self.store.transaction()):
            if capital is not None and capital.capital_balance(binding['account_id'], instance)[3]:
                raise SafetyBlocked('retired capital allocation')
            for intent in intents:
                self.owners.claim_in_transaction(intent, instance_id=instance, allocation_id=binding['allocation_id'])
            self.store.db.execute('INSERT INTO demo_instance_outbox(id,payload) VALUES(?,?)',
                (key, dumps(dict(receipt=receipt, intents=intents,
                    cancellations=cancellations, allocation=configured['allocation'], **extra))))
