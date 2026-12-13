"""One frozen policy, independent simulated and exchange order lifecycles."""
import json
from decimal import Decimal
from itertools import groupby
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
    ticks = sorted(rows('minutes.json'), key=lambda t: t['time'])
    for previous, group in groupby(ticks, key=lambda t: t['time']):
        revisions = {}
        for row in group:
            if row.get('known_at', previous) > previous:
                continue
            revision = row.get('revision', 0)
            if revisions.setdefault(revision, row) != row:
                raise ValueError(f'{asset}: conflicting minutes at {previous}, revision {revision}')
        if not revisions:
            continue
        tick = revisions[max(revisions)]
        while forecasts and forecasts[-1]['published_at'] <= previous:
            current = forecasts.pop()
        yield tick, current if visible(current, previous) else None


def instances(selected, unavailable):
    """Bind installed (version, function) pairs by stable instance, not import path."""
    selected = dict(selected)

    def decide(asset, time, forecast, state, package):
        targets, updated = {}, state.copy()
        for owner, config in package['instances'].items():
            saved = state.get(owner, {})
            version = config['version']
            if owner not in selected:
                unavailable(owner, 'missing')
                continue
            installed, function = selected[owner]
            if type(installed) is not int or installed != version or saved.get('version', version) != version:
                unavailable(owner, 'incompatible version')
                continue
            required = config.get('requires_forecast') or 'model_version' in config
            if required:
                error = _incompatible(asset, forecast, config, function)
                if error:
                    unavailable(owner, f'{error} at {time}')
                    continue
            private = saved['state'] if saved else _mutable(config.get('initial', {}))
            result, private = function(asset, time, forecast if required else None, private,
                                       MappingProxyType(dict(config, instance=owner, market=package['market'],
                                                             account=package['account'])))
            if result.keys() - {owner}:
                raise ValueError(f'{owner}: foreign target')
            if owner in result and time < result[owner]['expires_at']:
                targets[owner] = result[owner]
            updated[owner] = dict(version=version, state=private)
        return targets, updated
    decide.components = MappingProxyType(selected)
    return decide


def _incompatible(asset, row, config, function):
    if not row:
        return 'missing or expired forecast'
    if row.get('asset') != asset:
        return 'incompatible forecast asset'
    if 'version' in row and type(row['version']) is not int:
        return 'incompatible forecast version'
    for field, key in [('model', 'model'), ('version', 'model_version'), ('sample', 'sample'),
                       ('unit', 'unit'), ('horizon', 'horizon'), ('measure', 'measure'),
                       ('revision', 'revision'), ('quantity', 'quantity')]:
        if key in config and (type(row.get(field)) is not type(config[key]) or row.get(field) != config[key]):
            return f'incompatible forecast {field}'
    if validator := getattr(function, 'validate_forecast', None):
        try:
            validator(asset, row)
        except ValueError as error:
            return str(error)


def _mutable(value):
    if isinstance(value, MappingProxyType):
        return {k: _mutable(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return list(map(_mutable, value))
    return value


def _readonly(value):
    if isinstance(value, dict):
        return MappingProxyType({k: _readonly(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(map(_readonly, value))
    return value


def _parameters(package, function):
    keys = ('instance', 'version', 'model', 'model_version', 'requires_forecast', 'sample', 'unit',
            'horizon', 'initial', 'state_version', 'input_version', 'measure', 'revision', 'quantity')
    params = {key: package[key] for key in keys if key in package}
    for key in ('version', 'state_version', 'input_version'):
        version = params.get(key, 1)
        if type(version) is not int or (key != 'version' and version != 1):
            raise ValueError(f'unsupported {key}: {version}')
    components = getattr(function, 'components', {})
    if 'instances' in package:
        params['instances'] = {owner: _parameters(config, components.get(owner, (None, None))[1])
                               for owner, config in package['instances'].items()}
    declared = getattr(function, 'parameters', ())
    for key, value in package.items():
        if key in params or key in ('selection_end', 'warmup', 'forecasts', 'strategy', 'parameters'):
            continue
        if key in declared or type(value) in (int, float, bool):
            params[key] = _parameter(value, key)
        elif not (isinstance(value, dict) and 'forecasts' in value):
            raise ValueError(f'undeclared policy parameter {key}')
    for key, value in package.get('parameters', {}).items():
        if key in params or key in ('account', 'market', 'instances', 'forecasts'):
            raise ValueError(f'conflicting policy parameter {key}')
        params[key] = _parameter(value, key)
    return params


def _parameter(value, key):
    if key in ('forecasts', 'training', 'fit', 'path', 'account', 'market', 'private', 'training_data'):
        raise ValueError(f'invalid policy parameter {key}')
    if isinstance(value, dict):
        return {k: _parameter(v, k) for k, v in value.items()}
    if type(value) not in (int, float, bool):
        raise ValueError(f'invalid policy parameter {key}')
    return value


def decision(account, tick, forecast, package, decide):
    if not tick['tradable']:
        return {}, account.state, None
    now = tick['time']
    market = {k: tick[k] for k in ('time', 'price', 'tradable', 'volume', 'funding') if k in tick}
    view = account.snapshot()
    view['pending'] = account.pending
    config = _readonly(dict(_parameters(package, decide), market=market, account=view))
    current = None
    if visible(forecast, now) and (forecast.get('asset') == account.asset or hasattr(decide, 'components')):
        current = _readonly({k: v for k, v in forecast.items() if not isinstance(v, (dict, list))})
    targets, state = decide(account.asset, now, current, deepcopy(account.state), config)
    targets = {k: v for k, v in targets.items() if now < v['expires_at']}
    for owner, target in targets.items():
        if Decimal(str(target['weight'])) < 0:
            targets[owner] = dict(target, weight='0', requested_weight=target['weight'],
                                  reason='long-only: negative target clipped to zero')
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
