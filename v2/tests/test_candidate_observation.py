import os
import sqlite3
from contextlib import closing
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_synthetic_orders import Host, setup


def seed(root, asset):
    strategies, ticks, w, adapter, _ = setup(root, asset, 'found')
    with Host(root, asset, {'A': strategies['A']}, adapter=adapter) as h:
        h.tick(60, ticks)
        assert not h.portfolio.resume(90)
        assert adapter.results['X-60']['status'] == 'candidate_only'
        os._exit(73)


class CandidateObservation(TestCase):
    def test_new_attempt_during_dispatch(self):
        for asset in ('stock', 'perp'):
            for case in ('single', 'double', 'multiple_unknown'):
                with self.subTest(asset=asset, case=case), TemporaryDirectory() as tmp:
                    self.dispatch(Path(tmp), asset, case)

    def dispatch(self, root, asset, case):
        strategies, ticks, w, adapter, calls = setup(root, asset, 'lost' if case == 'multiple_unknown' else 'found')
        if case == 'single':
            del strategies['B']
        else:
            strategies['B'] = (1, lambda m, t, *args: ({'B': dict(symbol='Y', quantity=2, expires_at=t+60)}, {}))
        rows = []
        send, query = w.send, w.query
        remote = 'X-remote' if asset == 'stock' else 1
        def submit(attempt):
            self.assertEqual(attempt['oid'], 'X-60')
            send(attempt)
            rows.append(dict(w.scope, kind='accept', symbol='X', remote=remote, oid='X-60', accepted_at=60, delivery=1))
        def reports(after):
            if rows:
                self.assertEqual(w.queries, ['X-60'])
            return rows[after:]
        w.send, w.reports = submit, reports
        with Host(root, asset, strategies, adapter=adapter) as h:
            p = h.portfolio
            if case == 'multiple_unknown':
                with self.assertRaises(TimeoutError):
                    h.tick(60, ticks)
                # A normal timeout leaves Y READY. Seed a second unresolved attempt for replay.
                attempt = adapter.attempt('Y-60', p.account.pending['Y-60'])
                p.append(dict(kind='sending', oid='Y-60', attempt=attempt))
                w.mode = 'found'
                send(attempt)
                def lookup(symbol, oid):
                    if symbol == 'X':
                        w.queries.append(oid)
                        raise ConnectionError
                    result = query(symbol, oid)
                    result['row']['symbol'] = symbol
                    return result
                w.query = lookup
                self.assertFalse(h.tick(120, ticks))
                self.assertEqual(w.queries, ['X-60', 'Y-60'])
                self.assertEqual(p.account.pending['Y-60']['observations'][0]['lots'], 1)
                return
            self.assertEqual(h.tick(60, ticks), case == 'single')
            self.assertEqual(p.account.pending['X-60']['observed_lots'], 1)
            if case == 'double':
                self.assertEqual(p.account.pending['Y-60']['status'], 'READY')
            live = dict(symbol='X', remote=remote, qty=2, filled=0, limit='100.00' if asset == 'stock' else '100000.0',
                        tif='GTC', reduce_only=False)
            w.account_snapshot = lambda ch: dict(w.opening_snapshot(ch), through=1,
                acceptances={'X-60': dict(symbol='X', remote=remote)}, open_orders={'X-60': live})
            calls.clear()
            self.assertFalse(h.tick(120, ticks))
            self.assertFalse(calls)
            self.assertEqual(p.account.cash, 10000)

    def test_first_receipt(self):
        for asset in ('stock', 'perp'):
            for case in ('partial', 'zero', 'failed', 'terminal', 'silent', 'reopen', 'direct'):
                with self.subTest(asset=asset, case=case), TemporaryDirectory() as tmp:
                    self.first_receipt(Path(tmp), asset, case)

    def first_receipt(self, root, asset, case):
        strategies, ticks, w, adapter, calls = setup(root, asset, 'lost')
        def host():
            return Host(root, asset, {'A': strategies['A']}, adapter=adapter)
        def start(h):
            with self.assertRaises(TimeoutError):
                h.tick(60, ticks)
            self.assertEqual(calls, [('A', 60)])
            self.assertFalse(w.queries)
            calls.clear()
        if case == 'reopen':
            with host() as h:
                start(h)
        stock = asset == 'stock'
        oid = 'X-60'
        identity = dict(symbol='X', remote='X-remote' if stock else 1)
        rows = [dict(w.scope, **identity, kind='accept', accepted_at=60, oid=oid, delivery=1)]
        if case == 'silent':
            rows.clear()
        if case == 'terminal':
            rows.append(dict(w.scope, **identity, kind='terminal', delivery=2, oid=oid, authoritative=True,
                             final_cumulative=True, cumulative=0, reason='canceled', ended_at=110))
        positive = case not in ('zero', 'failed')
        query = w.query
        def lookup(symbol, key):
            result = query(symbol, key)
            if case == 'zero':
                result['row'].update(dict(filled_qty='0') if stock else dict(executedQty='0', cumQuote='0', status='NEW'))
            return result
        def reports(after):
            self.assertEqual(w.queries, [oid])
            with closing(sqlite3.connect(root / f'{asset}-pool.sqlite')) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM events WHERE json_extract(body,'$.kind')='order_observation'").fetchone()[0], int(positive))
            return rows[after:]
        with host() as h:
            if case != 'reopen':
                start(h)
            w.mode = case
            w.query = lookup
            w.reports = reports
            w.send = lambda _: self.fail('resubmission')
            live = dict(identity, qty=2, filled=0, limit='100.00' if stock else '100000.0', tif='GTC', reduce_only=False)
            w.account_snapshot = lambda ch: dict(w.opening_snapshot(ch), through=len(rows), acceptances={oid: identity},
                                                open_orders={oid: live})
            p = h.portfolio
            if case == 'terminal':
                with self.assertRaisesRegex(ValueError, 'contradicts observed'):
                    h.tick(120, ticks)
                self.assertEqual(adapter.cut(p.venue)[1], 0)
            elif case == 'direct':
                p.receive(p.venue, 120)
            else:
                self.assertEqual(h.tick(120, ticks), not positive)
            self.assertEqual(w.queries, [oid])
            self.assertEqual(calls, [] if positive else [('A', 120)])
            self.assertEqual(p.account.cash, 10000)
            self.assertEqual(p.account.reserved, Decimal('200.10' if stock else '66.78'))
            order = p.account.pending[oid]
            if case in ('terminal', 'silent'):
                self.assertEqual(order['status'], 'UNKNOWN')
                self.assertEqual(order['observations'][0]['lots'], 1)
            else:
                self.assertEqual(order['status'], 'LIVE')
                self.assertEqual(order.get('observed_lots'), 1 if positive else None)

    def test_observation_is_not_acceptance(self):
        for asset in ('stock', 'perp'):
            for case in ('same', 'other', 'none', 'reuse', 'adjacent', 'ambiguous', 'wrong_oid', 'wrong_symbol', 'wrong_terms', 'foreign', 'crash', 'terminal'):
                with self.subTest(asset=asset, case=case), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp), asset, case)

    def exercise(self, root, asset, case):
        stock = asset == 'stock'
        oid = 'X-60'
        reserve = Decimal('200.10' if stock else '66.78')
        if case == 'crash':
            self.assertEqual(subprocess.run([sys.executable, '-B', __file__, str(root), asset]).returncode, 73)
        strategies, ticks, w, adapter, calls = setup(root, asset, 'lost')
        if case != 'crash':
            with Host(root, asset, {'A': strategies['A']}, adapter=adapter) as h:
                with self.assertRaises(TimeoutError):
                    h.tick(60, ticks)
                calls.clear()
                if case == 'none':
                    w.mode = 'failed'
                if case == 'foreign':
                    w.mode = 'foreign'
                if case.startswith('wrong_'):
                    query = w.query
                    def mismatch(symbol, key):
                        result = query(symbol, key)
                        if case == 'wrong_terms':
                            result['row']['qty' if stock else 'origQty'] = '3'
                        else:
                            result[case[6:]] = 'unrelated'
                        return result
                    w.query = mismatch
                if case in ('ambiguous', 'reuse'):
                    query = w.query
                    def later(symbol, key):
                        result = query(symbol, key)
                        ms = 60500 if case == 'ambiguous' else 61000
                        if stock:
                            result['row']['submitted_at'] = f'1970-01-01T00:01:{ms/1000-60:06.3f}Z'
                        else:
                            result['row']['time'] = ms
                        return result
                    w.query = later
                for now in (90, 91):
                    self.assertFalse(h.portfolio.resume(now))
                self.assertEqual(h.portfolio.account.pending[oid]['status'], 'UNKNOWN')
                self.assertEqual(h.portfolio.account.reserved, reserve)
                h.portfolio.checkpoint()
        remote = ('X-other' if stock else 2) if case == 'other' else ('X-remote' if stock else 1)
        identity = dict(symbol='X', remote=remote)
        rows = [dict(w.scope, **identity, kind='accept', accepted_at=61 if case in ('adjacent', 'terminal', 'crash') else 60, oid=oid, delivery=1)]
        live = dict(identity, qty=2, filled=0, limit='100.00' if stock else '100000.0', tif='GTC', reduce_only=False)
        executions = {}
        w.reports = lambda after: rows[after:]
        w.send = lambda _: self.fail('resubmission')
        w.query_fills = lambda req: [dict(req, page=1, pages=1, authoritative=True, complete=True,
            fills=[dict(w.scope, **fact, kind='fill', fid=fid) for fid, fact in executions.items()])]
        w.account_snapshot = lambda ch: dict(w.opening_snapshot(ch), through=len(rows), acceptances={oid: identity},
            open_orders={oid: live}, positions={'X': 1} if executions else {}, executions=executions,
            cash=('9899.95' if stock else '9999.95') if executions else '10000')
        ticks = {'X': ticks['X']}
        blocked = case in ('same', 'crash', 'terminal', 'ambiguous', 'reuse', 'adjacent')
        with Host(root, asset, {'A': strategies['A']}, adapter=adapter) as h:
            p = h.portfolio
            self.assertEqual(p.db.execute("SELECT count(*) FROM events WHERE json_extract(body,'$.kind')='order_observation'").fetchone()[0],
                             int(blocked or case == 'other'))
            self.assertEqual(h.tick(120, ticks), not blocked)
            self.assertEqual(bool(calls), not blocked)
            self.assertEqual(p.account.cash, 10000)
            self.assertEqual(p.account.reserved, reserve)
            if not blocked:
                return
            self.assertEqual(p.account.pending[oid]['status'], 'LIVE')
            if case == 'terminal':
                rows.append(dict(w.scope, **identity, kind='terminal', delivery=2, oid=oid, authoritative=True,
                                 final_cumulative=True, cumulative=0, reason='canceled', ended_at=121))
                with self.assertRaisesRegex(ValueError, 'contradicts observed'):
                    p.resume(122)
                self.assertEqual(adapter.cut(p.venue)[1], 1)
                self.assertEqual(p.account.reserved, reserve)
                rows.pop()
            p.checkpoint()
        with Host(root, asset, {'A': strategies['A']}, adapter=adapter) as h:
            self.assertFalse(h.tick(180, ticks))
            self.assertFalse(calls)
            fact = executions['one'] = dict(identity, oid=oid, qty=1, fee='.05', price='100' if stock else '100000',
                                             executed_at=80, settle_at=None, allocation_seq=1)
            rows.append(dict(w.scope, **fact, kind='fill', fid='one', delivery=2))
            live.update(qty=1, filled=1)
            self.assertTrue(h.tick(240, ticks))
            self.assertTrue(calls)
            self.assertEqual(h.portfolio.account.reserved, reserve / 2)
            self.assertEqual(h.portfolio.account.cash, Decimal('9899.95' if stock else '9999.95'))


if __name__ == '__main__':
    seed(Path(sys.argv[1]), sys.argv[2])
