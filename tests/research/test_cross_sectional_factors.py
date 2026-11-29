import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_data import ResearchPanel, eligibility, settled_funding
from factorlab.research.cross_sectional_factors import factors, forward_labels, mature_slice, transform


def panel(hours=1000):
    index = pd.date_range('2023-01-01', periods=hours, freq='h', tz='UTC')
    frames, funding = {}, {}
    for number, symbol in enumerate(['A', 'B', 'C']):
        price = 100 + np.arange(hours) * (.01 + number*.01)
        frames[symbol] = pd.DataFrame(dict(open=price, high=price+1, low=price-1,
            close=price+.1, volume=100., quote_volume=10000.), index=index)
        funding[symbol] = pd.DataFrame(dict(timestamp=index[::8], rate=.001, mark=price[::8]))
    return ResearchPanel(frames, funding, {}, [])


def test_forward_label_next_open_and_full_path_required():
    data = panel(100)
    label = forward_labels(data, 1)
    assert label.A.iloc[0] == data.bars['A'].open.iloc[25] / data.bars['A'].open.iloc[1] - 1
    data.bars['A'].loc[data.bars['A'].index[10], 'open'] = np.nan
    broken = forward_labels(data, 1)
    assert pd.isna(broken.A.iloc[0])
    assert broken.B.iloc[0] == label.B.iloc[0]
    assert broken.iloc[-25:].isna().all().all()


def test_label_must_mature_before_selection_boundary():
    data = panel(100)
    labels = forward_labels(data, 1)
    start, end = labels.index[0], labels.index[60]
    chosen = mature_slice(labels, start, end, 1)
    assert chosen.index[-1] == labels.index[34]
    assert (chosen.index + pd.Timedelta(hours=25) < end).all()


def test_settlement_at_execution_open_not_available_to_signal():
    data = panel(30)
    index = data.bars['A'].index
    data.funding['A'] = pd.DataFrame(dict(timestamp=[index[1], index[8]], rate=[.01, .9], mark=[100, 100]))
    known, cumulative = settled_funding(data, index)
    assert pd.isna(known.A.iloc[0])
    assert known.A.iloc[1] == .01
    assert known.A.iloc[7] == .01
    assert known.A.iloc[8] == .9
    assert cumulative.A.iloc[8] == .91


def test_dynamic_admission_never_fills_absent_assets_or_uses_future_turnover():
    data = panel(100)
    data.bars['C'].iloc[:50] = np.nan
    kwargs = dict(min_history_hours=24, liquidity_hours=24, min_quote_volume=1,
                  completeness_fraction=1., max_assets=3)
    actual = eligibility(data, **kwargs)
    assert not actual.C.iloc[:73].any()
    assert actual.C.iloc[73]
    original = actual.iloc[:80].copy()
    data.bars['B'].loc[data.bars['B'].index[80]:, 'quote_volume'] = 1e15
    pd.testing.assert_frame_equal(original, eligibility(data, **kwargs).iloc[:80])


def test_factors_and_transform_are_prefix_causal():
    data = panel()
    eligible = pd.DataFrame(True, index=data.bars['A'].index, columns=['A', 'B', 'C'])
    specs = [dict(id='momentum_24', kind='momentum', hours=24),
             dict(id='residual_reversal_24', kind='residual_reversal', hours=24),
             dict(id='funding_sum_24', kind='funding_sum', hours=24)]
    original = factors(data, eligible, specs)
    for frame in data.bars.values():
        frame.iloc[900:, frame.columns.get_loc('close')] *= 50
    for events in data.funding.values():
        events.loc[events.timestamp >= eligible.index[900], 'rate'] = 5
    changed = factors(data, eligible, specs)
    for name in original:
        pd.testing.assert_frame_equal(original[name].iloc[:900], changed[name].iloc[:900])
        x = transform(original[name], eligible, 'zscore', .01)
        y = transform(changed[name], eligible, 'zscore', .01)
        pd.testing.assert_frame_equal(x.iloc[:900], y.iloc[:900])
