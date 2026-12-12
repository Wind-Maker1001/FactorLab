"""Execute with the installed execution and variance wheels, taking the reference JSON as argv[1]."""
from decimal import Decimal
import json
from pathlib import Path
import sys

from fl2.ledger import Account
from fl2vol.volatility import next_variance


def state(account, expected):
    snapshot = account.snapshot()
    actual = tuple(Decimal(snapshot[k]) for k in ('cash', 'reserved', 'available', 'position'))
    assert actual == expected, (actual, expected)
    return list(map(str, actual))


reference = json.loads(Path(sys.argv[1]).read_text())
assert abs(next_variance(1, 2, .02, .08, .90) - 1.24) < 1e-10
errors = []
common, stress = reference['paths']
h = 1
for r, expected in zip(common['r'], common['h'], strict=True):
    h = next_variance(h, r, .02, .07, .90)
    errors.append(abs(h - expected))
    assert errors[-1] <= 1e-10 + 1e-8 * abs(expected), (len(errors), h, expected)
uncapped = next_variance(1, stress['r'][0], .02, .07, .90)
assert uncapped > stress['h'][0] == 400
account = Account('stock', 1000)
account.order('o', 5, 100)
trace = [state(account, (1000, 500, 500, 0))]
for _ in range(2):
    account.fill('o', 'f', 2, 99, 0)
    trace.append(state(account, (802, 300, 502, 2)))
account.cancel('o')
trace.append(state(account, (802, 0, 802, 2)))
fee = Decimal(str(reference['commission']))
assert fee == Decimal('0.20')
charged = Account('stock', 1000)
charged.order('b', 2, 100)
charged.fill('b', 'bf', 2, 100, fee)
state(charged, (Decimal('799.80'), 0, Decimal('799.80'), 2))
print(json.dumps({'steps': len(errors), 'max_error': max(errors), 'stress': [stress['h'][0], uncapped],
                  'cash_reserved_available_position': trace, 'fee_input': str(fee)}))
