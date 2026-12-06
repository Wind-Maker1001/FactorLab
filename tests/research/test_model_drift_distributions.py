import json
import math

import numpy as np
import pandas as pd
import pytest

from factorlab.research.model_drift.distributions import DistributionReference, diagnose, fit_reference


def panel(values, symbols=None, columns=None):
    values = np.asarray(values, dtype=float)
    if values.ndim == 1:
        values = values[:, None]
    symbols = symbols or ['A'] * len(values)
    return pd.DataFrame(values, columns=columns or ['x'], index=pd.MultiIndex.from_arrays(
        [pd.date_range('2020-01-01', periods=len(values)), symbols], names=['date', 'symbol']))


def reference(frame, **kwargs):
    return fit_reference(frame, feature_id='features-v1', data_id='train-v1',
        train_start='2020-01-01', train_end='2020-12-31', min_samples=2, bins=2, **kwargs)


def test_analytic_distances_and_frozen_bins():
    ref = reference(panel([0, 1, 2, 3]))
    result = diagnose(ref, panel([2, 3, 4, 5]), expected_assets=['A'])['overall']['x']
    # Exact transport on equally weighted samples pairs sorted order statistics.
    assert result['wasserstein'] == pytest.approx(2.)
    support = [0, 1, 2, 3, 4, 5]
    independent_ks = max(abs(sum(x <= t for x in [0, 1, 2, 3])/4
                             - sum(x <= t for x in [2, 3, 4, 5])/4) for t in support)
    assert result['ks_distance'] == independent_ks == .5
    p, q = [.5, .5], [.1, .9]  # Training pseudocount .5, n=4.
    assert result['psi'] == pytest.approx(sum((b-a)*math.log(b/a) for a, b in zip(p, q)))
    assert result['ks_p_value'] is None
    assert result['normalized_wasserstein'] == pytest.approx(2/math.sqrt(1.25))
    assert ref.to_dict()['statistics']['x']['interior_edges'] == [1.5]
    assert diagnose(ref, panel([2, 3, 4, 5]), expected_assets=['A'], iid=True)['overall']['x']['ks_p_value'] is not None


def test_unequal_sample_transport_independent_integral():
    x, y = [0., 1., 4.], [1., 2., 3., 5.]
    support = sorted(set(x+y))
    expected = sum((b-a)*abs(sum(t <= a for t in x)/len(x)-sum(t <= a for t in y)/len(y))
                   for a, b in zip(support, support[1:]))
    result = diagnose(reference(panel(x)), panel(y), expected_assets=['A'])['overall']['x']
    assert result['wasserstein'] == pytest.approx(expected)


def test_identity_round_trip_and_order_invariance():
    frame = panel([[1, 2], [3, 1], [2, 4]], columns=['x', 'y'])
    ref = reference(frame)
    other = reference(frame.iloc[::-1, ::-1])
    assert ref.reference_id == other.reference_id
    restored = DistributionReference.from_dict(json.loads(json.dumps(ref.to_dict(), allow_nan=False)))
    assert restored.reference_id == ref.reference_id
    assert diagnose(ref, frame, expected_assets=['A']) == diagnose(ref, frame.iloc[::-1, ::-1], expected_assets=['A'])
    mutated = ref.to_dict()
    mutated['statistics']['x']['mean'] = 0
    with pytest.raises(ValueError, match='inconsistent'):
        DistributionReference.from_dict(mutated)


def test_constant_missing_empty_and_nonfinite():
    ref = reference(panel([1, 1, np.nan, np.inf]))
    result = diagnose(ref, panel([2, 2, np.nan, -np.inf]), expected_assets=['A'])['overall']['x']
    assert result['status'] == 'CONSTANT_REFERENCE'
    assert result['psi'] is None and result['normalized_wasserstein'] is None
    assert result['wasserstein'] == 1
    assert result['current']['missing_rate'] == .25
    assert result['current']['nonfinite_rate'] == .25
    empty = panel([])
    result = diagnose(ref, empty, expected_assets=['A'])
    assert result['overall']['x']['status'] == 'INSUFFICIENT_DATA'
    assert result['universe']['expected_missing'] == ['A']
    empty_ref = reference(empty)
    assert DistributionReference.from_dict(empty_ref.to_dict()).reference_id == empty_ref.reference_id
    assert diagnose(empty_ref, empty, expected_assets=[])['correlation']['status'] == 'NOT_COMPUTABLE'
    json.dumps(result, allow_nan=False)


def test_units_do_not_change_normalized_distance_or_psi():
    train, current = panel([1, 2, 3, 4]), panel([2, 3, 4, 5])
    original = diagnose(reference(train), current, expected_assets=['A'])['overall']['x']
    scaled = diagnose(reference(train*1000), current*1000, expected_assets=['A'])['overall']['x']
    assert scaled['wasserstein'] == pytest.approx(original['wasserstein']*1000)
    assert scaled['normalized_wasserstein'] == pytest.approx(original['normalized_wasserstein'])
    assert scaled['psi'] == pytest.approx(original['psi'])


def test_composition_vs_within_security_and_daily_coverage():
    ref = reference(panel([0, 0, 10, 10], ['A', 'A', 'B', 'B']))
    current = panel([0, 0, 100, 100], ['A', 'A', 'C', 'C'])
    result = diagnose(ref, current, expected_assets=['A', 'B', 'C'])
    assert result['overall']['x']['wasserstein'] == 45
    assert result['common_security']['features']['x']['wasserstein'] == 0
    assert result['within_security']['A']['x']['wasserstein'] == 0
    assert result['common_security']['qualification'] == 'CONDITIONAL_OBSERVED_INTERSECTION'
    assert result['universe']['entered'] == ['C'] and result['universe']['exited'] == ['B']
    assert result['universe']['daily_coverage'][0]['observed_coverage'] == pytest.approx(1/3)


def test_correlation_change_and_pairwise_coverage():
    train = panel([[0, 0], [1, 1], [2, 2], [3, 3]], columns=['x', 'y'])
    current = panel([[0, 3], [1, 2], [2, 1], [3, 0]], columns=['x', 'y'])
    result = diagnose(reference(train), current, expected_assets=['A'])
    assert result['correlation']['rms_change'] == pytest.approx(2.)
    assert result['correlation']['pairs'][0]['current_pairs'] == 4
    missing = current.copy()
    missing['y'] = np.nan
    assert diagnose(reference(train), missing, expected_assets=['A'])['correlation']['status'] == 'NOT_COMPUTABLE'


def test_extreme_finite_values_report_unrepresentable_variance():
    ref = reference(panel([-1e308, -5e307, 5e307, 1e308]))
    result = diagnose(ref, panel([-1e308, -5e307, 5e307, 1e308]), expected_assets=['A'])
    feature = result['overall']['x']
    assert feature['wasserstein'] == 0 and feature['ks_distance'] == 0
    assert feature['reference']['mean'] == 0
    assert feature['reference']['variance'] is None
    assert feature['reference']['variance_status'] == 'NOT_COMPUTABLE'
    json.dumps(result, allow_nan=False)


def test_training_window_and_feature_contract():
    with pytest.raises(ValueError, match='outside training'):
        fit_reference(panel([1, 2]), feature_id='x', data_id='d', train_start='2020-02-01', train_end='2021-01-01')
    ref = reference(panel([1, 2]))
    with pytest.raises(ValueError, match='Feature identity'):
        diagnose(ref, panel([1, 2], columns=['z']), expected_assets=['A'])
    with pytest.raises(ValueError, match='Unique expected'):
        diagnose(ref, panel([1, 2]), expected_assets=['A', 'A'])
    with pytest.raises(ValueError, match='pseudocount'):
        reference(panel([1, 2]), smoothing=0)
