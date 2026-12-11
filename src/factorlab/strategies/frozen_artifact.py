"""Zero-execution frozen model envelopes and historical wire-format verification."""
import ast
from collections.abc import Mapping
from datetime import datetime
from hashlib import sha256
import json
import math


FROZEN_MODEL_KIND = 'frozen_model'
LEGACY_RIDGE_KIND = 'qlib_v100_monthly_ridge'


def artifact_digest(artifact):
    """Return the canonical identity, excluding the identity field itself."""
    return sha256(json.dumps({k: v for k, v in artifact.items() if k != 'artifact_sha256'},
                             sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def extract_artifact(source, *, variable_name='MODEL_ARTIFACT'):
    """Read only a docstring, import json, and a literal json.loads assignment."""
    try:
        statements = ast.parse(source).body
    except SyntaxError as exc:
        raise ValueError('invalid syntax in model artifact module') from exc
    if (statements and isinstance(statements[0], ast.Expr)
            and isinstance(statements[0].value, ast.Constant)
            and isinstance(statements[0].value.value, str)):
        statements = statements[1:]
    if len(statements) != 2:
        raise ValueError('model artifact module must contain only import json and artifact assignment')
    imp, assignment = statements
    if (not isinstance(imp, ast.Import) or len(imp.names) != 1
            or imp.names[0].name != 'json' or imp.names[0].asname is not None):
        raise ValueError('model artifact module may only import json')
    if (not isinstance(assignment, ast.Assign) or len(assignment.targets) != 1
            or not isinstance(assignment.targets[0], ast.Name)
            or assignment.targets[0].id != variable_name
            or not isinstance(assignment.value, ast.Call)
            or not isinstance(assignment.value.func, ast.Attribute)
            or not isinstance(assignment.value.func.value, ast.Name)
            or assignment.value.func.value.id != 'json' or assignment.value.func.attr != 'loads'
            or len(assignment.value.args) != 1 or assignment.value.keywords
            or not isinstance(assignment.value.args[0], ast.Constant)
            or not isinstance(assignment.value.args[0].value, str)):
        raise ValueError('model artifact module must assign MODEL_ARTIFACT = json.loads(<str>)')
    try:
        return json.loads(assignment.value.args[0].value)
    except json.JSONDecodeError as exc:
        raise ValueError('invalid JSON payload in model artifact module') from exc


def _timestamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def validate_legacy_ridge(artifact):
    """Preserve the issued monthly-Ridge format without importing its producer."""
    if not isinstance(artifact, Mapping):
        raise ValueError('ridge artifact must be a mapping')
    if artifact.get('schema_version') != 1 or artifact.get('kind') != LEGACY_RIDGE_KIND:
        raise ValueError('unsupported ridge artifact schema/kind')
    if tuple(artifact.get('feature_names', ())) != ('momentum', 'trend', 'relative5', 'risk', 'breadth', 'market21'):
        raise ValueError('ridge artifact feature_names mismatch')
    if float(artifact.get('alpha', -1)) != 80.0:
        raise ValueError('ridge artifact alpha mismatch')
    if 'artifact_sha256' in artifact and artifact['artifact_sha256'] != artifact_digest(artifact):
        raise ValueError('ridge artifact digest mismatch')
    models = artifact.get('models')
    if not isinstance(models, Mapping):
        raise ValueError('ridge artifact models map required')
    for month, entry in models.items():
        if not isinstance(entry, Mapping) or entry.get('month') != month:
            raise ValueError(f'invalid month entry: {month}')
        effective = _timestamp(entry['effective_from_signal_date'])
        cutoff = _timestamp(entry['train_cutoff'])
        start = _timestamp(entry['train_start'])
        maturity = _timestamp(entry.get('label_maturity_date', entry['effective_from_signal_date']))
        if not start <= cutoff < maturity <= effective:
            raise ValueError(f'noncausal training window in month {month}')
        if int(entry['train_days']) < 126:
            raise ValueError(f'insufficient train_days in month {month}')
        for key in ('scaler_mean', 'scaler_scale', 'ridge_coef'):
            vector = entry.get(key)
            if not isinstance(vector, (list, tuple)) or len(vector) != 6:
                raise ValueError(f'invalid {key} length in month {month}')
            values = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in values):
                raise ValueError(f'non-finite {key} in month {month}')
            if key == 'scaler_scale' and any(value <= 0 for value in values):
                raise ValueError(f'non-positive scaler_scale in month {month}')
        if not math.isfinite(float(entry['ridge_intercept'])):
            raise ValueError(f'non-finite ridge_intercept in month {month}')
    return dict(artifact)


def validate_frozen_model(artifact):
    """Validate an opaque producer's append-only record envelope.

    Runtime parameters belong in immutable compatibility or frozen records.
    Provenance is descriptive evidence only and must not affect predictions.
    """
    if (not isinstance(artifact, dict) or artifact.get('kind') != FROZEN_MODEL_KIND
            or type(artifact.get('schema_version')) is not int or artifact['schema_version'] != 1):
        raise ValueError('unsupported frozen model schema/kind')
    if set(artifact) - {'kind', 'schema_version', 'compatibility', 'records',
                        'covered_start', 'covered_end', 'artifact_sha256', 'provenance'}:
        raise ValueError('unsupported frozen model envelope fields')
    if not isinstance(artifact.get('compatibility'), dict) or not artifact['compatibility']:
        raise ValueError('frozen model requires immutable compatibility metadata')
    if not isinstance(artifact.get('records'), dict):
        raise ValueError('frozen model requires a records mapping')
    if any(not isinstance(key, str) or not key for key in artifact['records']):
        raise ValueError('frozen model record identities must be nonempty strings')
    start, end = _timestamp(artifact['covered_start']), _timestamp(artifact['covered_end'])
    if start > end:
        raise ValueError('invalid frozen model coverage')
    if artifact.get('artifact_sha256') != artifact_digest(artifact):
        raise ValueError('frozen model digest mismatch')
    return artifact


def verify_legacy_refresh(old, new, *, direction='upgrade'):
    """Preserve issued Ridge refresh tolerances and historical metadata rules."""
    if direction not in {'upgrade', 'rollback'}:
        raise ValueError(f'unsupported compatibility direction: {direction!r}')
    old, new = validate_legacy_ridge(old), validate_legacy_ridge(new)
    for key in ('schema_version', 'kind', 'alpha', 'min_train_days', 'train_lookback_sessions',
                'label_maturity_sessions', 'feature_names', 'eligible_symbols', 'omit_sndk'):
        if old.get(key) != new.get(key):
            raise ValueError(f'incompatible Ridge artifact metadata: {key}')
    if direction == 'upgrade':
        if old.get('covered_end') and new.get('covered_end') and _timestamp(new['covered_end']) < _timestamp(old['covered_end']):
            raise ValueError('model refresh cannot shrink covered_end on upgrade')
        missing = sorted(set(old['models']) - set(new['models']))
        if missing:
            raise ValueError(f'model refresh dropped previously fitted months: {", ".join(missing[:5])}')
    for month in sorted(set(old['models']) & set(new['models'])):
        previous, following = old['models'][month], new['models'][month]
        for key in ('train_start', 'train_cutoff', 'effective_from_signal_date', 'train_days', 'train_rows'):
            if previous.get(key) != following.get(key):
                raise ValueError(f'historical month {month} changed {key}')
        for key in ('scaler_mean', 'scaler_scale', 'ridge_coef', 'ridge_intercept'):
            before, after = previous[key], following[key]
            pairs = zip(before, after) if isinstance(before, (list, tuple)) else [(before, after)]
            if not all(abs(float(a) - float(b)) <= 1e-9 + 1e-9 * abs(float(b)) for a, b in pairs):
                raise ValueError(f'historical month {month} changed {key}')


def _json_identity(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def verify_frozen_refresh(old, new, *, direction='upgrade'):
    """Keep compatibility and existing records immutable across artifact-only refresh."""
    if direction not in {'upgrade', 'rollback'}:
        raise ValueError(f'unsupported compatibility direction: {direction!r}')
    validate_frozen_model(old)
    validate_frozen_model(new)
    if _json_identity(old['compatibility']) != _json_identity(new['compatibility']):
        raise ValueError('incompatible frozen model compatibility metadata')
    if old['covered_start'] != new['covered_start']:
        raise ValueError('frozen model refresh changed covered_start')
    if direction == 'upgrade':
        if _timestamp(new['covered_end']) < _timestamp(old['covered_end']):
            raise ValueError('model refresh cannot shrink covered_end on upgrade')
        if set(old['records']) - set(new['records']):
            raise ValueError('model refresh dropped frozen records')
    for key in old['records'].keys() & new['records'].keys():
        if _json_identity(old['records'][key]) != _json_identity(new['records'][key]):
            raise ValueError('model refresh changed frozen record: ' + key)
