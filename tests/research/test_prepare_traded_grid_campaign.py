"""Focused frozen-design translation and certified schema admission checks."""
from dataclasses import asdict
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.strategies.grid import GridConfig
from tools.research.prepare_traded_grid_campaign import collector_bars, executable_spec, prepare


ROOT = Path(__file__).resolve().parents[2]


def frozen():
    grid = dict(mode='geometric', lower=163.472, upper=245.208, levels=8,
        initial_price=204.34, initial_cash=1000, initial_inventory=0, quantity=10,
        max_inventory=100, max_cash_committed=1000, max_turnover=10, max_drawdown=.2,
        breakout='pause', order_ttl=100, expiry_reseed_limit=20, expiry_reseed_interval=100,
        atr_window=72, atr_multiplier=1, rebuild_threshold=2, min_rebuild_interval=72)
    return dict(study_id='frozen', qualification='CONDITIONAL_HISTORICAL_REUSE_NOT_NEW_OOS',
        symbol='NVDAUSDT', window=['2026-05-14T00:00:00Z', '2026-08-12T00:00:00Z'],
        train=['2026-05-14T00:00:00Z', '2026-06-13T00:00:00Z'],
        validation=['2026-06-13T00:00:00Z', '2026-07-13T00:00:00Z'],
        test=['2026-07-13T00:00:00Z', '2026-08-12T00:00:00Z'], original_grid=grid,
        rules=dict(quantity_unit='0.01', step_size='0.01', tick_size='0.01',
                   min_quantity='0.01', min_notional='5'),
        execution=dict(capital=1000, fee_bps=4, slippage_bps=6, participation=.01,
                       terminal_liquidation=False, geometry='retain_original_absolute_bounds_and_anchor_no_state_rebuild'),
        regime=dict(trend_window=168, volatility_window=24, trend_quantile=.33,
                    volatility_quantile=.5, minimum_fit_observations=100),
        state_rules=dict(minimum_validation_state_observations=24),
        candidate_entry_factors=[.5, .75, 1.0], candidate_high_volatility_risk_multipliers=[.5, .75, 1.0],
        low_volatility_risk_multiplier=1, arms=dict.fromkeys(['A', 'B', 'C', 'D', 'STATIC']),
        inference=dict(alternative='greater', alpha=.05, primary_family=['grid:D-A'],
            secondary_family=['B-A', 'C-A', 'D-B', 'D-C', 'D-STATIC'], confidence_level=.95,
            hac_lags=5, moving_block_days=5, bootstrap_repetitions=2000,
            minimum_daily_observations=20, seed=19101, stationary_mean_block_days=5,
            validation_overfitting=dict(partitions=6, benchmark_annual_sharpe=1,
                                       scope='each_actual_validation_search_family_only')),
        source=dict(snapshot='certified', data_version='original'), selection={}, funding_overlay={},
        no_test_rescue=True, production_execution=False)


def test_exact_native_config_and_frozen_inference():
    protocol = frozen()
    template = json.loads((ROOT / 'configs/research/p19_06_regime_optimization.json').read_text())
    spec = executable_spec(protocol, template, 'portable-version')
    assert spec['grid']['config'] == asdict(GridConfig(**protocol['original_grid'], fee_bps=4, slippage_bps=6))
    assert spec['grid']['config']['quantity'] == 10
    assert spec['grid']['config']['max_inventory'] == 100
    assert spec['grid']['config']['expiry_reseed_limit'] == 20
    assert spec['grid']['rules'] == protocol['rules']
    assert spec['grid']['funding'] is False
    assert spec['engines'] == ['grid']
    assert spec['folds'] == [dict(id='f1', **{key: protocol[key] for key in ('train', 'validation', 'test')})]
    assert spec['primary']['holm_family'] == ['grid:D-A']
    assert spec['inference']['hac_lags'] == 5
    assert spec['inference']['bootstrap_block_days'] == 5
    assert spec['inference']['min_valid_days'] == 20
    assert spec['overfitting']['partitions'] == 6
    assert spec['source_provenance']['source'] == protocol['source']
    assert spec['qualification'] == protocol['qualification']
    assert template['grid']['half_width'] == .2


def test_preserve_observed_schema_and_closed_time():
    protocol = frozen()
    times = pd.date_range(*protocol['window'], freq='h', inclusive='left')
    bars = pd.DataFrame(dict(open_time=times,
        close_time=times + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1),
        open='204.34', high='205', low='204', close='204.50', volume='27.13',
        quote_volume='5548.085', trade_count=23, taker_buy_volume='12.34',
        taker_buy_quote_volume='2523.53'))
    pd.testing.assert_frame_equal(collector_bars(bars, protocol), bars)
    with pytest.raises(ValueError, match='lack observed'):
        collector_bars(bars.drop(columns='volume'), protocol)
    with pytest.raises(ValueError, match='calendar'):
        collector_bars(bars.iloc[1:], protocol)
    invalid = bars.copy()
    invalid.loc[0, 'close_time'] = times[0]
    with pytest.raises(ValueError, match='close times'):
        collector_bars(invalid, protocol)


def test_full_commit_required_before_any_output(tmp_path):
    with pytest.raises(ValueError, match='full pinned'):
        prepare('missing', 'missing', 'missing', tmp_path / 'output', '433cd82')
    assert not (tmp_path / 'output').exists()
