"""Calendar and origin-inclusive risk checks for supplemental comparisons."""
import numpy as np
import pandas as pd
import pytest

from factorlab.research.champion import SelectionPolicy, benchmark_contrast
from factorlab.research.supplement_metrics import (
    benchmark_calendar, benchmark_valuation, return_metrics,
)


def test_origin_loss_is_included_in_drawdown():
    result = return_metrics([-.1, .05])
    assert result['max_drawdown'] == pytest.approx(.1)
    assert result['net_return'] == pytest.approx(-.055)


def test_terminated_benchmark_keeps_calendar_without_investment_inference(monkeypatch):
    from factorlab.research import champion
    dates = pd.date_range('2020-01-01', periods=600, freq='D', tz='UTC')
    rows = pd.DataFrame(dict(date=dates, strategy_return=np.tile(
        np.r_[np.zeros(20), np.full(40, np.nan)], 10),
        valuation_only=np.tile(np.r_[np.zeros(20, dtype=bool), np.ones(40, dtype=bool)], 10),
        equity=10000.))
    calendar = benchmark_calendar(rows, complete_days=600)
    left = calendar[['date']].assign(strategy_return=0.)
    monkeypatch.setattr(champion, 'paired_evidence', lambda *args: pytest.fail('noninvestable evidence'))
    monkeypatch.setattr(champion, 'objective', lambda *args: pytest.fail('noninvestable objective'))
    comparison = benchmark_contrast(left, calendar, SelectionPolicy(), 30)
    assert comparison['status'] == 'NONINVESTABLE_TERMINATED_BENCHMARK'
    assert comparison['family_size'] == 30
    assert len(calendar) == 600
    assert calendar.strategy_return.isna().sum() == 400
    for fold in range(10):
        valuation = benchmark_valuation(calendar.iloc[fold*60:(fold+1)*60], capital=10000.)
        assert valuation['valuation_only_days'] == 40
        assert valuation['terminal_pnl_usdt'] == 0.
        assert valuation['interpretation'] == 'Unresolved obligation valuation, not investment performance'


@pytest.mark.parametrize('mutate', [lambda rows: rows.iloc[:-1],
    lambda rows: pd.concat([rows.iloc[:-1], rows.iloc[:1]])])
def test_incomplete_or_duplicate_benchmark_calendar_is_rejected(mutate):
    rows = pd.DataFrame(dict(date=pd.date_range('2020-01-01', periods=4), strategy_return=0.))
    with pytest.raises(ValueError, match='Incomplete supplemental calendar'):
        benchmark_calendar(mutate(rows), complete_days=4)
