"""Normalize registered workload dimensions before resource admission."""
from importlib.resources import files
import json

from factorlab.experiments.research_tasks import input_path


def benchmark_config(name):
    return json.loads(files('factorlab').joinpath('resources/' + name + '.json').read_text(encoding='utf-8'))


def benchmark_memory(cell, workers=1, device='cpu', *, free_gpu_bytes=None, gpu_limit_mb=None):
    """Shared per-cell admission for sequential benchmark seed waves."""
    mib = 1024**2
    assets, steps = cell['assets'], cell['n_steps']
    per_path = 8 * ((8 * assets + 16) * steps + 128) + 4096
    if cell['model'] == 'gbm':
        persistent = 8 * (4 * assets + 2 * assets**2) + 6 * 512 + 65536
    else:
        persistent = 8 * (2 * assets + 4096 * assets + 4077 + 4096 + 4096 + 1) + 7 * 512 + 65536
    batch = min(cell['batch_size'] or 4096, cell['n_paths'])
    host_batch = batch
    if device == 'gpu':
        pool = min(cell['gpu_memory_limit_mb'], gpu_limit_mb or cell['gpu_memory_limit_mb']) * mib
        host_batch = min(batch, (pool - persistent) // per_path)
        if free_gpu_bytes is not None:
            pool = min(pool, int(free_gpu_bytes * .8))
        batch = min(batch, (pool - persistent) // per_path)
        if batch < 1:
            raise RuntimeError('GPU budget cannot fit one benchmark path')
    working = host_batch * (per_path if device == 'cpu' else 32) + persistent
    return dict(estimated_in_memory_bytes=workers*(working + cell['n_paths']*128 + 256*mib),
        estimated_disk_working_bytes=workers*(working + 256*mib),
        disk_bytes_per_job=cell['n_paths']*40,
        estimated_gpu_bytes=256*mib + persistent + batch*per_path,
        batch_size=batch, persistent_bytes=persistent)


def execution_defaults(entry):
    """Return registered defaults shared by discovery, admission and execution."""
    return ({'framework': 'fl', 'model': 'factor_score', 'seed': 1729}
            if entry == 'model_benchmark' else
            {'paths': 100000, 'steps': 252, 'assets': 1, 'batch_size': 1024, 'seed': 1729}
            if entry in {'gbm', 'bootstrap'} else
            {'paths': 100000, 'batch_size': 4096, 'seed': 1729}
            if entry == 'static_grid' else
            {'batch_size': 256} if entry == 'grid_scan' else
            {'stage': 'factors'} if entry == 'factor_research' else
            {'output_level': 'full'} if entry == 'strategy_replay' else
            {'paths': 256, 'steps': 252, 'seed': 1729, 'workers': 1,
             'model': 'sync_mbb', 'block_size': 20, 'output_level': 'summary'}
            if entry == 'tier2_mc' else
            {'paths': 100000, 'steps': 252, 'batch_size': 1024, 'seed': 1729,
             'mean_block_length': 20.0, 'output_level': 'summary'}
            if entry == 'stationary_bootstrap' else
            {'partitions': 8, 'batch_size': 128, 'benchmark_sharpe': 0.0,
             'confidence': .95, 'output_level': 'summary'}
            if entry == 'overfitting' else
            {'paths': 100, 'seed': 1729, 'workers': 1, 'output_level': 'summary'}
            if entry == 'permutation_replay' else {})


def execution_parameters(task):
    """Apply the same registered defaults at admission and execution."""
    from factorlab.experiments.workload_registry import installed_workloads
    workload = installed_workloads().get(task['entry'])
    defaults = workload.defaults if workload is not None else execution_defaults(task['entry'])
    return dict(defaults) | task['parameters']


def admission_task(task, input_root):
    params = execution_parameters(task)
    from factorlab.experiments.workload_registry import installed_workloads
    workload = installed_workloads().get(task['entry'])
    if workload is not None:
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        return dict(task, parameters=workload.admit(params, inputs))
    if task['entry'] == 'strategy_package_replay':
        from factorlab.experiments.strategy_package_workloads import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'credit_risk':
        from factorlab.experiments.credit_risk import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'fixed_income':
        from factorlab.experiments.fixed_income import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'financial_econometrics':
        from factorlab.experiments.financial_econometrics import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'market_economics':
        from factorlab.experiments.market_economics import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'model_drift':
        from factorlab.experiments.model_drift_workloads import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'cross_strategy':
        from factorlab.experiments.cross_strategy_workloads import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'model_benchmark':
        from factorlab.experiments.model_benchmark_workloads import admission_bytes
        estimated = admission_bytes({name: input_path(input_root, value)
                                     for name, value in task['inputs'].items()})
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] in {'factor_research', 'alpha_discovery', 'strategy_replay', 'tier2_mc', 'v179_v182_ridge',
                         'stationary_bootstrap', 'overfitting', 'permutation_replay', 'regime_optimization',
                         'parameter_robustness', 'strategy_stress', 'model_lifecycle'}:
        from zipfile import ZipFile
        total = 0
        for value in task['inputs'].values():
            path = input_path(input_root, value)
            if path.suffix == '.parquet':
                from pyarrow.parquet import ParquetFile
                metadata = ParquetFile(path).metadata
                total += metadata.num_rows * max(8, metadata.num_columns) * 8
            elif path.suffix == '.npz':
                with ZipFile(path) as archive:
                    total += sum(row.file_size for row in archive.infolist())
            else:
                total += path.stat().st_size
        if task['entry'] == 'regime_optimization':
            from factorlab.experiments.regime_workloads import study_inputs
            study_inputs({name: input_path(input_root, value)
                          for name, value in task['inputs'].items()})
        if task['entry'] == 'model_lifecycle':
            from factorlab.experiments.model_lifecycle_tasks import validate_inputs
            validate_inputs({name: input_path(input_root, value)
                             for name, value in task['inputs'].items()}, params['stage'])
        study = None
        if task['entry'] == 'parameter_robustness':
            from factorlab.experiments.robustness_workloads import validate_inputs
            validate_inputs({name: input_path(input_root, value)
                             for name, value in task['inputs'].items()})
        elif task['entry'] == 'strategy_stress':
            from factorlab.experiments.stress_workloads import validate_inputs
            _, study = validate_inputs({name: input_path(input_root, value)
                                        for name, value in task['inputs'].items()})
            if study.memory_mb > task['memory_budget_mb']:
                raise ValueError('Stress study memory exceeds task memory budget')
        workers = study.workers if study is not None else params.get('workers', 1)
        # Retain panel, transformed scores/labels and bounded per-worker state.
        workspace = total * (16 if task['entry'] in {'factor_research', 'alpha_discovery'} else 8)
        if task['entry'] == 'tier2_mc':
            workspace += workers * (params['steps'] + 252) * 8 * 128 * 32
        elif task['entry'] == 'stationary_bootstrap':
            import numpy as np
            with ZipFile(input_path(input_root, task['inputs']['data'])) as archive:
                with archive.open('returns.npy') as stream:
                    version = np.lib.format.read_magic(stream)
                    if version != (1, 0):
                        raise ValueError('Historical returns must use NPY v1 arrays')
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                    if len(shape) != 2 or dtype.hasobject:
                        raise ValueError('Historical returns must be a numeric matrix')
            batch = min(params['paths'], params['batch_size'])
            workspace += batch * (8 * ((8 * shape[1] + 16) * params['steps'] + 128) + 4096)
            workspace += params['paths'] * 8 * 8
        elif task['entry'] == 'overfitting':
            workspace += total * params['batch_size'] * 4
        elif task['entry'] == 'permutation_replay':
            workspace *= workers + 1
            workspace += params['paths'] * 65536
        elif task['entry'] == 'strategy_stress':
            spec = json.loads(input_path(input_root, task['inputs']['definition']).read_text(encoding='utf-8'))
            runs = len(spec['strategies']) * len(study.scenarios) * len(study.path_ids)
            # The runner retains daily accounts for paired inference after each replay.
            workspace *= workers + runs
        estimated = workspace + (workers + 1) * 256 * 1024**2
        if study is not None:
            estimated = max(estimated, study.memory_mb * 1024**2)
        normalized = dict(params, estimated_host_bytes=estimated)
    elif task['entry'] == 'multi_mechanism':
        definition = json.loads(input_path(input_root, task['inputs']['definition']).read_text(encoding='utf-8'))
        panel = definition.get('original', definition)
        normalized = dict(params, history_rows=panel['data_shape']['rows'],
                          assets=panel['data_shape']['assets'])
    elif task['entry'] == 'grid_scan':
        from factorlab.experiments.grid_batch import scan_inputs
        _, configs, prices = scan_inputs(input_path(input_root, task['inputs']['definition']),
                                        input_path(input_root, task['inputs']['data']))
        normalized = dict(params)
        normalized.update(paths=len(prices), steps=prices.shape[1] - 1,
                          assets=1, configurations=len(configs))
    elif task['entry'] == 'static_grid':
        definition = json.loads(input_path(input_root, task['inputs']['definition']).read_text(encoding='utf-8'))
        normalized = dict(params)
        normalized.update(steps=definition['experiment']['steps'], assets=1)
    elif task['entry'] == 'benchmark':
        config = benchmark_config(params['benchmark'])
        normalized = dict(cells=config['cells'], statistics=params.get('statistics', True),
            requested_workers=params.get('workers', 1),
            workers=min(params.get('workers', 1),
                1 if params.get('first_seed_only', False) else len(config['seeds'])))
    else:
        normalized = dict(params)
        if task['entry'] == 'bootstrap':
            normalized['history_rows'] = 4096
            if 'returns' in task['inputs']:
                from zipfile import ZipFile
                import numpy as np
                with ZipFile(input_path(input_root, task['inputs']['returns'])) as archive:
                    with archive.open('returns.npy') as stream:
                        version = np.lib.format.read_magic(stream)
                        if version != (1, 0):
                            raise ValueError('Historical returns must use NPY v1 arrays')
                        shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                        if len(shape) != 2 or shape[1] != normalized['assets'] or dtype.hasobject:
                            raise ValueError('Historical return dimensions/type differ from the task')
                        normalized['history_rows'] = shape[0]
    return dict(task, parameters=normalized)
