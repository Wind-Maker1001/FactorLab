"""Point-in-time publication contracts. Legacy releases were effective at publication."""
from hashlib import sha256
import json
from math import isfinite


def identity(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def publish(path, value):
    if path.exists():
        if json.loads(path.read_text(encoding='utf8')) != value:
            raise ValueError(f'{path}: conflicting publication; use a new revision directory')
        return
    with path.open('x', encoding='utf8') as out:
        json.dump(value, out, allow_nan=False)


def positive(value):
    return type(value) in (float, int) and isfinite(value) and value > 0


def visible(row, now):
    if not row:
        return False
    if any(type(row.get(k)) not in (int, float) or not isfinite(row[k])
           for k in ('observed_at', 'published_at', 'expires_at', 'known_at', 'effective_at')
           if k in row or k not in ('known_at', 'effective_at')):
        return False
    published = row['published_at']
    return (row['observed_at'] <= row.get('known_at', published) <= published <= now
            and row.get('effective_at', published) <= now < row['expires_at'])


def validate(row, asset, sample, spec, unit, horizon):
    if type(row.get('version')) is not int:
        raise ValueError(f'{asset}: incompatible forecast version')
    for field, expected in dict(asset=asset, sample=sample, model=spec['model'], version=spec['model_version'],
                                unit=unit, horizon=horizon).items():
        if row.get(field) != expected or type(row.get(field)) != type(expected):
            raise ValueError(f'{asset}: incompatible forecast {field}, expected {expected}')
    if row['observed_at'] < spec['selection_end']:
        raise ValueError(f'{asset}: observed_at precedes selection_end')
    if not visible(row, max(row['published_at'], row.get('effective_at', row['published_at']))):
        raise ValueError(f'{asset}: incompatible forecast known_at or validity interval')


_TIMES = ('observed_at', 'known_at', 'published_at', 'effective_at', 'expires_at')
_NAMES = ('asset', 'model', 'sample', 'measure', 'quantity', 'unit', 'horizon')
_FIELDS = _TIMES + _NAMES + ('version', 'revision', 'variance')


def _invalid(row):
    for key in _TIMES:
        if key not in row and key in ('known_at', 'effective_at'):
            continue
        if type(row.get(key)) not in (int, float) or not isfinite(row[key]):
            return key
    if not visible(row, max(row['published_at'], row.get('effective_at', row['published_at']))):
        return 'observed_at/known_at/published_at/effective_at/expires_at'
    for key in _NAMES:
        if key in row or key in ('asset', 'model'):
            if not isinstance(row.get(key), str) or not row[key]:
                return key
    if 'version' in row and (type(row['version']) is not int or row['version'] < 1):
        return 'version'
    if type(row.get('revision', 0)) is not int or row.get('revision', 0) < 0:
        return 'revision'
    if 'variance' in row and not positive(row['variance']):
        return 'variance'


def windows(rows, ticks):
    """Advance once per publication. Retain only the active overlap in each replay view."""
    pending, errors = [], {}
    for index, row in enumerate(rows):
        error = _invalid(row)
        if error:
            source = row.get('model')
            key = source if isinstance(source, str) else None
            errors.setdefault(key, f'{source} forecasts[{index}]: invalid {error}')
            continue
        view = {k: row[k] for k in _FIELDS if k in row}
        pending.append((max(row['published_at'], row.get('effective_at', row['published_at'])), view))
    pending.sort(key=lambda pair: pair[0], reverse=True)
    active = []
    previous = None
    for tick in ticks:
        now = tick['time']
        if previous is not None and now < previous:
            raise ValueError('forecast window clock moved backwards')
        previous = now
        while pending and pending[-1][0] <= now:
            active.append(pending.pop()[1])
        active = [r for r in active if now < r['expires_at']]
        yield tick, (tuple(active), errors) if active or errors else None


def select(window, asset, now, config):
    if isinstance(window, tuple):
        if len(window) != 2 or not isinstance(window[0], tuple) or not isinstance(window[1], dict):
            return None, 'invalid forecast window'
        rows, errors = window
        if any(not isinstance(row, dict) or _invalid(row) for row in rows):
            return None, 'invalid cached forecast'
    elif window:
        if error := _invalid(window):
            return None, f'invalid forecast {error}'
        rows, errors = (window,), {}
    else:
        return None, 'missing or expired forecast'
    candidates = [r for r in rows if r['asset'] == asset and visible(r, now)]
    if not candidates:
        return None, errors.get(config.get('model'), errors.get(None, 'missing or expired forecast'))
    for key in ('model', 'version', 'sample', 'unit', 'horizon', 'measure', 'quantity', 'revision'):
        binding = 'model_version' if key == 'version' else key
        if binding in config:
            candidates = [r for r in candidates if r.get(key) == config[binding]
                          and type(r.get(key)) is type(config[binding])]
            if not candidates:
                return None, errors.get(config.get('model'), f'incompatible forecast {key}')
    if len({tuple(r.get(k) for k in ('model','version','sample','unit','horizon','measure','quantity'))
            for r in candidates}) != 1:
        return None, 'ambiguous forecast source or semantics'
    def rank(r):
        return r['observed_at'], r.get('revision', 0), r['published_at']
    latest = max(candidates, key=rank)
    if any(r != latest and rank(r) == rank(latest) for r in candidates):
        return None, f"conflicting forecast {latest['model']} at {latest['published_at']}"
    return {k: latest[k] for k in _FIELDS if k in latest}, None
