from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fl2.execution import Book, Venue, execute


class FundingOrder(unittest.TestCase):
    def test_mark_order(self):
        for mode in ('normal', 'lost', 'late', 'live', 'advance', 'posted'):
            for start, end in ((1, 3), (3, 1)):
                for checkpoint in (False, True):
                    with self.subTest(mode=mode, start=start, checkpoint=checkpoint), TemporaryDirectory() as tmp:
                        self.exercise(Path(tmp), mode, start, end, checkpoint)

    def exercise(self, root, mode, start, end, checkpoint):
        def policy(asset, now, forecast, state, config):
            weight = {1: '.02', 3: '.04'}[start if now == 86280 else end]
            return {'A': dict(weight=weight, expires_at=now+60)}, state

        def tick(t):
            return dict(time=t, price='100.01', volume=1 if t == 86400 else 5, tradable=True,
                        funding={86400: '.001', 86460: '.002', 86520: '-.001'}.get(t, 0))

        path, remote = root/'book', root/'venue'
        with Book(path, 'perp') as b:
            v = Venue(remote, 'perp')
            b.callback(v.db.close)
            list(execute(b, v, [(tick(86280), None)], {}, policy))
            send = v.send

            def lost(*args):
                send(*args)
                raise ConnectionError('reply lost')

            if mode in ('normal', 'live'):
                list(execute(b, v, [(tick(86340), None)], {}, policy))
            else:
                with patch.object(v, 'send', lost), self.assertRaises(ConnectionError):
                    list(execute(b, v, [(tick(86340), None)], {}, policy))
                self.assertEqual(next(iter(b.account.pending.values()))['status'], 'UNKNOWN')
            held = b.account.reserved
            self.assertGreater(held, 0)
            if mode == 'live':
                v.trade(tick(86390))
            elif mode == 'late':
                v.trade(tick(86390))
                v.trade(tick(86400))
            elif mode != 'normal':
                v.trade(tick(86400))
                if mode in ('advance', 'posted'):
                    v.trade(tick(86460))
                with v.db:
                    v._fact({k: x for k, x in list(v.facts(0))[-1].items() if k != 'seq'})
            if mode == 'posted':
                b.reconcile(v)
                b.reconcile(v)
            if checkpoint:
                b.checkpoint()
        with Book(path, 'perp') as b:
            v = Venue(remote, 'perp')
            b.callback(v.db.close)
            if mode != 'posted':
                self.assertEqual(b.account.reserved, held)
            list(execute(b, v, [(tick(t), None) for t in (86400, 86400, 86460, 86520)], {}, policy))
            expected = Decimal(2*end if mode in ('late', 'live') else start + 4 - end) / 10
            self.assertEqual(b.account.funding, expected)
            self.assertEqual((b.account.position, b.account.reserved), (end, 0))
            self.assertEqual(b.account.cash, Decimal(v.db.execute('SELECT cash FROM balance').fetchone()[0]))
            if checkpoint:
                b.checkpoint()
        with Book(path, 'perp') as b:
            self.assertEqual(b.account.funding, expected)
