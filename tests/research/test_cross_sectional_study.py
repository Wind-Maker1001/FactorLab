import json

import numpy as np
import pandas as pd
import pytest

from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.cross_sectional_study import paired_ic, run_factor_study, window_labels


def test_paired_ranks_exclude_assets_without_outcomes():
    index = pd.date_range('2023-01-01', periods=1, tz='UTC')
    scores = pd.DataFrame([[1., 2., 50., 100.]], index=index)
    labels = pd.DataFrame([[1., 2., np.nan, 3.]], index=index)
    result = paired_ic(scores, labels, 3)
    assert result.rank_ic.iloc[0] == pytest.approx(1.)
    assert pd.isna(paired_ic(scores, labels, 4).rank_ic.iloc[0])


def test_unmatured_labels_preserve_calendar_missing_slots():
    index = pd.date_range('2023-01-01T23:00Z', periods=10, freq='D')
    labels = pd.DataFrame({'A': 1.}, index=index)
    result = window_labels(labels, ['2023-01-01T00:00Z', '2023-01-11T00:00Z'], 3)
    assert len(result) == 10
    assert result.iloc[-4:].isna().all().all()
    assert result.iloc[:6].notna().all().all()


def test_frozen_factor_pipeline_writes_pretest_selection_and_all_results(tmp_path):
    index = pd.date_range('2023-01-01', periods=240*24, freq='h', tz='UTC')
    bars, funding = {}, {}
    for n, symbol in enumerate(['A', 'B', 'C']):
        price = 100 + np.arange(len(index))*(n+1)*.001 + np.sin(np.arange(len(index))/50+n)
        bars[symbol] = pd.DataFrame(dict(open=price, high=price+1, low=price-1,
            close=price+.01, volume=100., quote_volume=10000.), index=index)
        funding[symbol] = pd.DataFrame(dict(timestamp=index[::8], rate=.001, mark=100.))
    panel = ResearchPanel(bars, funding, {}, [])
    contract = dict(contract_state='FROZEN_PRE_TEST', input_identity={'synthetic': True},
        historical_scope='2023-01-01T00:00:00+00:00/2023-08-29T00:00:00+00:00',
        universe=dict(min_history_hours=24, liquidity_hours=24, min_quote_volume=1,
            completeness_fraction=1., max_assets=3, min_assets=3),
        factor_processing=dict(decision_hour_utc=23, transforms=['rank'], winsor_quantile=.01,
            horizon_days=[1], groups=3),
        factor_definitions=[dict(id='momentum_24', kind='momentum', hours=24)],
        walk_forward=dict(initial_train_days=50, purge_days=7, validation_days=30,
            embargo_days=7, test_days=30, step_days=30),
        screening=dict(validation_min_days=20, validation_directional_rank_ic_min=0,
            validation_positive_ic_fraction_min=.5, max_absolute_pair_correlation=.8,
            max_factors_per_fold=1),
        inference=dict(confidence_level=.95, hac_lags=20, bootstrap_block_days=20,
            bootstrap_repetitions=100, min_valid_days=60, min_coverage=.8, random_seed=1))
    root = tmp_path/'study'
    summary = run_factor_study(panel, contract, root)
    assert set(summary.metric) == {'ic', 'rank_ic', 'top_bottom'}
    assert len(summary) == 3
    locks = json.loads((root/'validation-locks.json').read_text())
    assert len(locks) >= 2
    for lock in locks:
        assert lock['selection_source'] == 'MATURED_TRAIN_AND_VALIDATION_ONLY'
        assert (root/lock['fold']['id']/'validation-lock.json').exists()
    consumption = json.loads((root/'consumption-completed.json').read_text())
    assert consumption['primary_comparison_family'] == 3
    assert consumption['scope'] == 'HISTORICAL_OBSERVED_NOT_FRESH_OOS'
