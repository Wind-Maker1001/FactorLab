import json
import sqlite3
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import Journal
from fl2.ledger import Pool
from account_cut import compare


class AccountCut(TestCase):
    def test_sale(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        scope = dict(venue='alpaca', environment='paper', account='fixture')
        image = dict(scope, complete=True, account_lifetime=True, challenge='capture', account_cut='cut',
                     through=5, cash_basis='stock_cash', cash='899.85', positions={'X': 1}, open_orders={},
                     acceptances={'buy': dict(remote='b', symbol='X'), 'sell': dict(remote='s', symbol='X')},
                     executions={'f1': dict(oid='buy', remote='b', symbol='X', qty=2, price='100', fee='0.10',
                                            executed_at=60, settle_at=None, allocation_seq=1),
                                 'f2': dict(oid='sell', remote='s', symbol='X', qty=-1, price='100', fee='0.05',
                                            executed_at=120, settle_at=86400, allocation_seq=1)})
        def read(**changes):
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            result = compare(root, dict(image, **changes), challenge='capture', account_cut='cut')
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})
            self.assertFalse(result['trading_authorized'])
            return result

        def journal():
            return Journal(root / 'stock-pool.sqlite', Pool('stock', '1000'))

        with closing(sqlite3.connect(root / 'stock-market.sqlite')) as market:
            market.executescript('''CREATE TABLE simulation(asset,id); INSERT INTO simulation VALUES('stock','local');
                CREATE TABLE reports(seq INTEGER PRIMARY KEY, body TEXT);
                CREATE TABLE outstanding_fills(oid TEXT, fid TEXT, body TEXT, PRIMARY KEY(oid,fid));''')
            def report(j, n, **e):
                e.update(symbol='X', delivery=n)
                with market:
                    market.execute('INSERT INTO reports VALUES(?,?)', (n, json.dumps(e)))
                j.append(dict(e, seq=n))
            with journal() as j:
                j.append(dict(kind='opening', asset='stock', simulation_id='local', cash='1000', adapter_scope=scope))
                j.append(dict(kind='mark', time=30, symbol='X', price='100'))
                for oid, remote, q, n in [('buy', 'b', 2, 1), ('sell', 's', -2, 3)]:
                    order, _ = j.account.independent('A', 'X', q, D('100'), j.account.available, 'GTC', None, 900, [])
                    j.append(dict(kind='decision', time=n*30, orders={oid: order}))
                    j.append(dict(kind='sending', oid=oid))
                    report(j, n, kind='accept', oid=oid, remote=remote, accepted_at=n*30)
                    if n == 1:
                        report(j, 2, kind='fill', oid='buy', fid='f1', remote='b', qty=2, price='100',
                               fee='0.10', executed_at=60, settle_at=None)
                report(j, 4, kind='terminal', oid='sell', cumulative=1, reason='canceled')
                j.checkpoint()
            waiting = read(through=4)
            self.assertEqual(waiting['status'], 'insufficient')
            self.assertEqual(waiting['pending']['sell']['awaiting_execution_lots'], 1)
            self.assertNotIn('differences', waiting)
            with journal() as j:
                report(j, 5, kind='fill', oid='sell', fid='f2', remote='s', qty=-1, price='100',
                       fee='0.05', executed_at=120, settle_at=86400)
                order, _ = j.account.independent('B', 'Y', 1, D('90'), j.account.available, 'GTC', None, 900, [])
                j.append(dict(kind='decision', time=240, orders={'ready': order}))
            matched = read()
            self.assertEqual(matched['status'], 'matched_stock_facts', matched)
            self.assertEqual([D(matched[k]) for k in ('cash','unsettled','reserved','available')],
                             [D('899.85'), 100, D('90.05'), D('709.80')])
            self.assertEqual(read(cash='709.80')['differences'], ['cash'])
            self.assertEqual(read(executions={})['differences'], ['executions'])
            for change in [dict(executions={'f1': {}}), dict(through=4), dict(account='other'), dict(complete=False), dict(positions=None),
                           dict(account_cut='other'), dict(cash_basis='usdm_wallet'), dict(challenge='other')]:
                self.assertEqual(read(**change)['status'], 'insufficient')
            with journal() as j:
                j.append(dict(kind='mark', symbol='X', time=86400, price='100'))
            self.assertEqual(D(read()['available']), D('809.80'))
