"""Lightweight constraints shared by registered validation and discovery."""
import math

SUMMARY_BYTES = 262144

COMPARISON_CAPABILITIES = {
    'gbm': 'UNSUPPORTED',
    'bootstrap': 'UNSUPPORTED',
    'static_grid': 'UNSUPPORTED',
    'grid_scan': 'UNSUPPORTED',
    'benchmark': 'UNSUPPORTED',
    'multi_mechanism': 'UNSUPPORTED',
    'factor_research': 'UNSUPPORTED',
    'alpha_discovery': 'UNSUPPORTED',
    'strategy_replay': 'UNSUPPORTED',
    'tier2_mc': 'UNSUPPORTED',
    'v179_v182_ridge': 'UNSUPPORTED',
    'stationary_bootstrap': 'UNSUPPORTED',
    'overfitting': 'UNSUPPORTED',
    'permutation_replay': 'UNSUPPORTED',
    'regime_optimization': 'UNSUPPORTED',
    'parameter_robustness': 'UNSUPPORTED',
    'strategy_stress': 'UNSUPPORTED',
    'model_benchmark': 'UNSUPPORTED',
    'model_lifecycle': 'UNSUPPORTED',
    'cross_strategy': 'COMPLETED_METHODS_WITH_SAMPLE_AND_EVALUATION_IDENTITY',
    'model_drift': 'UNSUPPORTED',
    'market_economics': 'UNSUPPORTED',
    'financial_econometrics': 'UNSUPPORTED',
    'credit_risk': 'COMPLETED_PD_TEMPORAL_HOLDOUT_ONLY',
    'fixed_income': 'UNSUPPORTED',
    'strategy_package_replay': 'UNSUPPORTED',
}


def comparison_capability(entry):
    if not isinstance(entry, str):
        raise ValueError('Unregistered research entry')
    if entry in COMPARISON_CAPABILITIES:
        return COMPARISON_CAPABILITIES[entry]
    from factorlab.experiments.workload_registry import installed_workloads
    workload = installed_workloads().get(entry)
    if workload is None:
        raise ValueError('Unregistered research entry')
    return workload.comparison_capability


def positive(value, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(name + ' must be positive and finite')
    if integer and type(value) is not int:
        raise ValueError(name + ' must be an integer')


INPUT_FORMATS = ('.json', '.csv', '.npy', '.npz', '.parquet')
POSITIVE_INTEGERS = ('paths', 'steps', 'assets', 'batch_size', 'workers', 'block_size')
FACTOR_STAGES = ('qualify', 'universe', 'freeze', 'factors')
ALPHA_STAGES = ('freeze', 'screen', 'test', 'account', 'export')
MULTI_STAGES = ('history', 'overlay_ablation', 'bh_lifecycle', 'cross_sectional_replay')
LIFECYCLE_STAGES = ('train', 'infer', 'fuse')
PERMUTATION_VARIANTS = ('joint_bar', 'independent_template')
MODEL_FRAMEWORKS = ('fl', 'qlib', 'standard')
MODEL_CHECKPOINTS = {'factor_score': 'factor_score.json', 'ridge': 'coefficients.npz',
                     'lightgbm': 'model.txt'}
STANDARD_MODELS = ('factor_score', 'ridge', 'lightgbm', 'xgboost', 'mlp', 'gru')
TIER2_MODELS = ('corr_gbm', 'sync_mbb', 'regime_cond_bootstrap', 'down_jump_stress',
                'corr_shock_stress', 'student_t_garch')


class ManifestError(ValueError):
    """Invalid declared research input with an RFC 6901 field location."""

    def __init__(self, message, *, path='', code='INVALID_VALUE', context=None):
        super().__init__(message)
        self.path = path
        self.code = code
        self.context = context or {}

    def to_dict(self):
        return dict(code=self.code, path=self.path, message=str(self), context=self.context)


def pointer(value):
    return str(value).replace('~', '~0').replace('/', '~1')


def at(path, function, *args, **kwargs):
    """Attach the known contract boundary to an existing adapter's ValueError."""
    try:
        return function(*args, **kwargs)
    except ManifestError as error:
        raise ManifestError(str(error), path=path + error.path, code=error.code,
                            context=error.context) from error
    except ValueError as error:
        raise ManifestError(str(error), path=path) from error


def output_levels(entry):
    if entry == 'regime_optimization':
        return ('summary', 'audit')
    if entry in {'grid_scan', 'factor_research', 'alpha_discovery', 'tier2_mc',
                 'stationary_bootstrap', 'overfitting'}:
        return ('summary',)
    return ('summary', 'standard', 'full')


def parameter_contract(entry, name):
    """Describe only restrictions enforced by the manifest or workload validator."""
    if name in POSITIVE_INTEGERS:
        contract = dict(type='integer', exclusive_minimum=0)
        if name == 'workers' and entry == 'regime_optimization':
            contract['maximum'] = 2
        elif name == 'workers' and entry not in {'benchmark', 'multi_mechanism'}:
            contract['maximum'] = 16
        elif name == 'workers' and entry == 'multi_mechanism':
            contract.update(maximum=16, condition={'stage': 'cross_sectional_replay'})
        return contract
    if name == 'seed':
        return dict(type='integer', minimum=0, maximum=2**32 - 1)
    if name == 'output_level':
        contract = dict(type='string', enum=list(output_levels(entry)))
        if entry == 'multi_mechanism':
            contract['condition'] = {'stage': 'cross_sectional_replay'}
        return contract
    if name == 'stage':
        values = {'factor_research': FACTOR_STAGES, 'alpha_discovery': ALPHA_STAGES,
                  'multi_mechanism': MULTI_STAGES, 'model_lifecycle': LIFECYCLE_STAGES}
        return dict(type='string', enum=list(values[entry]), required=entry != 'factor_research')
    if name in ('first_seed_only', 'statistics', 'omit_sndk', 'build_packages'):
        return dict(type='boolean')
    if name == 'mean_block_length':
        return dict(type='number', minimum=1, finite=True)
    if name == 'partitions':
        return dict(type='integer', minimum=2, multiple_of=2)
    if name == 'confidence':
        return dict(type='number', exclusive_minimum=0, exclusive_maximum=1, finite=True)
    if name == 'benchmark_sharpe':
        return dict(type='number', finite=True)
    if name == 'model' and entry == 'tier2_mc':
        return dict(type='string', enum=list(TIER2_MODELS))
    if name == 'source_names' and entry == 'alpha_discovery':
        return dict(type='array', minimum_items=1, unique_items=True,
                    required_when={'stage': 'freeze'},
                    items=dict(type='string', format='existing-factorlab-python-source',
                               portable_relative_path=True, prefix='factorlab/', suffix='.py'))
    if name == 'null_variants':
        return dict(type='array', minimum_items=1, unique_items=True,
                    items={'type': 'string', 'enum': list(PERMUTATION_VARIANTS)})
    if name == 'framework' and entry == 'model_benchmark':
        return dict(type='string', enum=list(MODEL_FRAMEWORKS))
    if name == 'model' and entry == 'model_benchmark':
        return dict(type='string', enum=list(STANDARD_MODELS),
                    conditional_values=[dict(when={'framework': ['fl', 'qlib']},
                                             enum=list(MODEL_CHECKPOINTS))])
    if name == 'target_month':
        return dict(type='string', pattern=r'\d{4}-(0[1-9]|1[0-2])', required=True)
    if name == 'generated_at':
        return dict(type='string', format='date-time', timezone='UTC', required=True)
    if name == 'end':
        return dict(type=['string', 'null'], format='date')
    if name == 'migration':
        return dict(type='string', enum=['artifact_refresh', 'wait_flat'])
    return dict(type=None, constraints_status='ADAPTER_DEFINED')


def validate_common_parameters(entry, params):
    """Validate restrictions already applied at the formal manifest boundary."""
    for name, value in params.items():
        if name not in (*POSITIVE_INTEGERS, 'seed', 'output_level'):
            continue
        contract = parameter_contract(entry, name)
        path = '/' + pointer(name)
        if name == 'output_level':
            valid = isinstance(value, str) and value in contract['enum']
        else:
            valid = type(value) is int and value >= contract.get('minimum', 1)
            if 'maximum' in contract:
                valid = valid and value <= contract['maximum']
        if not valid:
            raise ManifestError('Invalid registered parameter ' + name, path=path,
                                context={'allowed': contract})


def input_contract(entry, params):
    """Named-input rules used by both the manifest validator and discovery."""
    if entry == 'model_benchmark':
        return dict(required=['definition', 'data'], allowed=['definition', 'data'],
                    additional_pattern=r'data_[a-zA-Z0-9_]+')
    if entry == 'model_lifecycle':
        if params.get('stage') == 'fuse':
            return dict(required=['definition'], allowed=None, minimum_count=2)
        names = ['definition', 'data'] + (['checkpoint'] if params.get('stage') == 'infer' else [])
        return dict(required=names, allowed=names)
    if entry == 'strategy_package_replay':
        return dict(required=['definition'],
                    allowed=['definition', 'bars', 'calendar', 'securities', 'fees', 'actions',
                             'benchmark', 'reference_observations', 'prediction_definition', 'events',
                             'historical_provenance'],
                    additional_pattern=r'prediction_receipt_[a-zA-Z0-9_]+',
                    minimum_count=2)
    if entry == 'credit_risk':
        return dict(required=['definition', 'data'],
                    allowed=['definition', 'data', 'events', 'financials'])
    if entry == 'fixed_income':
        return dict(required=['definition', 'data'], allowed=['definition', 'data'])
    if entry == 'financial_econometrics':
        return dict(required=['definition', 'data'], allowed=[], additional_pattern=r'[a-z][a-z0-9_]*')
    if entry == 'market_economics':
        return dict(required=['definition'], allowed=[], additional_pattern=r'[a-z][a-z0-9_]*')
    if entry == 'strategy_stress':
        return dict(required=['definition'], allowed=[], additional_pattern=r'[a-zA-Z][a-zA-Z0-9_]*')
    if entry == 'regime_optimization':
        return dict(required=['definition', 'data'], allowed=['definition', 'data'],
                    additional_pattern=r'data_.*')
    if entry in {'factor_research', 'alpha_discovery'}:
        trees = ['data'] if entry == 'factor_research' else ['data', 'terminal_funding', 'study']
        required = (['data'] if params.get('stage') == 'qualify' else ['definition', 'data']) if entry == 'factor_research' else (['config', 'data'] if params.get('stage') == 'freeze' else ['study', 'data'])
        return dict(required=required, allowed=['definition', 'config', *trees],
                    additional_pattern='(?:' + '|'.join(trees) + ')_.*')
    names = (['definition', 'data'] if entry in {
        'cross_strategy', 'model_drift', 'parameter_robustness', 'multi_mechanism',
        'grid_scan', 'strategy_replay', 'tier2_mc', 'stationary_bootstrap', 'overfitting',
        'permutation_replay'} else ['definition'] if entry == 'static_grid'
        else ['returns'] if entry == 'bootstrap' else [])
    return dict(required=[] if entry == 'bootstrap' else names, allowed=names)


def validate_strategy_parameters(entry, parameters):
    """Validate the registered adapter controls before loading history or fitting."""
    allowed = ({'output_level'} if entry == 'strategy_replay' else
               {'paths', 'steps', 'seed', 'workers', 'model', 'block_size', 'output_level'})
    if entry not in {'strategy_replay', 'tier2_mc'} or set(parameters) - allowed:
        raise ValueError('Unregistered strategy workload parameters')
    level = parameters.get('output_level', 'full' if entry == 'strategy_replay' else 'summary')
    if level not in ('summary', 'standard', 'full') or (entry == 'tier2_mc' and level != 'summary'):
        raise ValueError('Tier-2 supports compact summary only; replay supports summary, standard, full')
    for key in ('paths', 'steps', 'workers', 'block_size'):
        if key in parameters and (type(parameters[key]) is not int or parameters[key] < 1):
            raise ValueError(key + ' must be a positive integer')
    if 'seed' in parameters and (type(parameters['seed']) is not int or not 0 <= parameters['seed'] < 2**32):
        raise ValueError('seed must be uint32')
    if parameters.get('model', 'sync_mbb') not in TIER2_MODELS:
        raise ValueError('Unregistered Tier-2 model')




def validate_statistical_parameters(entry, params):
    if params.get('output_level', 'summary') != 'summary':
        raise ValueError('Statistical workloads retain summary and exact diagnostic evidence only')
    if entry == 'stationary_bootstrap':
        length = params.get('mean_block_length', 20.0)
        positive(length, 'mean_block_length')
        if length < 1:
            raise ValueError('mean_block_length must be at least one')
    else:
        partitions = params.get('partitions', 8)
        positive(partitions, 'partitions', True)
        if partitions < 2 or partitions % 2:
            raise ValueError('partitions must be even and at least two')
        confidence = params.get('confidence', .95)
        positive(confidence, 'confidence')
        if confidence >= 1:
            raise ValueError('confidence must be below one')
        benchmark = params.get('benchmark_sharpe', 0.0)
        if isinstance(benchmark, bool) or not isinstance(benchmark, (int, float)) or not math.isfinite(benchmark):
            raise ValueError('benchmark_sharpe must be finite')


