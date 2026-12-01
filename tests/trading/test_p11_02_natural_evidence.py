"""Read-only financial evidence must use net capital and preserve journal identities."""
from contextlib import closing
from decimal import Decimal as D
import importlib.util
from pathlib import Path
import sqlite3

import pytest

from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import dumps

spec = importlib.util.spec_from_file_location('natural_evidence',
    Path(__file__).resolve().parents[2] / 'tools/p11_02_natural_evidence.py')
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


def test_net_capital_read_only_and_redacted(tmp_path):
    path = tmp_path / 'portfolio.sqlite3'
    with closing(PortfolioStore(path)) as store:
        store.db.execute('INSERT INTO portfolio_allocations VALUES(?,?,?,?,?)',
                         ('private-account', 'V69', 'original', '99900', '99900'))
        store.db.execute('INSERT INTO capital_balances VALUES(?,?,?,?,?,?)',
                         ('private-account', 'V69', '-20', '80', '100', 0))
        store.db.execute('INSERT INTO portfolio_claims VALUES(?,?,?,?,?,?)',
                         ('private-account', 'TQQQ', 'V69', '0', '0', '0'))
        store.db.commit()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        row, = evidence.capital_state(db)
        assert row['allocated_capital'] == '99880'
        assert row['cash'] == '99880'
        assert row['capital_in'] == '80'
        assert row['capital_out'] == '100'
        assert row['buy_reserved'] == '0'
        assert row['holdings'] == {'TQQQ': '0'}
        exported = evidence.table_rows(db, 'portfolio_allocations')
        assert 'private-account' not in str(exported)
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            db.execute('DELETE FROM portfolio_allocations')


def test_pending_buy_reservation_survives_read_only_export(tmp_path):
    from test_dynamic_capital import funded, open_executor
    from test_portfolio_execution import NOW, run

    path = tmp_path / 'capital.sqlite3'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        executor = open_executor(store)
        executor.adapter.mode = 'pending'
        identity = executor.create(account_id='paper', strategy_id='A', strategy_version='1',
            trading_session='2026-11-24', rebalance_id='natural-evidence-fixture',
            weights={}, owned_symbols=('AAPL',), quantity_deltas={'AAPL': D(2)}, now=NOW)
        run(executor, identity)
        run(executor, identity)
        original_id, = [intent.client_order_id for intent in executor.adapter.posts]
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = next(row for row in evidence.capital_state(db) if row['strategy'] == 'A')
        assert D(row['cash']) == 400
        assert D(row['buy_reserved']) == 20
        assert D(row['cash_after_buy_reservations']) == 380
        assert row['orders'][0]['record']['snapshot']['intent']['client_order_id'] == original_id
        assert D(row['orders'][0]['record']['snapshot']['cumulative_filled_quantity']) == 0


def test_typed_journal_payload_is_decoded_before_redaction():
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE receipts(payload TEXT)')
        db.execute('INSERT INTO receipts VALUES(?)', (dumps({
            'request': {'account_id': 'private-account', 'quantity': D('1.25')},
            'client_order_id': 'original-order'}),))
        row, = evidence.table_rows(db, 'receipts')
        assert row == {'payload': {'request': {'quantity': '1.25'},
                                  'client_order_id': 'original-order'}}


def test_nested_binding_redaction_keeps_model_and_order_identity():
    value = {'binding': {'account_id': 'secret', 'model_id': 'frozen-model'},
             'orders': [{'account': 'secret', 'client_order_id': 'original-order'}]}
    assert evidence.redact(value) == {'binding': {'model_id': 'frozen-model'},
        'orders': [{'client_order_id': 'original-order'}]}
