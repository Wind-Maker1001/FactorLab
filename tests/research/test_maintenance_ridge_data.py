import pandas as pd
import pytest

from factorlab.experiments.maintenance import NotReady
from factorlab.experiments.maintenance_ridge_data import extend_history


def chart(adjusted):
    timestamps = [int(pd.Timestamp(day, tz='America/New_York').replace(hour=9, minute=30).timestamp())
                  for day in ['2026-11-20', '2026-11-23', '2026-12-01']]
    return {'chart': {'error': None, 'result': [dict(timestamp=timestamps, indicators=dict(
        quote=[dict(open=[10., 11., 12.], high=[11., 12., 13.], low=[9., 10., 11.],
                    close=[10., 11., 12.], volume=[100, 110, 120])], adjclose=[dict(adjclose=adjusted)]))]}}


def baseline():
    return pd.DataFrame(dict(open=[10., 11.], high=[11., 12.], low=[9., 10.],
                             close=[20., 22.], volume=[100, 110], factor=[2., 2.]),
                        index=pd.to_datetime(['2026-11-20', '2026-11-23']))


def test_anchor_append_preserves_original_history():
    old = baseline()
    result = extend_history(old, chart([5., 5.5, 6.]), '2026-12-01')
    pd.testing.assert_frame_equal(result.iloc[:2], old)
    assert result.iloc[-1]['close'] == 24.
    assert result.iloc[-1]['factor'] == 2.
    assert result.iloc[-1]['open'] == 12.


def test_inconsistent_adjustment_rejected():
    with pytest.raises(ValueError, match='inconsistent'):
        extend_history(baseline(), chart([5., 6., 6.]), '2026-12-01')


def test_missing_monthly_close_waits():
    with pytest.raises(NotReady, match='has not arrived'):
        extend_history(baseline(), chart([5., 5.5, None]), '2026-12-01')
