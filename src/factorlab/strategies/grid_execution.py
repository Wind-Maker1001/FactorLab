"""Confirmation-driven, long-only grid seam; no matching or economic posting.

The caller owns account valuation and execution. Quantity units explicitly map
legacy grid units to base-asset/contract units; spot cash is never inferred from
a futures wallet. Paper simulation admits turnover before authoritative posting.
"""
from collections import deque
from contextlib import contextmanager
from copy import copy
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
import re

from factorlab.backtest.fees import FeeRule, FeeSchedule
from factorlab.trading.contracts import (
    FundingEvent, Market, OrderIntent, OrderSnapshot, OrderStatus, OrderType, Side, TERMINAL, ZERO, decimal_value,
)
from factorlab.trading.paper import Quote
from factorlab.trading.control import RiskRejected
from factorlab.trading.state import OrderRecord, advance, unknown
from factorlab.trading.storage import dumps
from .grid import GridStrategy, _parse_naive_timestamp


_CHECKPOINT = 'grid_execution'
_CHECKPOINT_VERSION = 5
_MAX_WORKING_ORDERS = 1000  # The PaperStore order budget.
_MAX_ATR_WINDOW = 4096
_DECISION_FIELDS = (
    'price', 'prices', 'center', 'state', 'reason', 'peak', 'sequence', 'last_rebuild',
    'rebuilds', 'previous_close', 'issued_orders', 'delivery', 'last_input', 'conflict',
    'expiry_reseeds', 'last_expiry_reseed', 'pending_expiry_reseed', 'reseed_bar_ready',
    'expiry_seed_submitting', 'reverse_remainders',
    'withdrawn_orders', 'seed_needed', 'reseed_bar_pending', 'exit_orders',
)


def D(value):
    return Decimal(str(value))


def _fingerprint(value):
    return sha256(dumps(value).encode()).hexdigest()


def validate_identity(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value):
        raise ValueError('invalid identity')


@dataclass(frozen=True)
class GridRules:
    quantity_unit: Decimal
    step_size: Decimal
    tick_size: Decimal
    min_quantity: Decimal
    min_notional: Decimal

    def __post_init__(self):
        for name in ('quantity_unit', 'step_size', 'tick_size'):
            decimal_value(getattr(self, name), name, positive=True)
        for name in ('min_quantity', 'min_notional'):
            decimal_value(getattr(self, name), name)


@dataclass(frozen=True)
class GridAccount:
    """Authoritative risk projection, in quote currency and explicit quantity units.

    equity includes unrealized PnL; committed includes existing entry capital
    and all pending opening reservations. available excludes broker reservations.
    turnover is confirmed gross filled notional since the deployment baseline.
    """
    inventory: Decimal
    available: Decimal
    equity: Decimal
    committed: Decimal
    turnover: Decimal
    account_id: str
    instrument_id: str
    market: Market
    reconciled: bool = True

    def __post_init__(self):
        validate_identity(self.account_id)
        validate_identity(self.instrument_id)
        if type(self.reconciled) is not bool or not isinstance(self.market, Market):
            raise ValueError('invalid account state')
        for name in ('inventory', 'available', 'equity', 'committed', 'turnover'):
            decimal_value(getattr(self, name), name)


def _historical_turnover(store, *, after=0):
    filled = {}
    turnover = ZERO
    for cursor, event in store.order_events():
        delta = event.cumulative_filled_quantity - filled.get(event.client_order_id, ZERO)
        if cursor > after and delta:
            turnover += delta * event.fill_price
        filled[event.client_order_id] = event.cumulative_filled_quantity
    return turnover


def project_paper_account(controller, instrument_id, *, allow_shared=False):
    """Project the controller's account with gross turnover since account inception."""
    with _paper_snapshot(controller) as (broker, store):
        return _project_paper_account(
            broker, instrument_id, _historical_turnover(store), allow_shared=allow_shared,
        )


@contextmanager
def _paper_snapshot(controller):
    store = controller.store
    with store.transaction():
        broker = copy(controller.broker)
        broker.state = store.load()
        yield broker, store


def _project_paper_account(broker, instrument_id, turnover, *, allow_shared=False):
    state = broker.state
    if allow_shared:
        if instrument_id not in state.instruments:
            raise ValueError('instrument missing from shared account')
    elif set(state.instruments) != {instrument_id}:
        raise ValueError('dedicated single-instrument account required')
    snapshot = broker.read_account()
    instrument = state.instruments[instrument_id]
    asset = next(a for a in snapshot.assets if a.currency == instrument.quote_currency)
    position = state.positions.get(instrument_id)
    inventory = position.quantity if position else ZERO
    if inventory < 0:
        raise ValueError('long-only Grid cannot project short inventory')
    entry = inventory * position.entry_price if position else ZERO
    mark = inventory * position.mark_price if position else ZERO
    futures = state.market == Market.BINANCE_USDM
    equity = asset.total + (mark - entry if futures else mark)
    committed = asset.reserved if futures else entry + asset.reserved
    return GridAccount(inventory, asset.available, equity, committed, turnover,
        snapshot.account_id, instrument_id, state.market,
        reconciled=snapshot.reconciled and not any(o.reconcile_required for o in snapshot.open_orders))


def _observation(event):
    validate_identity(event['id'])
    try:
        timestamp = _parse_naive_timestamp(event['time'])
    except (TypeError, ValueError) as exc:
        raise ValueError('ordered timezone-free observations required') from exc
    price = D(event['price'])
    decimal_value(price, 'price', positive=True)
    close_only = event.get('scenario') == 'CLOSE_ONLY_SCENARIO'
    volume = None if close_only else event['volume']
    if not close_only and (type(volume) is not int or volume < 0):
        raise ValueError('invalid volume')
    completed_bar = event.get('completed_bar', False)
    if type(completed_bar) is not bool:
        raise ValueError('invalid completed_bar')
    action = event.get('action', 'observe')
    if action not in {'observe', 'cancel'}:
        raise ValueError('invalid action')
    observation = dict(id=event['id'], time=timestamp.isoformat(), price=price,
                       volume=volume, action=action, completed_bar=completed_bar)
    reseed_withdrawn = event.get('reseed_withdrawn', False)
    if type(reseed_withdrawn) is not bool:
        raise ValueError('invalid reseed_withdrawn')
    if reseed_withdrawn:
        observation['reseed_withdrawn'] = True
    if 'source_bar' in event:
        observation['source_bar'] = dict(event['source_bar'])
    if action == 'cancel':
        observation['order_id'] = event['order_id']
        validate_identity(observation['order_id'])
    if close_only:
        observation['scenario'] = 'CLOSE_ONLY_SCENARIO'
    if completed_bar and not close_only:
        high, low, close = (D(event[key]) for key in ('high', 'low', 'close'))
        for value in (high, low, close):
            decimal_value(value, 'OHLC', positive=True)
        if not low <= close <= high or price != close:
            raise ValueError('invalid OHLC')
        observation.update(high=high, low=low, close=close)
    return observation


class GridConfirmationConflict(ValueError):
    """The Grid deployment is blocked pending resolution by its authority."""


class GridExecution:
    """Order proposals and cancellation requests, updated only by confirmations.

    Delivery numbers order all commands within one deployment. Paper commands
    publish working state only after the authoritative account transaction commits.
    """
    grid_prices = GridStrategy.grid_prices

    def __init__(self, config, rules, *, deployment_id, account_id, market, instrument_id,
                 initial_equity, fee_rate=None, fees=None, max_exit_quantity=None,
                 continuous_capacity=False):
        validate_identity(deployment_id)
        validate_identity(account_id)
        validate_identity(instrument_id)
        if len(deployment_id) > 48 or not isinstance(market, Market):
            raise ValueError('invalid Grid deployment')
        if type(continuous_capacity) is not bool:
            raise ValueError('continuous_capacity must be a bool')
        self.continuous_capacity = continuous_capacity
        self._deployment_continuous_capacity = continuous_capacity
        if ((not continuous_capacity and config.levels >= _MAX_WORKING_ORDERS)
                or (config.mode == 'atr' and config.atr_window > _MAX_ATR_WINDOW)):
            raise ValueError('Grid range or ATR window exceeds the checkpoint budget')
        decimal_value(initial_equity, 'initial_equity', positive=True)
        if fee_rate is not None:
            decimal_value(fee_rate, 'fee_rate')
        self.fees = fees or FeeSchedule([FeeRule('1900-01-01',
            commission_bps=config.fee_bps if fee_rate is None else float(fee_rate * 10000),
            minimum_commission_cny=0, slippage_bps=config.slippage_bps)])
        if max_exit_quantity is not None:
            decimal_value(max_exit_quantity, 'max_exit_quantity', positive=True)
        self.max_exit_quantity = max_exit_quantity
        self.timestamp = None
        self.config, self.rules = config, rules
        self.deployment_id = deployment_id
        self.account_id, self.market, self.instrument_id = account_id, market, instrument_id
        self.initial_equity = self.peak = initial_equity
        self.prices = self.grid_prices(config.lower, config.upper)
        self.center, self.price = config.initial_price, D(config.initial_price)
        self.sequence = self.last_rebuild = self.rebuilds = 0
        self.state = 'WARMUP' if config.mode == 'atr' else 'RUNNING'
        self.reason = None
        self.true_ranges, self.previous_close = deque(maxlen=config.atr_window), None
        self.records = {}
        self.withdrawn_orders = {}
        self.seed_needed = self.reseed_bar_pending = False
        self.reverse_remainders = {}
        self.orders, self.targets, self.levels, self.created = {}, {}, {}, {}
        self.cancellations, self.expirations = set(), set()
        self.exit_orders, self.exit_cancellations = [], set()
        self.pending_rebuild = None
        self.expiry_reseeds = self.last_expiry_reseed = 0
        self.pending_expiry_reseed = None
        self.reseed_bar_ready = self.expiry_seed_submitting = False
        self.pending_bar = None
        self.account = None
        self.issued_orders = self.delivery = 0
        self.last_input = self.conflict = None
        self._turnover = ZERO
        self._revision = self._baseline = None
        self._authority_order_cache = {}
        self._authority_pages = {}

    def _stage(self):
        staged = copy(self)
        for name in ('records', 'orders', 'targets', 'levels', 'created',
                     'cancellations', 'expirations', 'exit_orders', 'exit_cancellations',
                     'true_ranges', 'reverse_remainders', 'withdrawn_orders'):
            setattr(staged, name, getattr(self, name).copy())
        return staged

    @property
    def active(self):
        return list(self.orders.values())

    _BREAKOUT_REASONS = ('BREAKOUT', 'BREAKOUT_REBUILD_INTERVAL')
    _LIMIT_EXIT_REASONS = (
        'BREAKOUT',
        'BREAKOUT_REBUILD_INTERVAL',
        'FUNDING_SPIKE_EXIT',
        'FUNDING_EXTREME_EXIT',
        'FUNDING_AGE_EXIT',
        'FUNDING_MARGIN_EXHAUSTED',
    )

    @property
    def closed_by_breakout(self):
        """A latched range termination can be replaced once external exposure is settled."""
        return self.state in ('PAUSED', 'EXITED') and self.reason in self._BREAKOUT_REASONS

    @property
    def closed_for_limit_exit(self):
        """A latched termination eligible for the unified F11 reduce-only LIMIT exit & F08 rotation."""
        return self.state in ('PAUSED', 'EXITED') and self.reason in self._LIMIT_EXIT_REASONS

    def estimated_cost(self, side, price, quantity):
        """Reserve one minimum-fee execution per quantity step, not one per order."""
        unit = self.rules.step_size
        count = quantity / unit
        return D(self.fees.calculate(self.timestamp, side.value.lower(), float(price * unit)).total) * count

    def _can_propose(self):
        return (self.conflict is None and self.account is not None and self.account.reconciled
                and not any(o.reconcile_required or o.status == OrderStatus.UNKNOWN for o in self.active))

    def propose(self, side, target, quantity, level=-1, market=False):
        self._require_external()
        return self._propose(side, target, quantity, level, market)

    def _propose(self, side, target, quantity, level=-1, market=False):
        if not self._can_propose() or not (
                self.state == 'RUNNING' or
                (self.state == 'EXITING' and market and side == Side.SELL)):
            return
        r, a, c = self.rules, self.account, self.config
        if market and side == Side.SELL and self.max_exit_quantity is not None:
            quantity = min(quantity, self.max_exit_quantity)
        quantity = (quantity / r.step_size).to_integral_value(rounding=ROUND_FLOOR) * r.step_size
        target = D(target)
        price = (target / r.tick_size).to_integral_value(
            rounding=ROUND_FLOOR if side == Side.BUY else ROUND_CEILING) * r.tick_size
        valuation = self.price if market else price
        if quantity < max(r.min_quantity, D(c.minimum_quantity) * r.quantity_unit) or quantity <= 0:
            return
        if (not market and price < D(c.minimum_price)) or quantity * valuation < r.min_notional:
            return
        buys = sum((o.intent.quantity - o.cumulative_filled_quantity for o in self.active
                    if o.intent.side == Side.BUY), Decimal(0))
        sells = sum((o.intent.quantity - o.cumulative_filled_quantity for o in self.active
                     if o.intent.side == Side.SELL), Decimal(0))
        # Outstanding proposals count before a controller has accepted them.
        pending = sum(((o.intent.quantity - o.cumulative_filled_quantity)
                       * max(self.price, o.intent.limit_price or self.price)
                       + self.estimated_cost(Side.BUY, max(self.price, o.intent.limit_price or self.price),
                           o.intent.quantity - o.cumulative_filled_quantity)
                       for o in self.active if o.intent.side == Side.BUY
                       and o.status == OrderStatus.NEW), Decimal(0))
        cost = quantity * valuation + self.estimated_cost(side, valuation, quantity)
        if side == Side.SELL:
            if quantity > a.inventory - sells:
                return
        elif (a.inventory + buys + quantity > D(c.max_inventory) * r.quantity_unit
              or pending + cost > a.available
              or a.committed + pending + cost > D(c.max_cash_committed)):
            return
        if not market and level >= 0:
            adjacent = level + (1 if side == Side.BUY else -1)
            if 0 <= adjacent < len(self.prices):
                other = D(self.prices[adjacent])
                opposite = Side.SELL if side == Side.BUY else Side.BUY
                pair_cost = self.estimated_cost(side, price, r.quantity_unit) + self.estimated_cost(opposite, other, r.quantity_unit)
                if abs(other - target) * r.quantity_unit <= pair_cost:
                    return
        if not self.continuous_capacity and len(self.orders) >= _MAX_WORKING_ORDERS:
            raise ValueError('Grid working order budget exhausted')
        next_order = self.issued_orders + 1
        identity = f'{self.deployment_id}-{next_order:08d}'
        intent = OrderIntent(self.market, self.instrument_id, side,
            OrderType.MARKET if market else OrderType.LIMIT, quantity,
            None if market else price, identity, reduce_only=side == Side.SELL)
        self.issued_orders = next_order
        self.orders[identity] = OrderSnapshot(intent)
        self.targets[identity], self.levels[identity], self.created[identity] = target, level, self.sequence
        return intent

    def _seed(self):
        for level, target in enumerate(self.prices):
            if D(target) != self.price:
                quantity = (D(self.config.quantity) * self.rules.quantity_unit
                            if self.config.budget is None else
                            D(int(self.config.budget // target)) * self.rules.quantity_unit)
                self._propose(Side.BUY if D(target) < self.price else Side.SELL, target, quantity, level)

    def _cancel_all(self):
        self.cancellations.update(o.intent.client_order_id for o in self.active)

    def _risk(self, reason, exit_position=False):
        self.reverse_remainders.clear()
        self.pending_rebuild = None
        self.pending_expiry_reseed = None
        self.expiry_seed_submitting = False
        self._cancel_all()
        self.state = 'EXITING' if exit_position and self.account.inventory else 'PAUSED'
        self.reason = reason

    def _rebuild(self, center, spacing=None):
        self.reverse_remainders.clear()
        self._cancel_all()
        self.pending_rebuild = (center, spacing)
        self._settle()

    def _settle(self):
        if self.active or not self._can_propose():
            return
        if self.pending_rebuild is not None and self.state in {'RUNNING', 'WARMUP'}:
            center, spacing = self.pending_rebuild
            self.pending_rebuild = None
            # Reuse the legacy range construction and invalid-range decision.
            self.pending_expiry_reseed = None
            GridStrategy._rebuild(self, center, spacing)
        elif (self.pending_expiry_reseed is not None and self.state == 'RUNNING'
              and self.reseed_bar_ready):
            c = self.config
            if self.expiry_reseeds >= c.expiry_reseed_limit:
                self.pending_expiry_reseed = None
                self._risk('EXPIRY_RESEED_LIMIT')
            elif self.sequence - self.last_expiry_reseed >= c.expiry_reseed_interval:
                self.pending_expiry_reseed = None
                self.expiry_reseeds += 1
                self.last_expiry_reseed = self.sequence
                self._seed()
                self.expiry_seed_submitting = bool(self.active)
                if not self.active:
                    self._risk('EXPIRY_RESEED_BLOCKED')
        elif self.state == 'EXITING':
            if self.account.inventory:
                quantity = self.account.inventory
                if self.max_exit_quantity is not None:
                    r = self.rules
                    minimum = (max(r.min_quantity, D(self.config.minimum_quantity) * r.quantity_unit,
                                   r.min_notional / self.price) / r.step_size).to_integral_value(
                                       rounding=ROUND_CEILING) * r.step_size
                    quantity = (min(quantity, self.max_exit_quantity) // r.step_size) * r.step_size
                    if quantity > 0:
                        chunks = (self.account.inventory / quantity).to_integral_value(rounding=ROUND_CEILING)
                        quantity = (min(quantity, self.account.inventory - (chunks - 1) * minimum)
                                    // r.step_size) * r.step_size
                    if quantity < minimum:
                        self.reason = 'RISK_EXIT_FILTERS'
                        return
                self._propose(Side.SELL, self.price, quantity, market=True)
            else:
                self.state = 'EXITED'

    def _log(self, kind, **values):
        if kind == 'RISK':
            self.reason = values['reason']

    def _validate_account(self, account):
        if (account.account_id, account.instrument_id, account.market) != (
                self.account_id, self.instrument_id, self.market):
            raise ValueError('account deployment mismatch')
        if self.account is not None and account.turnover < self.account.turnover:
            raise ValueError('turnover regression')

    def _require_external(self):
        if self._revision is not None:
            raise ValueError('Paper-bound Grid requires a Paper transaction')

    def _next_delivery(self, delivery, action, *values):
        if type(delivery) is not int or not 0 < delivery <= 2**63 - 1:
            raise ValueError('positive bounded Grid delivery required')
        fingerprint = _fingerprint([action, *values])
        if delivery == self.delivery:
            if fingerprint != self.last_input:
                raise ValueError('Grid delivery payload conflict')
            return False
        if delivery != self.delivery + 1:
            raise ValueError('Grid delivery must be consecutive')
        self.delivery, self.last_input = delivery, fingerprint
        return True

    def _apply_external(self, delivery, action, command, account):
        self._require_external()
        staged = self._stage()
        if staged._next_delivery(delivery, action, command, account):
            staged._require_no_conflict()
            if action == 'observe':
                staged._observe(command, account)
            elif action == 'confirm':
                if command.client_order_id in staged.orders:
                    staged._confirm(command, account)
                elif staged._owns(command.client_order_id):
                    staged._validate_account(account)
                    staged.conflict = command.event_id
                else:
                    raise ValueError('confirmation outside Grid deployment')
            elif action == 'withdraw':
                staged._withdraw_unsubmitted(command, account)
            elif action == 'exit_limit':
                staged._propose_limit_exit(command, account)
            elif action == 'exit_cancel':
                staged._cancel_exit(command, account)
            elif action == 'unknown':
                staged._mark_unknown(command)
            else:
                staged._complete_bar()
        self.__dict__ = staged.__dict__
        self._require_no_conflict()

    def observe(self, event, account, *, delivery):
        self._apply_external(delivery, 'observe', _observation(event), account)

    def propose_limit_exit(self, spec, account, *, delivery):
        """Propose one reduce-only SELL LIMIT exit within the breakout deployment."""
        if not isinstance(spec, dict) or set(spec) != {'price', 'quantity'}:
            raise ValueError('limit exit requires price and quantity')
        price, quantity = D(spec['price']), D(spec['quantity'])
        decimal_value(price, 'price', positive=True)
        decimal_value(quantity, 'quantity', positive=True)
        self._apply_external(delivery, 'exit_limit', dict(price=price, quantity=quantity), account)

    def _propose_limit_exit(self, spec, account):
        self._validate_account(account)
        if not self.closed_for_limit_exit:
            raise ValueError('limit exit requires breakout or funding exit termination')
        if (self.conflict is not None or not account.reconciled
                or any(o.reconcile_required or o.status == OrderStatus.UNKNOWN for o in self.active)):
            raise ValueError('RECONCILE_REQUIRED')
        if self.active:
            raise ValueError('limit exit requires no active Grid orders')
        r, c = self.rules, self.config
        price, quantity = spec['price'], spec['quantity']
        if quantity % r.step_size or quantity < r.min_quantity or quantity > account.inventory:
            raise ValueError('limit exit quantity violates rules or confirmed inventory')
        if price % r.tick_size or price < D(c.minimum_price) or quantity * price < r.min_notional:
            raise ValueError('limit exit price or notional violates exchange rules')
        if not self.continuous_capacity and len(self.orders) >= _MAX_WORKING_ORDERS:
            raise ValueError('Grid working order budget exhausted')
        self.account = account
        next_order = self.issued_orders + 1
        identity = f'{self.deployment_id}-{next_order:08d}'
        intent = OrderIntent(self.market, self.instrument_id, Side.SELL, OrderType.LIMIT,
                             quantity, price, identity, reduce_only=True)
        self.issued_orders = next_order
        self.orders[identity] = OrderSnapshot(intent)
        self.targets[identity], self.levels[identity], self.created[identity] = price, -1, self.sequence
        self.exit_orders.append(identity)

    def cancel_exit(self, order_id, account, *, delivery):
        """Request cancellation of a working reduce-only SELL during breakout exit."""
        validate_identity(order_id)
        self._apply_external(delivery, 'exit_cancel', order_id, account)

    def _cancel_exit(self, order_id, account):
        self._validate_account(account)
        if not self.closed_for_limit_exit:
            raise ValueError('exit cancel requires breakout or funding exit termination')
        if (self.conflict is not None or not account.reconciled
                or any(o.reconcile_required or o.status == OrderStatus.UNKNOWN for o in self.active)):
            raise ValueError('RECONCILE_REQUIRED')
        if order_id not in self.orders:
            raise ValueError('unknown exit order')
        self.account = account
        self.cancellations.add(order_id)
        self.exit_cancellations.add(order_id)

    def withdraw_unsubmitted(self, order_ids, account, *, delivery):
        """Withdraw local proposals, retaining evidence without an exchange report."""
        self._apply_external(delivery, 'withdraw', list(order_ids), account)

    def _withdraw_unsubmitted(self, order_ids, account):
        self._validate_account(account)
        if (not order_ids or len(set(order_ids)) != len(order_ids)
                or any(key not in self.orders or self.orders[key].status != OrderStatus.NEW
                       or key in self.records for key in order_ids)):
            raise ValueError('withdrawal requires unique unsubmitted Grid proposals')
        for key in order_ids:
            self.withdrawn_orders[key] = [self.orders[key], self.targets[key],
                                          self.levels[key], self.created[key]]
            if key in self.exit_orders:
                self.exit_orders.remove(key)
            self._forget(key)
        self.account = account
        self.seed_needed = True

    def _reseed_withdrawn(self):
        if (self.seed_needed and self.state == 'RUNNING' and not self.active
                and self.pending_rebuild is None and self._can_propose()):
            self._seed()
            self.seed_needed = False

    def complete_bar(self, *, delivery):
        """Apply the ATR close after execution feedback for the observation."""
        self._apply_external(delivery, 'bar', None, None)

    def _check_observation(self, event):
        timestamp = _parse_naive_timestamp(event['time'])
        if self.timestamp is not None and timestamp < self.timestamp:
            raise ValueError('observation time regression')
        if event['action'] == 'cancel' and event['order_id'] not in self.orders:
            raise ValueError('unknown cancel order')
        return timestamp

    def _observe(self, event, account):
        if event.get('scenario') == 'CLOSE_ONLY_SCENARIO' and self.config.mode == 'atr':
            raise ValueError('ATR requires observed OHLC, not close-only scenarios')
        self._validate_account(account)
        if self.conflict or not account.reconciled or any(o.reconcile_required for o in self.active):
            raise ValueError('RECONCILE_REQUIRED')
        if self.pending_bar is not None:
            raise ValueError('complete the current ATR bar before observing another')
        self.timestamp = self._check_observation(event)
        self.account, self.price = account, event['price']
        self.reseed_bar_ready = event['completed_bar']
        self.sequence += 1
        c = self.config
        if self.sequence == 1 and self.state == 'RUNNING':
            self._seed()
        if event['action'] == 'cancel':
            self.cancellations.add(event['order_id'])
        self._account_risk()
        if self.state == 'RUNNING' and not D(self.prices[0]) <= self.price <= D(self.prices[-1]):
            if c.breakout == 'rebuild' and self.sequence - self.last_rebuild >= c.min_rebuild_interval:
                spacing = sum(self.true_ranges) / c.atr_window * c.atr_multiplier if c.mode == 'atr' else None
                self._rebuild(float(self.price), spacing)
            else:
                self._risk('BREAKOUT_REBUILD_INTERVAL' if c.breakout == 'rebuild' else 'BREAKOUT',
                           c.breakout == 'exit')
        for key, order in self.orders.items():
            if (key not in self.exit_orders and order.intent.order_type == OrderType.LIMIT
                    and self.sequence - self.created[key] >= c.order_ttl):
                self.cancellations.add(key)
                self.expirations.add(key)
        if event['completed_bar'] and c.mode == 'atr':
            self.pending_bar = tuple(float(event[key]) for key in ('high', 'low', 'close'))
        self._settle()
        if event['completed_bar'] and event.get('reseed_withdrawn', False):
            if self.pending_bar is not None:
                self.reseed_bar_pending = True
            else:
                self._reseed_withdrawn()

    def _complete_bar(self):
        if self.pending_bar is None:
            raise ValueError('no pending ATR bar')
        if not self._can_propose():
            raise ValueError('RECONCILE_REQUIRED')
        high, low, close = self.pending_bar
        self.pending_bar = None
        previous = self.previous_close
        self.true_ranges.append(high - low if previous is None else max(high - low, abs(high - previous), abs(low - previous)))
        self.previous_close = close
        c = self.config
        if (self.pending_rebuild is None and self.state in {'WARMUP', 'RUNNING'}
                and len(self.true_ranges) == c.atr_window):
            spacing = sum(self.true_ranges) / c.atr_window * c.atr_multiplier
            moved = abs(close - self.center) >= c.rebuild_threshold * spacing
            interval_elapsed = self.sequence - self.last_rebuild >= c.min_rebuild_interval
            if spacing > 0 and (self.state == 'WARMUP' or (moved and interval_elapsed)):
                self._rebuild(close, spacing)
        if self.reseed_bar_pending:
            self.reseed_bar_pending = False
            self._reseed_withdrawn()

    def _account_risk(self):
        self.peak = max(self.peak, self.account.equity)
        if self.state in {'RUNNING', 'WARMUP'}:
            if 1 - self.account.equity / self.peak >= D(self.config.max_drawdown):
                self._risk('MAX_DRAWDOWN')
            elif self.account.turnover / self.initial_equity >= D(self.config.max_turnover):
                self._risk('MAX_TURNOVER')

    def enable_continuous_capacity(self):
        """Lift operational lifetime limits without replacing an existing deployment."""
        self.continuous_capacity = True

    def deployment(self):
        return dict(({'max_exit_quantity': self.max_exit_quantity}
                     if self.max_exit_quantity is not None else {})
                    | ({'continuous_capacity': True} if self._deployment_continuous_capacity else {}),
            config=asdict(self.config), rules=asdict(self.rules),
            deployment_id=self.deployment_id, account_id=self.account_id,
            market=self.market, instrument_id=self.instrument_id,
            initial_equity=self.initial_equity, fees=[asdict(rule) | {
                'effective_from': rule.effective_from.isoformat(),
                'effective_to': rule.effective_to.isoformat() if rule.effective_to else None}
                for rule in self.fees.rules])

    def _owns(self, order_id):
        deployment, _, number = order_id.rpartition('-')
        return deployment == self.deployment_id and re.fullmatch(r'[0-9]{8,}', number) is not None

    def _require_no_conflict(self):
        if self.conflict is not None:
            raise GridConfirmationConflict(f'RECONCILE_REQUIRED: conflicting Grid confirmation {self.conflict}')

    def mark_unknown(self, order_id, *, delivery):
        self._apply_external(delivery, 'unknown', order_id, None)

    def _mark_unknown(self, order_id):
        record = self.records.get(order_id, OrderRecord(
            self.orders[order_id], datetime.min.replace(tzinfo=timezone.utc), self.targets[order_id]))
        self.records[order_id] = unknown(record)
        self.orders[order_id] = self.records[order_id].snapshot

    def confirm(self, event, account, *, delivery):
        validate_identity(event.event_id)
        self._apply_external(delivery, 'confirm', event, account)

    def _confirm(self, event, account):
        key = event.client_order_id
        record = self.records.get(key) or OrderRecord(self.orders[key], event.event_time, self.targets[key])
        self._accept_confirmation(advance(record, event), account)

    def _forget(self, key):
        self.orders.pop(key)
        self.targets.pop(key)
        self.levels.pop(key)
        self.created.pop(key)
        self.records.pop(key, None)
        self.cancellations.discard(key)
        self.expirations.discard(key)
        self.exit_cancellations.discard(key)

    def _accept_confirmation(self, record, account, *, defer_decision=False):
        self._validate_account(account)
        updated = record.snapshot
        key = updated.intent.client_order_id
        old = self.orders[key]
        is_exit = key in self.exit_orders
        cancel_requested = key in self.cancellations
        level = self.levels[key] + (1 if old.intent.side == Side.BUY else -1)
        delta = updated.cumulative_filled_quantity - old.cumulative_filled_quantity
        if (self.config.expiry_reseed_limit and self.state == 'RUNNING'
                and key in self.expirations and updated.status == OrderStatus.CANCELED):
            self.pending_expiry_reseed = self.pending_expiry_reseed or key
        if updated.status in TERMINAL:
            self._forget(key)
        else:
            self.records[key], self.orders[key] = record, updated
        self.account = account
        if (is_exit and updated.status in TERMINAL and self.closed_for_limit_exit
                and not self.active and self.account.inventory == ZERO):
            self.state = 'EXITED'
        reverse = (cancel_requested, level, old.intent.side, delta)
        if defer_decision:
            return reverse
        if self.expiry_seed_submitting and not any(o.status == OrderStatus.NEW for o in self.active):
            self.expiry_seed_submitting = False
            if not self.active and self.state == 'RUNNING':
                self._risk('EXPIRY_RESEED_REJECTED')
        self._account_risk()
        self._propose_reverse(*reverse)
        self._settle()

    def _propose_reverse(self, cancel_requested, level, filled_side, delta):
        if delta and self.state == 'RUNNING' and self.pending_rebuild is None and not cancel_requested and self._can_propose():
            if 0 <= level < len(self.prices):
                side = Side.SELL if filled_side == Side.BUY else Side.BUY
                remainder_key = f'{side.value}:{level}'
                quantity = self.reverse_remainders.get(remainder_key, Decimal(0)) + delta
                proposal = self._propose(side, self.prices[level], quantity, level)
                if proposal is None:
                    # Exchange minimums apply to orders, not individual trade reports.
                    self.reverse_remainders[remainder_key] = quantity
                else:
                    residual = quantity - proposal.quantity
                    if residual:
                        self.reverse_remainders[remainder_key] = residual
                    else:
                        self.reverse_remainders.pop(remainder_key, None)

    def _authority(self, state, cursor, *, legacy=False):
        if (state.account_id, state.market, set(state.instruments)) != (
                self.account_id, self.market, {self.instrument_id}):
            raise ValueError('Paper account deployment mismatch')
        digest = sha256(dumps([cursor, state.sequence, state.fee_rate, state.instruments,
                               state.cash, state.positions, state.quotes]).encode())
        cache = self._authority_order_cache
        confirmations = state.confirmations
        page, page_index = [], 0

        def flush():
            nonlocal page_index
            encoded = tuple(page)
            cached_page = self._authority_pages.get(page_index)
            if cached_page is None or cached_page[0] != encoded:
                cached_page = (encoded, sha256(b''.join(encoded)).digest())
                self._authority_pages[page_index] = cached_page
            digest.update(cached_page[1])
            page.clear()
            page_index += 1

        for key, record in state.orders.items():
            conf = confirmations.get(key)
            cached = cache.get(key)
            if cached is not None and cached[0] is record and cached[1] is conf:
                encoded = cached[2]
            else:
                # A restart changes presentation to UNKNOWN, preserving confirmed facts.
                normalized = record
                snapshot = record.snapshot
                if snapshot.status == OrderStatus.UNKNOWN and snapshot.reconcile_required:
                    normalized = replace(record, snapshot=replace(snapshot, status=record.confirmed_status,
                                                                  reconcile_required=False))
                encoded = dumps([key, normalized, conf]).encode()
                if type(record) is OrderRecord and (conf is None or type(conf).__name__ == 'OrderEvent'):
                    cache[key] = (record, conf, encoded)
            if legacy:
                digest.update(encoded)
            else:
                page.append(encoded)
                if len(page) == 64:
                    flush()
        if page:
            flush()
        return digest.hexdigest()

    def _paper_deployment(self, controller):
        return _fingerprint([self.deployment(), asdict(controller.limits)])

    def _read_checkpoint(self, state, cursor, deployment):
        saved = state.runtime.get(_CHECKPOINT)
        if not isinstance(saved, dict) or not isinstance(saved.get('checkpoint'), dict):
            raise ValueError('missing or corrupt Grid checkpoint')
        payload = saved['checkpoint']
        if saved.get('revision') != _fingerprint(payload):
            raise ValueError('corrupt Grid checkpoint')
        if payload['version'] not in (4, _CHECKPOINT_VERSION) or payload['deployment'] != deployment:
            raise ValueError('incompatible Grid checkpoint deployment')
        if payload['authority'] != self._authority(state, cursor, legacy=payload['version'] == 4):
            raise ValueError('Grid checkpoint requires authority reconciliation')
        return saved['revision'], payload

    def decision_checkpoint(self):
        """Snapshot native decisions for an external, authoritative execution owner."""
        return dict(version=_CHECKPOINT_VERSION,
            decision={name: getattr(self, name) for name in _DECISION_FIELDS},
            timestamp=None if self.timestamp is None else self.timestamp.isoformat(),
            true_ranges=list(self.true_ranges),
            account=None if self.account is None else asdict(self.account),
            turnover=self._turnover, pending_rebuild=self.pending_rebuild, pending_bar=self.pending_bar,
            orders=self.orders, records=self.records, targets=self.targets, levels=self.levels, created=self.created,
            cancellations=sorted(self.cancellations), expirations=sorted(self.expirations),
            exit_cancellations=sorted(self.exit_cancellations), subclass_state=self._subclass_checkpoint())

    def restore_decision_checkpoint(self, payload):
        """Restore decisions without manufacturing broker orders, fills or balances."""
        if self.delivery or payload['version'] not in (4, _CHECKPOINT_VERSION):
            raise ValueError('fresh engine and compatible Grid checkpoint required')
        for name in _DECISION_FIELDS:
            setattr(self, name, payload['decision'][name])
        self.timestamp = None if payload['timestamp'] is None else _parse_naive_timestamp(payload['timestamp'])
        self.true_ranges.extend(payload['true_ranges'])
        self.account = None if payload['account'] is None else GridAccount(**payload['account'])
        self._turnover = payload['turnover']
        for name in ('pending_rebuild', 'pending_bar'):
            value = payload[name]
            setattr(self, name, None if value is None else tuple(value))
        for name in ('orders', 'records', 'targets', 'levels', 'created'):
            setattr(self, name, dict(payload[name]))
        for name in ('cancellations', 'expirations', 'exit_cancellations'):
            setattr(self, name, set(payload[name]))
        self._restore_subclass_checkpoint(None, payload, None, None)

    def _subclass_checkpoint(self):
        """Optional subclass-specific decision state persisted in the checkpoint payload."""
        return None

    def _restore_subclass_checkpoint(self, state, payload, broker, store):
        """Optional subclass hook invoked after base GridExecution fields are restored."""
        return None

    def _write_checkpoint(self, state, cursor, deployment):
        working = {}
        for key, order in self.orders.items():
            proposal = None if key in self.records else order.intent
            working[key] = [self.targets[key], self.levels[key], self.created[key], proposal]
        payload = dict(version=_CHECKPOINT_VERSION, deployment=deployment,
                       authority=self._authority(state, cursor), baseline=self._baseline, turnover=self.account.turnover,
                       decision={name: getattr(self, name) for name in _DECISION_FIELDS},
                       timestamp=self.timestamp.isoformat(), true_ranges=list(self.true_ranges),
                       pending_rebuild=self.pending_rebuild, pending_bar=self.pending_bar, working=working,
                       cancellations=sorted(self.cancellations), expirations=sorted(self.expirations))
        sub_state = self._subclass_checkpoint()
        if sub_state is not None:
            payload['subclass_state'] = sub_state
        self._revision = _fingerprint(payload)
        state.runtime[_CHECKPOINT] = dict(revision=self._revision, checkpoint=payload)

    def _refresh_paper(self, broker):
        for key in self.records:
            record = broker.state.orders[key]
            self.records[key], self.orders[key] = record, record.snapshot

    def restore(self, controller):
        """Restore the decision snapshot against the current Paper authority."""
        if self.delivery:
            raise ValueError('restore requires fresh Grid execution')
        staged = self._stage()
        with _paper_snapshot(controller) as (broker, store):
            staged._revision, payload = staged._read_checkpoint(
                broker.state, store.event_cursor(), staged._paper_deployment(controller))
            staged._baseline = payload['baseline']
            for name in _DECISION_FIELDS:
                if name in {'withdrawn_orders', 'seed_needed', 'reseed_bar_pending', 'exit_orders'}:
                    setattr(staged, name, payload['decision'].get(name, getattr(staged, name)))
                else:
                    setattr(staged, name, payload['decision'][name])
            staged.timestamp = _parse_naive_timestamp(payload['timestamp'])
            staged.true_ranges.extend(payload['true_ranges'])
            for name in ('pending_rebuild', 'pending_bar'):
                pending = payload[name]
                setattr(staged, name, tuple(pending) if pending is not None else None)
            staged.cancellations.update(payload['cancellations'])
            staged.expirations.update(payload['expirations'])
            for key, (target, level, created, proposal) in payload['working'].items():
                staged.targets[key], staged.levels[key], staged.created[key] = target, level, created
                if proposal is None:
                    record = broker.state.orders[key]
                    staged.records[key], staged.orders[key] = record, record.snapshot
                else:
                    staged.orders[key] = OrderSnapshot(proposal)
            turnover = _historical_turnover(store, after=staged._baseline)
            if turnover != payload['turnover']:
                raise ValueError('Grid checkpoint turnover disagrees with Paper journal')
            staged._turnover = turnover
            staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
            staged._restore_subclass_checkpoint(broker.state, payload, broker, store)
        self.__dict__ = staged.__dict__
        self._bind_admission(controller)

    def observe_paper(self, controller, event, *, delivery, observed_at):
        """Commit the mark and resulting Grid decisions together."""
        observation = _observation(event)
        quote = Quote(self.instrument_id, observation['price'], observed_at)
        self._paper_command(controller, delivery, 'observe', (observation, quote))

    def observe_research_hour(self, controller, event, reversals, *, delivery, observed_at):
        """Complete hourly decisions using intervening authoritative fill feedback."""
        observation = _observation(event)
        quote = Quote(self.instrument_id, observation['price'], observed_at)
        self._paper_command(controller, delivery, 'research_hour', (observation, quote, reversals))

    def fill_research_quote(self, controller, order_id, quantity, price, quote, *, delivery):
        """Mark and fill atomically, returning feedback for the next hourly decision."""
        return self._paper_command(controller, delivery, 'research_fill',
                                   (order_id, quantity, price, quote))

    def fill_paper(self, controller, order_id, quantity, price=None, *, delivery):
        """Simulate and confirm one admitted increment in the account transaction.

        A rejected increment or an already committed delivery returns None.
        Authoritative confirmation replay remains independent of this admission.
        """
        return self._paper_command(controller, delivery, 'fill', (order_id, quantity, price))

    def cancel_paper(self, controller, order_id, *, delivery):
        """Confirm a requested cancellation through the controller lifecycle."""
        return self._paper_command(controller, delivery, 'cancel', order_id)

    def _bind_admission(self, controller):
        existing = controller.broker.fill_admission
        owner = getattr(existing, '__self__', None)
        if existing is not None and (not isinstance(owner, GridExecution)
                                     or owner.deployment() != self.deployment()):
            raise ValueError('Paper account already has a fill admission policy')
        controller.broker.fill_admission = self._admit_paper_fill
        self._paper_controller = controller

    def _admit_paper_fill(self, broker, order, quantity, price):
        controller = self._paper_controller
        store, state = controller.store, broker.state
        if not store.db.in_transaction:
            raise ValueError('fill admission requires the authoritative transaction')
        _, payload = self._read_checkpoint(state, store.event_cursor(), self._paper_deployment(controller))
        intent = order.intent
        if not self._owns(intent.client_order_id):
            raise ValueError('fill outside Grid deployment')
        turnover = _historical_turnover(store, after=payload['baseline'])
        if turnover != payload['turnover']:
            raise ValueError('Grid turnover disagrees with Paper authority')
        account = _project_paper_account(broker, self.instrument_id, turnover)
        decision = payload['decision']
        if (not account.reconciled or decision['conflict'] is not None):
            return ZERO
        quantity = min(quantity, intent.quantity - order.cumulative_filled_quantity)
        position = state.positions.get(intent.instrument_id)
        liquidation = (intent.reduce_only and intent.side == Side.SELL
                       and (
                           (intent.order_type == OrderType.MARKET and decision['state'] == 'EXITING')
                           or (intent.order_type == OrderType.LIMIT
                               and intent.client_order_id in decision.get('exit_orders', ())
                               and decision['state'] in ('PAUSED', 'EXITED')
                               and decision['reason'] in self._LIMIT_EXIT_REASONS)
                       )
                       and position is not None and ZERO < quantity <= position.quantity)
        if not liquidation:
            remaining = max(ZERO, self.initial_equity * D(self.config.max_turnover) - turnover)
            quantity = min(quantity, remaining / price)
        step = self.rules.step_size
        quantity = (quantity / step).to_integral_value(rounding=ROUND_FLOOR) * step
        minimum = max(self.rules.min_quantity, D(self.config.minimum_quantity) * self.rules.quantity_unit)
        if quantity < minimum or quantity * price < self.rules.min_notional:
            return ZERO
        return quantity

    def complete_bar_paper(self, controller, *, delivery):
        self._paper_command(controller, delivery, 'bar', None)

    def submit_paper(self, controller, order_id, *, delivery):
        """Commit controller admission and the Grid transition together."""
        self._paper_command(controller, delivery, 'submit', order_id)

    def confirm_paper(self, controller, event, *, delivery):
        """Apply a report once or commit a reconciliation block before raising."""
        validate_identity(event.event_id)
        self._paper_command(controller, delivery, 'confirm', event)

    def propose_limit_exit_paper(self, controller, spec, *, delivery, quote=None):
        """Propose one reduce-only SELL LIMIT exit inside the Paper transaction."""
        if not isinstance(spec, dict) or set(spec) != {'price', 'quantity'}:
            raise ValueError('limit exit requires price and quantity')
        price, quantity = D(spec['price']), D(spec['quantity'])
        decimal_value(price, 'price', positive=True)
        decimal_value(quantity, 'quantity', positive=True)
        if quote is not None and not isinstance(quote, Quote):
            raise ValueError('quote must be a Quote')
        return self._paper_command(
            controller, delivery, 'exit_limit',
            (dict(price=price, quantity=quantity), quote),
        )

    def cancel_exit_paper(self, controller, order_id, *, delivery):
        """Request cancellation of a working reduce-only SELL during Paper breakout exit."""
        validate_identity(order_id)
        self._paper_command(controller, delivery, 'exit_cancel', order_id)

    def withdraw_unsubmitted_paper(self, controller, order_ids, *, delivery):
        """Withdraw unsubmitted local proposals inside the Paper transaction."""
        self._paper_command(controller, delivery, 'withdraw', list(order_ids))

    def apply_funding_paper(self, controller, event, *, delivery):
        """Book one FundingEvent atomically inside the Paper account transaction."""
        if not isinstance(event, FundingEvent):
            raise ValueError('FundingEvent required')
        validate_identity(event.event_id)
        return self._paper_command(controller, delivery, 'funding', event)

    def mark_unknown_paper(self, controller, order_id, *, delivery):
        """Mark a working Paper order UNKNOWN, blocking further actions until reconciled."""
        validate_identity(order_id)
        self._paper_command(controller, delivery, 'unknown', order_id)

    def reconcile_paper(self, controller, *, delivery):
        """Reconcile the Paper authority and refresh Grid order snapshots."""
        return self._paper_command(controller, delivery, 'reconcile', None)

    def rotate_paper(self, controller, replacement):
        """Hand off a reconciled, flat, breakout-terminated deployment to the next generation.

        Preserves the shared PaperStore ledger, order history, wallet, and funding
        events while allowing the next deployment generation to initialize cleanly.
        """
        if not isinstance(replacement, GridExecution):
            raise ValueError('replacement must be a GridExecution')
        if not self.closed_for_limit_exit:
            raise ValueError('rotation requires a breakout- or exit-terminated Grid deployment')
        if self._revision is None:
            raise ValueError('rotation requires a Paper-bound Grid deployment')
        if replacement.delivery or replacement._revision is not None or replacement.active:
            raise ValueError('replacement Grid must be fresh and unbound')
        if (replacement.account_id, replacement.market, replacement.instrument_id) != (
                self.account_id, self.market, self.instrument_id):
            raise ValueError('replacement Grid account or instrument mismatch')
        if replacement.deployment_id == self.deployment_id:
            raise ValueError('replacement Grid requires a distinct deployment_id')

        def apply():
            broker, store = controller.broker, controller.store
            state = broker.state
            cursor = store.event_cursor()
            deployment = self._paper_deployment(controller)
            revision, payload = self._read_checkpoint(state, cursor, deployment)
            if revision != self._revision:
                raise ValueError('stale Grid checkpoint revision')
            account = _project_paper_account(broker, self.instrument_id, self._turnover)
            if (not account.reconciled or self.conflict is not None or self.active
                    or state.positions or broker.read_account().open_orders
                    or any(r.snapshot.status not in TERMINAL or r.snapshot.reconcile_required
                           for r in state.orders.values())):
                raise ValueError('rotation requires reconciled flat account with all orders terminal')
            if any(replacement._owns(key) for key in state.orders):
                raise ValueError('replacement Grid deployment identity already used')
            if replacement.initial_equity != account.equity:
                raise ValueError('replacement Grid initial equity differs from Paper authority')
            history = list(state.runtime.get('grid_rotation_history', ()))
            history.append(dict(
                deployment_id=self.deployment_id,
                replaces=history[-1]['deployment_id'] if history else None,
                replaced_by=replacement.deployment_id,
                terminal_state=self.state,
                terminal_reason=self.reason,
                cursor=cursor,
                equity=account.equity,
                turnover=self._turnover,
                checkpoint_revision=revision,
                exit_orders=list(self.exit_orders),
            ))
            state.runtime['grid_rotation_history'] = history
            state.runtime.pop(_CHECKPOINT, None)
            broker.fill_admission = None
            return account

        account = controller._atomic(apply)
        replacement._bind_admission(controller)
        return account

    def _paper_command(self, controller, delivery, action, command):
        self._bind_admission(controller)
        staged = self._stage()
        result = rejection = None

        def apply():
            nonlocal result, rejection
            broker, store = controller.broker, controller.store
            state = broker.state
            cursor = store.event_cursor()
            deployment = staged._paper_deployment(controller)
            starting = staged._revision is None
            if starting:
                if (staged.delivery or action != 'observe' or _CHECKPOINT in state.runtime
                        or any(key.startswith('grid:') for key in state.runtime)):
                    raise ValueError('Grid checkpoint restore required')
                if any(staged._owns(key) or record.snapshot.status not in TERMINAL
                       for key, record in state.orders.items()):
                    raise ValueError('Grid requires an unused deployment identity and no preexisting working orders')
                staged._baseline = cursor
            else:
                revision, _ = staged._read_checkpoint(state, cursor, deployment)
                if revision != staged._revision:
                    raise ValueError('stale Grid checkpoint revision')
            staged._refresh_paper(broker)
            turnover = staged._turnover
            if not staged._next_delivery(delivery, action, command):
                staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
                return
            staged._require_no_conflict()
            if action in {'observe', 'research_hour'}:
                observation, quote = command[:2]
                broker.set_quote(quote)
                account = _project_paper_account(broker, staged.instrument_id, turnover)
                if starting and staged.initial_equity != account.equity:
                    raise ValueError('Grid initial equity differs from Paper authority')
                staged._observe(observation, account)
                if action == 'research_hour':
                    for reverse in command[2]:
                        staged._propose_reverse(*reverse)
            elif action == 'submit':
                staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
                order = staged.orders[command]
                if not staged._can_propose() or order.status != OrderStatus.NEW or command in staged.cancellations:
                    raise ValueError('Grid proposal is not submit-ready')
                try:
                    controller._submit_in_transaction(order.intent)
                except RiskRejected as error:
                    if not staged.expiry_seed_submitting:
                        raise
                    rejection = error
                    staged._risk('EXPIRY_RESEED_' + error.decision.reason)
                else:
                    account = _project_paper_account(broker, staged.instrument_id, turnover)
                    staged._accept_confirmation(state.orders[command], account)
            elif action in {'fill', 'cancel', 'research_fill'}:
                key = command if action == 'cancel' else command[0]
                if not staged._owns(key) or key not in staged.records:
                    raise ValueError('execution outside submitted Grid orders')
                old = state.orders[key].snapshot
                if action == 'cancel':
                    if key not in staged.cancellations:
                        raise ValueError('Grid cancellation was not requested')
                    result = controller._cancel_in_transaction(key)
                else:
                    if action == 'research_fill':
                        broker.set_quote(command[3])
                        staged._write_checkpoint(state, cursor, deployment)
                    result = broker.fill(*command[:3])
                if result is not None:
                    delta = result.cumulative_filled_quantity - old.cumulative_filled_quantity
                    if delta:
                        staged._turnover += delta * result.fill_price
                    account = _project_paper_account(broker, staged.instrument_id, staged._turnover)
                    reverse = staged._accept_confirmation(
                        state.orders[key], account, defer_decision=action == 'research_fill')
                    if action == 'research_fill':
                        result = (result, reverse)
                else:
                    staged._refresh_paper(broker)
                    staged.account = _project_paper_account(broker, staged.instrument_id, staged._turnover)
            elif action == 'confirm':
                staged._confirm_paper(broker, store, command)
            elif action == 'exit_limit':
                spec, quote = command
                if quote is not None:
                    broker.set_quote(quote)
                account = _project_paper_account(broker, staged.instrument_id, turnover)
                staged._propose_limit_exit(spec, account)
                result = staged.orders[staged.exit_orders[-1]].intent
            elif action == 'exit_cancel':
                account = _project_paper_account(broker, staged.instrument_id, turnover)
                staged._cancel_exit(command, account)
            elif action == 'withdraw':
                account = _project_paper_account(broker, staged.instrument_id, turnover)
                if any(key in state.orders for key in command):
                    raise ValueError('withdrawal requires unsubmitted Grid proposals')
                staged._withdraw_unsubmitted(command, account)
            elif action == 'funding':
                result = broker.apply_funding(command)
                staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
                staged._account_risk()
            elif action == 'unknown':
                if not staged._owns(command) or command not in staged.records:
                    raise ValueError('unknown status requires a submitted Grid order')
                broker.mark_unknown(command)
                staged._mark_unknown(command)
                staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
            elif action == 'reconcile':
                if any(key not in state.confirmations for key in state.orders):
                    state.reconciled = False
                    result = broker.read_account()
                else:
                    result = broker.reconcile()
                staged._refresh_paper(broker)
                staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
            else:
                staged.account = _project_paper_account(broker, staged.instrument_id, turnover)
                staged._complete_bar()
            # A proposal that never entered the Paper authority needs no cancel report.
            discarded = staged.cancellations - state.orders.keys()
            if discarded:
                for key in discarded:
                    staged._forget(key)
                staged._settle()
            staged._write_checkpoint(state, store.event_cursor(), deployment)

        controller._atomic(apply)
        self.__dict__ = staged.__dict__
        self._require_no_conflict()
        if rejection is not None:
            raise rejection
        return result

    def _confirm_paper(self, broker, store, event):
        key = event.client_order_id
        if not self._owns(key):
            raise ValueError('confirmation outside Grid deployment')
        record = broker.state.orders[key]
        saved = store.event_payload(event.event_id)
        if saved is not None:
            if saved != dumps(event):
                self.conflict = event.event_id
        else:
            old = record.snapshot
            if record.confirmed_status in TERMINAL and (
                    event.status != record.confirmed_status
                    or event.cumulative_filled_quantity != old.cumulative_filled_quantity
                    or event.cumulative_fee != old.cumulative_fee
                    or event.exchange_order_id != old.exchange_order_id):
                self.conflict = event.event_id
            else:
                broker.apply(event)
                delta = event.cumulative_filled_quantity - old.cumulative_filled_quantity
                if delta:
                    self._turnover += delta * event.fill_price
        account = _project_paper_account(broker, self.instrument_id, self._turnover)
        if saved is None and self.conflict is None and record.confirmed_status not in TERMINAL:
            self._accept_confirmation(broker.state.orders[key], account)
        else:
            self.account = account
