"""Read-only projections of registered research contracts and experiment evidence."""
import json
from pathlib import Path

from . import research_tasks as tasks
from .research_contracts import ManifestError, INPUT_FORMATS, input_contract, parameter_contract
from .research_workloads import execution_defaults


PURPOSES = {
    'gbm': 'Geometric-Brownian Monte Carlo risk simulation',
    'bootstrap': 'Historical-return bootstrap risk simulation',
    'static_grid': 'Static grid risk simulation',
    'grid_scan': 'Frozen grid-parameter account replay',
    'benchmark': 'Registered Monte Carlo reliability or scale benchmark',
    'multi_mechanism': 'Registered multi-mechanism historical and account replay',
    'factor_research': 'Qualified universe and frozen factor research',
    'alpha_discovery': 'Frozen Alpha screening, testing and account evaluation',
    'strategy_replay': 'Independent historical strategy account replay',
    'tier2_mc': 'Conditional strategy risk simulation',
    'v179_v182_ridge': 'Pinned monthly Ridge training and strategy-package research',
    'stationary_bootstrap': 'Historical stationary-bootstrap uncertainty estimation',
    'overfitting': 'Declared-search overfitting diagnostics',
    'permutation_replay': 'Permutation-null account replay',
    'regime_optimization': 'Regime-conditional account allocation optimization',
    'parameter_robustness': 'Frozen parameter-surface robustness analysis',
    'strategy_stress': 'Declared-scenario strategy account stress research',
    'model_benchmark': 'Frozen-panel model benchmark arm',
    'model_lifecycle': 'Explicit model training, inference and receipt fusion',
}


ENTRY_METADATA = {
    'fixed_income': dict(
        financial_purpose='Scheduled bullet-bond cashflows, curve scenarios and fixed-income data qualification',
        inputs={'definition': {'formats': ['.json'], 'schema_version': 1,
            'required_fields': ['schema_version', 'qualification', 'settlement', 'scenarios', 'data_identity', 'limitations']},
            'data': {'formats': ['.json']}},
        evidence_limits=['Scheduled cashflows are not actual receipts; curve scenarios are not realized returns',
                         'CONTROLLED numerical cases do not replace market research',
                         'Market provenance adapter pending; incomplete market data remains DATA_LIMITED',
                         'Single currency only; no embedded options, irregular coupons, default or ex-coupon contracts'],
        result_types=['fixed_income_scenario', 'fixed_income_data_audit'],
        required_outputs=['definition.json', 'study.json']),
    'strategy_package_replay': dict(
        financial_purpose='Trusted V2 StrategyPackage causal historical account replay (US/China daily cash equity and bounded USD-M)',
        inputs={'definition': {'formats': ['.json'], 'schema_version': 1,
                               'required_fields': ['schema_version', 'package_id', 'market', 'symbols',
                                                   'account', 'execution', 'data', 'evaluation', 'output_level']},
                'bars': {'formats': ['.parquet', '.json']},
                'calendar': {'formats': ['.json']},
                'securities': {'formats': ['.parquet', '.json']},
                'fees': {'formats': ['.json']},
                'actions': {'formats': ['.json']}},
        additional_inputs='Daily cash equity also accepts benchmark, reference_observations, prediction_definition and prediction_receipt_<id> files; bounded USD-M mode uses definition and events (.json) only, requires evaluation.benchmark=cash (zero return, NAV=1), rejects historical=True warmup events before execution, and requires quote coverage on every UTC calendar day in its evaluation span. Strategy packages resolve locally from FACTORLAB_RESEARCH_STRATEGY_ROOT and are never uploaded.',
        evidence_limits=['Research evidence is not production trading authorization or formal admission',
                         'Unsupported decision kinds, schedules or execution contracts fail explicitly',
                         'Synthetic fixtures and historical prediction reuse are never independent prospective evidence'],
        result_types=['strategy_package_replay_study', 'portfolio_evaluation'],
        required_outputs=['definition.json', 'study.json']),
    'credit_risk': dict(
        financial_purpose='Point-in-time issuer credit cohorts, PD, survival, ratings and portfolio research',
        inputs={'definition': {'formats': ['.json'], 'schema_version': 1,
                               'required_fields': ['schema_version', 'method', 'qualification', 'as_of',
                                                   'target_event', 'horizon_days', 'label_definition',
                                                   'cohort_id', 'data_version']},
                'data': {'formats': ['.csv', '.parquet']}},
        additional_inputs='Audit accepts optional events and financials; PD accepts optional events and requires frozen temporal split and evidenced features; other methods declare their consumed tables',
        evidence_limits=['Definition qualification cannot override cohort evidence gates',
                         'DATA_LIMITED cohorts do not fit PD models',
                         'Credit prediction is not trading or lending authorization'],
        result_types=['credit_risk_study'], required_outputs=['definition.json', 'study.json']),
    'financial_econometrics': dict(
        financial_purpose='Time-series, Fama–MacBeth, panel and announcement-event econometric research',
        inputs={'definition': {'formats': ['.json'], 'schema_version': 1},
                'data': {'formats': ['.csv', '.parquet']}},
        additional_inputs='Event studies require events and calendar tables; optional candidate audit table',
        evidence_limits=['Historical association is not causal or executable net-return evidence',
                         'Data qualification and inference suppression remain binding'],
        result_types=['econometric_study'], required_outputs=['definition.json', 'study.json']),
    'cross_strategy': dict(
        financial_purpose='Fixed-return cross-strategy allocation and capital-risk comparison',
        inputs={'definition': {'formats': ['.json'], 'schema_version': 1,
                               'required_fields': ['schema_version', 'qualification', 'protocol', 'timestamp_semantics']},
                'data': {'formats': ['.json'], 'schema_version': 1,
                         'required_fields': ['schema_version', 'strategies', 'observations']}},
        evidence_limits=['Fixed-return replay is not closed-loop strategy re-execution',
                         'Explicit available_at and matching currency/calendar/return period required'],
        result_types=['allocation_study', 'paired_statistics'],
        required_outputs=['definition.json', 'study.json']),
    'model_drift': dict(
        financial_purpose='Pinned-model drift monitoring and maintenance research',
        inputs={'definition': {'formats': ['.json'], 'schema_version': 1,
                               'required_fields': ['schema_version', 'qualification', 'protocol', 'as_of',
                                                   'feature_id', 'data_id', 'train_start', 'train_end',
                                                   'expected_assets', 'mode']},
                'data': {'formats': ['.json'], 'schema_version': 1}},
        evidence_limits=['Monitoring does not authorize automatic model replacement or trading'],
        result_types=['drift_study'], required_outputs=['definition.json', 'study.json']),
    'market_economics': dict(
        financial_purpose='Prefunded fixed-exposure funding-carry economics scenarios',
        inputs={'definition': {'formats': ['.json']}},
        additional_inputs='Explicit frozen-version marker and selected symbol partitions as required by definition',
        evidence_limits=['DATA_LIMITED', 'No historical actual net-return claim', 'No cross-account transfers'],
        result_types=['economics_study'], required_outputs=['definition.json', 'study.json']),
}


def input_formats(entry, parameters, names):
    """Actual adapter payload formats, distinct from the upload allowlist."""
    formats = {name: {'formats': ['.json']} for name in names}
    if entry == 'v179_v182_ridge':
        return {name: {'formats': ['.parquet']} for name in names}
    if 'data' in formats:
        if entry == 'grid_scan':
            formats['data'] = {'formats': ['.npy'], 'payload': 'float64 path-by-observation matrix'}
        elif entry in {'multi_mechanism', 'strategy_replay', 'tier2_mc',
                       'stationary_bootstrap', 'permutation_replay'}:
            formats['data'] = {'formats': ['.npz'], 'payload': 'Named numeric arrays; object arrays prohibited'}
        elif entry in {'financial_econometrics', 'credit_risk'}:
            formats['data'] = {'formats': ['.csv', '.parquet']}
        elif entry == 'overfitting':
            formats['data'] = {'formats': ['.csv', '.parquet'], 'payload': 'Date-indexed candidate return table'}
        elif entry == 'model_lifecycle':
            formats['data'] = {'formats': ['.parquet']}
        elif entry in {'factor_research', 'alpha_discovery'}:
            formats['data'].update(filename='qualification_manifest.json',
                                   additional_artifacts=['Explicit symbol bars_1h.parquet and funding.parquet',
                                                         'Explicit current_rules.json when present'])
        elif entry == 'regime_optimization':
            formats['data'].update(filename='versions/<data_version>.json',
                                   additional_artifacts=['Every selected-symbol frozen Parquet partition'])
        elif entry == 'model_benchmark':
            formats['data'].update(filename='manifest.json', additional_artifacts=[
                'Explicit train/valid/test CSV and NPZ matrices, or standard panel.parquet'])
    if entry == 'strategy_package_replay':
        for name in ('bars', 'securities', 'benchmark'):
            if name in formats:
                formats[name] = {'formats': ['.parquet', '.json']}
        if 'events' in formats:
            formats['events'] = {'formats': ['.json']}
    if entry == 'bootstrap':
        formats['returns'] = {'formats': ['.npz'], 'payload': 'returns numeric matrix'}
    if 'checkpoint' in formats:
        formats['checkpoint'] = {'formats': ['.npz'], 'payload': 'Trusted declared model checkpoint'}
    if entry == 'strategy_stress':
        formats['definition']['additional_artifacts'] = [
            'Strategy-specific JSON definitions, NPZ market arrays and Parquet bars/weights/funding; explicitly bound by definition']
    return formats


def describe(entry):
    """Project every actual registered entry, including entries added by other work."""
    from .workload_registry import installed_workloads
    workload = installed_workloads().get(entry)
    if workload is not None:
        return dict(workload.description, interface_version=1, entry=entry,
                    parameters={name: dict(default=workload.defaults.get(name),
                                           has_default=name in workload.defaults)
                                for name in sorted(workload.parameters)},
                    devices=[*workload.devices, 'auto'],
                    input_contract=workload.input_contract(dict(workload.defaults)),
                    worker_requirements=list(workload.requirements),
                    public_extras=list(workload.public_extras),
                    comparison_capability=workload.comparison_capability)
    if entry not in tasks.ENTRIES:
        raise ValueError('Unregistered research entry: ' + entry)
    defaults = execution_defaults(entry)
    metadata = ENTRY_METADATA.get(entry, {})
    example_parameters = ({'stage': 'freeze', 'source_names': ['factorlab/research/alpha_discovery.py']} if entry == 'alpha_discovery' else
                          {'stage': 'history'} if entry == 'multi_mechanism' else
                          {'stage': 'train'} if entry == 'model_lifecycle' else
                          {'benchmark': tasks.BENCHMARKS[0]} if entry == 'benchmark' else
                          {'target_month': '2026-01', 'generated_at': '2026-01-01T00:00:00+00:00'}
                          if entry == 'v179_v182_ridge' else {})
    contract = input_contract(entry, defaults | example_parameters)
    if entry == 'v179_v182_ridge':
        from factorlab.experiments.ridge_workloads import RIDGE_INPUTS
        contract = dict(required=sorted(RIDGE_INPUTS), allowed=sorted(RIDGE_INPUTS))
    required_outputs = metadata.get('required_outputs', ['report.json'])
    if entry == 'model_benchmark':
        from factorlab.experiments.model_benchmark_workloads import output_files
        required_outputs = sorted(output_files(defaults | example_parameters))
    formats = input_formats(entry, defaults | example_parameters, contract['required'])
    inputs = {name: name + formats[name]['formats'][0] for name in contract['required']}
    if entry in {'factor_research', 'alpha_discovery'}:
        inputs['data'] = 'qualification_manifest.json'
    if entry == 'model_benchmark':
        inputs['data'] = 'manifest.json'
    if entry == 'regime_optimization':
        inputs['data'] = 'versions/REPLACE_WITH_DATA_VERSION.json'
    if entry == 'strategy_package_replay':
        inputs = dict(definition='definition.json', bars='bars.parquet', calendar='calendar.json',
                      securities='securities.parquet', fees='fees.json', actions='actions.json',
                      benchmark='benchmark.parquet')
    example = dict(id='research', entry=entry, parameters=example_parameters,
                   inputs=inputs, device='cpu', memory_budget_mb=2048,
                   gpu_memory_limit_mb=None, timeout_seconds=300, outputs=required_outputs)
    if entry in PURPOSES or entry in ENTRY_METADATA:
        tasks.validate_manifest(dict(schema_version=1, commit='a' * 40,
                                     timeout_seconds=600, budget_cu=0, tasks=[example]))
    parameter_definitions = {name: dict(parameter_contract(entry, name),
                                       default=defaults.get(name), has_default=name in defaults)
                             for name in sorted(tasks.PARAMETERS[entry])}
    if 'benchmark' in parameter_definitions:
        parameter_definitions['benchmark'].update(type='string', enum=list(tasks.BENCHMARKS), required=True)
    variants = []
    if entry == 'strategy_package_replay':
        cash_required = ['definition', 'bars', 'calendar', 'securities', 'fees', 'actions']
        cash_allowed = cash_required + ['benchmark', 'reference_observations', 'prediction_definition']
        variants.append(dict(when={'market': ['us_equity', 'china_ashare']},
                             contract=dict(required=cash_required, allowed=cash_allowed,
                                           additional_pattern=r'prediction_receipt_[a-zA-Z0-9_]+'),
                             inputs=input_formats(entry, {}, cash_required)))
        variants.append(dict(when={'market': 'binance_usdm'},
                             contract=dict(required=['definition', 'events'], allowed=['definition', 'events'],
                                           evaluation_benchmark='cash', historical_observations=False,
                                           valuation_calendar='UTC_DAILY_CONTIGUOUS'),
                             inputs=input_formats(entry, {}, ['definition', 'events'])))
    if entry in {'factor_research', 'alpha_discovery', 'model_lifecycle'}:
        for stage in parameter_definitions['stage']['enum']:
            stage_contract = input_contract(entry, {'stage': stage})
            variants.append(dict(when={'stage': stage}, contract=stage_contract,
                                 inputs=input_formats(entry, {'stage': stage}, stage_contract['required'])))
    return dict(interface_version=1, entry=entry,
                financial_purpose=metadata.get('financial_purpose', PURPOSES.get(entry)),
                parameters=parameter_definitions,
                devices=[device for device in tasks.DEVICES
                         if entry not in tasks.CPU_ENTRIES or device in ('cpu', 'auto')],
                inputs={name: dict(formats.get(name, {}), **details)
                        for name, details in metadata.get('inputs', formats).items()},
                input_contract=contract, conditional_input_contracts=variants,
                additional_inputs=metadata.get('additional_inputs'),
                supported_upload_formats=list(INPUT_FORMATS),
                resource_fields=dict(memory_budget_mb={'type': 'integer', 'exclusive_minimum': 0},
                                     gpu_memory_limit_mb={'type': ['integer', 'null'], 'exclusive_minimum': 0},
                                     timeout_seconds={'type': 'number', 'exclusive_minimum': 0}),
                result_types=metadata.get('result_types', ['registered_report', 'declared_artifacts']),
                required_outputs=required_outputs,
                output_retention=dict(parameter='output_level' if 'output_level' in parameter_definitions else None,
                                      levels=parameter_definitions.get('output_level', {}).get('enum'),
                                      policy='Existing workload output policy; declared outputs are not an audit certificate'),
                evidence_limits=metadata.get('evidence_limits', ['Research evidence is not production trading authorization',
                                                                 'Source qualification and missingness remain unchanged']),
                minimal_configuration=dict(task=example, validation='MANIFEST_STRUCTURE_ONLY',
                                           input_paths='PLACEHOLDERS_REPLACE_WITH_FORMAL_INPUT_ARTIFACTS'),
                metadata_status='DECLARED' if entry in PURPOSES or metadata else 'NOT_DECLARED')


def capabilities():
    from .workload_registry import installed_workloads
    return dict(interface_version=1,
                entries=[describe(entry) for entry in (*tasks.ENTRIES, *installed_workloads())])


def validate_report(path):
    """Validate the existing formal manifest and return actionable input diagnostics."""
    path = Path(path).resolve()
    try:
        manifest = tasks.load_manifest(path)
    except ManifestError as error:
        return dict(interface_version=1, valid=False, diagnostics=[error.to_dict()])
    except json.JSONDecodeError as error:
        return dict(interface_version=1, valid=False, diagnostics=[dict(
            code='INVALID_JSON', path='', message=error.msg,
            context=dict(line=error.lineno, column=error.colno))])
    except OSError as error:
        return dict(interface_version=1, valid=False, diagnostics=[dict(
            code='INPUT_IO', path='', message=str(error), context={'file': str(path)})])
    return dict(interface_version=1, valid=True, diagnostics=[], task_count=len(manifest['tasks']),
                manifest=manifest, reproduction_command=['factorlab-research', 'local', '--manifest', str(path)])


def _financial_summary(run, max_bytes=262144):
    compact = run['validation'].get('financial_summary_reference')
    if compact:
        from hashlib import sha256
        receipt = run['artifacts'].get(compact)
        if compact != 'financial-summary.json' or not receipt:
            raise ValueError('Invalid financial summary reference')
        path = Path(run['validation']['results_directory']) / compact
        if Path(receipt['path']) != path:
            raise ValueError('Financial summary path identity mismatch')
        with path.open('rb') as stream:
            content = stream.read(max_bytes + 1)
        if len(content) > max_bytes:
            return dict(reference=str(path), status='EXCEEDS_SUMMARY_BYTE_LIMIT', max_bytes=max_bytes)
        if sha256(content).hexdigest() != receipt['sha256']:
            raise ValueError('Financial summary checksum mismatch')
        value = json.loads(content)
        if value['schema_version'] != 1 or value['details'] != {
                name: {key: run['artifacts'][name][key] for key in ('sha256', 'size')
                       if key in run['artifacts'][name]}
                for name in ('report.json', 'study.json') if name in run['artifacts']}:
            raise ValueError('Financial detail receipt identity mismatch')
        result = dict(reference=str(path), status='VERIFIED_SUMMARY',
                      summary=value['projections']['report.json'],
                      detail_verification='NOT_VERIFIED', details=value['details'])
        if 'study.json' in value['projections']:
            result['study'] = dict(status='VERIFIED_SUMMARY',
                                   summary=value['projections']['study.json'])
        return result
    reference = run['validation'].get('financial_result_reference')
    directory = run['validation'].get('results_directory')
    if not reference or not directory:
        return None
    if reference not in ('report.json', 'study.json'):
        return dict(reference=reference, status='ARTIFACT_REFERENCE_ONLY')
    path = Path(directory) / reference
    if not path.is_file():
        return dict(reference=str(path), status='UNAVAILABLE')
    with path.open('rb') as stream:
        content = stream.read(max_bytes + 1)
    if len(content) > max_bytes:
        return dict(reference=str(path), status='EXCEEDS_SUMMARY_BYTE_LIMIT', max_bytes=max_bytes)
    value = json.loads(content)
    # Only known summary fields: no generic recursive traversal of account data.
    fields = ('status', 'state', 'qualification', 'financial_status', 'entry', 'mode',
              'metrics', 'summary', 'statistics', 'inference', 'paired_statistics',
              'comparisons', 'limitations', 'reason', 'reasons', 'financial_result',
              'net_return', 'total_return', 'sharpe', 'maximum_drawdown')
    report = dict(reference=str(path), status='READ',
                  summary={key: value[key] for key in fields if key in value})
    if reference == 'report.json' and run['validation'].get('research_entry') in {
            'cross_strategy', 'model_drift', 'market_economics', 'strategy_package_replay'}:
        study_path = Path(directory) / 'study.json'
        if study_path.is_file():
            report['study'] = _study_summary(study_path, max_bytes)
    return report


def _study_summary(path, max_bytes):
    if path.stat().st_size > max_bytes:
        return dict(reference=str(path), status='EXCEEDS_SUMMARY_BYTE_LIMIT', max_bytes=max_bytes)
    with path.open('rb') as stream:
        content = stream.read(max_bytes + 1)
    if len(content) > max_bytes:
        return dict(reference=str(path), status='EXCEEDS_SUMMARY_BYTE_LIMIT', max_bytes=max_bytes)
    value = json.loads(content)
    fields = ('schema', 'status', 'qualification', 'estimand', 'protocol_identity',
              'methods', 'inference', 'statistics', 'summary', 'result', 'results',
              'limitations', 'data_limitations', 'reason', 'reasons', 'mode', 'as_of',
              'automatic_actions', 'historical_actual_net_return', 'study',
              'package_id', 'final_nav', 'sessions', 'trades', 'rejections', 'orders',
              'metrics', 'evidence', 'execution_scope')
    return dict(reference=str(path), status='READ',
                summary={key: value[key] for key in fields if key in value})


def result_summary(tracker, run_id, *, record=None):
    """Return compact pinned metadata and a bounded known-summary projection."""
    if record is None:
        record = tracker.get_run(run_id)
    definition = tracker.get_experiment(record['experiment_id'])['payload']
    run = record['payload']['run']
    parameters = {key: value for key, value in definition['parameters'].items()
                  if key != 'definition_sources'}
    if 'definition_sources' in definition['parameters']:
        parameters['definition_sources_reference'] = str(tracker.root / 'experiments' / (record['experiment_id'] + '.json'))
    return dict(run_id=record['id'], experiment_id=record['experiment_id'],
                research_entry=run['validation'].get('research_entry'),
                model=definition['model'], parameters=parameters,
                financial_results=_financial_summary(run),
                status=run['status'], test_status=run['test_status'],
                evidence_qualification=run['qualification'],
                financial_qualification=definition['walk_forward'],
                code=run['code'], dataset=definition['dataset'],
                windows=definition['windows'], label=definition['label'], costs=definition['costs'],
                prediction_metrics=run['prediction_metrics'], portfolio_metrics=run['portfolio_metrics'],
                validation=run['validation'], artifacts=run['artifacts'],
                reproduction_command=run['command'])
