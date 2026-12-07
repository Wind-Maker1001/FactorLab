from contextlib import closing
from dataclasses import replace
from decimal import Decimal as D
from datetime import datetime, timezone

CLOSE = datetime(2026, 11, 24, 21, tzinfo=timezone.utc)
from types import SimpleNamespace

import pytest

from factorlab.trading import Market, OrderIntent, OrderType, Side
from factorlab.trading.portfolio_execution import InstrumentRules, PortfolioExecutor, PortfolioStore
from test_portfolio_execution import Broker, NOW


def test_runtime_recovery_does_not_acquire_execution_quotes(tmp_path):
    import pandas as pd
    from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance

    plan = dict(id='plan', phase='WAITING', request=dict(account='paper',
                session='2026-11-24', owned=['AAPL'], pricing='autonomous_limit',
                submission_deadline=CLOSE))
    calls = []

    def execute(identity, *, quotes, rules):
        calls.append((identity, quotes, rules))
        plan['phase'] = 'COMPLETE'

    def unexpected_quote(*args, **kwargs):
        pytest.fail('autonomous recovery acquired an execution quote')

    runner = SimpleNamespace(report=lambda _: None, run_once=execute,
                             store=SimpleNamespace(plan=lambda _: plan))
    data = SimpleNamespace(quotes=unexpected_quote,
                           assets=SimpleNamespace(rules=lambda *args, **kwargs: {}))
    runtime = SimpleNamespace(recover=lambda: calls.append('recovered'))
    instance = AlpacaInstance(tmp_path, {'instance_id': 'test'}, 'package',
        SimpleNamespace(execution={'fractional_quantities': False}), runtime, runner, data,
        clock=lambda: NOW)
    instance.plans = lambda: [plan]
    assert instance.recover(None, pd.Timestamp('2026-11-24'))
    assert calls == [('plan', {}, {}), 'recovered']


def test_declared_quote_input_still_requires_its_phase_feed():
    from factorlab.integrations.alpaca.strategy_data import StrategyData
    from factorlab.strategies.events import StrategyInputUnavailable

    spec = SimpleNamespace(execution={'pricing': 'autonomous_limit'},
        schedule={'phase_policy': {'decision_phases': ['REGULAR']}},
        data={'data_types': ['quote'], 'feed': 'sip'})
    with pytest.raises(StrategyInputUnavailable, match='explicit phase quote feeds required'):
        StrategyData(None, clock=lambda: NOW).qualify(
            SimpleNamespace(client=SimpleNamespace(feed='iex')), spec)


@pytest.mark.parametrize('shorting,borrowable,quantity,reason', [
    (True, True, '1', ''), (False, True, '1', 'SHORTING_NOT_AUTHORIZED'),
    (True, False, '1', 'ASSET_NOT_BORROWABLE'),
    (True, True, '.5', 'FRACTIONAL_SHORT_UNSUPPORTED')])
def test_autonomous_short_eligibility(shorting, borrowable, quantity, reason):
    from test_equity_margin_risk import policy

    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.SELL, OrderType.LIMIT,
                         D(quantity), D(10), 'short', time_in_force='DAY')
    account = SimpleNamespace(margin_multiplier=D(2), shorting_enabled=shorting)
    rule = InstrumentRules(D('.001'), D(1), marginable=True,
                           shortable=borrowable, easy_to_borrow=borrowable)
    assert PortfolioExecutor._equity_order_eligibility(
        account, policy(), rule, D(0), -intent.quantity) == reason


class AlpacaBroker(Broker):
    def read_account(self):
        return replace(super().read_account(), market=Market.ALPACA_US_EQUITY)


def create(executor, *, pricing='autonomous_limit', side=Side.BUY, quantity='1', price='10', name='order', initial=None):
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', side, OrderType.LIMIT,
                         D(quantity), D(price), name, time_in_force='DAY')
    return executor.create(account_id='paper', strategy_id='test', strategy_version='1',
        trading_session='2026-11-24', weights={}, owned_symbols=['AAPL'], now=NOW,
        direct_orders=[(intent, D(price))], pricing=pricing, initial_inventory=initial,
        submission_deadline=CLOSE if pricing == 'autonomous_limit' else None)


def run(executor, identity):
    return executor.run_once(identity, equity=D(100), quotes={},
        rules={'AAPL': InstrumentRules(D(1), D(1), time_in_force='DAY', price_tick=D('.01'))}, now=NOW)


@pytest.mark.parametrize('pricing,posts', [('autonomous_limit', 1), ('execution_quote', 0)])
def test_explicit_pricing_controls_missing_quote(tmp_path, pricing, posts):
    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        identity = create(executor, pricing=pricing)
        run(executor, identity)
        assert len(broker.posts) == posts
        if not posts:
            assert store.plan(identity)['reasons']['AAPL'] == 'MISSING_QUOTE'
            assert 'pricing' not in store.plan(identity)['request']


def test_autonomous_limit_runs_fresh_account_late_risk_admission(tmp_path):
    from factorlab.trading.portfolio_risk import PortfolioRiskLimits

    broker = AlpacaBroker()
    callbacks = []
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100), fee_rate=D(0))
        executor.allocate(account_id='paper', strategy_id='test', allocation_id='capital',
                          capital=D(100), initial_cash=D(100), official_equity=D(100))
        executor.capital_policy.bind(account_id='paper', strategy_id='test',
                                     instance_id='test', allocation_id='capital')
        executor.configure_portfolio_risk('paper', PortfolioRiskLimits())

        def submit(intent, admit):
            callbacks.append(admit(broker.read_account()))
            return broker.submit_order(intent)

        broker.submit_risk_checked = submit
        identity = create(executor)
        run(executor, identity)
        assert callbacks == [None]
        assert len(broker.posts) == 1


def test_restart_retains_autonomous_pricing_and_original_identity(tmp_path):
    broker = AlpacaBroker()
    path = tmp_path / 'orders.sqlite'
    with closing(PortfolioStore(path)) as store:
        identity = create(PortfolioExecutor(broker, store, clock=lambda: NOW))
    with closing(PortfolioStore(path)) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        run(executor, identity)
        run(executor, identity)
        assert len(broker.posts) == 1
        assert store.plan(identity)['request']['pricing'] == 'autonomous_limit'


@pytest.mark.parametrize('price,quantity,submitted', [('.9999', '2', True), ('1.0001', '1', False)])
def test_limit_tick_uses_each_original_limit(tmp_path, price, quantity, submitted):
    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        identity = create(executor, price=price, quantity=quantity)
        run(executor, identity)
        assert bool(broker.posts) is submitted
        if not submitted:
            assert store.plan(identity)['reasons']['AAPL'] == 'ORDER_RULES_CHANGED'


def test_autonomous_limit_does_not_bypass_cash_or_owned_sell_inventory(tmp_path):
    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        with pytest.raises(ValueError, match='available account cash'):
            create(executor, quantity='11')
        with pytest.raises(ValueError, match='owned inventory'):
            create(executor, side=Side.SELL)
        assert not broker.posts


def test_shared_autonomous_pending_orders_keep_other_sleeve_funds_reserved(tmp_path):
    from factorlab.trading.capital import CapitalPolicyMode

    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100),
            fee_rate=D(0), mode=CapitalPolicyMode.SHARED_SAME_DIRECTION,
            symbol_limits={'AAPL': D(100)})
        for owner, capital in [('test', D(40)), ('other', D(60))]:
            executor.allocate(account_id='paper', strategy_id=owner, allocation_id=owner,
                              capital=capital, initial_cash=capital, official_equity=D(100))
            executor.capital_policy.bind(account_id='paper', strategy_id=owner,
                                         instance_id=owner, allocation_id=owner)
        other = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                            D(6), D(10), 'other', time_in_force='DAY')
        executor.create(account_id='paper', strategy_id='other', strategy_version='1',
            trading_session='2026-11-24', weights={}, owned_symbols=['AAPL'], now=NOW,
            direct_orders=[(other, D(10))], pricing='autonomous_limit', submission_deadline=CLOSE)
        identity = create(executor, quantity='4')
        assert executor.capital_policy.snapshot('paper', 'other').reserved == D(60)
        assert executor._available_cash(broker.read_account(), {}, store.plan(identity)['request'],
                                       NOW, None, exclude_id='order') == (D(40), '')


def test_autonomous_foreign_market_buy_still_blocks_cash_admission(tmp_path):
    from factorlab.trading.contracts import OrderSnapshot

    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        identity = create(executor)
        foreign = OrderIntent(Market.ALPACA_US_EQUITY, 'OTHER', Side.BUY, OrderType.MARKET,
                              D(1), None, 'foreign', time_in_force='DAY')
        broker.foreign = (OrderSnapshot(foreign),)
        run(executor, identity)
        assert not broker.posts
        assert store.plan(identity)['reasons']['AAPL'] == 'UNPRICED_FOREIGN_BUY_RESERVATION'


def test_autonomous_missing_official_owned_mark_rejects_not_limit_valued(tmp_path):
    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100), fee_rate=D(0))
        executor.allocate(account_id='paper', strategy_id='test', allocation_id='capital',
                          capital=D(100), initial_cash=D(100), official_equity=D(100))
        executor.capital_policy.bind(account_id='paper', strategy_id='test',
                                     instance_id='test', allocation_id='capital')
        identity = create(executor)
        store.db.execute("UPDATE portfolio_claims SET quantity='1' WHERE account='paper' AND symbol='AAPL'")
        with pytest.raises(ValueError, match='official mark'):
            run(executor, identity)
        assert not broker.posts


def test_autonomous_cross_zero_is_not_split_or_admitted(tmp_path):
    broker = AlpacaBroker(positions={'AAPL': D(1)})
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100), fee_rate=D(0))
        executor.allocate(account_id='paper', strategy_id='test', allocation_id='capital',
                          capital=D(100), initial_cash=D(100), official_equity=D(100))
        executor.capital_policy.bind(account_id='paper', strategy_id='test',
                                     instance_id='test', allocation_id='capital')
        executor.capital_policy.signed_policy = lambda *args: SimpleNamespace(allow_short=True)
        broker.read_asset = lambda symbol: {}
        with pytest.raises(ValueError, match='owned inventory'):
            create(executor, side=Side.SELL, quantity='2', initial={'AAPL': (D(1), D(10))})
        assert not broker.posts


def test_autonomous_owned_sell_without_quote(tmp_path):
    broker = AlpacaBroker(positions={'AAPL': D(2)})
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
        identity = create(executor, side=Side.SELL, initial={'AAPL': (D(2), D(10))})
        run(executor, identity)
        assert len(broker.posts) == 1
        assert broker.positions['AAPL'] == D(1)


@pytest.mark.parametrize('pricing', ['autonomous_limit', 'execution_quote'])
@pytest.mark.parametrize('at,expired', [
    ('2026-11-25T00:59:59+00:00', False),
    ('2026-11-25T01:00:00+00:00', True),
    ('2026-11-25T01:00:01+00:00', True)])
def test_original_extended_deadline_is_independent_of_quotes(tmp_path, pricing, at, expired):
    from datetime import datetime

    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(AlpacaBroker(), store, clock=lambda: NOW)
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                             D(1), D(10), 'deadline', time_in_force='DAY', extended_hours=True)
        request = dict(session='2026-11-24', extended_hours=True, pricing=pricing)
        reason = executor._order_quote_reason(intent, {}, request, datetime.fromisoformat(at), None)
        assert reason == ('OUTSIDE_DECISION_WINDOW' if expired else
                          '' if pricing == 'autonomous_limit' else 'MISSING_QUOTE')


def test_autonomous_final_admission_rechecks_original_deadline(tmp_path):
    from datetime import datetime
    from factorlab.trading.portfolio_risk import PortfolioRiskLimits

    at = datetime.fromisoformat('2026-11-25T00:59:59+00:00')
    broker = AlpacaBroker()
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: at)
        executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100), fee_rate=D(0))
        executor.allocate(account_id='paper', strategy_id='test', allocation_id='capital',
                          capital=D(100), initial_cash=D(100), official_equity=D(100))
        executor.capital_policy.bind(account_id='paper', strategy_id='test',
                                     instance_id='test', allocation_id='capital')
        executor.configure_portfolio_risk('paper', PortfolioRiskLimits())

        def submit(intent, admit):
            nonlocal at
            at = datetime.fromisoformat('2026-11-25T01:00:00+00:00')
            admit(broker.read_account())
            return broker.submit_order(intent)

        broker.submit_risk_checked = submit
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                             D(1), D(10), 'deadline', time_in_force='DAY', extended_hours=True)
        identity = executor.create(account_id='paper', strategy_id='test', strategy_version='1',
            trading_session='2026-11-24', weights={}, owned_symbols=['AAPL'], now=at,
            direct_orders=[(intent, D(10))], pricing='autonomous_limit', extended_hours=True,
            fill_phase_policy=dict(version='EXH_V1', allowed_phases=[
                'OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET']))
        executor.run_once(identity, equity=D(100), quotes={},
            rules={'AAPL': InstrumentRules(D(1), D(1), time_in_force='DAY',
                                          price_tick=D('.01'), extended_hours=True)}, now=at)
        assert not broker.posts
        assert 'OUTSIDE_DECISION_WINDOW' in store.plan(identity)['reasons']['AAPL']
