from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

from factorlab.strategies.protocol import StrategySpecV2, V2
from factorlab.trading.contracts import FundingEvent, Market
from factorlab.trading.control import RiskLimits, RiskRejected, TradingController
from factorlab.trading.paper import Instrument, PaperBroker, Quote
from factorlab.trading.paper_strategy_execution import PaperStrategyExecution
from factorlab.trading.storage import PaperStore


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
BINDING = dict(market='BINANCE_USDM', account_id='paper-local', instance_id='one',
               allocation_id='local', strategy_id='signed')
SPEC = StrategySpecV2('signed', '1', 'BINANCE_USDM', 'paper-local', ['A', 'B'],
    'target_weights', dict(data_types=['quote'], history_limit=1, historical_observations=False),
    dict(kind='interval', interval_seconds=60),
    dict(version='1', migration='reset', from_versions=[]),
    dict(currency='USDT', requested=D(100)),
    dict(order_types=['MARKET'], time_in_force=['GTC'], shorting=True,
         fractional_quantities=True, reduce_only=True))


def setup(path, budget=D(100), fee_rate=D(0)):
    store = PaperStore(path)
    broker = PaperBroker(Market.BINANCE_USDM, 'paper-local',
        (Instrument('A', 'USDT'), Instrument('B', 'USDT')), {'USDT': D(100)}, fee_rate=fee_rate)
    controller = TradingController(broker, store, clock=lambda: NOW,
        limits=RiskLimits(D(100), D(100), budget, 100))
    adapter = PaperStrategyExecution(controller, binding=BINDING,
        steps={'A': D('.01'), 'B': D('.01')}, capital_limit=D(100),
        quotes=lambda receipt: [Quote(s, D(10), NOW) for s in receipt['decision']['targets']])
    adapter.qualify(SPEC, BINDING, {})
    return controller, adapter


def receipt(event, targets):
    return dict(binding=BINDING, package_id='package', event_id=event,
        decision=dict(protocol=V2, kind='target_weights', targets=targets,
                      orders=[], cancellations=[], state={}))


def positions(controller):
    return {p.instrument_id: p.quantity for p in controller.account().positions}


def test_signed_hold_close_and_recovery(tmp_path):
    path = str(tmp_path / 'paper.sqlite')
    c, adapter = setup(path)
    first = receipt('1', {'A': D('.4'), 'B': D('-.4')})
    adapter.execute(first)
    assert positions(c) == {'A': D(4), 'B': D(-4)}
    count = len(c.broker.state.orders)
    adapter.execute(first)
    assert len(c.broker.state.orders) == count
    adapter.execute(receipt('2', {'A': D(0)}))
    assert positions(c) == {'B': D(-4)}
    c.store.close()
    c, adapter = setup(path)
    c.reconcile()
    adapter.execute(first)
    assert positions(c) == {'B': D(-4)}
    adapter.execute(receipt('3', {'B': D('.3')}))
    assert positions(c) == {'B': D(3)}
    c.store.close()


def test_execution_fees_do_not_trigger_a_second_rebalance(tmp_path):
    c, adapter = setup(str(tmp_path / 'fees.sqlite'), fee_rate=D('.01'))
    adapter.execute(receipt('1', {'A': D('.4')}))
    assert positions(c) == {'A': D('3.96')}
    assert len(c.broker.state.orders) == 1
    assert c.broker.state.cash['USDT'] == D('99.604')
    c.store.close()


def test_confirmed_funding_is_booked_once(tmp_path):
    c, adapter = setup(str(tmp_path / 'funding.sqlite'))
    event = FundingEvent('paper-local', 'settlement-1', 'A', 'USDT', 'FUNDING_FEE',
                         D('-2'), NOW, 'confirmed-import', 'funding-1')
    assert adapter.book_funding(event)
    assert not adapter.book_funding(event)
    assert c.broker.state.cash['USDT'] == D(98)
    assert c.broker.state.funding['USDT'] == D(-2)
    assert not c.broker.state.orders
    c.store.close()


def test_controller_budget_rejection_is_atomic(tmp_path):
    c, adapter = setup(str(tmp_path / 'limited.sqlite'), D(30))
    with pytest.raises(RiskRejected):
        adapter.execute(receipt('1', {'A': D('.2'), 'B': D('-.2')}))
    assert not positions(c)
    assert not c.broker.state.orders
    c.store.close()


def test_receipt_identity_conflict(tmp_path):
    c, adapter = setup(str(tmp_path / 'conflict.sqlite'))
    adapter.execute(receipt('1', {'A': D('.2')}))
    with pytest.raises(ValueError, match='identity conflict'):
        adapter.execute(receipt('1', {'A': D('.3')}))
    assert positions(c) == {'A': D(2)}
    c.store.close()
