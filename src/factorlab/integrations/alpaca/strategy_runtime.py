"""Instance event ownership and recovery over the shared Alpaca account runner."""
from dataclasses import replace
from decimal import Decimal
import pandas as pd
from hashlib import sha256
import json
import os
from pathlib import Path

from factorlab.errors import DataQualityError
from factorlab.strategies.events import StrategyInputUnavailable, validate_event
from factorlab.strategies.loader import StrategyWorkerError
from factorlab.strategies.model import ModelNotEffective
from factorlab.trading.storage import decode, dumps
from factorlab.trading.portfolio_execution import TERMINAL
from .cloud_execution import PreparationIncomplete
from .market_data.client import MarketDataError
from .scheduling import schedule_window


class AlpacaInstance:
    def __init__(self, root, binding, package_id, spec, runtime, runner, data, *, clock):
        self.root = Path(root)
        self.binding, self.package_id, self.spec = binding, package_id, spec
        self.runtime, self.runner, self.data, self.clock = runtime, runner, data, clock
        self.state = {'state': 'RECOVERING', 'instance_id': binding['instance_id']}

    def plans(self):
        rows = self.runner.store.db.execute(
            'SELECT id FROM portfolio_plans WHERE account=? AND strategy=? ORDER BY rowid',
            (self.binding['account_id'], self.binding['instance_id'])).fetchall()
        return [self.runner.store.plan(identity) for identity, in rows]

    def allocation(self, account):
        owner, store = self.binding['instance_id'], self.runner.store
        funding = store.allocation(self.binding['account_id'], owner)
        if funding is None or funding['allocation_id'] != self.binding['allocation_id']:
            raise ValueError('registered instance allocation required')
        allocation = dict(allocation_id=funding['allocation_id'], currency='USD',
                          capital=funding['capital'], cash=store.cash(account.account_id, owner),
                          positions=store.holdings(account.account_id, owner))
        if 'nav_adjustment' in self.spec.data.get('allocation_fields', ()):
            from factorlab.trading.equity_financing import EconomicCharges
            charges = EconomicCharges(store).adjustments(
                account.account_id, owner, currency='USD', through=account.observed_at)
            allocation['nav_adjustment'] = sum((charge.amount for charge in charges), Decimal(0))
        if 'margin_call' in self.spec.data.get('allocation_fields', ()):
            if account.official_equity is None or account.maintenance_margin is None:
                raise StrategyInputUnavailable('official equity and maintenance margin required')
            allocation['margin_call'] = account.official_equity < account.maintenance_margin
        return allocation

    def event(self, service, window, account):
        binding_key = [[field, self.binding[field]] for field in sorted(self.binding)]
        key = sha256(dumps([binding_key, self.package_id, window.event_id]).encode()).hexdigest()
        directory = self.root / 'events'
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination = directory / (key + '.json')
        signal_account_required = (
            self.spec.data.get('adjustment_basis') == 'yahoo_ratio'
            and {'margin_call', 'nav_adjustment'} <= set(self.spec.data.get('allocation_fields', ()))
            and self.spec.schedule.get('event') == 'session_open')
        if destination.exists():
            event = decode(json.loads(destination.read_text(encoding='utf-8')))
            if (signal_account_required
                    and not {'signal_allocation', 'execution_quantity_ratios'} <= event['context'].keys()):
                raise StrategyInputUnavailable('persisted event lacks historical signal account basis')
            return event
        orders = self.orders() if 'order_event' in self.spec.data['data_types'] else ()
        event = self.data.event(service, self.spec, self.binding, self.allocation(account), window,
                               owned_orders=orders)
        if signal_account_required:
            from .corporate_actions import execution_quantity_ratios
            from .signal_account import signal_allocation

            recorded_actions = (decode(json.loads(payload)) for payload, in self.runner.store.db.execute(
                'SELECT payload FROM portfolio_corporate_actions WHERE account=? AND strategy=?',
                (self.binding['account_id'], self.binding['instance_id'])))
            event['context']['execution_quantity_ratios'] = execution_quantity_ratios(
                self.runner.executor.adapter.http, service.calendar, self.spec.symbols,
                signal_cutoff=window.signal_cutoff, execution_at=account.observed_at,
                recorded_actions=recorded_actions)
            event['context']['signal_allocation'] = signal_allocation(
                self.runner.store, self.binding['account_id'], self.binding['instance_id'],
                window.signal_cutoff)
        if self.runner.store.capital_policy.equity_margin_policy(
                self.binding['account_id'], self.binding['instance_id']) is not None:
            fields = ('buying_power', 'regt_buying_power', 'non_marginable_buying_power',
                      'initial_margin', 'maintenance_margin', 'shorting_enabled', 'observed_at')
            event['account'].update({name: getattr(account, name) for name in fields
                                     if getattr(account, name, None) is not None})
            for source, target in (('equity', 'equity'), ('official_equity', 'equity'),
                                   ('cash', 'cash'), ('official_cash', 'cash'),
                                   ('multiplier', 'multiplier'), ('margin_multiplier', 'multiplier')):
                if getattr(account, source, None) is not None:
                    event['account'][target] = getattr(account, source)
        try:
            validate_event(event, self.spec)
        except ValueError as error:
            raise StrategyInputUnavailable(str(error)) from error
        if 'model' in self.runtime.strategy.binding:
            self.runtime.strategy.require_event_time(event['event_time'])
        temporary = destination.with_suffix('.tmp')
        with temporary.open('w', encoding='utf-8') as output:
            output.write(dumps(event) + '\n')
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(destination)
        return event

    def orders(self):
        result = []
        for plan in self.plans():
            for child in self.runner.store.orders(plan['id']):
                snapshot = child['record'].snapshot
                result.append(dict(symbol=snapshot.intent.instrument_id,
                    client_order_id=snapshot.intent.client_order_id, status=snapshot.status.value,
                    filled_quantity=snapshot.cumulative_filled_quantity, uncertain=child['uncertain']))
        return result

    def recover(self, service, session, *, reconcile_only=False):
        plans = self.plans()
        if plans:
            self.runner.report(plans[-1]['id'])
        for plan in self.plans():
            if plan['phase'] in {'COMPLETE', 'ABANDONED'}:
                continue
            request = plan['request']
            extended = request.get('extended_hours', False)
            if (request.get('pricing') == 'autonomous_limit' and not extended
                    and 'submission_deadline' not in request):
                request['submission_deadline'] = service.calendar.at(
                    pd.Timestamp(request['session']), 'close').tz_convert('UTC').to_pydatetime()
                self.runner.store.save_plan(plan)
            at = pd.Timestamp(self.clock())
            if extended:
                self.runner.reconcile_account(request['account'])
                original_session = pd.Timestamp(request['session'])
                _, expires_at = service.calendar.day_bounds(original_session)
                expired = at >= expires_at
            elif request.get('pricing') == 'autonomous_limit':
                expired = at >= request['submission_deadline']
            else:
                if session is None:
                    return False
                expired = request['session'] != str(session.date())
            if expired and (extended or request.get('pricing') == 'autonomous_limit'):
                result = self.runner.executor.expire(plan['id'])
                if result.phase != 'COMPLETE':
                    return False
                continue
            if expired:
                self.runner.report(plan['id'])
                for child in self.runner.store.orders(plan['id']):
                    if child['uncertain'] or child['record'].snapshot.status not in TERMINAL:
                        self.runner.executor.cancel(plan['id'],
                            child['record'].snapshot.intent.client_order_id)
                if any(child['uncertain'] or child['record'].snapshot.status not in TERMINAL
                       for child in self.runner.store.orders(plan['id'])):
                    return False
                self.runner.executor.abandon(plan['id'])
                continue
            if reconcile_only:
                continue
            quote_options = {}
            if extended:
                phase = service.calendar.phase_at(at, venue='alpaca')
                allowed = request.get('fill_phase_policy', {}).get('allowed_phases',
                    ('OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET'))
                if phase.phase not in allowed or phase.trading_date != original_session:
                    return False
                session = original_session
                quote_options['decision_window'] = (phase.start, phase.end)
                quote_options['allowed_phases'] = allowed
            symbols = request['owned']
            autonomous = request.get('pricing') == 'autonomous_limit'
            quotes = {} if autonomous else self.data.quotes(
                service, symbols, session=session, decision_at=self.clock(), **quote_options)
            rules = self.data.assets.rules(symbols,
                prices={symbol: quote.ask for symbol, quote in quotes.items() if quote.valid},
                fractional_quantities=self.spec.execution['fractional_quantities'])
            if extended:
                rules = {symbol: replace(rule, extended_hours=True) for symbol, rule in rules.items()}
            execution_quotes = {} if autonomous else lambda: self.data.quotes(
                service, symbols, session=session, decision_at=self.clock(), **quote_options)
            self.runner.run_once(plan['id'], quotes=execution_quotes, rules=rules)
            if self.runner.store.plan(plan['id'])['phase'] not in {'COMPLETE', 'ABANDONED'}:
                return False
        if reconcile_only:
            return all(plan['phase'] in {'COMPLETE', 'ABANDONED'} for plan in self.plans())
        self.runtime.recover()
        return True

    def tick(self, service, at, account):
        session = service.calendar.regular_session(at)
        if self.spec.execution.get('extended_hours', False):
            phase = service.calendar.phase_at(at, venue='alpaca')
            session = phase.trading_date
        if session is None:
            self.recover(service, session)
            self.state.update(state='WAITING_SESSION')
            return
        if not self.recover(service, session):
            self.state.update(state='PREVIOUS_TASK_RECONCILIATION_REQUIRED')
            return
        window = schedule_window(service.calendar, self.spec.schedule, at)
        if window is None:
            self.state.update(state='WAITING_EVENT')
            return
        try:
            event = self.event(service, window, account)
        except (PreparationIncomplete, StrategyInputUnavailable, DataQualityError, MarketDataError) as error:
            self.state.update(state='PREPARATION_INCOMPLETE', reason=str(error))
            return
        except ModelNotEffective as error:
            self.state.update(state='WAITING_MODEL_EFFECTIVE', reason=str(error))
            return
        try:
            self.runtime.decide(event)
        except (StrategyInputUnavailable, ModelNotEffective) as error:
            self.state.update(state='PREPARATION_INCOMPLETE', reason=str(error))
            return
        except StrategyWorkerError as error:
            self.state.update(state='STRATEGY_FAILED', reason=str(error))
            return
        self.recover(service, session)
        self.state.update(state='RUNNING', event_id=window.event_id, reason=None)
