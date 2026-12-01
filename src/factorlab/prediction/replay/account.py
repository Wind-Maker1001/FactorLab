"""Prediction-claim settlement adapter over shared Decimal portfolio accounting."""
from dataclasses import dataclass, field
from decimal import Decimal

from factorlab.trading.contracts import Side, decimal_value, utc
from factorlab.trading.portfolio_accounting import OwnedPosition, account_fill

D = Decimal


@dataclass
class VirtualAccount:
    platform: str
    currency: str
    cash: Decimal
    inventory: dict[str, OwnedPosition] = field(default_factory=dict)
    realized: Decimal = D(0)
    fees: Decimal = D(0)
    receivables: dict[str, Decimal] = field(default_factory=dict)
    closed: set[str] = field(default_factory=set)
    journal: list[dict] = field(default_factory=list)
    capital_seconds: Decimal = D(0)
    elapsed_seconds: Decimal = D(0)
    last_time: object = None

    def __post_init__(self):
        decimal_value(self.cash, 'initial cash', positive=True)
        self.initial_cash = self.cash
        if self.platform not in {'polymarket', 'kalshi'}:
            raise ValueError('unsupported research platform')

    def advance(self, at):
        utc(at)
        if self.last_time is not None:
            if at < self.last_time:
                raise ValueError('account event time regression')
            seconds = D(str((at - self.last_time).total_seconds()))
            committed = sum((p.cost_basis for p in self.inventory.values()), D(0))
            self.capital_seconds += seconds * committed
            self.elapsed_seconds += seconds
        self.last_time = at

    def buy(self, key, quantity, price, fee, at, *, event_id):
        self.advance(at)
        if key in self.closed:
            raise ValueError('cannot buy a settled claim')
        decimal_value(quantity, 'fill quantity', positive=True)
        decimal_value(price, 'fill price', positive=True)
        decimal_value(fee, 'fill fee')
        if price > 1 or quantity * price + fee > self.cash:
            raise ValueError('fill exceeds payout bound or platform cash')
        old = self.inventory.get(key, OwnedPosition(D(0), D(0)))
        updated, realized = account_fill(old, Side.BUY, quantity, quantity * price, fee)
        cash = self.cash - quantity * price - fee
        self.inventory[key] = updated
        self.realized += realized
        self.cash = cash
        self.fees += fee
        self.journal.append(dict(kind='fill', event_id=event_id, time=at, leg_id=key,
                                 quantity=quantity, price=price, fee=fee, cash=cash))

    def resolve(self, key, at, *, payout, refund_fraction=D(0), event_id):
        """Recognize final claim value, not spendable cash until payment arrives.

        Refund fraction applies to entry notional, not execution fees. Zero payout
        is a valid resolution; no zero-price synthetic sell is generated.
        """
        self.advance(at)
        decimal_value(payout, 'settlement payout')
        decimal_value(refund_fraction, 'refund fraction')
        if payout > 1 or refund_fraction > 1 or key in self.closed:
            raise ValueError('invalid or duplicate claim resolution')
        owned = self.inventory[key]
        entry_notional = sum((r['quantity'] * r['price'] for r in self.journal
                              if r['kind'] == 'fill' and r['leg_id'] == key), D(0))
        amount = owned.quantity * payout + refund_fraction * entry_notional
        self.realized += amount - owned.cost_basis
        self.receivables[key] = amount
        self.closed.add(key)
        self.journal.append(dict(kind='resolution', event_id=event_id, time=at,
                                 leg_id=key, amount=amount, realized=amount - owned.cost_basis))
        # Basis remains committed until cash is paid, even though PnL is recognized.

    def pay(self, key, at, *, event_id):
        self.advance(at)
        amount = self.receivables.pop(key)
        self.cash += amount
        del self.inventory[key]
        self.journal.append(dict(kind='payment', event_id=event_id, time=at,
                                 leg_id=key, amount=amount, cash=self.cash))

    def view(self, at, marks, *, fx):
        """Marks and FX must be point-in-time observations supplied by the caller."""
        self.advance(at)
        decimal_value(fx, 'currency USD value', positive=True)
        value = sum(self.receivables.values(), D(0))
        unrealized = D(0)
        for key, owned in self.inventory.items():
            if key in self.closed:
                continue
            mark = marks[key]
            decimal_value(mark, 'mark')
            if mark > 1:
                raise ValueError('mark exceeds payout fraction')
            value += owned.quantity * mark
            unrealized += owned.quantity * mark - owned.cost_basis
        utilization = (self.capital_seconds / (self.elapsed_seconds * self.initial_cash)
                       if self.elapsed_seconds else None)
        return dict(time=at, platform=self.platform, currency=self.currency,
                    available_cash=self.cash, unsettled_assets=value,
                    nav_usd=(self.cash + value) * fx, realized_pnl=self.realized,
                    unrealized_pnl=unrealized, fees=self.fees,
                    capital_dollar_days=self.capital_seconds / D(86400),
                    cost_weighted_holding_days=(self.capital_seconds / D(86400) /
                        sum((r['quantity'] * r['price'] + r['fee'] for r in self.journal
                             if r['kind'] == 'fill'), D(0))
                        if any(r['kind'] == 'fill' for r in self.journal) else None),
                    capital_utilization=utilization, fx=fx)
