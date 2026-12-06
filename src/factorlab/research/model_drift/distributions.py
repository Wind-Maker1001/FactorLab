"""Training-frozen empirical distribution diagnostics.

The estimand weights each observed security/session equally. Distances are
not IID significance tests; financial-panel dependence is not ignored.
"""
from dataclasses import dataclass
import hashlib
import json
import math

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp, wasserstein_distance


SCHEMA = 'FACTORLAB_DRIFT_REFERENCE_V1'
QUANTILES = (.01, .05, .25, .5, .75, .95, .99)


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _panel(frame):
    if (not isinstance(frame, pd.DataFrame) or not isinstance(frame.index, pd.MultiIndex)
            or frame.index.names != ['date', 'symbol'] or not frame.columns.is_unique
            or frame.index.has_duplicates):
        raise ValueError('Unique (date, symbol) MultiIndex and feature columns required')
    if any(not isinstance(name, str) or not name for name in frame.columns):
        raise ValueError('Nonempty feature identities required')
    dates = pd.DatetimeIndex(frame.index.get_level_values('date'))
    if dates.hasnans or dates.tz is not None or not dates.equals(dates.normalize()):
        raise ValueError('Normalized timezone-naive session dates required')
    symbols = frame.index.get_level_values('symbol')
    if any(not isinstance(name, str) or not name for name in symbols):
        raise ValueError('Security identities required')
    if any(not pd.api.types.is_numeric_dtype(dtype) or pd.api.types.is_bool_dtype(dtype)
           or pd.api.types.is_complex_dtype(dtype) for dtype in frame.dtypes):
        raise ValueError('Real numeric features required')
    return frame.astype(float).sort_index().sort_index(axis=1)


def _values(array):
    return [None if np.isnan(x) else 'INF' if x == np.inf else '-INF' if x == -np.inf
            else float(x) for x in array]


def _decode(values):
    return np.asarray([np.nan if v is None else np.inf if v == 'INF' else
                       -np.inf if v == '-INF' else v for v in values], dtype=float)


def _quantile(values, q):
    magnitude = float(np.max(np.abs(values)))
    return np.quantile(values/magnitude if magnitude else values, q)*magnitude


def _moments(values):
    if not len(values):
        return None, None, None
    magnitude = float(np.max(np.abs(values)))
    scaled = values/magnitude if magnitude else values
    mean = float(np.mean(scaled))*magnitude
    scale = float(np.std(scaled))*magnitude
    variance = scale*scale
    return mean, scale, variance if math.isfinite(variance) else None


def _minimum(value):
    if type(value) is not int or value < 2:
        raise ValueError('min_samples must be an integer >= 2')


@dataclass(frozen=True)
class DistributionReference:
    """Immutable canonical JSON; the identity binds all retained training values."""
    payload: str

    @property
    def reference_id(self):
        return hashlib.sha256(self.payload.encode('utf-8')).hexdigest()

    def to_dict(self):
        return json.loads(self.payload)

    @classmethod
    def from_dict(cls, value):
        if value.get('schema') != SCHEMA:
            raise ValueError('Unsupported reference schema')
        frame = pd.DataFrame({name: _decode(values) for name, values in value['values'].items()},
            index=pd.MultiIndex.from_tuples([(pd.Timestamp(d), s) for d, s in value['keys']],
                                             names=['date', 'symbol']))
        reconstructed = fit_reference(frame, feature_id=value['feature_id'], data_id=value['data_id'],
            train_start=value['train_start'], train_end=value['train_end'],
            min_samples=value['min_samples'], bins=value['bins'], smoothing=value['smoothing'])
        if reconstructed.to_dict() != value:
            raise ValueError('Noncanonical or inconsistent training reference')
        return reconstructed


def fit_reference(frame, *, feature_id, data_id, train_start, train_end,
                  min_samples=20, bins=10, smoothing=.5):
    """Freeze a caller-supplied training slice; never fit on evaluation values.

    PSI uses training quantile interior boundaries and unbounded outer bins.
    Additive smoothing is a declared count pseudocount, not a p-value.
    """
    _minimum(min_samples)
    if not feature_id or not data_id:
        raise ValueError('Feature and training data identities required')
    if type(bins) is not int or bins < 2:
        raise ValueError('bins must be an integer >= 2')
    if isinstance(smoothing, bool) or not math.isfinite(smoothing) or smoothing <= 0:
        raise ValueError('Positive finite PSI pseudocount required')
    frame = _panel(frame)
    start, end = pd.Timestamp(train_start), pd.Timestamp(train_end)
    if (pd.isna(start) or pd.isna(end) or start.tzinfo is not None or end.tzinfo is not None
            or start != start.normalize() or end != end.normalize() or start > end):
        raise ValueError('Ordered normalized training boundaries required')
    dates = frame.index.get_level_values('date')
    if len(frame) and (dates.min() < start or dates.max() > end):
        raise ValueError('Reference contains observations outside training interval')
    stats = {}
    for name in frame:
        finite = frame[name].to_numpy()[np.isfinite(frame[name].to_numpy())]
        interior = (np.unique(_quantile(finite, np.arange(1, bins)/bins)).tolist()
                    if len(finite) and np.min(finite) < np.max(finite) else [])
        mean, scale, _ = _moments(finite)
        stats[name] = dict(interior_edges=interior,
            mean=mean, scale=scale,
            outlier_low=float(_quantile(finite, .01)) if len(finite) else None,
            outlier_high=float(_quantile(finite, .99)) if len(finite) else None)
    value = dict(schema=SCHEMA, feature_id=feature_id, data_id=data_id,
        train_start=start.strftime('%Y-%m-%d'), train_end=end.strftime('%Y-%m-%d'),
        weighting='EQUAL_SECURITY_SESSION', bins=bins, smoothing=float(smoothing),
        min_samples=min_samples, features=list(frame.columns), statistics=stats,
        keys=[[d.strftime('%Y-%m-%d'), s] for d, s in frame.index],
        values={name: _values(frame[name].to_numpy()) for name in frame})
    return DistributionReference(_encode(value))


def _summary(values, training):
    finite = values[np.isfinite(values)]
    count = len(values)
    mean, _, variance = _moments(finite)
    return dict(rows=count, finite_samples=len(finite),
        variance_status='OK' if variance is not None else 'NOT_COMPUTABLE',
        missing_rate=float(np.isnan(values).mean()) if count else None,
        nonfinite_rate=float(np.isinf(values).mean()) if count else None,
        invalid_rate=float((~np.isfinite(values)).mean()) if count else None,
        mean=mean, variance=variance,
        quantiles={str(q): float(_quantile(finite, q)) for q in QUANTILES} if len(finite) else {},
        outlier_rate=(float(((finite < training['outlier_low']) |
                            (finite > training['outlier_high'])).mean())
                      if len(finite) and training['outlier_low'] is not None else None))


def _compare(reference, current, training, minimum, smoothing, iid):
    left, right = _summary(reference, training), _summary(current, training)
    x, y = reference[np.isfinite(reference)], current[np.isfinite(current)]
    result = dict(reference=left, current=right,
        missing_rate_change=(right['missing_rate']-left['missing_rate']
                             if len(reference) and len(current) else None),
        invalid_rate_change=(right['invalid_rate']-left['invalid_rate']
                             if len(reference) and len(current) else None),
        psi=None, ks_distance=None, ks_p_value=None, wasserstein=None,
        normalized_wasserstein=None, normalized_status='NOT_COMPUTABLE',
        inference='IID_EXPLICIT_ASSUMPTION' if iid else 'DESCRIPTIVE_DEPENDENT_PANEL')
    if len(x) < minimum or len(y) < minimum:
        return dict(result, status='INSUFFICIENT_DATA', reason='Too few finite observations')
    magnitude = max(float(np.max(np.abs(x))), float(np.max(np.abs(y))))
    unit_distance = float(wasserstein_distance(x/magnitude, y/magnitude)) if magnitude else 0.
    distance = unit_distance*magnitude
    ks = ks_2samp(x, y)
    result.update(wasserstein=distance if math.isfinite(distance) else None,
                  wasserstein_status='OK' if math.isfinite(distance) else 'NOT_COMPUTABLE',
                  ks_distance=float(ks.statistic), ks_p_value=float(ks.pvalue) if iid else None)
    if training['scale'] is not None and training['scale'] > 0:
        normalized = unit_distance*(magnitude/training['scale'])
        if math.isfinite(normalized):
            result.update(normalized_wasserstein=normalized, normalized_status='OK')
    if not training['interior_edges']:
        return dict(result, status='CONSTANT_REFERENCE',
                    reason='Quantile PSI undefined for constant training feature')
    edges = np.r_[-np.inf, training['interior_edges'], np.inf]
    a, b = np.histogram(x, bins=edges)[0], np.histogram(y, bins=edges)[0]
    p = (a+smoothing)/(len(x)+smoothing*len(a))
    q = (b+smoothing)/(len(y)+smoothing*len(b))
    result.update(psi=float(np.sum((q-p)*np.log(q/p))),
                  reference_bin_counts=a.tolist(), current_bin_counts=b.tolist())
    return dict(result, status='OK', reason='')


def _correlation(reference, current, minimum):
    features = list(reference.columns)
    def matrices(frame):
        finite = frame.replace([np.inf, -np.inf], np.nan)
        scaled = finite.divide(finite.abs().max().replace(0, 1))
        present = finite.notna().to_numpy(dtype=np.int64)
        return scaled.corr(min_periods=minimum).to_numpy(), present.T @ present
    left, left_counts = matrices(reference)
    right, right_counts = matrices(current)
    rows, changes = [], []
    for first, a in enumerate(features):
        for second in range(first+1, len(features)):
            r = float(left[first, second]) if np.isfinite(left[first, second]) else None
            s = float(right[first, second]) if np.isfinite(right[first, second]) else None
            delta = s-r if r is not None and s is not None else None
            rows.append(dict(features=[a, features[second]],
                reference_pairs=int(left_counts[first, second]), current_pairs=int(right_counts[first, second]),
                reference=r, current=s, change=delta, status='OK' if delta is not None else 'NOT_COMPUTABLE'))
            if delta is not None:
                changes.append(delta)
    return dict(status='OK' if changes else 'NOT_COMPUTABLE', pairs=rows,
                rms_change=float(np.sqrt(np.mean(np.square(changes)))) if changes else None,
                missing_policy='PAIRWISE_FINITE_NOT_COVARIANCE_GEOMETRY')


def diagnose(reference, frame, *, expected_assets, min_samples=None, iid=False):
    """Compare without changing reference bins, scales, cohort or feature semantics.

    ``common_security`` conditions on the observed intersection, not a historical
    predeclared fixed cohort. Its coverage is reported separately. Within-security
    distances compare each security to its own training values using global
    training bin boundaries and units.
    """
    if type(iid) is not bool:
        raise ValueError('Explicit boolean IID assumption required')
    value = reference.to_dict()
    minimum = value['min_samples'] if min_samples is None else min_samples
    _minimum(minimum)
    frame = _panel(frame)
    if set(frame.columns) != set(value['features']):
        raise ValueError('Feature identity/order contract mismatch')
    frame = frame.reindex(columns=value['features'])
    expected = list(expected_assets)
    if len(set(expected)) != len(expected) or any(not isinstance(s, str) or not s for s in expected):
        raise ValueError('Unique expected security identities required')
    keys = pd.MultiIndex.from_tuples([(pd.Timestamp(d), s) for d, s in value['keys']],
                                    names=['date', 'symbol'])
    training = pd.DataFrame({name: _decode(v) for name, v in value['values'].items()}, index=keys)
    current_assets = set(frame.index.get_level_values('symbol'))
    training_assets = set(training.index.get_level_values('symbol'))
    common = sorted(current_assets & training_assets)
    compare = lambda a, b: {name: _compare(a[name].to_numpy(), b[name].to_numpy(),
        value['statistics'][name], minimum, value['smoothing'], iid) for name in value['features']}
    select = lambda panel, assets: panel.loc[panel.index.get_level_values('symbol').isin(assets)]
    daily = []
    for date, day in frame.groupby(level='date'):
        observed = set(day.index.get_level_values('symbol')) & set(expected)
        valid = set(day.index.get_level_values('symbol')[np.isfinite(day.to_numpy()).all(axis=1)]) & set(expected)
        daily.append(dict(date=date.strftime('%Y-%m-%d'), observed_assets=len(observed),
            finite_assets=len(valid), expected_assets=len(expected),
            observed_coverage=len(observed)/len(expected) if expected else None,
            finite_coverage=len(valid)/len(expected) if expected else None))
    return dict(schema='FACTORLAB_DISTRIBUTION_DIAGNOSIS_V1', reference_id=reference.reference_id,
        feature_id=value['feature_id'], training_data_id=value['data_id'],
        weighting=value['weighting'], overall=compare(training, frame),
        common_security=dict(qualification='CONDITIONAL_OBSERVED_INTERSECTION', assets=common,
            training_asset_coverage=len(common)/len(training_assets) if training_assets else None,
            current_asset_coverage=len(common)/len(current_assets) if current_assets else None,
            features=compare(select(training, common), select(frame, common))),
        within_security={asset: compare(select(training, [asset]), select(frame, [asset])) for asset in common},
        universe=dict(entered=sorted(current_assets-training_assets), exited=sorted(training_assets-current_assets),
                      unexpected=sorted(current_assets-set(expected)),
                      expected_missing=sorted(set(expected)-current_assets), daily_coverage=daily),
        correlation=_correlation(training, frame, minimum),
        common_security_correlation=_correlation(select(training, common), select(frame, common), minimum),
        statistical_unit='SECURITY_SESSION_DESCRIPTIVE_ONLY' if not iid else 'DECLARED_IID_OBSERVATION',
        psi_threshold_interpretation='HEURISTIC_NOT_SIGNIFICANCE')
