"""Explicit hypothetical conversion friction, not a live transfer facility."""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_FLOOR

from factorlab.trading.contracts import decimal_value, utc

D = Decimal


@dataclass
class ConversionLedger:
    accounts: dict
    pending: dict = field(default_factory=dict)
    completed: set = field(default_factory=set)
    fees_usd: Decimal = D(0)

    def dispatch(self, identity, source, destination, amount, *, at, arrives_at,
                 source_fx, destination_fx, fee_fraction, fixed_fee, destination_step):
        """FX is a locked hypothetical conversion quote, not a historical fact."""
        utc(at)
        utc(arrives_at)
        if arrives_at <= at or source == destination:
            raise ValueError('conversion requires distinct platforms and positive delay')
        if identity in self.pending or identity in self.completed:
            raise ValueError('duplicate conversion identity')
        for name, value in [('amount', amount), ('source FX', source_fx),
                            ('destination FX', destination_fx), ('destination step', destination_step)]:
            decimal_value(value, name, positive=True)
        decimal_value(fee_fraction, 'conversion fee fraction')
        decimal_value(fixed_fee, 'conversion fixed fee')
        fee = amount * fee_fraction + fixed_fee
        debit = self.accounts[source]
        if amount > debit.cash or fee >= amount:
            raise ValueError('conversion cannot be funded or fees consume principal')
        converted = ((amount - fee) * source_fx / destination_fx / destination_step).to_integral_value(
            rounding=ROUND_FLOOR) * destination_step
        debit.advance(at)
        debit.cash -= amount
        self.pending[identity] = dict(destination=destination, amount=converted, arrives_at=arrives_at,
                                      destination_fx=destination_fx, dispatched_at=at,
                                      source=source, source_amount=amount)
        loss = amount * source_fx - converted * destination_fx
        self.fees_usd += loss
        return dict(converted=converted, friction_usd=loss, available_at=arrives_at,
                    assumption='hypothetical locked conversion quote')

    def receive(self, identity, at):
        pending = self.pending[identity]
        if at < pending['arrives_at']:
            raise ValueError('conversion cash has not arrived')
        account = self.accounts[pending['destination']]
        account.advance(at)
        account.cash += pending['amount']
        del self.pending[identity]
        self.completed.add(identity)

    def value(self, fx):
        """Outstanding assets use current observed destination-currency valuation."""
        return sum((p['amount'] * fx[p['destination']] for p in self.pending.values()), D(0))
