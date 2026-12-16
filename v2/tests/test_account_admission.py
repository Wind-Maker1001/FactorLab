import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from test_external_execution import session


def crash(root, asset, mode):
    h, ticks, wire = session(root, asset)
    h.tick(60, ticks)
    h.portfolio.checkpoint()
    if mode == 'ready':
        h.portfolio._adapter.attempt = lambda *args: os._exit(72)
        h.tick(120, ticks)
    os._exit(71)


def image(root, asset, wire):
    attempt = json.loads((root/'X-60').read_text())
    order = {k:attempt[k] for k in ('symbol','qty','limit','tif','reduce_only')}
    order.update(remote=wire.ack['remote'], filled=0)
    return dict(wire.scope, complete=True, through=0, funding_income=[], account_cut='venue', account_lifetime=True,
                acceptances={'X-60':dict(symbol='X',remote=wire.ack['remote'])}, cash='10000.00',
                cash_basis='stock_cash' if asset=='stock' else 'usdm_wallet',
                positions={}, open_orders={'X-60':order}, executions={})


class Admission(TestCase):
    def test_first_admission(self):
        for asset in ('stock', 'perp'):
            for mode in ('clean', 'position', 'cash', 'order', 'missing', 'timeout', 'ahead'):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    h, ticks, w = session(root, asset)
                    with h:
                        p = h.portfolio
                        w.send = Mock(wraps=w.send)
                        valid = w.account_snapshot
                        order = dict(symbol='X', remote='other' if asset=='stock' else 16,
                                     qty=2, filled=0, limit=str(ticks['X']['price']),
                                     tif='GTC', reduce_only=False)
                        changes = {'position':dict(positions={'X':2}), 'cash':dict(cash='10'),
                                   'order':dict(open_orders={'X-1':order}), 'ahead':dict(through=1)}
                        if mode != 'clean':
                            if mode == 'missing':
                                del w.account_snapshot
                            elif mode == 'timeout':
                                w.account_snapshot = Mock(side_effect=TimeoutError)
                            else:
                                w.account_snapshot = lambda token: dict(valid(token), **changes[mode])
                            self.assertFalse(h.tick(60, ticks))
                            w.send.assert_not_called()
                            self.assertFalse(p.account.pending)
                            self.assertEqual((p.account.reserved, p.account.decision_time), (0, -1))
                            self.assertFalse((root/'X-60').exists())
                        snapshot = Mock(wraps=valid)
                        w.account_snapshot = snapshot
                        self.assertTrue(h.tick(60, ticks))
                        self.assertGreaterEqual(snapshot.call_count, 2)
                        self.assertEqual(len({c.args[0] for c in snapshot.call_args_list}), snapshot.call_count)
                        self.assertTrue(p.resume(61))
                        w.send.assert_called_once()
                        self.assertEqual(w.send.call_args.args[0]['oid'], 'X-60')
                        self.assertEqual(p.account.pending['X-60']['status'], 'LIVE')
                        self.assertGreater(p.account.reserved, 0)

    def reopen(self, asset, mode):
        root = Path(self.enterContext(TemporaryDirectory()))
        proc = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), str(root), asset, mode])
        self.assertEqual(proc.returncode, 72 if mode=='ready' else 71)
        h, ticks, wire = session(root, asset)
        self.enterContext(h)
        sends = []
        facts = image(root, asset, wire)
        def send(request):
            sends.append(request['oid'])
            ack = dict(wire.ack, oid=request['oid'], symbol='Y', accepted_at=121,
                       remote='Y-r' if asset=='stock' else 18)
            facts['acceptances'][request['oid']] = dict(symbol=request['symbol'],remote=ack['remote'])
            facts['open_orders'][request['oid']] = dict({k:request[k] for k in
                ('symbol','qty','limit','tif','reduce_only')},remote=ack['remote'],filled=0)
            return ack
        wire.send = send
        return h, ticks, wire, sends, facts

    def test_historical_ready(self):
        for asset in ('stock','perp'):
            with self.subTest(asset=asset):
                h, ticks, w, sends, facts = self.reopen(asset,'ready')
                p = h.portfolio
                reserve = p.account.reserved
                self.assertFalse(p.resume(121))
                w.account_snapshot = Mock(side_effect=TimeoutError)
                self.assertFalse(p.resume(121))
                captured = []
                def snapshot(challenge):
                    captured.append(dict(facts,challenge=challenge))
                    return dict(captured[-1], complete=False)
                w.account_snapshot = snapshot
                self.assertFalse(p.resume(121))
                w.account_snapshot = lambda challenge: captured[0]
                self.assertFalse(p.resume(121))
                for change in (dict(account='wrong'),dict(environment='wrong'),dict(venue='wrong'),
                               dict(through=1),dict(cash='10'),dict(cash_basis='equity'),
                               dict(positions={'X':1}),dict(open_orders={}),dict(executions=None),
                               dict(open_orders={'X-60':dict(facts['open_orders']['X-60'],filled=1)})):
                    w.account_snapshot = lambda challenge: dict(facts,challenge=challenge,**change)
                    self.assertFalse(p.resume(121), change)
                self.assertEqual(sends, [])
                self.assertEqual(p.account.pending['Y-120']['status'], 'READY')
                self.assertEqual(p.account.reserved, reserve)
                self.assertEqual(p.account.cash, 10000)
                w.account_snapshot = lambda challenge: dict(facts,challenge=challenge)
                self.assertTrue(p.resume(121))
                self.assertTrue(p.resume(122))
                self.assertEqual(sends, ['Y-120'])

    def test_divergence_blocks_new_orders_until_fresh_capture(self):
        for asset in ('stock','perp'):
            with self.subTest(asset=asset):
                h, ticks, w, sends, facts = self.reopen(asset,'live')
                for now, change in [(120,dict(cash='10')), (180,dict(positions={'X':1})),
                                    (240,dict(open_orders={}))]:
                    w.account_snapshot = lambda challenge: dict(facts,challenge=challenge,**change)
                    self.assertFalse(h.tick(now,ticks))
                    self.assertEqual(h.portfolio.account.decision_time,60)
                    self.assertFalse(sends)
                w.account_snapshot = lambda challenge: dict(facts,challenge=challenge)
                self.assertTrue(h.tick(300,ticks))
                self.assertEqual(sends,['Y-300'])

    def test_late_execution_and_new_decision(self):
        for asset in ('stock','perp'):
            with self.subTest(asset=asset):
                h, ticks, w, sends, facts = self.reopen(asset,'live')
                p = h.portfolio
                fill = dict(w.fill,qty=2,fee='0.10')
                w.history = [dict(fill)]
                execution = {k:fill.get(k) for k in ('oid','remote','symbol','qty','price','fee','executed_at','settle_at','allocation_seq')}
                current = dict(facts, through=2, cash='9799.90' if asset=='stock' else '9999.90',
                               positions={'X':2},open_orders={},executions={'X-f1':execution})
                w.account_snapshot = lambda challenge: dict(current,challenge=challenge)
                self.assertFalse(h.tick(120,ticks))
                reserve = p.account.reserved
                w.add(w.end)
                self.assertFalse(p.resume(121))
                self.assertEqual(p.account.pending['X-60']['status'],'AWAITING_FILLS')
                self.assertEqual(p.account.reserved,reserve)
                w.add(fill)
                for change in (dict(through=1),dict(executions={}),dict(executions={'substitute':execution}),
                               dict(executions={'X-f1':dict(execution,fee='0.09')})):
                    w.account_snapshot = lambda challenge: dict(current,challenge=challenge,**change)
                    self.assertFalse(p.resume(122))
                self.assertEqual((p.account.position('X'),p.account.reserved),(2,0))
                self.assertFalse(sends)
                w.account_snapshot = lambda challenge: dict(current,challenge=challenge)
                self.assertTrue(h.tick(180,ticks))
                self.assertEqual(sends,['Y-180'])


if __name__ == '__main__':
    crash(Path(sys.argv[1]), *sys.argv[2:])
