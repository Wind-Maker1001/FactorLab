"""Causal regime budgets on the confirmation-driven Grid execution seam."""
from copy import deepcopy
import math
from types import MappingProxyType

import numpy as np
import pandas as pd

from factorlab.strategies.grid_execution import (
    D, GridExecution, _CHECKPOINT, _fingerprint, _paper_snapshot,
)
from factorlab.trading.contracts import OrderStatus, Side, ZERO


class RegimeBudgetPolicy:
    required_fields = ('close',)
    warmup_sessions = 25
    table = {
        'low_up': (1., 1., False), 'low_down': (.75, .75, False),
        'high_up': (.75, .50, False), 'high_down': (.50, .25, True),
    }

    def __init__(self, volatility_threshold, policy='dynamic', static_scale=1.):
        if not math.isfinite(volatility_threshold) or volatility_threshold < 0:
            raise ValueError('nonnegative finite volatility threshold required')
        if policy not in {'dynamic', 'static', 'neutral'}:
            raise ValueError('unknown budget policy')
        if not math.isfinite(static_scale) or not 0 <= static_scale <= 1:
            raise ValueError('static scale must be between zero and one')
        self.volatility_threshold = volatility_threshold
        self.policy, self.static_scale = policy, static_scale

    def generate_targets(self, bars, calendar):
        returns = np.diff(np.log(bars.close.to_numpy(dtype=float)[-25:]))
        state = ('high' if returns.std(ddof=1) > self.volatility_threshold else 'low')
        state += '_up' if returns.sum() >= 0 else '_down'
        inventory, entry, pause = self.table[state]
        if self.policy != 'dynamic':
            inventory = entry = self.static_scale if self.policy == 'static' else 1.
            pause = False
        return pd.DataFrame([dict(date=calendar[-1], symbol=bars.symbol.iloc[-1],
                                  target_weight=inventory, entry_factor=entry,
                                  pause_buys=pause, state=state)])


class FrozenScheduleBudgetPolicy:
    """Exact UTC bar-open decisions, computed externally from available history."""
    __slots__ = ('_rows', '_identity')
    policy = 'schedule'
    required_fields = ('close',)
    warmup_sessions = 0

    def __init__(self, schedule):
        fields = ['target_weight', 'entry_factor', 'pause_buys', 'state']
        frame = schedule.loc[:, fields].copy(deep=True)
        frame.index = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
        if (frame.empty or frame.index.hasnans or frame.index.has_duplicates
                or not frame.index.is_monotonic_increasing):
            raise ValueError('schedule requires unique strictly increasing UTC timestamps')
        for field in fields[:2]:
            frame[field] = pd.to_numeric(frame[field])
            if not (np.isfinite(frame[field]) & frame[field].between(0, 1)).all():
                raise ValueError('schedule budget factors must be finite and in [0, 1]')
        if not frame.pause_buys.map(lambda value: isinstance(value, (bool, np.bool_))).all():
            raise ValueError('schedule pause_buys must be boolean')
        if not frame.state.map(lambda value: isinstance(value, str) and bool(value)).all():
            raise ValueError('schedule state must be a nonempty string')
        object.__setattr__(self, '_rows', MappingProxyType({key: tuple(row) for key, row in
            zip(frame.index, frame.itertuples(index=False, name=None))}))
        object.__setattr__(self, '_identity', _fingerprint([
            dict(time=key.isoformat(), values=value) for key, value in self._rows.items()]))

    def __setattr__(self, name, value):
        raise AttributeError('frozen schedule policy')

    def __deepcopy__(self, memo):
        return self

    def generate_targets(self, bars, calendar):
        key = pd.Timestamp(calendar[-1])
        key = key.tz_localize('UTC') if key.tzinfo is None else key.tz_convert('UTC')
        target = dict(zip(('target_weight', 'entry_factor', 'pause_buys', 'state'), self._rows[key]))
        return pd.DataFrame([dict(date=calendar[-1], symbol=bars.symbol.iloc[-1], **target)])

    def definition(self):
        return dict(policy=self.policy, schedule_hash=self._identity, rows=len(self._rows))


class BudgetGrid(GridExecution):
    def __init__(self, *args, seed_prices, volatility_threshold=None, policy='dynamic',
                 static_scale=1., budget_policy=None, research_event_journal=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.research_event_journal = research_event_journal
        self._journaled_budget_events = 0
        self._budget_journal_hash = None
        prices = tuple(float(p) for p in seed_prices)
        if len(prices) < 25 or any(not math.isfinite(p) or p <= 0 for p in prices):
            raise ValueError('at least 25 positive finite seed closes required')
        self.budget_policy = (RegimeBudgetPolicy(volatility_threshold, policy, static_scale)
                              if budget_policy is None else deepcopy(budget_policy))
        self.seed_prices = prices
        self.budget_prices = list(prices[-25:])
        self.budget_events = []
        self.inventory_multiplier = self.entry_factor = D(1)
        self.pause_buys = False
        self.budget_state = None

    def _stage(self):
        staged = super()._stage()
        staged.budget_prices = self.budget_prices.copy()
        staged.budget_events = (self.budget_events.copy() if self.research_event_journal
                                else deepcopy(self.budget_events))
        staged.budget_policy = deepcopy(self.budget_policy)
        return staged

    @property
    def inventory_cap(self):
        return D(self.config.max_inventory) * self.rules.quantity_unit * self.inventory_multiplier

    def _pending_buys(self):
        return [o for o in self.active if o.intent.side == Side.BUY]

    def _new_reservations(self):
        return sum(((o.intent.quantity - o.cumulative_filled_quantity)
                    * max(self.price, o.intent.limit_price or self.price)
                    + self.estimated_cost(Side.BUY, max(self.price, o.intent.limit_price or self.price),
                        o.intent.quantity - o.cumulative_filled_quantity)
                    for o in self._pending_buys() if o.status == OrderStatus.NEW), ZERO)

    def _order_cap(self, target):
        return D(self.config.quantity) * self.rules.quantity_unit * D(target) * self.entry_factor

    def _propose(self, side, target, quantity, level=-1, market=False):
        if side == Side.BUY and getattr(self.budget_policy, 'policy', None) != 'neutral':
            if self.pause_buys:
                return
            pending = sum((o.intent.quantity - o.cumulative_filled_quantity
                           for o in self._pending_buys()), ZERO)
            quantity = min(quantity, self._order_cap(target) / D(target),
                           max(ZERO, self.inventory_cap - self.account.inventory - pending))
            valuation = self.price if market else D(target)
            capacity = (D(self.config.max_cash_committed) * self.inventory_multiplier
                        - self.account.committed - self._new_reservations())
            unit_cost = valuation + self.estimated_cost(Side.BUY, valuation, self.rules.step_size) / self.rules.step_size
            quantity = min(quantity, max(ZERO, capacity / unit_cost))
        return super()._propose(side, target, quantity, level, market)

    def _account_risk(self):
        super()._account_risk()
        if (getattr(self.budget_policy, 'policy', None) != 'neutral' and self.state in {'RUNNING', 'PAUSED'}
                and self.account.inventory > self.inventory_cap):
            self._risk('REGIME_INVENTORY_BUDGET', exit_position=True)

    def _observe(self, event, account):
        self._validate_account(account)
        self._check_observation(event)
        calendar = pd.date_range(end=pd.Timestamp(event['time']), periods=len(self.budget_prices), freq='h')
        frame = pd.DataFrame(dict(date=calendar, symbol=self.instrument_id, close=self.budget_prices))
        target = self.budget_policy.generate_targets(frame, calendar).iloc[-1]
        self.inventory_multiplier, self.entry_factor = D(target.target_weight), D(target.entry_factor)
        self.pause_buys, self.budget_state = bool(target.pause_buys), str(target.state)
        # The selected budget must also govern the initial seed and confirmations.
        self.account, self.price, self.timestamp = account, event['price'], pd.Timestamp(event['time'])
        pending = self._pending_buys()
        total_quantity = sum((o.intent.quantity - o.cumulative_filled_quantity for o in pending), ZERO)
        over_cap = account.inventory + total_quantity > self.inventory_cap
        over_cash = account.committed + self._new_reservations() > D(self.config.max_cash_committed) * self.inventory_multiplier
        for order in pending if getattr(self.budget_policy, 'policy', None) != 'neutral' else ():
            remaining = order.intent.quantity - order.cumulative_filled_quantity
            if (self.pause_buys or over_cap or over_cash
                    or remaining * (order.intent.limit_price or self.price) > self._order_cap(order.intent.limit_price or self.price)):
                self.cancellations.add(order.intent.client_order_id)
        self._account_risk()
        super()._observe(event, account)
        self.budget_events.append(dict(time=event['time'], state=self.budget_state,
            inventory_cap=str(self.inventory_cap), order_cap=str(self._order_cap(self.price)),
            inventory=str(account.inventory), pending_quantity=str(sum((
                o.intent.quantity - o.cumulative_filled_quantity for o in self._pending_buys()), ZERO)),
            pause_buys=self.pause_buys, trigger=self.reason,
            cancellations=sorted(self.cancellations)))
        if event['completed_bar']:
            self.budget_prices = (self.budget_prices + [float(event.get('close', event['price']))])[-25:]

    def deployment(self):
        policy = self.budget_policy
        if isinstance(policy, RegimeBudgetPolicy):
            definition = dict(volatility_threshold=policy.volatility_threshold,
                              policy=policy.policy, static_scale=policy.static_scale)
        else:
            definition = dict(policy_type=f'{type(policy).__module__}.{type(policy).__qualname__}',
                definition=policy.definition() if hasattr(policy, 'definition') else deepcopy(vars(policy)))
        if self.research_event_journal:
            definition = definition | dict(research_event_journal=True)
        return super().deployment() | dict(regime_budget=definition | dict(seed_prices=list(self.seed_prices)))

    def _paper_deployment(self, controller):
        if self.research_event_journal:
            self._budget_store = controller.store
            self._budget_store.db.execute('CREATE TABLE IF NOT EXISTS grid_budget_events ('
                'deployment TEXT NOT NULL, sequence INTEGER NOT NULL, payload TEXT NOT NULL, '
                'PRIMARY KEY(deployment, sequence))')
        return super()._paper_deployment(controller)

    def _write_checkpoint(self, state, cursor, deployment):
        if self.research_event_journal:
            from factorlab.trading.storage import dumps
            for index in range(self._journaled_budget_events, len(self.budget_events)):
                item = self.budget_events[index]
                self._budget_store.db.execute('INSERT INTO grid_budget_events VALUES(?,?,?)',
                    (self.deployment_id, index, dumps(item)))
                self._budget_journal_hash = _fingerprint([self._budget_journal_hash, item])
            self._journaled_budget_events = len(self.budget_events)
        super()._write_checkpoint(state, cursor, deployment)
        saved = state.runtime[_CHECKPOINT]
        saved['checkpoint']['regime_budget'] = dict(prices=self.budget_prices,
            events=(None if self.research_event_journal else self.budget_events),
            inventory_multiplier=self.inventory_multiplier,
            entry_factor=self.entry_factor, pause_buys=self.pause_buys, state=self.budget_state)
        if self.research_event_journal:
            saved['checkpoint']['regime_budget'].update(
                journal_count=self._journaled_budget_events, journal_hash=self._budget_journal_hash)
        self._revision = saved['revision'] = _fingerprint(saved['checkpoint'])

    def restore(self, controller):
        staged = self._stage()
        staged._restore_budget(controller)
        self.__dict__ = staged.__dict__

    def _restore_budget(self, controller):
        super().restore(controller)
        with _paper_snapshot(controller) as (broker, store):
            _, payload = self._read_checkpoint(broker.state, store.event_cursor(), self._paper_deployment(controller))
            budget = payload['regime_budget']
            self.budget_prices, self.budget_events = budget['prices'], budget['events']
            if budget.get('journal_count') is not None:
                from factorlab.trading.storage import decode
                import json
                self._journaled_budget_events = budget['journal_count']
                self.budget_events = []
                journal_hash = None
                rows = store.db.execute(
                    'SELECT sequence,payload FROM grid_budget_events WHERE deployment=? ORDER BY sequence',
                    (self.deployment_id,))
                for expected, (sequence, encoded) in enumerate(rows):
                    if sequence != expected:
                        raise ValueError('corrupt Grid budget event journal')
                    item = decode(json.loads(encoded))
                    self.budget_events.append(item)
                    journal_hash = _fingerprint([journal_hash, item])
                if len(self.budget_events) != self._journaled_budget_events:
                    raise ValueError('corrupt Grid budget event journal')
                if journal_hash != budget['journal_hash']:
                    raise ValueError('corrupt Grid budget event journal')
                self._budget_journal_hash = journal_hash
            self.inventory_multiplier, self.entry_factor = budget['inventory_multiplier'], budget['entry_factor']
            self.pause_buys, self.budget_state = budget['pause_buys'], budget['state']


def make_budget_factory(*, seed_prices: list[float], volatility_threshold: float = None,
                        policy='dynamic', static_scale: float = 1.0, budget_policy=None,
                        research_event_journal=False):
    prices = tuple(seed_prices)

    def factory(config, rules, **kwargs):
        return BudgetGrid(config, rules, volatility_threshold=volatility_threshold,
                          seed_prices=prices, policy=policy, static_scale=static_scale,
                          budget_policy=budget_policy,
                          research_event_journal=research_event_journal, **kwargs)

    return factory


def make_schedule_budget_factory(schedule, seed_prices, *, research_event_journal=False):
    return make_budget_factory(seed_prices=seed_prices,
                               budget_policy=FrozenScheduleBudgetPolicy(schedule),
                               research_event_journal=research_event_journal)
