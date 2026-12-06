"""Registered CPU-only scheduled-cashflow and curve-scenario research consumer."""
from datetime import date, datetime
import json
from pathlib import Path
from time import monotonic, process_time

from factorlab.research.fixed_income import (
    Bond, PaymentCalendar, Position, DiscountCurve, portfolio_risk, scenario_pnl,
)


def parse_data(data):
    if set(data) != {'calendar', 'curve', 'positions'}:
        raise ValueError('declare exactly calendar, curve and positions')
    c = data['calendar']
    if set(c) != {'identity', 'start', 'end', 'business_dates'}:
        raise ValueError('complete payment calendar required')
    calendar = PaymentCalendar(c['identity'], date.fromisoformat(c['start']), date.fromisoformat(c['end']),
                               tuple(date.fromisoformat(x) for x in c['business_dates']))
    raw = dict(data['curve'])
    for key in ('as_of', 'built_at'):
        raw[key] = datetime.fromisoformat(raw[key])
    for key in ('times', 'discounts', 'instruments'):
        raw[key] = tuple(raw[key])
    curve = DiscountCurve(**raw)
    positions = []
    for item in data['positions']:
        if set(item) != {'bond', 'quantity'}:
            raise ValueError('bond and quantity required for each position')
        b = dict(item['bond'])
        for key in ('issue', 'maturity'):
            b[key] = date.fromisoformat(b[key])
        positions.append(Position(Bond(calendar=calendar, **b), item['quantity']))
    return positions, curve


def validate_inputs(inputs):
    if set(inputs) != {'definition', 'data'}:
        raise ValueError('declare exactly definition and data JSON inputs')
    if any(Path(path).suffix != '.json' for path in inputs.values()):
        raise ValueError('fixed-income inputs must be JSON')
    definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    expected = {'schema_version', 'qualification', 'settlement', 'scenarios', 'data_identity', 'limitations'}
    if set(definition) != expected or definition['schema_version'] != 1:
        raise ValueError('versioned explicit fixed-income definition required')
    if definition['qualification'] not in {'CONTROLLED', 'DATA_LIMITED', 'REAL_CANDIDATE'}:
        raise ValueError('unsupported evidence qualification')
    if not definition['data_identity'] or not isinstance(definition['limitations'], list):
        raise ValueError('data identity and limitations required')
    data = json.loads(Path(inputs['data']).read_text(encoding='utf-8'))
    if definition['qualification'] == 'DATA_LIMITED':
        if set(data) != {'candidates', 'missing_requirements'} or not data['missing_requirements']:
            raise ValueError('DATA_LIMITED requires candidate audit and explicit missing requirements')
        if definition['scenarios'] or definition['settlement'] is not None:
            raise ValueError('DATA_LIMITED qualification audit must not fabricate valuations')
        return definition, data, None, None
    settlement = date.fromisoformat(definition['settlement'])
    positions, curve = parse_data(data)
    if (definition['qualification'] == 'CONTROLLED') != (curve.qualification == 'CONTROLLED'):
        raise ValueError('controlled and market curve evidence must not be interchanged')
    if definition['qualification'] == 'REAL_CANDIDATE':
        # TODO: admit market evidence only after an existing licensed fixed-income
        # source adapter supplies independently bound quote-time and instrument receipts.
        raise ValueError('market quote provenance adapter not yet supported; use DATA_LIMITED audit')
    from factorlab.research.fixed_income.contracts import check_settlement
    if not positions or {p.bond.currency for p in positions} != {curve.currency}:
        raise ValueError('single-currency positions matching curve required')
    if len({p.bond.identity for p in positions}) != len(positions):
        raise ValueError('unique bond identities required')
    for position in positions:
        check_settlement(position.bond, settlement)
    ids = set()
    if not definition['scenarios']:
        raise ValueError('at least one explicit curve scenario required')
    for scenario in definition['scenarios']:
        if set(scenario) != {'id', 'node_shifts'} or not scenario['id'] or scenario['id'] in ids:
            raise ValueError('unique scenario id and node_shifts required')
        ids.add(scenario['id'])
        curve.shock(scenario['node_shifts'], identity=scenario['id'])
    return definition, data, positions, curve


def admission_bytes(inputs):
    # JSON expansion and schedule/node products are admitted before valuation.
    size = sum(Path(p).stat().st_size for p in inputs.values())
    definition, data, positions, curve = validate_inputs(inputs)
    work = 0 if positions is None else sum(len(p.bond.periods()) for p in positions)*(len(curve.times)+len(definition['scenarios']))*1024
    return 256*1024**2 + size*32 + work


def run_fixed_income(inputs, output):
    import psutil
    from factorlab.experiments.research_batch import save
    started, cpu = monotonic(), process_time()
    definition, data, positions, curve = validate_inputs(inputs)
    study = dict(schema_version=1, qualification=definition['qualification'],
        data_identity=definition['data_identity'], limitations=definition['limitations'],
        cashflow_status='SCHEDULED_NOT_OBSERVED', historical_return_evidence=False)
    if positions is None:
        study.update(candidate_audit=data, metrics=None, scenarios=[])
    else:
        settlement = date.fromisoformat(definition['settlement'])
        study['metrics'] = portfolio_risk(positions, settlement, curve)
        study['scenarios'] = [dict(id=s['id'], node_shifts=s['node_shifts'],
            pnl=scenario_pnl(positions, settlement, curve,
                            curve.shock(s['node_shifts'], identity=s['id']))) for s in definition['scenarios']]
        from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
        context = EvaluationContext(dataset_id=definition['data_identity'], universe_id='|'.join(p.bond.identity for p in positions),
            label='scenario_pnl', label_id='fixed_income_curve_revaluation', benchmark_id=curve.identity,
            calendar=(definition['settlement'],), holding_days=1, frequency='scenario', source_kind='SYNTHETIC')
        study['evaluation'] = ResearchEvaluation(context).fixed_income('fixed_income', study['metrics'], study['scenarios']).to_dict()
    memory = psutil.Process().memory_info()
    study['performance'] = dict(wall_seconds=monotonic()-started, cpu_seconds=process_time()-cpu,
        peak_working_set_bytes=getattr(memory, 'peak_wset', None), resident_bytes_after_computation=memory.rss)
    save(Path(output)/'definition.json', definition)
    save(Path(output)/'study.json', study)
    return dict(entry='fixed_income', qualification=study['qualification'],
                metrics=study['metrics'], elapsed_seconds=study['performance']['wall_seconds'])
