"""CPU-only, evidence-gated credit research consumer."""
import json
from pathlib import Path
from time import monotonic, process_time


METHODS = {'audit', 'pd', 'survival', 'ratings', 'portfolio', 'financial'}
ROLES = ('train', 'calibration', 'test')
SAMPLE_REQUIREMENTS = {f'min_{role}_{kind}' for role in ROLES
                       for kind in ('issuers', 'events', 'nonevents')}


def validate_inputs(inputs):
    from factorlab.research.credit_risk.cohort import validate_definition, instant
    definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    required = {'schema_version', 'method', 'qualification', 'as_of', 'target_event',
                'horizon_days', 'label_definition', 'cohort_id', 'data_version'}
    if not required <= set(definition):
        raise ValueError('versioned credit research definition required')
    validate_definition(definition)
    if definition['method'] not in METHODS:
        raise ValueError('unsupported credit research method')
    if definition['qualification'] not in {'CONTROLLED', 'DATA_LIMITED', 'QUALIFIED'}:
        raise ValueError('explicit credit evidence qualification required')
    method = definition['method']
    allowed = {'definition', 'data'} | ({'events', 'financials'} if method == 'audit'
                                       else {'events'} if method == 'pd' else set())
    if not {'definition', 'data'} <= set(inputs) or set(inputs) - allowed:
        raise ValueError('declare exactly the consumed credit inputs')
    for name in set(inputs) - {'definition'}:
        if Path(inputs[name]).suffix not in {'.csv', '.parquet'}:
            raise ValueError('credit tables must be parquet or csv')
    if not isinstance(definition.get('options', {}), dict):
        raise ValueError('credit options must be an object')
    if method not in {'audit', 'pd'}:
        from importlib import import_module
        from inspect import signature
        module = import_module('factorlab.research.credit_risk.' + method)
        function = getattr(module, 'analyze_' + ('financials' if method == 'financial' else method))
        options = definition.get('options', {})
        signature(function).bind(None, **options)
        if 'as_of' in options and instant(options['as_of']) != instant(definition['as_of']):
            raise ValueError('method evidence as_of must match credit definition')
        if 'horizon_days' in options and options['horizon_days'] != definition['horizon_days']:
            raise ValueError('method horizon must match credit definition')
    if method == 'pd':
        features = definition.get('features')
        if not isinstance(features, list) or not features or any(not isinstance(x, str) or not x for x in features) or len(set(features)) != len(features):
            raise ValueError('unique frozen credit features required')
        requirements = definition.get('sample_requirements', {})
        if set(requirements) != SAMPLE_REQUIREMENTS or any(type(v) is not int or v <= 0 for v in requirements.values()):
            raise ValueError('positive preregistered sample requirements for every temporal role required')
        split = definition.get('split', {})
        bounds = [instant(split[key]) for key in ('train_end', 'calibration_end', 'test_end', 'evaluation_as_of')]
        if not bounds[0] < bounds[1] < bounds[2] <= bounds[3] <= instant(definition['as_of']):
            raise ValueError('ordered temporal boundaries bounded by cohort as_of required')
        if set(features) & {'label', 'label_state', 'label_mature_at', 'event_id', 'event_group_id', 'event_code', 'duration_days', 'horizon_end', 'target_event'}:
            raise ValueError('derived outcomes cannot be credit features')
    return definition


def admission_bytes(inputs):
    validate_inputs(inputs)
    size = 0
    for name, value in inputs.items():
        path = Path(value)
        if name == 'definition':
            continue
        if path.suffix == '.parquet':
            from pyarrow.parquet import ParquetFile
            metadata = ParquetFile(path).metadata
            size += metadata.num_rows * max(8, metadata.num_columns) * 8
        else:
            size += path.stat().st_size * 8
    return 256 * 1024**2 + size * 24


def _clean(value):
    import math
    import numpy as np
    import pandas as pd
    if isinstance(value, pd.DataFrame):
        return _clean(value.to_dict(orient='records'))
    if isinstance(value, pd.Series):
        return _clean(value.to_dict())
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return _clean(value.tolist())
    if isinstance(value, np.generic):
        return _clean(value.item())
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if value is pd.NA or value is pd.NaT or isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _pd(cohort, definition):
    from factorlab.research.credit_risk.cohort import temporal_split
    frames = dict(zip(ROLES, temporal_split(cohort['rows'], definition['split'])))
    counts = {role: dict(observations=len(frame), issuers=int(frame.issuer_id.nunique()),
                        positive_rows=int((frame.label == 1).sum()),
                        events=int(frame.loc[frame.label == 1, 'event_group_id'].dropna()
                                   .loc[lambda ids: ids.astype(str).str.strip().ne('')].nunique()),
                        nonevents=int((frame.label == 0).sum()))
              for role, frame in frames.items()}
    unmet = [f'min_{role}_{kind}' for role in ROLES for kind in ('issuers', 'events', 'nonevents')
             if counts[role][kind] < definition['sample_requirements'][f'min_{role}_{kind}']]
    for index, role in enumerate(ROLES):
        for other in ROLES[index + 1:]:
            for identity in ('issuer_id', 'event_group_id', 'entity_group_id'):
                if identity in frames[role] and identity in frames[other]:
                    left = set(frames[role][identity].dropna()) - {''}
                    right = set(frames[other][identity].dropna()) - {''}
                    if left & right:
                        raise ValueError('Credit temporal roles share ' + identity)
    qualification = cohort['qualification']
    if definition['qualification'] == 'DATA_LIMITED' or qualification == 'DATA_LIMITED' or unmet:
        return dict(status='DATA_LIMITED', qualification='DATA_LIMITED', split_counts=counts,
                    unmet_sample_requirements=unmet, fit=None)
    from factorlab.research.credit_risk.models import fit_pd
    result = fit_pd(frames['train'], frames['calibration'], frames['test'],
                    features=definition['features'], model=definition.get('model', 'logistic'),
                    options=definition.get('options'),
                    calibration_method=definition.get('calibration_method', 'none'))
    from factorlab.research.credit_risk.evaluation import evaluate
    evaluation = evaluate(result['predictions'], **definition.get('evaluation', {}))
    return dict(status='COMPLETED', qualification=qualification, split_counts=counts,
                unmet_sample_requirements=[], fit=result, evaluation=evaluation)


def _other(method, data, definition):
    from importlib import import_module
    module = import_module('factorlab.research.credit_risk.' + method)
    result = getattr(module, 'analyze_' + ('financials' if method == 'financial' else method))(
        data, **definition.get('options', {}))
    qualification = ('DATA_LIMITED' if result['status'] == 'DATA_LIMITED'
                     else definition['qualification'])
    return result, qualification


def run_credit_risk(inputs, output):
    import pandas as pd
    import psutil
    from factorlab.experiments.research_batch import save
    from factorlab.research.credit_risk.cohort import build_cohort, select_financial_facts
    definition = validate_inputs(inputs)
    def table(name):
        path = Path(inputs[name])
        return (pd.read_parquet(path) if path.suffix == '.parquet' else
                pd.read_csv(path, dtype={name: 'string' for name in
                    ('issuer_id', 'instrument_id', 'cik', 'accession', 'event_id', 'event_group_id')}))
    started, cpu = monotonic(), process_time()
    data = table('data')
    method = definition['method']
    if method in {'audit', 'pd'}:
        cohort = build_cohort(data, table('events') if 'events' in inputs else None, definition)
        if definition['qualification'] == 'DATA_LIMITED':
            cohort['qualification'] = 'DATA_LIMITED'
        if method == 'audit':
            result = dict(cohort=cohort)
            if 'financials' in inputs:
                result['selected_facts'] = select_financial_facts(table('financials'), data).to_dict(orient='records')
            qualification = cohort['qualification']
        elif method == 'pd':
            result = _pd(cohort, definition)
            result['cohort'] = cohort
            qualification = result['qualification']
    else:
        result, qualification = _other(method, data, definition)
    memory = psutil.Process().memory_info()
    study = _clean(dict(schema_version=1, method=method, qualification=qualification,
        target_event=definition['target_event'], horizon_days=definition['horizon_days'],
        label_definition=definition['label_definition'], cohort_id=definition['cohort_id'],
        data_version=definition['data_version'], split=definition.get('split'), result=result,
        performance=dict(wall_seconds=monotonic()-started, cpu_seconds=process_time()-cpu,
                         peak_working_set_bytes=getattr(memory, 'peak_wset', None),
                         resident_bytes_after_computation=memory.rss)))
    save(Path(output) / 'definition.json', definition)
    save(Path(output) / 'study.json', study)
    return dict(entry='credit_risk', method=method, qualification=qualification,
                elapsed_seconds=study['performance']['wall_seconds'])
