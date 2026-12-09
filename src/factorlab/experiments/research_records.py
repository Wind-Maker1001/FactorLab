"""Bind registered batch tasks to the existing immutable experiment store."""
import json
from pathlib import Path
import platform
import sys

from factorlab.dataset.identity import file_hash
from factorlab.experiments.lifecycle import start_run, artifact_receipt
from factorlab.experiments.research_tasks import input_path
from factorlab.experiments.research_workloads import execution_parameters
from factorlab.experiments.tracker import ExperimentTracker


def start_task(task, manifest, manifest_path, output, identities, *, remote=False,
               cu_rate_per_hour=0., cu_balance=0., attempt_id=None, directory=None,
               recovery_identity=None):
    inputs = {}
    for name, value in task['inputs'].items():
        path = input_path(manifest_path.parent, value)
        if path not in identities:
            identities[path] = file_hash(path)
        inputs[name] = dict(path=value, sha256=identities[path])
    definition = dict(model=task['entry'], parameters=dict(
        task_id=task['id'], research=execution_parameters(task),
        resource_request={key: task[key] for key in ('device', 'memory_budget_mb', 'gpu_memory_limit_mb', 'timeout_seconds')},
        source_commit=manifest['commit'],
        definition_sources={name: input_path(manifest_path.parent, task['inputs'][name]).read_bytes().decode('utf-8')
                            for name in ('definition', 'config', 'study') if name in task['inputs']}),
        factors=[], dataset=dict(inputs=inputs),
        label=dict(protocol=task['entry']), windows=dict(train=None, validation=None, test=None),
        walk_forward=dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION'), costs=None)
    qualification = 'UNKNOWN'
    if task['entry'] == 'strategy_package_replay':
        from factorlab.experiments.strategy_package_workloads import validate_inputs
        from factorlab.strategies.package import strategy_package_identity
        spec, _, package = validate_inputs({name: input_path(manifest_path.parent, value)
                                           for name, value in task['inputs'].items()})
        if spec['market'] == 'binance_usdm':
            events = json.loads(input_path(manifest_path.parent, task['inputs']['events']).read_text(encoding='utf-8'))
            window = dict(start=events[0]['event']['event_time'], end=events[-1]['event']['event_time'],
                          warmup_start=None)
        else:
            window = spec['window']
        definition['windows']['test'] = [window['start'], window['end']]
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            estimand='CAUSAL_STRATEGY_PACKAGE_ACCOUNT_REPLAY',
            warmup_start=window['warmup_start'], data=spec['data'],
            package_identity=strategy_package_identity(package),
            trusted_local_code=True, market=spec['market'])
        definition['costs'] = dict(execution=spec['execution'],
                                   **({'fees_input': inputs['fees']} if spec['market'] != 'binance_usdm'
                                      else {'settlements_input': inputs['events']}))
        definition['parameters']['research']['output_level'] = spec['output_level']
        qualification = spec['data']['source_kind']
    elif task['entry'] == 'credit_risk':
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        from hashlib import sha256
        definition['factors'] = []
        for name in spec.get('features', []):
            feature = dict(schema_version=1, protocol='CREDIT_FROZEN_INPUT_COLUMN',
                           column=name, data_version=spec['data_version'],
                           data_sha256=inputs['data']['sha256'])
            identity = sha256(json.dumps(feature, sort_keys=True).encode()).hexdigest()
            definition['factors'].append(dict(factor_id='credit_input/' + name,
                version=identity, definition_hash=identity, definition=feature))
        definition['dataset'] = dict(inputs={name: receipt for name, receipt in inputs.items()
                                             if name != 'definition'})
        definition['label'] = {name: spec[name] for name in
                               ('target_event', 'horizon_days', 'label_definition', 'cohort_id', 'data_version')}
        definition['label']['protocol'] = 'credit_risk'
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            qualification=spec['qualification'], method=spec['method'], as_of=spec['as_of'],
            split=spec.get('split'), sample_requirements=spec.get('sample_requirements'),
            competing_events=spec.get('competing_events', []),
            event_estimand=spec.get('event_estimand'), features=spec.get('features', []),
            calibration_method=spec.get('calibration_method', 'none'),
            evaluation=spec.get('evaluation', {}))
        split = spec.get('split')
        if split:
            definition['windows'] = dict(train=None,
                validation=[split['train_end'], split['calibration_end']],
                test=[split['calibration_end'], split['test_end']])
        else:
            definition['windows']['test'] = [spec['as_of'], spec['as_of']]
        definition['costs'] = dict(mode='NOT_APPLICABLE_PREDICTION')
        qualification = 'SYNTHETIC' if spec['qualification'] == 'CONTROLLED' else 'REAL_CANDIDATE'
    elif task['entry'] == 'fixed_income':
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            estimand='SCHEDULED_CASHFLOW_CURVE_SCENARIOS', qualification=spec['qualification'],
            settlement=spec['settlement'], data_identity=spec['data_identity'],
            historical_actual_return=None)
        qualification = 'SYNTHETIC' if spec['qualification'] == 'CONTROLLED' else 'UNKNOWN'
    elif task['entry'] == 'financial_econometrics':
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            qualification=spec['qualification'], method=spec['method'],
            hypotheses=spec['hypotheses'], family=spec['family'])
        definition['windows'] = spec.get('windows', definition['windows'])
        qualification = 'SYNTHETIC' if 'CONTROLLED' in spec['qualification'] else 'REAL_CANDIDATE'
    elif task['entry'] == 'market_economics':
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            estimand='PREFUNDED_FIXED_EXPOSURE_SCENARIOS', qualification='DATA_LIMITED',
            historical_actual_net_return=None, cross_account_transfers=False)
        definition['costs'] = dict(scenarios=spec['scenarios'], historical_actual_costs=None)
    elif task['entry'] == 'model_drift':
        from factorlab.experiments.model_drift_workloads import validate_inputs
        spec, _ = validate_inputs({name: input_path(manifest_path.parent, value)
                                   for name, value in task['inputs'].items()})
        definition['windows']['train'] = [spec['train_start'], spec['train_end']]
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            qualification=spec['qualification'], as_of=spec['as_of'], mode=spec['mode'],
            automatic_actions=False)
        qualification = 'SYNTHETIC' if 'SYNTHETIC' in spec['qualification'].upper() else 'REAL_CANDIDATE'
    elif task['entry'] == 'cross_strategy':
        from factorlab.experiments.cross_strategy_workloads import validate_inputs
        spec, data, _, _ = validate_inputs({name: input_path(manifest_path.parent, value)
                                          for name, value in task['inputs'].items()})
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
            estimand='FIXED_RETURN_REPLAY', timestamp_semantics=spec['timestamp_semantics'],
            qualification=spec['qualification'], strategies=data['strategies'])
        definition['costs'] = dict(transfer_cost_bps=spec['protocol'].get('transfer_cost_bps', 5.),
                                   strategy_costs='EMBEDDED_IN_NET_RETURNS')
        timestamps = [row['timestamp'] for row in data['observations']]
        definition['windows']['test'] = [timestamps[0], timestamps[-1]]
        definition['label'] = dict(protocol='cross_strategy', timestamp_semantics=spec['timestamp_semantics'],
                                    estimand='FIXED_RETURN_REPLAY')
        from dataclasses import asdict
        from factorlab.research.cross_strategy.study import AllocationProtocol
        controls = dict(spec['protocol'], qualification=spec['qualification'])
        for name in ('methods', 'risk_budget'):
            if name in controls:
                controls[name] = tuple(controls[name])
        definition['walk_forward']['allocation_protocol'] = asdict(AllocationProtocol(**controls))
        qualification = 'SYNTHETIC' if 'SYNTHETIC' in spec['qualification'].upper() else 'REAL_CANDIDATE'
    elif task['entry'] == 'model_lifecycle':
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        definition['factors'] = spec.get('model_spec', {}).get('features', [])
        for role in ('train', 'validation'):
            keys = spec.get(role + '_keys', [])
            if keys:
                dates = [key[0] for key in keys]
                definition['windows'][role] = [min(dates), max(dates)]
        definition['walk_forward'] = dict(source='EXPLICIT_PINNED_RESEARCH_DEFINITION',
                                          stage=task['parameters']['stage'])
        definition['walk_forward']['prediction_qualification'] = spec.get('provenance', {}).get('qualification')
    elif task['entry'] == 'regime_optimization':
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        definition['windows'] = {name: [spec['folds'][0][name][0], spec['folds'][-1][name][1]]
                                 for name in ('train', 'validation', 'test')}
        definition['walk_forward'] = dict(folds=spec['folds'])
        definition['costs'] = spec['execution']
        qualification = 'SYNTHETIC' if spec['qualification'] == 'CONDITIONAL_SYNTHETIC' else 'REAL_CANDIDATE'
    elif task['entry'] in {'parameter_robustness', 'strategy_stress'}:
        spec = json.loads(definition['parameters']['definition_sources']['definition'])
        if task['entry'] == 'parameter_robustness':
            context = spec['context']
            role = context['role'].lower()
            definition['windows'] = {name: [context['start'], context['end']] if name == role else None
                                     for name in ('train', 'validation', 'test')}
            definition['costs'] = dict(definition=context['cost_definition'])
            source_qualification = context['qualification']
        else:
            windows, costs = {}, {}
            for name, strategy in spec['strategies'].items():
                execution = strategy.get('execution', {})
                start, end = strategy.get('start', execution.get('start')), strategy.get('end', execution.get('end'))
                if strategy['type'] == 'independent':
                    source = json.loads(input_path(manifest_path.parent,
                        task['inputs'][strategy['source_definition']]).read_text(encoding='utf-8'))
                    start, end = source['window']['start'], source['window']['end']
                    execution = source['execution']
                elif strategy['type'] == 'frozen_funding':
                    source = json.loads(input_path(manifest_path.parent,
                        task['inputs'][strategy['config']]).read_text(encoding='utf-8'))
                    execution = dict(execution=source['execution'], portfolio=source['portfolio'])
                windows[name] = dict(start=start, end=end)
                costs[name] = execution
            definition['walk_forward'] = dict(strategies=windows)
            definition['costs'] = costs
            source_qualification = spec['qualification']
        qualification = 'SYNTHETIC' if 'SYNTHETIC' in source_qualification else 'REAL_CANDIDATE'
    command = [sys.executable, '-I', '-m', 'factorlab.experiments.research_batch',
               'remote' if remote else 'local', '--manifest', str(manifest_path), '--output', str(output.parent / (output.name + '-replay'))]
    if remote:
        command.extend(['--cu-rate-per-hour', str(cu_rate_per_hour), '--cu-balance', str(cu_balance)])
    attempt_id = attempt_id or task['id']
    directory = Path(directory) if directory is not None else output / attempt_id
    return start_run(ExperimentTracker(output/'tracker'), attempt_id, attempt_id, definition,
        provenance=dict(code=dict(commit=manifest['commit'], tree=None),
                        environment=dict(python=sys.version, platform=platform.platform(), parent_executable=sys.executable)),
        command=command, qualification=qualification,
        validation=dict(research_entry=task['entry'], input_identity=inputs,
            strict_reuse=dict(supported=False, reason='RUNNER_EXECUTION_PROOF_UNAVAILABLE'),
            results_directory=str(directory.resolve()),
            recovery_identity=recovery_identity, declared_outputs=list(task['outputs']),
            task_id=task['id'], attempt_id=attempt_id,
            output_level=definition['parameters']['research'].get('output_level')))


class SummaryBudgetExceeded(ValueError):
    """Aggregate evidence cannot fit in the compact artifact budget."""


def _write_financial_summary(directory, artifacts, entry=None):
    """Persist aggregate evidence without observation-level detail."""
    observation_fields = {'daily', 'observations', 'predictions', 'rolling', 'history',
                          'daily_coverage', 'contrasts', 'runs', 'account', 'ledger',
                          'fills', 'nav', 'returns', 'positions', 'cashflows'}

    def aggregates(value):
        if isinstance(value, dict):
            return {key: aggregates(item) for key, item in value.items()
                    if not (key in observation_fields and isinstance(item, (list, dict)))
                    and not (key in {'decisions', 'trades', 'rejections', 'orders'}
                             and isinstance(item, list))}
        if isinstance(value, list):
            return [aggregates(item) for item in value]
        return value

    fields = {'status', 'state', 'qualification', 'financial_status', 'entry', 'mode',
              'metrics', 'summary', 'statistics', 'inference', 'paired_statistics',
              'comparisons', 'financial_result', 'net_return', 'total_return', 'sharpe',
              'maximum_drawdown', 'estimand', 'protocol_identity', 'methods',
              'reason', 'reasons', 'limitations', 'data_limitations',
              'historical_actual_net_return', 'automatic_actions', 'schema',
              'as_of', 'package_id', 'final_nav', 'sessions', 'metrics',
              'evidence', 'execution_scope', 'observations', 'decisions'}
    if entry == 'model_drift':
        fields.update({'study', 'prospective_observation_days_added', 'input_identity'})
    if entry == 'strategy_package_replay':
        fields.update({'trades', 'rejections', 'orders', 'decisions', 'warmup_decisions',
                       'final_cash', 'final_available_cash', 'return_definition'})
    details = {name: {key: artifacts[name][key] for key in ('sha256', 'size')
                      if key in artifacts[name]}
               for name in ('report.json', 'study.json') if name in artifacts}
    projections = {}
    for name in details:
        value = json.loads((directory / name).read_text(encoding='utf-8'))
        projections[name] = aggregates({key: item for key, item in value.items() if key in fields})
    payload = dict(schema_version=1, details=details, projections=projections)
    content = json.dumps(payload, sort_keys=True, allow_nan=False).encode('utf-8')
    from .research_contracts import SUMMARY_BYTES
    if len(content) > SUMMARY_BYTES:
        raise SummaryBudgetExceeded('Scalar financial summary exceeds byte budget')
    path = directory / 'financial-summary.json'
    path.write_bytes(content)
    return path


def finish_task(record, directory, outcome):
    status = {'SUCCEEDED': 'SUCCEEDED', 'NOT_STARTED': 'NOT_RUN'}.get(outcome['state'], 'FAILED')
    artifacts = {'results': dict(path=str(directory.resolve()), external_directory=True)}
    for name in ('report.json', 'status.json', 'worker.log', 'environment.json', 'resources.json'):
        path = directory/name
        if path.is_file():
            artifacts[name] = artifact_receipt(path)
    environment_path = directory/'environment.json'
    environment = json.loads(environment_path.read_text(encoding='utf-8')) if environment_path.is_file() else None
    validation = record.tracker.get_run(record.run_id + '-start')['payload']['run']['validation']
    if status == 'SUCCEEDED':
        from factorlab.experiments.research_recovery import declared_receipts
        validation['declared_output_receipts'] = declared_receipts(
            directory, validation['declared_outputs'])
        artifacts.update(validation['declared_output_receipts'])
    validation.update(outcome=dict(outcome), financial_result_reference='report.json' if (directory/'report.json').is_file() else None)
    metrics = {}
    prediction_metrics = {}
    if status == 'SUCCEEDED' and validation['research_entry'] == 'credit_risk':
        from hashlib import sha256
        study = json.loads((directory / 'study.json').read_text(encoding='utf-8'))
        result = study['result']
        validation['credit_qualification'] = study['qualification']
        from dataclasses import replace
        spec = json.loads((directory / 'definition.json').read_text(encoding='utf-8'))
        record = replace(record, qualification=(
            'SYNTHETIC' if spec['qualification'] == 'CONTROLLED' else 'REAL_CANDIDATE'))
        if study['method'] == 'pd' and result['status'] == 'COMPLETED':
            sample = [{key: row.get(key) for key in ('issuer_id', 'instrument_id', 'observation_at',
                                                     'label', 'label_mature_at')}
                      for row in result['fit']['predictions']]
            validation['sample_hash'] = sha256(json.dumps(dict(
                inputs={name: receipt['sha256'] for name, receipt in validation['input_identity'].items()
                        if name != 'definition'}, samples=sample), sort_keys=True).encode()).hexdigest()
            validation['evaluation'] = {name: study[name] for name in
                ('target_event', 'horizon_days', 'label_definition', 'cohort_id', 'data_version', 'split', 'qualification')}
            spec = json.loads((directory / 'definition.json').read_text(encoding='utf-8'))
            validation['evaluation'].update(protocol='CREDIT_PD_TEMPORAL_HOLDOUT',
                probability=spec.get('evaluation', {}).get('probability', 'pd'),
                calibration_method=spec.get('calibration_method', 'none'),
                evaluation=spec.get('evaluation', {}))
            prediction_metrics = {name: value for name, value in result['evaluation']['metrics'].items()
                                  if type(value) in (int, float)}
        artifacts['study.json'] = artifact_receipt(directory / 'study.json')
        artifacts['definition.json'] = artifact_receipt(directory / 'definition.json')
    if status == 'SUCCEEDED' and validation['research_entry'] == 'strategy_package_replay':
        evaluation_path = directory / 'evaluation.json'
        evaluation = json.loads(evaluation_path.read_text(encoding='utf-8'))
        metrics = {name: metric['value'] for name, metric in evaluation['metrics'].items()}
        artifacts['evaluation.json'] = artifact_receipt(evaluation_path)
        if (directory / 'study.json').is_file():
            artifacts['study.json'] = artifact_receipt(directory / 'study.json')
        validation['metric_status'] = {name: metric['status'] for name, metric in evaluation['metrics'].items()}
    elif status == 'SUCCEEDED' and validation['research_entry'] == 'fixed_income':
        study = json.loads((directory / 'study.json').read_text(encoding='utf-8'))
        artifacts['study.json'] = artifact_receipt(directory / 'study.json')
        validation['financial_qualification'] = study['qualification']
        validation['historical_return_evidence'] = False
        if study['metrics'] is not None:
            metrics = {key: study['metrics'][key] for key in (
                'present_value', 'effective_duration', 'effective_convexity', 'dv01')}
            metrics.update({'scenario/' + row['id'] + '/pnl': row['pnl'] for row in study['scenarios']})
        validation['metric_status'] = 'DATA_LIMITED' if study['metrics'] is None else 'CONTROLLED_SCENARIO'
    elif status == 'SUCCEEDED' and validation['research_entry'] == 'cross_strategy':
        from hashlib import sha256
        study = json.loads((directory / 'study.json').read_text(encoding='utf-8'))
        samples = {method: [row['at'] for row in result['daily']]
                   for method, result in study['methods'].items()}
        if all(result['status'] == 'COMPLETED' and samples[method]
               for method, result in study['methods'].items()):
            protocol = study['protocol']
            validation['sample_hash'] = sha256(json.dumps(dict(
                inputs=validation['input_identity'], samples=samples), sort_keys=True).encode()).hexdigest()
            validation['evaluation'] = dict(
                protocol_identity=study['protocol_identity'], protocol=protocol,
                benchmark=dict(method='equal', estimand=study['estimand']),
                capital_definition=dict(initial_capital=protocol['initial_capital'],
                                        investment=protocol['investment'],
                                        currency=study['strategies'][0]['currency'],
                                        strategy_costs='EMBEDDED_IN_NET_RETURNS'),
                windows={method: [timestamps[0], timestamps[-1]]
                         for method, timestamps in samples.items()},
                qualification=study['qualification'])
            metrics = {method + '/' + name: value
                       for method, comparison in study['inference']['comparisons'].items()
                       for name, value in comparison.items()
                       if type(value) in (int, float)}
        artifacts['study.json'] = artifact_receipt(directory / 'study.json')
    if status == 'SUCCEEDED' and 'report.json' in artifacts:
        try:
            summary = _write_financial_summary(directory, artifacts, validation['research_entry'])
        except SummaryBudgetExceeded as error:
            status = 'FAILED'
            outcome.update(state=status, error=f'{type(error).__name__}: {error}')
            validation['outcome'] = dict(outcome)
            (directory / 'status.json').write_text(json.dumps(outcome), encoding='utf-8')
            artifacts['status.json'] = artifact_receipt(directory / 'status.json')
        else:
            artifacts['financial-summary.json'] = artifact_receipt(summary)
            validation['financial_summary_reference'] = 'financial-summary.json'
    return record.finish(status=status, environment=environment, validation=validation,
                         prediction_metrics=prediction_metrics, portfolio_metrics=metrics, artifacts=artifacts)
