"""Bounded independent standard-study jobs through the public research dispatcher."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.experiments.model_benchmark_workloads import output_files
from factorlab.experiments.tracker import ExperimentTracker
from .standard import FAMILIES, PRIMARY_SEED, STOCHASTIC_SEEDS, load_protocol


def task_matrix(bundle_root, protocol_path):
    root = Path(bundle_root)
    jobs = []
    for year in (2023, 2024, 2025):
        for family in FAMILIES:
            for model in ('ridge', 'lightgbm', 'xgboost', 'mlp', 'gru'):
                for seed in ((PRIMARY_SEED,) if model == 'ridge' else STOCHASTIC_SEEDS):
                    jobs.append((family, year, model, seed))
        jobs.append(('fourfactor', year, 'factor_score', PRIMARY_SEED))
    tasks = []
    for family, year, model, seed in jobs:
        parameters = dict(framework='standard', model=model, seed=seed)
        tasks.append(dict(id=f'{family}-{year}-{model}-{seed}', entry='model_benchmark', parameters=parameters,
            inputs=dict(definition='protocol.json', data=f'{family}/{year}/manifest.json', data_panel=f'{family}/panel.parquet'),
            device='cpu', memory_budget_mb=8192, gpu_memory_limit_mb=None, timeout_seconds=14400,
            outputs=sorted(output_files(parameters))))
    return tasks


def run_standard_suite(*, source_root, bundle_root, protocol_path, runtime, output, workers=2):
    protocol = load_protocol(protocol_path)
    source_root, root, output = Path(source_root), Path(bundle_root), Path(output)
    if workers != 2:
        raise ValueError('Frozen resource budget is two workers')
    output.mkdir(parents=True, exist_ok=True)
    protocol_copy = root / 'protocol.json'
    if protocol_copy.exists():
        if json.loads(protocol_copy.read_text(encoding='utf-8')) != protocol:
            raise ValueError('Prepared protocol copy differs')
    else:
        protocol_copy.write_text(json.dumps(protocol, indent=2), encoding='utf-8')
    commit = subprocess.check_output(['git', '-C', str(source_root.parent), 'rev-parse', 'HEAD'], text=True).strip()
    bootstrap = ('import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);'
        'from factorlab.experiments.research_batch import execute_task;'
        'from factorlab.experiments.research_workloads import admission_task;'
        't=json.loads(Path(sys.argv[2]).read_text());t=admission_task(t,Path(sys.argv[3]));'
        'execute_task(t,"cpu",Path(sys.argv[4]),Path(sys.argv[3]),sys.argv[5])')
    tasks = task_matrix(root, protocol_path)
    def execute(task):
        task_path = output / (task['id'] + '.json')
        task_path.write_text(json.dumps(task, indent=2), encoding='utf-8')
        destination = output / task['id']
        if destination.exists():
            result = json.loads((destination / 'model/result.json').read_text(encoding='utf-8'))
            if result['identity']['protocol_id'] != json_hash(protocol):
                raise ValueError('Existing standard result protocol differs')
            return dict(job=task['id'], status='COMPLETED', output=str(destination / 'model'))
        destination.mkdir()
        log = output / (task['id'] + '.log')
        env = dict(os.environ, OMP_NUM_THREADS='2', MKL_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
        with log.open('w', encoding='utf-8') as stream:
            try:
                completed = subprocess.run([str(runtime), '-I', '-c', bootstrap, str(source_root),
                    str(task_path), str(root), str(destination), commit], env=env,
                    stdout=stream, stderr=subprocess.STDOUT, timeout=14400, check=False)
            except subprocess.TimeoutExpired:
                return dict(job=task['id'], status='TIMEOUT', output=str(destination / 'model'),
                            log=str(log), returncode=None)
        return dict(job=task['id'], status='COMPLETED' if completed.returncode == 0 else 'FAILED',
                    output=str(destination / 'model'), log=str(log), returncode=completed.returncode)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = list(pool.map(execute, tasks))
    receipt = dict(schema_version=1, source_commit=commit, bundle_root=str(root), jobs=jobs)
    (output / 'suite.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    tracker = ExperimentTracker(output / 'tracker')
    for task, job in zip(tasks, jobs):
        manifest = json.loads((root / task['inputs']['data']).read_text(encoding='utf-8'))
        definition = dict(model='standard:' + task['parameters']['model'], parameters=task['parameters'],
            factors=[dict(factor_id=n, version='p20-r01-standard-v1', definition_hash=json_hash(n)) for n in manifest['features']],
            dataset=dict(dataset_id=manifest['dataset_identity']['identity_hash']), label=protocol['label'],
            windows={('validation' if k == 'valid' else k): [v['start'], v['end']] for k, v in manifest['partitions'].items()},
            walk_forward=protocol['folds'], costs=None)
        if not (tracker.root / 'experiments' / (task['id'] + '.json')).exists():
            tracker.create_experiment(task['id'], definition)
        run_id = task['id'] + '-' + json_hash(task)[:12]
        if not (tracker.root / 'runs' / (run_id + '.json')).exists():
            success = job['status'] == 'COMPLETED'
            tracker.append_run(task['id'], run_id, code=dict(commit=commit, tree=None), environment={},
                command=['factorlab-research', 'model_benchmark', task['id']],
                status='SUCCEEDED' if success else 'FAILED', test_status='SUCCEEDED' if success else 'FAILED',
                qualification='REAL_CANDIDATE', prediction_metrics={}, portfolio_metrics={},
                artifacts=dict(result=dict(path=job['output'] + '/result.json')) if success else dict(log=job['log']),
                validation=dict(qualification=protocol['qualification'], financial_admission=False))
    return receipt
