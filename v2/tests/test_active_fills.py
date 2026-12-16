import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_external_execution import session
from test_synthetic_orders import Host, setup


class ActiveFills(TestCase):
    def test_order_completion(self):
        for asset in ('stock','perp'):
            for mode in ('dispute','interleave','switch','offline','lost','stop','halt','pause'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as root:
                    completion(Path(root),asset,mode)

    def test_recovery(self):
        for asset in ('stock', 'perp'):
            for mode in ('empty', 'partial', 'overlap', 'conflict', 'missing', 'generation', 'disputed'):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp), asset, mode)

    def exercise(self, root, asset, mode):
        oid = 'X-60'
        attempts = []
        unit = Decimal('100.05' if asset == 'stock' else '33.39')
        h, ticks, w = session(root, asset)
        with h:
            p = h.portfolio
            assert h.tick(60, ticks)
            w.cancel = attempts.append
            p.cancel(oid, 61)
            query = w.query_fills
            w.query_fills = self.fail
            assert p.recover_fills(oid, 62) == 'inactive'
            assert len(attempts) == 1 and p.account.reserved == 2 * unit
            w.query_fills = query
            w.add(w.end)
            if mode == 'partial':
                w.add(w.fill)
            assert p.reconcile(64)
            assert p.account.pending[oid]['status'] == 'AWAITING_FILLS'
            p.checkpoint()
        rows = w.rows
        h, _, w = session(root, asset)
        with h:
            p = h.portfolio
            a = p.account
            w.rows = rows
            w.send = w.cancel = self.fail
            query = w.query_fills
            before = a.remote_cursor
            cut = lambda: p._adapter.cut(p.venue)[1]
            initial = cut()
            if mode == 'disputed':
                w.add(w.fill)
                w.query_fills = lambda req: None
                assert not p.reconcile(65)
                w.rows.pop()
                w.query_fills = query
                assert p.recover_fills(oid, 66) == 'unavailable'
                assert a.remote_cursor == before and not a.position('X')
                w.add(w.fill)
                assert p.recover_fills(oid, 67) == 'unavailable'
                assert a.position('X') == 1 and a.reserved == unit
                w.add(w.history[1])
                assert p.recover_fills(oid, 68) == 'recovered'
            else:
                def race(req):
                    assert not p.db.in_transaction and not p.venue.db.in_transaction
                    if mode == 'overlap':
                        w.add(w.fill, w.fill)
                    if mode == 'conflict':
                        w.add(dict(w.fill, fee='0.23'))
                    if mode == 'missing':
                        return [dict(query(req)[0], pages=2)]
                    if mode == 'generation':
                        w.generation += 1
                    return query(req)
                w.query_fills = race
                status = p.recover_fills(oid, 66)
                w.query_fills = query
                if mode in ('missing', 'generation', 'conflict'):
                    assert status == 'unavailable' and cut() == initial
                    assert a.remote_cursor == p.venue.report_tail == before
                    assert not a.position('X') and not a.fees and a.reserved == 2 * unit
                    if mode == 'conflict':
                        assert p.venue.db.execute('SELECT count(*) FROM disputed WHERE done=0').fetchone()[0] == 1
                        w.rows[-1] = dict(w.fill, delivery=initial + 1)
                        w.add(w.history[1])
                        assert p.recover_fills(oid, 67) == 'recovered'
                    else:
                        assert p.recover_fills(oid, 67) == 'recovered'
                else:
                    assert status == 'recovered'
                assert cut() == len(rows) == initial + (2 if mode in ('overlap', 'conflict') else 0)
            assert a.position('X') == 2 and a.fees == Decimal('.10') and not a.reserved
            assert not a.pending and a.remote_cursor == p.venue.report_tail
            p.checkpoint()
        h, _, w = session(root, asset)
        with h:
            w.rows = rows
            w.send = w.cancel = self.fail
            w.add(*w.history, w.end)
            p = h.portfolio
            assert p.recover_fills(oid, 70) == 'inactive'
            assert p.account.position('X') == 2 and p.account.fees == Decimal('.10')
            assert not p.venue.db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()

    def test_interleaved_ranks(self):
        for asset in ('stock', 'perp'):
            for timing in ('before', 'during'):
                for mode in ('second', 'hole', 'reverse', 'repeat', 'fee', 'collision', 'page'):
                    with self.subTest(asset=asset, timing=timing, mode=mode), TemporaryDirectory() as tmp:
                        self.ranks(Path(tmp), asset, timing, mode)

    def ranks(self, root, asset, timing, mode):
        oid = 'X-60'
        stock = asset == 'stock'
        identity = dict(oid=oid, symbol='X', remote='RX' if stock else 17)
        rows = []
        def strategy(k):
            def decide(m, t, *args):
                return {k: dict(symbol='X', quantity=2 if k == 'A' else 1, expires_at=t+60)}, {}
            return decide
        strategies = {k: (1, strategy(k)) for k in 'AB'}
        for phase in ('seed', 'recover', 'reopen', 'audit'):
            _, ticks, w, adapter, _ = setup(root, asset, 'ok')
            facts = [dict(w.scope, **identity, kind='fill', qty=1, allocation_seq=i, fid=fid,
                          price=str((100-i)*(1 if stock else 1000)), fee=fee, executed_at=61, settle_at=None)
                     for i, (fid, fee) in enumerate([('9001', '0.01'), ('7', '0.03'), ('512', '0.05')], 1)]
            stream = {'second': [2], 'hole': [1, 3], 'reverse': [2, 1, 3],
                      'repeat': [1, 3, 1], 'fee': [2], 'collision': [2, 2], 'page': [2, 1, 3]}[mode]
            def push():
                rows.extend(facts[i-1] for i in stream)
                if mode in ('fee', 'collision'):
                    rows[-1] = dict(rows[-1], fee='0.23')
            def query(req):
                if phase == 'recover' and timing == 'during' and len(rows) == 1:
                    push()
                return [dict(req, page=i, pages=3, complete=True, authoritative=True, fills=[fact])
                        for i, fact in enumerate(facts, 1)]
            w.query_fills = query
            w.reports = lambda after: [dict(row, delivery=i) for i, row in enumerate(
                rows[after:after+1] if mode == 'page' else rows[after:], after+1)]
            w.cancel = w.send = self.fail
            if phase == 'seed':
                w.send = lambda req: dict(w.scope, **identity, kind='accept', accepted_at=60)
            with Host(root, asset, strategies, adapter=adapter) as h:
                p = h.portfolio
                a = p.account
                db = p.venue.db
                if phase == 'seed':
                    assert h.tick(60, ticks)
                    rows.append(dict(w.scope, **identity, kind='terminal', authoritative=True,
                                     final_cumulative=True, cumulative=3, reason='filled', ended_at=62))
                    assert p.reconcile(63)
                    p.checkpoint()
                    continue
                if phase == 'recover' and timing == 'before':
                    push()
                if mode in ('reverse', 'fee', 'collision') and phase != 'audit':
                    if phase == 'reopen':
                        del rows[1:]
                    assert p.recover_fills(oid, 64) == 'unavailable'
                    assert a.remote_cursor == p.venue.report_tail == 4 and adapter.cut(p.venue)[1] == 1
                    assert not a.position('X') and not a.fees and a.reserved == Decimal('300.15' if stock else '100.17')
                    disputed = [json.loads(x) for x, in db.execute('SELECT body FROM disputed WHERE done=0 ORDER BY delivery')]
                    assert [x['allocation_seq'] for x in disputed] == stream
                    if mode == 'collision':
                        assert db.execute('SELECT count(*) FROM collisions').fetchone()[0] == 2
                    if phase == 'recover':
                        assert disputed == [dict(x, delivery=i) for i,x in enumerate(rows[1:], 2)]
                        p.checkpoint()
                        continue
                    rows.extend(facts)
                    assert p.recover_fills(oid, 65) == 'recovered'
                elif phase == 'recover':
                    assert p.recover_fills(oid, 64) == 'recovered'
                    assert adapter.cut(p.venue)[1] == (2 if mode == 'page' else len(rows))
                else:
                    assert p.recover_fills(oid, 66) == 'inactive'
                assert not a.pending and not a.reserved and a.position('X') == 3 and a.fees == Decimal('.09')
                assert a.flows == {'A': Decimal('-197.04'), 'B': Decimal('-97.05')}
                assert not db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
                events = [json.loads(x) for x, in db.execute('SELECT body FROM reports ORDER BY seq')]
                delivered = [(x['delivery'], x.get('fid')) for x in events if 'delivery' in x]
                assert delivered == [(i, row.get('fid')) for i, row in enumerate(rows[:len(delivered)], 1)]
                if phase == 'audit':
                    assert len(delivered) == len(rows)
                p.checkpoint()

    def test_interrupted_supplement(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as root:
                for phase, code in [('exchange', 71), ('missing', 0), ('page', 72), ('pool', 73), ('audit', 0)]:
                    result = subprocess.run([sys.executable, '-B', __file__, root, asset, phase])
                    self.assertEqual(result.returncode, code)


def interrupt(root, asset, phase):
    h, ticks, w = session(Path(root), asset)
    with h:
        p = h.portfolio
        a = p.account
        oid = 'X-60'
        if phase == 'exchange':
            assert h.tick(60, ticks)
        w.send = w.cancel = w.account_snapshot = lambda *_: sys.exit(98)
        w.add(w.end)
        if phase == 'exchange':
            assert p.reconcile(63)
            assert not p.resume(64)
            p.checkpoint()
        w.add(*([w.history[1]] * 257))
        db = p.venue.db
        assert db.execute('SELECT count(*) FROM outstanding_fills').fetchone()[0] == 2
        if phase == 'missing':
            w.query_fills = lambda req: None
            assert p.recover_fills(oid, 65) == 'unavailable'
            assert not a.fees and a.remote_cursor == 4 and p.venue.report_tail == 262
            return
        append = p.append_many
        def commit(page):
            if phase == 'exchange':
                os._exit(71)
            append(page)
            if phase == 'page':
                os._exit(72)
        p.append_many = commit
        if phase == 'pool':
            assert a.remote_cursor == 260 and a.fees == Decimal('.10')
            p._adapter.resolve = lambda *_: os._exit(73)
        if phase == 'audit':
            w.add(*w.history)
        assert p.recover_fills(oid, 66) == 'inactive'
        assert a.position('X') == 2 and a.fees == Decimal('.10') and not a.reserved
        assert a.remote_cursor == p.venue.report_tail == 264
        assert not db.execute('SELECT 1 FROM outstanding_fills').fetchone()
        reports = [json.loads(raw) for raw, in db.execute('SELECT body FROM reports ORDER BY seq')]
        assert [x['delivery'] for x in reports if 'delivery' in x] == list(range(1, 261))
        assert [x['fid'] for x in reports if x['kind'] == 'fill' and 'delivery' not in x] == [w.fill['fid']]


def completion(root, asset, mode):
    stock = asset == 'stock'
    rows = []
    opens = {}
    accepted = {}
    calls = []
    callbacks = []
    fault = None

    def strategy(k):
        def decide(m, t, *args):
            callbacks.append((k, t))
            return {k: dict(symbol='X' if k == 'A' else 'Y', quantity=2, expires_at=t + 60)}, {}

        return decide

    strategies = {k: (1, strategy(k)) for k in 'AB'}

    def send(req):
        assert phase == 'seed'
        k = req['symbol']
        calls.append(k)
        w.accepted.add(req['oid'])
        accepted[req['oid']] = dict(symbol=k, remote=ids[k]['remote'])
        opens[req['oid']] = dict(
            accepted[req['oid']], filled=0, **{z: req[z] for z in ('qty', 'limit', 'tif', 'reduce_only')}
        )
        return dict(ids[k], kind='accept', accepted_at=60)

    def snapshot(c):
        image = dict(w.opening_snapshot(c), through=len(rows), open_orders=opens, acceptances=accepted)
        if phase != 'seed':
            image.update(
                open_orders={},
                positions={'X': 2, 'Y': 2},
                cash='9599.80' if stock else '9999.80',
                executions={
                    f['fid']: {
                        k: f[k]
                        for k in (
                            'oid',
                            'symbol',
                            'remote',
                            'qty',
                            'price',
                            'fee',
                            'executed_at',
                            'settle_at',
                            'allocation_seq',
                        )
                    }
                    for facts in history.values()
                    for f in facts
                },
            )
        return image

    def query(req):
        k = req['symbol']
        for i, f in enumerate(history[k], 1):
            if i == 2 and k == 'X':
                if fault == 'switch':
                    w.generation += 1
                if fault == 'offline':
                    p.venue.online = False
                if fault == 'lost':
                    raise ConnectionError
            if k == 'Y' and fault == 'missing':
                raise TimeoutError
            yield dict(req, page=i, pages=2, authoritative=True, complete=True, fills=[f])

    def stop(*a):
        raise AssertionError('unexpected cancellation')

    for phase in ('seed', 'recover', 'retry', 'finish', 'audit'):
        _, ticks, w, ad, _ = setup(root, asset, 'ok')
        ids = {
            k: dict(w.scope, symbol=k, oid=k + '-60', remote='R' + k if stock else 17 + i)
            for i, k in enumerate('XY')
        }
        w.account_snapshot = snapshot
        w.send = send
        w.cancel = stop
        w.query_fills = query
        w.reports = lambda after: [
            dict(row, delivery=i) for i, row in enumerate(rows[after:], after + 1)
        ]
        history = {
            k: [
                dict(
                    ids[k],
                    kind='fill',
                    fid=k + str(i),
                    qty=1,
                    allocation_seq=i,
                    executed_at=61,
                    settle_at=None,
                    price=str(ticks[k]['price']),
                    fee='0.05',
                )
                for i in (1, 2)
            ]
            for k in 'XY'
        }
        x, y = history.values()
        with Host(root, asset, strategies, adapter=ad) as h:
            p = h.portfolio
            a = p.account
            db = p.venue.db

            def snap(label, result):
                fills = [
                    json.loads(raw)['fid']
                    for raw, in p.db.execute(
                        "select body from events where json_extract(body,'$.kind')='fill' order by seq"
                    )
                ]
                assert (
                    len(fills) == len(set(fills))
                    and a.fees == Decimal('.05') * len(fills)
                    and a.reserved == Decimal('100.05' if stock else '33.39') * (4 - len(fills))
                )
                assert len(calls) == 2 and len(callbacks) == 2
                assert a.remote_cursor == p.venue.report_tail
                assert a.control == {'stop': 'STOPPED', 'halt': 'HALTED'}.get(mode, 'RUNNING')
                assert bool(a.state['A'].get('paused')) == (mode == 'pause')
                disputed = mode == 'dispute' and phase in ('seed', 'recover', 'retry')
                assert db.execute('select count(*) from disputed where done=0').fetchone()[0] == int(
                    disputed
                )
                if label == 'X':
                    interrupted = mode in ('lost', 'switch')
                    if phase == 'recover':
                        assert result == ('unavailable' if interrupted else 'recovered')
                        assert len(fills) == (
                            0 if interrupted else 3 if mode in ('dispute', 'interleave') else 2
                        )
                        assert ad.cut(p.venue)[1] == {'dispute': 5, 'interleave': 4}.get(mode, 2)
                        assert p.venue.online == (mode != 'offline')
                    else:
                        assert result == ('recovered' if interrupted else 'inactive')
                    assert ('X-60' in a.pending) == (interrupted and phase == 'recover')
                elif label == 'Y':
                    assert result == (
                        'unavailable'
                        if disputed
                        else 'recovered' if phase == 'retry' or mode == 'dispute' else 'inactive'
                    )
                elif label == 'admit':
                    assert result == (
                        phase != 'recover' and not disputed and mode not in ('stop', 'halt')
                    )
                else:
                    assert result
                if phase == 'audit':
                    assert (
                        a.remote_cursor == 14
                        and not db.execute('select 1 from outstanding_fills').fetchone()
                    )

            if phase == 'seed':
                assert h.tick(60, ticks)
                rows.extend(
                    dict(
                        ids[k],
                        kind='terminal',
                        authoritative=True,
                        final_cumulative=True,
                        cumulative=2,
                        reason='filled',
                        ended_at=62,
                    )
                    for k in 'XY'
                )
                assert p.recover_fills('X-60', 63) == 'inactive'
                assert a.pending['X-60']['status'] == 'AWAITING_FILLS' and not a.fees
                if mode == 'stop':
                    p.stop(64)
                if mode == 'halt':
                    p.halt(64)
                if mode == 'pause':
                    h.pause('A', 64)
                if mode == 'dispute':
                    fault = 'missing'
                    rows.append(y[0])
                    assert not p.reconcile(65)
                    fault = None
                snap('seed', True)
            elif phase == 'recover':
                if mode == 'dispute':
                    rows.extend(x)
                if mode == 'interleave':
                    rows.extend([y[0], x[1]])
                fault = mode
                snap('X', p.recover_fills('X-60', 66))
                fault = None
                snap('admit', p.resume(67))
            elif phase == 'retry':
                snap('X', p.recover_fills('X-60', 68))
                snap('Y', p.recover_fills('Y-60', 69))
                snap('admit', p.resume(70))
            elif phase == 'finish':
                if mode == 'dispute':
                    rows.append(y[1])
                snap('Y', p.recover_fills('Y-60', 71))
                snap('admit', p.resume(72))
            else:
                rows.extend([*x, *y])
                snap('sync', p.reconcile(73))
                snap('admit', p.resume(74))
                assert a.position('X') == a.position('Y') == 2 and not a.pending
            p.checkpoint()


if __name__ == '__main__':
    interrupt(*sys.argv[1:])
