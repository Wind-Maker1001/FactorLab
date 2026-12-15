"""Long-only policies and the two-market comparison experiment."""
import json
from fl2.publication import identity, positive, publish, validate as contract, visible
from decimal import Decimal
from pathlib import Path

from fl2 import execution, operations
from fl2.simulation import report, simulate, stream


def rules(model, pair=True):
    return dict(version=1, model=model, risk=.10, cap=1, years={'stock': 252, 'perp': 365},
                fixed=.65 if pair else 0, period=300)


def validate(asset, row):
    for key, expected in [('asset', asset), ('unit', 'pct^2'), ('horizon', '1-session')]:
        if row.get(key) != expected:
            raise ValueError(f'{asset}: expected {key}={expected}, got {row.get(key)}')
    if row.get('quantity', 'variance') != 'variance':
        raise ValueError(f'{asset}: expected variance quantity')
    if row.get('measure', 'physical') != 'physical':
        raise ValueError(f'{asset}: expected physical measure')
    if not row['observed_at'] <= row['published_at'] < row['expires_at']:
        raise ValueError(f'{asset}: invalid forecast validity interval')
    if not positive(row.get('variance')):
        raise ValueError(f'{asset}: expected positive finite variance')


def bind(package):
    for asset, spec in package['assets'].items():
        if not spec.get('forecasts'):
            raise ValueError(f'{asset}/risk: missing forecasts')
        seen = set()
        if 'warmup' in spec:
            spec['forecasts'] = list(published(spec['forecasts']))
            for key in ('features', 'dependencies', 'state'):
                spec.pop(key, None)
        for row in spec['forecasts']:
            try:
                contract(row, asset, package['sample'], spec, 'pct^2', '1-session')
                validate(asset, row)
                if row['published_at'] in seen:
                    raise ValueError('conflicting published_at')
                seen.add(row['published_at'])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f'{asset}/risk: {exc}') from exc
    if ('definition' in package or any('strategy' in s for s in package['assets'].values())) and (
            package.get('definition') != identity({k: v for k, v in package.items() if k != 'definition'})):
        raise ValueError('risk: frozen definition mismatch')


def freeze(output):
    directory = Path(output)
    package = json.loads((directory / 'predictions.json').read_text(encoding='utf8'))
    bind(package)
    release = package.pop('release', None)
    if release is not None and release != identity(package):
        raise ValueError('risk: publication revision mismatch')
    package['release'] = identity(package)
    for spec in package['assets'].values():
        spec.update(rules(spec['model']), strategy='paired', output='weight', output_version=1, input_version=1, state_version=1, initial={})
    package['definition'] = identity(package)
    publish(directory / 'rules.json', package)
    return package


def fixed_budget(asset, time, forecast, state, config):
    if any(type(config.get(k, 1)) is not int or config.get(k, 1) != 1
           for k in ('version', 'state_version', 'input_version')):
        raise ValueError('unsupported budget version')
    if not state and 'initial' in config:
        state = {'next': config['initial']['next']} if 'next' in config['initial'] else {}
    if time < state.get('next', time):
        return {}, state
    target = dict(weight=str(config['fixed']), reason='scheduled budget', expires_at=time + 60, version=1)
    period = config['period']
    return {config['instance']: target}, {'next': (time // period + 1) * period}


def volatility_target(asset, time, forecast, state, config):
    if config['version'] != 1:
        raise ValueError('unsupported volatility target version')
    if forecast is None:
        return {}, state
    validate(asset, forecast)
    if not visible(forecast, time):
        raise ValueError(f'{asset}: forecast outside validity interval at {time}')
    annual = Decimal(str(forecast['variance'])) * config['years'][asset]
    weight = Decimal(str(config['risk'])) * 100 / annual.sqrt()
    target = dict(weight=str(min(weight, config['cap'])), reason='annual risk',
                  expires_at=min(time + 60, forecast['expires_at']), version=1)
    return {config['instance']: target}, {'asof': forecast['observed_at']}


def decide(asset, time, forecast, state, package):
    # The paired experiment trades both legs only inside the publication window.
    if not forecast or not visible(forecast, time):
        return {}, state
    targets, updated = volatility_target(asset, time, forecast, state, dict(package, instance='risk'))
    updated['next'] = state.get('next', time)
    if package['fixed']:
        other, schedule = fixed_budget(asset, time, None, state, dict(package, instance='fixed'))
        if other:
            other['fixed']['expires_at'] = targets['risk']['expires_at']
            targets.update(other)
            updated.update(schedule)
    return targets, updated


fixed_budget.release = 'factorlab-policies-v2:2.24.0/budget'
volatility_target.release = 'factorlab-policies-v2:2.24.0/volatility'
decide.release = 'factorlab-policies-v2:2.24.0/paired'
fixed_budget.parameters = ('period', 'fixed')
volatility_target.parameters = ('risk', 'cap', 'years')
volatility_target.validate_forecast = validate
decide.parameters = fixed_budget.parameters + volatility_target.parameters


def published(rows):
    for row in rows:
        if 'horizon' not in row and row.get('version') == 1:
            row = dict(row, horizon='1-session')
        yield row


def compare(output):
    directory = Path(output)
    rows = list(published(json.loads((directory / 'forecasts.json').read_text(encoding='utf8'))))
    results = {}
    for asset in ('stock', 'perp'):
        for name, package in [('single', rules('garch11', False)), ('pair', rules('garch11')),
                              ('ewma', rules('ewma'))]:
            selected = [r for r in rows if r['asset'] == asset and r['model'] == package['model']]
            if not selected:
                raise ValueError(f"{asset}: missing {package['model']} publication")
            trace = list(simulate(stream(directory, asset, selected), asset, package, decide))
            key = f'{asset}-{name}'
            (directory / f'{key}.json').write_text(json.dumps(trace), encoding='utf8')
            results[key] = report(trace)
    return results


def replay(output, *, resume=None):
    return execution.replay(output, decide, resume=resume, bind=bind)


def _budget_contract(package):
    for spec in package['assets'].values():
        if spec.get('strategy', 'fixed_budget') != 'fixed_budget':
            raise ValueError('incompatible budget strategy')
        for key in ('version', 'input_version', 'state_version'):
            if type(spec.get(key, 1)) is not int or spec.get(key, 1) != 1:
                raise ValueError(f'unsupported budget {key}')
    if ('definition' in package or any('strategy' in s for s in package['assets'].values())) and (
            package.get('definition') != identity({k: v for k, v in package.items() if k != 'definition'})):
        raise ValueError('budget: frozen definition mismatch')


def freeze_budget(output, assets):
    """Publish an immutable fixed-budget definition without a forecast release."""
    package = dict(assets={key: dict({'initial': {}, 'version': 1, 'strategy': 'fixed_budget', 'output': 'weight', 'output_version': 1,
                                      'input_version': 1, 'state_version': 1}, **spec)
                           for key, spec in assets.items()})
    package['definition'] = identity(package)
    _budget_contract(package)
    publish(Path(output) / 'rules.json', package)
    return package


def budget_replay(output, *, resume=None):
    return execution.replay(output, fixed_budget, resume=resume, bind=_budget_contract)


def _run(function):
    def run(output, resume):
        result = function(output, resume=resume)
        return dict(run=str(result.run), results=result)
    return run


OPERATIONS = {
    'strategy.freeze': (freeze, {}, 'Bind predictions.json to the paired experiment'),
    'strategy.compare': (compare, {}, 'Compare the six historical cases'),
    'execution.replay': (_run(replay), {'resume': ''}, 'Replay paired rules'),
    'budget.replay': (_run(budget_replay), {'resume': ''}, 'Replay instance, fixed, period and version without forecasts'),
}


def invoke(request):
    return operations.call(request, OPERATIONS)


def main():
    return operations.cli(invoke)
