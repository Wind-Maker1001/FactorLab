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
