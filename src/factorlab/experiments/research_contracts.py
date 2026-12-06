"""Lightweight constraints shared by registered validation and discovery."""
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
