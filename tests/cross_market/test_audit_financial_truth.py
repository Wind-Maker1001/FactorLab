import numpy as np
import pandas as pd
import pytest

from factorlab.cross_market.adapters import ChinaTradingRules, DatedFees, FeePeriod
from factorlab.cross_market.contracts import ContractError
from factorlab.cross_market.engine import ExecutionEngine, fast_backtest
from factorlab.cross_market.factors import compute_instrument_batch
from factorlab.cross_market.research import make_model
from factorlab.cross_market.synthetic import build_us


@pytest.mark.parametrize('name', ['REV1', 'REV5'])
def test_reversal_prefers_actual_loser(name):
    bars, adapter = build_us(count=10)
    bars = bars.loc[bars.instrument_id.isin(sorted(bars.instrument_id.unique())[:2])].sort_values(['instrument_id', 'date']).copy()
    for number, (_, group) in enumerate(bars.groupby('instrument_id')):
        bars.loc[group.index, 'adj_close'] = 100 * (1.01 if number == 0 else .99) ** np.arange(len(group))
    features = compute_instrument_batch(bars, adapter.calendar, 'US', names=[name])
    latest = features.loc[features.date == pd.Timestamp('2024-06-03')].set_index('instrument_id')
    model = make_model('FactorScore', [name]).initialize()
    scores = model.predict(latest[[name]])
    assert latest[name].iloc[0] < 0 < latest[name].iloc[1]
    assert scores.iloc[0] < scores.iloc[1]


def test_source_missing_availability_rejected_but_grid_gap_preserved():
    bars, adapter = build_us(count=10)
    missing_index = bars.index[len(bars) // 2]
    gapped = bars.drop(index=missing_index)
    result = compute_instrument_batch(gapped, adapter.calendar, 'US', names=['REV1'])
    gap = result.loc[(result.date == bars.loc[missing_index, 'date']) &
                     (result.instrument_id == bars.loc[missing_index, 'instrument_id'])]
    assert len(gap) == 1 and not gap.observed.iloc[0] and pd.isna(gap.adj_close.iloc[0])
    bars.loc[missing_index, 'available_at'] = pd.NaT
    with pytest.raises(ContractError, match='input unavailable'):
        compute_instrument_batch(bars, adapter.calendar, 'US', names=['REV1'])


@pytest.mark.parametrize('fast', [False, True])
def test_explicit_missing_signal_rejected(fast):
    bars, adapter = build_us(count=10)
    targets = pd.DataFrame(dict(date=[pd.Timestamp('2024-06-03')],
        instrument_id=[bars.instrument_id.iloc[0]], target_weight=[1.], signal_at=[pd.NaT]))
    with pytest.raises(ContractError, match='signal was unavailable'):
        if fast:
            fast_backtest(bars, targets, adapter.calendar, adapter.fees, '2024-06-03', '2024-06-07')
        else:
            ExecutionEngine(adapter).run(bars, targets, '2024-06-03', '2024-06-07')


@pytest.mark.parametrize('market,cash,locked,minimum,bps,per_share,expected,step', [
    ('US', 100., 0., 0., 1000., 0., 90., 1.),
    ('US', 100., 40., 5., 0., .1, 54., 1.),
    ('CN', 1005., 0., 5., 0., .1, 900., 100.),
    ('CN', 104., 0., 5., 0., 0., 0., 100.),
])
def test_buy_is_maximal_affordable_legal_quantity(market, cash, locked, minimum, bps, per_share, expected, step):
    _, adapter = build_us(count=10)
    if market == 'CN':
        adapter.rules = ChinaTradingRules()
    day = pd.Timestamp('2024-06-03')
    adapter.fees = DatedFees([FeePeriod('2024-01-01', '2024-12-31', minimum=minimum,
        buy_bps=bps, commission_per_share=per_share)], 'audit-fees')
    engine = ExecutionEngine(adapter, initial_cash=cash)
    if locked:
        engine.pending.append(dict(due=pd.Timestamp('2024-06-04'), amount=locked))
    available = engine.available_cash()
    filled = engine.order('a', 'buy', 10000., {'raw_open': 1., 'halted': False,
        'no_price_limit': True}, day, {'board': 'main'})
    assert filled == expected
    assert engine.available_cash() >= 0
    assert filled + adapter.fees.charge(day, 'buy', filled, 1.) <= available
    assert filled + step + adapter.fees.charge(day, 'buy', filled + step, 1.) > available
    if filled:
        assert engine.trades[-1]['fee'] == adapter.fees.charge(day, 'buy', filled, 1.)
