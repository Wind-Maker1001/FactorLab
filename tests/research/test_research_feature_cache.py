from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.cross_sectional_factors import definitions, factors, market_breadth
from factorlab.research.feature_cache import FeatureCache
from factorlab.research.multi_mechanism_signals import candidates, target_weights, target_weights_batch


CONTEXT = dict(source='recorded_fixture', frequency='1h', calendar='UTC_24_7',
               prices='raw', availability='AFTER_CLOSE_NEXT_OPEN')


def panel(periods=2600):
    index = pd.date_range('2024-01-01', periods=periods, freq='h', tz='UTC')
    rng = np.random.default_rng(1403)
    bars, funding = {}, {}
    for symbol in ['A', 'B', 'C']:
        close = 100 * np.exp(np.cumsum(rng.normal(0, .005, len(index))))
        bars[symbol] = pd.DataFrame(dict(open=close, high=close*1.01, low=close*.99,
            close=close, volume=rng.uniform(100, 500, len(index)),
            quote_volume=rng.uniform(10000, 50000, len(index))), index=index)
        funding[symbol] = pd.DataFrame(dict(timestamp=index[::8],
            rate=rng.normal(0, .0001, len(index[::8])), mark=100.))
    return ResearchPanel(bars, funding, {}, [])


def subset(p, stop):
    return ResearchPanel({s: f.iloc[:stop].copy() for s, f in p.bars.items()},
                         p.funding, p.metadata, p.qualification)


def cache(root, version='v1', **context):
    return FeatureCache(root, dataset_version=version, context=CONTEXT | context)


def assert_outputs(actual, expected):
    assert actual.keys() == expected.keys()
    for key in actual:
        assert_frame_equal(actual[key], expected[key], rtol=1e-10, atol=1e-12, obj=key)


def test_all_factors_cold_hot_append_and_nested_warmup(tmp_path):
    p = panel()
    eligible = p.field('close').notna()
    initial = subset(p, 2300)
    first = cache(tmp_path)
    before = factors(initial, eligible.iloc[:2300], definitions(), cache=first)
    assert first.stats['misses'] == len(definitions())
    hot = cache(tmp_path)
    assert_outputs(factors(initial, eligible.iloc[:2300], definitions(), cache=hot), before)
    assert hot.stats['disk_hits'] == len(definitions())
    updated = cache(tmp_path, 'v2')
    actual = factors(p, eligible, definitions(), cache=updated)
    expected = factors(p, eligible, definitions())
    assert_outputs(actual, expected)
    assert updated.stats['reused_rows'] > 0
    assert updated.stats['computed_rows'] < len(eligible)*len(definitions())
    assert_outputs({k: v.iloc[:2300] for k, v in actual.items()}, before)


def test_historical_price_eligibility_and_funding_revision(tmp_path):
    p = panel()
    eligible = p.field('close').notna()
    factors(p, eligible, definitions(), cache=cache(tmp_path))
    p.bars['A'].loc[p.bars['A'].index[1000], 'close'] *= 1.2
    eligible.iloc[1100, 1] = False
    p.funding['C'].loc[200, 'rate'] += .001
    updated = cache(tmp_path, 'revised')
    assert_outputs(factors(p, eligible, definitions(), cache=updated),
                   factors(p, eligible, definitions()))
    assert any(e['reason'] == 'REVISED_PARTITION_RECOMPUTE' for e in updated.events)


def test_batch_shares_primitives_but_not_funding_decisions(tmp_path):
    p = panel(1500)
    close = p.field('close')
    funding = close * 0 - .001
    expected = {c['id']: target_weights(close, c, funding) for c in candidates()}
    first = cache(tmp_path)
    actual = target_weights_batch(close, candidates(), funding, cache=first)
    assert_outputs(actual, expected)
    assert first.stats['memory_hits'] > first.stats['misses']
    second = cache(tmp_path)
    other = target_weights_batch(close, candidates(), -funding, cache=second)
    assert second.stats['misses'] == 0
    assert other['funding_filter_24_168'].sum().sum() == 0
    assert actual['funding_filter_24_168'].sum().sum() > 0


def test_context_asset_order_and_parameter_isolation(tmp_path):
    prices = panel(1000).field('close')
    candidate = candidates()[0]
    target_weights(prices, candidate, cache=cache(tmp_path))
    changed = cache(tmp_path, calendar='OTHER_CALENDAR')
    target_weights(prices, candidate, cache=changed)
    assert changed.stats['disk_hits'] == 0
    reordered = cache(tmp_path)
    target_weights(prices.iloc[:, ::-1], candidate, cache=reordered)
    assert reordered.stats['disk_hits'] == 0
    with pytest.raises(ValueError, match='unknown active'):
        target_weights(prices, candidate | dict(vol_target=.4), cache=cache(tmp_path))


def test_future_changes_do_not_change_past_and_missing_hours_remain_missing(tmp_path):
    p = panel()
    p.bars['B'].iloc[900, :] = np.nan
    eligible = p.field('close').notna()
    before = factors(subset(p, 1800), eligible.iloc[:1800], definitions(), cache=cache(tmp_path))
    p.bars['A'].iloc[1800:, :] *= 2
    after = factors(p, eligible, definitions(), cache=cache(tmp_path, 'future'))
    assert_outputs(before, {k: f.iloc[:1800] for k, f in after.items()})
    assert pd.isna(after['momentum_24'].iloc[900, 1])


def test_new_receipt_version_with_identical_inputs_does_not_recompute(tmp_path):
    prices = panel(1000).field('close')
    first = cache(tmp_path).session({'close': prices})
    expected = first.get('same_inputs_v1', {}, lambda data: data['close'].rolling(24).mean(), lookback=24)
    second_cache = cache(tmp_path, 'new-receipts-same-observations')
    second = second_cache.session({'close': prices})
    def must_not_compute(_):
        raise AssertionError('verified identical observations must be reused')
    assert_frame_equal(second.get('same_inputs_v1', {}, must_not_compute, lookback=24), expected)
    assert second_cache.stats['computed_rows'] == 0


def test_breadth_excludes_missing_ineligible_assets_and_uses_only_past(tmp_path):
    p = panel(1000)
    eligible = p.field('close').notna()
    eligible.loc[:, 'C'] = False
    p.bars['B'].iloc[100, :] = np.nan
    actual = market_breadth(p, eligible, cache=cache(tmp_path))
    assert_frame_equal(actual, market_breadth(p, eligible))
    assert_frame_equal(actual, market_breadth(p, eligible, cache=cache(tmp_path)))
    ret = p.field('close').pct_change(fill_method=None)
    assert actual.iloc[100, 0] == float(ret.iloc[100, 0] > 0)
    assert_frame_equal(actual.iloc[:500], market_breadth(subset(p, 500), eligible.iloc[:500]))


def test_single_flight_corruption_and_defensive_returns(tmp_path):
    frame = panel(1000).field('close')
    count = []

    def run():
        session = cache(tmp_path).session({'close': frame})
        def compute(data):
            count.append(1)
            return data['close'].rolling(24).mean()
        result = session.get('test_mean_v1', {}, compute, lookback=24)
        result.iloc[-1, 0] = -99
        return session.get('test_mean_v1', {}, compute, lookback=24)

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda _: run(), range(2)))
    assert len(count) == 1
    assert result[0].iloc[-1, 0] > 0
    artifact = next(tmp_path.glob('*/*.parquet'))
    artifact.write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='checksum'):
        run()
