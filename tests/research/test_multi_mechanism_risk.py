import json

import numpy as np
import pandas as pd
import pytest

from factorlab.research import multi_mechanism_risk as risk


def _data(n=100):
    rng = np.random.default_rng(71)
    return pd.DataFrame({'strategy': rng.normal(.001, .02, n)},
                        index=pd.date_range('2020-01-01', periods=n, tz='UTC'))


def test_real_runner_and_serialization(tmp_path, monkeypatch):
    monkeypatch.setattr(risk, 'PILOT', 20)
    monkeypatch.setattr(risk, 'MAX_PATHS', 200)
    report = risk.run_risk(_data(), _data(), tmp_path)
    assert {s['model'] for s in report['scenarios']} == {'gbm', 'moving_block_bootstrap', 'jump', 'regime'}
    for row in report['scenarios']:
        if row['status'] != 'insufficient_training_support':
            assert row['paths'] == 200
            assert len(row['seed_cvar95']) == 5
            assert np.isfinite(row['daily_cvar95'])
    assert json.loads((tmp_path / 'risk.json').read_text()) == report
    assert len(list(tmp_path.glob('*.csv'))) == 3


def test_holdout_cannot_change_fit(tmp_path, monkeypatch):
    observed = []

    def capture(model, fitted, device, deadline):
        if model == 'gbm':
            observed.append((fitted.drift, fitted.volatility))
        return {'status': 'captured'}

    monkeypatch.setattr(risk, '_simulate', capture)
    training = _data()
    first = risk.run_risk(_data(), training, tmp_path / 'a')
    second = risk.run_risk(_data() * 2, training, tmp_path / 'b')
    assert observed[0] == observed[1]
    assert first['historical'] != second['historical']


def test_tail_diagnostics_and_missing_support():
    x = np.arange(100, dtype=float) / 1000 - .05
    history, pairs = risk._diagnostics(pd.DataFrame({'a': x, 'b': x}))
    assert pairs[0]['lower_tail_joint_probability'] == .05
    assert pairs[0]['conditional_joint_lower_tail_correlation'] == pytest.approx(1)
    assert history[0]['daily_cvar95'] == pytest.approx(.048)
    _, sparse = risk._diagnostics(pd.DataFrame({'a': [0., np.nan], 'b': [0., 1.]}))
    assert sparse[0]['correlation'] is None
    assert sparse[0]['lower_tail_joint_probability'] is None
    assert sparse[0]['conditional_joint_lower_tail_correlation'] is None


def test_convergence_requires_adjacent_batch(monkeypatch):
    monkeypatch.setattr(risk, 'PILOT', 20)
    monkeypatch.setattr(risk, 'MAX_PATHS', 400)
    fitted = risk._models(_data()['strategy'], 'strategy')['gbm']
    result = risk._simulate('gbm', fitted, 'cpu', float('inf'))
    assert len(result['rounds']) >= 2
    assert result['paths'] in (200, 400)
    assert result['status'] in ('converged', 'path_cap')


def test_bad_returns_rejected(tmp_path):
    data = _data()
    data.iloc[0, 0] = -1
    with pytest.raises(ValueError, match='net returns'):
        risk.run_risk(data, _data(), tmp_path)
