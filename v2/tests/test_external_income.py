from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import os, subprocess, sys

if __name__ == '__main__':
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent / 'tools')]

from test_external_execution import session


def exercise(root, active, phase):
    h, ticks, w = session(root, 'perp')
    with h:
        p = h.portfolio
        a = p.account
        f = dict(w.fill, qty=2, fee='0.10', settle_at=None)
        w.history = [f]
        if phase != 'restart':
            assert h.tick(60, ticks)
        w.add(w.end)
        if not active:
            w.add(f)
        if phase != 'restart':
            assert p.reconcile(64)
            if active:
                assert p.recover_fills('X-60', 65) == 'recovered'
        assert a.position('X') == 2 and a.remote_cursor == p.venue.report_tail == 5 and not a.reserved
        assert p._adapter.cut(p.venue)[1] == (1 if active else 2)
        debit = dict(
            w.scope,
            symbol='X',
            asset='USDT',
            id='debit',
            time=120000,
            amount='-0.20',
            position=2,
            mark='100000',
            rate='.001',
        )
        credit = dict(debit, id='credit', time=121000, amount='0.20', rate='-.001')
        history = [debit]
        image = [debit]
        cash = '9999.90'
        sent = []

        def snapshot(c):
            return dict(
                w.opening_snapshot(c),
                cash=cash,
                through=len(w.rows),
                positions={'X': 2},
                funding_income=image,
                acceptances={'X-60': dict(symbol='X', remote=17)},
                executions={
                    f['fid']: {
                        k: f[k]
                        for k in (
                            'oid',
                            'remote',
                            'symbol',
                            'qty',
                            'price',
                            'fee',
                            'executed_at',
                            'settle_at',
                            'allocation_seq',
                        )
                    }
                },
            )

        w.account_snapshot = snapshot
        w.query_funding = lambda req: dict(
            req, authoritative=True, complete=True, account_lifetime=True, payments=history
        )

        def send(req):
            sent.append(req['oid'])
            return dict(w.scope, kind='accept', symbol='Y', oid=req['oid'], remote=18, accepted_at=180)

        w.send = send
        if phase == 'audit':
            from funding_snapshot import funding_snapshot

            def inspect():
                with funding_snapshot(p) as read:
                    return read()

            w.add(dict(debit, kind='funding'))
            assert not p.resume(130)
            result = inspect()
            assert not result['matched'] and result['local_count'] == 0
            assert result['details'][0]['proofs'] == 1
            history = image = [debit, credit]
            assert p.resume(131)
            result = inspect()
            assert not result['matched'] and result['local_amount'] == '0.00000000'
            assert result['differences'][0]['kind'] == 'no_independent_notice'
            from funding_window import capture

            def window(cut, lo, hi):
                result = cut(w.scope['account'], 'X', [], [], start_ms=lo, end_ms=hi,
                             local_time_unit='s', trade_time_unit='ms',
                             venue=w.scope['venue'], environment=w.scope['environment'])
                assert not result['ready'] and not result['interval_matched']
                return result['external_journal']

            before = capture(p)
            for stamp in (132, 133):
                w.add(dict(credit, kind='funding'))
                assert p.resume(stamp)
                result = inspect()
                assert result['matched'] and result['venue_count'] == result['local_count'] == 2
                assert result['details'][0]['raw'] == stamp - 131
                assert [d['local_amount'] for d in result['details']] == ['-0.20000000', '0.20000000']
            after = capture(p)
            scope = dict(w.scope, symbol='X')
            coverage = dict(scope, scope='FUNDING_FEE', complete=True, covered_from_ms=120000,
                            covered_through_ms=121000, tran_ids=[140, 301, 302])
            page = dict(scope, tranId=140, incomeType='FUNDING_FEE', asset='USDT',
                        time=120000, income='-0.20')
            pair = [dict(page, tranId=i, income=v) for i, v in [(301, '-0.10'), (302, '0.10')]]

            def report(pages):
                return after(w.scope['account'], 'X', [], pages, start_ms=120000, end_ms=121000,
                             local_time_unit='s', trade_time_unit='ms', coverage=coverage,
                             venue=w.scope['venue'], environment=w.scope['environment'])

            full = report([[page], pair])
            partial = report([[page]])
            assert full['income_coverage']['complete'] and not full['interval_complete']
            assert not full['interval_matched'] and not full['rows']
            assert partial['income_coverage']['missing'] == ['301', '302']
            assert partial['external_journal'] == full['external_journal']
            assert report([[dict(page, symbol='Y')]])['scope'] == 'conflict'
            for stamp in (119999, 121001):
                try:
                    report([[dict(page, time=stamp)]])
                except ValueError as error:
                    assert str(error) == 'income outside requested scope'
                else:
                    raise AssertionError('out-of-window payment accepted')
            assert window(after, 120001, 120999) == []
            assert [r['kind'] for r in window(after, 119999, 120000)] == ['notice', 'proof', 'posting']
            assert [r['kind'] for r in window(before, 121000, 121001)] == ['posting']
            late = window(after, 121000, 121000)
            assert [r['kind'] for r in late] == ['posting', 'notice', 'notice']
            assert 'seq' not in late[0] and late[1]['seq'] < late[2]['seq']
            with p.db:
                p.db.execute("""UPDATE events SET body=json_set(body,'$.seq',999)
                                WHERE json_extract(body,'$.kind')='funding_notice'
                                AND json_extract(body,'$.delivery') IS NOT NULL""")
            result = inspect()
            assert not result['matched'] and result['differences'][0]['kind'] == 'notice_sequence_mismatch'
            return
        if phase == 'net':
            history = [debit, credit]
            image = []
            assert not p.resume(130) and not h.tick(150, ticks) and not sent
            image = [credit, debit]
            assert p.resume(151) and a.cash == D('9999.90') and a.funding == 0
            assert (
                p.db.execute(
                    "select count(*) from events where json_extract(body,'$.kind')='funding'"
                ).fetchone()[0]
                == 2
            )
            from funding_snapshot import funding_snapshot
            with funding_snapshot(p) as read:
                result = read()
            assert not result['matched'] and result['reason'] == 'no independent funding notices'
            assert result['local_count'] == 2 and result['venue_count'] == 0
            history = image = []
            assert not p.resume(152) and not h.tick(180, ticks) and not sent
            history = image = [debit, credit]
            assert h.tick(180, ticks) and sent == ['Y-180']
            return
        if phase == 'restart':
            cash = '9999.70'
            assert p.resume(150) and a.cash == D('9999.70') and a.funding == D('.20')
        else:
            assert not p.resume(130) and a.cash == D('9999.90')
            query = w.query_funding
            w.query_funding = None
            assert not p.resume(131)
            w.query_funding = query
            image = None
            assert not p.resume(132)
            image = []
            history = []
            assert not p.resume(132)
            history = [debit, credit]
            assert not p.resume(133)
            history = [debit]
            image = history
            cash = '9999.70'
            if phase == 'crash':
                apply = p.apply

                def crash(e):
                    if e['kind'] == 'funding':
                        os._exit(73)
                    apply(e)

                p.apply = crash
                p.resume(134)
                raise AssertionError
            cash = '9999.90'
            assert not p.resume(150) and not h.tick(180, ticks) and not sent
            cash = '9999.70'
            assert p.resume(180)
        assert a.cash == D('9999.70') and a.funding == D('.20') and a.flows['A'] == D('-200.30')
        history = [debit, debit]
        image = [debit]
        assert p.resume(180)
        assert h.tick(180, ticks) and sent == ['Y-180']
        assert not h.tick(180, ticks) and sent == ['Y-180']
        assert (
            p.db.execute(
                "select count(*) from events where json_extract(body,'$.kind')='funding'"
            ).fetchone()[0]
            == 1
        )


class ExternalIncome(TestCase):
    def test_wallet(self):
        for active in (False, True):
            with self.subTest(active=active), TemporaryDirectory() as tmp:
                exercise(Path(tmp), active, 'normal')

    def test_audit(self):
        with TemporaryDirectory() as tmp:
            exercise(Path(tmp), False, 'audit')

    def test_net_zero(self):
        with TemporaryDirectory() as tmp:
            exercise(Path(tmp), False, 'net')

    def test_interruption(self):
        with TemporaryDirectory() as tmp:
            assert subprocess.run([sys.executable, '-BP', __file__, tmp]).returncode == 73
            exercise(Path(tmp), False, 'restart')


if __name__ == '__main__':
    exercise(Path(sys.argv[1]), False, 'crash')


class IncomeHistory(TestCase):
    def test_sparse_orders_and_notices(self):
        with TemporaryDirectory() as tmp:
            h, _, _ = session(Path(tmp), 'perp')
            with h:
                db = h.portfolio.db
                db.execute('PRAGMA reverse_unordered_selects=ON')
                db.execute('BEGIN')
                try:
                    rows = ['{"kind":"decision","orders":{  },"other":"a:b"}',
                            '{"orders":{"": {"owners":{"A":1,"B":2}}},"kind":"decision"}',
                            '{"kind":"funding_notice"}', '{"kind":"funding"}']
                    db.executemany('INSERT INTO events(body) VALUES (?)', [(r,) for r in rows])
                    orders = db.execute('SELECT body FROM events INDEXED BY orders_seq '
                                        "WHERE json_extract(body,'$.kind')='decision' "
                                        "AND instr(json_extract(body,'$.orders'), ':') > 0 ORDER BY seq")
                    self.assertEqual(list(orders), [(rows[1],)])
                    income = db.execute('SELECT body FROM events INDEXED BY income_seq '
                                        "WHERE json_extract(body,'$.kind') IN ('funding_notice','funding') "
                                        'ORDER BY seq')
                    self.assertEqual(list(income), [(rows[2],), (rows[3],)])
                finally:
                    db.rollback()
