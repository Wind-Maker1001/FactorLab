"""Test-only prefix invariance; callers supply financial availability semantics."""
from copy import deepcopy

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal, assert_series_equal


def assert_history_equal(expected, actual, cutoff, *, times=None, rtol=1e-9, atol=1e-11):
    """Compare outputs through cutoff, including labels and missingness.

    Array outputs require explicit decision times. Mapping outputs are compared
    recursively, allowing existing multi-factor and panel consumers unchanged.
    """
    if isinstance(expected, dict):
        assert expected.keys() == actual.keys(), 'historical output keys changed'
        for key in expected:
            assert_history_equal(expected[key], actual[key], cutoff, times=times,
                                 rtol=rtol, atol=atol)
        return
    if isinstance(expected, (pd.Series, pd.DataFrame)):
        before = expected.loc[expected.index <= cutoff]
        after = actual.loc[actual.index <= cutoff]
        compare = assert_series_equal if isinstance(before, pd.Series) else assert_frame_equal
        compare(before, after, check_exact=False, rtol=rtol, atol=atol)
    else:
        expected_times = np.asarray(times)[:len(expected)]
        actual_times = np.asarray(times)[:len(actual)]
        before = np.asarray(expected)[expected_times <= cutoff]
        after = np.asarray(actual)[actual_times <= cutoff]
        np.testing.assert_allclose(after, before, rtol=rtol, atol=atol, equal_nan=True)


def assert_causal(compute, data, cutoff, perturb, *, times=None):
    """Run independent evaluations; perturb must preserve all available inputs.

    Stateful predictors must be fitted legally before this call and evaluate
    with cloned frozen state. Truncation/append adapters own array alignment.
    """
    expected = compute(deepcopy(data))
    changed = perturb(deepcopy(data), cutoff)
    actual = compute(changed)
    assert_history_equal(expected, actual, cutoff, times=times)


def future_variants(values, cutoff, *, available_at=None):
    """Pandas future perturbations using availability, not observation time.

    Appending requires the caller's calendar and schema, so is an explicit
    caller adapter rather than fabricated timestamps in this helper.
    """
    availability = values.index if available_at is None else available_at
    future = np.asarray(availability > cutoff)
    yield 'truncate', values.loc[~future].copy()
    replaced = values.copy()
    replaced.loc[future] = values.loc[future] * 17 + 103
    yield 'replace', replaced
    missing = values.copy()
    missing.loc[future] = np.nan
    yield 'missing', missing
    outliers = values.copy()
    outliers.loc[future] = 1e12
    yield 'outliers', outliers
