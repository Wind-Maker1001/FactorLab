"""Closed-bar strategy composition over the admitted Demo execution path."""
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D

from factorlab.trading.contracts import OrderIntent, OrderType, Side, TERMINAL
from factorlab.trading.control import RiskRejected
from factorlab.trading.paper import Quote
from factorlab.trading.realtime import identity, PersistenceConflict
from factorlab.trading.strategy import ClosedBar
from factorlab.trading.target import target_quantity

from .execution import DemoExecutionGateway
from .protocol import SafetyBlocked
from .demo_session import DemoSession


class DemoStrategyRuntime:
    """The controller owns the strategy checkpoint and shared execution journal.

    Construction grants no write capability. Recovery is explicit and read-only;
    only a subsequent quote can consume a causal pending signal.
    """
    def __init__(self, controller, strategy, *, client_id_prefix='sg', expect=None,
                 max_notional=None, max_quantity=None, preview=False, runtime_namespace=None):
        self.session = controller if isinstance(controller, DemoSession) else None
        self.expect = expect
        self.runtime_namespace = runtime_namespace
        if self.session is not None:
            controller = self.session.controller
        if not isinstance(controller.broker, DemoExecutionGateway):
            raise ValueError('Demo execution gateway required')
        if not client_id_prefix or len(client_id_prefix) > 21:
            raise ValueError('client ID prefix must contain 1..21 characters')
        self.controller, self.strategy = controller, strategy
        self.gateway = controller.broker
        self.symbol = strategy.describe()['symbol']
        if self.symbol != self.gateway.rules.symbol:
            raise ValueError('strategy symbol differs from Demo rules')
        self.configuration = dict(strategy=strategy.describe(), client_id_prefix=client_id_prefix)
        for name, value in (('max_notional', max_notional), ('max_quantity', max_quantity)):
            if value is not None:
                value = D(value)
                if not value.is_finite() or value <= 0:
                    raise ValueError(name + ' must be finite and positive')
                self.configuration[name] = value
        if preview:
            self.configuration['preview'] = True
        self.strategy_id = identity(strategy.describe())
        self.gateway.bind_controller(controller)
        def initialize():
            runtime = self._runtime()
            if runtime and runtime['configuration'] != self.configuration:
                raise PersistenceConflict('Demo strategy deployment changed')
            if not runtime:
                runtime.update(configuration=self.configuration, bars=[], pending=None, status='PAUSED')
                runtime['enabled'] = True
        controller._atomic(initialize)

    def _runtime(self):
        if self.runtime_namespace is None:
            return self.gateway.state.runtime
        slots = self.gateway.state.runtime.setdefault('strategy_deployments', {})
        return slots.setdefault(self.runtime_namespace, {})

    def clear_pending(self, freshness_boundary=None):
        """Drop any unsubmitted target signal and optionally advance the freshness watermark."""
        def operation():
            runtime = self._runtime()
            runtime['pending'] = None
            if freshness_boundary is not None:
                previous = runtime.get('freshness_boundary')
                if previous is None or freshness_boundary > previous:
                    runtime['freshness_boundary'] = freshness_boundary
        self.controller._atomic(operation)

    def sync_reconciled(self):
        """Promote status to RUNNING when the shared account is already reconciled."""
        result = self.controller.account()
        if result.reconciled:
            def recovered():
                runtime = self._runtime()
                if runtime.get('enabled', True) and runtime['status'] != 'STOPPED':
                    runtime['status'] = 'RUNNING'
            self.controller._atomic(recovered)
        return result

    def activate(self, *, client_id_prefix, max_notional=..., max_quantity=..., preview=...):
        """Start a fresh campaign on a stopped checkpoint, retaining its journal."""
        if not client_id_prefix or len(client_id_prefix) > 21:
            raise ValueError('client ID prefix must contain 1..21 characters')
        configuration = dict(strategy=self.strategy.describe(), client_id_prefix=client_id_prefix)
        if max_notional is ...:
            max_notional = self.configuration.get('max_notional')
        if max_quantity is ...:
            max_quantity = self.configuration.get('max_quantity')
        if preview is ...:
            preview = self.configuration.get('preview', False)
        for name, value in (('max_notional', max_notional), ('max_quantity', max_quantity)):
            if value is not None:
                value = D(value)
                if not value.is_finite() or value <= 0:
                    raise ValueError(name + ' must be finite and positive')
                configuration[name] = value
        if preview:
            configuration['preview'] = True
        def activated():
            runtime = self._runtime()
            if runtime['status'] != 'STOPPED':
                raise SafetyBlocked('campaign activation requires a stopped strategy')
            self.controller.store.record_metadata('strategy-activation:' + identity((
                runtime['configuration'], configuration, self.controller.clock())),
                dict(kind='STRATEGY_ACTIVATION', previous_configuration=runtime['configuration'],
                     configuration=configuration, activated_at=self.controller.clock()))
            runtime.update(configuration=configuration, pending=None, status='PAUSED',
                           enabled=True, freshness_boundary=self.controller.clock())
        self.controller._atomic(activated)
        self.configuration = configuration

    def recover(self):
        """Query existing identities before permitting any new strategy order."""
        from time import perf_counter
        started = perf_counter()
        try:
            result = self.gateway.recover(self.controller)
        finally:
            if self.session is not None:
                self.session.last_recovery_seconds = perf_counter() - started
        if result.reconciled:
            if self.session is not None:
                self.session.last_reconciled_at = self.session._now()
            def recovered():
                runtime = self._runtime()
                if runtime.get('enabled', True) and runtime['status'] != 'STOPPED':
                    runtime['status'] = 'RUNNING'
            self.controller._atomic(recovered)
        return result

    def pause(self):
        def paused():
            runtime = self._runtime()
            if runtime['status'] != 'STOPPED':
                runtime.update(status='PAUSED', enabled=False)
        self.controller._atomic(paused)

    def resume(self):
        if self._runtime()['status'] == 'STOPPED':
            raise SafetyBlocked('stopped strategy deployment cannot resume')
        result = self.recover()
        if result.reconciled:
            self.controller._atomic(lambda: self._runtime().update(status='RUNNING', enabled=True))
        return result

    def stop(self):
        """Stop decisions without cancelling orders or liquidating positions."""
        self.controller._atomic(lambda: self._runtime().update(status='STOPPED', enabled=False, pending=None))

    def disconnect(self):
        self.gateway.adapter.disconnect()
        def pause():
            self.gateway.state.reconciled = False
            if self._runtime()['status'] != 'STOPPED':
                self._runtime()['status'] = 'PAUSED'
        self.controller._atomic(pause)

    def kill(self):
        self.controller.set_kill_switch(True)

    def historical_bar(self, bar):
        """Restore history without advancing target decisions or pending signals."""
        return self.closed_bar(bar, historical=True)

    def closed_bar(self, bar, *, historical=False):
        if not isinstance(bar, ClosedBar) or bar.symbol != self.symbol or bar.closed_at > self.controller.clock():
            raise ValueError('confirmed deployment bar required')
        expected_interval = self.strategy.describe().get('interval_seconds')
        if expected_interval is not None and bar.interval_seconds != expected_interval:
            raise ValueError('confirmed deployment bar interval mismatch')
        if not bar.complete:
            return False
        def operation():
            runtime = self._runtime()
            if runtime['status'] == 'STOPPED':
                return False
            bars, value = runtime['bars'], asdict(bar)
            if bars:
                previous = bars[-1]
                if bar.closed_at < previous['closed_at']:
                    return False
                if bar.closed_at == previous['closed_at']:
                    if not bar.same_market_data(ClosedBar(**previous)):
                        raise PersistenceConflict('closed bar identity conflict')
                    return False
                if bar.opened_at != previous['closed_at']:
                    runtime['status'] = 'PAUSED'
                    runtime['reason'] = 'BAR_SEQUENCE_GAP'
                    return False
            runtime.pop('reason', None)
            bars.append(value)
            del bars[:-self.strategy.history_limit]
            if historical:
                return True
            signal = self.strategy.signal([ClosedBar(**v) for v in bars], self.controller.clock())
            runtime['last_signal'] = asdict(signal)
            runtime['pending'] = (asdict(signal) if signal.status == 'SIGNAL'
                and signal.direction != 'HOLD' and ('freshness_boundary' not in runtime
                    or signal.input_watermark > runtime['freshness_boundary']) else None)
            self.controller.store.record_metadata('signal:' + signal.signal_id,
                dict(kind='STRATEGY_SIGNAL', **asdict(signal)))
            return True
        return self.controller._atomic(operation)

    def quote(self, quote):
        """Validate the trigger on receipt and executable book after account GETs."""
        if not isinstance(quote, Quote) or quote.instrument_id != self.symbol:
            raise ValueError('deployment quote required')
        received_at = self.controller.clock()
        state = self.gateway.state
        runtime = self._runtime()
        if (runtime['pending'] is None or runtime['status'] != 'RUNNING' or state.kill_switch
                or not self.gateway.read_account().reconciled
                or any(r.snapshot.status not in TERMINAL for r in state.orders.values())):
            book = None
        elif self.session is not None:
            book = self.session.prepare_limit_book()
        else:
            book = dict(askPrice=quote.price, bidPrice=quote.price, time_utc=quote.observed_at)
        def operation():
            state, runtime = self.gateway.state, self._runtime()
            current = state.quotes.get(self.symbol)
            if current is not None:
                if quote.observed_at < current.observed_at:
                    return None
                if quote.observed_at == current.observed_at and quote != current:
                    raise PersistenceConflict('quote identity conflict')
            if (runtime['pending'] is not None and runtime['status'] == 'RUNNING'
                    and not state.kill_switch and state.reconciled
                    and not any(r.snapshot.status not in TERMINAL for r in state.orders.values())
                    and (not timedelta(0) <= received_at - quote.observed_at <= timedelta(seconds=5)
                        or book is not None and not timedelta(0) <= self.controller.clock() - book['time_utc'] <= timedelta(seconds=5))):
                runtime['last_rejection'] = 'STALE_QUOTE'
                return None
            if current is None or quote.observed_at > current.observed_at:
                self.gateway.set_quote(quote)
            signal = runtime['pending']
            if signal is None:
                return None
            if self.controller.store.event_payload('target:' + signal['signal_id']) is not None:
                runtime['pending'] = None
                return None
            if state.kill_switch:
                runtime['last_rejection'] = 'KILL_SWITCH'
                return None
            if runtime['status'] != 'RUNNING' or not state.reconciled:
                runtime['last_rejection'] = 'RECONCILE_REQUIRED'
                return None
            if quote.observed_at <= signal['input_watermark'] or quote.observed_at < signal['generated_at']:
                return None
            expires_at = signal['input_watermark'] + timedelta(seconds=self.strategy.describe()['interval_seconds'])
            if (quote.observed_at >= expires_at or self.controller.clock() >= expires_at
                    or book is not None and book['time_utc'] >= expires_at):
                runtime.update(pending=None, last_rejection='SIGNAL_EXPIRED')
                return None
            if any(r.snapshot.status not in TERMINAL for r in state.orders.values()):
                runtime['last_rejection'] = 'OUTSTANDING_ORDER'
                return None
            facts = self.gateway.adapter.facts
            if facts is None or not self.gateway.adapter.reconciled:
                raise SafetyBlocked('Demo account reconciliation required')
            account = self.gateway.read_account()
            if not account.reconciled:
                runtime['last_rejection'] = 'RECONCILE_REQUIRED'
                return None
            if (book['time_utc'] <= signal['input_watermark']
                    or book['time_utc'] < signal['generated_at']):
                runtime['last_rejection'] = 'NONCAUSAL_BOOK'
                return None
            funds = facts.usdt()
            if funds['unrealizedProfit'] is None:
                raise SafetyBlocked('Demo equity UNKNOWN')
            balance = next(a for a in account.assets if a.currency == 'USDT')
            equity = balance.total + funds['unrealizedProfit']
            current = next((p.quantity for p in account.positions if p.instrument_id == self.symbol), D(0))
            if current < 0:
                runtime['last_rejection'] = 'LONG_ONLY_REQUIRED'
                return None
            lot = self.gateway.rules.filters['LOT_SIZE']
            step, minimum, maximum = (D(lot[name]) for name in ('stepSize', 'minQty', 'maxQty'))
            price = DemoSession.limit_price(self.gateway.rules, Side.BUY, book)
            target = target_quantity(equity=equity, weight=signal['target_weight'], price=price,
                budget_price=price, fee_rate=state.fee_rate, current=current,
                available=balance.available, step=step)
            if signal['direction'] == 'BUY' and (
                    ('max_notional' in self.configuration
                     and current * price > self.configuration['max_notional'])
                    or ('max_quantity' in self.configuration
                        and current > self.configuration['max_quantity'])):
                runtime['last_rejection'] = 'HOLDINGS_EXCEED_BUDGET'
                return None
            if target < current:
                price = DemoSession.limit_price(self.gateway.rules, Side.SELL, book)
                target = target_quantity(equity=equity, weight=signal['target_weight'], price=price,
                    budget_price=price, fee_rate=state.fee_rate, current=current,
                    available=balance.available, step=step)
            if 'max_notional' in self.configuration:
                target = min(target, self.configuration['max_notional'] / price)
            if 'max_quantity' in self.configuration:
                target = min(target, self.configuration['max_quantity'])
            target = (target // step) * step if step else target
            delta = target - current
            runtime['target_position'] = dict(signal_id=signal['signal_id'], quantity=target, current=current)
            runtime['pending'] = None
            key = self.configuration['client_id_prefix'] + identity((self.configuration, signal['signal_id']))[:36 - len(self.configuration['client_id_prefix'])]
            outcome = dict(kind='TARGET_ORDER', signal_id=signal['signal_id'], client_order_id=key,
                           target_position=target, quantity=abs(delta))
            intent = None
            if not delta:
                outcome.update(kind='TARGET_ALREADY_MET')
            elif abs(delta) < minimum or abs(delta) > maximum:
                outcome.update(kind='TARGET_REJECTED', reason='TARGET_ORDER_FILTER')
            else:
                side = Side.BUY if delta > 0 else Side.SELL
                intent = OrderIntent(state.market, self.symbol, side, OrderType.LIMIT, abs(delta),
                    DemoSession.limit_price(self.gateway.rules, side, book), key,
                    position_side='BOTH', reduce_only=side is Side.SELL)
                notional = intent.quantity * intent.limit_price
                reason = None
                if (('max_notional' in self.configuration
                        and notional > self.configuration['max_notional'])
                        or ('max_quantity' in self.configuration
                            and intent.quantity > self.configuration['max_quantity'])):
                    reason = 'TARGET_ORDER_BUDGET'
                minimum_notional = self.gateway.rules.filters.get('MIN_NOTIONAL')
                notional_filter = self.gateway.rules.filters.get('NOTIONAL')
                if (not intent.reduce_only and minimum_notional is not None
                        and notional < D(minimum_notional['notional'])):
                    reason = 'MIN_NOTIONAL'
                if notional_filter is not None:
                    if not intent.reduce_only and notional < D(notional_filter['minNotional']):
                        reason = 'MIN_NOTIONAL'
                    if notional > D(notional_filter['maxNotional']):
                        reason = 'MAX_NOTIONAL'
                outcome.update(intent=asdict(intent))
                if reason is not None:
                    runtime['last_rejection'] = reason
                    outcome.update(kind='TARGET_REJECTED', reason=reason)
                    intent = None
                else:
                    outcome.update(submission='PREVIEW' if self.configuration.get('preview') else 'DECIDED')
                    if self.configuration.get('preview'):
                        intent = None
            outcome.update(strategy_id=self.strategy_id, budget=dict(
                max_notional=self.configuration.get('max_notional'),
                max_quantity=self.configuration.get('max_quantity'), equity=equity,
                available=balance.available, fee_rate=state.fee_rate, price=price))
            self.controller.store.record_metadata('target:' + signal['signal_id'], outcome)
            runtime['last_order'] = outcome
            return intent
        intent = self.controller._atomic(operation)
        if intent is None:
            return None
        try:
            if self.session is not None:
                if self.expect is not None:
                    self.expect(intent.client_order_id, intent.side, intent.quantity)
                self.session.submit_intent(intent, book=book)
                return self.gateway.state.confirmations.get(intent.client_order_id)
            return self.controller.submit(intent)
        except RiskRejected as error:
            def rejected():
                outcome = self._runtime()['last_order']
                outcome.update(kind='TARGET_REJECTED', reason=error.decision.reason)
                self.controller.store.record_metadata('target-rejection:' + outcome['signal_id'], outcome)
            self.controller._atomic(rejected)
            return None
