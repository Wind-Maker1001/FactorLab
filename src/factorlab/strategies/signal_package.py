"""Build releases from an explicitly selected private source and resource closure."""
from dataclasses import asdict
from pathlib import Path, PurePosixPath
import json
import re
import tempfile

from .package import MAX_PACKAGE_BYTES, _is_text_member, build_package


_ENTRYPOINT = '''"""Packaged signal strategy entrypoint."""
from factorlab.strategies.signal_runtime import ResearchSignalStrategy


class Strategy(ResearchSignalStrategy):
    def __init__(self, *, account_id, capital, configuration, signal_module,
                 signal_function="calculate_signal"):
        super().__init__(account_id=account_id, capital=capital,
                         configuration=configuration,
                         signal_module=f"{__package__}.private_signal.{signal_module}",
                         signal_function=signal_function)
'''


def _source_closure(private_source, source_files, signal_module):
    root = Path(private_source).resolve(strict=True)
    names = tuple(source_files)
    if not names or len(names) > 253 or len({name.casefold() for name in names}) != len(names):
        raise ValueError('an explicit, bounded, distinct source allowlist is required')
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', signal_module):
        raise ValueError('signal_module must be a dotted Python module name')
    if signal_module.replace('.', '/') + '.py' not in names:
        raise ValueError('signal module missing from source allowlist')
    payload = {}
    remaining = MAX_PACKAGE_BYTES
    for name in names:
        path = PurePosixPath(name)
        if (path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name
                or str(path) != name or len(path.parts) > 9 or not _is_text_member(name)):
            raise ValueError('allowlisted sources must be relative Python, JSON, or license files')
        source = root / name
        if source.is_symlink() or not source.resolve(strict=True).is_relative_to(root):
            raise ValueError('linked private source is not allowed')
        with source.open('rb') as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError('oversized package')
        payload['private_signal/' + name] = data
    payload.setdefault('private_signal/__init__.py', b'')
    return payload


def build_signal_plan(plan_path):
    """Build a JSON array of existing builder arguments, relative to its file.

    This is an offline build recipe, not an installation or execution protocol.
    """
    path = Path(plan_path).resolve(strict=True)
    releases = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(releases, list) or not releases:
        raise ValueError('build plan must be a nonempty array of release configurations')
    results = []
    for release in releases:
        parameters = dict(release)
        for name in ('private_source', 'destination'):
            parameters[name] = path.parent / parameters[name]
        manifest = build_signal_package(**parameters)
        results.append(dict(package_id=manifest['package_id'],
                            destination=str(parameters['destination'])))
    return results


def build_signal_model_refresh(*, baseline_release, model_artifact, code_commit, destination):
    """Replace only the declared frozen model module in an installed signal release."""
    from copy import deepcopy
    from .package import read_package, verify_packaged_model_artifact, verify_artifact_refresh_packages

    baseline, payload = read_package(baseline_release)
    old_sources = {name: data.decode('utf-8') for name, data in payload.items()}
    verify_packaged_model_artifact(baseline, old_sources)
    manifest = deepcopy(baseline)
    metadata = manifest['model_artifact']
    for key in ('kind', 'schema_version', 'artifact_sha256', 'covered_start', 'covered_end'):
        metadata[key] = model_artifact[key]
    for key in ('omit_sndk', 'fitted_months'):
        if key in metadata:
            metadata[key] = (len(model_artifact['models']) if key == 'fitted_months'
                             else model_artifact[key])
    serialized = json.dumps(model_artifact, sort_keys=True, allow_nan=False)
    payload[metadata['file']] = ('import json\nMODEL_ARTIFACT = json.loads(' + repr(serialized) + ')\n').encode('utf-8')
    manifest.update(code_commit=code_commit, migration='artifact_refresh')
    manifest['evidence']['model_artifact_sha256'] = model_artifact['artifact_sha256']
    with tempfile.TemporaryDirectory(prefix='factorlab-signal-refresh-') as directory:
        source = Path(directory)
        for name, data in payload.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # Qualify before creating the archive, including append-only model history.
        new_sources = {name: data.decode('utf-8') for name, data in payload.items()}
        def qualify(candidate):
            verify_artifact_refresh_packages(baseline, candidate,
                                            old_sources=old_sources, new_sources=new_sources)
        return build_package(source, manifest, destination, qualify=qualify)


def build_signal_package(*, private_source, source_files, signal_module,
                         configuration, account_id, capital, code_commit,
                         destination, evidence, signal_function='calculate_signal',
                         dependencies=(), migration='wait_flat', runtime='single',
                         model_artifact=None):
    """Bundle only allowlisted sources; configuration supplies execution authority.

    ``signal_module`` is relative to ``private_source``. Its source closure must
    include all private imports, including package initializers when needed.
    The signal runtime imports that module only when a decision needs it.
    """
    from .signal_runtime import ResearchSignalStrategy

    if runtime == 'single':
        strategy_class = ResearchSignalStrategy
        entrypoint = _ENTRYPOINT
    elif runtime == 'portfolio':
        from .portfolio_signal_runtime import PortfolioSignalStrategy
        strategy_class = PortfolioSignalStrategy
        entrypoint = _ENTRYPOINT.replace(
            'signal_runtime import ResearchSignalStrategy',
            'portfolio_signal_runtime import PortfolioSignalStrategy').replace(
                'class Strategy(ResearchSignalStrategy):', 'class Strategy(PortfolioSignalStrategy):')
    else:
        raise ValueError('unsupported signal runtime')
    payload = _source_closure(private_source, source_files, signal_module)
    if not re.fullmatch(r'[A-Za-z_]\w*', signal_function):
        raise ValueError('signal_function must be a Python identifier')
    parameters = dict(account_id=account_id, capital=str(capital),
                      configuration=configuration, signal_module=signal_module,
                      signal_function=signal_function)
    declaration = strategy_class(**parameters).describe()
    fields = asdict(declaration)
    requirements = {key: fields[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = str(declaration.capital['requested'])
    manifest = dict(schema_version=2, interface='FACTORLAB_DECISION_V2', package=True,
                    strategy_id=declaration.strategy_id, strategy_version=declaration.version,
                    market=declaration.market, account_id=declaration.account_id,
                    symbols=list(declaration.symbols), execution_mode=declaration.decision_kind,
                    requirements=requirements, code_commit=code_commit,
                    entrypoint='strategy:Strategy', configuration=parameters,
                    files=dict.fromkeys(['strategy.py', *payload], ''),
                    dependencies=list(dependencies), evidence=evidence, migration=migration)
    if model_artifact is not None:
        manifest['model_artifact'] = dict(model_artifact)
    with tempfile.TemporaryDirectory(prefix='factorlab-signal-package-') as directory:
        source = Path(directory)
        (source / 'strategy.py').write_text(entrypoint, encoding='utf-8')
        for name, data in payload.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return build_package(source, manifest, destination)
