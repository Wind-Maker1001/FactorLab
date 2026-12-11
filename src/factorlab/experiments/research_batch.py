"""Sequential, isolated registered research tasks, locally or in one Colab runtime."""
import argparse
import importlib.metadata as metadata
from importlib.resources import files
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, time

from factorlab._filesystem import save
from factorlab.experiments.research_tasks import load_manifest, relative_path, input_path
from factorlab.experiments.research_process import run_process

BUNDLE_RESERVE_SECONDS = 30


def installed_commit(commit):
    provenance = json.loads(files('factorlab').joinpath('resources/research-build.json').read_text(encoding='utf-8'))
    if provenance['commit'] != commit:
        raise ValueError('Installed wheel commit differs from submitted research commit')
    return provenance


def environment(device, *, extras=None):
    import numpy as np
    import scipy
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    import platform
    loaded = {'numpy': np.__version__, 'scipy': scipy.__version__}
    if device == 'gpu':
        import cupy as cp
        loaded['cupy-cuda13x'] = cp.__version__
    if platform.python_version() not in SpecifierSet(metadata.metadata('factorlab')['Requires-Python']):
        raise RuntimeError('Interpreter violates installed package requirements')
    if extras is None:
        extras = ('monte-carlo-benchmark', 'monte-carlo-native') + (('monte-carlo-cuda',) if device == 'gpu' else ())
    for text in metadata.requires('factorlab'):
        requirement = Requirement(text)
        if requirement.marker is None or any(requirement.marker.evaluate({'extra': extra}) for extra in extras):
            actual = loaded.get(requirement.name, metadata.version(requirement.name))
            if actual not in requirement.specifier:
                raise RuntimeError('Unsatisfied installed requirement: ' + text)
    if 'research-skfolio' in extras:
        for text in metadata.requires('skfolio'):
            requirement = Requirement(text)
            if requirement.marker is None or requirement.marker.evaluate({'extra': ''}):
                if metadata.version(requirement.name) not in requirement.specifier:
                    raise RuntimeError('Unsatisfied installed skfolio requirement: ' + text)
    for name, actual in loaded.items():
        if metadata.version(name) != actual:
            raise RuntimeError('Loaded dependency differs from installed distribution: ' + name)
    import factorlab
    return dict(pid=os.getpid(), executable=sys.executable, python=sys.version,
                factorlab=str(files('factorlab')), loaded_versions=loaded,
                dependency_constraints_validated=True)


def execute_task(task, device, output, input_root, commit):
    import numpy as np
    from factorlab.compute import ComputeConfig
    from factorlab.experiments.monte_carlo_benchmark import make_inputs, point_statistics
    from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner
    from factorlab.experiments.research_workloads import execution_parameters
    params = execution_parameters(task)
    started = monotonic()
    from factorlab.experiments.workload_registry import installed_workloads
    workload = installed_workloads().get(task['entry'])
    if workload is not None:
        if device not in workload.devices:
            raise ValueError('Placement unavailable for installed workload')
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        report = workload.execute(params, inputs, output, commit)
    elif task['entry'] == 'strategy_package_replay':
        if device != 'cpu':
            raise ValueError('Trusted local package research is CPU-only')
        from factorlab.experiments.strategy_package_workloads import admission_bytes, run_strategy_package
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Strategy package study exceeds task memory budget')
        report = run_strategy_package(inputs, output)
    elif task['entry'] == 'credit_risk':
        if device != 'cpu':
            raise ValueError('Credit risk research is CPU-only')
        from factorlab.experiments.credit_risk import admission_bytes, run_credit_risk
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Credit risk study exceeds task memory budget')
        report = run_credit_risk(inputs, output)
    elif task['entry'] == 'fixed_income':
        if device != 'cpu':
            raise ValueError('Fixed-income research is CPU-only')
        from factorlab.experiments.fixed_income import admission_bytes, run_fixed_income
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Fixed-income study exceeds task memory budget')
        report = run_fixed_income(inputs, output)
    elif task['entry'] == 'financial_econometrics':
        if device != 'cpu':
            raise ValueError('Financial econometrics research is CPU-only')
        from factorlab.experiments.financial_econometrics import admission_bytes, run_financial_econometrics
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Econometric study exceeds task memory budget')
        report = run_financial_econometrics(inputs, output)
    elif task['entry'] == 'market_economics':
        if device != 'cpu':
            raise ValueError('Market economics research is CPU-only')
        from factorlab.experiments.market_economics import admission_bytes, run_market_economics
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Market economics study exceeds task memory budget')
        report = run_market_economics(inputs, output)
    elif task['entry'] == 'model_drift':
        if device != 'cpu':
            raise ValueError('Model drift research is CPU-only')
        from factorlab.experiments.model_drift_workloads import admission_bytes, run_model_drift
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Model drift study memory exceeds task memory budget')
        report = run_model_drift(inputs, output)
    elif task['entry'] == 'cross_strategy':
        if device != 'cpu':
            raise ValueError('Cross-strategy research is CPU-only')
        from factorlab.experiments.cross_strategy_workloads import admission_bytes, run_cross_strategy
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if admission_bytes(inputs) > task['memory_budget_mb'] * 1024**2:
            raise ValueError('Cross-strategy study memory exceeds task memory budget')
        report = run_cross_strategy(inputs, output)
    elif task['entry'] == 'model_benchmark':
        if device != 'cpu':
            raise ValueError('Model benchmark is CPU-only')
        from factorlab.experiments.model_benchmark_workloads import run_model_benchmark
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        report = run_model_benchmark(inputs, output, **params)
    elif task['entry'] == 'model_lifecycle':
        if device != 'cpu':
            raise ValueError('Model lifecycle runner placement is CPU-only')
        from factorlab.experiments.model_lifecycle_tasks import run_model_lifecycle
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        report = run_model_lifecycle(inputs, output, **params)
    elif task['entry'] == 'v179_v182_ridge':
        if device != 'cpu':
            raise ValueError('Ridge training is CPU-only')
        from factorlab.experiments.ridge_workloads import run_registered_ridge
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        report = run_registered_ridge(params, inputs, output, commit)
    elif task['entry'] == 'regime_optimization':
        if device != 'cpu':
            raise ValueError('Regime optimization is CPU-only')
        from factorlab.experiments.regime_workloads import run_regime_optimization
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        report = run_regime_optimization(inputs, output, **params)
    elif task['entry'] in {'parameter_robustness', 'strategy_stress'}:
        if device != 'cpu':
            raise ValueError('Robustness and stress research are CPU-only')
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if task['entry'] == 'parameter_robustness':
            from factorlab.experiments.robustness_workloads import run_parameter_robustness
            report = run_parameter_robustness(inputs, output)
        else:
            from factorlab.experiments.stress_workloads import run_strategy_stress, validate_inputs
            _, study = validate_inputs(inputs)
            if study.memory_mb > task['memory_budget_mb']:
                raise ValueError('Stress study memory exceeds task memory budget')
            report = run_strategy_stress(inputs, output)
    elif task['entry'] in {'stationary_bootstrap', 'overfitting', 'permutation_replay'}:
        if device != 'cpu':
            raise ValueError('Statistical research is CPU-only')
        definition_path = input_path(input_root, task['inputs']['definition'])
        data_path = input_path(input_root, task['inputs']['data'])
        if task['entry'] == 'permutation_replay':
            from factorlab.experiments.permutation_workloads import run_permutation_replay
            report = run_permutation_replay(definition_path, data_path, output, **params)
        else:
            from factorlab.experiments.statistical_workloads import run_stationary_bootstrap, run_overfitting
            run = run_stationary_bootstrap if task['entry'] == 'stationary_bootstrap' else run_overfitting
            report = run(definition_path, data_path, output, **params)
    elif task['entry'] in {'factor_research', 'alpha_discovery', 'strategy_replay', 'tier2_mc'}:
        if device != 'cpu':
            raise ValueError('This registered research engine is CPU-only')
        inputs = {name: input_path(input_root, value) for name, value in task['inputs'].items()}
        if task['entry'] == 'factor_research':
            from factorlab.experiments.factor_workloads import run_factor_research
            report = run_factor_research(params, inputs, output)
        elif task['entry'] == 'alpha_discovery':
            from factorlab.research.alpha_discovery import execute
            report = execute(params, inputs, output / 'study', commit=commit)
        elif task['entry'] == 'strategy_replay':
            from factorlab.experiments.strategy_workloads import run_strategy_replay
            report = run_strategy_replay(inputs['definition'], inputs['data'], output,
                                        output_level=params['output_level'])
        else:
            from factorlab.experiments.strategy_workloads import run_tier2_mc
            report = run_tier2_mc(inputs['definition'], inputs['data'], output, **params)
    elif task['entry'] == 'multi_mechanism':
        definition_path = input_path(input_root, task['inputs']['definition'])
        data_path = input_path(input_root, task['inputs']['data'])
        if params['stage'] == 'history':
            from factorlab.research.multi_mechanism import run_registered
            report = run_registered(definition_path, data_path, output,
                stage=params['stage'], device=device, commit=commit)
        elif params['stage'] == 'cross_sectional_replay':
            from factorlab.research.cross_sectional_registered import run_registered
            report = run_registered(definition_path, data_path, output,
                device=device, commit=commit, workers=params.get('workers', 1),
                output_level=params.get('output_level'))
        elif params['stage'] == 'overlay_ablation':
            if device != 'cpu':
                raise ValueError('Overlay Paper execution is CPU-only')
            definition = json.loads(definition_path.read_text(encoding='utf-8'))
            if definition['code_commit'] != commit:
                raise ValueError('Overlay freeze differs from installed source commit')
            from factorlab.research.multi_mechanism_overlay import run
            run(definition_path, data_path, output)
            report = json.loads((output/'report.json').read_text(encoding='utf-8'))
        else:
            if device != 'cpu':
                raise ValueError('BH lifecycle Paper execution is CPU-only')
            from factorlab.research.multi_mechanism_bh import run_study
            report = run_study(definition_path, data_path, output, commit)
    elif task['entry'] in ('gbm', 'bootstrap'):
        cell = dict(model='gbm' if task['entry'] == 'gbm' else 'moving_block_bootstrap',
                    assets=params['assets'])
        inputs = make_inputs(cell)
        if 'returns' in task['inputs']:
            with np.load(input_path(input_root, task['inputs']['returns']), allow_pickle=False) as data:
                history = data['returns']
                dates = data['timestamps']
                inputs = MonteCarloInput(weights=np.full(cell['assets'], 1/cell['assets']),
                    historical_returns=history, timestamps=dates, available_at=dates, as_of=str(dates[-1]))
        config = MonteCarloConfig(model=cell['model'], n_paths=params['paths'],
            n_steps=params['steps'], batch_size=params['batch_size'],
            seed=params['seed'], compute=ComputeConfig(device=device,
                gpu_memory_limit_mb=task['gpu_memory_limit_mb'] if device == 'gpu' else None))
        result = MonteCarloRunner(config).run(inputs)
        np.savez_compressed(output/'samples.npz', terminal_values=result.terminal_values,
                            maximum_drawdowns=result.maximum_drawdowns)
        report = dict(entry=task['entry'], metrics=point_statistics(result), engine=result.metadata)
    elif task['entry'] == 'grid_scan':
        if device != 'cpu':
            raise ValueError('Frozen-path parameter scans are CPU-only')
        from factorlab.experiments.grid_batch import run_scan
        report = run_scan(input_path(input_root, task['inputs']['definition']),
            input_path(input_root, task['inputs']['data']), output,
            batch_size=params['batch_size'], output_level=params.get('output_level'))
    elif task['entry'] == 'static_grid':
        from factorlab.experiments.grid_batch import batches, configuration
        from factorlab.research.grid_simulation import BatchGridResult, COLUMNS, simulate
        definition, config = configuration(input_path(input_root, task['inputs']['definition']))
        size, batch_size = params['paths'], params['batch_size']
        terminal = np.lib.format.open_memmap(output/'terminal.npy', mode='w+', dtype=np.float64,
                                             shape=(size, len(COLUMNS)))
        parts = []
        for begin, prices in batches(definition, size, batch_size, params['seed']):
            result = simulate(prices, config, backend='cuda' if device == 'gpu' else 'cpu', batch_size=batch_size)
            terminal[begin:begin+len(prices)] = result.terminal
            terminal.flush()
            parts.append(result.metadata)
        report = dict(entry='static_grid', paths=size, definition=definition,
                      risk=BatchGridResult(terminal, None, {}).risk(config.capital), batches=parts)
    else:
        from factorlab.experiments.monte_carlo_benchmark import run_study
        config = json.loads(files('factorlab').joinpath(
            'resources/' + params['benchmark'] + '.json').read_text(encoding='utf-8'))
        config['host_memory_budget_mb'] = task['memory_budget_mb']
        config['budget_seconds'] = task['timeout_seconds']
        if task['gpu_memory_limit_mb'] is not None:
            for cell in config['cells']:
                cell['gpu_memory_limit_mb'] = min(cell['gpu_memory_limit_mb'], task['gpu_memory_limit_mb'])
        report = run_study(config, output/'study', device=device,
            workers=params.get('workers', 1), statistics=params.get('statistics', True),
            first_seed_only=params.get('first_seed_only', False), source_commit=commit)
        if report['status'] != 'COMPLETED':
            save(output/'report.json', report)
            raise RuntimeError('Registered benchmark incomplete; retained study contains outcomes')
    report['elapsed_seconds'] = monotonic()-started
    save(output/'report.json', report)


def worker(spec_path):
    spec = json.loads(Path(spec_path).read_text(encoding='utf-8'))
    output = Path(spec['output'])
    installed_commit(spec['commit'])
    extras = (('maintenance-ridge',) if spec['task']['entry'] == 'v179_v182_ridge' else
              () if spec['task']['entry'] == 'model_benchmark' else None)
    if spec['task']['entry'] == 'strategy_package_replay':
        extras = ('research-portfolio', 'cross-market', 'strategy-numeric')
    if spec['task']['entry'] == 'credit_risk':
        extras = ('research', 'research-econometrics')
    if spec['task']['entry'] == 'fixed_income':
        extras = ('research-portfolio',)
    if spec['task']['entry'] == 'financial_econometrics':
        extras = ('research-econometrics',)
    if spec['task']['entry'] == 'market_economics':
        extras = ('research',)
    if spec['task']['entry'] == 'cross_strategy':
        from factorlab.experiments.cross_strategy_workloads import required_extras
        inputs = {name: input_path(Path(spec['input_root']), value)
                  for name, value in spec['task']['inputs'].items()}
        extras = required_extras(inputs)
    if spec['task']['entry'] == 'model_drift':
        extras = ('research-portfolio',)
    if spec['task']['entry'] == 'model_lifecycle':
        definition = json.loads(input_path(Path(spec['input_root']),
            spec['task']['inputs']['definition']).read_text(encoding='utf-8'))
        model_id = definition.get('model_spec', {}).get('model_id')
        extras = ('research',) + (('research-neural',) if model_id in ('mlp', 'gru') else ())
    from factorlab.experiments.workload_registry import installed_workloads
    workload = installed_workloads().get(spec['task']['entry'])
    if workload is not None:
        extras = workload.public_extras
        from importlib import metadata
        from packaging.requirements import Requirement
        for text in workload.requirements:
            requirement = Requirement(text)
            if metadata.version(requirement.name) not in requirement.specifier:
                raise ValueError('Unsatisfied workload worker requirement: ' + text)
    observed = (environment(spec['compute_device']) if extras is None else
                environment(spec['compute_device'], extras=extras))
    if workload is not None:
        observed['workload_requirements'] = {
            Requirement(text).name: metadata.version(Requirement(text).name)
            for text in workload.requirements}
    from factorlab.compute.parallel import apply_single_thread_blas_limits, inspect_threadpools
    observed['numerical_threads'] = apply_single_thread_blas_limits()
    save(output/'environment.json', observed)
    try:
        execute_task(spec['task'], spec['compute_device'], output, Path(spec['input_root']), spec['commit'])
    finally:
        observed['numerical_threads']['pools_after_execution'] = inspect_threadpools()
        save(output/'environment.json', observed)
    for declared in spec['task']['outputs']:
        if not (output / declared).is_file():
            raise RuntimeError('Declared output was not produced: ' + declared)


def bundle_results(output, report):
    import numpy as np
    from zipfile import ZipFile, ZIP_DEFLATED
    manifest = {}
    with ZipFile(output/'samples.npz', 'x', compression=ZIP_DEFLATED, allowZip64=True) as archive:
        for path in sorted(output.rglob('*')):
            if path.is_symlink():
                raise ValueError('Research artifacts cannot be symbolic links')
            if (not path.is_file() or path in (output/'report.json', output/'samples.npz')
                    or 'bundles' in path.relative_to(output).parts[:1]):
                continue
            key = 'artifact_' + str(len(manifest))
            manifest[key] = path.relative_to(output).as_posix()
            size = path.stat().st_size
            array = np.memmap(path, dtype=np.uint8, mode='r') if size else np.empty(0, dtype=np.uint8)
            with archive.open(key+'.npy', 'w', force_zip64=True) as stream:
                np.lib.format.write_array(stream, array, allow_pickle=False)
            del array
    save(output/'report.json', dict(report, artifact_manifest=manifest, artifact_encoding='uint8-npz-v1'))


def unpack_results(source, destination, *, max_bytes=8*1024**3, max_files=10000):
    import numpy as np
    source, destination = Path(source), Path(destination)
    report = json.loads((source/'report.json').read_text(encoding='utf-8'))
    names = list(report['artifact_manifest'].values())
    if len(names) != len(set(names)):
        raise ValueError('Duplicate artifact destinations')
    for name in names:
        relative_path(name)
    from zipfile import ZipFile
    import shutil
    if len(names) > max_files:
        raise ValueError('Artifact file-count limit exceeded')
    destination.mkdir(parents=True, exist_ok=False)
    with ZipFile(source/'samples.npz') as archive:
        entries = archive.infolist()
        if (len(entries) != len(names) or {e.filename for e in entries} !=
                {key+'.npy' for key in report['artifact_manifest']}):
            raise ValueError('Artifact index differs from bundle')
        if sum(e.file_size for e in entries) > max_bytes:
            raise ValueError('Artifact byte limit exceeded')
        for key, name in report['artifact_manifest'].items():
            with archive.open(key+'.npy') as data:
                if np.lib.format.read_magic(data) != (1, 0):
                    raise ValueError('Unsupported artifact array version')
                shape, fortran, dtype = np.lib.format.read_array_header_1_0(data)
                if dtype != np.uint8 or len(shape) != 1 or fortran:
                    raise ValueError('Artifact bytes must be a uint8 vector')
                if archive.getinfo(key+'.npy').file_size != data.tell()+shape[0]:
                    raise ValueError('Artifact length differs from array header')
                path = destination/name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as stream:
                    shutil.copyfileobj(data, stream, length=1024**2)
    return report


def run_batch(manifest_path, output, *, remote=False, timeout=None, cu_rate_per_hour=0., cu_balance=0.,
              resume=False, cancel=None, remote_device='gpu'):
    manifest_path = Path(manifest_path).resolve()
    manifest = load_manifest(manifest_path)
    from factorlab.experiments.research_recovery import batch_ownership
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=resume)
    with batch_ownership(output):
        return _run_batch(manifest_path, output, manifest=manifest, remote=remote, timeout=timeout,
                          cu_rate_per_hour=cu_rate_per_hour, cu_balance=cu_balance,
                          resume=resume, cancel=cancel, remote_device=remote_device)


def _run_batch(manifest_path, output, *, manifest, remote, timeout, cu_rate_per_hour, cu_balance,
               resume, cancel, remote_device):
    from factorlab.experiments.research_selection import probe_resources, select_task
    provenance = installed_commit(manifest['commit'])
    if remote and (cu_rate_per_hour < 0 or (cu_rate_per_hour == 0 and remote_device != 'cpu')
                   or (cu_rate_per_hour > 0 and cu_balance <= 0) or manifest['budget_cu'] <= 0):
        raise ValueError('Remote batches require observed rate, balance and approved budget')
    output = Path(output).resolve()
    if resume and json.loads((output/'manifest.json').read_text(encoding='utf-8')) != manifest:
        raise ValueError('Batch manifest changed; use a new output directory')
    if not resume:
        save(output/'manifest.json', manifest)
    previous = json.loads((output/'state.json').read_text(encoding='utf-8')) if resume else None
    consumed = previous.get('elapsed_seconds', 0.) if previous else 0.
    if previous and previous['state'] == 'RUNNING':
        consumed += time() - previous['attempt_started_at']
    started = monotonic()
    limit = min(manifest['timeout_seconds'] - consumed,
                timeout if timeout is not None else manifest['timeout_seconds'] - consumed)
    if remote and cu_rate_per_hour > 0:
        spent = max(previous.get('estimated_execution_cu', 0.) if previous else 0.,
                    consumed * cu_rate_per_hour / 3600)
        limit = min(limit, min(cu_balance, max(0., manifest['budget_cu'] - spent))*3600/cu_rate_per_hour)
    bundle_reserve = min(BUNDLE_RESERVE_SECONDS, limit/4)
    report = dict(schema_version=1, commit=manifest['commit'], provenance=provenance,
                  remote=remote, outcomes=[], state='RUNNING', attempt_started_at=time(),
                  elapsed_seconds=consumed)
    save(output/'state.json', report)
    from factorlab.experiments.research_records import start_task, finish_task
    from factorlab.experiments.research_recovery import installed_identity, task_identity, task_attempt
    installed_code = installed_identity(provenance)
    input_identities = {}
    try:
        for task in manifest['tasks']:
            identity = task_identity(task, manifest, manifest_path, installed_code, input_identities)
            attempt = task_attempt(output, task, identity, resume=resume)
            if attempt.reused:
                report['outcomes'].append(attempt.outcome)
                save(output/'state.json', report)
                continue
            directory = attempt.directory
            record = start_task(task, manifest, manifest_path, output, input_identities,
                                remote=remote, cu_rate_per_hour=cu_rate_per_hour, cu_balance=cu_balance,
                                attempt_id=attempt.attempt_id, directory=directory, recovery_identity=identity)
            elapsed = monotonic()-started
            remaining = limit-elapsed-bundle_reserve
            outcome = dict(id=task['id'], state='NOT_STARTED', attempt_id=attempt.attempt_id,
                           orphaned_attempts=list(attempt.orphaned_attempts))
            if remaining <= 0:
                outcome['reason'] = 'BATCH_TIME_OR_CU_BUDGET'
                finish_task(record, directory, outcome)
                outcome['tracker'] = dict(experiment_id=record.experiment_id, run_id=record.run_id, store='tracker')
                report['outcomes'].append(outcome)
                save(output/'state.json', report)
                continue
            directory.mkdir()
            work = directory/'work'
            work.mkdir()
            try:
                from factorlab.experiments.research_workloads import admission_task
                admitted = admission_task(task, manifest_path.parent)
                if remote:
                    if task['device'] not in ('colab', 'auto'):
                        raise ValueError('A remote batch cannot silently relocate an explicit local task')
                    resources = probe_resources(include_gpu=remote_device == 'gpu')
                    local_task = dict(admitted, device='local_gpu' if remote_device == 'gpu' else 'cpu')
                    selection = select_task(local_task, resources)
                    selection = dict(selection, device='colab')
                else:
                    resources = probe_resources(include_gpu=task['device'] != 'cpu')
                    selection = select_task(admitted, resources)
                    if selection['device'] == 'colab':
                        raise ValueError('Cloud placement requires colab_job submit --manifest')
                outcome['selection'] = selection
                remaining = limit-(monotonic()-started)-bundle_reserve
                if remaining <= 0:
                    outcome.update(reason='BATCH_TIME_OR_CU_BUDGET')
                    finish_task(record, directory, outcome)
                    outcome['tracker'] = dict(experiment_id=record.experiment_id, run_id=record.run_id, store='tracker')
                    report['outcomes'].append(outcome)
                    save(directory/'status.json', outcome)
                    save(output/'state.json', report)
                    continue
                task = dict(task, timeout_seconds=min(task['timeout_seconds'], remaining))
                spec = dict(task=task, compute_device=selection['compute_device'],
                    input_root=str(manifest_path.parent), output=str(directory), commit=manifest['commit'])
                save(directory/'worker.json', spec)
                task_started = monotonic()
                from contextlib import nullcontext
                from factorlab.experiments.research_process import gpu_window
                gpu_index = selection.get('gpu_index')
                from factorlab.compute.parallel import single_thread_blas_env
                env = dict(os.environ)
                env.update(single_thread_blas_env())
                if gpu_index is not None:
                    env['CUDA_VISIBLE_DEVICES'] = str(gpu_index)
                window = gpu_window(gpu_index) if gpu_index is not None else nullcontext()
                try:
                    with window, (directory/'worker.log').open('x', encoding='utf-8') as log:
                        code = run_process([sys.executable, '-I', '-m', 'factorlab.experiments.research_batch',
                            'worker', '--spec', str(directory/'worker.json')],
                            timeout=task['timeout_seconds'], cwd=work, stdout=log, stderr=subprocess.STDOUT, env=env,
                            resource_path=directory/'resources.json',
                            declared_resources=dict(memory_budget_mb=task['memory_budget_mb'],
                                gpu_memory_limit_mb=task['gpu_memory_limit_mb'], selection=selection),
                            **({'cancel': cancel} if cancel is not None else {}))
                    outcome.update(state='SUCCEEDED' if code == 0 else 'FAILED', exit_code=code)
                except subprocess.TimeoutExpired:
                    outcome.update(state='TIMED_OUT')
                except InterruptedError:
                    outcome.update(state='INTERRUPTED')
                outcome['elapsed_seconds'] = monotonic()-task_started
            except Exception as exc:
                outcome.update(state='FAILED', error=f'{type(exc).__name__}: {exc}')
            save(directory/'status.json', outcome)
            finish_task(record, directory, outcome)
            outcome['tracker'] = dict(experiment_id=record.experiment_id, run_id=record.run_id, store='tracker')
            report['outcomes'].append(outcome)
            save(output/'state.json', report)
    finally:
        states = [o['state'] for o in report['outcomes']]
        report['state'] = ('SUCCEEDED' if len(states) == len(manifest['tasks']) and all(s == 'SUCCEEDED' for s in states)
                           else 'PARTIAL' if 'SUCCEEDED' in states else 'FAILED')
        report['elapsed_seconds'] = consumed + monotonic()-started
        report['estimated_execution_cu'] = report['elapsed_seconds']*cu_rate_per_hour/3600
        save(output/'state.json', report)
        if resume:
            history = output/'bundles'
            generation = len(list(history.glob('attempt-*'))) + 1
            saved = history/f'attempt-{generation:06d}'
            saved.mkdir(parents=True)
            for name in ('report.json', 'samples.npz', 'bundle.log'):
                path = output/name
                if path.exists():
                    path.rename(saved/name)
        with (output/'bundle.log').open('x', encoding='utf-8') as log:
            code = run_process([sys.executable, '-I', '-m', 'factorlab.experiments.research_batch',
                'bundle', '--source', str(output)], timeout=max(.001, limit-(monotonic()-started)),
                stdout=log, stderr=subprocess.STDOUT)
        if code:
            raise RuntimeError('Artifact bundling failed; original task directories are retained')
    return report


class ResearchArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        if '--json' in sys.argv[1:]:
            print(json.dumps(dict(interface_version=1, ok=False, errors=[dict(
                code='CLI_ARGUMENT_ERROR', path='/cli', message=message, context={})])))
            raise SystemExit(2)
        super().error(message)


def catalog_report(args, parser):
    import sqlite3
    from factorlab.experiments import research_service as service
    from factorlab.experiments.research_catalog import CatalogError

    if args.catalog is None or args.tracker is not None:
        parser.error('select --catalog PATH without --tracker')
    try:
        if args.action == 'research-catalog':
            if args.entry == 'configure':
                if args.registry is None:
                    parser.error('research-catalog configure requires --registry JSON')
                manifest = json.loads(args.registry.read_text(encoding='utf-8'))
                return service.catalog_configure(args.catalog, manifest)
            if args.entry in {'refresh', 'rebuild'}:
                return service.catalog_refresh(args.catalog, max_records=args.max_records,
                    max_bytes=args.max_bytes, rebuild=args.entry == 'rebuild')
            if args.entry == 'status':
                return service.catalog_status(args.catalog)
            parser.error('research-catalog requires configure, refresh, status, or rebuild')
        if args.action == 'results':
            filters = {}
            for item in args.filter:
                key, separator, value = item.partition('=')
                if not separator or not key:
                    parser.error('--filter requires KEY=JSON')
                try:
                    filters[key] = json.loads(value)
                except json.JSONDecodeError:
                    filters[key] = value
            for key, value in (('model', args.model), ('status', args.run_status),
                               ('qualification', args.qualification), ('store_id', args.store_id)):
                if value is not None:
                    if key in filters and filters[key] != value:
                        parser.error('conflicting filter: ' + key)
                    filters[key] = value
            return service.catalog_results(args.catalog, limit=args.limit, after=args.after, filters=filters)
        if args.action in {'result', 'reproduce'}:
            if args.store_id is None or args.entry is None:
                parser.error(args.action + ' requires --store-id STORE and RUN_ID')
            method = service.catalog_result if args.action == 'result' else service.catalog_reproduce
            return method(args.catalog, args.store_id, args.entry)
        refs = []
        for value in args.run_ref:
            parts = value.split(':', 1)
            if len(parts) != 2 or not all(parts):
                parser.error('--run-ref requires STORE:RUN')
            refs.append(dict(store_id=parts[0], run_id=parts[1]))
        if args.run_id:
            parser.error('catalog comparison uses --run-ref, not --run-id')
        if len({(ref['store_id'], ref['run_id']) for ref in refs}) != len(refs):
            parser.error('--run-ref values must be distinct')
        if args.action == 'reuse':
            if len(refs) != 2:
                parser.error('reuse requires exactly two --run-ref values')
            return service.catalog_reuse(args.catalog, refs)
        if not 2 <= len(refs) <= 100:
            parser.error('compare requires 2 to 100 --run-ref values')
        return service.catalog_compare(args.catalog, refs)
    except (CatalogError, OSError, ValueError, sqlite3.Error) as error:
        if not args.json_output:
            raise
        code = (error.code if isinstance(error, CatalogError) else
                'CATALOG_STORAGE_ERROR' if isinstance(error, (OSError, sqlite3.Error)) else
                'CATALOG_INPUT_ERROR')
        print(json.dumps(dict(interface_version=1, ok=False, errors=[dict(
            code=code, path='/catalog', message=str(error),
            context=error.context if isinstance(error, CatalogError) else {})]), allow_nan=False))
        raise SystemExit(2)


def main():
    parser = ResearchArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('dispatch', 'local', 'remote', 'worker', 'bundle', 'unpack',
                                           'validate', 'plan', 'capabilities', 'describe', 'results', 'result', 'status',
                                           'compare', 'reproduce', 'data', 'match', 'catalog',
                                           'supply-plan', 'supply-execute', 'research-catalog', 'reuse'))
    parser.add_argument('entry', nargs='?')
    parser.add_argument('--json', action='store_true', dest='json_output')
    parser.add_argument('--tracker', type=Path)
    parser.add_argument('--registry', type=Path)
    parser.add_argument('--store-id')
    parser.add_argument('--run-ref', action='append', default=[])
    parser.add_argument('--max-records', type=int, default=1000)
    parser.add_argument('--max-bytes', type=int, default=8388608)
    parser.add_argument('--filter', action='append', default=[])
    parser.add_argument('--limit', type=int, default=50)
    parser.add_argument('--after')
    parser.add_argument('--model')
    parser.add_argument('--status', dest='run_status')
    parser.add_argument('--qualification')
    parser.add_argument('--run-id', action='append', default=[])
    parser.add_argument('--inventory', type=Path)
    parser.add_argument('--catalog', type=Path)
    parser.add_argument('--root-id')
    parser.add_argument('--root-kind', choices=('inventory', 'inventory_v2', 'catalog', 'csmar',
                                               'version_store', 'governance'))
    parser.add_argument('--asset-root', type=Path)
    parser.add_argument('--metadata', type=Path)
    parser.add_argument('--asset-id', action='append', default=[])
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--supply-plan', type=Path)
    parser.add_argument('--replay-only', action='store_true')
    parser.add_argument('--version-store', type=Path)
    parser.add_argument('--data-version')
    parser.add_argument('--data-source')
    parser.add_argument('--data-type')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--requirements', type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--spec', type=Path)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--commit')
    parser.add_argument('--timeout', type=float)
    parser.add_argument('--cu-rate-per-hour', type=float, default=0.)
    parser.add_argument('--cu-balance', type=float, default=0.)
    parser.add_argument('--wheel', type=Path)
    parser.add_argument('--cloud-state', type=Path, help='Observed cloud capacity/rate/authorization JSON')
    parser.add_argument('--wsl-distro')
    parser.add_argument('--controller-python')
    parser.add_argument('--colab', default='colab')
    parser.add_argument('--gpu', default='L4', choices=('CPU', 'T4', 'L4', 'G4', 'H100', 'A100'))
    parser.add_argument('--remote-device', choices=('cpu', 'gpu'), default='gpu')
    parser.add_argument('--parallel', action='store_true', help='Overlap independent local and Colab lanes')
    parser.add_argument('--resume', action='store_true', help='Recover an existing batch without repeating verified successes')
    parser.add_argument('--campaign-root', type=Path)
    parser.add_argument('--campaign-budget-cu', type=float)
    args = parser.parse_args()
    if args.action in {'research-catalog', 'reuse'} or (args.catalog is not None and
            args.action in {'results', 'result', 'compare', 'reproduce'}):
        report = catalog_report(args, parser)
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    if args.action in {'catalog', 'supply-plan', 'supply-execute'}:
        try:
            if args.action == 'catalog':
                from factorlab.experiments.research_data_catalog import AssetCatalog
                if args.catalog is None:
                    parser.error('catalog requires --catalog INDEX')
                catalog = AssetCatalog(args.catalog, readonly=args.entry == 'roots')
                if args.entry == 'register':
                    if args.root_id is None or args.root_kind is None or args.source is None:
                        parser.error('catalog register requires --root-id, --root-kind and --source')
                    metadata_value = (json.loads(args.metadata.read_text(encoding='utf-8'))
                                      if args.metadata else None)
                    catalog.register(args.root_id, args.root_kind, args.source,
                                     asset_root=args.asset_root, version=args.data_version,
                                     metadata=metadata_value)
                    report = catalog.refresh(args.root_id)
                elif args.entry == 'refresh':
                    report = catalog.refresh(args.root_id, force=args.force)
                elif args.entry == 'rebuild':
                    report = catalog.rebuild()
                elif args.entry == 'access':
                    if not args.asset_id:
                        parser.error('catalog access requires --asset-id')
                    report = catalog.check_access(args.asset_id)
                elif args.entry == 'roots':
                    report = dict(interface_version=1, roots=catalog.roots())
                else:
                    parser.error('catalog requires register, refresh, rebuild, access or roots')
            elif args.action == 'supply-plan':
                from factorlab.experiments.research_data_supply import plan_supply
                if args.version_store is None or args.requirements is None:
                    parser.error('supply-plan requires --version-store and --requirements')
                report = plan_supply(root=args.version_store,
                    requirements=json.loads(args.requirements.read_text(encoding='utf-8')),
                    source=args.data_source or 'BINANCE', version=args.data_version)
            else:
                from factorlab.experiments.research_data_supply import execute_supply
                if args.supply_plan is None or args.output is None:
                    parser.error('supply-execute requires --supply-plan and --output')
                from factorlab.experiments.research_data_catalog import AssetCatalog
                report = execute_supply(json.loads(args.supply_plan.read_text(encoding='utf-8')),
                    output=args.output, catalog=AssetCatalog(args.catalog) if args.catalog else None,
                    replay_only=args.replay_only)
        except (OSError, ValueError) as error:
            if not args.json_output:
                raise
            print(json.dumps(dict(interface_version=1, ok=False, errors=[dict(
                code='DATA_INPUT_ERROR', path='/' + args.action, message=str(error))])))
            raise SystemExit(2)
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    if args.action in {'data', 'match'}:
        from factorlab.experiments import research_service as service
        if sum(value is not None for value in (args.inventory, args.version_store, args.catalog)) != 1:
            parser.error('select exactly one --inventory CSV, --version-store ROOT or --catalog INDEX')
        if not 1 <= args.limit <= 1000 or args.offset < 0:
            parser.error('--limit must lie in [1, 1000] and --offset must be nonnegative')
        if args.data_version is not None and args.version_store is None:
            parser.error('--data-version requires --version-store')
        if args.action == 'match' and args.requirements is None:
            parser.error('match requires --requirements JSON')
        options = dict(limit=args.limit, offset=args.offset, source=args.data_source, data_type=args.data_type)
        try:
            options.update(inventory=args.inventory, version_store=args.version_store,
                           catalog=args.catalog, version=args.data_version)
            report = (service.match(args.requirements, **options) if args.action == 'match'
                      else service.data(**options))
        except (OSError, ValueError) as error:
            if not args.json_output:
                raise
            print(json.dumps(dict(interface_version=1, ok=False, errors=[dict(
                code='DATA_INPUT_ERROR', path='/requirements' if args.action == 'match' else '/data',
                message=str(error))])))
            raise SystemExit(2)
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    if args.action in {'capabilities', 'describe', 'results', 'result', 'status', 'compare', 'reproduce'}:
        from factorlab.experiments.research_discovery import capabilities, describe
        from factorlab.experiments import research_service as service
        if args.action == 'capabilities':
            report = capabilities()
        elif args.action == 'describe':
            if args.entry is None:
                parser.error('describe requires ENTRY')
            from factorlab.experiments.research_tasks import ENTRIES
            if args.entry not in ENTRIES:
                parser.error('unregistered research entry: ' + args.entry)
            report = describe(args.entry)
        elif args.action == 'status':
            if args.source is None:
                parser.error('status requires --source RUN_DIRECTORY')
            try:
                report = service.status(args.source)
            except (OSError, ValueError) as error:
                if not args.json_output:
                    raise
                print(json.dumps(dict(interface_version=1, ok=False, errors=[dict(
                    code='RESEARCH_INPUT_ERROR', path='/source', message=str(error))])))
                raise SystemExit(2)
        else:
            if args.tracker is None:
                parser.error(args.action + ' requires --tracker STORE')
            if not (args.tracker / 'index.sqlite3').is_file():
                parser.error('Tracker index is absent: select an existing indexed store')
            if not 1 <= args.limit <= 1000:
                parser.error('--limit must lie in [1, 1000]')
            if args.action == 'compare':
                if not 2 <= len(args.run_id) <= 100 or len(set(args.run_id)) != len(args.run_id):
                    parser.error('compare requires 2 to 100 distinct --run-id values')
                report = service.compare(args.tracker, args.run_id)
            elif args.action in {'result', 'reproduce'}:
                if args.entry is None:
                    parser.error(args.action + ' requires RUN_ID')
                report = (service.result(args.tracker, args.entry) if args.action == 'result'
                          else service.reproduce(args.tracker, args.entry))
            else:
                report = service.results(args.tracker, limit=args.limit, after=args.after,
                                         model=args.model, status=args.run_status,
                                         qualification=args.qualification)
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    cloud = json.loads(args.cloud_state.read_text(encoding='utf-8')) if args.cloud_state else None
    if args.action == 'dispatch':
        from factorlab.experiments.research_dispatch import dispatch
        report = dispatch(args.manifest, args.output, wheel=args.wheel, cloud=cloud,
            wsl_distro=args.wsl_distro, controller_python=args.controller_python,
            colab_executable=args.colab, gpu=args.gpu, parallel=args.parallel, resume=args.resume,
            campaign_root=args.campaign_root, campaign_budget_cu=args.campaign_budget_cu)
        print(json.dumps(dict(state=report['state'], elapsed_seconds=report['elapsed_seconds'])))
        if report['state'] != 'SUCCEEDED':
            raise SystemExit(1)
    elif args.action == 'worker':
        worker(args.spec)
    elif args.action == 'bundle':
        bundle_results(args.source, json.loads((args.source/'state.json').read_text(encoding='utf-8')))
    elif args.action == 'unpack':
        unpack_results(args.source, args.output)
    elif args.action == 'validate':
        if args.manifest is None:
            parser.error('validate requires --manifest')
        if args.json_output:
            from factorlab.experiments.research_discovery import validate_report
            report = validate_report(args.manifest)
            print(json.dumps(report, indent=2, allow_nan=False))
            if not report['valid']:
                raise SystemExit(2)
        else:
            print(json.dumps(load_manifest(args.manifest), indent=2))
    elif args.action == 'plan':
        if args.manifest is None:
            parser.error('plan requires --manifest')
        from factorlab.experiments.research_service import plan
        value = plan(args.manifest, cloud=cloud, json_output=args.json_output)
        print(json.dumps(value, indent=2, allow_nan=False))
        if args.json_output and not value['valid']:
            raise SystemExit(2)
    else:
        manifest = load_manifest(args.manifest)
        if args.commit is not None and args.commit != manifest['commit']:
            parser.error('Controller and manifest commit differ')
        report = run_batch(args.manifest, args.output, remote=args.action == 'remote',
            timeout=args.timeout, cu_rate_per_hour=args.cu_rate_per_hour, cu_balance=args.cu_balance,
            resume=args.resume, remote_device=args.remote_device)
        print(json.dumps(dict(state=report['state'], elapsed_seconds=report['elapsed_seconds'])))
        if report['state'] != 'SUCCEEDED':
            raise SystemExit(1)


if __name__ == '__main__':
    main()
