from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from test_external_execution import session
from test_wallet_cut import fixture
from wallet_cut import compare


class CoverageCut(TestCase):
    def test_unknown_is_not_ready(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture = fixture(root, unknown=True)
            result = compare(root, capture, challenge='unused', funding_challenge='history')
            held = result['local']['coverage']['reserved_by_status']
            self.assertEqual(D(held['UNKNOWN']), D('33.39'))
            self.assertEqual(D(held['READY']), 0)
            self.assertFalse(result['trading_authorized'])

    def test_funding_between_sends(self):
        for amount in (D('.35'), D('.40')):
            with self.subTest(amount=amount), TemporaryDirectory() as tmp:
                root = Path(tmp)
                host, ticks, wire = session(root, 'perp')
                p = host.portfolio
                with host:
                    self.assertTrue(host.tick(60, ticks))
                    fill = dict(wire.fill, qty=2, fee='0.10', settle_at=None)
                    wire.history = [fill]
                    wire.add(wire.end, fill)
                    self.assertTrue(p.reconcile(64))
                    ticks['Y']['price'] = 7438500
                    ticks['Z'] = ticks['Y']
                    income = []
                    accepted = {'X-60': dict(symbol='X', remote=17)}
                    live = {}

                    def image(token):
                        return dict(
                            wire.opening_snapshot(token),
                            account_cut='pair',
                            through=len(wire.rows),
                            cash=str(D('9999.90') - (amount if income else 0)),
                            positions={'X': 2},
                            funding_income=income,
                            acceptances=accepted,
                            open_orders=live,
                            executions={
                                fill['fid']: {
                                    k: fill[k]
                                    for k in (
                                        'oid remote symbol qty price fee executed_at settle_at allocation_seq'.split()
                                    )
                                }
                            },
                        )

                    def send(req):
                        self.assertEqual(req['oid'], 'Y-120')
                        accepted['Y-120'] = dict(symbol='Y', remote=18)
                        live['Y-120'] = dict(
                            accepted['Y-120'],
                            filled=0,
                            **{k: req[k] for k in ('qty', 'limit', 'tif', 'reduce_only')}
                        )
                        income.append(
                            dict(
                                wire.scope,
                                symbol='X',
                                asset='USDT',
                                id='d',
                                time=120000,
                                amount=str(-amount),
                                position=2,
                                mark='100000',
                                rate=str(amount / 200),
                            )
                        )
                        return dict(
                            wire.scope, kind='accept', oid='Y-120', accepted_at=120, **accepted['Y-120']
                        )

                    wire.send = send
                    wire.account_snapshot = image
                    wire.query_funding = lambda req: dict(
                        req, authoritative=True, complete=True, account_lifetime=True, payments=income
                    )
                    attempt = p._adapter.attempt

                    def interrupt(oid, order):
                        if oid == 'Z-120':
                            raise InterruptedError
                        return attempt(oid, order)

                    targets = {'Y': {'B': 2}, 'Z': {'B': 2}}
                    with patch.object(p._adapter, 'attempt', interrupt):
                        if amount == D('.35'):
                            with self.assertRaises(InterruptedError):
                                p.minute(120, ticks, targets)
                        else:
                            self.assertTrue(p.minute(120, ticks, targets))
                    seq = p.db.execute('SELECT max(seq) FROM events').fetchone()[0]
                proof = wire.query_funding(
                    dict(wire.scope, account_cut='pair', through=len(wire.rows), challenge='p')
                )
                r = compare(root, dict(image=image('s'), proof=proof), challenge='s', funding_challenge='p')
                self.assertEqual(r['seq'], seq)
                self.assertEqual(r['wallet']['status'], 'matched', r)
                self.assertEqual(r['exchange_available']['status'], 'insufficient')
                self.assertFalse(r['trading_authorized'])
                local = r['local']
                self.assertEqual(D(local['reserved']), D('9932.88'))
                coverage = local['coverage']
                self.assertEqual(coverage['status'], 'covered' if amount == D('.35') else 'shortfall')
                self.assertEqual(D(coverage['shortfall']), amount - D('.35'))
                for oid, status in [('Y-120', 'LIVE'), ('Z-120', 'READY')]:
                    self.assertEqual(local['pending'][oid]['status'], status)
                    self.assertEqual(D(coverage['reserved_by_status'][status]), D('4966.44'))
                if amount == D('.40'):
                    self.check_release(root, wire, image, seq, coverage)

    def check_release(self, root, wire, image, seq, coverage):
        wire.add(
            dict(
                wire.scope,
                kind='terminal',
                symbol='Y',
                remote=18,
                oid='Y-120',
                authoritative=True,
                final_cumulative=True,
                reason='canceled',
                cumulative=0,
                ended_at=125,
            )
        )
        snapshot = image('s')
        snapshot['open_orders'] = {}
        proof = wire.query_funding(
            dict(wire.scope, account_cut='pair', through=len(wire.rows), challenge='p')
        )

        def read():
            return compare(
                root,
                dict(image=snapshot, proof=proof),
                challenge='s',
                funding_challenge='p',
                order_ids=['Y-120', 'Z-120', 'missing'],
            )

        def reopen():
            host, _, w = session(root, 'perp')
            w.rows.extend(wire.rows)
            w.history = wire.history
            w.query_fills = lambda req: [
                dict(req, page=1, pages=1, complete=True, authoritative=True, fills=[])
            ]
            return host

        with reopen() as host:
            adapter = host.portfolio._adapter
            receive = adapter.receive

            def interrupt(*args, **kwargs):
                receive(*args, **kwargs)
                raise InterruptedError

            with patch.object(adapter, 'receive', interrupt), self.assertRaises(InterruptedError):
                host.portfolio.reconcile(126)
        ahead = read()
        self.assertEqual(ahead['seq'], seq)
        self.assertEqual(ahead['reports']['status'], 'behind')
        self.assertEqual(ahead['local']['coverage'], coverage)
        self.assertEqual(ahead['local']['orders']['Y-120']['order_reserved'], '4966.44')
        self.assertEqual(ahead['wallet']['status'], 'insufficient')
        with reopen() as host:
            self.assertTrue(host.portfolio.reconcile(127))
            end = host.portfolio.db.execute('SELECT max(seq) FROM events').fetchone()[0]
        aligned = read()
        self.assertGreater(end, seq)
        self.assertEqual(aligned['seq'], end)
        self.assertEqual(aligned['cursor'], ahead['reports']['tail'])
        self.assertEqual(aligned['wallet']['status'], 'matched', aligned)
        local = aligned['local']
        self.assertEqual(local['coverage']['status'], 'covered')
        self.assertEqual(D(local['available']), D('4966.39'))
        self.assertEqual(set(local['pending']), {'Z-120'})
        self.assertEqual(D(local['coverage']['reserved_by_status']['READY']), D('4966.44'))
        self.assertEqual(D(aligned['requested_orders']['Y-120']['order_reserved']), 0)
        for result, orders in [(ahead, ahead['local']['orders']), (aligned, aligned['requested_orders'])]:
            self.assertEqual(orders['missing']['status'], 'insufficient')
            self.assertNotIn('order_reserved', orders['missing'])
            self.assertEqual(result['exchange_available'], {'status': 'insufficient'})
            self.assertFalse(result['trading_authorized'])
