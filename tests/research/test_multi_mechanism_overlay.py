import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.research.multi_mechanism_overlay import (
    calibrate, freeze, scalar_targets, _weights,
)
from factorlab.research.multi_mechanism_signals import candidates, target_weights


ROOT = Path(__file__).resolve().parents[2]
SPEC = dict(
    bases=[c['id'] for c in candidates() if c['mechanism'] in
           {'dual_ma', 'vol_deviation', 'relative_strength'}],
    arms=['A', 'B', 'C', 'D', 'E', 'static_B', 'static_C', 'static_D', 'static_E'],
    public_risk_ceiling=.15, additional_volatility_ceiling=.10,
    market_state=dict(positive_multiplier=1., nonpositive_multiplier=.5),
    funding=dict(nonpositive_multiplier=1., positive_multiplier=.5, missing_active_rate_multiplier=0.),
    expected_folds=10, expected_symbols=3, expected_cost_cases=3,
    expected_cells=1620, primary_case='base', primary_family_size=48,
    primary_contrasts=['B-A', 'C-A', 'D-A', 'E-A', 'B-static_B', 'C-static_C', 'D-static_D', 'E-static_E'],
    inference=dict(confidence=.95, block_days=10, resamples=100, seed=42, periods_per_year=365))


def synthetic_definition():
    return dict(candidate_registry=candidates(), symbols=['BTC', 'ETH', 'SOL'],
        folds=[dict(id=f'synthetic-{i}', train=['2019-01-01', '2019-06-01'],
                    test=['2020-01-01', '2020-02-01']) for i in range(10)],
        cost_cases=[dict(id=name, fee_multiplier=1, slippage_multiplier=1,
            capacity_multiplier=1, fill_ratio=1., delay_bars=delay)
            for name, delay in [('base', 0), ('cost', 0), ('delay', 1)]],
        rebalance_hours=24, initial_capital_usdt=10000.,
        execution=dict(fee_rate=.0005, slippage_bps=3., participation=.01),
        rules={s: dict(stepSize='.001', minQty='.001', minNotional='1', tickSize='.01')
               for s in ['BTC', 'ETH', 'SOL']},
        state_diagnostics=dict(volatility_lookback_days=20,
            high_volatility_train_quantile=.75, direction_lookback_days=30,
            bull_threshold=.05, bear_threshold=-.05))


def panel():
    dates = pd.date_range('2020-01-01', periods=900, freq='h', tz='UTC')
    rng = np.random.default_rng(175)
    return pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(.0003, .008, (900, 3)), axis=0)),
                        index=dates, columns=['BTC', 'ETH', 'SOL'])


@pytest.mark.parametrize('identifier', SPEC['bases'])
def test_scalar_order_causality_and_original_public_target(identifier):
    close = panel()
    candidate = next(c for c in candidates() if c['id'] == identifier)
    rates = close * 0 + .0001
    base, scalars, signals = scalar_targets(close, rates, candidate, SPEC)
    pd.testing.assert_frame_equal(base, target_weights(close, candidate, funding=rates))
    assert ((scalars >= 0) & (scalars <= 1)).all().all()
    np.testing.assert_allclose(scalars.E, scalars.B * scalars.C * scalars.D)
    active = base.sum(axis=1) > 0
    assert (scalars.loc[active, 'D'] == .5).all()
    truncated = scalar_targets(close.iloc[:800], rates.iloc[:800], candidate, SPEC)
    pd.testing.assert_frame_equal(base.iloc[:800], truncated[0])
    pd.testing.assert_frame_equal(scalars.iloc[:800], truncated[1])
    train = [close.index[100].isoformat(), close.index[700].isoformat()]
    calibration = calibrate(base.iloc[::24], scalars.iloc[::24], train)
    for arm in ('B', 'C', 'D', 'E'):
        dynamic = _weights(base, scalars, calibration, arm)
        static = _weights(base, scalars, calibration, 'static_' + arm)
        assert (dynamic <= base + 1e-14).all().all()
        assert (static <= base + 1e-14).all().all()
        rebalance = base.index[::24]
        train_index = rebalance[(rebalance >= pd.Timestamp(train[0])) & (rebalance < pd.Timestamp(train[1]))]
        assert dynamic.loc[train_index].sum().sum() == pytest.approx(static.loc[train_index].sum().sum())
    assert (signals.loc[active, 'weighted_known_funding'] > 0).all()


def test_static_calibration_excludes_future_and_missing_funding_reduces():
    close = panel()
    candidate = candidates()[0]
    rates = close * 0 - .001
    rates.iloc[600:] = np.nan
    base, scalars, _ = scalar_targets(close, rates, candidate, SPEC)
    assert (scalars.loc[(base.sum(axis=1) > 0) & (close.index >= close.index[600]), 'D'] == 0).all()
    train = [close.index[0].isoformat(), close.index[600].isoformat()]
    first = calibrate(base, scalars, train)
    scalars.iloc[600:] = .123
    assert calibrate(base, scalars, train) == first


def test_freeze_embeds_original_and_cannot_overwrite(tmp_path):
    output = tmp_path / 'frozen.json'
    original, spec = tmp_path / 'original.json', tmp_path / 'spec.json'
    original.write_text(json.dumps(synthetic_definition()))
    spec.write_text(json.dumps(SPEC))
    frozen = freeze(original, spec, output, 'frozen-code')
    assert len(frozen['original']['folds']) == 10
    assert frozen['overlay']['primary_family_size'] == 48
    assert frozen['independent_oos'] is False
    with pytest.raises(FileExistsError):
        freeze(original, spec, output, 'later-code')




def test_runner_persists_complete_synthetic_cells(tmp_path, monkeypatch):
    from factorlab.research import multi_mechanism_overlay as module
    close = panel()
    original = synthetic_definition()
    original['symbols'] = list(close.columns)
    original['folds'] = [dict(id='synthetic', train=[close.index[0].isoformat(), close.index[750].isoformat()], test=[close.index[768].isoformat(), close.index[840].isoformat()])]
    original['cost_cases'] = original['cost_cases'][:1]
    specification = dict(SPEC, bases=SPEC['bases'][:1], expected_folds=1, expected_cells=9)
    data_path = tmp_path / 'panel.bin'
    data_path.write_bytes(b'synthetic-panel')
    original['data_sha256'] = hashlib.sha256(data_path.read_bytes()).hexdigest()
    bars = {s: pd.DataFrame(dict(open=close[s], close=close[s], high=close[s], low=close[s], volume=1000), index=close.index) for s in close}
    funding = {s: pd.DataFrame(dict(timestamp=close.index[::8], rate=0., mark=100.)) for s in close}
    monkeypatch.setattr(module, 'load_panel', lambda *args: (bars, funding))
    monkeypatch.setattr(module, '_comparisons', lambda *args: [])
    def replay(bars, weights, funding, rules, start, end, **kwargs):
        dates = next(iter(bars.values())).loc[start:end].index
        for timestamp in dates:
            kwargs['observer'](dict(timestamp=timestamp, phase='open', equity=10000., gross=0., entry_collateral=0., pending=0.))
        daily_dates = dates.to_series().groupby(dates.normalize()).last().to_numpy()
        daily = pd.DataFrame(dict(equity=10000., cash=10000., gross=0., fees=0., funding=0., **{'return':0.}), index=pd.DatetimeIndex(daily_dates))
        return dict(daily=daily, fills=pd.DataFrame(), audit=[], residuals={}, metrics=dict(fees=0., funding=0.))
    monkeypatch.setattr(module, 'replay', replay)
    frozen = tmp_path / 'frozen.json'
    module._write(frozen, dict(original=original, overlay=specification, code_commit='synthetic'))
    output = tmp_path / 'worker'
    output.mkdir()
    report = module.run(frozen, data_path, output)
    assert report['status'] == 'COMPLETE'
    assert report['completed_cells'] == 9
    assert len(pd.read_csv(output / 'cells.csv')) == 9
    assert len(pd.read_csv(output / 'returns.csv')) == 27
    assert (output / 'calibrations.json').exists()
    assert not json.loads((output / 'failures.json').read_text())




@pytest.mark.parametrize('delay', [0, 1])
def test_trimmed_replay_preserves_original_execution_timing(delay):
    from factorlab.research.multi_mechanism import _simulate
    from factorlab.research.multi_mechanism_overlay import _window_targets
    dates = pd.date_range('2020-01-01', periods=160, freq='h', tz='UTC')
    frame = pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=1000.), index=dates)
    bars = {'BTC': frame}
    funding = {'BTC': pd.DataFrame(dict(timestamp=dates[::8], rate=.0001, mark=100.))}
    targets = pd.DataFrame({'BTC': [.4, .2, .6, .1, .8, .3, .5]}, index=dates[::24])
    start, end = dates[72], dates[144]
    window = [start.isoformat(), end.isoformat()]
    definition = dict(execution=dict(fee_rate=.0005, slippage_bps=3, participation=.01), initial_capital_usdt=10000, rules={'BTC': dict(stepSize='.001', minQty='.001', minNotional='1', tickSize='.01')})
    case = dict(fee_multiplier=1, slippage_multiplier=1, capacity_multiplier=1, fill_ratio=1., delay_bars=delay)
    original = _simulate(definition, bars, funding, targets, window, case)
    cropped_bars = {'BTC': frame.loc[(dates >= start-pd.Timedelta(hours=27)) & (dates < end)]}
    cropped_funding = {'BTC': funding['BTC'].loc[(funding['BTC'].timestamp >= start) & (funding['BTC'].timestamp < end)]}
    trimmed = _simulate(definition, cropped_bars, cropped_funding, _window_targets(targets, start, end), window, case)
    pd.testing.assert_frame_equal(original['fills'], trimmed['fills'])
    pd.testing.assert_frame_equal(original['daily'], trimmed['daily'])
