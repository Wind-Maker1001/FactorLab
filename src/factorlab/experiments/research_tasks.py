"""Versioned, allowlisted research submissions; placement is not a numerical backend."""
import json
import math
from pathlib import Path, PurePosixPath
import re

RESEARCH_ENTRIES = ('factor_research', 'alpha_discovery', 'strategy_replay', 'tier2_mc', 'v179_v182_ridge',
                    'stationary_bootstrap', 'overfitting', 'permutation_replay', 'regime_optimization',
                    'parameter_robustness', 'strategy_stress', 'model_benchmark', 'model_lifecycle', 'cross_strategy', 'model_drift', 'market_economics', 'strategy_package_replay')
ENTRIES = ('gbm', 'bootstrap', 'static_grid', 'grid_scan', 'benchmark', 'multi_mechanism') + RESEARCH_ENTRIES
CPU_ENTRIES = ('multi_mechanism', 'grid_scan') + RESEARCH_ENTRIES
DEVICES = ('cpu', 'local_gpu', 'colab', 'auto')
BENCHMARKS = ('mc_colab_02_reliability', 'mc_colab_02_scale')
PARAMETERS = {
    'strategy_package_replay': set(),
    'market_economics': set(),
    'cross_strategy': set(),
    'model_drift': set(),
    'model_benchmark': {'framework', 'model', 'seed'},
    'model_lifecycle': {'stage'},
    'regime_optimization': {'workers', 'output_level'},
    'parameter_robustness': set(),
    'strategy_stress': set(),
    'stationary_bootstrap': {'paths', 'steps', 'batch_size', 'seed', 'mean_block_length', 'output_level'},
    'overfitting': {'partitions', 'batch_size', 'benchmark_sharpe', 'confidence', 'output_level'},
    'permutation_replay': {'paths', 'seed', 'workers', 'null_variants', 'output_level'},
    'v179_v182_ridge': {'target_month', 'generated_at', 'end', 'omit_sndk', 'build_packages', 'account_id', 'capital', 'migration'},
    'gbm': {'paths', 'steps', 'assets', 'batch_size', 'seed'},
    'bootstrap': {'paths', 'steps', 'assets', 'batch_size', 'seed'},
    'static_grid': {'paths', 'batch_size', 'seed'},
    'grid_scan': {'batch_size', 'output_level'},
    'benchmark': {'benchmark', 'first_seed_only', 'statistics', 'workers'},
    'multi_mechanism': {'stage', 'workers', 'output_level'},
    'factor_research': {'stage', 'output_level'},
    'alpha_discovery': {'stage', 'candidate', 'case', 'window', 'output_level'},
    'strategy_replay': {'output_level'},
    'tier2_mc': {'paths', 'steps', 'seed', 'workers', 'model', 'block_size', 'output_level'},
}


def output_policy(level):
    if not isinstance(level, str) or level not in ('summary', 'standard', 'full'):
        raise ValueError('output_level must be summary, standard or full')
    if level != 'summary':
        raise ValueError('existing grid scan supports summary only; standard/full are unavailable')
    return dict(schema_version=1, level=level, complete_audit=False,
                retained_evidence='exact_per_path_metric_vectors_and_paired_statistics',
                omitted_evidence=['observation_traces', 'fills', 'events'])


def relative_path(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        raise ValueError('A nonempty portable relative path is required')
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in ('', '.', '..') for p in value.split('/')):
        raise ValueError('Absolute paths and traversal are not allowed')
    return path


def input_path(root, value):
    path = relative_path(value)
    if path.suffix.lower() not in ('.json', '.csv', '.npy', '.npz', '.parquet'):
        raise ValueError('Only explicit research data formats may be uploaded')
    if re.search(r'credential|secret|token|password|private|service.account|^\.?env', path.name, re.I):
        raise ValueError('Credential-like inputs are not research data')
    root = Path(root).resolve()
    candidate = root
    for part in path.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError('Symbolic links are not valid research inputs')
    if not candidate.resolve().is_relative_to(root) or not candidate.is_file():
        raise ValueError('Input must be an existing file inside the manifest directory')
    return candidate


def panel_input_root(inputs, name='data', *, funding_only=False):
    """Bind collector files through the existing explicit named-input mapping."""
    marker = Path(inputs[name]).resolve()
    if marker.name != 'qualification_manifest.json':
        raise ValueError(name + ' must bind qualification_manifest.json')
    declared = {Path(value).resolve() for value in inputs.values()}
    manifest = json.loads(marker.read_text(encoding='utf-8'))
    for symbol in manifest['symbols']:
        relative_path(symbol)
        if '/' in symbol:
            raise ValueError('Collector symbols must be single path segments')
        names = ['funding.parquet'] if funding_only else ['bars_1h.parquet', 'funding.parquet']
        rules = marker.parent / symbol / 'current_rules.json'
        if not funding_only and rules.exists():
            names.append('current_rules.json')
        for filename in names:
            path = (marker.parent / symbol / filename).resolve()
            if path not in declared:
                raise ValueError('Collector file is not declared in manifest inputs: ' + symbol + '/' + filename)
    return marker.parent


def version_input_root(inputs, version, symbols):
    """Bind an immutable version marker and every selected-symbol partition."""
    from factorlab.research.data_versions import DataVersionStore
    marker = Path(inputs['data']).resolve()
    relative_path(version)
    if '/' in version or marker.name != version + '.json' or marker.parent.name != 'versions':
        raise ValueError('Version data must bind versions/<data_version>.json')
    root = marker.parent.parent
    manifest = DataVersionStore(root).manifest(version)
    if manifest['version_id'] != version:
        raise ValueError('Protocol and data version differ')
    if not symbols or len(set(symbols)) != len(symbols) or set(symbols) - manifest['symbols'].keys():
        raise ValueError('Symbols must be unique members of the frozen version')
    required = {marker}
    for key, partition in manifest['partitions'].items():
        if key.split('/')[0] in symbols:
            required.add((root / relative_path(partition['path'])).resolve())
    declared = {Path(path).resolve() for name, path in inputs.items() if name != 'definition'}
    if declared != required:
        raise ValueError('Inputs must declare exactly the selected version and its symbol partitions')
    return root


def positive(value, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(name + ' must be positive and finite')
    if integer and type(value) is not int:
        raise ValueError(name + ' must be an integer')


def validate_manifest(manifest, root=None):
    allowed = {'schema_version', 'commit', 'timeout_seconds', 'budget_cu', 'tasks'}
    if set(manifest) != allowed or manifest['schema_version'] != 1:
        raise ValueError('Unsupported research manifest fields/schema')
    if not isinstance(manifest['commit'], str) or not re.fullmatch('[a-f0-9]{40}', manifest['commit']):
        raise ValueError('A full Git commit is required')
    positive(manifest['timeout_seconds'], 'batch timeout')
    budget = manifest['budget_cu']
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or not math.isfinite(budget) or budget < 0:
        raise ValueError('CU budget must be finite and nonnegative')
    if not isinstance(manifest['tasks'], list) or not manifest['tasks']:
        raise ValueError('At least one task is required')
    ids = set()
    for task in manifest['tasks']:
        required = {'id', 'entry', 'parameters', 'inputs', 'device', 'memory_budget_mb',
                    'gpu_memory_limit_mb', 'timeout_seconds', 'outputs'}
        if set(task) != required:
            raise ValueError('Unsupported or missing task fields')
        name = task['id']
        if not isinstance(name, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', name) or name.casefold() in ids:
            raise ValueError('Unique filesystem-safe task IDs are required')
        ids.add(name.casefold())
        if task['entry'] not in ENTRIES or task['device'] not in DEVICES:
            raise ValueError('Unregistered research entry or placement')
        if task['entry'] in CPU_ENTRIES and task['device'] not in {'cpu', 'auto'}:
            raise ValueError('Registered historical/account research and scans are CPU-only')
        if task['device'] == 'colab' and budget <= 0:
            raise ValueError('Colab requires a positive CU budget')
        positive(task['memory_budget_mb'], 'host memory budget', True)
        if task['gpu_memory_limit_mb'] is not None:
            positive(task['gpu_memory_limit_mb'], 'GPU memory budget', True)
        positive(task['timeout_seconds'], 'task timeout')
        params = task['parameters']
        if not isinstance(params, dict) or set(params) - PARAMETERS[task['entry']]:
            raise ValueError('Unregistered research parameters')
        if 'output_level' in params:
            level = params['output_level']
            levels = ('summary', 'audit') if task['entry'] == 'regime_optimization' else ('summary', 'standard', 'full')
            if not isinstance(level, str) or level not in levels:
                raise ValueError('Unsupported output_level for research entry')
            if task['entry'] == 'grid_scan':
                output_policy(level)
        if task['entry'] == 'factor_research' and params.get('stage', 'factors') not in {'qualify', 'universe', 'freeze', 'factors'}:
            raise ValueError('Unregistered factor research stage')
        if task['entry'] == 'alpha_discovery' and params.get('stage') not in {'freeze', 'screen', 'test', 'account', 'export'}:
            raise ValueError('Unregistered Alpha discovery stage')
        if task['entry'] in {'factor_research', 'alpha_discovery', 'tier2_mc'} and params.get('output_level', 'summary') != 'summary':
            raise ValueError('This research stage retains its existing summary evidence only')
        if task['entry'] == 'regime_optimization' and params.get('workers', 1) > 2:
            raise ValueError('Regime account workers must lie in [1, 2]')
        if task['entry'] in RESEARCH_ENTRIES and params.get('workers', 1) > 16:
            raise ValueError('Research workers must lie in [1, 16]')
        for key in ('paths', 'steps', 'assets', 'batch_size', 'workers', 'block_size'):
            if key in params:
                positive(params[key], key, True)
        if 'seed' in params and (type(params['seed']) is not int or not 0 <= params['seed'] < 2**32):
            raise ValueError('Seed must be a uint32')
        if task['entry'] in {'strategy_replay', 'tier2_mc'}:
            from factorlab.experiments.strategy_workloads import validate_strategy_parameters
            validate_strategy_parameters(task['entry'], params)
        if task['entry'] in {'stationary_bootstrap', 'overfitting'}:
            from factorlab.experiments.statistical_workloads import validate_statistical_parameters
            validate_statistical_parameters(task['entry'], params)
        if task['entry'] == 'permutation_replay' and 'null_variants' in params:
            from factorlab.experiments.permutation_workloads import VARIANTS
            variants = params['null_variants']
            if (not isinstance(variants, list) or not variants
                    or any(not isinstance(v, str) or not v for v in variants)
                    or len(set(variants)) != len(variants) or set(variants) - set(VARIANTS)):
                raise ValueError('null_variants must be a nonempty unique list of registered hypotheses')
        if task['entry'] == 'v179_v182_ridge':
            from factorlab.experiments.ridge_workloads import validate_ridge_parameters
            validate_ridge_parameters(params)
        if task['entry'] == 'model_benchmark':
            from factorlab.experiments.model_benchmark_workloads import validate_parameters
            validate_parameters(params)
        if task['entry'] == 'benchmark':
            if params.get('benchmark') not in BENCHMARKS:
                raise ValueError('Unregistered benchmark configuration')
            for key in ('first_seed_only', 'statistics'):
                if key in params and type(params[key]) is not bool:
                    raise ValueError(key + ' must be boolean')
        if task['entry'] == 'multi_mechanism' and params.get('stage') not in {
                'history', 'overlay_ablation', 'bh_lifecycle', 'cross_sectional_replay'}:
            raise ValueError('Unregistered multi_mechanism stage; use registered MC entries for accelerator risk')
        if task['entry'] == 'multi_mechanism' and 'output_level' in params and params['stage'] != 'cross_sectional_replay':
            raise ValueError('output_level is supported only for cross-sectional shared-account replay')
        if task['entry'] == 'multi_mechanism' and 'workers' in params:
            if params['stage'] != 'cross_sectional_replay' or params['workers'] > 16:
                raise ValueError('Bounded workers are only supported for cross-sectional replay (1-16)')
        inputs = task['inputs']
        if not isinstance(inputs, dict):
            raise ValueError('Inputs must be a named mapping')
        if task['entry'] == 'strategy_package_replay':
            required_inputs = {'definition', 'bars', 'calendar', 'securities', 'fees', 'actions'}
            receipt_inputs = {name for name in inputs if re.fullmatch('prediction_receipt_[a-zA-Z0-9_]+', name)}
            optional_inputs = {'reference_observations', 'benchmark', 'prediction_definition'} | receipt_inputs
            if set(inputs) != {'definition', 'events'} and (
                    not required_inputs <= set(inputs) or set(inputs) - required_inputs - optional_inputs):
                raise ValueError('Package research requires explicit market tables or USD-M events and named reference artifacts')
            if receipt_inputs and 'prediction_definition' not in inputs:
                raise ValueError('Prediction receipts require a pinned admission definition')
        elif task['entry'] == 'v179_v182_ridge':
            from factorlab.experiments.ridge_workloads import RIDGE_INPUTS
            if set(inputs) != RIDGE_INPUTS or any(Path(value).suffix.lower() != '.parquet' for value in inputs.values()):
                raise ValueError('Ridge requires eight original symbol parquet inputs and ^SP500TR benchmark')
        elif task['entry'] == 'model_benchmark':
            if not {'definition', 'data'} <= set(inputs) or any(
                    not isinstance(key, str) or (key not in {'definition', 'data'}
                    and not re.fullmatch('data_[a-zA-Z0-9_]+', key)) for key in inputs):
                raise ValueError('Model benchmark requires definition, data and explicit data_ artifacts')
        elif task['entry'] == 'model_lifecycle':
            stage = params.get('stage')
            expected = {'definition', 'data'} | ({'checkpoint'} if stage == 'infer' else set())
            if stage == 'fuse':
                if 'definition' not in inputs or len(inputs) < 2:
                    raise ValueError('Fusion requires definition and explicit receipt inputs')
            elif stage not in {'train', 'infer'} or set(inputs) != expected:
                raise ValueError('Model lifecycle requires train/infer/fuse and explicit model inputs')
        elif task['entry'] in {'cross_strategy', 'model_drift'}:
            if set(inputs) != {'definition', 'data'}:
                raise ValueError('Research requires exactly definition and data')
        elif task['entry'] == 'parameter_robustness':
            if set(inputs) != {'definition', 'data'}:
                raise ValueError('Parameter robustness requires definition and frozen surface data')
        elif task['entry'] == 'market_economics':
            if 'definition' not in inputs or any(not re.fullmatch('[a-z][a-z0-9_]*', key) for key in inputs):
                raise ValueError('Economics requires a definition and explicit version partitions')
        elif task['entry'] == 'strategy_stress':
            if 'definition' not in inputs or any(
                    not isinstance(key, str) or not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]*', key)
                    for key in inputs):
                raise ValueError('Strategy stress requires a definition and explicit named inputs')
        elif task['entry'] == 'regime_optimization':
            if not {'definition', 'data'} <= set(inputs) or any(
                    not isinstance(key, str) or (key not in {'definition', 'data'}
                    and not key.startswith('data_')) for key in inputs):
                raise ValueError('Regime research requires definition, data and explicit data_ partitions')
        elif task['entry'] in {'factor_research', 'alpha_discovery'}:
            trees = ('data',) if task['entry'] == 'factor_research' else ('data', 'terminal_funding', 'study')
            allowed_names = {'definition', 'config', *trees}
            if any(not isinstance(key, str) or (key not in allowed_names and not any(key.startswith(tree + '_') for tree in trees)) for key in inputs):
                raise ValueError('Unregistered research input name')
            required_inputs = ({'data'} if params.get('stage') == 'qualify' else {'definition', 'data'}) if task['entry'] == 'factor_research' else ({'config', 'data'} if params['stage'] == 'freeze' else {'study', 'data'})
            if not required_inputs <= set(inputs):
                raise ValueError('Missing research definition or data binding')
        else:
            expected = ({'definition', 'data'} if task['entry'] in {'multi_mechanism', 'grid_scan', 'strategy_replay', 'tier2_mc', 'stationary_bootstrap', 'overfitting', 'permutation_replay'}
                        else {'definition'} if task['entry'] == 'static_grid'
                        else ({'returns'} if task['entry'] == 'bootstrap' else set()))
            if set(inputs) - expected or (task['entry'] in {'static_grid', 'multi_mechanism', 'grid_scan', 'strategy_replay', 'tier2_mc', 'stationary_bootstrap', 'overfitting', 'permutation_replay'} and set(inputs) != expected):
                raise ValueError('Unexpected or missing registered input')
        for value in inputs.values():
            relative_path(value)
            if root is not None:
                input_path(root, value)
        if task['entry'] == 'strategy_package_replay' and root is not None:
            from factorlab.experiments.strategy_package_workloads import validate_inputs
            validate_inputs({name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'model_benchmark' and root is not None:
            from factorlab.experiments.model_benchmark_workloads import validate_inputs
            validate_inputs({name: input_path(root, value) for name, value in inputs.items()})
        if root is not None and task['entry'] == 'model_lifecycle':
            from factorlab.experiments.model_lifecycle_tasks import validate_inputs
            validate_inputs({name: input_path(root, value) for name, value in inputs.items()}, params['stage'])
        if task['entry'] == 'cross_strategy' and root is not None:
            from factorlab.experiments.cross_strategy_workloads import validate_inputs
            validate_inputs({name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'market_economics' and root is not None:
            from factorlab.experiments.market_economics import validate_inputs
            validate_inputs({name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'model_drift' and root is not None:
            from factorlab.experiments.model_drift_workloads import validate_inputs
            validate_inputs({name: input_path(root, value) for name, value in inputs.items()})
        outputs = task['outputs']
        if not isinstance(outputs, list) or not outputs or len(set(outputs)) != len(outputs):
            raise ValueError('Unique declared outputs are required')
        if task['entry'] in {'cross_strategy', 'model_drift', 'market_economics', 'strategy_package_replay'} and not {'definition.json', 'study.json'} <= set(outputs):
            raise ValueError('Research outputs must declare definition.json and study.json')
        if task['entry'] == 'model_benchmark':
            from factorlab.experiments.model_benchmark_workloads import output_files
            if not output_files(params) <= set(outputs):
                raise ValueError('Model benchmark outputs must declare summary, predictions and checkpoint files')
        for value in outputs:
            relative_path(value)
    return manifest


def load_manifest(path):
    path = Path(path).resolve()
    return validate_manifest(json.loads(path.read_text(encoding='utf-8')), path.parent)
