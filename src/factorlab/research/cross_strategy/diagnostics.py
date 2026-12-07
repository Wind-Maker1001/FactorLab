"""Operator-based Euler risk and actual-position cross-strategy diagnostics."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from factorlab.compute.operators import rolling_covariance_matrix
from factorlab.metrics.risk import compound_nav, maximum_drawdown
from factorlab.portfolio.risk import DenseRisk, StatisticalRisk, estimate_risk
from factorlab.research.monte_carlo import _loss_tail

from .contracts import AlignedReturns, AccountEquity, StrategyInput, unique_account_equity


@dataclass(frozen=True)
class VolatilityContributions:
    status: str
    volatility: float
    marginal: pd.Series
    component: pd.Series
    percent: pd.Series


def volatility_contributions(risk: DenseRisk | StatisticalRisk, weights: pd.Series) -> VolatilityContributions:
    if not weights.index.is_unique or set(weights.index) != set(risk.symbols):
        raise ValueError("weights must match all risk symbols")
    vector = weights.reindex(risk.symbols).to_numpy(dtype=float)
    if not np.isfinite(vector).all():
        raise ValueError("weights must be finite")
    variance = risk.variance(vector)
    sigma = float(np.sqrt(max(variance, 0.)))
    if sigma == 0:
        undefined = pd.Series(np.nan, index=risk.symbols)
        return VolatilityContributions("UNDEFINED_ZERO_VOLATILITY", sigma, undefined,
                                       undefined.copy(), undefined.copy())
    marginal = pd.Series(risk.matvec(vector) / sigma, index=risk.symbols)
    component = marginal * pd.Series(vector, index=risk.symbols)
    return VolatilityContributions("QUALIFIED", sigma, marginal, component, component / sigma)


def diagnose_returns(panel: AlignedReturns, weights: pd.Series, *, rolling_window: int = 20,
                     confidence: float = .95) -> dict:
    """One-period empirical tails; no pairwise deletion or synthetic zero returns."""
    if rolling_window < 2 or not 0 < confidence < 1:
        raise ValueError("rolling window >= 2 and confidence in (0,1) required")
    frame = panel.returns
    if not weights.index.is_unique or set(weights.index) != set(frame.columns):
        raise ValueError("weights must match all declared strategies")
    if panel.status != "QUALIFIED" or len(frame) < 2 or not np.isfinite(frame.to_numpy(dtype=float)).all():
        return {"status": "DATA_LIMITED", "strategy_statuses": panel.statuses.copy(),
                "observations": len(frame)}
    vector = weights.reindex(frame.columns).to_numpy(dtype=float)
    if not np.isfinite(vector).all():
        raise ValueError("weights must be finite")
    risk = estimate_risk(frame, return_period=panel.return_period)
    contributions = volatility_contributions(risk, weights)
    portfolio = frame.to_numpy() @ vector
    var, cvar = _loss_tail(-portfolio, confidence)
    losses = frame.lt(0).astype(float)
    thresholds = frame.quantile(1-confidence)
    tails = frame.le(thresholds).astype(float)
    tail_counts = tails.sum()
    conditional = tails.T @ tails
    conditional = conditional.div(tail_counts.replace(0, np.nan), axis=0)
    absolute = np.abs(vector)
    total = absolute.sum()
    return {"status": "QUALIFIED", "observations": len(frame), "risk": risk,
            "contributions": contributions, "correlation": frame.corr(),
            "rolling_covariance": rolling_covariance_matrix(frame, rolling_window),
            "rolling_correlation": frame.rolling(rolling_window, min_periods=rolling_window).corr(),
            "rolling_status": "QUALIFIED" if len(frame) >= rolling_window else "DATA_LIMITED",
            "var": var, "cvar": cvar, "confidence": confidence,
            "maximum_drawdown": maximum_drawdown(compound_nav(portfolio)),
            "common_loss_probability": losses.T @ losses / len(frame),
            "all_loss_probability": float(frame.lt(0).all(axis=1).mean()),
            "tail_dependence": conditional, "tail_counts": tail_counts,
            "tail_status": "DATA_LIMITED" if (tail_counts < 2).any() else "QUALIFIED",
            "strategy_concentration_hhi": float(np.square(absolute / total).sum()) if total else np.nan}


def aggregate_exposures(strategies: list[StrategyInput] | tuple[StrategyInput, ...],
                        accounts: list[AccountEquity] | tuple[AccountEquity, ...], *, at,
                        asset_metadata: pd.DataFrame | None = None,
                        economic_loadings: pd.DataFrame | None = None,
                        asset_metadata_as_of=None, economic_loadings_as_of=None) -> dict:
    """Signed market values; gross keeps offsetting executed books before netting.

    Each position frame is a complete timestamped snapshot. Economic loadings are
    supplied asset-by-economic-factor sensitivities, never statistical PCA labels.
    """
    unique_account_equity(accounts)
    labels = [strategy.identity.label for strategy in strategies]
    if len(set(labels)) != len(labels):
        raise ValueError("duplicate strategy identity")
    cutoff = pd.Timestamp(at)
    for data, release, label in ((asset_metadata, asset_metadata_as_of, 'asset metadata'),
                                  (economic_loadings, economic_loadings_as_of, 'economic loadings')):
        if data is not None and (release is None or pd.isna(pd.Timestamp(release))
                                 or pd.Timestamp(release) > cutoff):
            raise ValueError(label+' requires an available as-of no later than the exposure snapshot')
    account_map = {a.account_id: a for a in accounts}
    currencies = {a.currency for a in accounts}
    statuses, records = {}, []
    for strategy in strategies:
        label = strategy.identity.label
        positions = strategy.actual_positions
        if strategy.account_id not in account_map:
            raise ValueError("strategy account equity missing")
        if positions is None:
            statuses[label] = "UNAVAILABLE_ACTUAL_POSITIONS"
            continue
        positions = positions.copy()
        positions["timestamp"] = pd.to_datetime(positions["timestamp"])
        positions["available_at"] = pd.to_datetime(positions["available_at"])
        eligible = positions.loc[(positions.timestamp <= cutoff) & (positions.available_at <= cutoff)]
        if eligible.empty:
            statuses[label] = "UNAVAILABLE_ACTUAL_POSITIONS"
            continue
        snapshot_time = eligible.timestamp.max()
        snapshot = positions.loc[positions.timestamp == snapshot_time]
        if (snapshot.available_at > cutoff).any() or snapshot.available_at.isna().any():
            statuses[label] = "UNAVAILABLE_INCOMPLETE_SNAPSHOT"
            continue
        if not set(snapshot.currency).issubset(currencies) or len(currencies) != 1:
            raise ValueError("positions require explicit common-currency valuation")
        numeric = snapshot[["quantity", "price", "multiplier"]].to_numpy(dtype=float)
        if not np.isfinite(numeric).all():
            statuses[label] = "UNAVAILABLE_POSITION_VALUATION"
            continue
        snapshot = snapshot.assign(strategy=label, market_value=np.prod(numeric, axis=1))
        records.append(snapshot)
        statuses[label] = "QUALIFIED"
    if any(v != "QUALIFIED" for v in statuses.values()):
        return {"status": "DATA_LIMITED", "strategy_statuses": statuses}
    if not records:
        return {"status": "UNAVAILABLE", "strategy_statuses": statuses}
    valuations = {}
    for account in accounts:
        eligible = account.equity.index[(account.equity.index <= cutoff) &
                    account.available_at.map(lambda x: pd.notna(x) and pd.Timestamp(x) <= cutoff).to_numpy()]
        if not len(eligible):
            return {"status": "DATA_LIMITED", "reason": "UNAVAILABLE_ACCOUNT_EQUITY"}
        valuations[account.account_id] = account.equity.loc[eligible[-1]]
    denominator = float(sum(valuations.values()))
    if not np.isfinite(denominator) or denominator <= 0:
        return {"status": "DATA_LIMITED", "reason": "UNDEFINED_EQUITY_DENOMINATOR"}
    positions = pd.concat(records, ignore_index=True)
    net = positions.groupby("asset").market_value.sum()
    gross = positions.assign(absolute=positions.market_value.abs()).groupby("asset").absolute.sum()
    total_gross = float(gross.sum())
    result = {"status": "QUALIFIED", "strategy_statuses": statuses, "equity": denominator,
              "asset_net": net, "asset_gross": gross, "net_exposure": float(net.sum()/denominator),
              "gross_exposure": total_gross/denominator,
              "asset_concentration_hhi": float(np.square(gross/total_gross).sum()) if total_gross else np.nan,
              "sector_status": "UNAVAILABLE", "market_status": "UNAVAILABLE",
              "economic_factor_status": "UNAVAILABLE"}
    if asset_metadata is not None:
        if not asset_metadata.index.is_unique:
            raise ValueError("asset metadata must have unique assets")
        metadata = asset_metadata.reindex(net.index)
        for dimension in ("sector", "market"):
            if dimension in metadata and metadata[dimension].notna().all():
                result[dimension + "_net"] = net.groupby(metadata[dimension]).sum()
                result[dimension + "_gross"] = gross.groupby(metadata[dimension]).sum()
                result[dimension + "_status"] = "QUALIFIED"
            else:
                result[dimension + "_status"] = "DATA_LIMITED"
    if economic_loadings is not None:
        if not economic_loadings.index.is_unique or not economic_loadings.columns.is_unique:
            raise ValueError("economic loadings require unique asset/factor labels")
        loadings = economic_loadings.reindex(net.index)
        if np.isfinite(loadings.to_numpy(dtype=float)).all():
            result["economic_factor_exposure"] = loadings.T @ net / denominator
            result["economic_factor_status"] = "QUALIFIED"
        else:
            result["economic_factor_status"] = "DATA_LIMITED"
    return result
