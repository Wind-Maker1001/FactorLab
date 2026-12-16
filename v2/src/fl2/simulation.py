"""One frozen policy, independent simulated and exchange order lifecycles."""
import json
from decimal import Decimal
from itertools import groupby
from copy import deepcopy
from types import MappingProxyType
from .publication import select, windows

from .amounts import ledger_context
from .ledger import Account, plan
from .decisions import unsupported
from .quotes import quote
from .venues import match


def stream(directory, asset, published):
    def rows(name):
        return [r for r in json.loads((directory / name).read_text(encoding='utf8'))
                if r['asset'] == asset]
    yield from windows(published, _minutes(rows('minutes.json'), asset))


def _minutes(rows, asset):
    for key in ('market', 'symbol', 'kind'):
        if any(row.get(key) != rows[0].get(key) for row in rows):
            raise ValueError(f'{asset}: mixed {key} in single stream; use Portfolio.minute for multiple symbols')
    ticks = sorted(rows, key=lambda t: t['time'])
    for previous, group in groupby(ticks, key=lambda t: t['time']):
        revisions = {}
        for row in group:
            if row.get('known_at', previous) > previous:
                continue
            revision = row.get('revision', 0)
            if type(revision) is not int or revision < 0:
                raise ValueError(f'{asset}: invalid revision at {previous}')
            if revisions.setdefault(revision, row) != row:
                raise ValueError(f'{asset}: conflicting minutes at {previous}, revision {revision}')
        if not revisions:
            continue
        yield revisions[max(revisions)]


def _call(function, *args):
    with ledger_context():
        return function(*args)


def instances(selected, unavailable):
    """Bind installed (version, function) pairs by stable instance, not import path."""
    selected = dict(selected)

    def decide(asset, time, forecast, state, package):
        targets, updated = {}, state.copy()
        for owner, config in package['instances'].items():
            saved = state.get(owner, {})
            version = config['version']
            if owner not in selected:
                _call(unavailable, owner, 'missing')
                continue
            installed, function = selected[owner]
            if type(installed) is not int or installed != version or saved.get('version', version) != version:
                _call(unavailable, owner, 'incompatible version')
                continue
            required = config.get('requires_forecast') or 'model_version' in config
            if required:
                current, error = select(forecast, asset, time, config)
                if not error and (validator := getattr(function, 'validate_forecast', None)):
                    try:
                        _call(validator, asset, current)
                    except ValueError as exc:
                        error = str(exc)
                if error:
                    _call(unavailable, owner, f'{error} at {time}')
                    continue
            private = saved['state'] if saved else _mutable(config.get('initial', {}))
            context = MappingProxyType(dict(config, instance=owner, market=package['market'], account=package['account']))
            result, private = _call(function, asset, time, _readonly(current) if required else None, private, context)
            if result.keys() - {owner}:
                raise ValueError(f'{owner}: foreign target')
            if owner in result and time < result[owner]['expires_at']:
                targets[owner] = result[owner]
            updated[owner] = dict(version=version, state=private)
        return targets, updated
    decide.components = MappingProxyType(selected)
    return decide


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
            'horizon', 'initial', 'state_version', 'input_version', 'measure', 'revision', 'quantity', 'output', 'output_version')
    params = {key: package[key] for key in keys if key in package}
    for key in ('version', 'state_version', 'input_version', 'output_version'):
        version = params.get(key, 1)
        if type(version) is not int or (key != 'version' and version != 1):
            raise ValueError(f'unsupported {key}: {version}')
    components = getattr(function, 'components', {})
    if 'instances' in package:
        params['instances'] = {}
        for owner, config in package['instances'].items():
            installed, component = components.get(owner, (None, None))
            available = type(installed) is int and installed == config['version']
            params['instances'][owner] = _parameters(config, component if available else None)
    if function is None:
        if not isinstance(package.get('parameters', {}), dict):
            raise ValueError('invalid policy parameters')
        return params
    declared = getattr(function, 'parameters', ())
    for key, value in package.items():
        if key in params or key in ('selection_end', 'warmup', 'forecasts', 'strategy', 'parameters'):
            continue
        if key in declared or type(value) in (int, float, bool):
            params[key] = _parameter(value, key)
        elif not (isinstance(value, dict) and 'forecasts' in value):
            raise ValueError(f'undeclared policy parameter {key}')
    for key, value in package.get('parameters', {}).items():
        if key in keys or key in params or key in ('account', 'market', 'instances', 'forecasts'):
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


@ledger_context()
def decision(account, tick, forecast, package, decide):
    if not tick['tradable']:
        return {}, account.state, None
    now = tick['time']
    market = {k: tick[k] for k in ('time', 'price', 'tradable', 'volume', 'funding') if k in tick}
    view = account.snapshot()
    view['pending'] = account.pending
    config = _readonly(dict(_parameters(package, decide), market=market, account=view))
    current = forecast
    if not hasattr(decide, 'components'):
        row, _ = select(forecast, account.asset, now, config)
        current = _readonly(row)
    targets, state = _call(decide, account.asset, now, current, deepcopy(account.state), config)
    targets = {k: v for k, v in targets.items() if now < v['expires_at']}
    executable = {}
    for owner, target in targets.items():
        spec = config['instances'][owner] if 'instances' in config else config
        kind = target.get('kind', 'weight')
        error = unsupported(target, account.asset)
        if kind != spec.get('output', 'weight'):
            error = f"expected {spec.get('output', 'weight')}, received {kind}"
        if error:
            targets[owner] = dict(decision=target, rejected=f'{owner} at {now}: {error}')
            continue
        key = 'quantity' if kind == 'position' else 'weight'
        if Decimal(str(target[key])) < 0:
            adjusted = dict(target, **{key: 0 if key == 'quantity' else '0'})
            reason = 'long-only: negative target clipped to zero'
            targets[owner] = (dict(decision=target, adjusted=adjusted, reason=reason) if 'kind' in target
                              else dict(adjusted, requested_weight=target['weight'], reason=reason))
            target = adjusted
        executable[owner] = target
    return targets, state, plan(account, executable)


def simulate(events, asset, package, decide):
    account = Account(asset)
    for tick, forecast in events:
        with ledger_context():
            quote(tick)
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
