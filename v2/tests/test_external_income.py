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

    def test_net_zero(self):
        with TemporaryDirectory() as tmp:
            exercise(Path(tmp), False, 'net')

    def test_interruption(self):
        with TemporaryDirectory() as tmp:
            assert subprocess.run([sys.executable, '-BP', __file__, tmp]).returncode == 73
            exercise(Path(tmp), False, 'restart')


if __name__ == '__main__':
    exercise(Path(sys.argv[1]), False, 'crash')
