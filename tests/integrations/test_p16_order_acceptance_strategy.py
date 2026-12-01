"""The Demo acceptance package never repeats writes on observation replay."""
import importlib.util
from pathlib import Path
from decimal import Decimal as D

from factorlab.trading import OrderType, Side


loader = importlib.util.spec_from_file_location('p16_acceptance', Path(__file__).parents[2]/'tools/p16_order_acceptance_strategy.py')
module = importlib.util.module_from_spec(loader)
loader.loader.exec_module(module)


def strategy():
    return module.Acceptance('demo', 'validation', 'NVDAUSDT', '.04', '7', '5', '.01', '.01')


def event(state=None, status=None, filled='0'):
    observations = {'closed_bar': {'payload': {'close': D(158)}}}
    mapping = {}
    if status:
        mapping[state['native']] = 'exchange-client'
        observations['order_event'] = {'payload': dict(client_order_id='exchange-client',
            status=status, cumulative_filled_quantity=D(filled))}
    return dict(data_type='order_event' if status else 'closed_bar',
        symbols={'NVDAUSDT': {'observations': observations}},
        context={'execution': {'native_to_client': mapping}, 'grid_accounts': {'NVDAUSDT': {'inventory': D(0)}}})


def test_market_open_close_then_real_limit_cancel_state_machine():
    s = strategy()
    opening = s.decide(event(), {})
    assert opening.orders[0].order_type is OrderType.MARKET
    assert opening.orders[0].side is Side.BUY
    assert opening.orders[0].limit_price is None
    assert not s.decide(event(), opening.state).orders
    closing = s.decide(event(opening.state, 'FILLED', '.04'), opening.state)
    assert closing.orders[0].side is Side.SELL and closing.orders[0].reduce_only
    waiting = s.decide(event(closing.state, 'FILLED', '.04'), closing.state)
    resting = s.decide(event(), waiting.state)
    assert resting.orders[0].order_type is OrderType.LIMIT
    cancellation = s.decide(event(resting.state, 'NEW'), resting.state)
    assert cancellation.cancellations == ({'symbol': 'NVDAUSDT', 'client_order_id': 'exchange-client'},)
    assert not s.decide(event(), cancellation.state).cancellations
    done = s.decide(event(cancellation.state, 'CANCELED'), cancellation.state)
    assert done.state['phase'] == 'DONE'
    assert not s.decide(event(), done.state).orders


def test_limit_fill_racing_cancel_is_closed_using_actual_quantity():
    s = strategy()
    state = dict(phase='CANCEL', native='p16-limit-cancel')
    flatten = s.decide(event(state, 'CANCELED', '.02'), state)
    assert flatten.orders[0].quantity == D('.02')
    assert flatten.orders[0].reduce_only
    done = s.decide(event(flatten.state, 'FILLED', '.02'), flatten.state)
    assert done.state['phase'] == 'DONE'
