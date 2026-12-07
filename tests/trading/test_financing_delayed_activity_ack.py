"""Observation-only ACKs must not rewind economically ordered execution replay."""
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.financing import FinancingLifecycle
from factorlab.trading.contracts import OrderEvent, OrderExecution, OrderStatus, Side
from factorlab.trading.storage import dumps
from test_financing_lifecycle import Adapter, START, account, config, store


@pytest.mark.parametrize('ack_quantity', [D(0), D(5)])
@pytest.mark.parametrize('ack_notional', [None, 'explicit'])
def test_observation_only_ack_precedes_delayed_execution_confirmation(
        store, monkeypatch, ack_quantity, ack_notional):
    cash, holdings, orders = [D('-1000')], [{}], []
    monkeypatch.setattr(store, 'cash', lambda *_, **__: cash[0])
    monkeypatch.setattr(store, 'holdings', lambda *_: holdings[0])
    monkeypatch.setattr(store, 'account_orders', lambda *_: orders)
    intent = SimpleNamespace(client_order_id='order', instrument_id='AAPL', side=Side.BUY)
    initial = SimpleNamespace(intent=intent, cumulative_filled_quantity=ack_quantity, cumulative_fee=D(0))
    if ack_quantity:
        holdings[0] = {'AAPL': ack_quantity}
        orders.append(('A', {'record': SimpleNamespace(snapshot=initial), 'filled_notional': ack_quantity * D(100)}))
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    quantity = ack_quantity + D(10)
    cash[0], holdings[0] = D('-2000'), {'AAPL': quantity}
    final = SimpleNamespace(intent=intent, cumulative_filled_quantity=quantity, cumulative_fee=D(0))
    orders[:] = [('A', {'record': SimpleNamespace(snapshot=final), 'filled_notional': quantity * D(100)})]
    ack = OrderEvent('order', 'official-order', OrderStatus.SUBMITTED, ack_quantity, None,
        START + timedelta(hours=7), 'BROKER', 'ack',
        cumulative_filled_notional=ack_quantity * D(100) if ack_notional else None)
    activities = (() if not ack_quantity else (
        OrderExecution('baseline', ack_quantity, ack_quantity * D(100), START - timedelta(hours=1)),))
    activities += (OrderExecution('night', D(10), D(1000), START + timedelta(hours=6)),)
    fill = OrderEvent('order', 'official-order', OrderStatus.FILLED, quantity, D(100),
        START + timedelta(hours=23), 'BROKER', 'delayed-fill',
        cumulative_filled_notional=quantity * D(100), execution_activities=activities)
    for event in (ack, fill):
        store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)',
                         ('account', event.event_id, dumps(event)))
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert not result['pending_intervals']
    assert [charge['amount'] for charge in result['simulated']] == [D('.25'), D('1.50')]
    assert not FinancingLifecycle(store, Adapter(), 'account', config()).tick(
        account(), START + timedelta(days=1))['simulated']


@pytest.mark.parametrize('fee_only_confirmation', [False, True])
def test_delayed_partial_fee_does_not_rewind_later_economic_fill(store, monkeypatch, fee_only_confirmation):
    configuration = config()
    configuration['funding'].update(annual_rate='2.19', settlement_quantum='0.001')
    cash, holdings, orders = [D('-1000')], [{}], []
    monkeypatch.setattr(store, 'cash', lambda *_, **__: cash[0])
    monkeypatch.setattr(store, 'holdings', lambda *_: holdings[0])
    monkeypatch.setattr(store, 'account_orders', lambda *_: orders)
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', configuration)
    lifecycle.tick(account(), START)
    cash[0], holdings[0] = D('-2001'), {'AAPL': D(10)}
    intent = SimpleNamespace(client_order_id='order', instrument_id='AAPL', side=Side.BUY)
    snapshot = SimpleNamespace(intent=intent, cumulative_filled_quantity=D(10), cumulative_fee=D(1))
    orders.append(('A', {'record': SimpleNamespace(snapshot=snapshot), 'filled_notional': D(1000)}))
    first = OrderExecution('night', D(5), D(500), START + timedelta(hours=6))
    second = OrderExecution('day', D(5), D(500), START + timedelta(hours=18))
    events = []
    if fee_only_confirmation:
        events.append(OrderEvent('order', 'official-order', OrderStatus.PARTIALLY_FILLED, D(5), D(100),
            START + timedelta(hours=19), 'BROKER', 'partial-no-fee', cumulative_filled_notional=D(500),
            execution_activities=(first,)))
    events.append(OrderEvent('order', 'official-order', OrderStatus.PARTIALLY_FILLED, D(5), D(100),
        START + timedelta(hours=20), 'BROKER', 'partial-fee', cumulative_fee=D(1),
        cumulative_filled_notional=D(500), execution_activities=() if fee_only_confirmation else (first,)))
    events.append(OrderEvent('order', 'official-order', OrderStatus.FILLED, D(10), D(100),
        START + timedelta(hours=23), 'BROKER', 'final', cumulative_fee=D(1),
        cumulative_filled_notional=D(1000), execution_activities=(first, second)))
    for event in events:
        store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)',
                         ('account', event.event_id, dumps(event)))
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert not result['pending_intervals']
    assert sum((charge['amount'] for charge in result['simulated']), D(0)) == D('9.001')
    assert [charge['evidence']['accrual']['principal'] for charge in result['simulated']] == [
        D(1000), D(1500), D(2000), D(2001)]
    assert not FinancingLifecycle(store, Adapter(), 'account', configuration).tick(
        account(), START + timedelta(days=1))['simulated']
