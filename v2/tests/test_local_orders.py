import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import test_external_execution as ext
from test_closed_cut import shared
import wallet_cut


class LocalOrders(TestCase):
    def test_shared_market_ahead(self):
        with TemporaryDirectory() as tmp, patch.object(ext, 'setup', shared):
            root = Path(tmp)
            host, ticks, wire = ext.session(root, 'perp')
            oid = 'X-60'
            first = dict(wire.fill, qty=2, fee='0.10', settle_at=None)
            late = dict(wire.history[1], executed_at=122, settle_at=None)
            with host:
                self.assertTrue(host.tick(60, ticks))
                host.pause('B', 61)
                host.portfolio.stop(62)
            wire.history = [first]

            def reopen():
                h, _, w = ext.session(root, 'perp')
                w.history = wire.history
                w.rows.extend(wire.rows)
                return h

            def read(capture):
                return wallet_cut.compare(
                    root, capture, challenge='s', funding_challenge='p', order_ids=[oid, 'absent']
                )

            def ahead(now, event):
                wire.add(event)
                with reopen() as h:
                    adapter = h.portfolio._adapter
                    receive = adapter.receive

                    def interrupt(*args, **kwargs):
                        receive(*args, **kwargs)
                        raise InterruptedError

                    with patch.object(adapter, 'receive', interrupt), self.assertRaises(InterruptedError):
                        h.portfolio.reconcile(now)
                with patch.object(wallet_cut, 'replay', wraps=wallet_cut.replay) as replay:
                    result = read({})
                    replay.assert_called_once()
                    self.assertEqual(replay.call_args.args[3], result['seq'])
                self.assertEqual(result['wallet']['status'], 'insufficient')
                self.assertFalse(result['trading_authorized'])
                self.assertEqual(result['control'], 'STOPPED')
                self.assertTrue(result['instances']['B']['paused'])
                self.assertNotIn('requested_orders', result)
                self.assertNotIn('orders', read({'image': dict(wire.scope, account='other')})['local'])
                self.assertEqual(result['local']['orders']['absent']['status'], 'insufficient')
                self.assertNotIn('reserved_by_owner', result['local']['orders']['absent'])
                row = result['local']['orders'][oid]
                self.assertEqual(row['reserve_per_lot'], '33.39')
                if oid in result['local']['pending']:
                    self.assertEqual(result['local']['pending'][oid]['reserved_by_owner'], row['reserved_by_owner'])
                return row

            row = ahead(65, first)
            self.assertEqual(row['reserved_by_owner'], {'A': '66.78', 'B': '100.17'})
            self.assertEqual(row['filled'], {'A': 0, 'B': 0})
            self.assertEqual(row['order_reserved'], '166.95')
            with reopen() as h:
                self.assertTrue(h.portfolio.reconcile(66))
            wire.history.append(late)
            row = ahead(125, dict(wire.end, ended_at=123, reason='canceled', cumulative=3))
            self.assertEqual(row['filled'], {'A': 1, 'B': 1})
            self.assertEqual(row['outstanding'], {'A': 1, 'B': 2})
            self.assertIsNone(row['missing_execution_lots'])
            self.assertEqual(row['disposition_reports'], [])
            with reopen() as h:
                self.assertTrue(h.portfolio.reconcile(126))
            row = ahead(130, late)
            self.assertEqual(row['missing_execution_lots'], 1)
            self.assertEqual(row['reserved_by_owner'], {'A': '33.39', 'B': '66.78'})
            self.assertEqual(row['released'], {'A': 0, 'B': 0})
            self.assertEqual(row['order_reserved'], '100.17')
            with reopen() as h:
                self.assertTrue(h.portfolio.reconcile(131))
            row = ahead(
                190,
                dict(
                    wire.scope,
                    kind='funding',
                    asset='USDT',
                    symbol='X',
                    id='payment',
                    position=3,
                    mark='100000',
                    rate='.001',
                    amount='-0.30',
                    time=180000,
                ),
            )
            self.assertEqual(row['filled'], {'A': 1, 'B': 2})
            self.assertEqual(row['released'], {'A': 1, 'B': 1})
            self.assertEqual(row['order_reserved'], '0')
            self.assertEqual(row['reserved_by_owner'], {'A': '0.00', 'B': '0.00'})
            with closing(sqlite3.connect(root / 'perp-market.sqlite')) as db:
                with db:
                    db.execute(
                        "UPDATE reports SET body=json_set(body,'$.fee','0.19') WHERE json_extract(body,'$.fid')='X-f1'"
                    )
                self.assertNotIn('local', read({}))
                with db:
                    db.execute("UPDATE simulation SET id='other'")
                self.assertNotIn('local', read({}))
