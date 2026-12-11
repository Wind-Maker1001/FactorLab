"""Independent tail integration and real-column acceptance boundaries."""
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from factorlab.metrics.prediction import PredictionMetricError, _validate_numeric
from factorlab.metrics.risk import _loss_tail
from factorlab.research.monte_carlo import _loss_tail as mc_loss_tail
from factorlab.validation.walk_forward import WalkForwardRunError, _validate_numeric_column


def tail_reference(losses, confidence):
    """Integrate the descending empirical quantile function over its tail mass."""
    ordered = sorted(map(Fraction, losses), reverse=True)
    mass = (1 - confidence) * len(ordered)
    integral = sum(value * max(Fraction(0), min(Fraction(1), mass - rank))
                   for rank, value in enumerate(ordered))
    ascending = ordered[::-1]
    position = confidence * (len(ordered) - 1)
    left = int(position)
    right = min(left + 1, len(ordered) - 1)
    var = ascending[left] + (position - left) * (ascending[right] - ascending[left])
    return float(var), float(integral / mass)


@pytest.mark.parametrize('entry', [_loss_tail, mc_loss_tail])
@pytest.mark.parametrize('losses', [
    [0, 1, 2, 3], [-4, -3, -2, -1], [2, 2, 2, 2], [4],
    [0, 0, 1, 1, 3], [1e-200, 2e-200, 3e-200],
    [1e150, 2e150, 3e150],
])
@pytest.mark.parametrize('confidence', [Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), Fraction(19, 20), Fraction(99, 100)])
def test_tail_matches_rational_integral(entry, losses, confidence):
    np.testing.assert_allclose(entry(np.array(losses, dtype=float), float(confidence)),
                               tail_reference(losses, confidence), rtol=2e-14, atol=0)


@pytest.mark.parametrize('entry,error', [
    (_validate_numeric, PredictionMetricError),
    (_validate_numeric_column, WalkForwardRunError),
])
@pytest.mark.parametrize('allow_nan', [False, True])
@pytest.mark.parametrize('series,message', [
    (pd.Series([True, False]), 'numeric (not bool)'),
    (pd.Series([1 + 0j, 2 + 1j]), 'real-valued'),
    (pd.Series(['1', '2']), 'numeric (not bool)'),
    (pd.Series([1., np.inf]), 'infinity'),
    (pd.Series([1., -np.inf]), 'infinity'),
    (pd.Series([1., np.nan]), 'missing values'),
    (pd.Series([], dtype=float), None),
    (pd.Series([1, 2]), None),
    (pd.Series([1., 2.]), None),
    (pd.Series([1, pd.NA], dtype='Int64'), 'missing values'),
])
def test_real_column_boundary(entry, error, allow_nan, series, message):
    frame = pd.DataFrame({'value': series})
    if message == 'missing values' and allow_nan:
        message = None
    if message is None:
        entry(frame, 'value', allow_nan=allow_nan)
    else:
        with pytest.raises(error) as caught:
            entry(frame, 'value', allow_nan=allow_nan)
        prefix = 'value must be ' if message in ('numeric (not bool)', 'real-valued') else 'value must not contain '
        assert str(caught.value) == prefix + message
