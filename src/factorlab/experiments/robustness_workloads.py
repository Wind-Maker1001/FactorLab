"""Frozen public parameter surfaces, local stability and objective evidence."""
from dataclasses import asdict
import json
from pathlib import Path

from factorlab.research.objectives import (
    FrozenObjective, MetricConstraint, ObjectiveTerm, objective_search_evidence,
)
from factorlab.research.parameter_stability import (
    ParameterAxis, StabilityRule, adjacency, diagnose_stability,
)
from factorlab.research.parameter_surface import (
    Candidate, SurfaceContext, homogeneous, load_surface, surface_json,
)


def validate_inputs(inputs):
    """Parse definition + data; source receipts are opaque evidence identities.

    The definition freezes context, candidates, axes, stability and objectives;
    ``surface_input`` names the submitted surface (``data``). Objective candidate
    declarations are the SEARCH subset of the complete frozen candidate list.
    """
    if set(inputs) != {'definition', 'data'}:
        raise ValueError('parameter robustness requires exactly definition and data inputs')
    spec = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    if spec['surface_input'] != 'data':
        raise ValueError('surface_input must bind the submitted data input')
    if not spec['search_id'] or not spec['scope']:
        raise ValueError('search identity and complete scope required')
    rows = homogeneous(load_surface(Path(inputs['data']).read_text(encoding='utf-8')))
    context = SurfaceContext(**spec['context'])
    candidates = tuple(Candidate(**c) for c in spec['candidates'])
    by_id = {r.candidate.candidate_id: r for r in rows}
    if (len(candidates) != len(by_id) or len({c.candidate_id for c in candidates}) != len(candidates)
            or set(by_id) != {c.candidate_id for c in candidates}
            or any(by_id[c.candidate_id].candidate != c for c in candidates)
            or rows[0].context != context):
        raise ValueError('surface must match complete frozen candidates and context')
    rows = tuple(by_id[c.candidate_id] for c in candidates)
    axes = tuple(ParameterAxis(**a) for a in spec['axes'])
    rule = StabilityRule(**spec['stability'])
    for purpose in ('SEARCH', 'DIAGNOSTIC'):
        group = tuple(c for c in candidates if c.purpose == purpose)
        if group:
            adjacency(group, axes)
    formal = tuple(c for c in candidates if c.purpose == 'SEARCH')
    objectives = tuple(FrozenObjective(
        objective_id=o['objective_id'], candidate_declarations=formal, context=context,
        terms=tuple(ObjectiveTerm(**t) for t in o['terms']),
        constraints=tuple(MetricConstraint(**c) for c in o.get('constraints', ())),
        mode=o.get('mode', 'SCALAR')) for o in spec['objectives'])
    if not objectives or len({o.objective_id for o in objectives}) != len(objectives):
        raise ValueError('unique complete objective family required')
    return spec, rows, axes, rule, objectives


def run_parameter_robustness(inputs, output):
    """Persist every candidate, including failures, without replay or reselection."""
    spec, rows, axes, rule, objectives = validate_inputs(inputs)
    formal = tuple(r for r in rows if r.candidate.purpose == 'SEARCH')
    selections = {o.objective_id: o.select(formal) for o in objectives}
    stability = {'SEARCH': diagnose_stability(formal, axes, rule)}
    diagnostic = tuple(r for r in rows if r.candidate.purpose == 'DIAGNOSTIC')
    if diagnostic:
        stability['DIAGNOSTIC'] = diagnose_stability(diagnostic, axes, rule)
    search = objective_search_evidence(objectives, rows, search_id=spec['search_id'], scope=spec['scope'])
    report = dict(entry='parameter_robustness', context=asdict(rows[0].context),
                  stability=stability, selections=selections, search=asdict(search))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'surface.json').write_text(surface_json(rows), encoding='utf-8')
    for name, payload in (('definition', spec), ('stability', stability),
                          ('selections', selections), ('search', report['search'])):
        (output / (name + '.json')).write_text(
            json.dumps(payload, sort_keys=True, indent=2, allow_nan=False), encoding='utf-8')
    return json.loads(json.dumps(report, allow_nan=False))
