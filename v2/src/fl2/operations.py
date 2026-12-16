"""Version-one calls take JSON objects and return JSON objects."""
from copy import deepcopy
import json
import sys
from importlib.util import find_spec


def recover(output):
    from .execution import recover
    return recover(output)


def host_status(**args):
    from .host import status
    return status(**args)


def preview_retirement(**args):
    from .host import retirement_preview
    return retirement_preview(**args)


def export_slice(**args):
    from .history import export
    return export(**args)


def import_slice(**args):
    from .partitions import import_slice
    return import_slice(**args)


def update_market(output, request):
    from .updates import update
    from .history import save
    with open(request, encoding='utf8') as stream:
        receipt = update(**json.load(stream))
    save(output, receipt)
    return receipt


OPERATIONS = {
    'market.update': (update_market, {'request': ''}, 'Publish a local market edition'),
    'market.slice': (export_slice, {'request': ''}, 'Query a frozen local snapshot'),
    'market.import': (import_slice, dict(root='', source='', version='', assets=[], months=[]),
                      'Normalize local monthly partitions'),
    'execution.recover': (recover, {}, 'Reconcile offline account facts and reservations'),
    'host.status': (host_status, {'asset': ''}, 'Read committed Host journal only; no venue reconciliation'),
    'host.retire-plan.preview': (preview_retirement, dict(asset='', simulation_id='', decision_time=-1, oids=[]),
                                 'Preview every child of one local simulation decision; no changes'),
}


def call(request, operations, requires=()):
    def missing(op):
        names = requires.get(op, ()) if isinstance(requires, dict) else requires
        return [name for name in names if find_spec(name) is None]

    try:
        if not isinstance(request, dict) or request.keys() - {'op', 'version', 'args'}:
            raise ValueError('expected {op, version, args}')
        if type(request.get('version')) is not int or request['version'] != 1:
            raise ValueError('expected version 1')
        name = request.get('op')
        if name == 'discover':
            return {'operations': {op: {'version': 1, 'required': {'output': 'result directory'},
                                        'defaults': deepcopy(defaults), 'result': result,
                                        'available': not (absent := missing(op)), 'missing': absent}
                                   for op, (_, defaults, result) in operations.items()}}
        if not isinstance(name, str) or name not in operations:
            raise ValueError('unknown operation; use discover')
        if absent := missing(name):
            return {'error': 'missing_dependency', 'modules': absent}
        function, defaults, _ = operations[name]
        args = request.get('args')
        if not isinstance(args, dict) or not isinstance(args.get('output'), str) or not args['output']:
            raise ValueError('args.output must be a directory name')
        if args.keys() - defaults.keys() - {'output'}:
            raise ValueError('unexpected arguments')
        for key, default in defaults.items():
            value = args.get(key, default)
            if type(value) is not type(default) or (isinstance(value, list) and
                                                     not all(isinstance(x, str) for x in value)):
                raise ValueError(f'expected {key}: {type(default).__name__}')
        return {'result': function(**(defaults | args))}
    except ModuleNotFoundError as exc:
        return {'error': 'missing_dependency', 'module': exc.name, 'detail': str(exc)}
    except (ValueError, OSError, TypeError, KeyError, RuntimeError) as exc:
        return {'error': type(exc).__name__, 'detail': str(exc)}


def invoke(request):
    return call(request, OPERATIONS, {op: ('pyarrow',) for op in ('market.import', 'market.update')})


def cli(invoke):
    argv = sys.argv[1:]
    try:
        if argv == ['-']:
            request = json.load(sys.stdin)
        elif len(argv) <= 2:
            request = {'op': argv[0] if argv else 'discover', 'version': 1,
                       'args': json.loads(argv[1]) if len(argv) == 2 else {}}
        else:
            raise ValueError('expected OP [JSON] or -')
        response = invoke(request)
        print(json.dumps(response, allow_nan=False))
        return int('error' in response)
    except ValueError as exc:
        print(json.dumps({'error': 'invalid_json', 'detail': str(exc)}))
        return 1


def main():
    return cli(invoke)


if __name__ == "__main__":
    sys.exit(main())
