import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import fl2
from fl2.host import Host
from test_synthetic_orders import setup


class WalletCLI(TestCase):
    def test_two_orders_one_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            strategies, ticks, wire, adapter, _ = setup(root, 'perp', 'ok')
            strategies['B'] = (1, lambda *args: ({'B': dict(symbol='Y', quantity=2, expires_at=120)}, {}))
            accepted, live, reports = {}, {}, []
            original = wire.send

            def snapshot(token):
                return dict(
                    wire.opening_snapshot(token),
                    account_cut='pair',
                    through=len(reports),
                    acceptances=accepted,
                    open_orders=live,
                )

            def send(attempt):
                original(attempt)
                wire.account_snapshot = snapshot
                oid, symbol = attempt['oid'], attempt['symbol']
                remote = 17 if symbol == 'X' else 18
                accepted[oid] = dict(symbol=symbol, remote=remote)
                live[oid] = dict(
                    accepted[oid], filled=0, **{k: attempt[k] for k in ('qty', 'limit', 'tif', 'reduce_only')}
                )
                return dict(wire.scope, **accepted[oid], oid=oid, kind='accept', accepted_at=60)

            wire.query_fills = lambda req: [
                dict(req, page=1, pages=1, complete=True, authoritative=True, fills=[])
            ]
            wire.send = send
            wire.reports = lambda after: reports[after:]
            with Host(root, 'perp', strategies, adapter=adapter) as host:
                self.assertTrue(host.tick(60, ticks))
                self.assertEqual(set(accepted), {'X-60', 'Y-60'})
                for oid in ('X-60', 'Y-60'):
                    reports.append(
                        dict(
                            wire.scope,
                            **accepted[oid],
                            oid=oid,
                            kind='terminal',
                            authoritative=True,
                            final_cumulative=True,
                            reason='canceled',
                            cumulative=0,
                            ended_at=63,
                            delivery=len(reports) + 1
                        )
                    )
                    del live[oid]
                    if oid == 'X-60':
                        self.assertTrue(host.portfolio.reconcile(64))
                receive = adapter.receive

                def interrupt(*args, **kwargs):
                    receive(*args, **kwargs)
                    raise InterruptedError

                with patch.object(adapter, 'receive', interrupt), self.assertRaises(InterruptedError):
                    host.portfolio.reconcile(65)
            image = snapshot('s')
            proof = wire.query_funding(dict(wire.scope, challenge='p', account_cut='pair', through=2))
            path = root / 'capture.json'
            path.write_text(json.dumps(dict(image=image, proof=proof)), encoding='utf-8')
            tools = Path(__file__).resolve().parents[1] / 'tools'
            script = '''import runpy,sys
sys.path[:0]=sys.argv[1:3]
sys.argv=sys.argv[3:]
import order_trace
original=order_trace.replay
calls=[]
def record(db,opening,pool,seq,asset,ids):
    calls.append((seq,sorted(ids)))
    return original(db,opening,pool,seq,asset,ids)
order_trace.replay=record
runpy.run_path(sys.argv[0],run_name='__main__')
import json
print(json.dumps(calls),file=sys.stderr)
'''

            def select():
                result = subprocess.run(
                    [
                        sys.executable,
                        '-ISB',
                        '-c',
                        script,
                        Path(fl2.__file__).resolve().parents[1],
                        tools,
                        tools / 'wallet_cut.py',
                        root,
                        path,
                        's',
                        'p',
                        '--order',
                        'Y-60',
                        '--order',
                        'missing',
                        '--order',
                        'X-60',
                    ],
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                cut = json.loads(result.stdout)
                self.assertEqual(json.loads(result.stderr), [[cut['seq'], ['X-60', 'Y-60', 'missing']]])
                self.assertFalse(cut['trading_authorized'])
                return cut

            ahead = select()
            self.assertEqual(ahead['wallet']['status'], 'insufficient')
            self.assertNotIn('requested_orders', ahead)
            orders = ahead['local']['orders']
            self.assertEqual(orders['missing'], dict(status='insufficient', reason='missing decision'))
            self.assertEqual(orders['X-60']['closed_seq'], ahead['seq'])
            self.assertEqual(orders['X-60']['filled'], {'A': 0})
            self.assertEqual(orders['X-60']['order_reserved'], '0')
            self.assertEqual(orders['X-60']['disposition_reports'][0]['cumulative'], 0)
            self.assertIsNone(orders['X-60']['recorded_fee'])
            self.assertEqual(orders['Y-60']['status'], 'LIVE')
            self.assertEqual(orders['Y-60']['outstanding'], {'B': 2})
            self.assertEqual(orders['Y-60']['released'], {'B': 0})
            self.assertIsNone(orders['Y-60']['missing_execution_lots'])
            self.assertFalse(orders['Y-60']['disposition_reports'])
            with Host(root, 'perp', strategies, adapter=adapter) as host:
                self.assertTrue(host.portfolio.reconcile(66))
            cut = select()
            self.assertGreater(cut['seq'], ahead['seq'])
            self.assertEqual(cut['wallet']['status'], 'matched', cut)
            self.assertEqual(cut['requested_orders']['missing'], orders['missing'])
            orders = cut['requested_orders']
            self.assertEqual(orders['X-60']['released'], {'A': 2})
            self.assertEqual(orders['Y-60']['released'], {'B': 2})
            self.assertEqual(orders['X-60']['closed_seq'], ahead['seq'])
            self.assertEqual(orders['Y-60']['closed_seq'], cut['seq'])
