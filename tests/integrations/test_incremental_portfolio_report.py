"""Lifecycle summaries retain economic totals without materializing prior fills."""
from dataclasses import replace
from decimal import Decimal as D

import pytest

from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioRunner
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import dumps
from test_alpaca_portfolio import Adapter, Missing, NOW, create, inputs


@pytest.mark.parametrize('incremental', [False, True])
def test_mixed_action_timestamp_ties_match_independent_inventory(tmp_path, incremental):
    from datetime import timedelta
    from factorlab.trading.contracts import OrderIntent, OrderSnapshot, OrderEvent, OrderStatus as S, OrderType, Side
    from factorlab.trading.state import OrderRecord
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    store.record_metadata('portfolio-initial-capital:paper', D(100))
    for key, side, quantity in [('buy', Side.BUY, D(10)), ('sell', Side.SELL, D(5))]:
        intent = OrderIntent(adapter.read_account().market, 'AAPL', side, OrderType.LIMIT, quantity, D(10), key)
        record = OrderRecord(OrderSnapshot(intent, status=S.FILLED, cumulative_filled_quantity=quantity), NOW, D(10), S.FILLED)
        payload = dict(record=record, reference_price=D(10), reservation_price=D(10), attempted=True,
                       uncertain=False, filled_notional=quantity * 10)
        store.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)', (key, identity, dumps(payload), 0))
    actions = [dict(id='other-timed', symbol='OTHER', quantity_ratio=D(2), basis_ratio=D(1),
                    cash_flow=D(0), effective_at=NOW - timedelta(hours=1)),
               dict(id='anchored', symbol='AAPL', quantity_ratio=D(2), basis_ratio=D(1),
                    cash_flow=D(0), after_event_id='buy')]
    for action in actions:
        store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                         ('paper', 'ALP-E03 TEST', action['id'], dumps(action)))
    for key, quantity in [('buy', D(10)), ('sell', D(5))]:
        event = OrderEvent(key, None, S.FILLED, quantity, D(10), NOW, 'test', key,
                           cumulative_filled_notional=quantity * 10)
        store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('paper', key, dumps(event)))
        adapter.positions['AAPL'] = D(20) if key == 'buy' else D(10)
        if incremental or key == 'sell':
            compact = runner.executor.report(identity, official_equity=D(100), account=adapter.read_account(), compact=True)
    full = runner.executor.report(identity, official_equity=D(100), account=adapter.read_account(), readonly=True)
    assert compact == replace(full, fills=())
    assert compact.positions[0].owned_quantity == 10
    assert compact.positions[0].owned_cost_basis == 50
    assert compact.realized_pnl == 0
    store.close()


def test_projection_rebuilds_when_fee_accounting_mode_changes(tmp_path):
    from factorlab.trading.contracts import OrderIntent, OrderSnapshot, OrderEvent, OrderStatus as S, OrderType, Side
    from factorlab.trading.state import OrderRecord
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    store.record_metadata('portfolio-initial-capital:paper', D(100))
    intent = OrderIntent(adapter.read_account().market, 'AAPL', Side.BUY, OrderType.LIMIT, D(1), D(10), 'fee-buy')
    record = OrderRecord(OrderSnapshot(intent, status=S.FILLED, cumulative_filled_quantity=D(1),
                                        cumulative_fee=D(1)), NOW, D(10), S.FILLED)
    order = dict(record=record, reference_price=D(10), reservation_price=D(10), attempted=True,
                 uncertain=False, filled_notional=D(10))
    store.db.execute('INSERT INTO portfolio_orders VALUES (?,?,?,?)', ('fee-buy', identity, dumps(order), 0))
    event = OrderEvent('fee-buy', None, S.FILLED, D(1), D(10), NOW, 'test', 'fee-fill',
                       cumulative_fee=D(1), cumulative_filled_notional=D(10))
    store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('paper', 'fee-fill', dumps(event)))
    adapter.positions['AAPL'] = D(1)
    for derivatives in (False, True, False):
        compact = runner.executor.report(identity, official_equity=D(100), account=adapter.read_account(),
                                         compact=True, derivatives=derivatives)
        full = runner.executor.report(identity, official_equity=D(100), account=adapter.read_account(),
                                      readonly=True, derivatives=derivatives)
        assert compact == replace(full, fills=())
        assert compact.positions[0].owned_cost_basis == (10 if derivatives else 11)
        assert compact.realized_pnl == (-1 if derivatives else 0)
    store.close()


def test_compact_equals_lifetime_replay_and_reopens(tmp_path):
    path = tmp_path / 'portfolio.sqlite'
    adapter = Adapter()
    store = PortfolioStore(path)
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.run_once(identity, **inputs())
    assert runner.run_once(identity, **inputs()).phase == 'COMPLETE'
    full = runner.report(identity, full_history=True)
    assert full.fills
    compact = runner.report(identity)
    assert compact == replace(full, fills=())
    statements = []
    store.db.set_trace_callback(statements.append)
    assert runner.report(identity) == compact
    store.db.set_trace_callback(None)
    assert not any('WHERE p.account=' in sql and 'ORDER BY o.rowid' in sql for sql in statements)
    store.close()
    store = PortfolioStore(path)
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    assert runner.report(identity) == compact
    assert runner.report(identity, full_history=True) == full
    store.close()


def test_allocated_compact_report_uses_summary_cash_without_history_replay(tmp_path, monkeypatch):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.run_once(identity, **inputs())
    runner.run_once(identity, **inputs())
    store.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                     ('paper', 'ALP-E03 TEST', 'synthetic-allocation', '100', '100'))
    full = runner.report(identity, full_history=True)
    def forbidden(*args, **kwargs):
        raise AssertionError('compact report replayed lifetime cash')
    monkeypatch.setattr(store, 'cash', forbidden)
    assert runner.report(identity) == replace(full, fills=())
    assert runner.report(identity) == replace(full, fills=())
    store.close()


def test_partial_then_new_confirmation_updates_only_increment(tmp_path):
    from factorlab.trading.contracts import OrderStatus as S
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    adapter.die_after_post = True
    with pytest.raises(SystemExit):
        runner.run_once(identity, **inputs())
    adapter.die_after_post = False
    key = adapter.posts[0].client_order_id
    original = adapter.activities[key][0]
    adapter.activities[key] = [{**original, 'qty': '1', 'price': '10'}]
    adapter.details[key].update(status=S.PARTIALLY_FILLED, filled_quantity=D(1))
    adapter.positions['AAPL'], adapter.cash = D(1), D(90)
    first = runner.report(identity)
    assert first.traded_notional == D(10)
    adapter.activities[key].append({**original, 'id': 'second', 'qty': '1', 'price': '11'})
    adapter.details[key].update(filled_quantity=D(2))
    adapter.positions['AAPL'], adapter.cash = D(2), D(79)
    second = runner.report(identity)
    assert second.traded_notional == D(21)
    assert second == replace(runner.report(identity, full_history=True), fills=())
    assert runner.report(identity) == second
    store.close()


def test_delayed_fill_before_applied_timed_split_rebuilds(tmp_path):
    from datetime import timedelta
    from factorlab.trading.contracts import OrderStatus as S
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    adapter.die_after_post = True
    with pytest.raises(SystemExit):
        runner.run_once(identity, **inputs())
    adapter.die_after_post = False
    key = adapter.posts[0].client_order_id
    original = adapter.activities[key][0]
    adapter.activities[key] = [{**original, 'qty': '1', 'price': '10'}]
    adapter.details[key].update(status=S.PARTIALLY_FILLED, filled_quantity=D(1))
    adapter.positions['AAPL'], adapter.cash = D(1), D(90)
    runner.report(identity)
    action = dict(id='timed-split', symbol='AAPL', quantity_ratio=D(2),
                  basis_ratio=D(1), cash_flow=D(0), effective_at=NOW + timedelta(hours=1))
    store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                     ('paper', 'ALP-E03 TEST', action['id'], dumps(action)))
    adapter.positions['AAPL'] = D(2)
    runner.report(identity)
    adapter.activities[key].append({**original, 'id': 'delayed', 'qty': '1', 'price': '11'})
    adapter.details[key].update(filled_quantity=D(2))
    adapter.positions['AAPL'], adapter.cash = D(4), D(79)
    compact = runner.report(identity)
    assert compact == replace(runner.report(identity, full_history=True), fills=())
    assert compact.positions[0].owned_quantity == D(4)
    store.close()


def test_original_recovery_indexes_closed_orders_and_replays_late_canceled_fill(tmp_path, monkeypatch):
    from factorlab.integrations.alpaca import AlpacaStore
    from factorlab.trading.contracts import OrderStatus as S
    from test_alpaca_execution import order as official_order
    adapter = Adapter()
    source = AlpacaStore(tmp_path / 'alpaca.sqlite')
    adapter.store.activity_changes = source.activity_changes
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    adapter.die_after_post = True
    with pytest.raises(SystemExit):
        runner.run_once(identity, **inputs())
    adapter.die_after_post = False
    intent = adapter.posts[0]
    key = intent.client_order_id
    activity = adapter.activities[key][0]
    adapter.activities[key] = [{**activity, 'qty': '1', 'price': '10'}]
    adapter.details[key].update(status=S.CANCELED, filled_quantity=D(1))
    adapter.positions['AAPL'], adapter.cash = D(1), D(90)
    row = official_order(key, qty=str(intent.quantity), filled='1', average='10', status='canceled')
    row['id'] = activity['order_id']
    source.admit(intent, intent.limit_price)
    source.save_order(key, row)
    source.activity(adapter.activities[key][0])
    first = runner.report(identity)
    assert first.traded_notional == D(10)
    def forbidden(*args, **kwargs):
        raise AssertionError('original recovery enumerated historical plan orders')
    monkeypatch.setattr(store, 'orders', forbidden)
    assert runner.report(identity) == first
    new_fill = {**activity, 'id': 'late-canceled', 'qty': '1', 'price': '11'}
    adapter.activities[key].append(new_fill)
    adapter.details[key].update(filled_quantity=D(2))
    adapter.positions['AAPL'], adapter.cash = D(2), D(79)
    source.activity(new_fill)
    commit = runner.bridge.commit_recovery
    def interrupted(checkpoint):
        commit(checkpoint)
        raise KeyboardInterrupt('injected before portfolio commit')
    monkeypatch.setattr(runner.bridge, 'commit_recovery', interrupted)
    with pytest.raises(KeyboardInterrupt):
        runner.report(identity)
    assert store.portfolio_order(key)['filled_notional'] == D(10)
    monkeypatch.setattr(runner.bridge, 'commit_recovery', commit)
    second = runner.report(identity)
    assert second.traded_notional == D(21)
    assert second.positions[0].owned_quantity == D(2)
    assert runner.report(identity) == second
    source.close()
    store.close()


def test_projection_transaction_rollback_does_not_skip_confirmations(tmp_path):
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    adapter = Adapter()
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.run_once(identity, **inputs())
    full = runner.report(identity, full_history=True)
    from factorlab.trading.portfolio_report_projection import lifecycle_report
    request = store.plan(identity)['request']
    with pytest.raises(KeyboardInterrupt):
        with store.transaction():
            lifecycle_report(store, request=request, starting_inventory={}, account=adapter.read_account(),
                             official_equity=D(100), adjustments=(), initial_capital=D(100))
            raise KeyboardInterrupt('injected between projection and outer commit')
    assert runner.report(identity) == replace(full, fills=())
    store.close()


def test_new_corporate_action_rebuilds_then_returns_to_incremental(tmp_path):
    adapter = Adapter()
    store = PortfolioStore(tmp_path / 'portfolio.sqlite')
    runner = AlpacaPortfolioRunner(adapter, store, order_not_found=Missing, clock=lambda: NOW)
    identity = create(runner)
    runner.run_once(identity, **inputs())
    before = runner.report(identity)
    event = store.db.execute('SELECT event FROM portfolio_confirmations ORDER BY rowid DESC LIMIT 1').fetchone()[0]
    action = dict(id='synthetic-split', symbol='AAPL', quantity_ratio=D(2), basis_ratio=D(1), cash_flow=D(0), after_event_id=event)
    store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                     ('paper', 'ALP-E03 TEST', action['id'], dumps(action)))
    adapter.positions['AAPL'] *= 2
    full = runner.report(identity, full_history=True)
    assert runner.report(identity) == replace(full, fills=())
    assert runner.report(identity) == replace(full, fills=())
    assert full.positions[0].owned_cost_basis == before.positions[0].owned_cost_basis
    store.close()
