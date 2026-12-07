from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pandas as pd
import pytest

from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
from factorlab.trading import Market, OrderIntent, OrderType, Side
from factorlab.trading.portfolio_execution import InstrumentRules, PortfolioExecutor, PortfolioStore
from factorlab.trading.portfolio_risk import PortfolioRiskLimits
from test_autonomous_limit import AlpacaBroker


def calendar(day, close):
    return AlpacaSessionCalendar([dict(date=day, open='09:30', close=close)],
                                coverage_start=day, coverage_end=day)


@pytest.mark.parametrize('day,close,expected', [
    ('2026-11-24', '16:00', '2026-11-24T21:00:00Z'),
    ('2026-11-27', '13:00', '2026-11-27T18:00:00Z'),
    ('2026-07-01', '16:00', '2026-07-01T20:00:00Z')])
@pytest.mark.parametrize('offset,submitted', [(-1, True), (0, False), (1, False), (86400, False)])
def test_autonomous_original_calendar_close(tmp_path, day, close, expected, offset, submitted):
    deadline = calendar(day, close).at(pd.Timestamp(day), 'close').tz_convert('UTC').to_pydatetime()
    assert deadline == pd.Timestamp(expected).to_pydatetime()
    at = deadline + timedelta(seconds=offset)
    broker = AlpacaBroker()
    submit_order = broker.submit_order
    broker.submit_order = lambda intent: replace(submit_order(intent), event_time=at)
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: at)
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                             D(1), D(10), 'deadline', time_in_force='DAY')
        identity = executor.create(account_id='paper', strategy_id='test', strategy_version='1',
            trading_session=day, weights={}, owned_symbols=['AAPL'], now=at,
            direct_orders=[(intent, D(10))], pricing='autonomous_limit', submission_deadline=deadline)
        executor.run_once(identity, equity=D(100), quotes={},
            rules={'AAPL': InstrumentRules(D(1), D(1), time_in_force='DAY', price_tick=D('.01'))}, now=at)
        assert bool(broker.posts) == submitted
        assert store.plan(identity)['request']['submission_deadline'] == deadline
        if not submitted:
            assert store.plan(identity)['reasons']['AAPL'] == 'OUTSIDE_DECISION_WINDOW'


def test_legacy_plan_recovers_original_deadline_and_expires_without_quotes(tmp_path):
    from types import SimpleNamespace
    from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance

    plan = dict(id='original', phase='WAITING', request=dict(account='paper',
                session='2026-11-27', owned=['AAPL'], pricing='autonomous_limit'))
    calls = []
    def expire(identity):
        calls.append(('expire', identity))
        plan['phase'] = 'COMPLETE'
        return SimpleNamespace(phase='COMPLETE')
    runner = SimpleNamespace(report=lambda _: None,
        executor=SimpleNamespace(expire=expire),
        store=SimpleNamespace(save_plan=lambda p: calls.append(('save', p['id']))))
    instance = AlpacaInstance(tmp_path, {'instance_id': 'test'}, 'package', SimpleNamespace(),
        SimpleNamespace(recover=lambda: calls.append('recovered')), runner, SimpleNamespace(),
        clock=lambda: pd.Timestamp('2026-11-28T15:00Z').to_pydatetime())
    instance.plans = lambda: [plan]
    assert instance.recover(SimpleNamespace(calendar=calendar('2026-11-27', '13:00')), None)
    assert plan['request']['submission_deadline'] == pd.Timestamp('2026-11-27T18:00Z').to_pydatetime()
    assert calls == [('save', 'original'), ('expire', 'original'), 'recovered']


@pytest.mark.parametrize('crossing', ['account', 'final_admission'])
def test_reconciliation_cannot_carry_autonomous_order_past_close(tmp_path, crossing):
    deadline = calendar('2026-11-27', '13:00').at(pd.Timestamp('2026-11-27'), 'close').tz_convert('UTC').to_pydatetime()
    at = deadline - timedelta(seconds=1)
    broker = AlpacaBroker()
    submit_order = broker.submit_order
    broker.submit_order = lambda intent: replace(submit_order(intent), event_time=at)
    with closing(PortfolioStore(tmp_path / 'orders.sqlite')) as store:
        executor = PortfolioExecutor(broker, store, clock=lambda: at)
        executor.capital_policy.configure(account_id='paper', currency='USD', budget=D(100), fee_rate=D(0))
        executor.allocate(account_id='paper', strategy_id='test', allocation_id='capital',
                          capital=D(100), initial_cash=D(100), official_equity=D(100))
        executor.capital_policy.bind(account_id='paper', strategy_id='test', instance_id='test', allocation_id='capital')
        executor.configure_portfolio_risk('paper', PortfolioRiskLimits())
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'AAPL', Side.BUY, OrderType.LIMIT,
                             D(1), D(10), 'deadline', time_in_force='DAY')
        identity = executor.create(account_id='paper', strategy_id='test', strategy_version='1',
            trading_session='2026-11-27', weights={}, owned_symbols=['AAPL'], now=at,
            direct_orders=[(intent, D(10))], pricing='autonomous_limit', submission_deadline=deadline)
        read = broker.read_account
        def account():
            nonlocal at
            at = deadline
            return read()
        def submit(intent, admit):
            nonlocal at
            at = deadline
            admit(read())
            return broker.submit_order(intent)
        if crossing == 'account':
            broker.read_account = account
        else:
            broker.submit_risk_checked = submit
        executor.run_once(identity, equity=D(100), quotes={},
            rules={'AAPL': InstrumentRules(D(1), D(1), time_in_force='DAY', price_tick=D('.01'))}, now=at)
        assert not broker.posts
        assert 'OUTSIDE_DECISION_WINDOW' in store.plan(identity)['reasons']['AAPL']
