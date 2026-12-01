"""Point-in-time Decimal fee rules; parameters require external evidence."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from factorlab.trading.contracts import decimal_value, utc

D = Decimal


@dataclass(frozen=True)
class FeeRule:
    platform: str
    effective_from: datetime
    effective_to: datetime
    source: str
    formula: str
    rate: Decimal
    quantum: Decimal
    rounding: str = 'ceiling'
    exponent: int = 1
    minimum: Decimal = D(0)
    rounding_scope: str = 'order'
    balance_quantum: Decimal = D('.01')

    def __post_init__(self):
        utc(self.effective_from)
        utc(self.effective_to)
        if self.effective_to <= self.effective_from or not self.source:
            raise ValueError('fee rule needs evidence and a nonempty validity interval')
        if self.formula not in {'zero', 'notional', 'quadratic', 'power'}:
            raise ValueError('unsupported evidenced fee formula')
        if self.rounding not in {'ceiling', 'half_up'} or self.exponent < 1:
            raise ValueError('unsupported fee rounding or exponent')
        decimal_value(self.rate, 'fee rate')
        decimal_value(self.quantum, 'fee quantum', positive=True)
        decimal_value(self.minimum, 'minimum fee')
        decimal_value(self.balance_quantum, 'member balance quantum', positive=True)
        if self.rounding_scope not in {'order', 'kalshi_accumulator'}:
            raise ValueError('unsupported fee rounding scope')
        if self.rounding_scope == 'kalshi_accumulator' and (self.platform != 'kalshi' or self.minimum):
            raise ValueError('Kalshi accumulator requires its evidenced no-minimum model')
        if self.formula == 'zero' and (self.rate or self.minimum):
            raise ValueError('zero fee rule cannot charge fees')

    def charge(self, quantity, price):
        """Charge one IOC order; rounding is once per order, not per depth level."""
        decimal_value(quantity, 'quantity')
        decimal_value(price, 'price')
        if price > 1:
            raise ValueError('price must be a payout fraction')
        return order_fee(self, [(quantity, price)]) if quantity else D(0)


def rule_at(rules, platform, at):
    """Unknown and overlapping historical schedules are not zero-fee schedules."""
    matches = [r for r in rules if r.platform == platform and r.effective_from <= at < r.effective_to]
    if len(matches) != 1:
        raise ValueError(f'exactly one evidenced fee rule required for {platform} at {at}')
    return matches[0]


def order_charges(rule, fills):
    """Return cash fee per buy fill, including evidenced balance rounding.

    Kalshi's current accumulator uses per-fill six-decimal ceiling and per-order
    carried overpayment. This does not imply the rule applied in past periods.
    """
    if not fills:
        return []
    modeled = []
    for quantity, price in fills:
        decimal_value(quantity, 'fill quantity', positive=True)
        decimal_value(price, 'fill price')
        if price > 1:
            raise ValueError('price exceeds payout fraction')
        base = {'zero': D(0), 'notional': price, 'quadratic': price * (1 - price),
                'power': (price * (1 - price)) ** rule.exponent}[rule.formula]
        modeled.append(rule.rate * quantity * base)
    if rule.rounding_scope == 'kalshi_accumulator':
        accumulator, charges = D(0), []
        precision = rule.balance_quantum
        for (quantity, price), model_fee in zip(fills, modeled):
            trade = (model_fee / D('.000001')).to_integral_value(rounding=ROUND_CEILING) * D('.000001')
            revenue = -quantity * price
            aligned = ((revenue - trade) / precision).to_integral_value(rounding=ROUND_FLOOR) * precision
            rounding = revenue - trade - aligned
            accumulator += rounding
            rebate = min((accumulator / precision).to_integral_value(rounding=ROUND_FLOOR),
                         ((trade + rounding) / precision).to_integral_value(rounding=ROUND_FLOOR)) * precision
            accumulator -= rebate
            charges.append(trade + rounding - rebate)
        return charges
    mode = ROUND_CEILING if rule.rounding == 'ceiling' else ROUND_HALF_UP
    total = (max(rule.minimum, sum(modeled, D(0))) / rule.quantum).to_integral_value(rounding=mode) * rule.quantum
    return [D(0)] * (len(fills) - 1) + [total]


def order_fee(rule, fills):
    return sum(order_charges(rule, fills), D(0))
