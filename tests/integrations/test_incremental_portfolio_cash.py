"""Snapshot cash remains authoritative across corrections and ownership changes."""
from dataclasses import replace
from decimal import Decimal as D

import pytest

from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioRunner
from factorlab.trading.contracts import OrderIntent, OrderSnapshot, OrderStatus, OrderType, Side
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.state import OrderRecord
from factorlab.trading.storage import dumps
from test_alpaca_portfolio import Adapter, Missing, NOW, create


def setup_store(tmp_path):
    store = PortfolioStore(tmp_path / 'cash.sqlite')
    adapter = Adapter()
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    plan = create(runner)
    intent = OrderIntent(adapter.read_account().market, 'AAPL', Side.BUY, OrderType.LIMIT, D(4), D(10), 'cash-buy')
    snapshot = OrderSnapshot(intent, status=OrderStatus.PARTIALLY_FILLED,
                             cumulative_filled_quantity=D(2), cumulative_fee=D('.25'))
    order = dict(record=OrderRecord(snapshot, NOW, D(10), OrderStatus.PARTIALLY_FILLED),
                 filled_notional=D(20), uncertain=False, attempted=True, reference_price=D(10))
    store.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)', ('cash-buy', plan, dumps(order), 1))
    return store, runner, plan, order


def test_snapshot_cash_corrections_actions_ownership_and_rollback(tmp_path):
    store, runner, plan, order = setup_store(tmp_path)
    owner = 'ALP-E03 TEST'
    assert store.cash_flow('paper', owner) == D('-20.25')
    assert store.cash_flow('paper', owner, reserve=True) == D('-40.25')
    assert store.cash_flow('paper', owner, reserve=True, exclude_id='cash-buy') == D('-20.25')
    # A zero-fill accepted observation can revise cumulative notional.
    from factorlab.trading.contracts import OrderEvent
    event = OrderEvent('cash-buy', None, OrderStatus.PARTIALLY_FILLED, D(2), D(10), NOW,
                       'test', 'correction', cumulative_fee=D('.25'), cumulative_filled_notional=D('19.75'))
    runner.executor._accept(store.plan(plan), order, event)
    assert store.cash_flow('paper', owner) == D('-20')
    # Snapshot fee is also authoritative for imported/reduced order facts.
    order['record'] = replace(order['record'], snapshot=replace(order['record'].snapshot, cumulative_fee=D('.5')))
    store.save_order(order)
    assert store.cash_flow('paper', owner) == D('-20.25')
    action = dict(cash_flow=D('3.125'))
    store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)', ('paper', owner, 'cash-action', dumps(action)))
    assert store.cash_flow('paper', owner) == D('-17.125')
    store.db.execute('INSERT OR REPLACE INTO portfolio_corporate_actions VALUES (?,?,?,?)', ('paper', owner, 'cash-action', dumps(action)))
    assert store.cash_flow('paper', owner) == D('-17.125')
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.db.execute('DELETE FROM portfolio_orders WHERE id=?', ('cash-buy',))
            assert store.cash_flow('paper', owner) == D('3.125')
            raise RuntimeError('rollback')
    assert store.cash_flow('paper', owner) == D('-17.125')
    store.db.execute('UPDATE portfolio_plans SET strategy=? WHERE id=?', ('new-owner', plan))
    assert store.cash_flow('paper', owner) == D('3.125')
    assert store.cash_flow('paper', 'new-owner') == D('-20.25')
    store.db.execute('UPDATE portfolio_corporate_actions SET strategy=?,payload=?', ('new-owner', dumps(dict(cash_flow=D('4.125')))))
    assert store.cash_flow('paper', owner) == 0
    assert store.cash_flow('paper', 'new-owner') == D('-16.125')
    store.db.execute('DELETE FROM portfolio_plans WHERE id=?', (plan,))
    assert store.cash_flow('paper', 'new-owner') == D('4.125')
    store.db.execute('DELETE FROM portfolio_corporate_actions')
    assert store.cash_flow('paper', 'new-owner') == 0
    store.close()


def test_buy_sell_snapshots_match_independent_cash_with_capital(tmp_path):
    store, _, plan, order = setup_store(tmp_path)
    owner = 'ALP-E03 TEST'
    store.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)', ('paper', owner, 'cash-allocation', '100', '75'))
    snapshot = order['record'].snapshot
    sell_intent = replace(snapshot.intent, side=Side.SELL, client_order_id='cash-sell')
    sell_snapshot = replace(snapshot, intent=sell_intent, cumulative_filled_quantity=D(1), cumulative_fee=D('.125'))
    sell = {**order, 'record': replace(order['record'], snapshot=sell_snapshot), 'filled_notional': D('12.125')}
    store.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)', ('cash-sell', plan, dumps(sell), 1))
    assert store.cash('paper', owner, reserve=False) == D('66.75')
    assert store.cash('paper', owner) == D('46.75')
    store.db.execute('DELETE FROM portfolio_orders WHERE id=?', ('cash-sell',))
    assert store.cash('paper', owner, reserve=False) == D('54.75')
    store.close()


@pytest.mark.parametrize('projected', [False, True])
@pytest.mark.parametrize('strict', [False, True])
def test_read_only_cash_rebuilds_corrected_snapshots_without_writes(tmp_path, projected, strict):
    store, _, plan, order = setup_store(tmp_path)
    owner = 'ALP-E03 TEST'
    if projected:
        assert store.cash_flow('paper', owner) == D('-20.25')
    order['filled_notional'] = D('19.75')
    store.save_order(order)
    store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                     ('paper', owner, 'cash-action', dumps(dict(cash_flow=D('3.125')))))
    import sqlite3
    if strict:
        db = sqlite3.connect((tmp_path / 'cash.sqlite').as_uri() + '?mode=ro', uri=True)
    else:
        db = store.db
    db.execute('PRAGMA query_only=ON')
    view = PortfolioStore.read_view(db)
    before = db.total_changes
    assert view.cash_flow('paper', owner, read_only=True) == D('-16.875')
    assert view.cash_flow('paper', owner, reserve=True, read_only=True) == D('-36.875')
    assert view.cash_flow('paper', owner, reserve=True, exclude_id='cash-buy', read_only=True) == D('-16.875')
    assert db.total_changes == before
    if strict:
        db.close()
    store.db.execute('PRAGMA query_only=OFF')
    assert store.cash_flow('paper', owner) == D('-16.875')
    assert store.cash_flow('paper', owner, reserve=True) == D('-36.875')
    store.close()


@pytest.mark.parametrize('phase', ['BEGIN', 'BODY'])
def test_read_view_preserves_original_transaction_failure(tmp_path, phase):
    import sqlite3
    store, _, _, _ = setup_store(tmp_path)
    view = PortfolioStore.read_view(store.db)
    store.db.execute('PRAGMA query_only=ON')
    if phase == 'BEGIN':
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            with view.transaction():
                pytest.fail('read-only BEGIN IMMEDIATE must fail')
    else:
        store.db.execute('PRAGMA query_only=OFF')
        primary = ValueError('original transaction failure')
        with pytest.raises(ValueError) as caught:
            with view.transaction():
                raise primary
        assert caught.value is primary
        assert view.transaction_count == 1
    store.close()


def test_active_orders_vm_work_is_independent_of_closed_history(tmp_path):
    store, _, plan, order = setup_store(tmp_path)
    assert store.cash_flow('paper', 'ALP-E03 TEST') == D('-20.25')
    closed = replace(order['record'].snapshot, status=OrderStatus.FILLED)
    payload = dumps({**order, 'record': replace(order['record'], snapshot=closed)})
    store.db.executemany('INSERT INTO portfolio_orders VALUES (?,?,?,?)',
                         ((f'closed-{index}', plan, payload, 0) for index in range(4000)))
    steps = 0
    def progress():
        nonlocal steps
        steps += 1
        return 0
    store.db.set_progress_handler(progress, 1)
    try:
        active = list(store.active_orders('paper'))
    finally:
        store.db.set_progress_handler(None, 0)
    assert [value['record'].snapshot.intent.client_order_id for _, value in active] == ['cash-buy']
    assert steps < 100
    store.close()


def test_cash_projection_preserves_exact_decimal_corrections(tmp_path):
    from decimal import localcontext
    store, _, _, order = setup_store(tmp_path)
    owner = 'ALP-E03 TEST'
    amount = D('123456789012345678901234567890.123456789')
    order['filled_notional'] = amount
    store.save_order(order)
    with localcontext() as context:
        context.prec = 6
        assert store.cash_flow('paper', owner) == D('-123456789012345678901234567890.373456789')
        order['filled_notional'] = D('0.000000001')
        store.save_order(order)
        assert store.cash_flow('paper', owner) == D('-0.250000001')
        store.db.execute('DELETE FROM portfolio_orders')
        assert store.cash_flow('paper', owner) == 0
    store.close()


def test_concurrent_first_cash_projection_preserves_committed_total(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    store, _, _, _ = setup_store(tmp_path)
    store.close()
    ready = Barrier(2)

    def read_cash():
        local = PortfolioStore(tmp_path / 'cash.sqlite')
        try:
            ready.wait()
            return local.cash_flow('paper', 'ALP-E03 TEST')
        finally:
            local.close()

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(read_cash) for _ in range(2)]
        assert [future.result() for future in futures] == [D('-20.25'), D('-20.25')]
    store = PortfolioStore(tmp_path / 'cash.sqlite')
    try:
        assert store.cash_flow('paper', 'ALP-E03 TEST') == D('-20.25')
        assert store.db.execute('SELECT count(*) FROM portfolio_cash_dirty').fetchone()[0] == 0
    finally:
        store.close()


def test_stable_cash_tick_does_not_decode_or_scan_history(tmp_path, monkeypatch):
    store, _, _, order = setup_store(tmp_path)
    owner = 'ALP-E03 TEST'
    assert store.cash_flow('paper', owner) == D('-20.25')
    store.save_order(order)
    assert store.db.execute('SELECT count(*) FROM portfolio_cash_dirty').fetchone()[0] == 0
    statements = []
    store.db.set_trace_callback(statements.append)
    from factorlab.trading import portfolio_report_projection
    def forbidden(*args, **kwargs):
        raise AssertionError('stable cash tick decoded historical source')
    monkeypatch.setattr(portfolio_report_projection.json, 'loads', forbidden)
    assert store.cash_flow('paper', owner) == D('-20.25')
    assert not any('FROM portfolio_orders' in sql or 'FROM portfolio_corporate_actions' in sql for sql in statements)
    store.db.set_trace_callback(None)
    store.close()
    store = PortfolioStore(tmp_path / 'cash.sqlite')
    assert store.cash_flow('paper', owner) == D('-20.25')
    store.close()
