import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
from unknown_audit import inspect_unknown


class UnknownAudit(TestCase):
    def test_stock(self):
        self.exercise('stock')

    def test_perp(self):
        self.exercise('perp')

    def exercise(self, asset):
        stock = asset == 'stock'
        oid = 'X-60'
        root = self.enterContext(TemporaryDirectory())
        def strategy(m, now, *args):
            return {'A': dict(symbol='X', quantity=2, expires_at=now+60)}, {}
        def host():
            return Host(root, asset, {'A': (1, strategy)})
        with host() as h:
            p = h.portfolio
            send = p.venue.send
            def lost(*args):
                send(*args)
                raise ConnectionError
            with patch.object(p.venue, 'send', lost), self.assertRaises(ConnectionError):
                h.tick(60, {'X': dict(price=100 if stock else 100000, volume=1, tradable=True)})
            p.checkpoint()
        h = self.enterContext(host())
        p = h.portfolio
        order = p.account.pending[oid]
        def snapshot():
            return (p.dump(), p.account.reserved, p.db.total_changes, p.venue.db.total_changes,
                    p.db.execute('SELECT seq,body FROM events ORDER BY seq').fetchall())
        before = snapshot()
        self.assertGreater(p.account.reserved, 0)
        self.enterContext(patch.object(p.venue, 'send', side_effect=AssertionError))
        self.enterContext(patch.object(p.venue.protocol, 'query', side_effect=AssertionError))
        scope = dict(venue='alpaca' if stock else 'usdm', environment='demo', account='A', oid=oid, symbol='X')
        issue = dict(scope, qty=2, lot_size='1' if stock else '.001', limit='100' if stock else '100000',
                     tif='GTC', reduce_only=False, sent_ns=60000000000)
        if stock:
            row = dict(client_order_id=oid, symbol='X', id='X-remote', side='buy', qty='2', filled_qty='1',
                       type='limit', time_in_force='gtc', limit_price='100', submitted_at='1970-01-01T01:01:00+01:00')
        else:
            row = dict(clientOrderId=oid, symbol='X', orderId=1, side='BUY', origQty='.002', executedQty='.001',
                       type='LIMIT', timeInForce='GTC', price='100000', time=60000, positionSide='BOTH',
                       reduceOnly=False, status='PARTIALLY_FILLED', cumQuote='100')
        query = dict(scope, outcome='found', row=row, observed_ns=90000000000)
        remote = row['id' if stock else 'orderId']
        def check(status, q=query, i=issue, o=order):
            input_copy = deepcopy((q, i, o))
            result = inspect_unknown(asset, oid, o, q, issuance=i)
            self.assertEqual(result['status'], status, result)
            self.assertEqual((q, i, o), input_copy)
            if status == 'candidate_only':
                self.assertEqual(result['candidate']['account'], i['account'])
                self.assertEqual(result['candidate']['remote'], remote)
            else:
                self.assertIsNone(result['candidate'])
        check('unverified_scope', i=None)
        check('unverified_scope', i={'simulation_id':'00000000-0000-0000-0000-000000000001'})
        check('unverified_scope', dict(query, account=None))
        check('candidate_only')
        if stock:
            check('candidate_only', dict(query, row=dict(row, extended_hours=False)),
                  dict(issue, extended_hours=False))
            for value in (True, 0, 1, None, 'false'):
                check('order_conflict', dict(query, row=dict(row, extended_hours=value)))
                check('order_conflict', i=dict(issue, extended_hours=value))
                check('order_conflict', o=dict(order, extended_hours=value))
        check('candidate_only', dict(query, account='B'), dict(issue, account='B'))
        check('account_conflict', dict(query, account='B'))
        check('account_conflict', dict(query, environment='other'))
        check('account_conflict', dict(query, row=dict(row, account='B')))
        check('identity_conflict', dict(query, symbol='Y'))
        check('identity_conflict', i=dict(issue, oid='X-61'))
        check('unverified_time', i=dict(issue, sent_ns=None))
        check('unverified_time', dict(query, observed_ns=None))
        check('time_conflict' if stock else 'unverified_time', i=dict(issue, sent_ns=60000000001))
        check('unverified_unit', i={k:v for k,v in issue.items() if k!='lot_size'})
        check('order_conflict', i=dict(issue, lot_size='.001' if stock else '1'))
        check('remote_conflict', i=dict(issue, remote='other' if stock else 2))
        check('remote_conflict', o=dict(order, remote='other' if stock else '1'))
        check('candidate_only', i=dict(issue, remote=remote))
        for outcome in ('not_found', 'failed'):
            check(outcome, dict(scope, outcome=outcome))
        for key, value in [('symbol', 'Y'), ('client_order_id' if stock else 'clientOrderId', 'X-61'),
                           ('side', 'sell' if stock else 'SELL'), ('qty' if stock else 'origQty', '.002' if stock else '2'),
                           ('limit_price' if stock else 'price', '99'), ('id' if stock else 'orderId', 1 if stock else '1')]:
            check('order_conflict', dict(query, row=dict(row, **{key:value})))
        stamp = 'submitted_at' if stock else 'time'
        for status, value in [('candidate_only' if stock else 'unverified_time', '1970-01-01T00:01:30.000000000Z' if stock else 90000),
                              ('time_conflict', '1970-01-01T00:01:30.000000001Z' if stock else 90001),
                              ('unverified_time', '1970-01-01T00:01:30.0000000001Z' if stock else '60000'),
                              ('unverified_time', None)]:
            check(status, dict(query, row=dict(row, **{stamp:value})))
        t = 60_000_000_000
        if stock:
            check('candidate_only', dict(query, observed_ns=t))
            check('candidate_only', dict(query, observed_ns=t+1,
                  row=dict(row, submitted_at='1970-01-01T00:01:00.000000001Z')), dict(issue, sent_ns=t+1))
            check('time_conflict', dict(query, observed_ns=t), dict(issue, sent_ns=t+1))
        else:
            for left, right, status in [
                    (0, 999999, 'candidate_only'), (-1, 1000000, 'candidate_only'),
                    (0, 0, 'unverified_time'), (-1, 0, 'unverified_time'),
                    (1, 999999, 'unverified_time'), (999999, 999999, 'unverified_time'),
                    (0, 999998, 'unverified_time'), (100, 200, 'unverified_time'),
                    (-1000000, -1, 'time_conflict'), (1000000, 1000001, 'time_conflict'),
                    (200, 100, 'time_conflict')]:
                with self.subTest(left=left, right=right):
                    check(status, dict(query, observed_ns=t+right), dict(issue, sent_ns=t+left))
            for lot, qty in [('.01', '.02'), ('1', '2'), ('.0001', '.0002')]:
                with self.subTest(lot=lot):
                    check('order_conflict', dict(query, row=dict(row, origQty=qty, status='NEW',
                          executedQty='0', cumQuote='0')), dict(issue, lot_size=lot))
            check('candidate_only', i=dict(issue, lot_size='0.00100'))
            check('order_conflict', dict(query, row=dict(row, positionSide='LONG')))
            check('order_conflict', dict(query, row=dict(row, reduceOnly=True)))
        self.assertEqual(snapshot(), before)
