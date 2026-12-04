"""Public adapter exercises real frozen surface and objective machinery."""
from dataclasses import asdict, replace
import json

import pytest

from factorlab.experiments.robustness_workloads import run_parameter_robustness, validate_inputs
from factorlab.research.parameter_surface import (
    Candidate, SurfaceContext, SurfaceRow, load_surface, metric, surface_json,
)


def prepare(tmp_path):
    """Create a complete portable public workload for execution or wheel smoke."""
    context = SurfaceContext('dataset', 'validation', 'VALIDATION',
        '2025-01-01T00:00:00Z', '2025-02-01T00:00:00Z', 'ALL', 'net fees',
        'benchmark', qualification='HISTORICAL_REUSE_PSEUDO_OOS')
    candidates = tuple(Candidate('generic', str(i), {'level': i}) for i in (1, 2, 3))
    candidates += (Candidate('generic', 'probe', {'level': 4}, purpose='DIAGNOSTIC'),)
    rows = tuple(SurfaceRow(c, context, {'net_return': metric(.1 + i * .01)},
        'opaque://receipt/' + c.candidate_id) for i, c in enumerate(candidates))
    rows = rows[:2] + (replace(rows[2], status='FAILED', reason='account failed', metrics={}),) + rows[3:]
    definition = dict(surface_input='data', search_id='public-search', scope='all declared objectives',
        context=asdict(context), candidates=[r.to_dict()['candidate'] for r in rows],
        axes=[dict(name='level', levels=[1, 2, 3, 4])],
        stability=dict(metric='net_return', direction=1, minimum_utility=0,
                       max_sensitivity=1, max_decay=1, max_category_contrast=1),
        objectives=[dict(objective_id='return', terms=[dict(metric='net_return',
            direction=1, unit='fraction/window')]),
            dict(objective_id='constrained', mode='PARETO',
                 terms=[dict(metric='net_return', direction=1, unit='fraction/window')],
                 constraints=[dict(metric='net_return', minimum=.105)])])
    inputs = dict(definition=str(tmp_path / 'definition.json'), data=str(tmp_path / 'surface.json'))
    (tmp_path / 'definition.json').write_text(json.dumps(definition), encoding='utf-8')
    (tmp_path / 'surface.json').write_text(surface_json(rows), encoding='utf-8')
    return inputs, definition, rows


def test_execute_complete_evidence(tmp_path):
    inputs, spec, rows = prepare(tmp_path)
    parsed = validate_inputs(inputs)
    assert parsed[0] == spec
    assert parsed[1] == rows
    report = run_parameter_robustness(inputs, tmp_path / 'output')
    assert report['entry'] == 'parameter_robustness'
    assert report['context']['qualification'] == spec['context']['qualification']
    assert report['selections']['return']['selected_id'] == '2'
    assert report['selections']['constrained']['selected_id'] == '2'
    assert report['selections']['constrained']['rejected']['1']
    search = report['search']
    assert len(search['candidates']) == 7
    assert sum(c['status'] == 'FAILED' for c in search['candidates']) == 2
    assert search['candidates'][-1]['selectable'] is False
    assert search['source_receipts']['3'] == 'opaque://receipt/3'
    output = tmp_path / 'output'
    assert load_surface((output / 'surface.json').read_text()) == rows
    for name in ('stability', 'selections', 'search'):
        assert json.loads((output / (name + '.json')).read_text()) == report[name]
    assert report['stability']['SEARCH']['diagnostics']['3']['reason'] == 'account failed'
    assert report['stability']['DIAGNOSTIC']['representative_id'] is None
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize('mutation', ['missing', 'coordinates', 'context', 'duplicate_objective',
                                      'axis', 'test', 'binding', 'extra_input'])
def test_reject_unfrozen_or_incomplete_inputs(tmp_path, mutation):
    inputs, spec, rows = prepare(tmp_path)
    if mutation == 'missing':
        (tmp_path / 'surface.json').write_text(surface_json(rows[:2]))
    elif mutation == 'coordinates':
        spec['candidates'][0]['coordinates']['level'] = 2
    elif mutation == 'context':
        spec['context']['qualification'] = 'different'
    elif mutation == 'duplicate_objective':
        spec['objectives'].append(spec['objectives'][0])
    elif mutation == 'axis':
        spec['axes'][0]['levels'] = [1, 2]
    elif mutation == 'test':
        spec['context']['role'] = 'TEST'
        rows = tuple(replace(r, context=replace(r.context, role='TEST')) for r in rows)
        (tmp_path / 'surface.json').write_text(surface_json(rows))
    elif mutation == 'binding':
        spec['surface_input'] = 'opaque://receipt/1'
    else:
        inputs['undeclared'] = inputs['data']
    (tmp_path / 'definition.json').write_text(json.dumps(spec))
    with pytest.raises(ValueError):
        validate_inputs(inputs)


def test_diagnostic_coordinates_are_a_separate_surface(tmp_path):
    inputs, spec, rows = prepare(tmp_path)
    probe = replace(rows[-1].candidate, coordinates={'level': 1})
    rows = rows[:-1] + (replace(rows[-1], candidate=probe),)
    spec['candidates'][-1] = rows[-1].to_dict()['candidate']
    (tmp_path / 'definition.json').write_text(json.dumps(spec))
    (tmp_path / 'surface.json').write_text(surface_json(rows))
    result = run_parameter_robustness(inputs, tmp_path / 'output')
    assert result['selections']['return']['selected_id'] == '2'
    assert result['stability']['DIAGNOSTIC']['coordinates']['probe'] == {'level': 1}


def test_no_valid_candidate_preserves_failure(tmp_path):
    inputs, spec, rows = prepare(tmp_path)
    rows = tuple(replace(r, status='FAILED', reason='unavailable', metrics={}) for r in rows)
    (tmp_path / 'surface.json').write_text(surface_json(rows))
    result = run_parameter_robustness(inputs, tmp_path / 'output')
    assert result['selections']['return']['status'] == 'NO_VALID_CANDIDATE'
    assert result['selections']['return']['selected_id'] is None
    assert result['stability']['SEARCH']['representative_id'] is None
    assert all(c['status'] == 'FAILED' for c in result['search']['candidates'])
