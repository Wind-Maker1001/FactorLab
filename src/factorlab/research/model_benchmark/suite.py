"""Bounded workstation execution of independent framework/model/fold jobs."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess


def run_suite(*, source_root, bundle_root, protocol_path, runtimes, output, workers=2):
    """Launch isolated interpreters; retain failures rather than dropping candidates.

    Runtime paths are local workstation configuration, never uploaded task inputs.
    Each process uses the runtime's installed numerical libraries and explicit
    source root. Model threads remain independently frozen in the protocol.
    """
    source_root, bundle_root = Path(source_root), Path(bundle_root)
    protocol_path, output = Path(protocol_path), Path(output)
    if workers < 1:
        raise ValueError('Positive worker count required')
    protocol = json.loads(protocol_path.read_text(encoding='utf-8'))
    if protocol['admission']['implementation_test'] != 'FROZEN_2026_12_04_BEFORE_NEW_TEST_EXECUTION':
        raise ValueError('Implementation Test is not admitted')
    output.mkdir(parents=True, exist_ok=True)
    prior = json.loads((output / 'suite.json').read_text(encoding='utf-8')) if (output / 'suite.json').exists() else None
    prior_jobs = {job['job']: job for job in prior['jobs']} if prior is not None else {}
    protocol_copy = bundle_root / 'protocol.json'
    if protocol_copy.exists():
        if json.loads(protocol_copy.read_text(encoding='utf-8')) != protocol:
            raise ValueError('Existing suite input protocol differs')
    else:
        protocol_copy.write_text(json.dumps(protocol, indent=2), encoding='utf-8')
    jobs = []
    for year in protocol['folds']['test_years']:
        for framework, runtime in runtimes.items():
            for model in ('factor_score', 'ridge', 'lightgbm'):
                seeds = protocol['seeds'] if model == 'lightgbm' else [protocol['primary_seed']]
                for seed in seeds:
                    name = f'{year}-{framework}-{model}-{seed}'
                    jobs.append((name, str(runtime), str(bundle_root / str(year)), framework, model, seed))
    bootstrap = (
        'import sys,json; from pathlib import Path; '
        'sys.path.insert(0,sys.argv[1]); '
        'from factorlab.experiments.research_batch import execute_task; '
        'from factorlab.experiments.research_workloads import admission_task; '
        't=json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")); '
        't=admission_task(t,Path(sys.argv[3])); '
        'execute_task(t,"cpu",Path(sys.argv[4]),Path(sys.argv[3]),sys.argv[5])'
    )
    commit = subprocess.check_output(['git', '-C', str(source_root.parent), 'rev-parse', 'HEAD'], text=True).strip()
    def execute(job):
        from factorlab.experiments.model_benchmark_workloads import output_files
        name, runtime, bundle, framework, model, seed = job
        year = Path(bundle).name
        parameters = dict(framework=framework, model=model, seed=seed)
        inputs = dict(definition='protocol.json', data=year + '/manifest.json')
        inputs.update({f'data_{role}_{suffix}': f'{year}/{role}.{suffix}'
                       for role in ('train', 'valid', 'test') for suffix in ('csv', 'npz')})
        task = dict(id=name, entry='model_benchmark', parameters=parameters, inputs=inputs,
                    device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None,
                    timeout_seconds=600, outputs=sorted(output_files(parameters)))
        task_path = output / (name + '.json')
        task_path.write_text(json.dumps(task, indent=2), encoding='utf-8')
        environment = dict(os.environ, OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2', MKL_NUM_THREADS='2',
                           MLFLOW_ALLOW_FILE_STORE='true')
        previous = prior_jobs.get(name)
        attempts = previous.get('prior_attempts', []) if previous is not None else []
        if previous is not None and previous['status'] != 'COMPLETED':
            attempts = attempts + [{key: previous[key] for key in ('output', 'log', 'returncode', 'status')}]
        suffix = f'-attempt{len(attempts) + 1}' if attempts else ''
        destination = (Path(previous['output']).parent if previous is not None and previous['status'] == 'COMPLETED'
                       else output / (name + suffix))
        destination.mkdir(parents=True, exist_ok=True)
        log_path = output / (name + suffix + '.log')
        with log_path.open('a' if previous is not None and previous['status'] == 'COMPLETED' else 'w', encoding='utf-8') as stream:
            try:
                result = subprocess.run([runtime, '-I', '-c', bootstrap, str(source_root), str(task_path),
                                         str(bundle_root), str(destination), commit],
                                        cwd=str(source_root.parent), env=environment,
                                        stdout=stream, stderr=subprocess.STDOUT, timeout=600, check=False)
                code, status = result.returncode, 'COMPLETED' if result.returncode == 0 else 'FAILED'
            except subprocess.TimeoutExpired:
                code, status = None, 'TIMEOUT'
        return dict(job=name, framework=framework, model=model, seed=seed,
                    returncode=code, status=status,
                    output=str(destination / 'model'), log=str(log_path), prior_attempts=attempts)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(execute, jobs))
    receipt = dict(schema_version=1, workers=workers, threads_per_model=2,
                   bundle_root=str(bundle_root.resolve()), source_commit=commit,
                   qualification=protocol['qualification'], jobs=results)
    (output / 'suite.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    return receipt
