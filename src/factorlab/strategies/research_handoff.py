"""Verified research provenance exported through the existing StrategyPackage."""
from dataclasses import asdict
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import re
import tempfile

from factorlab.dataset.identity import json_hash, file_hash
from factorlab.experiments import ExperimentTracker
from .package import build_package

STRATEGY_ID = 'negative_funding_sum_168'
HANDOFF_SCHEMA = 'factorlab.research-handoff/v1'
_SOURCE_MODULES = (
    'factorlab.research.alpha_discovery',
    'factorlab.research.cross_sectional_data',
    'factorlab.research.cross_sectional_factors',
    'factorlab.research.cross_sectional_portfolios',
    'factorlab.research.cross_sectional_portfolios_frozen',
    'factorlab.portfolio.construction',
    'factorlab.factors.preprocess',
    'factorlab.factors.market',
    'factorlab.compute.operators',
)


def _hash(value, name):
    if not isinstance(value, str) or re.fullmatch(r'[0-9a-f]{64}', value) is None:
        raise ValueError(name + ' requires a SHA-256 identity')
    return value


def research_evidence(contract, *, artifacts, tracker=None, run_id=None):
    """Verify local receipts and return portable evidence without local paths.

    ``artifacts`` maps logical names to ``path`` and ``sha256`` receipts.
    A historical frozen contract need not be rewritten into a newer run format.
    """
    config = contract['config']
    config_identity = json_hash(config)
    frozen_config = _hash(contract['config_sha256'], 'frozen configuration')
    if config_identity != frozen_config:
        receipt = artifacts.get('research-config')
        if (receipt is None or receipt['sha256'] != frozen_config
                or file_hash(receipt['path']) != frozen_config
                or json.loads(Path(receipt['path']).read_text(encoding='utf-8')) != config):
            raise ValueError('frozen research configuration identity mismatch')
    source_commit = contract['code_commit']
    if not isinstance(source_commit, str) or re.fullmatch(r'[0-9a-f]{40}', source_commit) is None:
        raise ValueError('full research source commit required')
    inputs = contract['input_identity']
    sources = contract['source_identity']
    if not inputs or not sources:
        raise ValueError('frozen research input and source identities required')
    for name, identities in [('inputs', inputs), ('sources', sources)]:
        for fingerprint in identities.values():
            _hash(fingerprint, name)
    if not artifacts:
        raise ValueError('completed research artifact receipts required')
    portable = {}
    for name, receipt in artifacts.items():
        if re.fullmatch(r'[A-Za-z0-9_.-]+', name) is None:
            raise ValueError('artifact names must be portable logical identifiers')
        expected = _hash(receipt['sha256'], name)
        if file_hash(Path(receipt['path'])) != expected:
            raise ValueError('research artifact identity mismatch: ' + name)
        portable[name] = expected
    evidence = dict(schema=HANDOFF_SCHEMA, strategy_id=STRATEGY_ID,
        configuration_sha256=config_identity, frozen_configuration_sha256=frozen_config,
        research_code_commit=source_commit,
        input_identity_sha256=json_hash(inputs), source_identity_sha256=json_hash(sources),
        artifacts=portable, qualification='EXPERIMENTAL_NOT_FINANCIALLY_QUALIFIED',
        execution_authorization=False)
    if (tracker is None) != (run_id is None):
        raise ValueError('tracker and run_id must be supplied together')
    if tracker is None:
        if 'research-audit' not in artifacts:
            raise ValueError('a successful run or completed research-audit receipt is required')
        audit = json.loads(Path(artifacts['research-audit']['path']).read_text(encoding='utf-8'))
        if audit.get(STRATEGY_ID, {}).get('passed') is not True:
            raise ValueError('frozen research account audit did not pass')
    if tracker is not None:
        store = tracker if isinstance(tracker, ExperimentTracker) else ExperimentTracker(tracker)
        record = store.get_run(run_id)
        run = record['payload']['run']
        if run['status'] != 'SUCCEEDED':
            raise ValueError('research run must have completed successfully')
        definition = store.get_experiment(record['experiment_id'])
        if definition['payload']['parameters'] != config:
            raise ValueError('research run parameters differ from frozen configuration')
        evidence['experiment'] = dict(experiment_id=record['experiment_id'], run_id=run_id,
            definition_sha256=definition['sha256'], run_sha256=record['sha256'])
    return evidence


def _source_payloads():
    from importlib.util import find_spec
    paths = {name: Path(find_spec(name).origin) for name in _SOURCE_MODULES}
    return {name: path.read_bytes() for name, path in paths.items()}


def build_research_package(*, strategy_id, strategy_version, account_id, contract,
                           artifacts, code_commit, destination, tracker=None, run_id=None,
                           execution_budget_usdt=None, demo_only=False):
    """Export one supported frozen strategy; account admission remains external."""
    if strategy_id != STRATEGY_ID:
        raise ValueError('unsupported research strategy: ' + strategy_id)
    from .funding_carry_runtime import FundingCarryStrategy
    evidence = research_evidence(contract, artifacts=artifacts, tracker=tracker, run_id=run_id)
    configuration = dict(account_id=account_id, research_config=contract['config'],
                         strategy_version=strategy_version)
    if 'execution-qualification' in artifacts:
        qualification = json.loads(Path(artifacts['execution-qualification']['path']).read_text(encoding='utf-8'))
        symbols = contract['config']['data']['symbols']
        if (not isinstance(qualification, list)
                or len(qualification) != len(symbols)
                or {row['symbol'] for row in qualification} != set(symbols)):
            raise ValueError('execution qualification must cover the frozen research universe exactly')
        allowed = {row['symbol'] for row in qualification if row['status'] == 'CONDITIONAL_EXECUTABLE'}
        configuration['executable_symbols'] = [symbol for symbol in symbols if symbol in allowed]
        if not allowed:
            raise ValueError('no execution-qualified research symbols')
    if execution_budget_usdt is not None:
        configuration['execution_budget_usdt'] = str(execution_budget_usdt)
    declaration = FundingCarryStrategy(**configuration).describe()
    if execution_budget_usdt is not None:
        configuration['execution_budget_usdt'] = str(declaration.capital['requested'])
    fields = asdict(declaration)
    requirements = {key: fields[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = str(declaration.capital['requested'])
    if demo_only:
        evidence['champion_promotion'] = False
    shared_sources = _source_payloads()
    fingerprints = {name: sha256(data).hexdigest() for name, data in shared_sources.items()}
    evidence['runtime_sources'] = fingerprints
    # Guard the shared mathematical implementation before importing the bundled adapter.
    entry = '''"""Frozen research strategy entrypoint."""
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path

EXPECTED = %r
for module, expected in EXPECTED.items():
    if sha256(Path(find_spec(module).origin).read_bytes()).hexdigest() != expected:
        raise ValueError('installed research runtime differs from frozen package: ' + module)

from .runtime import FundingCarryStrategy

class Strategy(FundingCarryStrategy):
    pass
''' % fingerprints
    payloads = {'strategy.py': entry.encode(),
                'runtime.py': Path(__file__).with_name('funding_carry_runtime.py').read_bytes()}
    for name, data in shared_sources.items():
        payloads['research_sources/' + name.replace('.', '/') + '.py'] = data
    manifest = dict(schema_version=2, interface='FACTORLAB_DECISION_V2', package=True,
        strategy_id=declaration.strategy_id, strategy_version=declaration.version,
        market=declaration.market, account_id=account_id, symbols=declaration.symbols,
        execution_mode=declaration.decision_kind, requirements=requirements,
        code_commit=code_commit, entrypoint='strategy:Strategy',
        files={name: '' for name in payloads}, configuration=configuration,
        dependencies=[name + '==' + metadata.version(name) for name in ('numpy', 'pandas')],
        evidence=evidence, migration='wait_flat')
    if demo_only:
        manifest['validation_scope'] = 'DEMO_ONLY'
    with tempfile.TemporaryDirectory(prefix='factorlab-research-package-') as temporary:
        source = Path(temporary)
        for name, data in payloads.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return build_package(source, manifest, destination)
