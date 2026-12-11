"""Versioned, allowlisted research submissions; placement is not a numerical backend."""
import json
import math
from pathlib import Path, PurePosixPath
import re

from factorlab.experiments.research_contracts import (
    ALPHA_STAGES, FACTOR_STAGES, INPUT_FORMATS, MULTI_STAGES,
    COMPARISON_CAPABILITIES, comparison_capability, positive,
    PERMUTATION_VARIANTS, ManifestError, at, input_contract, pointer, validate_common_parameters,
)

RESEARCH_ENTRIES = ('factor_research', 'alpha_discovery', 'strategy_replay', 'tier2_mc', 'v179_v182_ridge',
                    'stationary_bootstrap', 'overfitting', 'permutation_replay', 'regime_optimization',
                    'parameter_robustness', 'strategy_stress', 'model_benchmark', 'model_lifecycle', 'cross_strategy', 'model_drift', 'market_economics', 'financial_econometrics', 'credit_risk', 'fixed_income', 'strategy_package_replay')
ENTRIES = ('gbm', 'bootstrap', 'static_grid', 'grid_scan', 'benchmark', 'multi_mechanism') + RESEARCH_ENTRIES
CPU_ENTRIES = ('multi_mechanism', 'grid_scan') + RESEARCH_ENTRIES
DEVICES = ('cpu', 'local_gpu', 'colab', 'auto')
BENCHMARKS = ('mc_colab_02_reliability', 'mc_colab_02_scale')
PARAMETERS = {
    'strategy_package_replay': set(),
    'financial_econometrics': set(),
    'credit_risk': set(),
    'fixed_income': set(),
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
    'v179_v182_ridge': {'target_month', 'target_month_only', 'generated_at', 'end', 'omit_sndk', 'build_packages', 'account_id', 'capital', 'migration', 'source_identity', 'input_identity', 'data_revisions'},
    'gbm': {'paths', 'steps', 'assets', 'batch_size', 'seed'},
    'bootstrap': {'paths', 'steps', 'assets', 'batch_size', 'seed'},
    'static_grid': {'paths', 'batch_size', 'seed'},
    'grid_scan': {'batch_size', 'output_level'},
    'benchmark': {'benchmark', 'first_seed_only', 'statistics', 'workers'},
    'multi_mechanism': {'stage', 'workers', 'output_level'},
    'factor_research': {'stage', 'output_level'},
    'alpha_discovery': {'stage', 'candidate', 'case', 'window', 'output_level', 'source_names'},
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
    if path.suffix.lower() not in INPUT_FORMATS:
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


def validate_manifest(manifest, root=None):
    allowed = {'schema_version', 'commit', 'timeout_seconds', 'budget_cu', 'tasks'}
    if not isinstance(manifest, dict):
        raise ManifestError('Research manifest must be an object', code='INVALID_TYPE')
    if set(manifest) != allowed:
        missing, unexpected = sorted(allowed - manifest.keys()), sorted(manifest.keys() - allowed)
        raise ManifestError('Unsupported research manifest fields/schema',
                            path='/' + pointer((missing or unexpected)[0]), code='INVALID_FIELDS',
                            context={'missing': missing, 'unexpected': unexpected})
    if manifest['schema_version'] != 1:
        raise ManifestError('Unsupported research manifest fields/schema', path='/schema_version',
                            context={'allowed': [1]})
    if not isinstance(manifest['commit'], str) or not re.fullmatch('[a-f0-9]{40}', manifest['commit']):
        raise ManifestError('A full Git commit is required', path='/commit')
    at('/timeout_seconds', positive, manifest['timeout_seconds'], 'batch timeout')
    budget = manifest['budget_cu']
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or not math.isfinite(budget) or budget < 0:
        raise ManifestError('CU budget must be finite and nonnegative', path='/budget_cu')
    if not isinstance(manifest['tasks'], list) or not manifest['tasks']:
        raise ManifestError('At least one task is required', path='/tasks')
    from factorlab.experiments.workload_registry import installed_workloads
    workloads = installed_workloads()
    if set(workloads) & set(ENTRIES):
        raise ValueError('Installed workload shadows a public entry')
    ids = set()
    for index, task in enumerate(manifest['tasks']):
        base = '/tasks/' + str(index)
        required = {'id', 'entry', 'parameters', 'inputs', 'device', 'memory_budget_mb',
                    'gpu_memory_limit_mb', 'timeout_seconds', 'outputs'}
        if not isinstance(task, dict):
            raise ManifestError('Research task must be an object', path=base, code='INVALID_TYPE')
        if set(task) != required:
            missing, unexpected = sorted(required - task.keys()), sorted(task.keys() - required)
            raise ManifestError('Unsupported or missing task fields',
                                path=base + '/' + pointer((missing or unexpected)[0]), code='INVALID_FIELDS',
                                context={'missing': missing, 'unexpected': unexpected})
        name = task['id']
        if not isinstance(name, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', name) or name.casefold() in ids:
            raise ManifestError('Unique filesystem-safe task IDs are required', path=base + '/id')
        ids.add(name.casefold())
        workload = workloads.get(task['entry'])
        if task['entry'] not in ENTRIES and workload is None:
            raise ManifestError('Unregistered research entry or placement', path=base + '/entry',
                                context={'allowed': list(ENTRIES)})
        if task['device'] not in DEVICES:
            raise ManifestError('Unregistered research entry or placement', path=base + '/device',
                                context={'allowed': list(DEVICES)})
        if workload is not None and task['device'] not in (*workload.devices, 'auto'):
            raise ManifestError('Placement unavailable for installed workload', path=base + '/device',
                                context={'allowed': list(workload.devices) + ['auto']})
        if task['entry'] in CPU_ENTRIES and task['device'] not in {'cpu', 'auto'}:
            raise ManifestError('Registered historical/account research and scans are CPU-only',
                                path=base + '/device', context={'allowed': ['cpu', 'auto']})
        if task['device'] == 'colab' and budget <= 0:
            raise ManifestError('Colab requires a positive CU budget', path='/budget_cu')
        at(base + '/memory_budget_mb', positive, task['memory_budget_mb'], 'host memory budget', True)
        if task['gpu_memory_limit_mb'] is not None:
            at(base + '/gpu_memory_limit_mb', positive, task['gpu_memory_limit_mb'], 'GPU memory budget', True)
        at(base + '/timeout_seconds', positive, task['timeout_seconds'], 'task timeout')
        params = task['parameters']
        if not isinstance(params, dict):
            raise ManifestError('Unregistered research parameters', path=base + '/parameters', code='INVALID_TYPE')
        allowed_parameters = workload.parameters if workload is not None else PARAMETERS[task['entry']]
        extra = set(params) - allowed_parameters
        if extra:
            raise ManifestError('Unregistered research parameters',
                                path=base + '/parameters/' + pointer(sorted(extra)[0]), code='UNKNOWN_PARAMETER',
                                context={'unexpected': sorted(extra), 'allowed': sorted(allowed_parameters)})
        if workload is not None:
            at(base + '/parameters', workload.validate_parameters, dict(workload.defaults) | params)
        else:
            at(base + '/parameters', validate_common_parameters, task['entry'], params)
        if task['entry'] == 'factor_research' and params.get('stage', 'factors') not in FACTOR_STAGES:
            raise ManifestError('Unregistered factor research stage', path=base + '/parameters/stage',
                                context={'allowed': list(FACTOR_STAGES)})
        if task['entry'] == 'alpha_discovery' and params.get('stage') not in ALPHA_STAGES:
            raise ManifestError('Unregistered Alpha discovery stage', path=base + '/parameters/stage',
                                context={'allowed': list(ALPHA_STAGES)})
        if task['entry'] == 'alpha_discovery':
            source_path = base + '/parameters/source_names'
            if params['stage'] == 'freeze' and 'source_names' not in params:
                raise ManifestError('Alpha freeze requires source_names', path=source_path, code='MISSING_PARAMETER')
            if 'source_names' in params:
                names = params['source_names']
                if (not isinstance(names, list) or not names
                        or any(not isinstance(name, str) for name in names)
                        or len(set(names)) != len(names)):
                    raise ManifestError('source_names must be a nonempty unique list of source paths', path=source_path)
                from importlib.resources import files
                for source_index, name in enumerate(names):
                    item_path = source_path + '/' + str(source_index)
                    source = at(item_path, relative_path, name)
                    if source.parts[0] != 'factorlab' or source.suffix != '.py':
                        raise ManifestError('Source paths must identify factorlab Python sources', path=item_path)
                    if not files('factorlab').joinpath(*source.parts[1:]).is_file():
                        raise ManifestError('Declared package source does not exist', path=item_path)
        if task['entry'] in {'strategy_replay', 'tier2_mc'}:
            from factorlab.experiments.research_contracts import validate_strategy_parameters
            at(base + '/parameters', validate_strategy_parameters, task['entry'], params)
        if task['entry'] in {'stationary_bootstrap', 'overfitting'}:
            from factorlab.experiments.research_contracts import validate_statistical_parameters
            at(base + '/parameters', validate_statistical_parameters, task['entry'], params)
        if task['entry'] == 'permutation_replay' and 'null_variants' in params:
            variants = params['null_variants']
            if (not isinstance(variants, list) or not variants
                    or any(not isinstance(v, str) or not v for v in variants)
                    or len(set(variants)) != len(variants) or set(variants) - set(PERMUTATION_VARIANTS)):
                raise ManifestError('null_variants must be a nonempty unique list of registered hypotheses', path=base + '/parameters/null_variants', context={'allowed': list(PERMUTATION_VARIANTS)})
        if task['entry'] == 'v179_v182_ridge':
            from factorlab.experiments.ridge_workloads import validate_ridge_parameters
            at(base + '/parameters', validate_ridge_parameters, params)
        if task['entry'] == 'model_benchmark':
            from factorlab.experiments.model_benchmark_workloads import validate_parameters
            at(base + '/parameters', validate_parameters, params)
        if task['entry'] == 'benchmark':
            if params.get('benchmark') not in BENCHMARKS:
                raise ManifestError('Unregistered benchmark configuration', path=base + '/parameters/benchmark', context={'allowed': list(BENCHMARKS)})
            for key in ('first_seed_only', 'statistics'):
                if key in params and type(params[key]) is not bool:
                    raise ManifestError(key + ' must be boolean', path=base + '/parameters/' + pointer(key))
        if task['entry'] == 'multi_mechanism' and params.get('stage') not in MULTI_STAGES:
            raise ManifestError('Unregistered multi_mechanism stage; use registered MC entries for accelerator risk', path=base + '/parameters/stage', context={'allowed': list(MULTI_STAGES)})
        if task['entry'] == 'multi_mechanism' and 'output_level' in params and params['stage'] != 'cross_sectional_replay':
            raise ManifestError('output_level is supported only for cross-sectional shared-account replay', path=base + '/parameters/output_level')
        if task['entry'] == 'multi_mechanism' and 'workers' in params:
            if params['stage'] != 'cross_sectional_replay' or params['workers'] > 16:
                raise ManifestError('Bounded workers are only supported for cross-sectional replay (1-16)', path=base + '/parameters/workers')
        inputs = task['inputs']
        if not isinstance(inputs, dict):
            raise ManifestError('Inputs must be a named mapping', path=base + '/inputs', code='INVALID_TYPE')
        if task['entry'] == 'strategy_package_replay':
            contract = input_contract(task['entry'], params)
            required_cash = {'definition', 'bars', 'calendar', 'securities', 'fees', 'actions'}
            receipt_inputs = {name for name in inputs if re.fullmatch('prediction_receipt_[a-zA-Z0-9_]+', name)}
            optional_cash = {'reference_observations', 'benchmark', 'prediction_definition',
                             'historical_provenance'} | receipt_inputs
            if set(inputs) != {'definition', 'events'}:
                missing_cash = sorted(required_cash - set(inputs))
                unexpected_cash = sorted(set(inputs) - required_cash - optional_cash)
                if missing_cash or unexpected_cash:
                    field = (missing_cash or unexpected_cash)[0]
                    raise ManifestError('Package research requires explicit market tables or USD-M events and named reference artifacts',
                                        path=base + '/inputs/' + pointer(field), code='INPUT_BINDING',
                                        context=dict(missing=missing_cash, unexpected=unexpected_cash, contract=contract))
                if receipt_inputs and 'prediction_definition' not in inputs:
                    raise ManifestError('Prediction receipts require a pinned admission definition',
                                        path=base + '/inputs/prediction_definition', code='INPUT_BINDING',
                                        context=dict(missing=['prediction_definition'], unexpected=[], contract=contract))
        else:
            if workload is not None:
                contract = workload.input_contract(dict(workload.defaults) | params)
            elif task['entry'] == 'v179_v182_ridge':
                from factorlab.experiments.ridge_workloads import RIDGE_INPUTS
                contract = dict(required=sorted(RIDGE_INPUTS), allowed=sorted(RIDGE_INPUTS))
            else:
                contract = input_contract(task['entry'], params)
            missing = set(contract['required']) - inputs.keys()
            unexpected = [key for key in inputs if contract['allowed'] is not None
                          and key not in contract['allowed']
                          and not (isinstance(key, str) and contract.get('additional_pattern')
                                   and re.fullmatch(contract['additional_pattern'], key))]
            if missing or unexpected or len(inputs) < contract.get('minimum_count', 0):
                field = sorted(missing or unexpected)[0] if missing or unexpected else ''
                raise ManifestError('Unexpected or missing registered input',
                                    path=base + '/inputs' + ('/' + pointer(field) if field else ''),
                                    code='INPUT_BINDING', context=dict(missing=sorted(missing),
                                    unexpected=sorted(unexpected), contract=contract))
        if task['entry'] == 'model_lifecycle' and params.get('stage') not in ('train', 'infer', 'fuse'):
            raise ManifestError('Model lifecycle requires train/infer/fuse and explicit model inputs',
                                path=base + '/parameters/stage')
        for key, value in inputs.items():
            path = base + '/inputs/' + pointer(key)
            at(path, relative_path, value)
            if task['entry'] == 'v179_v182_ridge' and Path(value).suffix.lower() != '.parquet':
                raise ManifestError('Ridge requires original symbol parquet inputs', path=path)
            if root is not None:
                at(path, input_path, root, value)
        if workload is not None and root is not None:
            at(base + '/inputs', workload.validate_inputs,
               {name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'strategy_package_replay' and root is not None:
            from factorlab.experiments.strategy_package_workloads import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'model_benchmark' and root is not None:
            from factorlab.experiments.model_benchmark_workloads import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        if root is not None and task['entry'] == 'model_lifecycle':
            from factorlab.experiments.model_lifecycle_tasks import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()}, params['stage'])
        if task['entry'] == 'cross_strategy' and root is not None:
            from factorlab.experiments.cross_strategy_workloads import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'credit_risk' and root is not None:
            from factorlab.experiments.credit_risk import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'financial_econometrics' and root is not None:
            from factorlab.experiments.financial_econometrics import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'market_economics' and root is not None:
            from factorlab.experiments.market_economics import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        if task['entry'] == 'model_drift' and root is not None:
            from factorlab.experiments.model_drift_workloads import validate_inputs
            at(base + '/inputs', validate_inputs, {name: input_path(root, value) for name, value in inputs.items()})
        outputs = task['outputs']
        if not isinstance(outputs, list) or not outputs or len(set(outputs)) != len(outputs):
            raise ManifestError('Unique declared outputs are required', path=base + '/outputs')
        if task['entry'] in {'cross_strategy', 'model_drift', 'market_economics', 'financial_econometrics', 'credit_risk', 'strategy_package_replay'} and not {'definition.json', 'study.json'} <= set(outputs):
            raise ManifestError('Research outputs must declare definition.json and study.json', path=base + '/outputs', context={'required': ['definition.json', 'study.json']})
        if task['entry'] == 'model_benchmark':
            from factorlab.experiments.model_benchmark_workloads import output_files
            if not output_files(params) <= set(outputs):
                raise ManifestError('Model benchmark outputs must declare summary, predictions and checkpoint files', path=base + '/outputs', context={'required': sorted(output_files(params))})
        for output_index, value in enumerate(outputs):
            at(base + '/outputs/' + str(output_index), relative_path, value)
    return manifest


def load_manifest(path):
    path = Path(path).resolve()
    return validate_manifest(json.loads(path.read_text(encoding='utf-8')), path.parent)
