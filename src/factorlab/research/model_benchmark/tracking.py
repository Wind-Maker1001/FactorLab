"""Publish existing benchmark outcomes into the immutable experiment tracker."""
import json
from pathlib import Path

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.experiments.tracker import ExperimentTracker


def record_suite(suite_root, protocol, *, commit):
    """Record without fitting; repeated publication reuses exact immutable IDs."""
    root = Path(suite_root)
    suite = json.loads((root / 'suite.json').read_text(encoding='utf-8'))
    tracker = ExperimentTracker(root / 'tracker')
    records = []
    for job in suite['jobs']:
        experiment_id = job['job']
        task = json.loads((root / (experiment_id + '.json')).read_text(encoding='utf-8'))
        bundle = Path(suite['bundle_root']) / task['inputs']['data']
        manifest = json.loads(bundle.read_text(encoding='utf-8'))
        window = manifest['partitions']
        definition = dict(model=job['framework'] + ':' + job['model'],
                          parameters=dict(seed=job['seed'], protocol_id=json_hash(protocol)),
                          factors=[dict(factor_id=name, version='existing-registry-common-v1',
                                        definition_hash=json_hash(dict(name=name, code=manifest['identity']['feature_code'])))
                                   for name in protocol['features']],
                          dataset=dict(bundle_id=manifest['bundle_id'], source_id=manifest['identity']['source_id']),
                          label=dict(definition=protocol['label'], transform=protocol['label_transform']),
                          windows={target: [window[source]['start'], window[source]['end']]
                                   for target, source in [('train', 'train'), ('validation', 'valid'), ('test', 'test')]},
                          walk_forward=protocol['folds'], costs=None)
        experiment_path = tracker.root / 'experiments' / (experiment_id + '.json')
        if experiment_path.exists():
            if tracker.get_experiment(experiment_id)['payload'] != definition:
                raise ValueError('Existing tracked benchmark definition differs')
        else:
            tracker.create_experiment(experiment_id, definition)
        run_id = experiment_id + '-' + file_hash(root / (experiment_id + '.json'))[:12]
        if (tracker.root / 'runs' / (run_id + '.json')).exists():
            records.append(tracker.get_run(run_id)['sha256'])
            continue
        completed = job['status'] == 'COMPLETED'
        result_path = Path(job['output']) / 'result.json'
        result = json.loads(result_path.read_text(encoding='utf-8')) if completed else None
        record = tracker.append_run(experiment_id, run_id,
            code=dict(commit=commit, tree=None),
            environment=result['identity']['environment'] if completed else {},
            command=['factorlab-research', 'model_benchmark', experiment_id],
            status='SUCCEEDED' if completed else 'FAILED',
            test_status='SUCCEEDED' if completed else 'FAILED', qualification='REAL_CANDIDATE',
            prediction_metrics=result['mse'] if completed else {}, portfolio_metrics={},
            artifacts=dict(result=dict(path=str(result_path), sha256=file_hash(result_path))) if completed else
                      dict(log=dict(path=job['log'])),
            validation=dict(qualification=protocol['qualification'], financial_admission=False,
                            execution_status=job['status'], sample_hash=manifest['bundle_id'],
                            evaluation='MODEL_IMPLEMENTATION_ONLY',
                            source_receipts=result['identity'] if completed else {}))
        records.append(record['sha256'])
    receipt = dict(schema_version=1, tracker=str(tracker.root), records=records,
                   qualification=protocol['qualification'], count=len(records))
    (root / 'tracker-receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    return receipt
