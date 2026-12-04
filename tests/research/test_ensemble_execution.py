"""Calendar, tie-rule and cash-account counterexamples for ensemble execution."""
import numpy as np
import pandas as pd
import pytest

from factorlab.application.prediction_ensemble import construct_ensemble_targets, execute_ensemble
from factorlab.cross_market.synthetic import build_us
from factorlab.errors import SchemaError
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation


def scores(dates):
    return pd.DataFrame([dict(date=d, symbol=s, score=1., status="AVAILABLE")
                         for d in dates for s in ("A", "B", "C")])


def test_predeclared_ties_reuse_selector_without_changing_scores():
    dates = pd.bdate_range("2024-06-03", periods=3)
    data = scores(dates)
    canonical = construct_ensemble_targets(data, dates, top_k=2, rebalance_every=1)
    reverse = construct_ensemble_targets(data.sample(frac=1, random_state=4), dates,
                                         top_k=2, rebalance_every=1, tie_order="reverse")
    assert canonical.symbol.tolist() == ["A", "B"] * 3
    assert reverse.symbol.tolist() == ["C", "B"] * 3
    assert canonical.score.eq(1).all() and reverse.score.eq(1).all()
    assert reverse.target_weight.eq(.5).all()


@pytest.mark.parametrize("missing_position", [0, 2])
def test_missing_scheduled_days_fail_without_shifting_anchor(missing_position):
    dates = pd.bdate_range("2024-06-03", periods=5)
    data = scores(dates.delete(missing_position))
    with pytest.raises(SchemaError, match="finite-score count 0"):
        construct_ensemble_targets(data, dates, top_k=2, rebalance_every=2)


def test_missing_unscheduled_day_does_not_shift_schedule():
    dates = pd.bdate_range("2024-06-03", periods=5)
    selected = construct_ensemble_targets(scores(dates.delete(1)), dates,
                                          top_k=2, rebalance_every=2)
    assert selected.date.drop_duplicates().tolist() == dates[::2].tolist()


def test_sparse_and_unavailable_cross_sections_fail():
    dates = pd.bdate_range("2024-06-03", periods=2)
    data = scores(dates)
    data.loc[data.symbol.ne("A"), "status"] = "MISSING"
    with pytest.raises(SchemaError, match="finite-score count 1"):
        construct_ensemble_targets(data, dates, top_k=2)


def test_existing_engine_cash_holdings_cost_and_nav_reconcile():
    bars, adapter = build_us(start="2024-06-03", end="2024-06-14", count=8)
    dates = adapter.calendar.sessions("2024-06-03", "2024-06-14").index
    signal_dates = dates[:-1]
    ids = ["fixture:US:0", "fixture:US:1"]
    data = pd.DataFrame([dict(date=d, symbol=s, score=float((i % 2) == j), status="AVAILABLE")
                         for i, d in enumerate(signal_dates) for j, s in enumerate(ids)])
    benchmark = pd.DataFrame(dict(date=dates, benchmark_nav=1., benchmark_return=0.))
    evaluation = ResearchEvaluation(EvaluationContext("fixture", "fixture", "return", "return",
        "cash", tuple(dates.strftime("%Y-%m-%d")), 1))
    result = execute_ensemble(data, adapter=adapter, bars=bars, signal_dates=signal_dates,
        start=dates[0], end=dates[-1], benchmark=benchmark, evaluator=evaluation,
        initial_cash=10_000, top_k=1, rebalance_every=1)
    daily, trades = result.daily, result.execution.trades
    np.testing.assert_allclose(daily.strategy_nav * 10_000,
        daily.cash + daily.market_value + daily.dividend_receivable)
    signed = np.where(trades.side.eq("buy"), -1., 1.) * trades.quantity * trades.price - trades.fee
    flows = pd.Series(signed.to_numpy(), index=trades.date).groupby(level=0).sum()
    np.testing.assert_allclose(daily.cash, 10_000 + daily.date.map(flows).fillna(0).cumsum())
    assert daily.transaction_cost.sum() == pytest.approx(trades.fee.sum())
    assert daily.iloc[0].holdings == 0
    assert trades.date.min() == dates[1]
    assert (daily.available_cash <= daily.cash + 1e-8).all()
    assert daily.unsettled_cash.gt(0).any()
    assert result.evaluation.kind == "portfolio"
