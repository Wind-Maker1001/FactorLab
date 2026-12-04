"""Versioned stress descriptions and pure, causal market perturbations."""
from dataclasses import dataclass
import hashlib
import json
from collections.abc import Mapping

import numpy as np
import pandas as pd


VERSION = 1
# Values are in the named units, never inferred from their magnitude.
COMPONENT_UNITS = {
    'fees': ('bps', 'multiplier'), 'slippage': ('bps', 'multiplier'),
    'impact': ('bps', 'multiplier'), 'delay': ('bars',),
    'capacity': ('base_units', 'quote_units', 'fraction'),
    'fill': ('fraction',), 'liquidity': ('multiplier',),
    'jump': ('log_return',), 'volatility': ('multiplier',),
    'news_candle': ('log_return',), 'funding': ('rate_per_event', 'multiplier'),
    'basis': ('fraction',), 'collateral': ('fraction', 'multiplier'),
    'lookback': ('bars', 'multiplier'), 'threshold': ('absolute', 'multiplier'),
    'parameter_mapping': ('mapping',), 'indicator_error': ('absolute', 'fraction'),
}
TRANSFORM_KINDS = frozenset({'liquidity', 'jump', 'volatility', 'news_candle', 'basis'})


def _freeze(value):
    if isinstance(value, Mapping):
        return tuple((str(k), _freeze(v)) for k, v in sorted(value.items()))
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(v) for v in value)
    if value is None or isinstance(value, (str, bool, int, float)):
        if isinstance(value, float) and not np.isfinite(value):
            raise ValueError('scenario numbers must be finite')
        return value
    raise ValueError('scenario values must be JSON serializable')


@dataclass(frozen=True)
class StressComponent:
    kind: str
    value: float
    unit: str
    assets: tuple[str, ...] = ()
    start: int | None = None
    stop: int | None = None
    parameters: tuple = ()

    def __post_init__(self):
        if self.kind not in COMPONENT_UNITS or self.unit not in COMPONENT_UNITS[self.kind]:
            raise ValueError(f'unsupported component/unit: {self.kind}/{self.unit}')
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)) or not np.isfinite(self.value):
            raise ValueError('component value must be finite numeric')
        for bound in (self.start, self.stop):
            if bound is not None and (type(bound) is not int or bound < 0):
                raise ValueError('component bounds must be nonnegative integer bar positions')
        if self.start is not None and self.stop is not None and self.stop <= self.start:
            raise ValueError('component stop must exceed start')
        if self.unit == 'bars' and (int(self.value) != self.value or self.value < 0):
            raise ValueError('bars must be nonnegative integers')
        if self.unit in ('multiplier', 'base_units', 'quote_units') and self.value < 0 and self.kind != 'funding':
            raise ValueError('multipliers and capacity must be nonnegative')
        if self.kind in ('fill', 'capacity', 'collateral') and self.unit == 'fraction' and not 0 <= self.value <= 1:
            raise ValueError('fraction must be in [0, 1]')
        if self.kind == 'basis' and self.value <= -1:
            raise ValueError('basis fraction must exceed -1')
        assets = tuple(self.assets)
        if len(set(assets)) != len(assets) or any(not isinstance(a, str) or not a for a in assets):
            raise ValueError('assets must be unique nonempty names')
        object.__setattr__(self, 'assets', assets)
        parameters = dict(self.parameters)
        object.__setattr__(self, 'parameters', _freeze(parameters))

    def to_dict(self):
        return dict(kind=self.kind, value=self.value, unit=self.unit, assets=list(self.assets),
                    start=self.start, stop=self.stop, parameters=dict(self.parameters))


@dataclass(frozen=True)
class Scenario:
    components: tuple[StressComponent, ...] = ()
    seed: int = 0
    version: int = VERSION
    name: str = ''

    def __post_init__(self):
        if type(self.version) is not int or self.version != VERSION:
            raise ValueError('unsupported scenario version')
        if type(self.seed) is not int or not 0 <= self.seed < 2**32:
            raise ValueError('seed must be in [0, 2**32)')
        components = tuple(self.components)
        if any(not isinstance(c, StressComponent) for c in components):
            raise ValueError('components must be StressComponent instances')
        if not isinstance(self.name, str):
            raise ValueError('name must be a string')
        object.__setattr__(self, 'components', components)

    def to_dict(self):
        return dict(version=self.version, name=self.name, seed=self.seed,
                    components=[c.to_dict() for c in self.components])

    @classmethod
    def from_dict(cls, value):
        return cls(**{**value, 'components': tuple(StressComponent(**c) for c in value['components'])})

    def rng(self, *path):
        """PCG64 stream addressed by seed and JSON path, independent of scenario identity."""
        encoded = json.dumps(path, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        words = np.frombuffer(hashlib.sha256(encoded).digest(), dtype='<u4').tolist()
        return np.random.Generator(np.random.PCG64(np.random.SeedSequence([self.seed, *words])))

    def validate_capabilities(self, supported):
        """Return every unsupported component with its ordered location."""
        return tuple(f'component[{i}] {c.kind}: unsupported capability'
                     for i, c in enumerate(self.components) if c.kind not in supported)


def validate_capabilities(scenario, supported):
    return scenario.validate_capabilities(supported)


def transform_ohlcv(frames, scenario, *, path_id=0):
    """Apply ordered stress on aligned asset frames without changing base-unit volume.

    Bounds are half-open bar positions. Jump persists after its first affected bar;
    volatility multiplies log close returns. News shocks share one time-indexed
    Gaussian event across assets. A positive per-bar OHLC scale preserves candle
    ordering. Funding rates are untouched; ``scale_mark=True`` also scales the
    ``mark_price`` column. Liquidity alone multiplies base-unit volume.
    """
    reasons = scenario.validate_capabilities(TRANSFORM_KINDS)
    if reasons:
        raise ValueError('; '.join(reasons))
    if type(path_id) is not int or path_id < 0:
        raise ValueError('path_id must be a nonnegative integer')
    result = {asset: frame.copy(deep=True) for asset, frame in frames.items()}
    if not result:
        raise ValueError('at least one asset frame required')
    index = next(iter(result.values())).index
    for frame in result.values():
        if not frame.index.equals(index) or not index.is_unique or not index.is_monotonic_increasing:
            raise ValueError('asset calendars must align and be unique and ordered')
        prices = frame[['open', 'high', 'low', 'close']].to_numpy(dtype=float)
        volume = frame['volume'].to_numpy(dtype=float)
        absent = np.isnan(prices).all(axis=1) & np.isnan(volume)
        observed = ~absent
        if (not np.isfinite(prices[observed]).all() or (prices[observed] <= 0).any()
                or not np.isfinite(volume[observed]).all() or (volume[observed] < 0).any()):
            raise ValueError('complete missing rows or positive prices and nonnegative base-unit volume required')
        if ((prices[:, 1] < prices[:, [0, 3]].max(axis=1)) |
                (prices[:, 2] > prices[:, [0, 3]].min(axis=1))).any():
            raise ValueError('invalid OHLC ordering')
    n = len(index)
    for ordinal, component in enumerate(scenario.components):
        params = dict(component.parameters)
        allowed = {'start_time', 'stop_time'}
        if component.kind != 'liquidity':
            allowed.add('scale_mark')
        if component.kind == 'news_candle':
            allowed.add('event_key')
        unknown = set(params) - allowed
        if unknown:
            raise ValueError(f'{component.kind}: unsupported parameters {sorted(unknown)}')
        assets = component.assets or tuple(result)
        if set(assets) - result.keys():
            raise ValueError('component identifies an unavailable asset')
        left = 0 if component.start is None else component.start
        right = n if component.stop is None else component.stop
        for key, bound in (('start_time', component.start), ('stop_time', component.stop)):
            if key in params:
                if bound is not None:
                    raise ValueError('choose positional or timestamp bounds, not both')
                stamp = pd.Timestamp(params[key])
                if index.tz is None and stamp.tzinfo is not None:
                    stamp = stamp.tz_convert('UTC').tz_localize(None)
                elif index.tz is not None:
                    if stamp.tzinfo is None:
                        raise ValueError('timezone-aware event required for timezone-aware bars')
                    stamp = stamp.tz_convert(index.tz)
                position = int(index.searchsorted(stamp))
                if key == 'start_time':
                    left = position
                else:
                    right = position
        if left >= right or left >= n or right > n:
            raise ValueError('component bounds exceed market calendar')
        window = slice(left, right)
        event = None
        if component.kind == 'news_candle':
            event = scenario.rng(path_id, 'event', params.get('event_key', 'shared-news')).normal(size=n)
        for asset in assets:
            frame = result[asset]
            scale = np.ones(n)
            if component.kind == 'liquidity':
                frame['volume'] = frame['volume'].astype(float)
                frame.loc[index[window], 'volume'] *= component.value
                continue
            if component.kind == 'basis':
                scale[window] = 1 + component.value
            elif component.kind == 'jump':
                scale[left:] = np.exp(component.value)
            elif component.kind == 'news_candle':
                shock = np.zeros(n)
                shock[window] = component.value * event[window]
                scale = np.exp(np.cumsum(shock))
            elif component.kind == 'volatility':
                close = frame['close'].to_numpy(dtype=float)
                increments = np.zeros(n)
                consecutive = np.isfinite(close[1:]) & np.isfinite(close[:-1])
                differences = np.diff(np.log(close))
                increments[1:][consecutive] = differences[consecutive]
                adjustment = np.zeros(n)
                adjustment[window] = (component.value - 1) * increments[window]
                scale = np.exp(np.cumsum(adjustment))
            if not np.isfinite(scale).all() or (scale <= 0).any():
                raise ValueError('stress exceeds finite positive price range')
            columns = ['open', 'high', 'low', 'close']
            if params.get('scale_mark', False):
                if 'mark_price' not in frame:
                    raise ValueError('scale_mark requires mark_price')
                columns.append('mark_price')
            with np.errstate(over='raise', invalid='raise', under='raise'):
                frame[columns] = frame[columns].mul(scale, axis=0)
    return result


def apply_indicator_error(values, component, *, scenario, path_id=0, key='indicator'):
    """Causal additive/relative error; lag uses only earlier observations.

    ``lag_bars`` leaves leading observations missing; random noise is addressed
    per stream, so extending a series cannot change its already emitted prefix.
    """
    if component.kind != 'indicator_error':
        raise ValueError('indicator_error component required')
    params = dict(component.parameters)
    if set(params) - {'lag_bars', 'noise'}:
        raise ValueError('unsupported indicator_error parameters')
    lag = params.get('lag_bars', 0)
    if type(lag) is not int or lag < 0:
        raise ValueError('lag_bars must be a nonnegative integer')
    original = values
    if component.assets:
        values = values.loc[:, list(component.assets)]
    result = values.shift(lag).copy()
    left = component.start or 0
    right = len(result) if component.stop is None else component.stop
    if left >= len(result) or right > len(result):
        raise ValueError('component bounds exceed indicator calendar')
    error = component.value
    if params.get('noise', False):
        error = scenario.rng(path_id, 'indicator_error', key).normal(size=result.shape) * error
        error = error[left:right]
    selected = result.iloc[left:right]
    result.iloc[left:right] = selected + error if component.unit == 'absolute' else selected * (1 + error)
    if component.assets:
        combined = original.copy()
        combined.loc[:, list(component.assets)] = result
        return combined
    return result
