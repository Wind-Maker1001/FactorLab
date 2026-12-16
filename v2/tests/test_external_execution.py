import os
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from test_synthetic_orders import setup, Host


def session(root, asset, *, shared_utc=True):
    strategies, ticks, wire, adapter, _ = setup(root, asset, 'ok', shared_utc=shared_utc)
    identity = dict(wire.scope, oid='X-60', symbol='X', remote='X-r' if asset=='stock' else 17)
    ack = dict(identity, kind='accept', accepted_at=60)
    def send(attempt):
        original(attempt)
        order = {k:attempt[k] for k in ('symbol','qty','limit','tif','reduce_only')}
        order.update(remote=ack['remote'], filled=0)
        wire.account_snapshot = lambda token: dict(wire.opening_snapshot(token),
                                                   acceptances={attempt['oid']:dict(symbol=attempt['symbol'],remote=ack['remote'])},
                                                   open_orders={attempt['oid']:order})
        return ack
    original = wire.send
    wire.send = send
    wire.rows = []
    wire.reports = lambda after: wire.rows[after:]
    wire.ack = ack
    wire.fill = dict(identity, kind='fill', allocation_seq=1, fid='X-f1', qty=1, executed_at=61,
                     fee='0.05', price=str(ticks['X']['price']))
    wire.history = [dict(wire.fill), dict(wire.fill, allocation_seq=2, fid='X-f2', executed_at=62)]
    wire.query_fills = lambda req: [dict(req, page=1, pages=1, complete=True, authoritative=True,
                                         fills=[dict(x, settle_at=None) for x in wire.history])]
    wire.end = dict(identity, kind='terminal', authoritative=True, final_cumulative=True, reason='filled', cumulative=2, ended_at=63)
    def add(*rows):
        for row in rows:
            wire.rows.append(dict(row, delivery=len(wire.rows)+1))
    wire.add = add
    return Host(root, asset, strategies, adapter=adapter), ticks, wire


def interrupt(root, asset):
    h, ticks, w = session(root, asset)
    h.tick(60, ticks)
    w.add(w.end)
    h.portfolio.resume(64)
    h.portfolio.checkpoint()
    os._exit(73)


class Execution(TestCase):
    def test_foreign_ack(self):
        for asset in ('stock','perp'):
            with TemporaryDirectory() as tmp:
                h, ticks, w = session(Path(tmp),asset)
                with h:
                    w.ack['account']='foreign'
                    with self.assertRaises(ValueError):h.tick(60,ticks)
                    p=h.portfolio
                    self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
                    w.add(dict(w.ack,account='acct'))
                    p.resume(61)
                    self.assertEqual(p.account.pending['X-60']['status'],'LIVE')
                    w.history = []
                    w.cancel=lambda request:dict(w.end,remote='wrong',cumulative=0)
                    with self.assertRaises(ValueError):p.cancel('X-60',62)
                    self.assertGreater(p.account.reserved,0)
                    w.cancel=self.fail
                    p.cancel('X-60',63)
                    w.add(dict(w.end,reason='canceled',cumulative=0))
                    p.cancel('X-60',63)
                    self.assertEqual(p.account.reserved,0)

    def test_execution(self):
        for asset, reserve in [('stock', D('200.10')), ('perp', D('66.78'))]:
            for mode in ('full','cancel','late','foreign'):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as tmp:
                    if mode=='late':
                        rc = subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),tmp,asset]).returncode
                        self.assertEqual(rc,73)
                    h, ticks, w = session(Path(tmp), asset)
                    p = h.portfolio
                    oid = 'X-60'
                    with h, patch.multiple(p.venue, **{k: self.fail for k in ('trade','send','cancel','absent')}):
                        if mode=='late':
                            w.add(w.end)
                            self.assertEqual(p.account.pending[oid]['status'],'AWAITING_FILLS')
                        else:
                            h.tick(60,ticks)
                            self.assertEqual(p.account.pending[oid]['status'],'LIVE')
                        self.assertEqual(p.account.reserved,reserve)
                        if mode=='foreign':
                            for key in ('venue','environment','account','remote','symbol','oid'):
                                w.rows.clear()
                                w.add(w.fill,dict(w.end, **{key:'wrong'}))
                                with self.assertRaises(ValueError):p.resume(65)
                                self.assertEqual(p.account.position('X'),0)
                                self.assertEqual(p.account.reserved,reserve)
                            continue
                        if mode=='cancel':
                            w.history = w.history[:1]
                        w.add(w.ack,w.fill,w.fill)
                        p.resume(65)
                        self.assertEqual(p.account.reserved,reserve/2)
                        self.assertEqual(p.account.position('X'),1)
                        if mode=='cancel':
                            requests=[]
                            w.cancel=requests.append
                            p.cancel(oid,66)
                            self.assertEqual(requests,[dict(w.scope,oid=oid,symbol='X',remote=w.ack['remote'],cancel_id=p.account.pending[oid]['cancel_id'])])
                            self.assertEqual(p.account.reserved,reserve/2)
                            end=dict(w.end,reason='canceled',cumulative=1,ended_at=67)
                            w.add(end,end)
                            n=1
                        else:
                            w.add(dict(w.fill,allocation_seq=2, fid='X-f2',executed_at=62),w.end,w.end)
                            n=2
                        p.resume(68)
                        w.add(w.fill,w.ack)
                        p.resume(69)
                        self.assertEqual((p.account.position('X'),p.account.fees),(n,D('.05')*n))
                        self.assertEqual(p.account.reserved,0)
                        self.assertNotIn(oid,p.account.pending)
                        self.assertEqual(p.account.remote_cursor,p.venue.report_tail)
                    again, _, _ = session(Path(tmp),asset)
                    with again:
                        self.assertEqual(again.portfolio.account.position('X'),n)


if __name__=='__main__':interrupt(Path(sys.argv[1]),sys.argv[2])


class ExecutionEvidence(TestCase):
    def test_independent_history_before_posting(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                h, ticks, w = session(Path(tmp), asset)
                with h:
                    self.assertTrue(h.tick(60, ticks))
                    p = h.portfolio
                    w.send = w.cancel = self.fail
                    first, second = w.history
                    second.update(executed_at=61, fee='0.03', price='98' if asset=='stock' else '98000')
                    w.add(dict(second, allocation_seq=1), dict(first, allocation_seq=2))
                    original = p.dump(), p.venue.report_tail
                    self.assertFalse(p.reconcile(62))
                    self.assertEqual(p.venue.db.execute('SELECT count(*) FROM disputed').fetchone()[0], 2)
                    w.rows.clear()
                    self.assertFalse(p.reconcile(62))
                    w.add(first)
                    def query(req):
                        self.assertFalse(p.db.in_transaction or p.venue.db.in_transaction)
                        self.assertEqual(set(req), set(w.scope) | {'symbol','oid','remote','challenge'})
                        return [dict(req, page=1, pages=1, authoritative=True, complete=True,
                                     fills=[dict(first, settle_at=None, **change)])]
                    w.query_fills = query
                    for change in (dict(price='1'), dict(fee='0.03'), dict(qty=2), dict(executed_at=62),
                                   dict(remote='foreign'), dict(account='foreign'), dict(fid='other')):
                        self.assertFalse(p.reconcile(62))
                        self.assertEqual((p.dump(), p.venue.report_tail), original)
                    change = {}
                    w.add(second)
                    self.assertFalse(p.reconcile(62))
                    self.assertEqual((p.dump(), p.venue.report_tail), original)
                    w.query_fills = lambda req: [dict(req, page=1, pages=1, authoritative=True, complete=True,
                                                    fills=[dict(x, settle_at=None) for x in w.history])]
                    self.assertTrue(p.reconcile(63))
                    self.assertEqual(p.account.position('X'), 2)
                    self.assertFalse(p.account.reserved)
