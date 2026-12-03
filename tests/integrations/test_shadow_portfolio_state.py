import json

import pytest

from factorlab.strategies.portfolio_runtime import ShadowPortfolio


SYMBOLS = ['A', 'QQQ', 'TQQQ']


def configuration():
    return dict(variant='expanded_equal', method='equal', symbols=SYMBOLS,
                sleeves={'long': {'sign': 1}, 'short': {'sign': -1}})


def signal(config, account, state, signal_date, execution_date):
    return dict(target_weights={'A': .1 * config['sign']},
                orders=[('A', 300 * config['sign'])] if not state else [],
                state={'calls': state.get('calls', 0) + 1})


def session(day):
    return dict(date=day, previous=dict.fromkeys(SYMBOLS, 100.),
                open=dict.fromkeys(SYMBOLS, 100.), close=dict.fromkeys(SYMBOLS, 110.))


def test_independent_economies_cancel_externally_and_restore_without_double_settlement():
    portfolio = ShadowPortfolio(configuration(), signal)
    first = portfolio.transition({}, signal_date='2020-01-02', execution_date='2020-01-03', completed_sessions=[])
    assert first['target_weights']['A'] == 0
    saved = json.loads(json.dumps(first['state']))
    second = portfolio.transition(saved, signal_date='2020-01-03', execution_date='2020-01-06',
                                  completed_sessions=[session('2020-01-03')])
    assert saved == json.loads(json.dumps(first['state']))
    children = second['state']['sleeves']
    assert children['long']['account']['quantities']['A'] == 300
    assert children['short']['account']['quantities']['A'] == -300
    assert children['long']['account']['nav'] > 300000
    assert children['short']['account']['nav'] < 300000
    restored = ShadowPortfolio(configuration(), signal)
    assert restored.transition(saved, signal_date='2020-01-03', execution_date='2020-01-06',
                               completed_sessions=[session('2020-01-03')]) == second
    assert len(second['state']['budget']['history']) == 1
    with pytest.raises(ValueError, match='increase'):
        restored.transition(second['state'], signal_date='2020-01-03', execution_date='2020-01-06',
                            completed_sessions=[])


def test_future_close_and_skipped_pending_execution_are_rejected():
    portfolio = ShadowPortfolio(configuration(), signal)
    first = portfolio.transition({}, signal_date='2020-01-02', execution_date='2020-01-03', completed_sessions=[])
    with pytest.raises(ValueError, match='unfinished'):
        portfolio.transition(first['state'], signal_date='2020-01-03', execution_date='2020-01-06',
                             completed_sessions=[session('2020-01-06')])
    with pytest.raises(ValueError, match='skipped'):
        portfolio.transition(first['state'], signal_date='2020-01-06', execution_date='2020-01-07',
                             completed_sessions=[session('2020-01-06')])
