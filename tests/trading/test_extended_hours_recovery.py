from dataclasses import replace
from decimal import Decimal as D
import json

import pytest

from factorlab.trading.contracts import Market, OrderEvent, OrderExecution, OrderIntent, OrderStatus, OrderType, Side
from factorlab.trading.portfolio_execution import InstrumentRules, PortfolioExecutor, PortfolioStore
from factorlab.trading.storage import decode, dumps, encode
from tests.trading.test_portfolio_execution import Broker, NOW, create, run


class AlpacaBroker(Broker):
    def read_account(self):
        return replace(super().read_account(), market=Market.ALPACA_US_EQUITY)


def test_legacy_intent_preserves_exact_payload_and_old_payload_decodes():
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                         D(1), D(10), 'original', 'DAY')
    legacy = {'type': 'OrderIntent', 'fields': {
        'market': {'enum': 'Market', 'value': 'ALPACA_US_EQUITY'},
        'instrument_id': 'AAPL', 'side': {'enum': 'Side', 'value': 'BUY'},
        'order_type': {'enum': 'OrderType', 'value': 'LIMIT'},
        'quantity': {'decimal': '1'}, 'limit_price': {'decimal': '10'},
        'client_order_id': 'original', 'time_in_force': 'DAY',
        'position_side': None, 'reduce_only': False}}
    assert dumps(intent) == json.dumps(legacy, separators=(',', ':'), ensure_ascii=False, sort_keys=True)
    assert decode(legacy) == intent
    opted = replace(intent, extended_hours=True)
    assert encode(opted)['fields']['extended_hours'] is True
    assert decode(json.loads(dumps(opted))) == opted
    with pytest.raises(ValueError, match='Alpaca'):
        replace(opted, market=Market.BINANCE_EQUITY, time_in_force='GTC')
    with pytest.raises(ValueError, match='boolean'):
        replace(intent, extended_hours=1)


def test_execution_provenance_defaults_preserve_legacy_and_require_exact_totals():
    event = OrderEvent('original', 'broker', OrderStatus.FILLED, D(1), D(10), NOW,
                       'broker', 'fill', cumulative_filled_notional=D(10))
    legacy = encode(event)
    assert 'execution_activities' not in legacy['fields']
    assert decode(legacy) == event
    activity = OrderExecution('activity', D(1), D(10), NOW)
    confirmed = replace(event, execution_activities=[activity])
    assert isinstance(confirmed.execution_activities, tuple)
    assert decode(json.loads(dumps(confirmed))) == confirmed
    with pytest.raises(ValueError, match='complete unique exact'):
        replace(event, execution_activities=(activity, activity))
    with pytest.raises(ValueError, match='complete unique exact'):
        replace(event, execution_activities=(replace(activity, notional=D(9)),))


@pytest.mark.parametrize('extended', [False, True])
def test_generated_children_freeze_policy_across_restart_and_partial_cancel(tmp_path, extended):
    path = tmp_path / 'portfolio.sqlite'
    broker = AlpacaBroker()
    broker.mode = 'partial'
    store = PortfolioStore(path)
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    phases = ['OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET']
    policy = {'version': 'EXH_V1', 'allowed_phases': phases.copy()}
    with pytest.raises(ValueError, match='complete broker fill-phase envelope'):
        create(executor, {'AAPL': D('.5')}, symbols=('AAPL',), extended_hours=True,
               fill_phase_policy={'version': 'EXH_V1', 'allowed_phases': ['OVERNIGHT']})
    identity = create(executor, {'AAPL': D('.5')}, symbols=('AAPL',),
                      extended_hours=extended, fill_phase_policy=policy)
    policy['allowed_phases'].remove('POST_MARKET')
    rules = {'AAPL': InstrumentRules(D('.001'), D(1), time_in_force='DAY', extended_hours=not extended)}
    run(executor, identity, rules=rules)
    run(executor, identity, rules=rules)
    original = store.orders(identity)[0]['record'].snapshot.intent
    assert original.extended_hours is extended
    quantity = broker.events[original.client_order_id].cumulative_filled_quantity
    store.close()

    store = PortfolioStore(path)
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    assert store.plan(identity)['request']['fill_phase_policy']['allowed_phases'] == phases
    assert store.orders(identity)[0]['record'].snapshot.intent == original
    run(executor, identity, rules=rules)
    assert len(broker.posts) == 1
    assert store.holdings('paper', 'test')['AAPL'] == quantity
    executor.cancel(identity, original.client_order_id)
    executor.expire(identity)
    assert store.orders(identity)[0]['record'].snapshot.cumulative_filled_quantity == quantity
    assert store.cash_flow('paper', 'test', reserve=True) == store.cash_flow('paper', 'test', reserve=False)
    assert len(broker.posts) == 1
    store.close()
