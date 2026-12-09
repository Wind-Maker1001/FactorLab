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


def test_direct_shared_rejects_first_record_before_provider_creation(monkeypatch):
    import factorlab.research.external_validation.shared_portfolio as shared

    def unexpected_provider(*args, **kwargs):
        pytest.fail('provider constructed before prior-session admission')

    monkeypatch.setattr(shared, 'build_signal_provider', unexpected_provider)
    with pytest.raises(ValueError, match='prior warmup session'):
        shared.simulate_alpaca_shared_account(
            strategies=('one',), allocation_weights={'one': 1.}, market=market({}, {}),
            package_dir=Path('.'), window_name='first', start='2024-01-02', end='2024-01-03')
    assert simulate(market({}, {}), [DEFAULT_TICKERS[0]])['fills'] == 1


def test_invalid_open_does_not_consume_valid_buy_cash():
    a, b = DEFAULT_TICKERS[:2]
    result = simulate(market({a: np.nan, b: 30}, {}), [a, b])
    assert result['daily_nav'].iloc[0] == pytest.approx(100 / 3)
    assert result['fees'] == 0
    assert result['fills'] == 1
    assert result['cash_contention_events'] == 1


@pytest.mark.parametrize('bad_rate', [None, 'NaN', 'Infinity', 'bad'])
def test_grid_proxy_rejects_invalid_funding_summary(tmp_path, bad_rate):
    import json
    from factorlab.research.external_validation.config import ExternalValidationConfig
    from factorlab.research.external_validation.shared_portfolio import _evaluate_binance_isolated_account_and_cross_exchange

    bars = tmp_path / 'bars.parquet'
    pd.DataFrame({'close': [200., 198., 202.]},
                 index=pd.date_range('2024-01-02', periods=3, freq='h', tz='UTC')).to_parquet(bars)
    funding = tmp_path / 'funding.json'
    funding.write_text(json.dumps([{'rate': bad_rate}]))
    from dataclasses import replace
    config = ExternalValidationConfig()
    config = replace(config, packages=replace(config.packages,
                     binance_nvda_bars=str(bars), binance_nvda_funding=str(funding)))
    with pytest.raises((ValueError, TypeError)):
        _evaluate_binance_isolated_account_and_cross_exchange(
            config=config, alpaca_target_nav=None, alpaca_v179_nav=pd.Series(dtype=float))


def test_proxy_receipt_discloses_model_and_excludes_full_cost_ranking(tmp_path):
    from factorlab.research.external_validation.config import ExternalValidationConfig
    from factorlab.research.external_validation.shared_portfolio import _evaluate_binance_isolated_account_and_cross_exchange

    dates = pd.date_range('2024-01-02', '2024-01-05 23:00', freq='h', tz='UTC')
    bars = tmp_path / 'bars.parquet'
    pd.DataFrame({'close': np.resize([200., 198., 202.], len(dates))}, index=dates).to_parquet(bars)
    funding = tmp_path / 'funding.json'
    funding.write_text('[{"rate": 0.01}]')
    from dataclasses import replace
    config = ExternalValidationConfig()
    config = replace(config, packages=replace(config.packages,
                     binance_nvda_bars=str(bars), binance_nvda_funding=str(funding)))
    nav = pd.Series([100., 101., 102., 103.], index=pd.date_range('2024-01-02', periods=4))
    result = _evaluate_binance_isolated_account_and_cross_exchange(
        config=config, alpaca_target_nav=None, alpaca_v179_nav=nav)
    contract = result['binance_grid_standalone_overlap']['model_contract']
    assert contract['quantity_cap'] == .04
    assert contract['funding_included'] is False
    assert result['funding_events'] == 1
    for row in result['isolated_cross_exchange_aggregation']:
        assert row['full_cost_strategy_ranking_eligible'] is (row['initial_binance_weight'] == 0.)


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
