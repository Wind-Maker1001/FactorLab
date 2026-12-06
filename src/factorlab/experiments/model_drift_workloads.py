"""Portable, explicitly qualified model-drift research inputs."""
import json
from pathlib import Path

import pandas as pd


def _read(path):
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON field: ' + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON: ' + value)))


def validate_inputs(inputs):
    if set(inputs) != {'definition', 'data'} or any(Path(p).suffix.lower() != '.json' for p in inputs.values()):
        raise ValueError('Model drift requires exactly definition and data JSON inputs')
    definition, data = _read(inputs['definition']), _read(inputs['data'])
    required = {'schema_version', 'qualification', 'protocol', 'as_of', 'feature_id', 'data_id',
                'train_start', 'train_end', 'expected_assets', 'mode'}
    if not isinstance(definition, dict) or not required <= set(definition):
        raise ValueError('Complete model-drift definition required')
    if type(definition['schema_version']) is not int or definition['schema_version'] != 1:
        raise ValueError('Unsupported model-drift definition schema')
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('Unsupported model-drift data schema')
    for key in ('qualification', 'feature_id', 'data_id'):
        if not isinstance(definition[key], str) or not definition[key].strip():
            raise ValueError('Explicit model-drift identity required: ' + key)
    if definition['mode'] not in {'diagnostic', 'controlled', 'warning'} or not isinstance(definition['protocol'], dict):
        raise ValueError('Registered model-drift mode and protocol required')
    cutoff = pd.Timestamp(definition['as_of'])
    if pd.isna(cutoff) or cutoff.tzinfo is None:
        raise ValueError('Timezone-aware diagnostic as_of required')
    start, end = (pd.Timestamp(definition[key]) for key in ('train_start', 'train_end'))
    if any(pd.isna(value) or value.tzinfo is not None or value != value.normalize() for value in (start, end)):
        raise ValueError('Normalized training session dates required')
    if start > end or end.date() > cutoff.date():
        raise ValueError('Training window follows diagnostic cutoff')
    assets = definition['expected_assets']
    if (not isinstance(assets, list) or not assets or any(not isinstance(a, str) or not a.strip() for a in assets)
            or len(set(assets)) != len(assets)):
        raise ValueError('Unique expected security identities required')
    protocol = definition['protocol']
    for key in ('bootstrap_paths', 'bootstrap_repetitions', 'repetitions', 'days', 'assets', 'features'):
        if key in protocol and (type(protocol[key]) is not int or protocol[key] < 1):
            raise ValueError('Positive integer protocol field required: ' + key)
    return definition, data


def admission_bytes(inputs):
    definition, _ = validate_inputs(inputs)
    protocol = definition['protocol']
    source = sum(Path(path).stat().st_size for path in inputs.values())
    synthetic = protocol.get('synthetic', protocol) if definition['mode'] == 'controlled' else {}
    for key in ('train_days', 'observation_days', 'assets', 'replications'):
        if key in synthetic and (type(synthetic[key]) is not int or synthetic[key] < 1):
            raise ValueError('Positive integer synthetic field required: ' + key)
    days = max(protocol.get('days', 252),
               synthetic.get('train_days', 80) + synthetic.get('observation_days', 80))
    assets = max(len(definition['expected_assets']), protocol.get('assets', 1), synthetic.get('assets', 1))
    features = max(protocol.get('features', 1), 2 if synthetic else 1)
    retained = synthetic.get('replications', 30) * synthetic.get('observation_days', 80) * 9 * 4096 if synthetic else 0
    paths = protocol.get('bootstrap_paths', protocol.get('bootstrap_repetitions', 2000))
    # Parsed JSON, panel/rolling copies and synchronized resampling workspace.
    return 256 * 1024**2 + source * 32 + retained + days * assets * features * 8 * 16 + days * min(paths, 128) * 8 * 8


def run_model_drift(inputs, output):
    from factorlab.experiments.research_batch import save
    from factorlab.research.model_drift.study import run_study
    definition, data = validate_inputs(inputs)
    study = run_study(definition, data)
    if not isinstance(study, dict):
        raise ValueError('Model drift study must return an evidence mapping')
    json.dumps(study, allow_nan=False)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    save(output / 'definition.json', definition)
    save(output / 'study.json', study)
    return dict(entry='model_drift', qualification=definition['qualification'],
                mode=definition['mode'], as_of=definition['as_of'], automatic_actions=False)
