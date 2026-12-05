"""Research-only causal feature reuse for externally frozen market kernels."""
from collections import Counter
from types import SimpleNamespace

import numpy as np
import pandas as pd

from .feature_cache import FeatureSession


class FrozenFeatureSession:
    """Own one input revision and reuse trusted prefix-causal kernel results.

    Kernels receive ``(market, benchmark, ordered_assets)`` and return a mapping
    of calendar-aligned arrays, Series or DataFrames. Only market.close is
    available. Kernels must not consume account state or full-sample statistics.
    Kernel names bind their implementation and parameters for this session.
    Tensor outputs stay in memory rather than passing through the scalar-factor
    registry or a persistent serialization layer. A new input revision requires
    a new session; instances must not be shared with production workers.
    """

    def __init__(self, close, benchmark, kernels):
        if not benchmark.index.equals(close.index):
            raise ValueError('benchmark and close calendars differ')
        self._session = FeatureSession({'close': close})
        self._benchmark = benchmark.copy()
        self._kernels = dict(kernels)
        self._values = {}
        self.stats = Counter()

    def get(self, name, assets, cutoff):
        """Return only the requested causal prefix, preserving asset order.

        Pandas results are caller-owned because frozen consumers may modify
        selected Series. NumPy results are read-only prefix views.
        """
        assets = tuple(assets)
        stop = self._session.index.get_loc(pd.Timestamp(cutoff)) + 1
        key = name, assets
        if key not in self._values:
            market = SimpleNamespace(close=self._session.inputs['close'])
            values = self._kernels[name](market, self._benchmark, list(assets))
            owned = {}
            for feature, value in values.items():
                if isinstance(value, np.ndarray):
                    value = value.copy()
                    value.flags.writeable = False
                else:
                    value = value.copy()
                owned[feature] = value
            self._values[key] = owned
            self.stats['computations'] += 1
        else:
            self.stats['memory_hits'] += 1
        return {feature: value[:stop] if isinstance(value, np.ndarray)
                else value.iloc[:stop].copy()
                for feature, value in self._values[key].items()}

    @property
    def retained_bytes(self):
        """Bytes of feature payloads, excluding owned inputs and Python metadata."""
        return sum(value.nbytes if isinstance(value, np.ndarray)
                   else value.memory_usage(index=True, deep=True).sum()
                   if isinstance(value, pd.DataFrame)
                   else value.memory_usage(index=True, deep=True)
                   for values in self._values.values() for value in values.values())
