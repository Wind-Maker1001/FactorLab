from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from factorlab.application.signal_propagation import pairwise_transmission
from factorlab.cross_market.data import CSVDataProvider
from factorlab.metrics.risk import calmar_ratio, compound_nav, drawdown_series, information_ratio, maximum_drawdown


def test_total_loss_preserves_drawdown():
    nav = compound_nav(np.array([-.2, -1.]))
    assert drawdown_series(nav).tolist() == pytest.approx([0., -.2, -1.])
    assert maximum_drawdown(nav) == -1.
    assert calmar_ratio([-.2, -1.], nav) == -1.
    assert drawdown_series([1., -.1]).isna().all()


def test_cagr_rejects_negative_equity_but_retains_absorbing_total_loss():
    from factorlab.metrics.risk import annualized_return

    for returns in ([-3., -3.], [.1, -1.01], [-1., -2.]):
        with pytest.raises(ValueError, match='simple returns >= -1'):
            annualized_return(returns)
    assert annualized_return([-.2, -1., .5]) == -1.
    with np.errstate(over='raise', invalid='raise'):
        assert annualized_return([2.] * 650 + [-1.]) == -1.
    assert annualized_return([.1, -.05], periods_per_year=2) == pytest.approx(.045)
    np.testing.assert_allclose(compound_nav(np.array([-3., -3.])), [1., -2., 4.])


def test_information_ratio_pairs_matching_dates():
    strategy = pd.Series([.02, .04, .08], index=pd.date_range('2024-01-02', periods=3))
    benchmark = pd.Series([.01, .02, .03], index=pd.date_range('2024-01-01', periods=3))
    expected = information_ratio(np.array([0., .01]), np.zeros(2))
    assert information_ratio(strategy, benchmark) == pytest.approx(expected)
    assert expected == pytest.approx(11.224972160321823)


def test_csv_generator_filter_survives_multiple_chunks(tmp_path):
    path = tmp_path / 'observations.csv'
    path.write_text('date,instrument_id\n2024-01-01,A\n2024-01-02,A\n', encoding='utf-8')
    provider = CSVDataProvider(path, {'date': 'date', 'instrument_id': 'instrument_id'}, 'fixture-v1')
    chunks = list(provider.batches('2024-01-01', '2024-01-02',
                                  instrument_ids=(value for value in ['A']), batch_size=1))
    assert [len(chunk) for chunk in chunks] == [1, 1]


def test_disjoint_targets_are_not_identical():
    signal, execution = pd.Timestamp('2024-01-01'), pd.Timestamp('2024-01-02')
    targets = {name: pd.DataFrame({'date': [signal], 'symbol': [symbol], 'target_weight': [.8]})
               for name, symbol in [('left', 'A'), ('right', 'B')]}
    executions = {}
    for name, symbol in [('left', 'A'), ('right', 'B')]:
        executions[name] = SimpleNamespace(
            trades=pd.DataFrame({'signal_date': [signal], 'symbol': [symbol], 'side': ['buy'], 'executed_shares': [8]}),
            target_comparison=pd.DataFrame({'signal_date': [signal], 'execution_date': [execution], 'symbol': [symbol], 'target_shares': [8]}),
            positions=pd.DataFrame({'date': [execution], 'symbol': [symbol], 'shares': [8]}),
            nav=pd.DataFrame({'date': [execution], 'strategy_nav': [1.]}))
    events, _ = pairwise_transmission(targets, executions)
    assert events.iloc[0].target_l1 == pytest.approx(1.6)
    assert events.iloc[0].target_changed
