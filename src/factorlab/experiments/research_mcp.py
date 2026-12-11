"""Optional client-owned stdio transport for the registered research services."""
import argparse
import json
from functools import partial
from pathlib import Path

from .workload_registry import workload_scope


def _schema(properties, required=(), **constraints):
    return dict(type='object', properties=properties, required=list(required),
                additionalProperties=False, **constraints)


_STRING = {'type': 'string', 'minLength': 1}
_PAGE = {'type': 'integer', 'minimum': 1, 'maximum': 1000, 'default': 50}
_DATA = dict(inventory=_STRING, version_store=_STRING, catalog=_STRING, version=_STRING, limit=_PAGE,
             offset={'type': 'integer', 'minimum': 0, 'default': 0},
             source=_STRING, data_type=_STRING,
             requirements={'type': 'object', 'description': 'Optional declared metadata requirements; matching is not data admission.'})
_TOOLS = {
    'discover': ('List all registered research capabilities. Call with {}. Use describe for an exact registered entry. No algorithm execution.',
                 _schema({})),
    'describe': ('Describe one exact registered research entry, including its input contract. No list/all aliases.',
                 _schema({'entry': _STRING}, ['entry'])),
    'data': ('Inspect metadata. Supply exactly one of inventory, version_store or catalog. Catalog requirements match all registered compatible partitions; legacy inputs match only the selected page. Follow next_offset with unchanged filters.',
             _schema(_DATA)),
    'validate': ('Validate a version-1 manifest and declared inputs; errors retain JSON-pointer paths.',
                 _schema({'manifest': _STRING}, ['manifest'])),
    'plan': ('Read-only resource admission plan. A plan does not authorize cloud use or execute research.',
             _schema({'manifest': _STRING}, ['manifest'])),
    'submit': ('Run an existing local research batch synchronously via its isolated Runner. Writes a NEW output directory and Tracker. Not a durable asynchronous submit; do not repeat to query status.',
               _schema({'manifest': _STRING, 'output': _STRING}, ['manifest', 'output'])),
    'status': ('Read a batch state.json without executing or resubmitting research.',
               _schema({'source': _STRING}, ['source'])),
    'results': ('Read bounded Tracker summaries. Follow next_cursor as after with unchanged filters; never creates/rebuilds an index.',
                _schema(dict(tracker=_STRING, limit=_PAGE, after=_STRING, model=_STRING,
                             status=_STRING, qualification=_STRING), ['tracker'])),
    'result': ('Read one bounded run summary, financial qualification and artifact references, not full trajectories.',
               _schema({'tracker': _STRING, 'run_id': _STRING}, ['tracker', 'run_id'])),
    'compare': ('Compare 2–100 distinct recorded runs under existing evaluation-identity and qualification rules. Incompatibility returns reasons, not rankings.',
                _schema({'tracker': _STRING, 'run_ids': {'type': 'array', 'items': _STRING,
                         'minItems': 2, 'maxItems': 100, 'uniqueItems': True}}, ['tracker', 'run_ids'])),
    'reproduce': ('Inspect reproduction argument arrays and recorded artifacts. Does not execute them.',
                  _schema({'tracker': _STRING, 'run_id': _STRING}, ['tracker', 'run_id'])),
}


class ResearchInputError(ValueError):
    def __init__(self, path, error):
        super().__init__(str(error))
        self.path = path


def _at(path, function, *args, **kwargs):
    from factorlab.experiments.research_service import MissingTrackerIndex
    try:
        return function(*args, **kwargs)
    except MissingTrackerIndex as error:
        raise ResearchInputError('/tracker', error) from error
    except (OSError, ValueError) as error:
        raise ResearchInputError(path, error) from error


@workload_scope()
def _invoke(name, arguments):
    from factorlab.experiments import research_discovery as discovery
    from factorlab.experiments import research_service as service
    args = dict(arguments)
    for key in ('manifest', 'output', 'source', 'tracker', 'inventory', 'version_store', 'catalog'):
        # Data source is a metadata filter, not a filesystem path.
        if key in args and not (name == 'data' and key == 'source'):
            args[key] = Path(args[key])
    if name == 'discover':
        return discovery.capabilities()
    if name == 'describe':
        return _at('/entry', discovery.describe, args['entry'])
    if name == 'validate':
        return discovery.validate_report(args['manifest'])
    if name == 'plan':
        return _at('/manifest', service.plan, args['manifest'])
    if name == 'submit':
        from factorlab.experiments.research_batch import run_batch
        from factorlab.experiments.research_tasks import ManifestError
        try:
            report = run_batch(args['manifest'], args['output'])
        except ManifestError as error:
            return dict(interface_version=1, valid=False, diagnostics=[error.to_dict()])
        except FileExistsError as error:
            raise ResearchInputError('/output', error) from error
        except OSError as error:
            field = ('/output' if error.filename and
                     Path(error.filename).resolve().is_relative_to(args['output'].resolve()) else '/manifest')
            raise ResearchInputError(field, error) from error
        except ValueError as error:
            raise ResearchInputError('/manifest', error) from error
        return dict(interface_version=1, execution_mode='SYNCHRONOUS_LOCAL',
                    source=str(args['output'].resolve()), tracker=str((args['output'] / 'tracker').resolve()),
                    state=report['state'], elapsed_seconds=report['elapsed_seconds'],
                    outcomes=report['outcomes'])
    if name == 'data':
        requirements = args.pop('requirements', None)
        field = '/catalog' if 'catalog' in args else '/inventory' if 'inventory' in args else '/version_store'
        if 'version' in args and 'version_store' not in args:
            raise ResearchInputError('/version', 'version requires version_store')
        if requirements is not None and 'catalog' in args:
            return _at('/requirements', service.match, requirements, **args)
        page = _at(field, service.data, **args)
        if requirements is None:
            return page
        from factorlab.experiments.research_data_discovery import match_assets
        report = _at('/requirements', match_assets, page['assets'], requirements)
        report.update(next_offset=page['next_offset'], candidate_scope='SELECTED_PAGE')
        return report
    if name == 'status':
        return _at('/source', service.status, args['source'])
    tracker = args.pop('tracker')
    from factorlab.experiments.tracker import _id
    if 'after' in args:
        _at('/after', _id, args['after'])
    if 'run_id' in args:
        _at('/run_id', _id, args['run_id'])
        return _at('/run_id', getattr(service, name), tracker, **args)
    if name == 'compare':
        for index, run_id in enumerate(args['run_ids']):
            _at('/run_ids/' + str(index), _id, run_id)
        return _at('/run_ids', service.compare, tracker, args['run_ids'])
    return _at('/tracker', getattr(service, name), tracker, **args)


def create_server():
    """Construct the optional protocol endpoint without importing numerical backends."""
    import anyio
    from jsonschema import Draft202012Validator
    from mcp import types
    from mcp.server.lowlevel import Server

    server = Server('factorlab-research')
    validators = {name: Draft202012Validator(schema) for name, (_, schema) in _TOOLS.items()}

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=name, description=description, inputSchema=schema,
                           outputSchema={'type': 'object'},
                           annotations=types.ToolAnnotations(readOnlyHint=name != 'submit',
                               destructiveHint=False, idempotentHint=name != 'submit', openWorldHint=False))
                for name, (description, schema) in _TOOLS.items()]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        if name not in _TOOLS:
            value = dict(interface_version=1, ok=False, errors=[dict(
                code='UNKNOWN_TOOL', path='/name', message='Unknown research tool: ' + name)])
        else:
            errors = []
            for error in validators[name].iter_errors(arguments):
                path = '/' + '/'.join(str(part).replace('~', '~0').replace('/', '~1')
                                      for part in error.absolute_path)
                if error.validator == 'required':
                    for field in error.validator_value:
                        if field not in error.instance:
                            errors.append(dict(code='INVALID_ARGUMENT', path=path.rstrip('/') + '/' + field,
                                               message='Required field is missing'))
                else:
                    errors.append(dict(code='INVALID_ARGUMENT', path=path, message=error.message))
            if errors:
                value = dict(interface_version=1, ok=False, errors=errors)
            else:
                try:
                    # Keep protocol/status responsive; this is not a background job or durable queue.
                    value = await anyio.to_thread.run_sync(partial(_invoke, name, arguments))
                except ResearchInputError as error:
                    value = dict(interface_version=1, ok=False, errors=[dict(
                        code='RESEARCH_INPUT_ERROR', path=error.path, message=str(error))])
        from factorlab.console.data import public
        value = public(value, redact_paths=False)
        failed = value.get('ok') is False or value.get('valid') is False
        return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(
            value, separators=(',', ':'), allow_nan=False))], structuredContent=value, isError=failed)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        import anyio
        from mcp.server.stdio import stdio_server
    except ModuleNotFoundError as error:
        if error.name not in {'mcp', 'anyio'}:
            raise
        parser.exit(2, 'Install factorlab[research-mcp] to use the optional stdio interface.\n')
    server = create_server()

    async def run():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)


if __name__ == '__main__':
    main()
