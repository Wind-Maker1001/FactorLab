import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_external_execution import session, D


DEADLINE = 130_000_000_000


def child(root, asset, bound, mode):
    h, ticks, wire = session(root, asset, shared_utc=mode != 'independent')
    p = h.portfolio
    now = [DEADLINE - 1]
    p._adapter._clock = lambda: now[0]
    target = 'Y-120' if mode == 'batch' else 'X-120'
    orders = {}
    wire.account_snapshot = lambda token: dict(wire.opening_snapshot(token), open_orders=orders.copy(), acceptances={i:dict(symbol=o['symbol'],remote=o['remote']) for i,o in orders.items()})

    def send(request):
        oid = request['oid']
        remote = oid + '-r' if asset == 'stock' else 17
        with (root / oid).open('x') as stream:
            json.dump([request['attempt_ns'], now[0]], stream)
        if mode == 'lost':
            os._exit(73)
        orders[oid] = dict({k:request[k] for k in ('symbol','qty','limit','tif','reduce_only')},
                           remote=remote, filled=0)
        return dict(wire.ack, oid=oid, remote=remote, accepted_at=130 if mode=='late_accept' else 129)

    wire.send = send
    append = p.append
    def commit(event):
        if event.get('oid') != target:
            return append(event)
        if event['kind'] == 'sending':
            def advance(sql):
                if sql == 'COMMIT' and mode not in ('before','late_accept','lost','logical'):
                    now[0] = DEADLINE + int(mode in ('past','independent'))
            p.db.set_trace_callback(advance)
            append(event)
            p.db.set_trace_callback(None)
            if mode == 'logical':
                p.venue.quotes(130, ticks)
        elif event.get('reason') == 'unsent':
            if mode == 'precommit':
                def interrupt(sql):
                    if sql == 'COMMIT':
                        os._exit(71)
                p.db.set_trace_callback(interrupt)
            append(event)
            if mode == 'postcommit':
                os._exit(72)
        else:
            append(event)
    p.append = commit
    targets = {'X':{'A':2}}
    if mode == 'batch':
        targets['Y'] = {'B':2}
    p.minute(120, ticks, targets, **{'send_before':140, bound:130})
    h.close()


class CommitDeadline(TestCase):
    def test_commit_window(self):
        for asset in ('stock','perp'):
            for bound in ('send_before','end'):
                for mode in ('before','equal','past','logical','independent','batch','late_accept',
                             'precommit','postcommit','lost'):
                    with self.subTest(asset=asset,bound=bound,mode=mode), TemporaryDirectory() as tmp:
                        self.exercise(Path(tmp), asset, bound, mode)

    def exercise(self, root, asset, bound, mode):
        rc = subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),str(root),asset,bound,mode]).returncode
        self.assertEqual(rc, {'precommit':71,'postcommit':72,'lost':73}.get(mode,0))
        unknown = mode in ('precommit','lost')
        sent = mode in ('before','late_accept','independent','lost','batch')
        self.assertEqual((root/'X-120').exists(), sent)
        self.assertFalse((root/'Y-120').exists())
        if sent:
            self.assertEqual(json.loads((root/'X-120').read_text()),
                             [DEADLINE-1, DEADLINE+1 if mode=='independent' else DEADLINE-1])
        target = 'Y-120' if mode=='batch' else 'X-120'
        expired = not unknown and (not sent or mode=='batch')
        for recovery in (141,180):
            h, _, wire = session(root, asset, shared_utc=mode!='independent')
            with h:
                p = h.portfolio
                wire.send = self.fail
                wire.query = lambda symbol,oid: dict(wire.scope, symbol=symbol, oid=oid, outcome='not_found')
                p.resume(recovery)
                events = [json.loads(raw) for raw, in p.db.execute(
                    "SELECT body FROM events WHERE json_extract(body,'$.oid')=? ORDER BY seq",(target,))]
                self.assertEqual(events[0]['kind'],'sending')
                self.assertEqual(events[0]['attempt']['attempt_ns'], DEADLINE-1)
                if expired:
                    self.assertEqual(events[1:], [dict(kind='terminal', oid=target, reason='unsent',
                                                       cumulative=0, ended_at=130)])
                if unknown:
                    self.assertEqual(len(events),1)
                if sent or unknown:
                    self.assertEqual(set(p.account.pending), {'X-120'})
                    self.assertEqual(p.account.pending['X-120']['status'], 'UNKNOWN' if unknown else 'LIVE')
                    self.assertEqual(p.account.reserved, D('200.10' if asset=='stock' else '66.78'))
                    if mode=='late_accept':
                        self.assertEqual(p.account.pending['X-120']['accepted_at'],130)
                else:
                    self.assertFalse(p.account.pending)
                    self.assertEqual(p.account.reserved,0)
                if recovery==141:
                    p.checkpoint()


if __name__=='__main__':
    child(Path(sys.argv[1]), *sys.argv[2:])
