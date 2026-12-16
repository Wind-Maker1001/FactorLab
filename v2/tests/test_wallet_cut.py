import unittest
import tempfile
from wallet_cut import compare
from pathlib import Path
from decimal import Decimal as D
from contextlib import closing
from unittest.mock import patch
from test_synthetic_orders import Wire
from fl2.execution import Journal
from fl2.exchange import Exchange
from fl2.ledger import Pool


def fixture(folder, posted=1, count=1, conflict=False, unknown=False, tied=False):
    wire = Wire(folder, 'perp', 'ok')
    debit = dict(
        wire.scope,
        asset='USDT',
        symbol='X',
        time=120000,
        position=2,
        id='debit',
        amount='-0.20',
        mark='100000',
        rate='.001',
    )
    credit = dict(debit, time=121000, id='credit', amount='0.20', rate='-.001')
    image = dict(
        wire.opening_snapshot('unused'),
        through=2,
        account_cut='c1',
        cash='9999.70',
        positions={'X': 2},
        funding_income=[debit],
        acceptances={'X-60': dict(symbol='X', remote=17)},
        executions={
            'X-f1': dict(
                oid='X-60',
                remote=17,
                symbol='X',
                qty=2,
                price='100000',
                fee='0.10',
                executed_at=61,
                settle_at=None,
                allocation_seq=1,
            )
        },
    )
    pool = Pool('perp', '10000')
    v = Exchange(folder / 'perp-market.sqlite', pool.market)
    with closing(v.db), Journal(folder / 'perp-pool.sqlite', pool) as j, patch.object(
        wire, 'send', side_effect=AssertionError
    ):
        v.db.execute('CREATE TABLE outstanding_fills(oid TEXT, fid TEXT, body TEXT, PRIMARY KEY(oid,fid))')
        v.db.execute('CREATE TABLE simulation(asset,id)')
        v.db.execute("INSERT INTO simulation VALUES ('perp','pair')")

        def report(n, **event):
            with v.db:
                v.report(delivery=n, **event)
            j.append(dict(event, seq=n, delivery=n))

        def funding(row):
            j.append(
                dict(
                    kind='funding',
                    symbol='X',
                    income=row,
                    positions={'A': '2'},
                    allocations={'A': format(D(row['amount']), '.8f')},
                    amount=str(-D(row['amount'])),
                    fill_ranks={},
                )
            )

        j.append(
            dict(kind='opening', asset='perp', cash='10000', adapter_scope=wire.scope, simulation_id='pair')
        )
        j.append(dict(kind='mark', symbol='X', price='100000', time=60))
        buy, _ = pool.independent('A', 'X', 2, D('100000'), pool.available, 'GTC', None, 900, [])
        j.append(dict(kind='decision', time=60, orders={'X-60': buy}))
        j.append(dict(kind='sending', oid='X-60'))
        report(1, kind='accept', symbol='X', oid='X-60', remote=17, accepted_at=60)
        report(
            2,
            kind='fill',
            symbol='X',
            oid='X-60',
            remote=17,
            fid='X-f1',
            qty=2,
            price='100000',
            fee='0.10',
            executed_at=61,
            settle_at=None,
            allocation_seq=1,
        )
        j.append(dict(kind='mark', symbol='X', price='101000', time=180))
        if tied:
            debit.update(time=61000, exchange_rank=2)
        history = [debit, credit][:count]
        for row in history[:posted]:
            funding(row)
        if conflict:
            j.append(
                dict(
                    kind='funding_notice',
                    symbol='X',
                    income=debit,
                    positions={'B': '2'},
                    allocations={'B': '-0.20000000'},
                    fill_ranks={},
                )
            )
        ready, _ = pool.independent('B', 'X', 1, D('100000'), pool.available, 'GTC', None, 900, [])
        j.append(dict(kind='decision', time=180, orders={'B': ready}))
        if unknown:
            j.append(dict(kind='sending', oid='B'))
        native = dict(
            asset='USDT',
            walletBalance='9999.70',
            marginBalance='10001.70',
            unrealizedProfit='2.00',
            availableBalance='9934.37',
            initialMargin='67.33',
            positionInitialMargin='67.33',
            openOrderInitialMargin='0',
            maintMargin='1',
        )
    image.update(funding_income=history, cash='9999.70' if count == 1 else '9999.90')
    if count != 1:
        native.update(walletBalance='9999.90', marginBalance='10001.90')
    cut = dict(wire.scope, through=2, account_cut='c1')
    return dict(
        image=image,
        proof=dict(
            cut,
            challenge='history',
            complete=True,
            account_lifetime=True,
            authoritative=True,
            payments=history,
        ),
        balances=dict(cut, source_complete=True, account_id='acct', assets=[native]),
    )


class WalletCut(unittest.TestCase):
    def sample(self, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        capture = fixture(folder, **kw)

        def files():
            return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}

        before = files()

        def run():
            result = compare(folder, capture, challenge='unused', funding_challenge='history')
            self.assertFalse(result['trading_authorized'])
            self.assertEqual(files(), before)
            return result

        return capture, run

    def test_balances(self):
        c, run = self.sample()
        r = run()
        self.assertEqual(r['wallet']['status'], 'matched', r)
        self.assertEqual(r['equity']['status'], 'matched')
        self.assertEqual(D(r['local']['reserved']), D('33.39'))
        self.assertEqual(D(r['exchange_available']['exchange_minus_local']), D('33.39'))
        row = c['balances']['assets'][0]
        row.update(availableBalance='0', marginBalance='10000')
        r = run()
        self.assertEqual(r['equity']['status'], 'difference')
        self.assertEqual(r['exchange_available']['value'], '0')
        del row['marginBalance'], row['availableBalance']
        r = run()
        for k in ('equity', 'exchange_available'):
            self.assertEqual(r[k]['status'], 'insufficient')

    def test_history(self):
        for count in (1, 2):
            c, run = self.sample(count=count, posted=0)
            r = run()
            self.assertEqual(r['wallet']['status'], 'unposted', r)
            self.assertEqual(D(r['wallet']['after_unposted']), 0)
            self.assertEqual(len(r['funding']['payments']), count)
        c, run = self.sample(count=2, posted=2)
        r = run()
        self.assertEqual(r['funding']['status'], 'matched', r)
        c['proof']['payments'] = []
        self.assertEqual(run()['funding']['status'], 'insufficient')
        c['image']['funding_income'] = []
        self.assertEqual(run()['funding']['status'], 'insufficient')
        _, run = self.sample(conflict=True)
        r = run()
        self.assertEqual(r['wallet']['status'], 'matched')
        self.assertEqual(r['funding']['status'], 'difference')
        _, run = self.sample(tied=True)
        self.assertEqual(run()['funding']['status'], 'insufficient')

    def test_cut(self):
        for part, key, val in [
            ('proof', 'through', 1),
            ('image', 'account', 'foreign'),
            ('proof', 'challenge', 'other'),
            ('proof', 'account_cut', 'other'),
            ('image', 'executions', {}),
        ]:
            c, run = self.sample()
            c[part][key] = val
            self.assertEqual(run()['wallet']['status'], 'insufficient')
        c, run = self.sample()
        c['balances']['account_id'] = 'other'
        self.assertEqual(run()['equity']['status'], 'insufficient')
        _, run = self.sample(unknown=True)
        r = run()
        self.assertEqual(r['wallet']['status'], 'insufficient')
        self.assertEqual(D(r['local']['reserved']), D('33.39'))
