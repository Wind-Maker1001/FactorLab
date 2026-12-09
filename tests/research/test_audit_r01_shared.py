from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from factorlab.research.external_validation.replay import MarketPanel
from factorlab.research.external_validation.shared_portfolio import simulate_alpaca_shared_account
from factorlab.research.external_validation.config import DEFAULT_TICKERS


class Targets:
    def __init__(self, symbol):
        self.symbol = symbol

    def targets(self, previous, prices, valid, held):
        weights = pd.Series(0.0, index=DEFAULT_TICKERS)
        weights[self.symbol] = 1.0
        return weights


def market(openings, volumes):
    dates = pd.to_datetime(['2024-01-02', '2024-01-03'])
    close = pd.DataFrame(10.0, index=dates, columns=DEFAULT_TICKERS)
    opening = close.copy()
    volume = pd.DataFrame(100000.0, index=dates, columns=DEFAULT_TICKERS)
    for sym, value in openings.items():
        opening.loc[dates[1], sym] = value
    for sym, value in volumes.items():
        volume[sym] = value
    return MarketPanel(tickers=DEFAULT_TICKERS, close=close, opening=opening,
                       high=opening.combine(close, np.fmax),
                       low=opening.combine(close, np.fmin), volume=volume,
                       benchmark_close=pd.Series(100.0, index=dates),
                       source_dir='synthetic', benchmark_path='synthetic')


def simulate(panel, symbols):
    names = tuple(f's{i}' for i in range(len(symbols)))
    return simulate_alpaca_shared_account(
        strategies=names, allocation_weights={s: 1 / len(names) for s in names},
        market=panel, package_dir=Path('.'), window_name='test',
        start='2024-01-03', end='2024-01-03', initial_capital=100,
        fee_rate=0, account_gross_cap=1, max_symbol_weight=1,
        volume_cap_ratio=1, execution_order='proportional_cash',
        providers={s: Targets(sym) for s, sym in zip(names, symbols)},
    )


def test_invalid_open_does_not_consume_valid_buy_cash():
    a, b = DEFAULT_TICKERS[:2]
    result = simulate(market({a: np.nan, b: 30}, {}), [a, b])
    assert result['daily_nav'].iloc[0] == pytest.approx(100 / 3)
    assert result['fees'] == 0
    assert result['fills'] == 1
    assert result['cash_contention_events'] == 1


def test_shared_symbol_capacity_precedes_cash_allocation():
    a, b = DEFAULT_TICKERS[:2]
    result = simulate(market({a: 20, b: 20}, {a: 2}), [a, a, b])
    # A gets 2 shares of aggregate capacity, not 2 per sleeve. Demand is
    # 40 + 200/3; the common cash scale is 15/16.
    assert result['daily_nav'].iloc[0] == pytest.approx(50)
    assert result['cash_contention_events'] == 1


@pytest.mark.parametrize('calibration_end,eligible', [('2022-12-30', True), ('2023-01-03', False)])
def test_calibration_must_precede_application_for_causal_ranking(monkeypatch, calibration_end, eligible):
    import factorlab.research.external_validation.shared_portfolio as shared
    from factorlab.research.external_validation.config import ExternalValidationConfig

    config = ExternalValidationConfig()
    base = {}
    panels = {}
    for window, start in [('target', '2023-01-03'), ('twenty', '2006-11-20'), ('dev_b', calibration_end)]:
        dates = pd.bdate_range(start, periods=2) if window != 'dev_b' else pd.bdate_range(end=start, periods=2)
        for strategy in config.strategies:
            base[strategy, window, 'normal'] = SimpleNamespace(daily=pd.DataFrame(
                {'net_daily': [.01, -.01], 'nav': [101., 99.99]}, index=dates))
        panels[window] = SimpleNamespace(benchmark_close=pd.Series([100., 101.], index=dates))

    def replay(**kwargs):
        dates = base['v69', kwargs['window_name'], 'normal'].daily.index
        return {'window': kwargs['window_name'], 'daily_returns': pd.Series([.01, -.01], index=dates),
                'daily_nav': pd.Series([101., 99.99], index=dates), 'cagr': 0., 'max_dd': -.01}

    monkeypatch.setattr(shared, 'simulate_alpaca_shared_account', replay)
    monkeypatch.setattr(shared, 'build_signal_provider', lambda *args, **kwargs: None)
    monkeypatch.setattr(shared, 'verify_pr260_shared_capital_policy_contract', lambda **kwargs: {})
    monkeypatch.setattr(shared, '_evaluate_binance_isolated_account_and_cross_exchange', lambda **kwargs: {})
    result = shared.run_shared_account_study(config, panels, base)
    rows = {(row['window'], row['scheme']): row for row in result['alpaca_shared_account_schemes']}
    assert rows['target', 'risk_budget_inv_vol_3']['causal_ranking_eligible'] is eligible
    control = rows['twenty', 'risk_budget_inv_vol_3']
    assert control['result_role'] == 'noncausal_calibration_control'
    assert {'window': 'twenty', 'scheme': 'risk_budget_inv_vol_3'} not in result['alpaca_causal_ranking_candidates']
