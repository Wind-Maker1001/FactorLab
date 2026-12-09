"""Explicit input closure for fixed-return cross-strategy allocation research."""
import json
import math
from pathlib import Path

import pandas as pd


PROTOCOL_FIELDS = {'methods', 'lookback', 'rebalance_every', 'initial_capital', 'investment',
                   'max_weight', 'transfer_cost_bps', 'periods_per_year', 'bootstrap_paths',
                   'mean_block_length', 'seed', 'risk_budget', 'cvar_beta', 'qualification'}
METHODS = ('equal', 'minimum_variance', 'risk_parity', 'hrp', 'cvar')


def _json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON field: ' + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=pairs)


def validate_inputs(inputs):
    """Validate the portable data contract without importing the allocation engine."""
    if set(inputs) != {'definition', 'data'}:
        raise ValueError('Cross-strategy requires exactly definition and data')
    if any(Path(path).suffix.lower() != '.json' for path in inputs.values()):
        raise ValueError('Cross-strategy inputs must be JSON')
    definition, data = _json(inputs['definition']), _json(inputs['data'])
    if (set(definition) != {'schema_version', 'qualification', 'protocol', 'timestamp_semantics'}
            or type(definition['schema_version']) is not int or definition['schema_version'] != 1
            or definition['timestamp_semantics'] != 'INTERVAL_START'):
        raise ValueError('Cross-strategy requires schema 1 and INTERVAL_START timestamps')
    qualification = definition['qualification']
    if not isinstance(qualification, str) or not qualification.strip():
        raise ValueError('Explicit evidence qualification required')
    protocol = definition['protocol']
    if not isinstance(protocol, dict) or set(protocol) - PROTOCOL_FIELDS:
        raise ValueError('Unsupported allocation protocol fields')
    if protocol.get('qualification', qualification) != qualification:
        raise ValueError('Definition and protocol qualification differ')
    methods = protocol.get('methods', list(METHODS))
    if (not isinstance(methods, list) or not methods or any(not isinstance(m, str) for m in methods)
            or len(set(methods)) != len(methods) or 'equal' not in methods
            or set(methods) - {*METHODS, 'risk_budgeting'}):
        raise ValueError('Unique registered allocation methods including equal required')
    for name in ('lookback', 'rebalance_every', 'periods_per_year', 'bootstrap_paths'):
        value = protocol.get(name, 2)
        if type(value) is not int or value < 2:
            raise ValueError(name + ' must be an integer >= 2')
    for name in ('initial_capital', 'investment', 'max_weight', 'transfer_cost_bps',
                 'mean_block_length', 'cvar_beta'):
        value = protocol.get(name, {'transfer_cost_bps': 0, 'cvar_beta': .95}.get(name, 1))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(name + ' must be finite numeric')
        if ((name in {'initial_capital', 'investment', 'max_weight'} and value <= 0)
                or (name in {'investment', 'max_weight'} and value > 1)
                or (name == 'transfer_cost_bps' and not 0 <= value < 10000)
                or (name == 'mean_block_length' and value < 1)
                or (name == 'cvar_beta' and not 0 < value < 1)):
            raise ValueError('Invalid allocation protocol ' + name)
    seed = protocol.get('seed', 2102)
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('Seed must be uint32')
    if (set(data) != {'schema_version', 'strategies', 'observations'}
            or type(data['schema_version']) is not int or data['schema_version'] != 1):
        raise ValueError('Unsupported cross-strategy data schema')
    strategies = data['strategies']
    if not isinstance(strategies, list) or not strategies:
        raise ValueError('Declared strategies required')
    fields = {'strategy_id', 'version', 'account_id', 'currency', 'calendar', 'return_period', 'evidence_status'}
    labels, cohort = [], set()
    for strategy in strategies:
        if (not isinstance(strategy, dict) or set(strategy) != fields
                or any(not isinstance(value, str) or not value.strip() for value in strategy.values())
                or any('@' in strategy[key] for key in ('strategy_id', 'version'))):
            raise ValueError('Complete unambiguous strategy metadata required')
        labels.append(strategy['strategy_id'] + '@' + strategy['version'])
        cohort.add(tuple(strategy[key] for key in ('currency', 'calendar', 'return_period')))
    if len(set(labels)) != len(labels) or len(cohort) != 1:
        raise ValueError('Unique strategy labels and matching currency, calendar, return period required')
    if ('SYNTHETIC' not in qualification.upper()
            and any('SYNTHETIC' in strategy['evidence_status'].upper() for strategy in strategies)):
        raise ValueError('Synthetic strategy evidence requires synthetic qualification')
    budget = protocol.get('risk_budget', [])
    if (not isinstance(budget, list) or (budget and len(budget) != len(labels))
            or any(isinstance(x, bool) or not isinstance(x, (int, float))
                   or not math.isfinite(x) or x <= 0 for x in budget)):
        raise ValueError('Positive risk budgets must match strategy labels')
    observations = data['observations']
    if not isinstance(observations, list) or not observations:
        raise ValueError('Explicit observations required')
    expected = {'timestamp', 'available_at', *labels}
    timestamps, releases, values = [], [], []
    for row in observations:
        if not isinstance(row, dict) or set(row) != expected:
            raise ValueError('Observation labels must exactly match declared strategies; use null for missing')
        if any(not isinstance(row[key], str) or not row[key].strip() for key in ('timestamp', 'available_at')):
            raise ValueError('Explicit timestamp and available_at required')
        timestamp, release = pd.Timestamp(row['timestamp']), pd.Timestamp(row['available_at'])
        if timestamp.tzinfo is None or release.tzinfo is None or pd.isna(timestamp) or pd.isna(release):
            raise ValueError('Timezone-aware timestamps required')
        timestamp, release = timestamp.tz_convert('UTC'), release.tz_convert('UTC')
        if release < timestamp:
            raise ValueError('Interval return cannot be available before its start')
        if timestamps and timestamp <= timestamps[-1]:
            raise ValueError('Observation timestamps must be strictly increasing')
        vector = [row[label] for label in labels]
        if any(value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or value < -1) for value in vector):
            raise ValueError('Net returns must be finite >= -1 or explicit null')
        timestamps.append(timestamp)
        releases.append(release)
        values.append(vector)
    returns = pd.DataFrame(values, index=pd.DatetimeIndex(timestamps), columns=labels, dtype=float)
    available_at = pd.Series(releases, index=returns.index, name='available_at')
    return definition, data, returns, available_at


def required_extras(inputs):
    definition, _, _, _ = validate_inputs(inputs)
    methods = definition['protocol'].get('methods', METHODS)
    return ('research-portfolio',) + (('research-skfolio',) if
        set(methods) & {'risk_budgeting', 'risk_parity', 'hrp', 'cvar'} else ())


def admission_bytes(inputs):
    definition, _, returns, _ = validate_inputs(inputs)
    protocol = definition['protocol']
    observations, strategies = returns.shape
    methods = len(protocol.get('methods', METHODS))
    paths = protocol.get('bootstrap_paths', 999)
    # Synchronized indices, sampled returns, centered copies and method contrasts.
    workspace = 8 * paths * observations * (strategies + 8 * methods + 4)
    source = sum(Path(path).stat().st_size for path in inputs.values())
    return 512 * 1024**2 + source * 16 + workspace + observations * strategies * 128


def run_cross_strategy(inputs, output):
    from factorlab.experiments.research_batch import save
    definition, data, returns, available_at = validate_inputs(inputs)
    from factorlab.research.cross_strategy.study import AllocationProtocol, replay_allocations
    controls = dict(definition['protocol'], qualification=definition['qualification'],
                    return_period=data['strategies'][0]['return_period'])
    for name in ('methods', 'risk_budget'):
        if name in controls:
            controls[name] = tuple(controls[name])
    protocol = AllocationProtocol(**controls)
    invalid = {s['strategy_id']+'@'+s['version']: s['evidence_status'] for s in data['strategies']
               if s['evidence_status'] in {'FAILED', 'UNAVAILABLE', 'DATA_LIMITED'}}
    if invalid:
        from factorlab.research.cross_strategy.study import limited_result
        study = limited_result(protocol, {'status': 'UNQUALIFIED_STRATEGIES', 'strategies': invalid})
    else:
        study = replay_allocations(returns, available_at, protocol)
    study['strategies'] = data['strategies']
    study['timestamp_semantics'] = definition['timestamp_semantics']
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    save(output / 'definition.json', definition)
    save(output / 'study.json', study)
    return dict(entry='cross_strategy', estimand=study['estimand'],
                qualification=study['qualification'], protocol_identity=study['protocol_identity'],
                methods=study['methods'], inference=study['inference'])
