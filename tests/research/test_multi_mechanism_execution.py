import pandas as pd
import pytest

from factorlab.research.multi_mechanism_execution import replay
from factorlab.errors import DataQualityError


def inputs():
    index = pd.date_range("2024-01-01", periods=4, freq="D", tz="UTC")
    frame = pd.DataFrame({"open": 100., "high": 100., "low": 100.,
                          "close": 100., "volume": 10000.}, index=index)
    bars = {s: frame.copy() for s in ("A", "B")}
    rules = {s: {"stepSize": ".01", "minQty": ".01", "minNotional": "1", "tickSize": ".01"} for s in bars}
    return index, bars, rules


def test_shared_budget_and_paid_exit():
    index, bars, rules = inputs()
    weights = pd.DataFrame({"A": [.5], "B": [.5]}, index=index[:1])
    result = replay(bars, weights, {}, rules, index[0], index[-1], slippage_bps=0, participation=1)
    buys = result["fills"].query("side == 'BUY'")
    assert buys.quantity.sum() == pytest.approx(99.95)
    assert result["metrics"]["fully_liquidated"]
    assert result["daily"].equity.iloc[-1] == pytest.approx(10000 - 2 * 99.95 * 100 * .0005)
    assert buys.timestamp.min() == index[1]


def test_funding_before_same_timestamp_sale():
    index, bars, rules = inputs()
    weights = pd.DataFrame({"A": [.5, 0], "B": [0, 0]}, index=index[:2])
    funding = {"A": pd.DataFrame({"timestamp": [index[1], index[2]],
                                  "rate": [.01, .01], "mark": [100, 100]})}
    result = replay(bars, weights, funding, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=0, participation=1)
    assert result["metrics"]["funding"] == -50
    assert result["daily"].equity.iloc[-1] == 9950


def test_known_volume_partial_fill_precision_and_residual():
    index, bars, rules = inputs()
    bars["A"]["volume"] = [1.234, 999999, 0, 0]
    weights = pd.DataFrame({"A": [1], "B": [0]}, index=index[:1])
    result = replay(bars, weights, {}, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=3, participation=1, fill_ratio=.5)
    fill = result["fills"].iloc[0]
    assert fill.timestamp == index[1]
    assert fill.quantity == .61
    assert fill.price == 100.03
    assert result["residuals"] == {"A": .61}
    assert not result["metrics"]["fully_liquidated"]
    assert any(isinstance(e, dict) and e["reason"] == "final_liquidation" for e in result["audit"])


def test_distinct_funding_types_keep_event_marks_and_identity():
    index, bars, rules = inputs()
    weights = pd.DataFrame({'A': [.5], 'B': [0]}, index=index[:1])
    funding = {'A': pd.DataFrame({'timestamp': [index[2], index[2]],
        'rate': [.01, -.02], 'mark': [100, 200], 'rate_type': ['Regular', 'Special']})}
    result = replay(bars, weights, funding, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=0, participation=1, observer=lambda _: None,
                    funding_economics='linear_scenario')
    assert result['metrics']['funding'] == 150
    snapshots = [s for s in result['snapshots'] if s['phase'] == 'funding']
    assert {s['rate_type'] for s in snapshots} == {'Regular', 'Special'}
    assert {s['mark'] for s in snapshots} == {100, 200}
    assert len({s['event_identity'] for s in snapshots}) == 2
    assert result['metrics']['funding_economics'] == 'linear_scenario'
    with pytest.raises(ValueError, match='explicit linear_scenario'):
        replay(bars, weights, funding, rules, index[0], index[-1])


@pytest.mark.parametrize('rate', [float('nan'), float('inf'), '-Infinity', 'bad'])
def test_invalid_funding_rate_rejected(rate):
    index, bars, rules = inputs()
    funding = {'A': pd.DataFrame({'timestamp': [index[2]], 'rate': [rate], 'mark': [100]})}
    with pytest.raises(DataQualityError):
        replay(bars, pd.DataFrame({'A': [.5], 'B': [0]}, index=index[:1]),
               funding, rules, index[0], index[-1])


def test_reject_leverage():
    index, bars, rules = inputs()
    with pytest.raises(ValueError, match="gross"):
        replay(bars, pd.DataFrame({"A": [1], "B": [.1]}, index=index[:1]), {}, rules, index[0], index[-1])
