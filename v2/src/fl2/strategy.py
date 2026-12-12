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
    from .volatility import FrozenVariance, mean_square_20

    study = json.loads((directory / 'study.json').read_text(encoding='utf8'))
    forecasts = json.loads((directory / 'forecasts.json').read_text(encoding='utf8'))
    package = dict(sample=study['sample'], split=study['split'], assets={})
    for asset, result in study['assets'].items():
        model = result['selected']
        if model not in ('garch11', 'ewma', 'mean-square-20', 'fixed'):
            raise ValueError(f'no publishable model for {asset}')
        selected = [row for row in forecasts if row['asset'] == asset and row['model'] == model
                    and row['observed_at'] >= result['selection_end']]
        if not selected:
            raise ValueError(f'missing publication for {asset}')
        for row in selected:
            if (row['sample'] != study['sample'] or row['unit'] != 'pct^2' or row['version'] != 1
                    or not row['observed_at'] <= row['published_at'] < row['expires_at']):
                raise ValueError('incompatible forecast')
            if model in ('garch11', 'ewma'):
                state = FrozenVariance(**row['state'])
                if state.observed_at != row['observed_at'] or (model == 'ewma' and
                        (state.omega, state.alpha, state.beta) != (0., .06, .94)):
                    raise ValueError('incompatible variance state')
                variance = state.forecast()
            elif model == 'mean-square-20':
                variance = mean_square_20(row['state']['returns'])
            else:
                variance = 1.
            if not math.isclose(variance, row['variance'], rel_tol=1e-12):
                raise ValueError('forecast disagrees with published state')
        package['assets'][asset] = dict(**rules(model), model_version=1, forecasts=selected,
                                        selection_end=result['selection_end'])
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
