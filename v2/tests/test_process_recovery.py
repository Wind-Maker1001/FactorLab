"""Process-death boundary between durable Venue.trade and Book reconciliation."""
import json
import os
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from fl2.execution import Book, recover
from fl2.venues import Venue


def tick(stamp, volume):
    return dict(time=stamp, price=100, volume=volume, tradable=True, funding=0)


def child(root, asset, phase):
    with Book(root/f'{asset}.sqlite', asset) as book:
        venue = Venue(root/f'{asset}-venue.sqlite', asset)
        book.append(dict(kind='mark', price='100', time=60, funding=0))
        book.append(dict(kind='decision', state={}, targets={}, order=dict(
            oid='a', qty=5, limit='101', expires_at=120)))
        book.resume(venue, 60)
        if phase == 'remaining':
            venue.trade(tick(120, 2))
            book.resume(venue, 120)
        book.checkpoint()
        venue.trade(tick(180, 2 if phase == 'partial' else 5))
        os._exit(37)


class ProcessRecovery(unittest.TestCase):
    def test_committed_fill_before_account_write(self):
        for asset in ('stock', 'perp'):
            for phase in ('partial', 'full', 'remaining'):
                with self.subTest(asset=asset, phase=phase), tempfile.TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp), asset, phase)

    def exercise(self, root, asset, phase):
        code = subprocess.run([sys.executable, '-IB', str(Path(__file__).resolve()),
                               '--child', asset, phase], cwd=root, timeout=20).returncode
        self.assertEqual(code, 37)
        path = root/f'{asset}.sqlite'
        remote = root/f'{asset}-venue.sqlite'
        before = 2 if phase == 'remaining' else 0
        after = 2 if phase == 'partial' else 5
        with Book(path, asset) as book, closing(Venue(remote, asset).db) as db:
            self.assertEqual(book.account.position, before)
            self.assertEqual(book.account.reserved, self.reserve(asset, 5-before))
            self.assertEqual(db.execute('SELECT position FROM balance').fetchone()[0], after)
            self.assertEqual(book.account.remote_cursor, 1+int(before > 0))
        first = recover(root, now=180)[asset]
        self.assertEqual(recover(root, now=180)[asset], first)
        self.verify(root, asset, first, after, 2 if before else 1)
        if phase == 'partial':
            venue = Venue(remote, asset)
            with closing(venue.db):
                venue.trade(tick(240, 5))
            final = recover(root, now=240)[asset]
            self.assertEqual(recover(root, now=240)[asset], final)
            self.verify(root, asset, final, 5, 2)

    @staticmethod
    def reserve(asset, remaining):
        return (D(101)*remaining/(3 if asset == 'perp' else 1)).quantize(D('.01'))

    def verify(self, root, asset, expected, qty, fills):
        venue = Venue(root/f'{asset}-venue.sqlite', asset)
        with closing(venue.db), Book(root/f'{asset}.sqlite', asset) as book:
            stamp = venue.db.execute('SELECT time FROM clock').fetchone()[0]
            venue.trade(tick(stamp, 5))
            book.resume(venue, stamp)
            account = book.account
            self.assertEqual(account.snapshot(), expected)
            self.assertEqual(account.position, qty)
            self.assertEqual(account.count, 1)
            self.assertEqual(account.reserved, self.reserve(asset, 5-qty))
            self.assertEqual(account.fees, D('.05')*qty)
            self.assertEqual(account.nav, D(10000)-D('.15')*qty)
            self.assertEqual(account.cash, D(10000)-qty*D('100.15' if asset=='stock' else '.05'))
            self.assertEqual(account.available, (account.cash if asset=='stock' else account.nav)
                             - account.margin - account.reserved)
            position, cash, basis = venue.db.execute('SELECT position,cash,basis FROM balance').fetchone()
            self.assertEqual((position,D(cash),D(basis)), (qty,account.cash,account.basis))
            self.assertEqual(venue.db.execute('SELECT count(*) FROM orders').fetchone()[0], 1)
            self.assertEqual(bool(account.pending), qty < 5)
            self.assertEqual(account.remote_cursor, 1+fills)
            local = [json.loads(row[0])['fid'] for row in book.db.execute(
                "SELECT body FROM events WHERE json_extract(body,'$.kind')='fill' ORDER BY seq")]
            remote = [e['fid'] for e in venue.facts(0) if e['kind']=='fill']
            self.assertEqual(local, remote)
            self.assertEqual(len(set(remote)), fills)
            self.assertEqual(len(local), fills)
            for db in (book.db, venue.db):
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--child']:
        child(Path.cwd(), *sys.argv[2:])
    else:
        unittest.main()
