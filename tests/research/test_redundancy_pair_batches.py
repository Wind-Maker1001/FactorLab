from itertools import combinations

import numpy as np
import pandas as pd

from factorlab.exploratory.factor_discovery.redundancy import diagnose_redundancy
from factorlab.exploratory.factor_discovery.contracts import DiscoveryConfig


def test_pair_batch_boundaries_preserve_missing_masks_and_daily_evidence():
    random = np.random.default_rng(4)
    names = [f'f{i}' for i in range(66)]
    values = random.normal(size=(24, len(names)))
    values[::3, 0] = np.nan
    values[:, 64] = values[:, 0]
    values[:, 65] = values[:, 0]
    values[0, 65] = 1.
    values[:, 1] = np.inf
    values[:, 2] = -np.inf
    frame = pd.DataFrame(values, columns=names)
    frame['date'] = pd.Timestamp('2020-01-02')
    frame['symbol'] = [f's{i}' for i in range(len(frame))]
    config = DiscoveryConfig(development_start='2020-01-01', development_end='2020-01-31', seed=4)
    summary, daily = diagnose_redundancy(frame, names[:65], names[65:], config)
    compact, no_daily = diagnose_redundancy(frame, names[:65], names[65:], config, summary_only=True)
    pd.testing.assert_frame_equal(summary, compact, check_exact=True)
    assert no_daily.empty
    assert list(zip(daily.left, daily.right)) == list(combinations(names, 2))
    for row in daily.itertuples():
        a, b = frame[row.left].to_numpy(), frame[row.right].to_numpy()
        finite_a, finite_b = np.isfinite(a), np.isfinite(b)
        paired = finite_a & finite_b
        assert row.observations == paired.sum()
        assert row.pair_coverage == paired.mean()
        assert row.same_values_and_missing_mask == (
            np.array_equal(finite_a, finite_b)
            and np.array_equal(a[paired], b[paired])
        )
    evidence = summary.set_index(['left', 'right'])
    assert evidence.loc[('f0', 'f64'), 'exact_values_and_missing_mask']
    assert not evidence.loc[('f0', 'f65'), 'exact_values_and_missing_mask']
