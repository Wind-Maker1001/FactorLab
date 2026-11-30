import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_benchmarks import benchmark_targets
from factorlab.research.cross_sectional_data import ResearchPanel


def test_benchmarks_obey_contemporaneous_admission_and_prefix_causality():
    index = pd.date_range('2024-01-01', periods=30*24, freq='h', tz='UTC')
    symbols = list('ABCDEF')
    bars, funding = {}, {}
    for offset, symbol in enumerate(symbols):
        price = 100*np.exp(np.arange(len(index))*(offset+1)*.00001)
        bars[symbol] = pd.DataFrame(dict(close=price), index=index)
        funding[symbol] = pd.DataFrame(dict(timestamp=index[::8], rate=(offset-3)*.0001, mark=100.))
    panel = ResearchPanel(bars, funding, {}, [])
    eligible = pd.DataFrame(True, index=index, columns=symbols)
    eligible.loc[:, 'F'] = False
    decisions = index[index.hour == 23]
    result = benchmark_targets(panel, eligible, symbols, decisions)
    assert set(result) == {'CASH', 'DYNAMIC_EQUAL_WEIGHT', 'DYNAMIC_INVERSE_VOLATILITY',
        'MOMENTUM_168_TOP5', 'FUNDING_LEVEL_BOTTOM5', 'P11_03_RELATIVE_STRENGTH_24_168'}
    for weights in result.values():
        assert weights.F.eq(0).all()
        assert weights.abs().sum(axis=1).le(.8+1e-12).all()
        assert np.isfinite(weights.to_numpy()).all()
    assert result['CASH'].eq(0).all().all()
    prefix = decisions[:20]
    truncated = ResearchPanel({s: f.loc[:prefix[-1]] for s, f in bars.items()},
        {s: f.loc[f.timestamp.le(prefix[-1])] for s, f in funding.items()}, {}, [])
    before = benchmark_targets(truncated, eligible.loc[:prefix[-1]], symbols, prefix)
    for name in result:
        pd.testing.assert_frame_equal(before[name], result[name].loc[prefix], check_exact=True)
