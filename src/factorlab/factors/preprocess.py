"""Daily cross-sectional winsorisation and standardisation."""

from typing import Iterable, List

import numpy as np
import pandas as pd

from factorlab.errors import ConfigurationError, SchemaError


def _mad_zscore(
    values: pd.Series, mad_multiplier: float, minimum_count: int
) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)
    finite = numeric.dropna()
    if len(finite) < minimum_count:
        return pd.Series(np.nan, index=values.index, dtype=float)
    median = finite.median()
    mad = (finite - median).abs().median()
    clipped = numeric.copy()
    if pd.notna(mad) and mad > 0:
        bound = mad_multiplier * 1.4826 * mad
        clipped = clipped.clip(lower=median - bound, upper=median + bound)
    mean = clipped.mean(skipna=True)
    standard_deviation = clipped.std(skipna=True, ddof=0)
    if pd.isna(standard_deviation):
        return pd.Series(np.nan, index=values.index, dtype=float)
    if standard_deviation == 0:
        result = pd.Series(np.nan, index=values.index, dtype=float)
        result.loc[clipped.notna()] = 0.0
        return result
    return (clipped - mean) / standard_deviation


def preprocess_wide(values, *, method, lower_quantile, upper_quantile, minimum_count=1):
    """Vectorized timestamp-by-asset quantile preprocessing without imputation.

    Unlike the long-form API, this preserves an explicit missing calendar and
    offers centered ranks as well as population-standardized scores. A constant
    cross-section has zero standardized scores, not predictive dispersion.
    """
    if method not in {'rank', 'zscore'}:
        raise ConfigurationError('Wide preprocessing method must be rank or zscore')
    if not 0 <= lower_quantile < upper_quantile <= 1 or minimum_count < 1:
        raise ConfigurationError('Invalid quantiles or minimum cross-section count')
    values = values.replace([np.inf, -np.inf], np.nan)
    enough = values.notna().sum(axis=1).ge(minimum_count)
    values = values.where(enough, axis=0)
    clipped = values.clip(lower=values.quantile(lower_quantile, axis=1),
                          upper=values.quantile(upper_quantile, axis=1), axis=0)
    if method == 'rank':
        return clipped.rank(axis=1, pct=True) - .5
    deviation = clipped.std(axis=1, ddof=0)
    result = clipped.sub(clipped.mean(axis=1), axis=0).div(deviation.replace(0, np.nan), axis=0)
    return result.mask(deviation.eq(0), 0., axis=0).where(clipped.notna())


def preprocess_cross_sections(
    frame: pd.DataFrame,
    factor_names: Iterable[str],
    method: str = "mad",
    mad_multiplier: float = 5.0,
    lower_quantile: float = 0.01,
    upper_quantile: float = 0.99,
    minimum_count: int = 20,
    raw_prefix: str = "raw_",
) -> pd.DataFrame:
    """Preprocess each date independently, preserving raw factor columns."""

    names: List[str] = list(factor_names)
    missing = set(["date"] + names).difference(frame.columns)
    if missing:
        raise SchemaError("Preprocess input missing columns %s" % sorted(missing))
    if method == "none":
        raw = frame.loc[:, names].add_prefix(raw_prefix)
        return pd.concat([frame.copy(), raw], axis=1)
    if method not in {"mad", "quantile"}:
        raise ConfigurationError("Winsorization method must be mad, quantile or none")
    if minimum_count < 1:
        raise ConfigurationError("minimum_count must be positive")
    if not 0 <= lower_quantile < upper_quantile <= 1:
        raise ConfigurationError("Invalid winsorization quantiles")
    result = frame.copy()
    # TODO: batch raw/processed column assembly; 78-factor runs fragment this frame.
    for name in names:
        result[raw_prefix + name] = result[name]
        if method == "mad":
            result[name] = result.groupby("date", sort=False, group_keys=False)[name].transform(
                lambda values: _mad_zscore(values, mad_multiplier, minimum_count)
            )
        else:
            def quantile_zscore(values: pd.Series) -> pd.Series:
                numeric = pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)
                if numeric.notna().sum() < minimum_count:
                    return pd.Series(np.nan, index=values.index, dtype=float)
                lower = numeric.quantile(lower_quantile)
                upper = numeric.quantile(upper_quantile)
                clipped = numeric.clip(lower=lower, upper=upper)
                deviation = clipped.std(skipna=True, ddof=0)
                if deviation == 0:
                    output = pd.Series(np.nan, index=values.index, dtype=float)
                    output.loc[clipped.notna()] = 0.0
                    return output
                return (clipped - clipped.mean(skipna=True)) / deviation

            result[name] = result.groupby("date", sort=False, group_keys=False)[name].transform(
                quantile_zscore
            )
    return result
