"""Bind frozen regime studies to explicitly submitted immutable partitions."""
import json
from pathlib import Path

from factorlab.experiments.research_tasks import relative_path
from factorlab.research.data_versions import DataVersionStore


def study_inputs(inputs):
    spec = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    marker = Path(inputs['data']).resolve()
    version = spec['data_version']
    relative_path(version)
    if '/' in version or marker.name != version + '.json' or marker.parent.name != 'versions':
        raise ValueError('Regime data must bind versions/<data_version>.json')
    root = marker.parent.parent
    manifest = DataVersionStore(root).manifest(version)
    if manifest['version_id'] != version:
        raise ValueError('Regime protocol and data version differ')
    symbols = spec['symbols']
    if not symbols or len(set(symbols)) != len(symbols) or set(symbols) - manifest['symbols'].keys():
        raise ValueError('Regime symbols must be unique members of the frozen version')
    required = {marker}
    for key, partition in manifest['partitions'].items():
        if key.split('/')[0] in symbols:
            name = relative_path(partition['path'])
            required.add((root / name).resolve())
    declared = {Path(path).resolve() for name, path in inputs.items() if name != 'definition'}
    if declared != required:
        raise ValueError('Regime inputs must declare exactly the selected version and its symbol partitions')
    return spec, root


def run_regime_optimization(inputs, output):
    from factorlab.experiments.regime_optimization_study import portable, run_study
    _, data_root = study_inputs(inputs)
    summary = run_study(data_root, inputs['definition'], Path(output) / 'study')
    return portable(dict(entry='regime_optimization', **summary))
