"""Registered CPU-only econometric research consumer."""
import json
from pathlib import Path
from time import monotonic, process_time


METHODS = {'ols', 'rolling', 'fama_macbeth', 'panel', 'event'}


def validate_inputs(inputs):
    definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    required = {'schema_version', 'method', 'qualification', 'hypotheses', 'family', 'options'}
    if not required <= set(definition) or definition['schema_version'] != 1:
        raise ValueError('versioned econometric definition required')
    if definition['method'] not in METHODS:
        raise ValueError('unsupported econometric method')
    family = definition['family']
    hypotheses = definition['hypotheses']
    if not isinstance(family, list) or not family or len(set(family)) != len(family):
        raise ValueError('complete unique hypothesis family required')
    if not isinstance(hypotheses, list) or not hypotheses or not set(hypotheses) <= set(family):
        raise ValueError('hypotheses must belong to frozen family')
    expected = {'definition', 'data', 'events', 'calendar'} if definition['method'] == 'event' else {'definition', 'data'}
    if 'audit' in inputs:
        expected.add('audit')
    if set(inputs) != expected:
        raise ValueError('declare exactly the consumed econometric inputs')
    if definition['method'] != 'event':
        from factorlab.research.financial_econometrics import EconometricDesign
        EconometricDesign(**definition['design'])
    for key in expected - {'definition'}:
        if Path(inputs[key]).suffix not in {'.parquet', '.csv'}:
            raise ValueError('econometric tables must be parquet or csv')
    return definition


def admission_bytes(inputs):
    validate_inputs(inputs)
    from pyarrow.parquet import ParquetFile
    size = 0
    for name, value in inputs.items():
        path = Path(value)
        if name == 'definition':
            continue
        if path.suffix == '.parquet':
            metadata = ParquetFile(path).metadata
            size += metadata.num_rows * max(8, metadata.num_columns) * 8
        else:
            size += path.stat().st_size * 8
    return 256 * 1024**2 + size * 24


def run_financial_econometrics(inputs, output):
    import pandas as pd
    import psutil
    from factorlab.experiments.research_batch import save
    from factorlab.research.financial_econometrics import (
        EconometricDesign, fit_ols, fit_panel, fit_fama_macbeth, rolling_ols,
    )
    from factorlab.research.financial_econometrics.contract import clean_json
    definition = validate_inputs(inputs)
    def table(name):
        path = Path(inputs[name])
        return pd.read_parquet(path) if path.suffix == '.parquet' else pd.read_csv(path)
    started, cpu = monotonic(), process_time()
    data = table('data')
    options = dict(definition['options'])
    method = definition['method']
    if method == 'event':
        from factorlab.research.financial_econometrics.events import run_event_study
        result = run_event_study(data, table('events'), table('calendar'), **options)
    else:
        design = EconometricDesign(**definition['design'])
        if method == 'fama_macbeth' and 'options' in options:
            from factorlab.metrics.robustness import RobustnessOptions
            options['options'] = RobustnessOptions(**options['options'])
        function = {'ols': fit_ols, 'rolling': rolling_ols, 'fama_macbeth': fit_fama_macbeth, 'panel': fit_panel}[method]
        result = function(data, design, **options)
    inference = definition.get('inference', 'frozen_family_test')
    if inference in {'descriptive_only', 'coefficient_path_only'}:
        def suppress(value):
            if isinstance(value, dict):
                for key in list(value):
                    if key in {'p_value', 'ci_lower', 'ci_upper', 'cusum_p_value', 'breusch_pagan_p_value'}:
                        value[key] = None
                    else:
                        suppress(value[key])
            elif isinstance(value, list):
                for item in value:
                    suppress(item)
        suppress(result)
    audit = table('audit').to_dict(orient='records') if 'audit' in inputs else None
    memory = psutil.Process().memory_info()
    study = clean_json(dict(schema_version=1, method=method,
        qualification=definition['qualification'], hypotheses=definition['hypotheses'],
        family=definition['family'], result=result, inference=inference,
        primary_coefficient=definition.get('primary_coefficient'), candidate_audit=audit,
        preparation_audit=definition.get('preparation_audit'),
        performance=dict(wall_seconds=monotonic()-started, cpu_seconds=process_time()-cpu,
            peak_working_set_bytes=getattr(memory, 'peak_wset', None), resident_bytes_after_computation=memory.rss)))
    save(Path(output) / 'definition.json', definition)
    save(Path(output) / 'study.json', study)
    return dict(entry='financial_econometrics', qualification=study['qualification'],
        method=method, hypotheses=study['hypotheses'], elapsed_seconds=study['performance']['wall_seconds'])
