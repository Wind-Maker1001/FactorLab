"""Immutable observation contracts and actual information-time qualification."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from factorlab.dataset.identity import json_hash
from factorlab.models.receipts import utc

SCHEMA = 'FACTORLAB_PROSPECTIVE_CONTRACT_V1'
IDENTITIES = ('research_id', 'strategy_id', 'model_id', 'artifact_id', 'feature_id',
              'parameter_id', 'preprocessor_id')
RULES = ('missing', 'failure', 'exit', 'termination', 'revision')


def validate_contract(contract):
    """Validate a complete frozen specification without inventing defaults."""
    if contract['schema'] != SCHEMA:
        raise ValueError('Unknown prospective contract schema')
    for name in (*IDENTITIES, 'protocol_id', 'version'):
        if not isinstance(contract[name], str) or not contract[name].strip():
            raise ValueError('Explicit contract identity required: ' + name)
    freeze = utc(contract['frozen_at'])
    activation = utc(contract['activated_at'])
    if activation < freeze:
        raise ValueError('Activation precedes freeze')
    if not activation < utc(contract['observation_end']):
        raise ValueError('Observation end must follow activation')
    if utc(contract['model_valid_until']) < activation:
        raise ValueError('Model expired before activation')
    if utc(contract['prediction_valid_until']) > utc(contract['model_valid_until']):
        raise ValueError('Prediction validity extends model validity')
    for name in ('data_sources', 'universe', 'benchmarks'):
        if not contract[name]:
            raise ValueError('Explicit nonempty contract field required: ' + name)
    if len(set(contract['universe'])) != len(contract['universe']):
        raise ValueError('Duplicate universe member')
    for source in contract['data_sources']:
        if not all(source[key] for key in ('source_id', 'version', 'availability_rule')):
            raise ValueError('Versioned source and availability rule required')
    for name in ('capital', 'execution', 'label_maturity', 'evaluation'):
        if not isinstance(contract[name], dict) or not contract[name]:
            raise ValueError('Explicit contract specification required: ' + name)
    evaluation = contract['evaluation']
    if evaluation['minimum_observations'] < 1 or not evaluation['window'] or not evaluation['endpoints']:
        raise ValueError('Frozen evaluation window, endpoints and minimum required')
    if evaluation['mode'] == 'DESCRIPTIVE_ONLY':
        if evaluation['test_family'] is not None:
            raise ValueError('Descriptive observation cannot introduce a formal test family')
    elif evaluation['mode'] == 'FORMAL':
        if not evaluation['test_family']:
            raise ValueError('Formal observation requires frozen test family')
    else:
        raise ValueError('Unknown evaluation mode')
    if any(not contract['rules'][name] for name in RULES):
        raise ValueError('Explicit missing/failure/exit/termination/revision rules required')
    return contract


def load_contract(path):
    """Load and validate the exact versioned contract payload."""
    return validate_contract(json.loads(Path(path).read_text(encoding='utf-8')))


def save_contract(path, contract):
    """Publish once; identical repetitions are idempotent, changes need a new path."""
    validate_contract(contract)
    payload = json.dumps(contract, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if load_contract(path) != contract:
                raise ValueError('Frozen observation contract cannot be overwritten')
    finally:
        os.unlink(temporary)
    return json_hash(contract)


def qualify_evidence(contract, evidence):
    """Classify actual clocks separately from historical replay and natural acquisition.

    Receipt authenticity and content bindings are checked by their owning handlers;
    this function evaluates the explicitly supplied information-time evidence.
    """
    validate_contract(contract)
    kind = evidence['kind']
    if kind in ('RETROSPECTIVE', 'FROZEN_HISTORICAL_REPLAY'):
        return dict(classification=kind, independent=False, reasons=['HISTORICAL_EVIDENCE'])
    if kind != 'NATURAL_INCREMENT':
        raise ValueError('Unknown evidence kind')
    reasons = []
    times = {}
    for name in ('source_available_at', 'generated_at', 'published_at', 'decision_at', 'entry_at'):
        value = evidence.get(name)
        if value is None:
            reasons.append('MISSING_' + name.upper())
        else:
            times[name] = utc(value)
    for name in IDENTITIES:
        if evidence.get(name) != contract[name]:
            reasons.append('IDENTITY_MISMATCH_' + name.upper())
    if len(times) == 5:
        source, generated, published, decision, entry = (times[n] for n in
            ('source_available_at', 'generated_at', 'published_at', 'decision_at', 'entry_at'))
        if not source <= generated <= published <= decision < entry:
            reasons.append('INFORMATION_TIME_ORDER_VIOLATION')
        if not utc(contract['activated_at']) <= decision < utc(contract['observation_end']):
            reasons.append('OUTSIDE_OBSERVATION_WINDOW')
        if generated < utc(contract['frozen_at']) or published < utc(contract['activated_at']):
            reasons.append('PREDICTION_PRECEDES_FROZEN_ACTIVATION')
        if entry >= min(utc(contract['model_valid_until']), utc(contract['prediction_valid_until'])):
            reasons.append('OUTSIDE_FROZEN_VALIDITY')
    return dict(classification='INDEPENDENT_PROSPECTIVE' if not reasons else kind,
                independent=not reasons, reasons=reasons)
