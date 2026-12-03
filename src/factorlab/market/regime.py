"""CSI500 market-regime and trailing index features.

Every value emitted for signal date ``t`` is calculated from observations no
later than ``t``.  Missing prices are deliberately left missing; this module
never fills a market-data gap in either direction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from factorlab.compute.operators import returns, rolling_std

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_complex_dtype, is_numeric_dtype

from factorlab.data.schema import normalize_symbol
from factorlab.errors import SchemaError


CSI500_SYMBOL = "000905.SH"
MARKET_REGIMES = ("BULL", "BEAR", "SIDEWAYS")
MARKET_FEATURE_COLUMNS = (
    "date",
    "MARKET_REGIME",
    "INDEX_RET5",
    "INDEX_RET20",
    "INDEX_RET60",
    "INDEX_VOL20",
)
_SUPPORTED_PRICE_COLUMNS = ("adj_close", "close")


def _normalise_and_validate_dates(values: pd.Series) -> pd.Series:
    try:
        dates = pd.to_datetime(values, errors="raise")
    except (TypeError, ValueError) as exc:
        raise SchemaError("Benchmark date contains an invalid value") from exc
    if dates.isna().any():
        raise SchemaError("Benchmark date must not contain missing values")
    if getattr(dates.dt, "tz", None) is not None:
        raise SchemaError("Benchmark date must be timezone-naive")
    normalized = dates.dt.normalize().astype("datetime64[ns]")
    if not dates.equals(normalized):
        raise SchemaError("Benchmark date must contain trading dates at midnight")
    if normalized.duplicated().any():
        raise SchemaError("Benchmark contains duplicate dates")
    if not normalized.is_monotonic_increasing:
        raise SchemaError("Benchmark dates must be strictly increasing")
    return normalized


def _select_price_column(
    benchmark: pd.DataFrame, price_column: Optional[str]
) -> str:
    if price_column is not None:
        selected = str(price_column)
        if selected not in _SUPPORTED_PRICE_COLUMNS:
            raise SchemaError(
                "price_column must be one of %s"
                % ", ".join(_SUPPORTED_PRICE_COLUMNS)
            )
        if selected not in benchmark.columns:
            raise SchemaError("Benchmark missing price column: %s" % selected)
        return selected
    if "adj_close" in benchmark.columns:
        return "adj_close"
    if "close" in benchmark.columns:
        return "close"
    raise SchemaError("Benchmark must contain adj_close or close")


def _validate_price(values: pd.Series, column: str) -> pd.Series:
    if (
        not is_numeric_dtype(values.dtype)
        or is_bool_dtype(values.dtype)
        or is_complex_dtype(values.dtype)
    ):
        raise SchemaError("Benchmark %s must be real numeric data" % column)
    price = values.astype(float)
    finite_or_missing = np.isfinite(price.to_numpy()) | price.isna().to_numpy()
    if not finite_or_missing.all():
        raise SchemaError("Benchmark %s must not contain infinity" % column)
    if (price.dropna() <= 0.0).any():
        raise SchemaError("Benchmark %s must be positive when present" % column)
    return price


def _validate_symbol(benchmark: pd.DataFrame) -> None:
    if "symbol" not in benchmark.columns:
        return
    if benchmark["symbol"].isna().any():
        raise SchemaError("Benchmark symbol must not be missing")
    try:
        symbols = {normalize_symbol(value) for value in benchmark["symbol"].unique()}
    except SchemaError:
        raise
    except Exception as exc:  # pragma: no cover - defensive pandas wrapper
        raise SchemaError("Benchmark symbol normalization failed") from exc
    if symbols != {CSI500_SYMBOL}:
        raise SchemaError(
            "Market regime requires CSI500 benchmark symbol %s" % CSI500_SYMBOL
        )


def build_market_regime_features(
    benchmark: pd.DataFrame,
    price_column: Optional[str] = None,
) -> pd.DataFrame:
    """Build trailing CSI500 features and the BULL/BEAR/SIDEWAYS state.

    ``adj_close`` is preferred when both supported price columns are present;
    callers may explicitly request ``close``.  The choice applies to the whole
    series, so a missing adjusted price is never patched with a raw price.

    The first observations without a complete 60-session moving average meet
    neither BULL nor BEAR and are therefore classified as SIDEWAYS, matching
    the frozen rule that all remaining cases are SIDEWAYS.  Their unavailable
    return/volatility features remain ``NaN``.
    """

    if not isinstance(benchmark, pd.DataFrame):
        raise SchemaError("Benchmark must be a pandas DataFrame")
    if benchmark.empty:
        raise SchemaError("Benchmark must not be empty")
    if "date" not in benchmark.columns:
        raise SchemaError("Benchmark missing required column: date")

    selected_price = _select_price_column(benchmark, price_column)
    dates = _normalise_and_validate_dates(benchmark["date"])
    _validate_symbol(benchmark)
    close = _validate_price(benchmark[selected_price], selected_price)

    ma20 = close.rolling(20, min_periods=20).mean()
    ma60 = close.rolling(60, min_periods=60).mean()
    bull = (close > ma60) & (ma20 > ma60)
    bear = (close < ma60) & (ma20 < ma60)
    regimes = np.select(
        [bull.to_numpy(), bear.to_numpy()],
        ["BULL", "BEAR"],
        default="SIDEWAYS",
    )

    daily_return = close.pct_change(fill_method=None)
    result = pd.DataFrame(
        {
            "date": dates.to_numpy(),
            "MARKET_REGIME": regimes,
            "INDEX_RET5": close / close.shift(5) - 1.0,
            "INDEX_RET20": close / close.shift(20) - 1.0,
            "INDEX_RET60": close / close.shift(60) - 1.0,
            "INDEX_VOL20": daily_return.rolling(20, min_periods=20).std(ddof=1),
        }
    )
    return result.loc[:, list(MARKET_FEATURE_COLUMNS)].reset_index(drop=True)


def compute_market_regime(
    benchmark: pd.DataFrame,
    price_column: Optional[str] = None,
) -> pd.DataFrame:
    """Compatibility-friendly name for :func:`build_market_regime_features`."""

    return build_market_regime_features(benchmark, price_column=price_column)


@dataclass(frozen=True)
class RegimeSpecification:
    """Trailing observation windows and training-only empirical quantiles."""

    trend_window: int = 168
    volatility_window: int = 24
    trend_quantile: float = 0.33
    volatility_quantile: float = 0.5
    minimum_fit_observations: int = 100

    def __post_init__(self) -> None:
        for name, minimum in (("trend_window", 1), ("volatility_window", 2),
                              ("minimum_fit_observations", 1)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                raise ValueError(f"{name} must be an integer >= {minimum}")
        for name in ("trend_quantile", "volatility_quantile"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be finite and between zero and one")


def _regime_close(close: pd.Series) -> pd.Series:
    if not isinstance(close, pd.Series):
        raise SchemaError("close must be a pandas Series")
    if not isinstance(close.index, pd.DatetimeIndex):
        raise SchemaError("close must have a DatetimeIndex")
    if close.index.hasnans or not close.index.is_unique or not close.index.is_monotonic_increasing:
        raise SchemaError("close index must be nonmissing, unique and increasing")
    return _validate_price(close, "close")


def _regime_measures(close: pd.Series, spec: RegimeSpecification) -> pd.DataFrame:
    # Unrepresentable floating-point results are unavailable, not state labels.
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        momentum = returns(close, spec.trend_window)
        # A complete price window prevents endpoint returns bridging missing data.
        complete = close.rolling(spec.trend_window + 1).count().eq(spec.trend_window + 1)
        momentum = momentum.where(complete & np.isfinite(momentum))
        realized = rolling_std(returns(close), spec.volatility_window)
        realized = realized.where(np.isfinite(realized))
    return pd.DataFrame({"trend_strength": momentum, "realized_volatility": realized}, index=close.index)


@dataclass(frozen=True)
class FrozenRegimeClassifier:
    """Training-frozen thresholds; transform never fits or fills observations.

    Trend strength is the signed simple trailing return (not risk-normalized).
    Volatility is the unannualized sample standard deviation of simple returns.
    Exact band boundaries are RANGE; volatility equal to its threshold is LOW.
    Supply preceding history to transform when evaluation needs warm-up context.
    """

    trend_threshold: float
    volatility_threshold: float
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    spec: RegimeSpecification

    def transform(self, close: pd.Series) -> pd.DataFrame:
        measures = _regime_measures(_regime_close(close), self.spec)
        strength = measures["trend_strength"]
        realized = measures["realized_volatility"]
        trend = pd.Series("UNKNOWN", index=close.index, dtype=object)
        trend.loc[strength.notna()] = "RANGE"
        trend.loc[strength > self.trend_threshold] = "UP"
        trend.loc[strength < -self.trend_threshold] = "DOWN"
        volatility = pd.Series("UNKNOWN", index=close.index, dtype=object)
        volatility.loc[realized.notna()] = "LOW"
        volatility.loc[realized > self.volatility_threshold] = "HIGH"
        return pd.DataFrame({"trend": trend, "volatility": volatility,
                             "trend_strength": strength, "realized_volatility": realized}, index=close.index)


def fit_regime_classifier(
    close: pd.Series, spec: RegimeSpecification = RegimeSpecification(),
) -> FrozenRegimeClassifier:
    """Fit on explicitly supplied training prices only.

    Both measures must be available on at least minimum_fit_observations rows.
    Validation/test prices belong in transform, never in this function's input.
    """
    if not isinstance(spec, RegimeSpecification):
        raise TypeError("spec must be a RegimeSpecification")
    price = _regime_close(close)
    samples = _regime_measures(price, spec).dropna()
    if len(samples) < spec.minimum_fit_observations:
        raise ValueError("Insufficient valid trailing training observations")
    return FrozenRegimeClassifier(
        trend_threshold=float(samples["trend_strength"].abs().quantile(spec.trend_quantile)),
        volatility_threshold=float(samples["realized_volatility"].quantile(spec.volatility_quantile)),
        train_start=price.index[0], train_end=price.index[-1], spec=spec,
    )


def regime_diagnostics(states: pd.DataFrame) -> dict:
    """Per-axis counts, run lengths and adjacent known-state transitions.

    Durations are observation counts, including explicitly reported UNKNOWN
    runs. UNKNOWN breaks known runs and is never crossed by a transition.
    """
    if not isinstance(states, pd.DataFrame):
        raise ValueError("states must be a DataFrame")
    result = {}
    for axis, labels in (("trend", ("UP", "DOWN", "RANGE", "UNKNOWN")),
                         ("volatility", ("HIGH", "LOW", "UNKNOWN"))):
        if axis not in states or not states[axis].isin(labels).all():
            raise ValueError(f"states must contain valid {axis} labels, including UNKNOWN for missing states")
        values = states[axis]
        counts = {label: int(values.eq(label).sum()) for label in labels}
        durations = {label: [] for label in labels}
        transitions = {source: {target: 0 for target in labels[:-1]} for source in labels[:-1]}
        previous = None
        length = 0
        for value in values:
            if value == previous:
                length += 1
                continue
            if previous is not None:
                durations[previous].append(length)
                if previous != "UNKNOWN" and value != "UNKNOWN":
                    transitions[previous][value] += 1
            previous, length = value, 1
        if previous is not None:
            durations[previous].append(length)
        result[axis] = {"sample_counts": counts, "durations": durations, "transitions": transitions}
    return result


__all__ = [
    "RegimeSpecification",
    "FrozenRegimeClassifier",
    "fit_regime_classifier",
    "regime_diagnostics",
    "CSI500_SYMBOL",
    "MARKET_FEATURE_COLUMNS",
    "MARKET_REGIMES",
    "build_market_regime_features",
    "compute_market_regime",
]
