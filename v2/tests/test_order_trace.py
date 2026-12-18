import sqlite3
import tempfile
from decimal import DefaultContext, Decimal as D, ROUND_DOWN, localcontext
from pathlib import Path
from unittest import TestCase

from fl2.execution import Journal
from fl2.host import _apply
from fl2.ledger import Pool
from order_trace import trace


class Replay(Journal):
    def apply(self, event):
        _apply(self.account, event)


def sealed_trace(folder, asset, ids):
    def files():
        return {p.name: p.read_bytes() for p in folder.iterdir()}

    before = files()
    result = trace(folder, asset, ids)
    assert files() == before
    return result


def buy(root, cp):
    path = root / 'perp-pool.sqlite'
    oid = 'X-60'
    events = [
        dict(kind='opening', cash='100', simulation_id='offline', asset='perp'),
        dict(kind='binding', states={k: dict(version='1') for k in 'AB'}),
        dict(kind='mark', symbol='X', price='10000.1', time=60),
    ]
    with Replay(path, Pool('perp', '100')) as j:
        j.append_many(events)
        o, _ = j.account.independent('A', 'X', 5, D('10000.1'), D('100'), 'GTC', None, 900, [])
        o['owners'] = {'A': 2, 'B': 3}
        other, _ = j.account.independent('B', 'X', 2, D('10000.1'), D('100'), 'GTC', None, 900, [])

    def fill(n, q):
        return dict(kind='fill', oid=oid, symbol='X', qty=q, price='10000.1', fee='0.01', fid=str(n), seq=n)

    steps = [
        (dict(kind='decision', time=60, orders={oid: o, 'other': other, 'peer': other}), 'READY', '16.75'),
        (dict(kind='sending', oid='other', attempt='two'), 'READY', '16.75'),
        (dict(kind='sending', oid=oid, attempt='one'), 'UNKNOWN', '16.75'),
        (dict(kind='accept', oid=oid, remote=1, accepted_at=60, seq=1), 'LIVE', '16.75'),
        (fill(2, 2), 'LIVE', '10.05'),
        (dict(kind='terminal', oid=oid, cumulative=3, seq=3), 'AWAITING_FILLS', '10.05'),
        (fill(4, 1), 'CLOSED', '0'),
    ]
    steps.extend(
        [
            (dict(kind='sending', oid='peer', attempt='three'), 'CLOSED', '0'),
            (dict(kind='accept', oid='peer', remote=2, accepted_at=120, seq=5), 'CLOSED', '0'),
            (dict(fill(6, 2), oid='peer'), 'CLOSED', '0'),
        ]
    )
    for e, state, res in steps:
        with Replay(path, Pool('perp', '100')) as j:
            j.append_many([e])
            if cp:
                j.checkpoint()
        out = sealed_trace(root, 'perp', [oid, 'other', 'peer'])
        assert out['status'] == 'ok', out
        a = out['orders'][oid]
        b = out['orders']['other']
        assert a['status'] == state and D(a['order_reserved']) == D(res)
        assert b['recorded_fee'] is None and b['acceptances'] == []
        assert b['outstanding'] == {'B': 2} and D(b['order_reserved']) == D('6.70')
        if e['kind'] != 'decision':
            assert b['status'] == 'UNKNOWN'
        if state == 'AWAITING_FILLS':
            assert a['awaiting_execution_lots'] == 1 and a['outstanding'] == {'A': 1, 'B': 2}
            assert a['released'] == {'A': 0, 'B': 0}
    assert out['orders']['peer']['filled'] == {'B': 2}
    assert a['filled'] == {'A': 1, 'B': 2} and a['released'] == {'A': 1, 'B': 1}
    assert a['outstanding'] == {'A': 0, 'B': 0}
    missing = sealed_trace(root, 'perp', ['absent'])
    assert missing['orders']['absent'] == {'status': 'insufficient', 'reason': 'missing decision'}
    with sqlite3.connect(path) as db:
        db.execute("UPDATE events SET body=json_remove(body,'$.orders.X-60.reserve') WHERE seq=4")
    db.close()
    incomplete = sealed_trace(root, 'perp', [oid])['orders'][oid]
    assert incomplete['reserve_per_lot'] is None and incomplete['reserved_by_owner'] is None
    with sqlite3.connect(path) as db:
        db.execute("UPDATE events SET body=json_set(body,'$.orders.X-60.reserve','3.35') WHERE seq=4")
        db.execute("DELETE FROM events WHERE json_extract(body,'$.fid')='2'")
    db.close()
    gap = sealed_trace(root, 'perp', [oid, 'other', 'peer'])
    assert gap['status'] == 'insufficient' and 'orders' not in gap, gap


def sell(folder, asset, cp):
    price = '10' if asset == 'stock' else '10000'

    def journal():
        return Replay(folder / (asset + '-pool.sqlite'), Pool(asset, '100'))

    def fill(oid, seq, q, fee):
        e = dict(kind='fill', symbol='X', oid=oid, fid=str(seq), seq=seq, qty=q, price=price, fee=fee)
        if asset == 'stock' and q < 0:
            e['settle_at'] = 86400
        return e

    def plan(pool, oid, t, sign, a, b):
        o = pool._priced('X', {'A': a, 'B': b}, sign, D(price), pool.available, 'GTC', None, 900, exact=True)[
            0
        ]
        return [
            dict(kind='decision', time=t, orders={oid: o}),
            dict(kind='sending', oid=oid, attempt=oid),
            dict(kind='accept', oid=oid, remote=t, seq=1 if sign > 0 else 3, accepted_at=t),
        ]

    with journal() as j:
        j.append_many(
            [
                dict(kind='opening', cash='100', simulation_id='offline', asset=asset),
                dict(kind='binding', states={k: dict(version='1') for k in 'AB'}),
                dict(kind='mark', symbol='X', price=price, time=60),
            ]
        )
        j.append_many(plan(j.account, 'buy', 60, 1, 3, 4))
        j.append(fill('buy', 2, 7, '0'))
        j.append(dict(kind='mark', symbol='X', price=price, time=120))
        j.append_many(plan(j.account, 'sell', 120, -1, 2, 3))
    steps = [
        (dict(kind='cancel_attempt', oid='sell', cancel_id='c1'), 0),
        (dict(kind='cancel_rejected', oid='sell', cancel_id='c1', seq=4), 0),
        (fill('sell', 5, -2, '0.03'), 2),
        (dict(kind='terminal', oid='sell', cumulative=3, seq=6), 2),
        (fill('sell', 7, -1, '0.01'), 3),
    ]
    for e, n in steps:
        with journal() as j:
            j.append(e)
            if cp:
                j.checkpoint()
        report = sealed_trace(folder, asset, ['sell'])
        row = report['orders']['sell']
        with journal() as j:
            p = j.account
            assert j.db.execute('SELECT max(seq) FROM events').fetchone()[0] == report['seq']
            reports = row['disposition_reports']
            assert reports[0]['kind'] == 'cancel_attempt'
            if e['kind'] != 'cancel_attempt':
                assert reports[1]['kind'] == 'cancel_rejected' and reports[1]['cancel_id'] == 'c1'
            if e['kind'] == 'terminal' or n == 3:
                assert reports[-1]['cumulative'] == 3 and 'reason' not in reports[-1]
                assert row['execution'] == 'PARTIAL'
                if n == 3:
                    assert row['closed_by'] == 'fill' and row['closed_seq'] > reports[-1]['seq']
                else:
                    assert 'closed_by' not in row
            assert row['recorded_fee'] == {0: None, 2: '0.03', 3: '0.04'}[n]
            assert row['side'] == 'SELL' and row['original'] == {'A': 2, 'B': 3}
            assert row['status'] == (
                'CLOSED' if n == 3 else 'AWAITING_FILLS' if e['kind'] == 'terminal' else 'LIVE'
            )
            assert ('cancel_id' in p.pending.get('sell', {})) == (e['kind'] == 'cancel_attempt')
            if n != 3:
                assert p.pending['sell']['qty'] == n - 5
            assert D(row['order_reserved']) == p.reserved == D('.01') * (0 if n == 3 else 5 - n)
            fee = {'A': D('.02') if n else D(0), 'B': D('.01') * (n - 1) if n else D(0)}
            assert p.fees == sum(fee.values())
            available = 2 if n == 3 else 1
            for owner, start, sold in [('A', 3, int(n > 0)), ('B', 4, max(0, n - 1))]:
                assert row['filled'][owner] == sold and row['released'][owner] == int(n == 3)
                assert row['original'][owner] == sold + row['released'][owner] + row['outstanding'][owner]
                assert (
                    p.positions['X'][owner] == start - sold
                    and p.flows[owner] == (sold - start) * 10 - fee[owner]
                )
                for q, reason in [(available, None), (available + 1, 'sellable')]:
                    assert (
                        p.independent(owner, 'X', -q, D(price), p.available, 'GTC', None, 900, [])[1]
                        == reason
                    )
            if asset == 'stock':
                assert p.available == 30 - p.fees - p.reserved


class OrderEvidence(TestCase):
    def test_dispositions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ids = ['unsent', 'confirmed_absent', 'canceled', 'expired', 'declined', 'working']
            with Replay(folder / 'stock-pool.sqlite', Pool('stock', '1000')) as j:
                j.append_many([dict(kind='opening', cash='1000', simulation_id='local', asset='stock'),
                               dict(kind='binding', states={'A': dict(version='1')})])
                order, _ = j.account.independent('A', 'X', 2, D('10'), D('1000'), 'GTC', None, 900, [])
                j.append(dict(kind='decision', time=60, orders={oid: order for oid in ids}))
                for oid in ids:
                    if oid != 'unsent':
                        j.append(dict(kind='sending', oid=oid, attempt=oid))
                    if oid in ('canceled', 'expired', 'working'):
                        j.append(dict(kind='accept', oid=oid, remote=oid, accepted_at=60))
                    if oid == 'declined':
                        j.append(dict(kind='not_accepted', oid=oid, proof={'attempt': oid}, observed_ns=70000000000))
                    elif oid == 'working':
                        j.append(dict(kind='cancel_attempt', oid=oid, cancel_id='c'))
                        j.append(dict(kind='cancel_not_accepted', oid=oid, cancel_id='c'))
                    else:
                        j.append(dict(kind='terminal', oid=oid, cumulative=0, reason=oid, ended_at=70))
                j.checkpoint()
            rows = sealed_trace(folder, 'stock', ids)['orders']
            for oid in ids[:4]:
                self.assertEqual(rows[oid]['closed_by'], 'terminal')
                self.assertEqual(rows[oid]['execution'], 'NONE')
                self.assertEqual(rows[oid]['disposition_reports'][0]['reason'], oid)
            self.assertEqual(rows['declined']['closed_by'], 'not_accepted')
            self.assertNotIn('reason', rows['declined']['disposition_reports'][0])
            self.assertEqual(rows['working']['status'], 'LIVE')
            self.assertNotIn('closed_by', rows['working'])
            self.assertEqual(rows['working']['disposition_reports'][-1]['kind'], 'cancel_not_accepted')


    def test_fee_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sell(folder, 'stock', False)
            db = sqlite3.connect(folder / 'stock-pool.sqlite')
            try:
                db.execute("UPDATE events SET body=json_set(body,'$.fee','123456789.12') "
                           "WHERE json_extract(body,'$.fid')='5'")
                db.commit()
            finally:
                db.close()
            defaults = DefaultContext.prec, DefaultContext.rounding
            try:
                DefaultContext.prec, DefaultContext.rounding = 5, ROUND_DOWN
                with localcontext() as caller:
                    caller.prec, caller.rounding = 4, ROUND_DOWN
                    result = sealed_trace(folder, 'stock', ['sell'])
                    self.assertEqual(result['orders']['sell']['recorded_fee'], '123456789.13')
                    self.assertEqual((caller.prec, caller.rounding), (4, ROUND_DOWN))
            finally:
                DefaultContext.prec, DefaultContext.rounding = defaults

    def test_fees_and_acceptances(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sell(folder, 'stock', True)
            rows = sealed_trace(folder, 'stock', ['buy', 'sell'])['orders']
            self.assertEqual(rows['buy']['execution'], 'FULL')
            self.assertEqual(rows['buy']['closed_by'], 'fill')
            self.assertEqual(rows['buy']['disposition_reports'], [])
            self.assertEqual(D(rows['buy']['recorded_fee']), 0)
            self.assertEqual(rows['sell']['recorded_fee'], '0.04')
            self.assertEqual([f['fee'] for f in rows['sell']['fills']], ['0.03', '0.01'])
            self.assertIsNone(rows['sell']['fills'][0]['executed_at'])
            self.assertEqual(rows['sell']['acceptances'][0]['remote'], 120)
            self.assertEqual(rows['sell']['acceptances'][0]['accepted_at'], 120)
            db = sqlite3.connect(folder / 'stock-pool.sqlite')
            try:
                db.execute("UPDATE events SET body=json_remove(body,'$.fee') "
                           "WHERE json_extract(body,'$.fid')='7'")
                db.commit()
            finally:
                db.close()
            result = sealed_trace(folder, 'stock', ['sell'])
            self.assertEqual(result['status'], 'insufficient')
            self.assertNotIn('orders', result)


class OrderTrace(TestCase):
    def test_shared_buys(self):
        for checkpoint in (False, True):
            with self.subTest(checkpoint=checkpoint), tempfile.TemporaryDirectory() as folder:
                buy(Path(folder), checkpoint)

    def test_shared_sells(self):
        for asset in ('stock', 'perp'):
            for checkpoint in (False, True):
                with self.subTest(
                    asset=asset, checkpoint=checkpoint
                ), tempfile.TemporaryDirectory() as folder:
                    sell(Path(folder), asset, checkpoint)
