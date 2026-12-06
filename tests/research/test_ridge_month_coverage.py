"""Missing inference months are distinct from declared training warm-up."""
import pandas as pd
import pytest

from factorlab.strategies.qlib_blend_ridge import (
    ModelArtifactStaleError, select_causal_month_model,
)


def artifact():
    return dict(covered_end='2026-12-04', insufficient_months=['2025-01'], models={
        month: dict(effective_from_signal_date=effective, train_cutoff=cutoff)
        for month, effective, cutoff in (
            ('2025-12', '2025-12-01', '2025-11-21'),
            ('2026-12', '2026-12-01', '2026-11-23'),
        )})


def test_missing_interior_month_is_not_warmup():
    with pytest.raises(ModelArtifactStaleError, match='2026-05'):
        select_causal_month_model(artifact(), pd.Timestamp('2026-05-04'))


def test_declared_and_initial_warmup_remain_legal():
    for day in ('2025-01-02', '2025-02-03'):
        _, model = select_causal_month_model(artifact(), pd.Timestamp(day))
        assert model is None


def test_current_month_and_explicit_non_strict_policy():
    value = artifact()
    _, model = select_causal_month_model(value, pd.Timestamp('2026-12-04'))
    assert model is value['models']['2026-12']
    month, model = select_causal_month_model(value, pd.Timestamp('2026-05-04'), strict_month_coverage=False)
    assert month == '2025-12'
    assert model is value['models']['2025-12']


def test_target_month_training_preserves_full_window_and_causality():
    import numpy as np
    from factorlab.strategies.qlib_blend_ridge import train_monthly_ridge_artifact

    dates = pd.bdate_range('2022-01-03', periods=850)
    rng = np.random.default_rng(71)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(.0002, .012, (850, 2)), axis=0)),
                         index=dates, columns=['AAPL', 'QQQ'])
    benchmark = pd.Series(100 * np.exp(np.cumsum(rng.normal(.0001, .01, 850))), index=dates)
    month = str(dates[-30].to_period('M'))
    first = dates[dates.to_period('M') == pd.Period(month)][0]
    frozen = train_monthly_ridge_artifact(close.loc[:first], benchmark.loc[:first], target_month=month)
    perturbed = close.copy()
    perturbed.loc[perturbed.index > first] *= 4
    later = benchmark.copy()
    later.loc[later.index > first] *= 3
    revised = train_monthly_ridge_artifact(perturbed, later, target_month=month)
    assert list(frozen['models']) == [month]
    for field in ('scaler_mean', 'scaler_scale', 'ridge_coef', 'ridge_intercept'):
        np.testing.assert_allclose(frozen['models'][month][field], revised['models'][month][field], atol=1e-9, rtol=0)
    for field in ('train_start', 'train_cutoff', 'train_days', 'train_rows', 'label_maturity_date'):
        assert frozen['models'][month][field] == revised['models'][month][field]
    entry = frozen['models'][month]
    position = dates.get_loc(first)
    assert entry['train_start'] == str(dates[position - 508].date())
    assert entry['train_cutoff'] == str(dates[position - 5].date())
    assert entry['label_maturity_date'] == str(first.date())
    assert entry['train_days'] == 504
    assert frozen['eligible_symbols'] == ['AAPL', 'QQQ']

    from copy import deepcopy
    from factorlab.strategies.qlib_blend_ridge import (
        append_monthly_ridge_artifact, canonical_artifact_digest, ModelArtifactError,
    )
    merged = append_monthly_ridge_artifact(frozen, frozen, provenance={'source_identity': 'same-input'})
    assert merged['models'] == frozen['models']
    changed = deepcopy(frozen)
    changed['models'][month]['ridge_intercept'] += .01
    changed['artifact_sha256'] = canonical_artifact_digest(changed)
    with pytest.raises(ModelArtifactError, match='cannot replace frozen historical month'):
        append_monthly_ridge_artifact(frozen, changed, provenance={})
    changed = deepcopy(frozen)
    changed['eligible_symbols'] = ['QQQ', 'AAPL']
    changed['artifact_sha256'] = canonical_artifact_digest(changed)
    with pytest.raises(ModelArtifactError, match='eligible_symbols'):
        append_monthly_ridge_artifact(frozen, changed, provenance={})
