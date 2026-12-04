"""RAW standard inputs retain temporal isolation across symbol partitions."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.factors.standard import compute

SPEC = spec_from_file_location('p20_study', Path(__file__).resolve().parents[2] /
                              'tools/validation/p20_01_real_study.py')
study = module_from_spec(SPEC)
SPEC.loader.exec_module(study)


@pytest.fixture
def panel():
    dates = pd.bdate_range('2020-01-01', periods=80)
    records = []
    for symbol, base in [('000001.SZ', 10), ('600000.SH', 20), ('600001.SH', 30)]:
        for i, day in enumerate(dates):
            close = base + i * .02 + np.sin(i) * .05
            records.append(dict(date=day, symbol=symbol, open=close - .01,
                high=close + .1, low=close - .1, close=close, volume=10000 + i * 100))
    return pd.DataFrame(records)


@pytest.mark.parametrize('preset,count', [('Alpha158', 157), ('Alpha360', 300)])
def test_raw_subset_and_partition_temporal_isolation(panel, preset, count):
    names = study.feature_subset(preset, ('open', 'high', 'low', 'close', 'volume'))
    assert len(names) == count
    assert not any('VWAP' in n for n in names)
    dense = compute(panel, names, preset=preset)
    partitioned = study.partition_compute(panel, names, preset=preset, symbols_per_partition=2)
    pd.testing.assert_frame_equal(dense, partitioned)
    cutoff = panel.date.unique()[65]
    changed = panel.copy()
    changed.loc[changed.date > cutoff, ['open', 'high', 'low', 'close', 'volume']] *= 2
    future = study.partition_compute(changed, names, preset=preset, symbols_per_partition=1)
    pd.testing.assert_frame_equal(dense.loc[panel.date <= cutoff], future.loc[panel.date <= cutoff])


def test_only_complete_qualified_intervals_selected():
    from types import SimpleNamespace
    adapter = SimpleNamespace(quality=dict(securities=[
        dict(symbol='complete', intervals=[dict(start='2015-01-01', end='2018-12-31')]),
        dict(symbol='gap', intervals=[dict(start='2015-01-01', end='2016-01-01'),
                                      dict(start='2016-01-03', end='2018-12-31')])]))
    assert study.eligible_symbols(adapter, '2015-01-05', '2018-12-28') == ['complete']
