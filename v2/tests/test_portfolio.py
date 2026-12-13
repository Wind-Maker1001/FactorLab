import json
import tempfile
import unittest
from decimal import Decimal as D

from fl2.portfolio import Portfolio


def ticks(symbols='ABC', price=100, volume=2, **kwargs):
    return {s: dict(price=price, volume=volume, tradable=True, **kwargs) for s in symbols}


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def test_checkpoint_before_owner_flows(self):
        with Portfolio(self.root, 'stock') as p:
            p.minute(60, ticks(), {'A': {'client': 8}})
            p.minute(120, ticks(), {})
            p.checkpoint()
            with p.db:
                p.db.execute("UPDATE checkpoint SET body=json_remove(body,'$.flows')")
            p.minute(180, ticks(), {})
        with Portfolio(self.root, 'stock') as p:
            self.assertEqual(p.account.flows, {'client': D('-400.20')})
            self.assertEqual(p.account.reserved, D('400.20'))

    def test_day_cancel_and_session(self):
        with Portfolio(self.root, 'stock') as p:
            p.minute(60, ticks(), {'A': {'fixed': 6}}, tif='DAY', end=180)
            p.minute(120, ticks(), {})
            self.assertEqual(p.account.position('A'), 2)
            p.checkpoint()
        with Portfolio(self.root, 'stock') as p:
            p.cancel('A-60', 180)
            p.minute(180, ticks(), {})
            self.assertEqual(p.account.position('A'), 2)
            self.assertEqual(p.account.reserved, 0)
            self.assertEqual(p.venue.protocol.query('A-60')['status'], 'expired')
            p.minute(240, ticks(), {'A': {'fixed': 6}}, tif='DAY', end=300)
            p.minute(300, ticks(), {})
            self.assertEqual(p.account.position('A'), 2)
            p.minute(360, ticks(arrival=dict(price=100, volume=2)), {'A': {'fixed': 6}}, tif='IOC')
            self.assertFalse(p.account.pending)
            self.assertEqual(p.account.position('A'), 4)
            p.minute(420, ticks(), {})
            self.assertEqual(p.account.position('A'), 4)
            self.assertFalse(p.account.pending)
            p.minute(480, ticks(), {'A': {'fixed': 6}})
            p.minute(540, {'A': dict(price=100, volume=50, tradable=False)}, {})
            p.minute(90000, ticks(), {'A': {'fixed': 12}}, send_before=90000)
            self.assertEqual(p.account.position('A'), 6)
            self.assertFalse(p.account.pending)
            first = p.venue.protocol.history(limit=1)[0]
            self.assertEqual(len(p.venue.protocol.history(first['id'])), 2)

    def test_late_fill_then_duplicate(self):
        with Portfolio(self.root, 'stock') as p:
            p.minute(60, ticks(), {'A': {'risk': 4}})
            v = p.venue
            v.trade(120, ticks('A'))
            v.cancel('A-60', 125)
            fill, cancel = [json.loads(row[0]) for row in v.db.execute('SELECT body FROM reports ORDER BY seq DESC LIMIT 2')][::-1]
            with v.db:
                v.db.execute('DELETE FROM reports WHERE seq>?', (p.account.remote_cursor+1,))
                v.report(**cancel)
            p.resume(130)
            self.assertGreater(p.account.reserved, 0)
            with v.db:
                v.report(**fill)
            p.resume(140)
            p.checkpoint()
            with v.db:
                v.report(**fill)
        with Portfolio(self.root, 'stock') as p:
            p.resume(150)
            self.assertEqual(p.account.cash, D('9799.90'))
            self.assertFalse(p.account.pending)
            self.assertEqual(p.account.position('A'), 2)

    def test_budget_shared_exit_and_settlement(self):
        with Portfolio(self.root, 'stock', 1001) as p:
            p.minute(60, ticks(), {s: {'risk1': 1, 'risk2': 1, 'fixed': 2} for s in 'ABC'})
            self.assertEqual([o['qty'] for o in p.account.pending.values()], [4, 4, 2])
            p.minute(120, ticks(volume=6), {'A': {'fixed': 0, 'risk1': 3}, 'C': {'risk1': 6}})
            self.assertEqual(p.account.pending['A-120']['qty'], -2)
            p.minute(180, ticks(settle_at=300), {'C': {'risk1': 6}})
            self.assertFalse(p.account.pending)
            p.minute(240, ticks(dividend='1.00'), {})
            self.assertEqual(p.account.cash, D('208.40'))
            with self.assertRaisesRegex(ValueError, 'price'):
                p.minute(300, dict(ticks(), A=dict(price=0, volume=5, tradable=True)),
                         {'C': {'risk1': 6}, 'A': {'risk1': 9}})
            p.minute(300, {s: t for s, t in ticks().items() if s != 'A'}, {'C': {'risk1': 6}})
            self.assertEqual(list(p.account.pending), ['C-300'])
            self.assertEqual(p.account.pending['C-300']['qty'], 2)

    def test_cross_margin_and_adl(self):
        with Portfolio(self.root, 'perp', 101) as p:
            p.minute(60, ticks(price=10000), {s: {'risk': 6, 'fixed': 5} for s in 'ABC'})
            self.assertEqual([o['qty'] for o in p.account.pending.values()], [11, 11, 8])
            p.minute(120, ticks(price=10000, volume=12), {})
            self.assertEqual(D(p.account.snapshot()['margin']), 100)
            p.minute(180, ticks('A', price=10000, funding='.01', mark=9000), {'C': {'risk': 20}})
            self.assertEqual(p.account.funding, D('.99'))
            self.assertLess(p.account.available, 0)
            p.minute(240, ticks(price=10000, mark=9000), {'B': {'risk': 0}, 'C': {'risk': 20}})
            self.assertEqual(list(p.account.pending), ['B-240'])
            self.assertTrue(p.account.pending['B-240']['reduce_only'])
            p.minute(300, ticks('ABC', price=11000, adl=1), {})
            self.assertEqual(p.account.position('B'), 8)
            self.assertEqual(p.account.realized, 5)
            self.assertEqual(p.venue.protocol.query('A', 'A-60')['status'], 'FILLED')
            self.assertEqual(p.venue.protocol.history('B', from_id=2)[0]['qty'], '-0.002')

    def test_disconnected(self):
        with Portfolio(self.root, 'perp') as p:
            p.minute(60, ticks(price=10000), {s: {'fixed': 8} for s in 'ABC'})
            before = p.account.reserved
            p.venue.online = False
            self.assertFalse(p.minute(120, ticks(price=10000), {'A': {'fixed': 50}}))
            self.assertEqual(p.account.reserved, before)
            p.venue.online = True
            p.minute(180, ticks(price=10000), {})
            self.assertEqual(p.account.position('A'), 4)
            self.assertEqual(p.account.reserved, before / 2)

    def test_accept_after_terminal_before_fill(self):
        with Portfolio(self.root, 'perp') as p:
            p.minute(60, ticks('A', price=10000), {'A': {'fixed': 4}})
            # Stream duplicate acknowledgment arrives after a terminal snapshot.
            p.venue.trade(120, ticks('A', price=10000))
            p.venue.cancel('A-60', 121)
            v = p.venue
            fill, cancel = [json.loads(r[0]) for r in v.db.execute(
                'SELECT body FROM reports ORDER BY seq DESC LIMIT 2')][::-1]
            with v.db:
                v.db.execute('DELETE FROM reports WHERE seq>?', (p.account.remote_cursor+1,))
                v.report(**cancel)
                v.report(kind='accept', oid='A-60', remote=1, accepted_at=60)
            p.resume(125)
            self.assertEqual(p.account.pending['A-60']['status'], 'AWAITING_FILLS')
            self.assertEqual(p.account.count, 1)
            with v.db:
                v.report(**fill)
            p.resume(130)
            self.assertEqual(p.account.position('A'), 2)
            self.assertFalse(p.account.pending)

    def test_instance_removed_and_resumed(self):
        saved = {'version': 1, 'payload': {'cursor': 60, 'next': 180}}
        with Portfolio(self.root, 'stock', 601) as p:
            p.minute(60, ticks('A'), {'A': {'old': 5}}, states={'old': saved})
            p.minute(120, ticks('A'), {})
            self.assertEqual((p.account.positions, p.account.reserved), ({'A': {'old': 2}}, D('300.15')))
            p.checkpoint()
            p.venue.trade(180, ticks('A', volume=1))
        with Portfolio(self.root, 'stock') as p:
            p.resume(181)
            a = p.account
            self.assertEqual((a.cash, a.reserved, a.fees), (D('300.85'), D('200.10'), D('.15')))
            self.assertEqual((a.positions, a.flows), ({'A': {'old': 3}}, {'old': D('-300.15')}))
            p.minute(240, ticks('A', volume=0), {'A': {'other': 5}}, states={'other': {'version': 2}})
            self.assertEqual(a.pending['A-240']['owners'], {'other': 1})
            p.cancel('A-60', 241)
            self.assertEqual(a.reserved, D('100.05'))
            self.assertEqual(a.state['old'], saved)
        with Portfolio(self.root, 'stock') as p:
            p.minute(240, ticks('A'), {'A': {'old': 4}})
            self.assertEqual(list(p.account.pending), ['A-240'])
            p.minute(300, ticks('A'), {'A': {'old': 4}}, states={'old': {'version': 1, 'payload': {'cursor': 300}}})
            self.assertEqual(p.account.pending['A-300']['owners'], {'old': 1})
            p.minute(360, ticks('A'), {})
            self.assertEqual(p.account.positions, {'A': {'old': 4, 'other': 1}})
            self.assertEqual(p.account.state['old']['payload']['cursor'], 300)
            self.assertEqual(p.account.cash, D('100.75'))
