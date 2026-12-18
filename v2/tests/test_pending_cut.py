from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_external_execution import session
from wallet_cut import compare


class PendingCut(TestCase):
    def test_delayed_execution_across_funding(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            host, ticks, wire = session(root, 'perp')
            debit = dict(
                wire.scope,
                symbol='X',
                asset='USDT',
                id='debit',
                time=120000,
                amount='-0.10',
                position=1,
                mark='100000',
                rate='.001',
            )
            first, late = [dict(f, settle_at=None) for f in wire.history]
            late['executed_at'] = 122
            with host:
                self.assertTrue(host.tick(60, ticks))
                wire.history = [first]
                wire.add(first)
                self.assertTrue(host.portfolio.reconcile(65))
                wire.history.append(late)
                wire.add(dict(debit, kind='funding'), dict(wire.end, ended_at=123))
                self.assertTrue(host.portfolio.reconcile(125))
                host.portfolio.checkpoint()
            fields = 'oid remote symbol qty price fee executed_at settle_at allocation_seq'.split()
            image = dict(
                wire.opening_snapshot('snapshot'),
                account_cut='cut',
                through=3,
                cash='9999.80',
                funding_income=[debit],
                positions={'X': 2},
                acceptances={'X-60': dict(symbol='X', remote=17)},
                executions={f['fid']: {k: f[k] for k in fields} for f in wire.history},
            )
            proof = dict(
                wire.scope,
                account_cut='cut',
                challenge='history',
                through=3,
                payments=[debit],
                complete=True,
                authoritative=True,
                account_lifetime=True,
            )

            def read(**changes):
                return compare(
                    root,
                    dict(image=image, proof=dict(proof, **changes)),
                    challenge='snapshot',
                    funding_challenge='history',
                )

            result = read()
            self.assertEqual(result['funding']['status'], 'insufficient')
            self.assertEqual(result['wallet']['status'], 'insufficient')
            self.assertFalse(result['trading_authorized'])
            cut = result['pending_cut']
            order = cut['orders']['X-60']
            self.assertEqual(order['status'], 'AWAITING_FILLS')
            self.assertEqual(order['terminal_reports'][0]['cumulative'], 2)
            self.assertEqual(order['filled'], {'A': 1})
            self.assertEqual(order['missing_execution_lots'], 1)
            self.assertEqual(order['order_reserved'], '33.39')
            (notice,) = cut['funding_notices']
            self.assertEqual(notice['income'], debit)
            self.assertIsNone(notice['posting_seq'])
            for change in [
                dict(account='foreign'),
                dict(through=4),
                dict(account_cut='other'),
                dict(challenge='wrong'),
                dict(payments=[]),
            ]:
                self.assertNotIn('pending_cut', read(**change))
            reopened, _, other = session(root, 'perp')
            with reopened:
                other.history = [first, late]
                other.rows.extend(wire.rows)
                other.add(late)
                self.assertTrue(reopened.portfolio.reconcile(130))
            image['through'] = 4
            result = read(through=4)
            self.assertNotIn('pending_cut', result)
            self.assertEqual(result['funding']['status'], 'unposted')
            self.assertEqual(result['local']['reserved'], '0')
