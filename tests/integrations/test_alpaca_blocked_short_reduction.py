from dataclasses import replace
from decimal import Decimal as D

import pytest

from factorlab.trading.portfolio_execution import ExecutionQuote, InstrumentRules
from test_alpaca_signed_execution import NOW, decision, run, setup_engine


@pytest.mark.parametrize('kind', ['target_weights', 'target_quantities'])
@pytest.mark.parametrize('reject_increase', [False, True])
def test_invalid_short_cover_quote_blocks_only_its_plan(tmp_path, kind, reject_increase):
    broker, store, executor = setup_engine(tmp_path)
    try:
        initial = decision(executor, {'SPY': D('-.5')}, event='initial')
        run(executor, initial)
        assert run(executor, initial).phase == 'COMPLETE'
        assert broker.positions == {'SPY': D(-50)}
        targets = {'SPY': D(0), 'IWM': D('.5') if kind == 'target_weights' else D(50)}
        blocked = decision(executor, targets, event='blocked', kind=kind)
        quotes = {s: ExecutionQuote(s, D(10), D(10), NOW, NOW,
                                   '2026-11-24', 'offline-test')
                  for s in ('SPY', 'IWM', 'DIA', 'QQQ')}
        quotes['SPY'] = replace(quotes['SPY'], valid=False, reason='INVALID_QUOTE')
        rules = {s: InstrumentRules(D(1), D(1), time_in_force='DAY', marginable=True,
                 shortable=True, easy_to_borrow=True,
                 maintenance_margin_requirement=D(30)) for s in quotes}

        def advance(identity):
            return executor.run_once(identity, equity=D(10000), quotes=quotes, rules=rules, now=NOW)
        posts = len(broker.posts)
        result = executor.run_once(blocked, equity=D(10000), quotes=quotes, rules=rules, now=NOW)
        assert result.phase == 'BLOCKED'
        assert result.reasons['SPY'] == 'INVALID_QUOTE'
        assert len(broker.posts) == posts
        assert store.unprepared_buy_owners('paper') == {'alpha'}
        assert store.unprepared_buy_owners('paper', include_blocked_reductions=False) == set()

        executor.allocate(account_id='paper', strategy_id='beta', allocation_id='beta-usd',
            capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
        store.capital_policy.bind(account_id='paper', strategy_id='beta', instance_id='beta',
                                 allocation_id='beta-usd')
        limits, _ = store.portfolio_risk.config('paper')
        executor.configure_portfolio_risk('paper', replace(limits,
            equity_margin=dict(limits.equity_margin, beta=limits.equity_margin['alpha'])))
        independent = executor.create(account_id='paper', strategy_id='beta',
            strategy_version='1', trading_session='2026-11-24', weights={'DIA': D('.5')},
            owned_symbols=['DIA'], now=NOW)
        result = advance(independent)
        assert result.phase == 'INCREASE', result
        assert advance(independent).phase == 'COMPLETE'
        assert store.holdings('paper', 'beta') == {'DIA': D(50)}

        executor.allocate(account_id='paper', strategy_id='gamma', allocation_id='gamma-usd',
            capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
        store.capital_policy.bind(account_id='paper', strategy_id='gamma', instance_id='gamma',
                                 allocation_id='gamma-usd')
        executor.configure_portfolio_risk('paper', replace(limits,
            equity_margin=dict(limits.equity_margin, beta=limits.equity_margin['alpha'],
                               gamma=limits.equity_margin['alpha'])))
        unrelated = executor.create(account_id='paper', strategy_id='gamma',
            strategy_version='1', trading_session='2026-11-24', weights={'QQQ': D('.1')},
            owned_symbols=['QQQ'], now=NOW)
        assert advance(unrelated).phase == 'INCREASE'
        assert advance(unrelated).phase == 'COMPLETE'
        assert store.holdings('paper', 'gamma')['QQQ'] == D(10)
        assert len(broker.posts) == posts + 2

        assert run(executor, blocked).phase == 'REDUCE'
        assert broker.positions['SPY'] == D(0)
        assert store.holdings('paper', 'alpha')['IWM'] == D(0)
        if reject_increase:
            broker.power = D(0)
            posts = len(broker.posts)
            result = run(executor, blocked)
            assert any('BUYING_POWER' in reason for reason in result.reasons.values()), result
            assert len(broker.posts) == posts
            assert store.holdings('paper', 'alpha')['IWM'] == D(0)
        else:
            assert run(executor, blocked).phase == 'INCREASE'
            assert run(executor, blocked).phase == 'COMPLETE'
            assert store.holdings('paper', 'alpha') == {'SPY': D(0), 'IWM': D(50)}
    finally:
        store.close()
