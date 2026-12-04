"""Public, current-runtime entry for a single frozen model benchmark arm."""
import json
from pathlib import Path
from zipfile import ZipFile

from factorlab.experiments.research_tasks import relative_path

ROLES = ('train', 'valid', 'test')
CHECKPOINTS = {'factor_score': 'factor_score.json', 'ridge': 'coefficients.npz',
               'lightgbm': 'model.txt'}


def validate_parameters(parameters):
    if parameters.get('framework') == 'standard':
        if parameters.get('model') not in ('factor_score', 'ridge', 'lightgbm', 'xgboost', 'mlp', 'gru'):
            raise ValueError('Unregistered standard model')
        return
    if parameters.get('framework', 'fl') not in ('fl', 'qlib'):
        raise ValueError('framework must be fl or qlib')
    if parameters.get('model', 'factor_score') not in CHECKPOINTS:
        raise ValueError('Unregistered model benchmark model')


def output_files(parameters):
    if parameters.get('framework') == 'standard':
        return {'model/result.json', 'model/predictions.csv', 'model/checkpoint.pkl',
                'model/preprocessing.json', *(f'model/{role}_predictions.csv' for role in ROLES),
                *(f'model/{role}_receipt.json' for role in ROLES)}
    return {'model/result.json', 'model/predictions.csv',
            'model/' + CHECKPOINTS[parameters.get('model', 'factor_score')],
            *(f'model/{role}_predictions.csv' for role in ROLES)}


def validate_inputs(inputs):
    """Bind every matrix artifact to an explicitly admitted regular input file."""
    marker = Path(inputs['data'])
    if marker.name != 'manifest.json' or Path(inputs['definition']).suffix.lower() != '.json':
        raise ValueError('Model benchmark requires protocol JSON and matrix manifest.json')
    manifest = json.loads(marker.read_text(encoding='utf-8'))
    if manifest.get('schema') == 'P20_STANDARD_PANEL_V1':
        expected_panel = marker.parent.parent / 'panel.parquet'
        declared = {Path(path).resolve() for name, path in inputs.items() if name not in {'definition', 'data'}}
        if declared != {expected_panel.resolve()}:
            raise ValueError('Standard study requires its explicitly declared panel')
        return marker.parent, manifest
    expected = {role + suffix for role in ROLES for suffix in ('.csv', '.npz')}
    if set(manifest['artifacts']) != expected:
        raise ValueError('Matrix manifest must declare exactly train/valid/test CSV and NPZ')
    declared = {Path(path).resolve() for name, path in inputs.items() if name not in {'definition', 'data'}}
    required = {(marker.parent / relative_path(name)).resolve() for name in expected}
    if declared != required:
        raise ValueError('Every matrix artifact must be explicitly declared in task inputs')
    return marker.parent, manifest


def admission_bytes(inputs):
    _, manifest = validate_inputs(inputs)
    total = 0
    for name, value in inputs.items():
        path = Path(value)
        if path.suffix.lower() == '.npz':
            with ZipFile(path) as archive:
                total += sum(item.file_size for item in archive.infolist())
        else:
            total += path.stat().st_size
    rows = sum(manifest['partitions'][role]['rows'] for role in ROLES)
    # Loaded frames, exchanged arrays and estimator workspace coexist during fitting.
    return 8 * total + rows * len(manifest['features']) * 8 * 8 + 512 * 1024**2


def run_model_benchmark(inputs, output, **parameters):
    if parameters.get('framework') == 'standard':
        from factorlab.research.model_benchmark.standard_worker import run_standard
        validate_inputs(inputs)
        return run_standard(inputs['data'], inputs['definition'], parameters['model'],
                            parameters['seed'], Path(output) / 'model')
    from factorlab.research.model_benchmark.worker import run_model
    bundle, _ = validate_inputs(inputs)
    protocol = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    return run_model(bundle, protocol, parameters['framework'], parameters['model'],
                     parameters['seed'], Path(output) / 'model')
