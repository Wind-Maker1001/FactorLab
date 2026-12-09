"""Static capital policy over the shared portfolio execution journal."""
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
import json
from uuid import uuid4

from .storage import decode

from .capital_margin import MarginAttribution
from .capital_management import reduce_capital_event
from .contracts import Market, decimal_value

ZERO = Decimal(0)


class CapitalPolicyMode(StrEnum):
    EXCLUSIVE = 'EXCLUSIVE'
    SHARED_SAME_DIRECTION = 'SHARED_SAME_DIRECTION'


@dataclass(frozen=True)
class SymbolOwnership:
    account_id: str
    symbol: str
    strategy_id: str
    instance_id: str
    allocation_id: str
    logical_strategy_id: str


@dataclass(frozen=True)
class CapitalSnapshot:
    account_id: str
    strategy_id: str
    allocation_id: str
    capital: Decimal
    cash: Decimal
    reserved: Decimal
    paused: bool


@dataclass(frozen=True)
class StrategyRiskSnapshot:
    capital: CapitalSnapshot
    occupied: Decimal | None
    cost_basis: Decimal | None
    realized_pnl: Decimal | None
    unrealized_pnl: Decimal | None
    fees: Decimal | None
    funding: Decimal | None
    nav: Decimal | None
    remaining_budget: Decimal | None
    positions: tuple | None
    complete: bool = True
    wallet: Decimal | None = None
    corporate_cash_flow: Decimal | None = None


@dataclass(frozen=True)
class AccountRiskSnapshot:
    account_id: str
    currency: str
    observed_at: datetime
    reconciled: bool
    available: Decimal | None
    budget: Decimal
    allocated: Decimal
    strategies: tuple[StrategyRiskSnapshot, ...]
    margin_attribution: MarginAttribution | None = None


class CapitalPolicy:
    """Policy metadata shares the execution transaction, never a second cash ledger.

    Writer-backed calls require the account ownership lock and no surrounding
    SQLite write transaction across offsite confirmation. Supply a stable event_id
    when retrying a control request whose application may already have completed.
    """

    def __init__(self, store):
        from .capital_management import SCHEMA
        self.store = store
        schema = '''
            CREATE TABLE IF NOT EXISTS capital_accounts (
                account TEXT PRIMARY KEY, currency TEXT NOT NULL,
                budget TEXT NOT NULL, fee_rate TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'EXCLUSIVE');
            CREATE TABLE IF NOT EXISTS capital_migrations (
                id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS capital_limits (
                account TEXT NOT NULL, strategy TEXT NOT NULL,
                max_order TEXT NOT NULL, max_symbol TEXT NOT NULL, budget TEXT NOT NULL,
                PRIMARY KEY(account,strategy));
            CREATE TABLE IF NOT EXISTS portfolio_claim_history (
                account TEXT NOT NULL, symbol TEXT NOT NULL, strategy TEXT NOT NULL,
                initial_quantity TEXT NOT NULL, entry_price TEXT NOT NULL,
                PRIMARY KEY(account,symbol,strategy));
            CREATE TABLE IF NOT EXISTS capital_symbols (
                account TEXT NOT NULL, symbol TEXT NOT NULL, strategy TEXT NOT NULL,
                PRIMARY KEY(account,symbol,strategy));
            CREATE TABLE IF NOT EXISTS capital_symbol_limits (
                account TEXT NOT NULL, symbol TEXT NOT NULL, max_exposure TEXT NOT NULL,
                PRIMARY KEY(account,symbol));
            CREATE TABLE IF NOT EXISTS capital_explicit_symbol_limits (
                account TEXT NOT NULL, symbol TEXT NOT NULL,
                PRIMARY KEY(account,symbol));
            CREATE TABLE IF NOT EXISTS capital_instances (
                account TEXT NOT NULL, strategy TEXT NOT NULL, instance TEXT NOT NULL,
                allocation TEXT NOT NULL, logical_strategy TEXT NOT NULL,
                paused INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(account,strategy), UNIQUE(account,instance),
                UNIQUE(account,allocation));
        '''
        with store.transaction():
            for statement in schema.split(';'):
                if statement.strip():
                    store.db.execute(statement)
            for statement in SCHEMA:
                store.db.execute(statement)
            if 'mode' not in {row[1] for row in store.db.execute('PRAGMA table_info(capital_accounts)')}:
                store.db.execute("ALTER TABLE capital_accounts ADD COLUMN mode TEXT NOT NULL DEFAULT 'EXCLUSIVE'")
            primary = [row[1] for row in sorted(store.db.execute('PRAGMA table_info(capital_symbols)'),
                                               key=lambda row: row[5]) if row[5]]
            if primary == ['account', 'symbol']:
                store.db.execute('ALTER TABLE capital_symbols RENAME TO capital_symbols_exclusive')
                store.db.execute('CREATE TABLE capital_symbols (account TEXT NOT NULL, symbol TEXT NOT NULL, '
                                 'strategy TEXT NOT NULL, PRIMARY KEY(account,symbol,strategy))')
                store.db.execute('INSERT INTO capital_symbols SELECT account,symbol,strategy '
                                 'FROM capital_symbols_exclusive')
                store.db.execute('DROP TABLE capital_symbols_exclusive')
            for account, symbol, owner in store.db.execute('SELECT account,symbol,strategy FROM capital_symbols').fetchall():
                self._apply_owner_symbol_limit(account, owner, symbol)

    def is_configured(self, account_id):
        return self.store.db.execute('SELECT 1 FROM capital_accounts WHERE account=?',
                                     (account_id,)).fetchone() is not None

    def mode(self, account_id):
        """Return the persisted mode; an unconfigured account raises KeyError."""
        row = self.store.db.execute('SELECT mode FROM capital_accounts WHERE account=?',
                                    (account_id,)).fetchone()
        if row is None:
            raise KeyError(account_id)
        return CapitalPolicyMode(row[0])

    def configure(self, *, account_id, currency, budget, fee_rate, mode=None, symbol_limits=None,
                  event_writer=None, event_id=None):
        """Configure immutable funding and independently specified aggregate ceilings.

        Explicit aggregate ceilings may only tighten and retain independent
        instance limits. Omitted symbols preserve their existing policy.
        """
        decimal_value(budget, 'account capital budget', positive=True)
        decimal_value(fee_rate, 'fee reservation rate')
        if not account_id or not currency:
            raise ValueError('account and currency required')
        if event_writer is not None:
            event_writer.resume()
        with (nullcontext() if self.store.db.in_transaction else self.store.transaction()):
            previous = self.store.db.execute(
                'SELECT currency,budget,fee_rate FROM capital_accounts WHERE account=?', (account_id,)).fetchone()
            selected = (self.mode(account_id) if previous is not None else CapitalPolicyMode.EXCLUSIVE
                        ) if mode is None else CapitalPolicyMode(mode)
            if previous is not None and (previous[0] != currency or
                    tuple(map(Decimal, previous[1:])) != (budget, fee_rate)):
                raise ValueError('static account capital policy changed')
            total = self.store.allocated_capital(account_id)
            if total > budget:
                raise ValueError('existing allocations exceed account capital budget')
            if previous is None or selected != self.mode(account_id):
                self._validate_mode(account_id, selected, changing=previous is not None)
            explicit = dict(self.store.db.execute('SELECT symbol,1 FROM capital_explicit_symbol_limits '
                'WHERE account=?', (account_id,)))
            ceilings = {}
            for symbol, limit in ({} if symbol_limits is None else symbol_limits).items():
                decimal_value(limit, 'aggregate symbol exposure limit')
                if not symbol or limit > budget:
                    raise ValueError('aggregate symbol limit requires a symbol and cannot exceed account budget')
                row = self.store.db.execute('SELECT max_exposure FROM capital_symbol_limits '
                    'WHERE account=? AND symbol=?', (account_id, symbol)).fetchone()
                if row is not None and limit > Decimal(row[0]):
                    raise ValueError('symbol limit cannot increase the existing risk boundary')
                ceilings[symbol] = limit
            new_explicit = sorted(set(ceilings) - set(explicit))
            explicit.update(dict.fromkeys(ceilings, 1))
            for symbol, owner in sorted(self._ownership(account_id, self._orders(account_id))):
                if symbol in explicit:
                    continue
                limit = self._owner_symbol_ceiling(account_id, owner, symbol)
                ceilings[symbol] = min(ceilings.get(symbol, limit), limit)
            changed = previous is None or selected != self.mode(account_id) or bool(new_explicit)
            changed |= any((row := self.store.db.execute(
                'SELECT max_exposure FROM capital_symbol_limits WHERE account=? AND symbol=?',
                (account_id, symbol)).fetchone()) is None or Decimal(row[0]) != limit
                for symbol, limit in ceilings.items())
            if not changed:
                return
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_ACCOUNT_CONFIGURED', account_id=account_id,
                         currency=currency, budget=str(budget), fee_rate=str(fee_rate), mode=selected.value,
                         explicit_symbols=new_explicit,
                         ceilings=[dict(symbol=symbol, limit=str(limit)) for symbol, limit in ceilings.items()])
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def amend_budget(self, *, account_id, event_id, expected_budget, budget,
                     event_writer=None):
        """Revise internal authorization only; no cash or allocation is posted."""
        from .storage import dumps
        decimal_value(expected_budget, 'previous account budget', positive=True)
        decimal_value(budget, 'account budget', positive=True)
        if not event_id or budget <= expected_budget:
            raise ValueError('budget amendment identity and an increased budget required')
        identity = dumps(['capital-budget', account_id, event_id])
        request = dict(account_id=account_id, previous_budget=str(expected_budget), budget=str(budget))
        if event_writer is not None:
            event_writer.resume()
        with (nullcontext() if self.store.db.in_transaction else self.store.transaction()):
            saved = self.store.db.execute('SELECT payload FROM events WHERE id=?', (identity,)).fetchone()
            if saved is not None:
                if decode(json.loads(saved[0])) != request:
                    raise ValueError('budget amendment identity conflicts with original request')
                return request
            current = self.store.db.execute('SELECT budget FROM capital_accounts WHERE account=?',
                                             (account_id,)).fetchone()
            if current is None or Decimal(current[0]) != expected_budget:
                raise ValueError('account budget does not match amendment predecessor')
            event = dict(event_id=identity, targets=['portfolio'], kind='CAPITAL_BUDGET_AMENDED',
                         metadata=dumps(request), **request)
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return request
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())
        return request

    def _orders(self, account_id):
        for owner, payload in self.store.db.execute(
                'SELECT p.strategy,o.payload FROM portfolio_orders o JOIN portfolio_plans p ON p.id=o.plan '
                'WHERE p.account=?', (account_id,)):
            yield owner, decode(json.loads(payload))

    def _ownership(self, account_id, orders):
        from .contracts import TERMINAL
        claims = {(symbol, owner) for symbol, owner, quantity in self.store.db.execute(
            'SELECT symbol,strategy,quantity FROM portfolio_claims WHERE account=?', (account_id,))
                  if Decimal(quantity)}
        claims.update(self.store.db.execute('SELECT symbol,strategy FROM capital_symbols WHERE account=?',
                                           (account_id,)))
        claims.update((order['record'].snapshot.intent.instrument_id, owner) for owner, order in orders
                      if order['record'].snapshot.status not in TERMINAL or order['uncertain'])
        return claims

    def _validate_mode(self, account_id, mode, *, changing):
        from .contracts import TERMINAL
        orders = tuple(self._orders(account_id))
        claims = self._ownership(account_id, orders)
        owners = {}
        for symbol, owner in claims:
            owners.setdefault(symbol, set()).add(owner)
            if self.store.allocation(account_id, owner) is None:
                raise ValueError('existing ownership requires a matching capital allocation')
        if mode == CapitalPolicyMode.EXCLUSIVE:
            if any(len(group) > 1 for group in owners.values()):
                raise ValueError('exclusive capital policy cannot adopt shared symbols')
            if changing and any(order['record'].snapshot.status not in TERMINAL or order['uncertain']
                                for _, order in orders):
                raise ValueError('unfinished orders prevent exclusive downgrade')
        else:
            for symbol in owners:
                self._same_direction(account_id, symbol)
            if changing:
                for _, owner in claims:
                    self._binding(account_id, owner)

    def _binding(self, account_id, strategy_id):
        row = self.store.db.execute(
            'SELECT instance,allocation,logical_strategy FROM capital_instances WHERE account=? AND strategy=?',
            (account_id, strategy_id)).fetchone()
        if row is None:
            raise ValueError('explicit strategy capital binding required')
        allocation = self.store.allocation(account_id, strategy_id)
        if allocation is None or allocation['allocation_id'] != row[1]:
            raise ValueError('existing matching capital allocation required')
        return row

    def _same_direction(self, account_id, symbol):
        from .contracts import Side, TERMINAL
        holdings = {owner: Decimal(quantity) for owner, quantity in self.store.db.execute(
            'SELECT strategy,quantity FROM portfolio_claims WHERE account=? AND symbol=?', (account_id, symbol))}
        signs = {1 if quantity > ZERO else -1 for quantity in holdings.values() if quantity}
        for owner, order in self._orders(account_id):
            snapshot = order['record'].snapshot
            intent = snapshot.intent
            if intent.instrument_id != symbol or (snapshot.status in TERMINAL and not order['uncertain']):
                continue
            quantity = intent.quantity - snapshot.cumulative_filled_quantity
            if not quantity:
                continue
            direction = 1 if intent.side == Side.BUY else -1
            held = holdings.get(owner, ZERO)
            if held * direction >= ZERO or quantity > abs(held):
                signs.add(direction)
        if len(signs) > 1:
            raise ValueError(f'shared symbol direction conflict: {symbol}')

    def bind(self, *, account_id, strategy_id, instance_id, allocation_id, logical_strategy=None,
             event_writer=None, event_id=None):
        if event_writer is not None:
            event_writer.resume()
        context = nullcontext() if self.store.db.in_transaction else self.store.transaction()
        with context:
            allocation = self.store.allocation(account_id, strategy_id)
            if allocation is None or allocation['allocation_id'] != allocation_id:
                raise ValueError('existing matching capital allocation required')
            policy = self.store.db.execute('SELECT budget FROM capital_accounts WHERE account=?',
                                           (account_id,)).fetchone()
            if policy is None:
                raise ValueError('account capital policy required')
            logical_strategy = strategy_id if logical_strategy is None else logical_strategy
            value = (instance_id, allocation_id, logical_strategy)
            previous = self.store.db.execute(
                'SELECT instance,allocation,logical_strategy FROM capital_instances WHERE account=? AND strategy=?',
                (account_id, strategy_id)).fetchone()
            if previous is not None:
                if previous != value:
                    raise ValueError('stable instance allocation binding changed')
                return
            if not all((strategy_id, instance_id, allocation_id, logical_strategy)):
                raise ValueError('complete instance identity required')
            if self.store.db.execute('SELECT 1 FROM capital_instances WHERE account=? '
                    'AND (instance=? OR allocation=?)', (account_id, instance_id, allocation_id)).fetchone():
                raise ValueError('instance or allocation identity already bound')
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_INSTANCE_BOUND', account_id=account_id,
                         strategy_id=strategy_id, instance_id=instance_id,
                         allocation_id=allocation_id, logical_strategy=logical_strategy)
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def limits(self, account_id, strategy_id, *, original=False):
        from .control import RiskLimits
        row = self.store.db.execute(
            'SELECT max_order,max_symbol,budget FROM capital_limits WHERE account=? AND strategy=?',
            (account_id, strategy_id)).fetchone()
        allocation = self.store.allocation_basis if original else self.store.allocation
        cap = allocation(account_id, strategy_id)['capital']
        order, symbol, budget = (cap, cap, cap) if row is None else (min(cap, Decimal(value)) for value in row)
        return RiskLimits(max_order_notional=order, max_instrument_exposure=symbol, account_budget=budget)

    def set_limits(self, account_id, strategy_id, limits, *, event_writer=None, event_id=None):
        """Persist an immutable tighter instance projection of existing RiskLimits."""
        if event_writer is not None:
            event_writer.resume()
        with self.store.transaction():
            capital = self.store.allocation_basis(account_id, strategy_id)['capital']
            value = (limits.max_order_notional, limits.max_instrument_exposure, limits.account_budget)
            if any(amount > capital for amount in value):
                raise ValueError('instance risk limits exceed allocated capital')
            previous = self.store.db.execute(
                'SELECT max_order,max_symbol,budget FROM capital_limits WHERE account=? AND strategy=?',
                (account_id, strategy_id)).fetchone()
            if previous is not None:
                if tuple(map(Decimal, previous)) != value:
                    raise ValueError('static instance risk limits changed')
                return
            symbols = [symbol for symbol, in self.store.db.execute(
                'SELECT symbol FROM capital_symbols WHERE account=? AND strategy=? ORDER BY symbol',
                (account_id, strategy_id))]
            ceilings = []
            for symbol in symbols:
                ceiling = self._owner_symbol_ceiling(account_id, strategy_id, symbol,
                    maximum=limits.max_instrument_exposure)
                ceilings.append(dict(symbol=symbol, limit=str(ceiling)))
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_INSTANCE_LIMITS_INITIALIZED', account_id=account_id,
                         strategy_id=strategy_id, limits=list(map(str, value)), ceilings=ceilings)
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def equity_margin_policy(self, account_id, strategy_id):
        """Return only explicitly configured instance authorization."""
        config = self.store.portfolio_risk.config(account_id)
        return None if config is None else (config[0].equity_margin or {}).get(strategy_id)

    equity_margin_allowance = equity_margin_policy

    def futures_margin_policy(self, account_id, strategy_id):
        config = self.store.portfolio_risk.config(account_id)
        return None if config is None else (config[0].futures_margin or {}).get(strategy_id)

    def signed_policy(self, account_id, strategy_id):
        return (self.equity_margin_policy(account_id, strategy_id)
                or self.futures_margin_policy(account_id, strategy_id))

    def validate_orders(self, account, strategy_id, *, include_id=None, risk_now=None,
                        risk_ids=None, official_equity=None, apply_portfolio=True,
                        _prepared_events=None, funding_adjustment=ZERO, candidate_orders=()):
        """Check real reservations plus unregistered candidates in the outbox transaction."""
        from .control import RiskRejected, exposure_limit_reason, inventory_effect
        from .contracts import RiskDecision, TERMINAL
        account_id = account.account_id
        policy = self.store.db.execute('SELECT budget FROM capital_accounts WHERE account=?',
                                       (account_id,)).fetchone()
        if policy is None:
            return
        limits = self.limits(account_id, strategy_id)
        margin_policy = (self.equity_margin_policy(account_id, strategy_id)
                         if account.market == Market.ALPACA_US_EQUITY else None)
        if margin_policy is not None and risk_now is None:
            raise ValueError('equity margin validation requires an observation time')
        config = self.store.portfolio_risk.config(account_id) if risk_now is not None else None
        positions = (account.official_positions if config is not None and account.official_positions is not None
                     else account.positions)
        owned = self.store.holdings(account_id, strategy_id)
        marks = {p.instrument_id: p.mark_price for p in positions}
        exposures = {}
        for symbol, quantity in owned.items():
            if quantity:
                if symbol in marks:
                    exposures[symbol] = abs(quantity) * marks[symbol]
                elif config is None:
                    raise ValueError('owned inventory requires an official mark')
        symbols = {}
        for position in positions:
            symbol = position.instrument_id
            symbols[symbol] = symbols.get(symbol, ZERO) + abs(position.quantity) * position.mark_price
        account_exposure = sum(symbols.values(), ZERO)
        pending, local_ids, reductions = [], set(), {}
        holdings = {strategy_id: owned}
        orders = tuple(self.store.active_orders(account_id) if config is not None
                       else self._orders(account_id)) + tuple(candidate_orders)
        for owner, order in orders:
            snapshot = order['record'].snapshot
            intent = snapshot.intent
            symbol = intent.instrument_id
            local_ids.add(intent.client_order_id)
            if snapshot.status in TERMINAL and not order['uncertain']:
                continue
            quantity = intent.quantity - snapshot.cumulative_filled_quantity
            if owner not in holdings:
                holdings[owner] = self.store.holdings(account_id, owner)
            held = holdings[owner].get(symbol, ZERO)
            effect = inventory_effect(intent.side, quantity, held)
            if effect == 'REVERSE':
                raise ValueError('orders exceed instance owned inventory')
            reducing = effect in ('REDUCE', 'CLOSE')
            if account.market is Market.BINANCE_USDM and intent.reduce_only and not reducing:
                raise ValueError('reduce-only order must reduce confirmed owned inventory')
            if reducing:
                key = (owner, symbol)
                reductions[key] = reductions.get(key, ZERO) + quantity
                if reductions[key] > abs(held):
                    raise ValueError('orders exceed instance owned inventory')
            amount = ZERO if reducing else quantity * order['reservation_price']
            account_exposure += amount
            symbols[symbol] = symbols.get(symbol, ZERO) + amount
            if owner == strategy_id:
                exposures[symbol] = exposures.get(symbol, ZERO) + amount
                selected = intent.client_order_id == include_id or (
                    not order['attempted'] and (include_id is None or config is None))
                if selected:
                    pending.append((symbol, intent.quantity * order['reservation_price'], amount > ZERO))
        foreign = False
        for order in account.open_orders:
            if order.intent.client_order_id not in local_ids and order.status not in TERMINAL:
                foreign = True
                if order.intent.limit_price is None:
                    if config is None or any(increasing for _, _, increasing in pending):
                        raise ValueError('unpriced foreign order risk')
                    continue
                amount = ((order.intent.quantity - order.cumulative_filled_quantity)
                          * order.intent.limit_price)
                symbol = order.intent.instrument_id
                symbols[symbol] = symbols.get(symbol, ZERO) + amount
                account_exposure += amount
        futures_policy = self.futures_margin_policy(account_id, strategy_id)
        if futures_policy is not None:
            self._validate_futures(account, strategy_id, futures_policy, orders,
                                   funding_adjustment=funding_adjustment,
                                   increasing=any(increasing for _, _, increasing in pending))
        shared = self.mode(account_id) == CapitalPolicyMode.SHARED_SAME_DIRECTION
        for symbol, amount, increasing in pending:
            if shared:
                self._same_direction(account_id, symbol)
            if not increasing:
                continue
            reason = ('APPROVED' if margin_policy is not None else exposure_limit_reason(
                limits, order_notional=amount, instrument_exposure=exposures[symbol],
                account_exposure=sum(exposures.values(), ZERO)))
            if reason == 'APPROVED':
                if shared and foreign:
                    raise ValueError('unknown external orders prevent risk increase')
                if margin_policy is None and symbols[symbol] > self.symbol_limit(account_id, symbol):
                    reason = 'SYMBOL_EXPOSURE_LIMIT'
                elif margin_policy is None and account_exposure > Decimal(policy[0]):
                    reason = 'ACCOUNT_BUDGET_LIMIT'
            if reason != 'APPROVED':
                raise RiskRejected(RiskDecision(False, reason))
        if config is not None and apply_portfolio and any(increasing for _, _, increasing in pending):
            from .portfolio_risk import PortfolioRiskRejected
            currency = self.store.db.execute('SELECT currency FROM capital_accounts WHERE account=?',
                                             (account_id,)).fetchone()[0]
            snapshot, openings = self.store.portfolio_risk.observe(
                account, currency, risk_now, config, orders=orders, equity=official_equity,
                _prepared_events=_prepared_events)
            selected = {include_id} if include_id is not None else (
                risk_ids if risk_ids is not None else {
                    order['record'].snapshot.intent.client_order_id for owner, order in orders
                    if owner == strategy_id and not order['attempted']})
            for client_id in sorted(selected):
                opening = openings.get(client_id)
                if opening is not None:
                    reason = self.store.portfolio_risk.reason(config[0], snapshot, opening)
                    if reason:
                        raise PortfolioRiskRejected(reason)

    def _validate_futures(self, account, strategy_id, policy, orders, *,
                          funding_adjustment, increasing):
        from .contracts import Side, TERMINAL
        from .control import inventory_effect
        from .portfolio_risk import PortfolioRiskRejected

        if account.market is not Market.BINANCE_USDM:
            raise ValueError('futures policy requires a USD-M account')
        if not increasing:
            return
        if (not account.reconciled or account.official_equity is None
                or account.official_available is None or account.initial_margin is None
                or account.maintenance_margin is None):
            raise PortfolioRiskRejected('FUTURES_OFFICIAL_MARGIN_REQUIRED')
        if account.official_equity <= account.maintenance_margin:
            raise PortfolioRiskRejected('FUTURES_MAINTENANCE_RISK')
        owned = self.store.holdings(account.account_id, strategy_id)
        marks = {position.instrument_id: position.mark_price for position in account.positions}
        nav = self.store.cash(account.account_id, strategy_id, reserve=False) + funding_adjustment
        gross = initial = maintenance = reserve = ZERO
        for symbol, quantity in owned.items():
            if not quantity:
                continue
            if symbol not in marks or symbol not in (account.maintenance_requirements or {}):
                raise PortfolioRiskRejected('FUTURES_POSITION_MARGIN_REQUIRED')
            amount = abs(quantity) * marks[symbol]
            nav += quantity * marks[symbol]
            gross += amount
            initial += amount * max(policy.initial_rate,
                (account.initial_requirements or {}).get(symbol, ZERO))
            maintenance += amount * max(policy.maintenance_rate, account.maintenance_requirements[symbol])
            reserve += amount * policy.reserve_rate
        fee_rate = Decimal(self.store.db.execute(
            'SELECT fee_rate FROM capital_accounts WHERE account=?', (account.account_id,)).fetchone()[0])
        official_ids = set(account.official_order_ids or ())
        local_margin = ZERO
        for owner, order in orders:
            snapshot = order['record'].snapshot
            intent = snapshot.intent
            if snapshot.status in TERMINAL and not order['uncertain']:
                continue
            remaining = intent.quantity - snapshot.cumulative_filled_quantity
            held = self.store.holdings(account.account_id, owner).get(intent.instrument_id, ZERO)
            effect = inventory_effect(intent.side, remaining, held)
            if intent.reduce_only and effect not in {'REDUCE', 'CLOSE'}:
                raise PortfolioRiskRejected('FUTURES_REDUCE_ONLY_OWNERSHIP')
            fee = remaining * order['reservation_price'] * fee_rate
            local_margin += fee
            if owner == strategy_id:
                reserve += fee
            if effect in {'REDUCE', 'CLOSE'}:
                continue
            configured = self.futures_margin_policy(account.account_id, owner)
            rate = Decimal(1) if configured is None else configured.initial_rate
            amount = remaining * order['reservation_price']
            requirement = amount * max(rate,
                (account.initial_requirements or {}).get(intent.instrument_id, ZERO))
            if intent.client_order_id not in official_ids:
                local_margin += requirement
            if owner == strategy_id:
                if intent.side is Side.SELL and not policy.allow_short:
                    raise PortfolioRiskRejected('FUTURES_SHORT_NOT_AUTHORIZED')
                gross += amount
                initial += requirement
                maintenance += amount * max(policy.maintenance_rate,
                    (account.maintenance_requirements or {}).get(intent.instrument_id, ZERO))
                reserve += amount * policy.reserve_rate
        if gross > policy.max_gross_exposure or gross > max(ZERO, nav) * policy.max_leverage:
            raise PortfolioRiskRejected('FUTURES_STRATEGY_EXPOSURE_LIMIT')
        if initial > policy.max_initial_margin or initial + reserve > nav:
            raise PortfolioRiskRejected('FUTURES_STRATEGY_MARGIN_LIMIT')
        if maintenance > policy.max_maintenance_margin or maintenance + reserve >= nav:
            raise PortfolioRiskRejected('FUTURES_STRATEGY_MAINTENANCE_LIMIT')
        if local_margin > account.official_available:
            raise PortfolioRiskRejected('FUTURES_AVAILABLE_MARGIN_LIMIT')

    def qualify(self, spec, binding, allocation=None):
        """Atomically reserve exclusive symbols for an explicitly funded instance."""
        account_id, owner = binding['account_id'], binding['instance_id']
        if (spec.account_id != account_id or spec.market != binding['market']
                or spec.strategy_id != binding['strategy_id']):
            raise ValueError('strategy identity and account binding differ')
        with self.store.transaction():
            self.bind(account_id=account_id, strategy_id=owner,
                      instance_id=binding['instance_id'], allocation_id=binding['allocation_id'],
                      logical_strategy=binding['strategy_id'])
            configured = self.store.allocation_basis(account_id, owner)
            currency = self.store.db.execute(
                'SELECT currency FROM capital_accounts WHERE account=?', (account_id,)).fetchone()[0]
            if spec.capital['currency'] != currency or spec.capital['requested'] > configured['capital']:
                raise ValueError('strategy capital demand exceeds static allocation')
            if self.store.capital_balance(account_id, owner)[3]:
                raise ValueError('retired capital allocation')
            for symbol in spec.symbols:
                self.claim(account_id, owner, symbol)
            return configured

    def ownership(self, account_id, symbol=None):
        """Return registered owners with their durable allocation and logical identities."""
        query = ('SELECT s.symbol,s.strategy,i.instance,i.allocation,i.logical_strategy '
                 'FROM capital_symbols s JOIN capital_instances i ON i.account=s.account '
                 'AND i.strategy=s.strategy WHERE s.account=?')
        params = (account_id,)
        if symbol is not None:
            query += ' AND s.symbol=?'
            params += (symbol,)
        return tuple(SymbolOwnership(account_id, *row) for row in self.store.db.execute(
            query + ' ORDER BY s.symbol,s.strategy', params))

    def validate_shared_symbol(self, account_id, strategy_id, symbol):
        """Validate funded identity and same-direction journal eligibility without claiming."""
        self._binding(account_id, strategy_id)
        owners = {owner for owner, quantity in self.store.db.execute(
            'SELECT strategy,quantity FROM portfolio_claims WHERE account=? AND symbol=?',
            (account_id, symbol)) if Decimal(quantity)}
        owners.update(owner for owner, in self.store.db.execute(
            'SELECT strategy FROM capital_symbols WHERE account=? AND symbol=?', (account_id, symbol)))
        if self.mode(account_id) == CapitalPolicyMode.EXCLUSIVE:
            if any(owner != strategy_id for owner in owners):
                raise ValueError(f'position ownership conflict: {symbol}')
        else:
            for owner in owners:
                self._binding(account_id, owner)
            self._same_direction(account_id, symbol)

    def symbol_limit(self, account_id, symbol):
        row = self.store.db.execute('SELECT max_exposure FROM capital_symbol_limits '
                                    'WHERE account=? AND symbol=?', (account_id, symbol)).fetchone()
        if row is None:
            raise KeyError((account_id, symbol))
        return Decimal(row[0])

    def _owner_symbol_ceiling(self, account_id, strategy_id, symbol, *, maximum=None):
        explicit = self.store.db.execute('SELECT 1 FROM capital_explicit_symbol_limits '
            'WHERE account=? AND symbol=?', (account_id, symbol)).fetchone()
        row = self.store.db.execute('SELECT max_exposure FROM capital_symbol_limits '
            'WHERE account=? AND symbol=?', (account_id, symbol)).fetchone()
        if explicit is not None:
            return Decimal(row[0])
        limit = (self.limits(account_id, strategy_id, original=True).max_instrument_exposure
                 if maximum is None else maximum)
        return limit if row is None else min(limit, Decimal(row[0]))

    def _apply_owner_symbol_limit(self, account_id, strategy_id, symbol):
        self._tighten_symbol_limit(account_id, symbol,
            self._owner_symbol_ceiling(account_id, strategy_id, symbol))

    def _tighten_symbol_limit(self, account_id, symbol, limit):
        row = self.store.db.execute('SELECT max_exposure FROM capital_symbol_limits '
                                    'WHERE account=? AND symbol=?', (account_id, symbol)).fetchone()
        if row is None:
            self.store.db.execute('INSERT INTO capital_symbol_limits VALUES (?,?,?)',
                                  (account_id, symbol, str(limit)))
        elif limit < Decimal(row[0]):
            self.store.db.execute('UPDATE capital_symbol_limits SET max_exposure=? WHERE account=? AND symbol=?',
                                  (str(limit), account_id, symbol))

    def set_symbol_limit(self, account_id, symbol, limit, *, event_writer=None, event_id=None):
        """Explicitly tighten the persistent aggregate ceiling; never enlarge it."""
        decimal_value(limit, 'symbol exposure limit')
        if event_writer is not None:
            event_writer.resume()
        with self.store.transaction():
            if limit > self.symbol_limit(account_id, symbol):
                raise ValueError('symbol limit cannot increase the existing risk boundary')
            if event_writer is None:
                self._require_unreplicated_policy_write()
                self._tighten_symbol_limit(account_id, symbol, limit)
                return
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_SYMBOL_LIMIT_TIGHTENED', account_id=account_id,
                         symbol=symbol, limit=str(limit))
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def _require_unreplicated_policy_write(self):
        if self.store.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dr_replay_identity'").fetchone():
            raise PermissionError('replicated capital policy requires its account event writer')

    def _prepare_claim(self, account_id, strategy_id, symbol):
        """Materialize policy ownership and its resulting aggregate ceiling."""
        if not symbol:
            raise ValueError('symbol required')
        self.validate_shared_symbol(account_id, strategy_id, symbol)
        return dict(symbol=symbol, limit=str(self._owner_symbol_ceiling(account_id, strategy_id, symbol)))

    def claim(self, account_id, strategy_id, symbol, *, event_writer=None, event_id=None):
        """Register a funded instance; writer-backed calls retain account ownership."""
        if event_writer is not None:
            event_writer.resume()
        context = nullcontext() if self.store.db.in_transaction else self.store.transaction()
        with context:
            ceiling = self._prepare_claim(account_id, strategy_id, symbol)
            existing = self.store.db.execute(
                'SELECT 1 FROM capital_symbols WHERE account=? AND symbol=? AND strategy=?',
                (account_id, symbol, strategy_id)).fetchone()
            previous = self.store.db.execute(
                'SELECT max_exposure FROM capital_symbol_limits WHERE account=? AND symbol=?',
                (account_id, symbol)).fetchone()
            if existing and previous is not None and Decimal(previous[0]) == Decimal(ceiling['limit']):
                return
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_SYMBOL_CLAIMED', account_id=account_id,
                         strategy_id=strategy_id, **ceiling)
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def _validate_release(self, account_id, strategy_id, symbol):
        from .contracts import TERMINAL
        if self.store.holdings(account_id, strategy_id).get(symbol, ZERO):
            raise ValueError('ownership release requires flat instance inventory')
        for owner, order in self._orders(account_id):
            snapshot = order['record'].snapshot
            if owner == strategy_id and snapshot.intent.instrument_id == symbol and (
                    snapshot.status not in TERMINAL or order['uncertain']):
                raise ValueError('unfinished orders prevent ownership release')

    def release(self, account_id, strategy_id, symbol, *, event_writer=None, event_id=None):
        """Remove policy admission, preserving inventory and historical attribution."""
        if event_writer is not None:
            event_writer.resume()
        context = nullcontext() if self.store.db.in_transaction else self.store.transaction()
        with context:
            self._binding(account_id, strategy_id)
            self._validate_release(account_id, strategy_id, symbol)
            if self.store.db.execute(
                    'SELECT 1 FROM capital_symbols WHERE account=? AND symbol=? AND strategy=?',
                    (account_id, symbol, strategy_id)).fetchone() is None:
                return
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_SYMBOL_RELEASED', account_id=account_id,
                         strategy_id=strategy_id, symbol=symbol)
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def _prepare_flat_ownership(self, account_id, from_strategy, to_strategy, symbols):
        self._binding(account_id, from_strategy)
        self._binding(account_id, to_strategy)
        ceilings = []
        for symbol in symbols:
            self._validate_release(account_id, from_strategy, symbol)
            others = {owner for owner, quantity in self.store.db.execute(
                'SELECT strategy,quantity FROM portfolio_claims WHERE account=? AND symbol=?', (account_id, symbol)) if Decimal(quantity)}
            others.update(owner for owner, in self.store.db.execute(
                'SELECT strategy FROM capital_symbols WHERE account=? AND symbol=?', (account_id, symbol)))
            others.difference_update((from_strategy, to_strategy))
            if self.mode(account_id) == CapitalPolicyMode.EXCLUSIVE and others:
                raise ValueError(f'position ownership conflict: {symbol}')
            if self.mode(account_id) == CapitalPolicyMode.SHARED_SAME_DIRECTION:
                self._same_direction(account_id, symbol)
            ceilings.append(dict(symbol=symbol,
                limit=str(self._owner_symbol_ceiling(account_id, to_strategy, symbol))))
        return ceilings

    def transfer_flat_ownership(self, account_id, from_strategy, to_strategy, symbols):
        """Transfer policy claims in the caller's inventory/history transaction."""
        ceilings = self._prepare_flat_ownership(account_id, from_strategy, to_strategy, symbols)
        self._require_unreplicated_policy_write()
        for ceiling in ceilings:
            symbol = ceiling['symbol']
            self.store.db.execute('DELETE FROM capital_symbols WHERE account=? AND symbol=? AND strategy=?',
                                  (account_id, symbol, from_strategy))
            self._tighten_symbol_limit(account_id, symbol, Decimal(ceiling['limit']))
            self.store.db.execute('INSERT OR IGNORE INTO capital_symbols VALUES (?,?,?)',
                                  (account_id, symbol, to_strategy))

    def pause(self, account_id, strategy_id, paused=True, *, event_writer=None, event_id=None):
        if type(paused) is not bool:
            raise ValueError('boolean pause state required')
        if event_writer is not None:
            event_writer.resume()
        with self.store.transaction():
            if not paused and self.store.capital_balance(account_id, strategy_id)[3]:
                raise ValueError('retired capital allocation')
            if self.store.db.execute(
                    'SELECT 1 FROM capital_instances WHERE account=? AND strategy=?',
                    (account_id, strategy_id)).fetchone() is None:
                raise KeyError((account_id, strategy_id))
            event = dict(event_id=event_id or str(uuid4()), targets=['portfolio'],
                         kind='CAPITAL_INSTANCE_PAUSED', account_id=account_id,
                         strategy_id=strategy_id, paused=paused)
            if event_writer is None:
                self._require_unreplicated_policy_write()
                reduce_capital_event(self.store.db, event)
                return
        event_writer.submit(event, committed_at=datetime.now(timezone.utc).isoformat())

    def propose(self, account_id, optimizer, data):
        """Return an optimizer recommendation; static allocations are never applied."""
        from dataclasses import replace
        import pandas as pd
        with self.store.transaction():
            owners = {owner: Decimal(capital) for owner, capital in self.store.db.execute(
                'SELECT strategy,capital FROM portfolio_allocations WHERE account=?', (account_id,))}
            if set(data.symbols) != set(owners):
                raise ValueError('optimizer labels must match the funded execution owners')
            budget = Decimal(self.store.db.execute(
                'SELECT budget FROM capital_accounts WHERE account=?', (account_id,)).fetchone()[0])
            previous = pd.Series({owner: float(capital / budget) for owner, capital in owners.items()})
        return optimizer.optimize(replace(data, previous_weights=previous))

    def risk_snapshot(self, executor, account_id, *, official_equity, account=None, margin=None):
        """Read one official account observation and one coherent journal view."""
        context = nullcontext() if self.store.db.in_transaction else self.store.transaction()
        with context:
            row = self.store.db.execute(
                'SELECT currency,budget FROM capital_accounts WHERE account=?', (account_id,)).fetchone()
            if row is None:
                raise KeyError(account_id)
            currency, budget = row[0], Decimal(row[1])
            if account is None:
                account = executor.adapter.read_account()
            if account.account_id != account_id:
                raise ValueError('matching official account required')
            derivatives = account.market == Market.BINANCE_USDM
            funding = None
            margin_attribution = None
            if derivatives:
                from .capital_funding import attribute_funding
                from .capital_margin import attribute_margin
                if margin is None:
                    margin = executor.adapter.margin_facts()
                if margin.account_id != account_id:
                    raise ValueError('margin facts must match the account')
                account = margin.shared(account.open_orders, reconciled=account.reconciled)
                margin_attribution = attribute_margin(self.store, account_id, margin)
                funding = attribute_funding(self.store, account_id, executor.adapter.funding_events(),
                    executor.adapter.funding_coverage(), account.observed_at)
            owned_total = self.store.holdings(account_id)
            actual = {position.instrument_id: position.quantity for position in account.positions}
            reconciled = (account.reconciled and not executor._account_uncertain(account_id)
                          and all(actual.get(symbol, ZERO) == quantity for symbol, quantity in owned_total.items())
                          and all(owned_total.get(symbol, ZERO) == quantity for symbol, quantity in actual.items()))
            strategies = []
            for owner, in self.store.db.execute(
                    'SELECT strategy FROM capital_instances WHERE account=? ORDER BY strategy', (account_id,)):
                capital = self.snapshot(account_id, owner)
                if not reconciled:
                    strategies.append(StrategyRiskSnapshot(capital, None, None, None, None,
                        None, None, None, None, None, False))
                    continue
                latest = self.store.db.execute(
                    'SELECT id FROM portfolio_plans WHERE account=? AND strategy=? ORDER BY rowid DESC LIMIT 1',
                    (account_id, owner)).fetchone()
                if latest is None:
                    payment = dict(funding.amounts)[owner] if derivatives and funding.complete else (None if derivatives else ZERO)
                    complete = not derivatives or (funding.complete and margin_attribution.complete)
                    nav = capital.cash + payment if complete else None
                    occupied = (dict(margin_attribution.amounts)[owner] if margin_attribution.complete
                                else None) if derivatives else ZERO
                    strategies.append(StrategyRiskSnapshot(capital, occupied, ZERO, ZERO, ZERO,
                        ZERO, payment, nav, None if nav is None else nav - occupied - capital.reserved, (),
                        complete, nav, ZERO))
                    continue
                report = executor.report(latest[0], official_equity=official_equity,
                                         readonly=True, account=account, derivatives=derivatives)
                occupied = sum((p.market_value for p in report.positions), ZERO)
                basis = sum((p.owned_cost_basis for p in report.positions), ZERO)
                gross_room = max(ZERO, self.limits(account_id, owner).account_budget - occupied - capital.reserved)
                payment, nav, remaining, complete = ZERO, report.economic_nav, min(capital.cash - capital.reserved, gross_room), True
                wallet = capital.cash
                if derivatives:
                    complete = margin_attribution.complete and funding.complete
                    occupied = dict(margin_attribution.amounts)[owner] if margin_attribution.complete else None
                    payment = dict(funding.amounts)[owner] if funding.complete else None
                    initial_basis = sum((Decimal(quantity) * Decimal(price) for quantity, price in self.store.db.execute(
                        'SELECT initial_quantity,entry_price FROM portfolio_claims WHERE account=? AND strategy=? '
                        'UNION ALL SELECT initial_quantity,entry_price FROM portfolio_claim_history WHERE account=? AND strategy=?',
                        (account_id, owner, account_id, owner))), ZERO)
                    allocation = self.store.allocation_basis(account_id, owner)
                    _, cash_in, cash_out, _ = self.store.capital_balance(account_id, owner)
                    wallet = (allocation['initial_cash'] + initial_basis + cash_in - cash_out
                              + report.realized_pnl + payment) if complete else None
                    nav = wallet + report.unrealized_pnl if complete else None
                    remaining = min(gross_room, max(ZERO, nav - occupied - capital.reserved)) if complete else None
                equity_policy = (self.equity_margin_policy(account_id, owner)
                                 if account.market == Market.ALPACA_US_EQUITY else None)
                if equity_policy is not None:
                    inventory = self.store.holdings(account_id, owner)
                    marks = {p.instrument_id: p.mark_price for p in account.positions}
                    initial = sum((abs(quantity) * marks[symbol] *
                        max(equity_policy.equity_initial_rate(quantity < ZERO),
                            (account.initial_requirements or {}).get(symbol, ZERO))
                        for symbol, quantity in inventory.items() if quantity), ZERO)
                    occupied = initial
                    if equity_policy.initial_margin_basis == 'broker_equity':
                        from factorlab.integrations.alpaca.models import maintenance_rate
                        requirements = account.maintenance_requirements or {}
                        complete = all(symbol in requirements for symbol, quantity in inventory.items() if quantity)
                        maintenance = None if not complete else sum((abs(quantity) * marks[symbol] * max(
                            equity_policy.short_maintenance_rate if quantity < ZERO else equity_policy.long_maintenance_rate,
                            maintenance_rate(marks[symbol], short=quantity < ZERO,
                                asset_requirement=(account.maintenance_requirements or {})[symbol] * 100))
                            for symbol, quantity in inventory.items() if quantity), ZERO)
                        reserve = sum((abs(quantity) * marks[symbol] * (
                            equity_policy.short_reserve_rate if quantity < ZERO else equity_policy.long_reserve_rate)
                            for symbol, quantity in inventory.items() if quantity), ZERO)
                        occupied = None if maintenance is None else max(initial, maintenance) + reserve
                    gross = sum((abs(quantity) * marks[symbol]
                                 for symbol, quantity in inventory.items() if quantity), ZERO)
                    nav = self.store.portfolio_risk.owner_economic_nav(account, owner, currency)
                    multipliers, _ = self.store.portfolio_risk._multipliers(
                        account_id, self.store.portfolio_risk.config(account_id)[1])
                    effective = sum((abs(quantity) * marks[symbol] *
                        multipliers.get(symbol, Decimal(1))
                        for symbol, quantity in inventory.items() if quantity), ZERO)
                    rooms = []
                    for name, ceiling in equity_policy.exposure_limits(nav):
                        if ceiling is not None:
                            rooms.append(ceiling - (gross if name == 'GROSS' else effective) - capital.reserved)
                    if equity_policy.max_initial_margin is not None:
                        rooms.append(equity_policy.max_initial_margin - initial - capital.reserved)
                    if equity_policy.initial_margin_basis == 'broker_equity' or not rooms:
                        if occupied is not None:
                            rooms.append(nav - occupied - capital.reserved)
                    remaining = min(rooms) if complete else None
                strategies.append(StrategyRiskSnapshot(capital, occupied, basis,
                    report.realized_pnl, report.unrealized_pnl, report.execution_fees,
                    payment, nav, remaining, tuple(report.positions), complete, wallet, report.corporate_cash_flow))
            balance = next((asset for asset in account.assets if asset.currency == currency), None)
            allocated = self.store.allocated_capital(account_id)
            return AccountRiskSnapshot(account_id, currency, account.observed_at,
                reconciled, None if balance is None else balance.available, budget, allocated,
                tuple(strategies), margin_attribution)

    def snapshot(self, account_id, strategy_id):
        context = nullcontext() if self.store.db.in_transaction else self.store.transaction()
        with context:
            return self._snapshot(account_id, strategy_id)

    def _snapshot(self, account_id, strategy_id):
        allocation = self.store.allocation(account_id, strategy_id)
        row = self.store.db.execute(
            'SELECT paused FROM capital_instances WHERE account=? AND strategy=?',
            (account_id, strategy_id)).fetchone()
        if row is None:
            raise KeyError((account_id, strategy_id))
        cash = self.store.cash(account_id, strategy_id, reserve=False)
        available = self.store.cash(account_id, strategy_id)
        reserved = cash - available
        if self.futures_margin_policy(account_id, strategy_id) is not None:
            from .control import inventory_effect
            from .contracts import TERMINAL
            holdings = self.store.holdings(account_id, strategy_id)
            fee_rate = Decimal(self.store.db.execute(
                'SELECT fee_rate FROM capital_accounts WHERE account=?', (account_id,)).fetchone()[0])
            reserved = ZERO
            for owner, order in self.store.active_orders(account_id):
                if owner != strategy_id:
                    continue
                snapshot = order['record'].snapshot
                if snapshot.status in TERMINAL and not order['uncertain']:
                    continue
                intent = snapshot.intent
                remaining = intent.quantity - snapshot.cumulative_filled_quantity
                amount = remaining * order['reservation_price']
                effect = inventory_effect(intent.side, remaining, holdings.get(intent.instrument_id, ZERO))
                reserved += amount * (fee_rate if effect in {'REDUCE', 'CLOSE'} else 1 + fee_rate)
        return CapitalSnapshot(account_id, strategy_id, allocation['allocation_id'],
                               allocation['capital'], cash, reserved, bool(row[0]))
