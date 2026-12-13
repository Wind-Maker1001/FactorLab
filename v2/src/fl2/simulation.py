"""One frozen policy, independent simulated and exchange order lifecycles."""
import json
from copy import deepcopy
from types import MappingProxyType
from .publication import visible

from .ledger import Account, plan
from .venues import match


def stream(directory, asset, published):
    def rows(name):
        return [r for r in json.loads((directory / name).read_text(encoding='utf8'))
                if r['asset'] == asset]
    forecasts = sorted(published, key=lambda r: r['published_at'], reverse=True)
    current = None
    previous = -1
    for tick in sorted(rows('minutes.json'), key=lambda t: t['time']):
        if previous == tick['time']:
            continue
        previous = tick['time']
        while forecasts and forecasts[-1]['published_at'] <= previous:
            current = forecasts.pop()
        yield tick, current if visible(current, previous) else None


def instances(selected, unavailable):
    """Bind installed (version, function) pairs by stable instance, not import path."""
    def decide(asset, time, forecast, state, package):
        targets, updated = {}, state.copy()
        for owner, config in package['instances'].items():
            saved = state.get(owner, {})
            version = config['version']
            if owner not in selected:
                unavailable(owner, 'missing')
                continue
            installed, function = selected[owner]
            if installed != version or saved.get('version', version) != version:
                unavailable(owner, 'incompatible version')
                continue
            required = config.get('requires_forecast') or 'model_version' in config
            if required and (not forecast or any(config[k] != forecast.get(field) for k, field in (
                    ('model', 'model'), ('model_version', 'version'), ('sample', 'sample'),
                    ('unit', 'unit'), ('horizon', 'horizon')) if k in config)):
                unavailable(owner, f'missing, expired or incompatible forecast at {time}')
                continue
            result, private = function(asset, time, forecast if required else None, saved.get('state', config.get('initial', {})),
                                       MappingProxyType(dict(config, instance=owner, market=package['market'],
                                                             account=package['account'])))
            if result.keys() - {owner}:
                raise ValueError(f'{owner}: foreign target')
            if owner in result and time < result[owner]['expires_at']:
                targets[owner] = result[owner]
            updated[owner] = dict(version=version, state=private)
        return targets, updated
    return decide


def _readonly(value):
    if isinstance(value, dict):
        return MappingProxyType({k: _readonly(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(map(_readonly, value))
    return value


def _parameters(package):
    keys = ('instance', 'version', 'period', 'fixed', 'risk', 'cap', 'model', 'model_version',
            'years', 'requires_forecast', 'sample', 'unit', 'horizon', 'initial')
    params = {key: package[key] for key in keys if key in package}
    if 'instances' in package:
        params['instances'] = {owner: _parameters(config) for owner, config in package['instances'].items()}
    return params


def decision(account, tick, forecast, package, decide):
    if not tick['tradable']:
        return {}, account.state, None
    now = tick['time']
    market = {k: tick[k] for k in ('time', 'price', 'tradable', 'volume', 'funding') if k in tick}
    config = _readonly(dict(_parameters(package), market=market, account=account.snapshot()))
    current = None
    if visible(forecast, now) and forecast['asset'] == account.asset:
        current = _readonly({k: v for k, v in forecast.items() if not isinstance(v, (dict, list))})
    targets, state = decide(account.asset, now, current, deepcopy(account.state), config)
    targets = {k: v for k, v in targets.items() if now < v['expires_at']}
    return targets, state, plan(account, targets)


def simulate(events, asset, package, decide):
    account = Account(asset)
    for tick, forecast in events:
        account.mark(tick['price'], tick['time'], tick.get('funding', 0))
        fills = list(match(account.pending, tick))
        for fill in fills:
            account.fill(**{k: v for k, v in fill.items() if k != 'kind'})
        targets, account.state, order = decision(account, tick, forecast, package, decide)
        if order:
            account.order(**order)
            account.count += 1
        yield dict(time=account.time, targets=targets, order=order, fills=fills, **account.snapshot())


def report(trace):
    high, drawdown = 10000., 0.
    for row in trace:
        nav = float(row['nav'])
        high = max(high, nav)
        drawdown = max(drawdown, 1 - nav / high)
    return dict(events=len(trace), net_return=nav / 10000 - 1, max_drawdown=drawdown,
                final=trace[-1], decisions=sum(bool(r['targets']) for r in trace))
