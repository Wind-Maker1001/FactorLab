import sys, subprocess, json, os
from pathlib import Path
from unittest import TestCase
from tempfile import TemporaryDirectory
from test_synthetic_orders import Wire, SyntheticOrders
from fl2.portfolio import Portfolio
from fl2.execution import FillConflict
from decimal import Decimal as D


def run(root, asset, mode, phase):
    root = Path(root)
    w = Wire(root, asset, "ok")
    ad = SyntheticOrders(asset, w, lambda: 60 * 10**9, shared_utc=True)
    stock = asset == "stock"
    price = 100 if stock else 100000
    unit = D("100.05" if stock else "33.39")
    ids = {
        k: dict(w.scope, oid=k + "-60", symbol=k, remote="R" + k if stock else 17 + i)
        for i, k in enumerate("XY")
    }
    orders = {}
    accepted = {}
    queries = []
    cuts = []
    rows = []

    def end(k, q=0):
        return dict(
            ids[k],
            kind="terminal",
            cumulative=q,
            ended_at=62,
            reason="canceled",
            authoritative=True,
            final_cumulative=True,
        )

    def fill(k):
        return dict(
            ids[k],
            kind="fill",
            fid=k + "-f",
            qty=1,
            allocation_seq=1,
            executed_at=61,
            price=str(price),
            fee="0.05",
            settle_at=None,
        )

    def send(req):
        assert phase == "seed"
        k = req["symbol"]
        accepted[req["oid"]] = dict(symbol=k, remote=ids[k]["remote"])
        orders[req["oid"]] = dict(
            accepted[req["oid"]], filled=0, **{x: req[x] for x in ("qty", "limit", "tif", "reduce_only")}
        )
        return dict(ids[k], kind="accept", accepted_at=60)

    w.send = send
    w.cancel = lambda _: sys.exit(98)
    w.account_snapshot = lambda token: dict(
        w.opening_snapshot(token), through=len(rows), acceptances=accepted, open_orders=orders
    )

    interleaved = mode in ('fill', 'end', 'ack', 'swap', 'control', 'mixed', 'interrupt')
    first = fill('X')
    last = dict(first, fid='X-late', allocation_seq=2)
    ack = dict(ids['Y'], kind='accept', accepted_at=60)

    duplicate = mode in ('whole', 'paged', 'cross_order', 'changed_fee', 'prefix_exit')
    missing = False
    def query(req):
        k = req["symbol"]
        queries.append(k)
        if duplicate:
            if missing:
                return None
            if k == 'Y' and rows[0]['kind'] == 'accept':
                return [dict(req, page=1, pages=1, authoritative=True, complete=True, fills=[])]
            fact = dict(fill(k), fid=first['fid'])
            return [dict(req, page=1, pages=1, authoritative=True, complete=True, fills=[fact])]
        if (phase == "seed" and not mode.startswith("old")) or (mode == "missing" and k == "Y" and phase == "first"):
            return None
        facts = [fill(k)] if k == "Y" and mode in ("missing", "later", "firstfill", "crash") else []
        if mode in ('oldfill', 'oldend', 'oldrevision', 'overlap', 'conflicting', 'mixedfirst', 'mixedlast'):
            facts = [first] if k == 'X' and mode not in ('oldend','conflicting') else []
            if k == 'Y' and phase == 'seed':
                return None
            if k == 'Y':
                facts = [fill('Y')]
        if interleaved:
            facts = [first, last] if k == 'X' else [fill('Y')] if mode in ('fill', 'mixed', 'interrupt') else []
        return [dict(req, page=1, pages=1, authoritative=True, complete=True, fills=facts)]

    def reports(after):
        cuts.append(after)
        return [
            dict(row, delivery=i)
            for i, row in enumerate(
                rows[after : after + 1] if phase in ("first", "restart") else rows[after:], after + 1
            )
        ]

    w.query_fills = query
    w.reports = reports
    with Portfolio(root, asset, adapter=ad) as p:
        a = p.account
        db = p.venue.db
        cut = lambda: ad.cut(p.venue)[1]
        if mode.startswith('accept_'):
            variant = mode.removeprefix('accept_')
            shared = variant == 'shared'
            last.update(fid='7', fee='0.07')
            first['fid'] = '9001'
            accept = dict(ids['X'], kind='accept', accepted_at=60)
            history = {'X': [first, last], 'Y': []}
            def challenge(req):
                return [dict(req, page=1, pages=1, complete=True, authoritative=True,
                             fills=history[req['symbol']])]
            w.query_fills = challenge
            if phase == 'seed':
                if not shared:
                    def lost(req):
                        raise TimeoutError
                    w.send = lost
                targets = {'X': {'A': 2}}
                if shared:
                    targets['Y'] = {'B': 1}
                try:
                    assert p.minute(60, {k: dict(price=price, volume=4, tradable=True) for k in 'XY'}, targets)
                    assert shared
                except TimeoutError:
                    assert not shared and a.pending['X-60']['status'] == 'UNKNOWN'
                p.checkpoint()
                if variant in ('ack', 'partial'):
                    rows.append(accept)
                    if variant == 'partial':
                        rows.append(first)
                    p.append_many = lambda *_: os._exit(71)
                    p.reconcile(61)
                    raise AssertionError('expected interruption')
                return
            w.cancel = w.send = w.account_snapshot = lambda *_: sys.exit(98)
            if phase == 'reject':
                if not shared:
                    assert not a.pending['X-60'].get('remote')
                    for invalid in ([first, accept], [dict(accept, remote='foreign'), first],
                                    [dict(accept, symbol='Y'), first], [dict(accept, account='other'), first]):
                        rows[:] = [accept, first][:cut()] + invalid
                        if cut() and invalid[0]['kind'] == 'fill':
                            continue
                        try:
                            p.reconcile(62)
                        except ValueError:
                            pass
                        else:
                            raise AssertionError('invalid acceptance')
                    if variant == 'same':
                        assert not db.execute('SELECT 1 FROM outstanding_fills').fetchone()
                if shared:
                    history['Y'] = [dict(fill('Y'), fid=last['fid'])]
                    rows[:] = [first, last, history['Y'][0]]
                    try:
                        p.reconcile(63)
                    except FillConflict:
                        os._exit(72)
                    raise AssertionError('expected shared execution conflict')
                rows[:] = [accept, first, dict(last, fee='0.31')] if variant == 'partial' else [accept, dict(first, fee='0.31')]
                assert not p.reconcile(63)
                os._exit(72)
            if phase in ('fee', 'short'):
                pins = {fid: json.loads(body) for fid, body in db.execute('SELECT fid,body FROM outstanding_fills')}
                assert pins == ({'9001': first} if shared else {'9001': first, '7': last})
                if variant == 'same':
                    rows[:] = [dict(accept, remote='foreign')]
                    try:
                        p.reconcile(64)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('replacement acceptance changed remote')
                if phase == 'short':
                    history['X'] = [first]
                else:
                    index = int(variant == 'partial')
                    history['X'][index] = dict(history['X'][index], fee='0.23')
                rows[:] = (history['X'] + ([first] if phase == 'short' else []) + [ack]
                           if shared else [accept] + history['X'])
                assert not p.reconcile(64) and not a.position('X') and not a.fees
                return
            rows[:] = [first, last, ack] if shared else [accept, first, last]
            assert p.reconcile(65) and a.position('X') == 2 and a.fees == D('.12')
            assert not db.execute('SELECT 1 FROM outstanding_fills').fetchone()
            assert not db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
            return
        if mode.startswith('suffix_'):
            variant = mode.removeprefix('suffix_')
            owner = variant == 'owner'
            booked = owner or variant == 'only'
            last['fee'] = '0.07'
            changed = dict(last, fee='0.23')
            history = [first] if owner and phase == 'seed' else [first, last]
            def challenge(req):
                facts = history if req['symbol'] == 'X' else []
                return [dict(req, page=1, pages=1, complete=True, authoritative=True, fills=facts)]
            w.query_fills = challenge
            if phase == 'seed':
                assert p.minute(60, {k: dict(price=price, volume=4, tradable=True) for k in 'XY'},
                                {'X': {'A': 2}, 'Y': {'B': 1}})
                p.checkpoint()
                if booked:
                    rows.append(first)
                    assert p.reconcile(61)
                    if owner:
                        rows.append(dict(fill('Y'), fid=first['fid']))
                elif variant == 'reverse':
                    rows.extend([last, first])
                else:
                    rows.append(dict(first, fee='0.21'))
                if variant == 'unproven':
                    assert not p.reconcile(62)
                elif variant != 'only':
                    with_conflict = False
                    try:
                        p.reconcile(62)
                    except FillConflict:
                        with_conflict = True
                    assert with_conflict
                os._exit(71)
            w.send = w.cancel = w.account_snapshot = lambda *_: sys.exit(98)
            if booked:
                rows.append(first)
            if phase == 'witness':
                assert owner and not p.reconcile(63)
                os._exit(73)
            if phase in ('fee', 'short'):
                pinned = {fid: json.loads(body) for fid, body in db.execute('SELECT fid,body FROM outstanding_fills')}
                assert pinned[last['fid']] == last
                if variant == 'only':
                    assert not db.execute('SELECT 1 FROM disputed').fetchone()
                history = [first, changed] if phase == 'fee' else [first]
                if variant == 'unproven' and phase == 'fee':
                    rows.extend([first, dict(first, fee='0.22')])
                    try:
                        p.reconcile(64)
                    except FillConflict:
                        pass
                    else:
                        raise AssertionError('expected secondary collision')
                    rows.clear()
                assert not p.reconcile(65) and not p.resume(66)
                if phase == 'fee' and variant != 'only':
                    rows[:] = [first, changed]
                    assert not p.reconcile(67)
                assert cut() == int(booked) and a.fees == D('.05') * int(booked)
                return
            rows[:] = [first, last]
            if phase == 'commit':
                ad.resolve = lambda *_: os._exit(72)
            assert p.reconcile(68) and cut() == 2
            assert a.position('X') == 2 and a.fees == D('.12') and a.reserved == unit
            assert not db.execute('SELECT 1 FROM outstanding_fills').fetchone()
            assert not db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
            return
        if mode.startswith('pin_'):
            variant = mode.removeprefix('pin_')
            booked = variant.startswith('booked')
            dual = booked or variant.startswith('dual')
            second = fill('Y')
            moved = dict(second, fid=first['fid'])
            wrong = dict(first, fee='0.23')
            changed = dict(second, fee='0.23')
            history = {'X': [first] if dual else [first, last], 'Y': [second] if dual else []}
            def challenge(req):
                return [dict(req, page=1, pages=1, complete=True, authoritative=True,
                             fills=history[req['symbol']])]
            w.query_fills = challenge
            if phase == 'seed':
                assert p.minute(60, {k: dict(price=price, volume=4, tradable=True) for k in 'XY'},
                                {'X': {'A': 2}, 'Y': {'B': 1}})
                if booked:
                    rows.append(first)
                    assert p.reconcile(61)
                p.checkpoint()
                left = [wrong] if booked else [first, moved if variant == 'move' else wrong]
                right = [second, changed] if dual else []
                rows.extend(right + left if variant.endswith('reverse') else left + right)
                try:
                    p.reconcile(62)
                except FillConflict:
                    os._exit(71)
                raise AssertionError('expected collision')
            w.cancel = w.send = w.account_snapshot = lambda *_: sys.exit(98)
            if booked:
                rows.append(first)
            if phase == 'reject':
                pinned = {fid: json.loads(body) for fid, body in db.execute('SELECT fid,body FROM outstanding_fills')}
                expected = [second] if booked else [first, second if dual else last]
                assert pinned == {x['fid']: x for x in expected}
                assert db.execute('SELECT count(*) FROM collisions').fetchone()[0] == (4 if dual else 2) - int(booked)
                if dual:
                    history['Y'] = [changed]
                    replay = [first, first, changed, changed] if not booked else [first, changed, changed]
                elif variant == 'move':
                    history.update(X=[], Y=[moved])
                    replay = [moved, moved]
                else:
                    fact = first if variant == 'short' else wrong
                    history['X'] = [fact]
                    replay = [fact, fact]
                assert not p.reconcile(63)
                rows.extend(replay)
                assert not p.reconcile(64) and not p.resume(65)
                assert cut() == int(booked) and a.remote_cursor == p.venue.report_tail == 4 + int(booked)
                assert a.position('X') == int(booked) and not a.position('Y') and a.fees == D('.05') * int(booked)
                return
            rows.extend([first, second, second] if booked else [first, first, second, second] if dual else [first, last])
            if phase == 'commit':
                ad.resolve = lambda *_: os._exit(72)
            assert p.reconcile(66) and cut() == len(rows)
            assert a.position('X') == 2 - int(dual) and a.position('Y') == int(dual) and a.fees == D('.10')
            assert not db.execute('SELECT 1 FROM outstanding_fills').fetchone()
            assert not db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
            return
        if mode.startswith('collision_'):
            variant = mode.removeprefix('collision_')
            booked = variant not in ('page', 'empty', 'joint')
            other = dict(fill('Y'), fid=first['fid'])
            wrong = dict(first, fee='0.23')
            history = {'X': [first], 'Y': []}
            def challenge(req):
                k = req['symbol']
                queries.append(k)
                if history[k] is None:
                    return None
                return [dict(req, page=1, pages=1, complete=True, authoritative=True, fills=history[k])]
            w.query_fills = challenge
            if phase == 'seed':
                assert p.minute(60, {k: dict(price=price, volume=4, tradable=True) for k in 'XY'},
                                {'X': {'A': 2}, 'Y': {'B': 1}})
                if booked:
                    rows.append(first)
                    assert p.reconcile(61)
                p.checkpoint()
            elif booked:
                rows.append(first)
            w.send = w.cancel = lambda *_: sys.exit(98)
            if variant == 'unknown':
                history['X'] = None
            elif variant == 'changed':
                history['X'] = [wrong]
            elif variant in ('cross', 'joint'):
                history['Y'] = [other]
            elif variant == 'empty':
                history['X'] = []
            if phase == 'seed':
                if not booked:
                    rows.append(first)
                rows.append(other if variant in ('cross', 'joint', 'foreign') else wrong)
                try:
                    p.reconcile(62)
                except FillConflict:
                    os._exit(71)
                raise AssertionError('expected execution conflict')
            raw = db.execute('SELECT body FROM disputed ORDER BY delivery').fetchall()
            assert len(raw) == 2 - int(booked)
            if phase == 'withdraw':
                denied = variant in ('invalid', 'foreign', 'empty')
                assert p.reconcile(63) == denied
                assert cut() == int(booked) and a.position('X') == int(booked) and not a.position('Y')
                if variant in ('cross', 'joint', 'foreign'):
                    assert set(queries) == {'X', 'Y'}
                if not denied:
                    w.account_snapshot = w.send
                    assert not p.resume(64)
                assert db.execute('SELECT sum(done) FROM disputed').fetchone()[0] == len(raw) * denied
                return
            history.update(X=[first], Y=[])
            rows.extend([first] if booked else [first, first])
            if phase == 'commit':
                ad.resolve = lambda *_: os._exit(72)
            assert p.reconcile(65) and cut() == 2
            assert a.position('X') == 1 and not a.position('Y') and a.fees == D('.05')
            assert a.reserved == 2 * unit and not db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
            return
        if duplicate:
            if phase == 'seed':
                assert p.minute(60, {k: dict(price=price, volume=4, tradable=True) for k in 'XY'},
                                {'X': {'A': 2}, 'Y': {'B': 1}})
                assert a.remote_cursor == 4
                p.checkpoint()
                if mode == 'prefix_exit':
                    rows.append(first)
                    p.append_many = lambda *_: os._exit(73)
                    p.reconcile(61)
                    raise AssertionError('expected interruption')
            if phase in ('seed', 'retain'):
                missing = True
                rows.extend([first if phase == 'retain' else ack, first])
                assert not p.reconcile(62)
                assert (a.remote_cursor, p.venue.report_tail) == (4, 5 if phase == 'retain' else 4)
                return
            w.send = w.cancel = w.account_snapshot = lambda *_: sys.exit(97)
            rows.extend([first, first])
            if mode in ('cross_order', 'changed_fee'):
                if mode == 'cross_order':
                    rows[0] = dict(fill('Y'), fid=first['fid'])
                else:
                    rows[1] = dict(first, fee='0.03')
                try:
                    p.reconcile(63)
                except ValueError as exc:
                    assert 'conflicting fill' in str(exc)
                else:
                    raise AssertionError('accepted conflicting execution')
                assert cut() == 0 and not a.position('X') and not a.position('Y')
                rows[:] = [ack, first]
            if phase == 'first':
                assert not p.resume(64) and cut() == 1 and a.position('X') == 1
                return
            assert p.reconcile(65) and cut() == 2 and a.remote_cursor == p.venue.report_tail == 6
            assert a.position('X') == 1 and a.fees == D('0.05') and a.reserved == 2 * unit
            assert not db.execute('SELECT 1 FROM disputed WHERE done=0').fetchone()
            return
        counts = lambda: db.execute("SELECT count(*), coalesce(sum(done),0) FROM disputed").fetchone()
        if mode in ('oldfill', 'oldend', 'oldrevision', 'overlap', 'conflicting', 'mixedfirst', 'mixedlast'):
            old = end('X') if mode == 'oldend' else first
            if phase == 'seed':
                assert p.minute(60, {k: dict(price=price,volume=4,tradable=True) for k in 'XY'},
                                {'X':{'A':2},'Y':{'B':1}})
            if mode.startswith('old'):
                rows.append(old)
                if phase == 'seed':
                    assert p.reconcile(61)
            prefix = len(rows)
            if mode == 'conflicting':
                rows.extend([end('X'), end('X', int(phase=='seed'))])
            elif mode == 'overlap':
                rows.extend([first, first])
            elif mode.startswith('mixed'):
                rows.append(first if mode=='mixedfirst' else end('X',1))
            else:
                rows.append(old)
            rows.append(fill('Y'))
            if phase == 'seed':
                if mode == 'conflicting':
                    original = w.query_fills
                    def reconnect(req):
                        w.generation += 1
                        return original(req)
                    w.query_fills = reconnect
                assert not p.reconcile(62)
                if mode == 'oldrevision':
                    rows[1] = dict(first, revision=2)
                    assert not p.reconcile(63)
                elif mode.startswith('mixed'):
                    rows[0] = end('X',1) if mode=='mixedfirst' else first
                    assert not p.reconcile(63)
                p.checkpoint()
                return
            if mode.startswith('mixed'):
                rows[0] = end('X',1)
                assert not p.reconcile(64) and cut()==0
                rows[0] = first
                rows.insert(1, fill('Y'))
                rows[2] = dict(first, fid='second', allocation_seq=2)
                w.query_fills=lambda req:[dict(req, page=1, pages=1, complete=True, authoritative=True,
                    fills=[first,rows[2]] if req['symbol']=='X' else [fill('Y')])]
            if phase == 'first':
                assert not p.reconcile(64) and cut()==prefix+1
            else:
                assert p.reconcile(65) and cut()==len(rows) and a.position('Y')==1
                assert counts()[0]==counts()[1]
            return
        if interleaved:
            if phase == 'seed':
                assert p.minute(60, {k: dict(price=price, volume=4, tradable=True) for k in 'XY'},
                                {'X': {'A': 2}, 'Y': {'B': 1}})
                rows.append(first)
                if mode == 'mixed':
                    rows.append(fill('Y'))
                assert not p.reconcile(63) and cut() == 0
                p.checkpoint()
                return
            w.account_snapshot = lambda _: sys.exit(96)
            rows.append(first)
            if mode != 'control':
                rows.append({'end': end('Y'), 'ack': ack, 'swap': ack}.get(mode, fill('Y')))
            rows.append(last)
            if mode in ('mixed', 'swap'):
                rows[:] = [ack, fill('Y'), first, last] if mode == 'mixed' else [ack, first, last]
                assert not p.resume(64) and cut() == 0 and a.reserved == 3 * unit
                assert counts() == (2 if mode == 'mixed' else 1, 0)
                if phase != 'batch':
                    return
                rows[:] = [first, fill('Y'), last] if mode == 'mixed' else [first, ack, last]
            if phase == 'first':
                assert not p.resume(64) and cut() == 1 and counts() == (1, 0)
                if mode == 'interrupt':
                    p.append_many = lambda *_: os._exit(74)
                    p.reconcile(65)
                return
            if phase == 'restart' and mode != 'control':
                if mode == 'interrupt':
                    assert p.venue.report_tail == a.remote_cursor + 1
                    rows.pop()
                assert not p.resume(65) and cut() == 2 and counts() == (1, 0)
                assert a.position('X') == 1 and a.reserved == unit * (2 if mode == 'ack' else 1)
                return
            assert p.reconcile(66) and cut() == len(rows) and counts() == ((2, 2) if mode == 'mixed' else (1, 1))
            assert a.position('X') == 2 and a.position('Y') == int(mode in ('fill','mixed','interrupt'))
            assert a.reserved == (unit if mode in ('control','ack','swap') else 0)
            return
        if phase == "seed":
            assert p.minute(
                60,
                {k: dict(price=price, volume=4, tradable=True) for k in "XY"},
                {"X": {"A": 1}, "Y": {"B": 1}},
            )
            rows[:] = (
                [fill("X")] if mode == "phantom" else [end("X")] if mode == "single" else [end("X"), end("Y")]
            )
            if mode == "firstfill":
                rows.reverse()
            assert not p.reconcile(63) and cut() == 0 and counts() == (len(rows), 0)
            p.checkpoint()
            return
        rows[:] = [end("X")]
        if mode not in ("phantom", "single"):
            rows.append(end("Y") if mode == "empty" else fill("Y"))
        if mode == "firstfill":
            rows.reverse()
        if mode == "crash":
            rows[:] = [end("X")]
            if phase == "first":
                ad.resolve = lambda *_: os._exit(73)
            if phase == "restart":
                assert (
                    not p.reconcile(64) and counts() == (2, 1) and cut() == 1 and list(a.pending) == ["Y-60"]
                )
                for replacement in (end("X"), dict(ids["X"], kind="accept", accepted_at=60)):
                    rows[:] = [end("X"), replacement]
                    assert not p.resume(65) and cut() == 1 and counts() == (2, 1) and a.reserved == unit
                rows[:] = [end("X")]
            if phase == "batch":
                rows.append(fill("Y"))
        ok = p.reconcile(64)
        if mode == "crash" and phase == "restart":
            assert not ok and cut() == 1 and counts() == (2, 1)
        elif mode in ("single", "phantom"):
            assert ok and cut() == 1 and a.reserved == unit and counts() == (1, 1) and not a.position("X")
        elif phase == "first":
            assert not ok and cut() == 1 and a.reserved == unit and counts() == (2, 1)
            assert list(a.pending) == (["X-60"] if mode == "firstfill" else ["Y-60"])
        else:
            assert ok and cut() == 2 and not a.pending and not a.reserved and counts() == (2, 2)
        p.checkpoint()


class DisputeProgress(TestCase):
    def test_acceptance_prefix(self):
        for asset in ('stock', 'perp'):
            for variant in ('same', 'ack', 'partial', 'shared'):
                with self.subTest(asset=asset, variant=variant), TemporaryDirectory() as root:
                    mode = 'accept_' + variant
                    for phase, code in [('seed', 71 if variant in ('ack', 'partial') else 0), ('reject', 72)]:
                        result = subprocess.run([sys.executable, '-B', __file__, root, asset, mode, phase])
                        self.assertEqual(result.returncode, code)
                    for phase in ('fee', 'short', 'correct', 'audit'):
                        run(root, asset, mode, phase)

    def test_first_proven_suffix(self):
        for asset in ('stock', 'perp'):
            for variant in ('reverse', 'owner', 'unproven', 'only'):
                with self.subTest(asset=asset, variant=variant), TemporaryDirectory() as root:
                    mode = 'suffix_' + variant
                    def interrupt(phase, code):
                        result = subprocess.run([sys.executable, '-B', __file__, root, asset, mode, phase])
                        self.assertEqual(result.returncode, code)
                    interrupt('seed', 71)
                    if variant == 'owner':
                        interrupt('witness', 73)
                    for phase in ('fee', 'short'):
                        run(root, asset, mode, phase)
                    interrupt('commit', 72)
                    run(root, asset, mode, 'audit')

    def test_collision_withdrawal(self):
        for asset in ('stock', 'perp'):
            for variant in ('invalid', 'unknown', 'changed', 'page', 'empty', 'cross', 'foreign', 'joint',
                            'pin_move', 'pin_fee', 'pin_short', 'pin_dual', 'pin_dual_reverse',
                            'pin_booked', 'pin_booked_reverse'):
                with self.subTest(asset=asset, variant=variant), TemporaryDirectory() as root:
                    pin = variant.startswith('pin_')
                    mode = variant if pin else 'collision_' + variant
                    def interrupt(phase, code):
                        result = subprocess.run([sys.executable, '-B', __file__, root, asset, mode, phase])
                        self.assertEqual(result.returncode, code)
                    interrupt('seed', 71)
                    run(root, asset, mode, 'reject' if pin else 'withdraw')
                    if pin or variant in ('page', 'cross', 'joint'):
                        interrupt('commit', 72)
                    run(root, asset, mode, 'audit')

    def test_projected_duplicate(self):
        for asset in ('stock', 'perp'):
            for mode in ('whole', 'paged', 'cross_order', 'changed_fee', 'prefix_exit'):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as root:
                    if mode == 'prefix_exit':
                        result = subprocess.run([sys.executable, '-B', __file__, root, asset, mode, 'seed'])
                        self.assertEqual(result.returncode, 73)
                        run(root, asset, mode, 'retain')
                    else:
                        run(root, asset, mode, 'seed')
                    if mode == 'paged':
                        run(root, asset, mode, 'first')
                    run(root, asset, mode, 'batch')

    def test_original_overlap(self):
        for asset in ('stock','perp'):
            for mode in ('oldfill','oldend','oldrevision','overlap','conflicting','mixedfirst','mixedlast'):
                with self.subTest(asset=asset,mode=mode),TemporaryDirectory() as root:
                    for phase in (('seed','batch') if mode.startswith('mixed') else ('seed','first','batch')):
                        run(root,asset,mode,phase)

    def test_interleaved_pages(self):
        for asset in ('stock', 'perp'):
            for mode in ('fill', 'end', 'ack', 'swap', 'control', 'mixed', 'interrupt'):
                for wide in (False, True):
                    with self.subTest(asset=asset, mode=mode, wide=wide), TemporaryDirectory() as root:
                        for phase in (('seed', 'batch') if wide else ('seed', 'first', 'restart', 'batch')):
                            if mode == 'interrupt' and phase == 'first':
                                result = subprocess.run([sys.executable, '-B', __file__, root, asset, mode, phase])
                                self.assertEqual(result.returncode, 74)
                            else:
                                run(root, asset, mode, phase)

    def test_fixed_pages(self):
        for asset in ("stock", "perp"):
            for mode in ("missing", "later", "empty", "firstfill", "single", "phantom", "crash"):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as root:
                    for phase in ("seed", "first", "restart", "batch"):
                        if mode == "crash" and phase == "first":
                            self.assertEqual(
                                subprocess.run(
                                    [sys.executable, "-B", __file__, root, asset, mode, phase]
                                ).returncode,
                                73,
                            )
                        else:
                            run(root, asset, mode, phase)


if __name__ == "__main__":
    run(*sys.argv[1:])
