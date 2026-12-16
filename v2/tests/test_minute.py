from decimal import Decimal as D
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import DEFAULT, patch

from fl2.portfolio import Portfolio


BUY = {'A': {'one': 5}}


def ticks(**fields):
    return {'A': dict({'price': 100, 'volume': 10, 'tradable': True}, **fields)}


class MinuteTest(TestCase):
    def synced(self, p, qty, reserved=0):
        self.assertEqual(p.venue.position('A'), qty)
        self.assertEqual(p.account.position('A'), qty)
        self.assertEqual(p.account.reserved, D(reserved))
        self.assertEqual(p.account.remote_cursor, p.venue.db.execute('SELECT max(seq) FROM reports').fetchone()[0])

    def test_reconnect(self):
        for price in (80, 130):
            with TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    p.venue.online = False
                    self.assertFalse(p.minute(60, ticks(), BUY))
                    self.assertFalse(p.minute(120, ticks(price=price), BUY))
                with Portfolio(root, 'stock') as p:
                    self.assertFalse(p.minute(60, ticks(), BUY))
                    self.synced(p, 0)
                    self.assertEqual((p.account.time, p.account.decision_time, p.account.count), (120, -1, 0))
                    self.assertTrue(p.minute(180, ticks(), BUY))
                    self.assertEqual(p.account.pending['A-180']['accepted_at'], 180)

    def test_ready_deadline_and_live_gtc(self):
        for ready in (True, False):
            with TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    if ready:
                        with patch.object(p, 'resume', wraps=p.resume, side_effect=[DEFAULT, InterruptedError]), self.assertRaises(InterruptedError):
                            p.minute(60, ticks(), BUY)
                    else:
                        p.minute(60, ticks(), BUY)
                    p.venue.trade(120, {})
                with Portfolio(root, 'stock') as p:
                    p.resume(60)
                    p.minute(180, ticks(), {})
                    self.synced(p, 0 if ready else 5)
                    self.assertFalse(p.account.pending)

    def test_retry_halt(self):
        for change in ({'tradable': False}, {}, {'tradable': 'false'}, {'price': 0}, {'volume': -1},
                       {'price': 0, 'volume': -1}):
            with TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    p.venue.online = False
                    p.minute(60, ticks(tradable=False), BUY)
                with Portfolio(root, 'stock') as p:
                    if change and change.get('tradable') is not False:
                        with self.assertRaisesRegex(ValueError, 'A at 60'):
                            p.minute(60, ticks(**change), BUY)
                    else:
                        p.minute(60, ticks(**change), BUY)
                    p.minute(120, ticks(), {})
                    self.synced(p, 0)
                    self.assertEqual(p.account.count, 0)

    def test_state_rejection(self):
        for checkpoint in (False, True):
            for prior in (False, True):
                with TemporaryDirectory() as root:
                    with Portfolio(root, 'stock') as p:
                        if prior:
                            p.minute(60, ticks(), BUY)
                        if checkpoint:
                            p.checkpoint()
                        with self.assertRaisesRegex(ValueError, 'states'):
                            p.minute(120, ticks(), BUY, states='bad')
                        self.synced(p, 5 if prior else 0)
                    for _ in range(2):
                        with Portfolio(root, 'stock') as p:
                            self.assertEqual(p.account.decision_time, 60 if prior else -1)
                            self.assertFalse(p.account.state)
                            self.synced(p, 5 if prior else 0)
                    with Portfolio(root, 'stock') as p:
                        p.minute(120, ticks(), BUY, states={'one': {'step': 2}})
                        self.assertEqual(p.account.state['one']['step'], 2)
                        self.assertEqual(p.account.count, 1)

    def test_settlement(self):
        for value in ('300', True, False, 'bad', 300, None):
            with TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    p.minute(60, ticks(), BUY)
                    p.minute(120, ticks(), {'A': {'one': 0}})
                    if value is not None and type(value) is not int:
                        with self.assertRaisesRegex(ValueError, 'settle_at'):
                            p.minute(180, ticks(settle_at=value), {})
                        self.assertEqual(p.venue.time, 120)
                        self.synced(p, 5, '0.25')
                with Portfolio(root, 'stock') as p:
                    p.minute(180, ticks() if value is None else ticks(settle_at=300), {})
                    p.minute(240, ticks(), {})
                    self.assertEqual(p.account.available, D('9999.50' if value is None else '9499.50'))
                    for now in (300, 360):
                        p.minute(now, ticks(), {})
                        self.assertEqual(p.account.available, D('9999.50'))

    def test_external_settlement(self):
        with TemporaryDirectory() as root:
            with Portfolio(root, 'stock') as p:
                p.minute(60, ticks(), BUY)
                cursor = p.account.remote_cursor
                with p.venue.db:
                    p.venue.report(kind='fill', fid='bad', oid='A-60', symbol='A', qty=1,
                                   price='100', fee='0.05', settle_at='bad')
            for _ in range(2):
                with Portfolio(root, 'stock') as p:
                    with self.assertRaisesRegex(ValueError, 'settle_at'):
                        p.resume(120)
                    self.assertEqual((p.account.remote_cursor, p.account.reserved), (cursor, D('500.25')))

    def test_overnight_sale_delivery(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse), TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    p.minute(86100, ticks(), {'A': {'one': 2, 'two': 2}})
                    intents = {k: [dict(symbol='A', key='sell', qty=-2, limit=100)] for k in ('one', 'two')}
                    p.minute(86200, ticks(), {}, intents=intents)
                    p.minute(86460, ticks(volume=0), {})
                    sales = list(zip(p.venue.protocol.live(), [(86340, 86400), (86420, 86520)]))
                    if reverse:
                        sales.reverse()
                    for (oid, remote, order), (at, due) in sales:
                        with p.venue.db:
                            p.venue.match(oid, remote, order, at, dict(price=100, volume=1, settle_at=due), 1)
                            p.venue.cancel(oid, 86460)
                        self.assertTrue(p.reconcile(86460))
                        p.checkpoint()
                with Portfolio(root, 'stock') as p:
                    self.assertEqual(p.account.positions['A'], {'one': 1, 'two': 1})
                    self.assertEqual([cut for cut, _ in p.account.unsettled], [86520])
                    self.assertEqual(p.account.available, D('9699.70'))
                    self.synced(p, 2)
                    p.minute(86520, ticks(volume=0), {})
                    self.assertEqual(p.account.available, D('9799.70'))
                    self.assertFalse(p.account.unsettled)

    def test_late_sale_checkpoint(self):
        for checkpoint in (False, True):
            with self.subTest(checkpoint=checkpoint), TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    for now, target in [(60, 3), (120, 0), (180, 0), (240, 0)]:
                        p.minute(now, ticks(volume=3 if now <= 120 else 1,
                                            settle_at=180 if now == 240 else 300), {'A': {'one': target}})
                    if checkpoint:
                        # Reproduce the pre-upgrade checkpoint after a late sale.
                        p.account.unsettled.append((180, '100.00'))
                        p.checkpoint()
                with Portfolio(root, 'stock') as p:
                    self.assertEqual(p.account.available, D('9799.70'))
                    self.assertEqual([cut for cut, _ in p.account.unsettled], [300])
                    self.assertEqual(p.account.reserved, D('0.05'))
                    p.checkpoint()
                with Portfolio(root, 'stock') as p:
                    p.minute(300, ticks(volume=0), {})
                    self.assertEqual(p.account.available, D('9899.70'))
                    self.assertFalse(p.account.unsettled)
                    self.assertEqual(p.account.positions['A'], {'one': 1})

    def test_shared_ioc_arrival(self):
        for asset, price in [('stock', 100), ('perp', 100000)]:
            for first, now in [(price, 60), (price // 2, 60), (price, 61)]:
                with self.subTest(asset=asset, first=first, now=now), TemporaryDirectory() as root:
                    intents = {owner: [dict(symbol='A', key='entry', qty=qty, limit=limit)]
                               for owner, qty, limit in [('one', 1, first), ('two', 4, price)]}
                    row = ticks(price=price, arrival=dict(price=price, volume=3))
                    with Portfolio(root, asset) as p:
                        send = p.venue.send
                        def interrupt(*args):
                            send(*args)
                            raise InterruptedError
                        with patch.object(p.venue, 'send', interrupt), self.assertRaises(InterruptedError):
                            p.minute(60, row, {}, intents=intents, tif='IOC')
                    with Portfolio(root, asset) as p:
                        p.resume(now)
                        bought = int(first == price)
                        second = 3 - bought if now == 60 else 0
                        self.synced(p, bought + second)
                        self.assertEqual(p.account.positions['A'], {k: v for k, v in
                                         [('one', bought), ('two', second)] if v})

    def test_ioc(self):
        row = ticks(arrival=dict(price=100, volume=3))
        for mode in ('online', 'restart', 'accepted', 'later', 'missing'):
            with TemporaryDirectory() as root:
                with Portfolio(root, 'stock') as p:
                    p.venue.online = False
                    p.minute(60, ticks() if mode == 'missing' else row, BUY, tif='IOC')
                    if mode == 'online':
                        p.venue.online = True
                        p.minute(60, row, BUY, tif='IOC')
                with Portfolio(root, 'stock') as p:
                    if mode == 'accepted':
                        with patch.object(p, 'receive', wraps=p.receive, side_effect=[DEFAULT, DEFAULT, InterruptedError]), self.assertRaises(InterruptedError):
                            p.minute(60, row, BUY, tif='IOC')
                    elif mode == 'later':
                        p.minute(120, ticks(), BUY, tif='IOC')
                    else:
                        p.minute(60, row, BUY, tif='IOC')
                for now in (120, 180):
                    with Portfolio(root, 'stock') as p:
                        p.resume(now)
                        p.minute(now, ticks(), {})
                        qty = 0 if mode in ('later', 'missing') else 3
                        self.synced(p, qty)
                        self.assertEqual(p.account.fees, qty * D('0.05'))
                        self.assertFalse(p.account.pending)
                        self.assertEqual(p.account.count, 1)

    def test_reduction(self):
        for zero in (0, '0', '0.0'):
            with TemporaryDirectory() as root, Portfolio(root, 'perp') as p:
                p.minute(60, ticks(price=10000), {'A': {'one': 8}})
                with self.assertRaisesRegex(ValueError, 'adl'):
                    p.minute(120, ticks(price=10000, adl=-1), {})
                p.minute(120, ticks(price=10000, volume=0, adl=zero), {})
                self.synced(p, 0, '26.80')
                self.assertEqual(p.account.pending['A-60']['status'], 'LIVE')
                p.minute(180, ticks(price=10000, volume=4, adl='2'), {})
                self.synced(p, 2)
                self.assertEqual(p.account.fees, D('0.03'))
                self.assertEqual(p.account.positions['A'], {'one': 2})
                self.assertFalse(p.account.pending)
