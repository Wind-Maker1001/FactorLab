from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import test_external_execution as ext
from wallet_cut import compare

setup = ext.setup


def shared(*args, **kwargs):
    _, ticks, w, a, c = setup(*args, **kwargs)

    def strategy(k, q):
        def decide(m, t, *args):
            return {k: dict(symbol='X', quantity=q, expires_at=t + 60)}, {}

        return decide

    return {'A': (1, strategy('A', 2)), 'B': (1, strategy('B', 3))}, ticks, w, a, c


class ClosedCut(TestCase):
    def test_shared_recovery(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def open_host():
            with patch.object(ext, 'setup', shared):
                return ext.session(root, 'perp')

        h, t, w = open_host()
        oid = 'X-60'
        f1 = dict(w.fill, qty=2, fee='0.10', settle_at=None)
        f2 = dict(w.history[1], executed_at=122, settle_at=None)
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
        with h:
            self.assertTrue(h.tick(60, t))
            w.history = [f1]
            w.add(f1)
            self.assertTrue(h.portfolio.reconcile(65))
            w.history.append(f2)
            w.add(dict(debit, kind='funding'), dict(w.end, ended_at=123, reason='canceled', cumulative=3))
            self.assertTrue(h.portfolio.reconcile(125))
            h.portfolio.checkpoint()

        def snapshot(token):
            return dict(
                w.opening_snapshot(token),
                account_cut='cut' + str(len(w.rows)),
                cash='9999.65',
                through=len(w.rows),
                positions={'X': 3},
                funding_income=[debit],
                acceptances={oid: dict(symbol='X', remote=17)},
                executions={
                    f['fid']: {
                        k: f[k]
                        for k in 'oid remote symbol qty price fee executed_at settle_at allocation_seq'.split()
                    }
                    for f in w.history
                },
            )

        def proof(req):
            return dict(req, authoritative=True, complete=True, account_lifetime=True, payments=[debit])

        def audit():
            image = snapshot('s')
            capture = dict(
                image=image,
                proof=proof(
                    dict(w.scope, account_cut=image['account_cut'], through=len(w.rows), challenge='p')
                ),
            )
            r = compare(root, capture, challenge='s', funding_challenge='p', order_ids=[oid, 'missing'])
            self.assertFalse(r['trading_authorized'])
            self.assertEqual(r['requested_orders']['missing']['status'], 'insufficient')
            self.assertNotIn(
                'requested_orders',
                compare(root, capture, challenge='wrong', funding_challenge='p', order_ids=[oid]),
            )
            return r, r['requested_orders'][oid]

        pending, row = audit()
        self.assertEqual(row['outstanding'], {'A': 1, 'B': 2})
        self.assertEqual(row['awaiting_execution_lots'], 1)
        self.assertEqual(row['order_reserved'], '100.17')
        self.assertEqual(pending['funding']['status'], 'insufficient')

        def reopen():
            h, t, x = open_host()
            x.history = w.history
            x.rows.extend(w.rows)
            x.account_snapshot = snapshot
            x.query_funding = proof
            return h

        w.add(f2)
        with reopen() as h:
            self.assertTrue(h.portfolio.reconcile(130))
        late, row = audit()
        self.assertEqual(late['funding']['status'], 'unposted')
        self.assertEqual(row['closed_seq'], late['seq'])
        self.assertEqual(row['closed_by'], 'fill')
        self.assertEqual(row['disposition_reports'][0]['reason'], 'canceled')
        self.assertEqual(row['filled'], {'A': 1, 'B': 2})
        self.assertEqual(row['released'], {'A': 1, 'B': 1})
        self.assertEqual(row['recorded_fee'], '0.15')
        self.assertEqual(row['order_reserved'], '0')
        with reopen() as h:
            self.assertTrue(h.portfolio.resume(131))
        posted, closed = audit()
        self.assertEqual(row, closed)
        self.assertEqual(posted['wallet']['status'], 'matched')
        (payment,) = posted['funding']['payments']
        self.assertEqual(payment['settlement_positions'], {'A': '1', 'B': '1'})
        self.assertEqual(payment['recorded_allocations'], {'A': '-0.10000000', 'B': '-0.10000000'})
