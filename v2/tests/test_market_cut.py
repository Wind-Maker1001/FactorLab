from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fl2.execution import Book, Venue, execute


def tick(now):
    return dict(time=now, price=100, volume=1, tradable=True, funding='.001')


def hold(asset, now, forecast, state, config):
    return {}, state


class MarketCut(unittest.TestCase):
    def test_dispatch_at_cut(self):
        for deadline, status in ((120, 'expired'), (180, 'LIVE'), (240, 'UNKNOWN')):
            with self.subTest(status=status), TemporaryDirectory() as tmp:
                path, remote = Path(tmp)/'book', Path(tmp)/'venue'
                with Book(path, 'perp') as b:
                    v = Venue(remote, 'perp')
                    b.callback(v.db.close)
                    b.append(dict(kind='mark', price='100', time=60))
                    b.append(dict(kind='decision', state={}, targets={}, order=dict(
                        oid='a', qty=1, limit='101', expires_at=deadline)))
                    if status == 'UNKNOWN':
                        with self.assertRaises(InterruptedError):
                            b.resume(v, 60, stop='unknown')
                    held = b.account.reserved
                    b.checkpoint()
                    v.trade(tick(120))
                with Book(path, 'perp') as b:
                    v = Venue(remote, 'perp')
                    b.callback(v.db.close)
                    list(execute(b, v, [(tick(120), None)]*2, {}, hold))
                    self.assertEqual(b.account.position, 0)
                    self.assertEqual(b.account.count, int(status == 'LIVE'))
                    self.assertEqual(b.account.reserved, 0 if status == 'expired' else held)
                    if status == 'expired':
                        self.assertFalse(b.account.pending)
                    else:
                        self.assertEqual(b.account.pending['a']['status'], status)

    def test_replay_dispatch(self):
        from unittest.mock import Mock, patch
        for asset in ('stock', 'perp'):
            for deadline, remote in ((120, 120), (180, 120), (180, 180)):
                with self.subTest(asset=asset, deadline=deadline, remote=remote), TemporaryDirectory() as tmp:
                    path, market = Path(tmp)/'book', Path(tmp)/'venue'
                    with Book(path, asset) as b:
                        v = Venue(market, asset)
                        b.callback(v.db.close)
                        v.trade(tick(120))
                        b.append_many([dict(kind='mark', price='100', time=120),
                                       dict(kind='decision', state={}, targets={}, order=dict(
                                           oid='a', qty=1, limit='101', expires_at=deadline))])
                        held = b.account.reserved
                        b.checkpoint()
                        if remote > 120:
                            v.trade(tick(remote))
                    with Book(path, asset) as b:
                        v = Venue(market, asset)
                        b.callback(v.db.close)
                        policy = Mock(side_effect=AssertionError)
                        with patch.object(v, 'send', wraps=v.send) as send:
                            self.assertEqual(list(execute(b, v, [(tick(60), None), (tick(120), None)] * 2, {}, policy)), [])
                            policy.assert_not_called()
                            self.assertEqual(send.call_count, int(remote == 120 and deadline > 120))
                            if remote > 120:
                                b.resume(v, 120)
                                send.assert_not_called()
                                self.assertEqual(b.account.pending['a']['status'], 'READY')
                                self.assertEqual(b.account.reserved, held)
                                list(execute(b, v, [(tick(remote), None)], {}, hold))
                                send.assert_not_called()
                            if deadline <= remote:
                                self.assertFalse(b.account.pending)
                                self.assertEqual(b.account.reserved, 0)
                            else:
                                self.assertEqual(b.account.pending['a']['status'], 'LIVE')
                                self.assertEqual(b.account.count, 1)

    def test_portfolio_boundary(self):
        from fl2.portfolio import Portfolio
        from shutil import copyfile

        for asset in ('stock', 'perp'):
            for checkpoint in (False, True):
                with self.subTest(asset=asset, checkpoint=checkpoint), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    with Portfolio(root, asset) as p:
                        p.stop(60)
                        if checkpoint:
                            p.checkpoint()
                    pool = root/f'{asset}-pool.sqlite'
                    renamed = root/f'{asset}.sqlite'
                    copyfile(pool, renamed)
                    for path in (pool, renamed):
                        original = path.read_bytes()
                        with self.assertRaisesRegex(ValueError, 'Portfolio'), Book(path, asset):
                            self.fail('opened Portfolio as Book')
                        self.assertEqual(path.read_bytes(), original)
                        self.assertFalse(Path(str(path)+'-wal').exists())
                        self.assertFalse(Path(str(path)+'-shm').exists())
                    with Portfolio(root, asset) as p:
                        self.assertEqual(p.account.control, 'STOPPED')
