from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
from test_external_execution import session


def quote(price, volume=2):
    return {'X': dict(price=price, volume=volume, tradable=True)}


def reduce(asset, now, forecast, state, config):
    return {'A': dict(symbol='X', quantity=-3, expires_at=now+60)}, state


class DispatchFunds(TestCase):
    def test_same_symbol_reduction(self):
        for control in ('stop', 'halt', None):
            with self.subTest(control=control), TemporaryDirectory() as tmp:
                root = Path(tmp)
                installed = {'A': (1, reduce)}
                with Host(root, 'perp', installed) as h:
                    p = h.portfolio
                    p.minute(60, quote(100000), {'X': {'A': 2}})
                    resume = p.resume
                    def interrupt(now):
                        if p.account.decision_time == 120:
                            raise InterruptedError
                        return resume(now)
                    with patch.object(p, 'resume', interrupt), self.assertRaises(InterruptedError):
                        p.minute(120, quote(100000), {'X': {'A': 299}})
                    p.checkpoint()
                with Host(root, 'perp', installed) as h:
                    p = h.portfolio
                    self.assertTrue(h.tick(135, quote(80000)))
                    a = p.account
                    self.assertLess(a.available, 0)
                    self.assertEqual(a.pending['X-120']['status'], 'READY')
                    sell = a.pending['X-135']
                    self.assertEqual((sell['qty'], sell['reduce_only'], sell['status']), (-2, True, 'LIVE'))
                    if control:
                        getattr(p, control)(136)
                        self.assertFalse(p.resume(136))
                        self.assertEqual(set(a.pending), {'X-135'})
                    else:
                        self.assertTrue(h.tick(150, quote(80000, 1)))
                        self.assertEqual(a.position('X'), 1)
                        self.assertEqual(a.pending['X-135']['qty'], -1)
                        self.assertEqual(set(a.pending), {'X-120', 'X-135'})
                    p.venue.trade(180, quote(80000))
                    p.reconcile(180)
                    if not control:
                        p.resume(180)
                    self.assertEqual(a.position('X'), 0)
                    self.assertEqual(a.reserved, 0)
                    self.assertFalse(a.pending)
                    self.assertEqual(p.db.execute("SELECT count(*) FROM events WHERE json_extract(body,'$.kind')='sending'").fetchone()[0], 2)

    def test_pending_sales_cannot_cross_zero(self):
        with TemporaryDirectory() as tmp, Host(Path(tmp), 'perp', {'A': (1, reduce)}) as h:
            p = h.portfolio
            p.minute(60, quote(100000), {'X': {'A': 2}})
            sales = [dict(key=k, symbol='X', qty=-1, limit='100000') for k in 'abc']
            p.minute(120, quote(100000), {}, intents={'A': sales})
            self.assertEqual([o['qty'] for o in p.account.pending.values()], [-1, -1])
            p.venue.trade(135, quote(100000))
            p.reconcile(135)
            self.assertEqual(p.account.position('X'), 0)
            self.assertEqual(p.account.reserved, 0)

    def test_funding_before_first_attempt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            h, ticks, wire = session(root, 'perp')
            with h:
                self.assertTrue(h.tick(60, ticks))
                fill = dict(wire.fill, qty=2, fee='0.10', settle_at=None)
                wire.history = [fill]
                wire.add(wire.end, fill)
                p = h.portfolio
                self.assertTrue(p.reconcile(64))
                ticks['Y']['price'] = 14877000
                image = dict(cash='9999.90', through=len(wire.rows), positions={'X': 2}, funding_income=[],
                             acceptances={'X-60': dict(symbol='X', remote=17)},
                             executions={fill['fid']: {k: fill[k] for k in
                                         'oid remote symbol qty price fee executed_at settle_at allocation_seq'.split()}})
                wire.account_snapshot = lambda token: dict(wire.opening_snapshot(token), **image)
                with patch.object(p._adapter, 'attempt', side_effect=InterruptedError), self.assertRaises(InterruptedError):
                    p.minute(120, ticks, {'Y': {'B': 2}})
                self.assertEqual(p.account.available, D('.35'))
            h, ticks, wire = session(root, 'perp')
            with h:
                p = h.portfolio
                ticks['Y']['price'] = 14877000
                wire.history = [fill]
                wire.add(wire.end, fill)
                charge = dict(wire.scope, symbol='X', asset='USDT', id='d', time=130000, amount='-0.36',
                              position=2, mark='100000', rate='.0018')
                wire.add(dict(charge, kind='funding'))
                image.update(cash='9999.54', through=len(wire.rows), funding_income=[charge])
                wire.account_snapshot = lambda token: dict(wire.opening_snapshot(token), **image)
                wire.query_funding = lambda req: dict(req, authoritative=True, complete=True, account_lifetime=True,
                                                     payments=image['funding_income'])
                with patch.object(wire, 'send', side_effect=AssertionError('uncovered opening')):
                    self.assertTrue(p.resume(135))
                    self.assertEqual(p.account.available, D('-.01'))
                    self.assertEqual(p.account.pending['Y-120']['status'], 'READY')
                    self.assertEqual(p.account.reserved, D('9932.88'))
                credit = dict(charge, id='credit', time=136000, amount='.01', rate='-.00005')
                image.update(cash='9999.55', funding_income=[charge, credit])
                def accept(req):
                    return dict(wire.scope, kind='accept', oid=req['oid'], symbol='Y', remote=18, accepted_at=137)
                with patch.object(wire, 'send', side_effect=accept) as send:
                    p.resume(137)
                    send.assert_called_once()
                    self.assertEqual(p.account.available, 0)
                    self.assertEqual(p.account.pending['Y-120']['status'], 'LIVE')
