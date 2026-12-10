"""Synthetic integration fixtures for causal selection and financial replay."""
from __future__ import annotations


import json


import numpy as np


import pandas as pd


from factorlab.market.regime import RegimeSpecification, fit_regime_classifier


from factorlab.research.multi_mechanism_execution import replay


from factorlab.research.multi_mechanism_signals import candidates, target_weights


from factorlab.research.regime_optimization import ParameterMapping, parameter_mappings, select_candidates


def study_configuration():
    return dict(
        schema_version=1, study_id='synthetic-regime-contract',
        qualification='CONDITIONAL_SYNTHETIC', data_version='0' * 64,
        symbols=['BTCUSDT', 'ETHUSDT'], grid_symbol='BTCUSDT', regime_asset='BTCUSDT',
        regime=dict(trend_window=168, volatility_window=24, trend_quantile=.33,
                    volatility_quantile=.5, minimum_fit_observations=100),
        minimum_state_observations=24,
        selection_objective='maximum_mean_net_daily_account_return',
        tie_break='declared_candidate_order', grid_entry_factors=[.5, .75, 1.],
        signal_candidates=['dual_ma_24_168', 'dual_ma_72_504'],
        high_volatility_risk_multipliers=[.5, .75, 1.],
        low_volatility_risk_multiplier=1.,
        unknown_state='validation_selected_fixed_candidate_and_fixed_risk',
        arms=['A', 'B', 'C', 'D', 'STATIC'],
        execution=dict(capital=10000., fee_rate=.0003, slippage_bps=2.,
                       participation=.01, rebalance_hours=24, terminal_liquidation=False,
                       funding='historical_settlements_before_exact_tie_fills',
                       grid_execution='existing_close_quote_paper',
                       signal_execution='existing_next_bar_shared_account'),
        grid=dict(half_width=.2, levels=8, order_capital_fraction=.05,
                  inventory_capital_fraction=.9, max_turnover=10, max_drawdown=.2,
                  breakout='pause', budget_breach='EXISTING_FULL_POSITION_EXIT_NO_AUTO_RESTART',
                  geometry='common_fixed_anchor_at_prior_close_of_account_inception'),
        folds=[dict(id='f1', train=['2023-01-01T00:00:00Z', '2024-01-01T00:00:00Z'],
                    validation=['2024-01-01T00:00:00Z', '2024-03-01T00:00:00Z'],
                    test=['2024-03-01T00:00:00Z', '2024-07-01T00:00:00Z']),
               dict(id='f2', train=['2023-01-01T00:00:00Z', '2024-05-01T00:00:00Z'],
                    validation=['2024-05-01T00:00:00Z', '2024-07-01T00:00:00Z'],
                    test=['2024-07-01T00:00:00Z', '2024-11-01T00:00:00Z'])],
        primary=dict(contrast='D-A', statistic='mean_paired_daily_net_return',
                     alternative='greater', alpha=.05, holm_family=['grid:D-A', 'signal:D-A']),
        secondary_contrasts=['B-A', 'C-A', 'D-B', 'D-C', 'D-STATIC'],
        inference=dict(confidence_level=.95, hac_lags=20, bootstrap_block_days=20,
                       bootstrap_repetitions=2000, min_valid_days=60, min_coverage=.8,
                       holding_days=1, random_seed=1906),
        stationary_mean_block_length=20.,
        overfitting=dict(partitions=8, benchmark_annual_sharpe=1.,
                         actual_search_scope='per_fold_validation_mapping_family_only'),
        no_test_rescue=True, production_execution=False)


BARS = 2160


SPLIT = 720


def synthetic_close(seed: int, positive: bool) -> pd.Series:
    """Latent drift affects generated prices only, never classifier inputs."""
    rng = np.random.default_rng(seed)
    noise = rng.normal(0., .002, BARS)
    if positive:
        # Six alternating blocks per chronological partition, repeated without refitting.
        drift = np.where((np.arange(BARS) // 120) % 2 == 0, .0012, -.0012)
        noise = noise + drift
    return pd.Series(100. * np.exp(np.cumsum(noise)),
                     index=pd.date_range("2020-01-01", periods=BARS, freq="h", tz="UTC"), name="SYNTH")


def prepare(close: pd.Series):
    classifier = fit_regime_classifier(close.iloc[:SPLIT], RegimeSpecification(
        trend_window=24, volatility_window=24, minimum_fit_observations=100))
    states = classifier.transform(close)
    definition = next(item for item in candidates() if item["id"] == "dual_ma_24_168")
    targets = {"dual_ma_24_168": target_weights(close.to_frame(), definition),
               "CASH": target_weights(close.to_frame(), {"mechanism": "cash"})}
    return classifier, states, targets


def replay_mapping(close, states, targets, mapping, start, stop):
    opening = close.shift(1)
    opening.iloc[0] = close.iloc[0]
    frame = pd.DataFrame({"open": opening, "high": np.maximum(opening, close) * 1.0001,
                          "low": np.minimum(opening, close) * .9999, "close": close,
                          "volume": 1.e8})
    chosen = [mapping.resolve(trend, risk) for trend, risk in
              zip(states["trend"], states["volatility"])]
    weights = pd.DataFrame({"SYNTH": [targets[candidate].iloc[i, 0] * risk
                            for i, (candidate, risk) in enumerate(chosen)]}, index=close.index)
    rules = {"SYNTH": {"stepSize": ".000001", "minQty": ".000001",
                        "minNotional": "1", "tickSize": ".000001"}}
    result = replay({"SYNTH": frame}, weights, {}, rules, close.index[start], close.index[stop - 1],
                    fee_rate=.0005, slippage_bps=3, participation=1., output_level="standard")
    daily = result["daily"]["return"].copy()
    # Replay marks each completed daily account at its final hourly timestamp.
    daily.index = daily.index.normalize()
    daily.attrs = {key: value for key, value in result["metrics"].items()
                   if isinstance(value, (str, int, float, bool)) or value is None}
    return daily


def run_repetition(seed: int, positive: bool) -> dict:
    close = synthetic_close(seed, positive)
    classifier, states, targets = prepare(close)
    train_counts = states.iloc[:SPLIT]["trend"].value_counts()
    counts = {state: int(train_counts.get(state, 0)) for state in ("UP", "DOWN", "RANGE")}
    ids = ("dual_ma_24_168", "CASH")
    mappings = parameter_mappings(ids, ids[0], counts, 24)
    fixed = {key: ParameterMapping((key,) * 3, key) for key in ids}
    receipts = {"generator": f"seed={seed};positive={positive};bars={BARS}",
                "state_support": json.dumps({"counts": counts, "minimum": 24}, sort_keys=True),
                "costs": "fee=.0005;slippage_bps=3;production replay"}

    def select(family, scope):
        return select_candidates(family, lambda mapping: replay_mapping(
            close, states, targets, mapping, SPLIT, 2 * SPLIT),
            search_id=f"synthetic-{seed}-{scope}", scope=scope, window_id="validation",
            source_receipts=receipts)

    fixed_selection, mapped_selection = select(fixed, "fixed"), select(mappings, "mapped")
    fixed_test = replay_mapping(close, states, targets, fixed_selection.selected, 2 * SPLIT, BARS)
    mapped_test = replay_mapping(close, states, targets, mapped_selection.selected, 2 * SPLIT, BARS)
    paired = mapped_test - fixed_test
    return {"seed": seed, "positive": positive, "selected_fixed": fixed_selection.selected_id,
            "selected_mapping": mapped_selection.selected_id,
            "trend_mapping": list(mapped_selection.selected.trend_mapping),
            "state_counts": counts, "trend_threshold": classifier.trend_threshold,
            "volatility_threshold": classifier.volatility_threshold,
            "fixed_oos_mean": float(fixed_test.mean()), "mapped_oos_mean": float(mapped_test.mean()),
            "paired_mean_improvement": float(paired.mean()),
            "paired_daily_improvements": [float(value) for value in paired],
            "validation_candidates": list(mapped_selection.search.candidates)}


def summarize(records: list[dict]) -> dict:
    values = np.array([record["paired_mean_improvement"] for record in records])
    standard_error = float(values.std(ddof=1) / np.sqrt(len(values))) if len(values) > 1 else None
    mean = float(values.mean())
    successes = int((values > 0).sum())
    n = len(values)
    z = 1.96
    center = (successes / n + z * z / (2 * n)) / (1 + z * z / n)
    radius = z * np.sqrt(successes / n * (1 - successes / n) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return {"repetitions": n, "mean_paired_daily_improvement": mean,
            "standard_error_across_seeds": standard_error,
            "mean_normal_95_interval": None if standard_error is None else
                [mean - z * standard_error, mean + z * standard_error],
            "positive_improvement_count": successes, "positive_improvement_fraction": successes / n,
            "positive_fraction_wilson_95_interval": [float(center - radius), float(center + radius)],
            "negative_improvement_count": int((values < 0).sum()),
            "zero_improvement_count": int((values == 0).sum())}

