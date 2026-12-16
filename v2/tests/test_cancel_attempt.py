import json
import os
from decimal import Decimal
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_external_execution import session

OID = 'X-60'


def interrupt(root, asset, mode):
    h, ticks, wire = session(root, asset)
    h.tick(60, ticks)
    p = h.portfolio

    def cancel(request):
        if mode == 'before':
            os._exit(71)
        (root / 'request').write_text(json.dumps(request))
        if mode == 'after':
            os._exit(72)
        raise TimeoutError

    wire.cancel = cancel
    try:
        p.cancel(OID, 61)
    except TimeoutError:
        p.checkpoint()
        os._exit(73)


class CancelAttempt(TestCase):
    def test_interruption(self):
        for asset, unit in [('stock', Decimal('100.05')), ('perp', Decimal('33.39'))]:
            for code, mode in enumerate(('before', 'after', 'timeout'), 71):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    proc = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), tmp, asset, mode])
                    self.assertEqual(proc.returncode, code)
                    h, _, w = session(root, asset)
                    with h:
                        p = h.portfolio
                        token = p.account.pending[OID]['cancel_id']
                        path = root / 'request'
                        self.assertEqual(path.exists(), mode != 'before')
                        if path.exists():
                            self.assertEqual(json.loads(path.read_text())['cancel_id'], token)
                        w.send = w.cancel = self.fail
                        p.resume(62)
                        p.cancel(OID, 63)
                        self.assertEqual(p.account.reserved, unit * 2)
                        w.history = w.history[:1]
                        if mode == 'after':
                            w.add(w.fill)
                            p.cancel(OID, 64)
                            self.assertEqual(p.account.reserved, unit)
                        end = dict(w.end, cumulative=1, reason='canceled')
                        w.add(end, end)
                        p.cancel(OID, 65)
                        if mode != 'after':
                            self.assertEqual(p.account.pending[OID]['status'], 'AWAITING_FILLS')
                            self.assertEqual(p.account.reserved, unit * 2)
                            w.add(w.fill)
                        w.add(w.fill, end)
                        p.resume(66)
                        self.assertEqual(p.account.position('X'), 1)
                        self.assertEqual(p.account.fees, Decimal('.05'))
                        self.assertEqual(p.account.reserved, 0)

    def test_retry(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                h, ticks, w = session(root, asset)
                requests = []
                def reject(request):
                    requests.append(request)
                    return dict(request, kind='cancel_rejected', rejected_at=62)
                with h:
                    h.tick(60, ticks)
                    p = h.portfolio
                    reserve = p.account.reserved
                    w.cancel = reject
                    p.cancel(OID, 62)
                    old = dict(requests[0], kind='cancel_rejected', rejected_at=62)
                    w.cancel = requests.append
                    p.cancel(OID, 63)
                    self.assertNotEqual(requests[0]['cancel_id'], requests[1]['cancel_id'])
                    p.checkpoint()
                h, _, w = session(root, asset)
                with h:
                    p = h.portfolio
                    w.cancel = requests.append
                    w.add(old, old, w.ack)
                    p.cancel(OID, 64)
                    self.assertEqual(len(requests), 2)
                    self.assertEqual(p.account.reserved, reserve)
                    current = dict(requests[1], kind='cancel_rejected', rejected_at=65)
                    w.add(dict(current, account='wrong'))
                    with self.assertRaises(ValueError):
                        p.cancel(OID, 65)
                    w.rows.pop()
                    self.assertEqual(p.account.pending[OID]['cancel_id'], requests[1]['cancel_id'])
                    w.add(current)
                    p.cancel(OID, 66)
                    w.add(current, old)
                    p.cancel(OID, 67)
                    self.assertEqual(len(requests), 3)
                    w.history[1]['executed_at'] = 63
                    w.add(w.fill, dict(w.fill, allocation_seq=2, fid='X-f2', executed_at=63), w.end, current)
                    p.cancel(OID, 68)
                    self.assertEqual((p.account.position('X'), p.account.reserved), (2, 0))
                    self.assertEqual(len(requests), 3)


if __name__ == '__main__':
    interrupt(Path(sys.argv[1]), *sys.argv[2:])
