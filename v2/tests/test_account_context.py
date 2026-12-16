from decimal import Inexact, ROUND_DOWN, getcontext, localcontext
from unittest import TestCase

from fl2.ledger import Account


class AccountContext(TestCase):
    def test_public_and_projected_fill(self):
        for asset in ('stock', 'perp'):
            direct, replay = Account(asset), Account(asset)
            for account in (direct, replay):
                account.order('buy', 2, '100.21', {'A': 2}, fee='0.06')
            direct.mark('100.01', 60)
            direct.fill('buy', 'first', 1, '100.11', '.05')
            with self.subTest(asset=asset), localcontext(prec=5, rounding=ROUND_DOWN) as outer:
                outer.traps[Inexact] = True
                outer.clear_flags()
                replay.apply(dict(kind='mark', price='100.01', time=60))
                with self.assertRaisesRegex(ValueError, 'invalid fill quantity'):
                    replay.apply(dict(kind='fill', oid='buy', qty=3, price='100.11', fee='.05'))
                self.assertIs(getcontext(), outer)
                replay.apply(dict(kind='fill', oid='buy', qty=1, price='100.11', fee='.05'))
                self.assertEqual(replay.snapshot(), direct.snapshot())
                self.assertEqual(str(replay.available), direct.snapshot()['available'])
                self.assertEqual(str(replay.nav), direct.snapshot()['nav'])
                self.assertIs(getcontext(), outer)
                self.assertFalse(any(outer.flags.values()))
