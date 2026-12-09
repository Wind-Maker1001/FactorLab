"""Directed OHLCV adapter and authoritative close-quote execution checks."""
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.experiments import grid_permutation as gp
from factorlab.research.external_validation.replay import MarketPanel


@pytest.fixture
def frozen():
    from tests.research.test_mc_grid_tail_convergence import settings
    definition, _, _ = settings()
    definition['dataset'].update(source='SYNTHETIC_TEST', data_version='synthetic-v1',
        bars_sha256='synthetic-bars-identity', acquired_at='2051-07-01T00:00:00Z')
    return definition


@pytest.fixture
def market():
    index = pd.date_range('2026-05-14', periods=8, freq='h', tz='UTC')
    close = pd.DataFrame({'NVDA': [204.34, 190, 180, 200, 220, 195, 210, 205]}, index=index)
    return MarketPanel(('NVDA',), close, close * .999, close * 1.01,
        close * .99, close * 0 + 10000, pd.Series(np.nan, index=index), '', '')


def replay(market, frozen, variant=None):
    return gp.replay_grid(market, frozen, seed=1729, path_id=0, variant=variant,
        start=market.close.index[0].isoformat(), end=market.close.index[-1].isoformat())


def test_real_paper_replay_is_deterministic_and_accounts_costs(market, frozen):
    a, b = replay(market, frozen, 'joint_bar'), replay(market, frozen, 'joint_bar')
    assert a['statistics'] == b['statistics']
    result = a['result']
    assert result['execution']['scenario'] is None
    assert result['execution']['price'] == 'later-bar close quote'
    assert result['execution']['participation'] == '0.10'
    assert result['funding'] == 'NOT_SIMULATED'
    assert result['fills'] > 0
    assert result['totals']['transaction_cost'] > 0
    assert a['artifacts']['funding_events'] == []


def test_high_low_do_not_create_intrabar_fills(market, frozen):
    # Wide intrabar extremes cannot trigger orders when every close is unchanged.
    flat = pd.DataFrame(204.34, index=market.close.index, columns=['NVDA'])
    from dataclasses import replace
    narrow = replace(market, close=flat, opening=flat, high=flat, low=flat)
    wide = replace(narrow, high=flat * 2, low=flat * .5)
    a, b = replay(narrow, frozen), replay(wide, frozen)
    assert a['result']['fills'] == b['result']['fills'] == 0
    assert a['statistics'] == b['statistics']


def test_adapter_preserves_full_transformed_ohlcv(monkeypatch, market, frozen):
    seen = {}
    actual = gp.run_experiment
    def capture(output, **kwargs):
        seen.update(kwargs)
        return actual(output, **kwargs)
    monkeypatch.setattr(gp, 'run_experiment', capture)
    replay(market, frozen, 'independent_template')
    expected = gp.permute_market(market, seed=1729, path_id=0,
        variant='independent_template', start=market.close.index[0].isoformat(),
        end=market.close.index[-1].isoformat())
    for row, time in zip(seen['bars'], expected.close.index):
        for name, field in [('open', 'opening'), ('close', 'close'), ('high', 'high'), ('low', 'low')]:
            assert row[name] == getattr(expected, field).at[time, 'NVDA']
        assert row['volume'] == int(expected.volume.at[time, 'NVDA'])
        assert row['price'] == row['close']


def test_frozen_identity_is_required(monkeypatch, tmp_path, frozen):
    import json
    (tmp_path / 'manifest.json').write_text(json.dumps({'source': frozen['dataset']['source']}))
    identity = {key: frozen['dataset'][key] for key in ('data_version', 'bars_sha256', 'acquired_at')}
    identity['bars_sha256'] = 'different'
    monkeypatch.setattr(gp, 'load_hourly', lambda _: ([], identity))
    with pytest.raises(ValueError, match='bars_sha256'):
        gp.load_frozen_market(tmp_path, frozen)


def test_funding_economics_are_not_silently_accepted(market, frozen):
    frozen = deepcopy(frozen)
    frozen['costs']['funding'] = 'REPLAY'
    with pytest.raises(ValueError, match='funding-free'):
        replay(market, frozen)
