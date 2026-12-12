"""Stop a child in a SQLite statement or immediately across a send boundary."""
import json
import multiprocessing as mp
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fl2.portfolio import Portfolio


def ticks(asset, funding='0'):
    return {s: dict(price=100 if asset == 'stock' else 10000, volume=2, tradable=True, funding=funding)
            for s in 'ABC'}


def child(root, asset, point, pipe):
    def paused(*args):
        pipe.send(point)
        pipe.recv()

    with Portfolio(root, asset) as p:
        targets = {s: {'fixed': 5, 'risk': 2} for s in 'ABC'}
        if point == 'intent':
            apply = p.apply
            def after(e):
                apply(e)
                if e['kind'] == 'decision':
                    paused()
            p.apply = after
        if point in ('unknown', 'accepted'):
            send = p.venue.send
            def interrupt(oid, order, now):
                if point == 'accepted':
                    send(oid, order, now)
                paused()
            p.venue.send = interrupt
        p.minute(60, ticks(asset), targets)
        p.db.create_function('pause', 0, paused)
        if point == 'partial':
            p.venue.trade(120, ticks(asset))
            paused()
        if point in ('ledger', 'funding'):
            kind = 'fill' if point == 'ledger' else 'funding'
            p.db.execute(f"""CREATE TEMP TRIGGER stop AFTER INSERT ON events
                WHEN json_extract(new.body,'$.kind')='{kind}' BEGIN SELECT pause(); END""")
        p.minute(120, ticks(asset), {})
        if point == 'checkpoint':
            p.db.execute('CREATE TEMP TRIGGER stop AFTER INSERT ON checkpoint BEGIN SELECT pause(); END')
            p.checkpoint()
        p.minute(180, ticks(asset, '.01'), {})


def terminate(root, asset, point):
    parent, remote = mp.Pipe()
    proc = mp.Process(target=child, args=(root, asset, point, remote))
    proc.start()
    remote.close()
    with parent:
        assert parent.recv() == point
        proc.kill()
        proc.join()
        assert proc.exitcode != 0
        return proc.exitcode


def restore(root, asset, point):
    with Portfolio(root, asset) as p:
        now = 180 if point == 'funding' else 120
        if point == 'unknown':
            p.venue.online = False
            assert not p.resume(now)
            oid, o = next(iter(p.account.pending.items()))
            assert o['status'] == 'UNKNOWN' and p.account.reserved > 0
            p.venue.online = True
        p.resume(now)
        expected = {'intent': 0, 'unknown': 0, 'accepted': 1}.get(point, 3)
        assert p.account.count == expected
        for s in 'ABC':
            assert p.account.position(s) == p.venue.position(s) == (4 if point == 'funding' else 2 if expected == 3 else 0)
        if point == 'funding':
            assert str(p.account.funding) == '0.60'
        assert p.db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        return p.account.snapshot()


if __name__ == '__main__':
    results = {}
    for point in ('intent', 'unknown', 'accepted', 'partial', 'ledger', 'checkpoint', 'funding'):
        assets = ('perp',) if point == 'funding' else ('stock', 'perp')
        with tempfile.TemporaryDirectory() as root, ThreadPoolExecutor(2) as pool:
            codes = {a: terminate(root, a, point) for a in assets}
            jobs = {a: pool.submit(restore, root, a, point) for a in assets}
            results[point] = {a: dict(exit=codes[a], restored=j.result()) for a, j in jobs.items()}
    Path(sys.argv[1]).write_text(json.dumps(results, indent=2))
    print('Recovered', sum(map(len, results.values())), 'killed processes')
