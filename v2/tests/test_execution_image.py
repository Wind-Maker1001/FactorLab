import json
from types import SimpleNamespace
from unittest import TestCase

from test_synthetic_orders import SyntheticOrders


class BadEquality:
    def __eq__(self, other):
        raise RuntimeError('unexpected equality')


def outcome(fn):
    try:
        return fn()
    except Exception as exc:
        return type(exc), str(exc)


def cases():
    row = dict(allocation_seq=1, oid='o', remote=1, symbol='X', qty=1, price='10', fee='0', executed_at=1, settle_at=None)
    yield {'f': row}, {'f': dict(reversed(list(row.items())))}
    yield {'f': row}, {'f': dict(row, fee='1')}
    yield {'f': row}, {'f': row, 'g': row}
    yield {'f': row}, {1: row, 'f': row}
    yield {'1': row}, {1: row}
    yield {'f': row}, {'f': {**row, 1: None}}
    cycle = []
    cycle.append(cycle)
    for x in (True, 1.0, '1', BadEquality(), cycle, object(), {1: 2, 'x': 3}):
        yield {'f': row}, {'f': dict(row, remote=x)}
    for x, y in ((0.0, -0.0), (float('nan'), float('nan')), (float('inf'), -float('inf')),
                 ([1], [True]), ([1], (1,)), ({'x': 1}, {'x': 1.0}), (0, False)):
        yield {'f': dict(row, remote=x)}, {'f': dict(row, remote=y)}


def compare(cls, expected, actual):
    scope = dict(venue='alpaca', environment='paper', account='acct')
    def capture(request):
        common = dict(scope, challenge=request['challenge'], through=0, complete=True, account_cut='cut')
        proof = dict(common, oid='new', symbol='X', outcome='history', account_lifetime=True, ever_accepted=False)
        return dict(common, history=proof, cash_basis='stock_cash', cash='10', positions={},
                    account_lifetime=True, acceptances={}, open_orders={}, executions=actual)
    adapter = cls('stock', SimpleNamespace(scope=scope, admission_snapshot=capture), lambda: 0)
    venue = SimpleNamespace(db=SimpleNamespace(execute=lambda sql: SimpleNamespace(fetchone=lambda: (0,))))
    account = SimpleNamespace(positions={}, cash=10, pending={'new': dict(status='READY', symbol='X')})
    journal = SimpleNamespace(execute=lambda sql: [(json.dumps(dict(row, fid=fid, kind='fill')),) for fid, row in expected.items()])
    return adapter.recovered(venue, account, journal, 'new')


class ExecutionImage(TestCase):
    def test_canonical_results_and_errors(self):
        for index, (expected, actual) in enumerate(cases()):
            with self.subTest(index=index):
                reference = outcome(lambda: json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True))
                self.assertEqual(outcome(lambda: compare(SyntheticOrders, expected, actual)), reference)
