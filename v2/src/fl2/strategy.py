"""Frozen long-only policies; variance is in squared percentage points."""
import json
import math
from decimal import Decimal
from pathlib import Path


def rules(model, pair=True):
    return {'version': 1, 'model': model, 'risk': 0.10, 'cap': 1,
            'years': {'stock': 252, 'perp': 365}, 'features': ['variance'],
            'warmup': 1, 'dependencies': ['python-stdlib'], 'state': {},
            'fixed': 0.65 if pair else 0, 'period': 300}


def freeze(output):
    directory = Path(output)
    package = rules('garch11')
    (directory / 'rules.json').write_text(json.dumps(package), encoding='utf8')
    return package


def decide(asset, time, forecast, state, rules):
    if not (forecast and forecast['asset'] == asset and forecast['model'] == rules['model']
            and forecast['observed_at'] <= forecast['published_at'] <= time < forecast['expires_at']
            and math.isfinite(forecast['variance']) and forecast['variance'] > 0):
        return {}, state
    if rules['version'] != 1:
        raise ValueError('unsupported strategy version')
    annual = Decimal(str(forecast['variance'])) * rules['years'][asset]
    weight = Decimal(str(rules['risk'])) * 100 / annual.sqrt()
    expires = min(time + 60, forecast['expires_at'])
    targets = {'risk': {'weight': str(min(weight, rules['cap'])), 'reason': 'annual risk',
                        'expires_at': expires, 'version': rules['version']}}
    state = {'asof': forecast['observed_at'], 'next': state.get('next', time)}
    if rules['fixed'] and time >= state['next']:
        targets['fixed'] = {'weight': str(rules['fixed']), 'reason': 'scheduled budget',
                            'expires_at': expires, 'version': rules['version']}
        state['next'] = (time // rules['period'] + 1) * rules['period']
    return targets, state
