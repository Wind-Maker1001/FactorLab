from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D
import pytest

from factorlab.strategies.adaptive_grid_v2 import AdaptiveGridV2
from factorlab.trading import OrderStatus
from test_demo_adaptive_grid_v2 import fixture, roundtrip


def strategy_event(kind):
    original, event = fixture(kind)
    strategy = AdaptiveGridV2(original.deployment, asdict(original.spec), lifecycle=True)
    event['context']['grid_exits'] = {'NVDAUSDT': dict(
        book=dict(bidPrice=D('130'), askPrice=D('130.01')),
        filters={'PRICE_FILTER': dict(tickSize='.01', minPrice='.01', maxPrice='20000'),
                 'LOT_SIZE': dict(stepSize='.01', minQty='.01', maxQty='6000'),
                 'MIN_NOTIONAL': dict(notional='5')},
        max_quantity=D('.04'), max_notional=D(7))}
    return strategy, event


def bar(event, price):
    event = roundtrip(event)
    event['data_type'] = 'closed_bar'
    event['event_time'] += timedelta(hours=1)
    event['event_id'] += '-next'
    value = event['symbols']['NVDAUSDT']['observations']['closed_bar']['payload']
    value.update(opened_at=value['opened_at']+timedelta(hours=1),
                 closed_at=value['closed_at']+timedelta(hours=1),
                 open=D(price), high=D(price), low=D(price), close=D(price))
    return event


def confirmation(event, order, status, quantity, inventory, *, notional=None):
    event = roundtrip(event)
    event['data_type'] = 'order_event'
    event['event_id'] = order.client_order_id + ':' + status.value + ':' + str(quantity)
    event['context']['execution']['native_to_client'][order.client_order_id] = order.client_order_id
    filled = order.limit_price * quantity if notional is None else notional
    previous = event['symbols']['NVDAUSDT']['observations'].get('order_event')
    previous_notional = (previous['payload']['cumulative_filled_notional']
        if previous is not None and previous['payload']['client_order_id'] == order.client_order_id else D(0))
    account = event['context']['grid_accounts']['NVDAUSDT']
    turnover = account['turnover'] + filled - previous_notional
    basis = account['committed'] * inventory / account['inventory'] if account['inventory'] else inventory*order.limit_price
    event['symbols']['NVDAUSDT']['observations']['order_event'] = dict(
        observed_at=event['event_time'], effective_at=event['event_time'], source='OFFICIAL_DEMO',
        payload=dict(client_order_id=order.client_order_id, exchange_order_id='official',
            status=status, cumulative_filled_quantity=quantity,
            fill_price=order.limit_price if quantity else None, event_time=event['event_time'],
            source='OFFICIAL_DEMO', event_id=event['event_id'], cumulative_fee=D(0),
            cumulative_filled_notional=filled))
    account.update(inventory=inventory, available=D(7)-basis, committed=basis, turnover=turnover)
    return event


@pytest.mark.parametrize('kind', ['funding', 'volatility'])
def test_flat_breakout_rotates_only_on_next_bar_with_new_order_identity(kind):
    strategy, event = strategy_event(kind)
    first = strategy.decide(event, {})
    broken = bar(event, '130')
    closed = strategy.decide(broken, roundtrip(first.state))
    assert not closed.orders
    assert closed.state['cycle']['reason'] == 'WAITING_NEXT_BAR_ROTATION'
    next_bar = bar(broken, '130')
    restored = AdaptiveGridV2(strategy.deployment, asdict(strategy.spec), lifecycle=True)
    rotated = restored.decide(next_bar, roundtrip(closed.state))
    assert rotated.state['cycle']['generation'] == 1
    assert rotated.orders
    assert not {o.client_order_id for o in rotated.orders} & {o.client_order_id for o in first.orders}
    assert restored.decide(roundtrip(next_bar), roundtrip(closed.state)) == rotated


@pytest.mark.parametrize('kind', ['funding', 'volatility'])
def test_breakout_with_inventory_proposes_one_original_reduce_only_exit(kind):
    strategy, event = strategy_event(kind)
    first = strategy.decide(event, {})
    entry = first.orders[0]
    submitted = confirmation(event, entry, OrderStatus.SUBMITTED, D(0), D(0))
    accepted = strategy.decide(submitted, roundtrip(first.state))
    filled = confirmation(submitted, entry, OrderStatus.FILLED, entry.quantity, entry.quantity)
    holding = strategy.decide(filled, roundtrip(accepted.state))
    broken = bar(filled, '130')
    exit_decision = strategy.decide(broken, roundtrip(holding.state))
    assert len(exit_decision.orders) == 1
    exit_order = exit_decision.orders[0]
    assert exit_order.reduce_only and exit_order.quantity == entry.quantity
    assert exit_order.limit_price == D(130)
    assert exit_decision.state['cycle']['generation'] == 0
    assert exit_decision.state['cycle']['exit_attempts'] == 1
    submitted_exit = confirmation(broken, exit_order, OrderStatus.SUBMITTED, D(0), entry.quantity)
    working = strategy.decide(submitted_exit, roundtrip(exit_decision.state))
    assert not working.orders
    assert working.state['cycle']['generation'] == 0
    assert working.state['cycle']['exit_attempts'] == 1
    partial = confirmation(submitted_exit, exit_order, OrderStatus.PARTIALLY_FILLED,
        exit_order.quantity / 2, entry.quantity / 2)
    reducing = strategy.decide(partial, roundtrip(working.state))
    assert not reducing.orders
    assert reducing.state['cycle']['generation'] == 0
    completed = confirmation(partial, exit_order, OrderStatus.FILLED, exit_order.quantity, D(0))
    flat = strategy.decide(completed, roundtrip(reducing.state))
    assert not flat.orders
    assert flat.state['cycle']['reason'] == 'WAITING_NEXT_BAR_ROTATION'
    restarted = AdaptiveGridV2(strategy.deployment, asdict(strategy.spec), lifecycle=True)
    rotated = restarted.decide(bar(completed, '130'), roundtrip(flat.state))
    assert rotated.state['cycle']['generation'] == 1
    assert restarted.decide(completed, roundtrip(rotated.state)).state == roundtrip(rotated.state)


@pytest.mark.parametrize('kind', ['funding', 'volatility'])
def test_working_exit_waits_for_original_cancellation_before_repricing(kind):
    strategy, event = strategy_event(kind)
    first = strategy.decide(event, {})
    entry = first.orders[0]
    submitted = confirmation(event, entry, OrderStatus.SUBMITTED, D(0), D(0))
    accepted = strategy.decide(submitted, roundtrip(first.state))
    filled = confirmation(submitted, entry, OrderStatus.FILLED, entry.quantity, entry.quantity)
    holding = strategy.decide(filled, roundtrip(accepted.state))
    broken = bar(filled, '130')
    exiting = strategy.decide(broken, roundtrip(holding.state))
    order = exiting.orders[0]
    submitted_exit = confirmation(broken, order, OrderStatus.SUBMITTED, D(0), entry.quantity)
    working = strategy.decide(submitted_exit, roundtrip(exiting.state))
    next_bar = bar(submitted_exit, '130')
    cancel = strategy.decide(next_bar, roundtrip(working.state))
    assert not cancel.orders
    assert cancel.cancellations == ({'symbol':'NVDAUSDT', 'client_order_id':order.client_order_id},)
    assert cancel.state['cycle']['exit_attempts'] == 1
    cancelled = confirmation(next_bar, order, OrderStatus.CANCELED, D(0), entry.quantity)
    repriced = strategy.decide(cancelled, roundtrip(cancel.state))
    assert len(repriced.orders) == 1
    assert repriced.orders[0].reduce_only
    assert repriced.orders[0].quantity == entry.quantity
    assert repriced.orders[0].client_order_id != order.client_order_id
    assert repriced.state['cycle']['exit_attempts'] == 2


@pytest.mark.parametrize('rotation_close,blocked', [('150', True), ('100', False)])
def test_rotation_prices_current_completed_bar_before_buy_gate(rotation_close, blocked):
    import json
    from factorlab.trading.storage import decode

    original, event = strategy_event('volatility')
    deployment = dict(original.deployment, warmup_closes=[100.0] * 100,
        rules=dict(original.deployment['rules'], quantity_unit=D('.04') if blocked else D('.06')))
    strategy = AdaptiveGridV2(deployment, asdict(original.spec), lifecycle=True)
    broken = bar(event, '100')
    closed = strategy.decide(broken, {})
    assert closed.state['cycle']['reason'] == 'WAITING_NEXT_BAR_ROTATION'
    rotation = bar(broken, rotation_close)
    restored = AdaptiveGridV2(deployment, asdict(strategy.spec), lifecycle=True)
    rotated = restored.decide(rotation, roundtrip(closed.state))
    grid = restored._engine(rotation, 1, decode(json.loads(rotated.state['cycle']['deployment'])))
    grid.restore_decision_checkpoint(decode(json.loads(rotated.state['grid'])))
    assert rotated.state['cycle']['generation'] == 1
    assert grid.close_history[-1] == float(rotation_close)
    assert grid.close_history.count(float(rotation_close)) == (1 if blocked else len(grid.close_history))
    assert len(grid.close_history) == max(grid.vol_policy.vol_window_hours + 2, 10)
    assert grid._is_extreme_vol(grid.current_vol_1h) is blocked
    assert bool(rotated.orders) is not blocked
    for order in rotated.orders:
        assert D(5) <= order.quantity * order.limit_price <= D(7)
    assert restored.decide(rotation, roundtrip(closed.state)) == rotated


def test_consecutive_rotations_restore_each_close_once_and_ignore_old_confirmation():
    import json
    from factorlab.trading.storage import decode

    strategy, event = strategy_event('volatility')
    first = strategy.decide(event, {})
    old_order = first.orders[0]
    current = bar(event, '100')
    decision = strategy.decide(current, roundtrip(first.state))
    expected = [132.89] * max(strategy.deployment['vol_policy']['vol_window_hours'] + 2, 10) + [100.0]
    for price, generation in [('150', 1), ('200', 1), ('250', 2), ('300', 2), ('350', 3)]:
        current = bar(current, price)
        restored = AdaptiveGridV2(strategy.deployment, asdict(strategy.spec), lifecycle=True)
        decision = restored.decide(current, roundtrip(decision.state))
        native = restored._engine(current, generation,
            decode(json.loads(decision.state['cycle']['deployment'])))
        native.restore_decision_checkpoint(decode(json.loads(decision.state['grid'])))
        expected.append(float(price))
        limit = (max(native.vol_policy.vol_window_hours + 2, 10)
            if price in {'150', '250', '350'} else native.vol_policy.vol_window_hours + 8)
        expected = expected[-limit:]
        assert decision.state['cycle']['generation'] == generation
        assert native.close_history == expected
        assert not decision.orders
        old = confirmation(current, old_order, OrderStatus.SUBMITTED, D(0), D(0))
        unchanged = restored.decide(old, roundtrip(decision.state))
        assert unchanged.state == roundtrip(decision.state)


def test_lifecycle_configuration_cannot_restore_a_non_lifecycle_checkpoint():
    original, event = fixture('volatility')
    first = original.decide(event, {})
    upgraded = AdaptiveGridV2(original.deployment, asdict(original.spec), lifecycle=True)
    with pytest.raises(ValueError, match='checkpoint binding changed'):
        upgraded.decide(event, first.state)
