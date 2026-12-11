"""Aligned numeric market inputs for historical replay and market nulls."""
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class MarketPanel:
    """OHLCV observations and a reference close series on explicit session indexes."""

    tickers: tuple[str, ...]
    close: pd.DataFrame
    opening: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    volume: pd.DataFrame
    benchmark_close: pd.Series
    source_dir: str
    benchmark_path: str
