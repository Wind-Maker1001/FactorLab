"""Registered historical research over operator-trusted immutable V2 releases."""
import json
import os
from pathlib import Path
import re

from factorlab.strategies.package import read_package, strategy_package_identity
from factorlab.strategies.protocol import V2

TRUST_ROOT_ENV = 'FACTORLAB_RESEARCH_STRATEGY_ROOT'
ENTRY = 'strategy_package_replay'


def trusted_release(package_id):
    """Resolve a release from the operator's local code root, never uploaded inputs.

    Setting FACTORLAB_RESEARCH_STRATEGY_ROOT authorizes the installed packages in
    that directory for trusted Python execution. It is not a hostile-code sandbox.
    """
    if not isinstance(package_id, str) or not re.fullmatch('[a-f0-9]{64}', package_id):
        raise ValueError('A fixed StrategyPackage package_id is required')
    configured = os.environ.get(TRUST_ROOT_ENV)
    if not configured:
        raise ValueError('Set ' + TRUST_ROOT_ENV + ' to an operator-approved local release root')
    root = Path(configured).resolve(strict=True)
    release = root / package_id
    if release.is_symlink() or release.resolve(strict=True).parent != root:
        raise ValueError('Trusted release must be an installed package directly under the approved root')
    manifest, _ = read_package(release)
    if manifest['package_id'] != package_id or manifest['interface'] != V2:
        raise ValueError('Trusted release must match the pinned V2 package identity')
    return release, manifest


def validate_inputs(inputs):
    """Validate data and local release identities without executing package Python."""
    definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    if definition.get('market') == 'binance_usdm':
        from factorlab.research.strategy_package_funding import validate_definition, validate_records
        validate_definition(definition)
        if set(inputs) != {'definition', 'events'}:
            raise ValueError('USD-M market definition requires exactly definition and events inputs')
        events = json.loads(Path(inputs['events']).read_text(encoding='utf-8'))
        validate_records(events)
    else:
        from factorlab.research.strategy_package_replay import validate_definition
        validate_definition(definition)
        required = {'definition', 'bars', 'calendar', 'securities', 'fees', 'actions',
                    definition['evaluation']['benchmark']}
        if definition['data']['source_kind'] == 'HISTORICAL_REUSE':
            from factorlab.research.historical_reuse import validate_provenance
            required.add('historical_provenance')
            if 'historical_provenance' not in inputs:
                raise ValueError('Historical reuse requires explicit provenance and clock policy')
            validate_provenance(json.loads(Path(inputs['historical_provenance']).read_text(encoding='utf-8')),
                                definition['data'])
        if not required <= set(inputs):
            raise ValueError('Cash equity definition requires market tables and declared benchmark input')
    release, manifest = trusted_release(definition['package_id'])
    if definition['symbols'] != manifest['symbols']:
        raise ValueError('Research trading symbols must match the fixed package declaration')
    return definition, release, manifest


def admission_bytes(inputs):
    """Estimate loaded tables, retained evidence and one isolated decision worker."""
    validate_inputs(inputs)
    total = 0
    for name, path in inputs.items():
        if name == 'definition':
            continue
        path = Path(path)
        if path.suffix == '.parquet':
            from pyarrow.parquet import ParquetFile
            metadata = ParquetFile(path).metadata
            total += metadata.num_rows * max(8, metadata.num_columns) * 8
        else:
            total += path.stat().st_size
    return total * 12 + 512 * 1024**2


def run_strategy_package(inputs, output):
    definition, release, manifest = validate_inputs(inputs)
    if definition['market'] == 'binance_usdm':
        from factorlab.research.strategy_package_funding import run_funding_replay as run_replay
    else:
        from factorlab.research.strategy_package_replay import run_replay
    report = run_replay(release, definition,
                        {name: path for name, path in inputs.items() if name != 'definition'}, output)
    report['entry'] = ENTRY
    report['package_identity'] = strategy_package_identity(manifest)
    return report
