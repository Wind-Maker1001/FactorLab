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


def describe(entry):
    """Project every actual registered entry, including entries added by other work."""
    if entry not in tasks.ENTRIES:
        raise ValueError('Unregistered research entry: ' + entry)
    defaults = execution_defaults(entry)
    metadata = ENTRY_METADATA.get(entry, {})
    example_parameters = ({'stage': 'freeze'} if entry == 'alpha_discovery' else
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
    inputs = {name: name + ('.parquet' if entry == 'v179_v182_ridge' else '.json')
              for name in contract['required']}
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
    if entry in {'factor_research', 'alpha_discovery', 'model_lifecycle'}:
        for stage in parameter_definitions['stage']['enum']:
            variants.append(dict(when={'stage': stage}, contract=input_contract(entry, {'stage': stage})))
    return dict(interface_version=1, entry=entry,
                financial_purpose=metadata.get('financial_purpose', PURPOSES.get(entry)),
                parameters=parameter_definitions,
                devices=[device for device in tasks.DEVICES
                         if entry not in tasks.CPU_ENTRIES or device in ('cpu', 'auto')],
                inputs=metadata.get('inputs', {name: {'formats': list(INPUT_FORMATS)}
                                             for name in contract['required']}),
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
    return dict(interface_version=1, entries=[describe(entry) for entry in tasks.ENTRIES])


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
