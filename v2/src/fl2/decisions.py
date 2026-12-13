"""Version-one strategy decisions. The enclosing replay supplies owner and clock."""
from decimal import Decimal, InvalidOperation


def _number(value):
    try:
        return type(value) in (str, int, float) and Decimal(str(value)).is_finite()
    except InvalidOperation:
        return False


def _positive(value):
    return _number(value) and Decimal(str(value)) > 0


def _name(value):
    return isinstance(value, str) and bool(value.strip())


def _integer(value):
    return type(value) is int


def _fields(data, schema):
    if not isinstance(data, dict) or data.keys() != schema.keys():
        raise ValueError(f'expected decision fields {tuple(schema)}')
    for key, check in schema.items():
        if not check(data[key]):
            raise ValueError(f'invalid decision {key}')
    return True


def _leg(data):
    return _fields(data, dict(asset=_name, side=lambda x: x in ('buy', 'sell'), quantity=_positive,
                              hedge_ratio=_positive, residual=_number))


def _limit(data):
    return _fields(data, dict(side=lambda x: x in ('buy', 'sell'), price=_positive,
                              quantity=_positive, expires_at=_integer))


def _list(check, minimum=1):
    return lambda xs: isinstance(xs, list) and len(xs) >= minimum and all(map(check, xs))


_SCHEMA = {
    'weight': dict(weight=_number, benchmark=_name, basis=_name),
    'position': dict(quantity=_integer, unit=_name),
    'risk': dict(measure=_name, amount=_positive, unit=_name, horizon=_name, scope=_name),
    'limits': dict(orders=_list(_limit, 0), cancel=_list(_name, 0)),
    'linked': dict(group=_name, legs=_list(_leg, 2), tolerance=lambda x: _number(x) and Decimal(str(x)) >= 0),
    'quote': dict(bid=_limit, ask=_limit, inventory_min=_integer, inventory_max=_integer),
}


def strategy(kind, asset, expires_at, **terms):
    """Construct a JSON-ready strategy decision, validated identically on read."""
    return read(dict(kind=kind, asset=asset, expires_at=expires_at, version=1, **terms))


def read(data):
    kind = data.get('kind')
    if not _name(kind) or kind not in _SCHEMA:
        raise ValueError(f'unknown strategy decision {kind}')
    _fields(data, dict(kind=_name, version=lambda v: _integer(v) and v == 1,
                       asset=_name, expires_at=_integer, **_SCHEMA[kind]))
    if kind == 'limits' and not (data['orders'] or data['cancel']):
        raise ValueError('empty order intentions')
    if kind == 'quote' and (data['bid']['side'] != 'buy' or data['ask']['side'] != 'sell'
                            or data['inventory_min'] > data['inventory_max']):
        raise ValueError('invalid quote sides or inventory bounds')
    return data


def unsupported(data, asset):
    if 'kind' not in data:
        if not _number(data.get('weight')) or data.keys() - {'weight', 'version', 'expires_at', 'reason', 'requested_weight'}:
            raise ValueError('expected legacy weight decision')
        return None
    kind = read(data)['kind']
    if data['asset'] != asset:
        return 'asset mismatch'
    if kind == 'position' and data['unit'] == ('share' if asset == 'stock' else 'contract'):
        return None
    if kind == 'weight' and (data['benchmark'], data['basis']) == ('account', 'nav'):
        return None
    return f'unsupported {kind} terms for {asset}'
