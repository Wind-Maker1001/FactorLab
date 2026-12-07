"""Consume completed replay surfaces without promoting historical reuse to selection."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from factorlab.research.parameter_surface import Candidate, SurfaceContext, SurfaceRow, surface_json
from factorlab.research.objectives import FrozenObjective, ObjectiveTerm
from factorlab.research.strategy_component_study import search_evidence, save_search_evidence
from factorlab.research.strategy_package_receipts import replay_surface_binding, surface_row_from_replay


def consume(prepared, results, output, ledger='study-results.json'):
    report = json.loads((results / ledger).read_text(encoding='utf-8'))
    completed = [r for r in report['candidates'] if r['status'] == 'COMPLETED']
    if not completed:
        raise ValueError('completed financial replays required')
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    context = None
    for record in report['candidates']:
        candidate = Candidate('composed-momentum', record['candidate_id'], record['coordinates'])
        if record['status'] != 'COMPLETED':
            continue
        name = record['candidate_id']
        manifest = json.loads((prepared / record['manifest']).read_text(encoding='utf-8'))
        inputs = {key: prepared / value for key, value in manifest['tasks'][0]['inputs'].items()
                  if key != 'definition'}
        paths = list((results / name / 'local' / name).glob('**/study.json'))
        if len(paths) != 1:
            raise ValueError('one retained replay required: ' + name)
        replay = paths[0].parent
        binding = replay_surface_binding(replay, inputs)
        evaluation = json.loads((replay / 'evaluation.json').read_text(encoding='utf-8'))
        current = SurfaceContext(evaluation['context']['dataset_id'], 'historical-2018-2025',
            'HISTORICAL_REUSE', binding['start'].isoformat(), binding['end'].isoformat(),
            'RETROSPECTIVE', binding['cost_definition'], 'benchmark', 252, 'HISTORICAL_REUSE')
        if context is not None and context != current:
            raise ValueError('separate surfaces required for different economic windows')
        context = current
        rows.append(surface_row_from_replay(replay, candidate=candidate, context=context, inputs=inputs))
    receipt = sha256((results / ledger).read_bytes()).hexdigest()
    for record in report['candidates']:
        if record['status'] != 'COMPLETED':
            rows.append(SurfaceRow(Candidate('composed-momentum', record['candidate_id'], record['coordinates']),
                context, {}, receipt, status='UNFINISHED' if record['status'] == 'UNFINISHED' else 'FAILED',
                reason=record.get('reason', record['status'])))
    (output / 'surface.json').write_text(surface_json(rows), encoding='utf-8')
    evidence = search_evidence(report, search_id='p22-02-complete-family', scope='all declared attempts',
        return_definition='net daily account return including cash dividends and fees',
        cost_definition=context.cost_definition, window_id=context.window_id,
        source_receipts={'study_results': receipt})
    save_search_evidence(output / 'search-evidence.json', evidence)
    # Existing P19 intentionally refuses objective selection on reused history.
    try:
        FrozenObjective('historical-selection-counterexample', tuple(r.candidate for r in rows), context,
                        (ObjectiveTerm('sharpe', 1, 'annualized ratio'),))
    except ValueError as error:
        objective = dict(status='REFUSED', reason=str(error))
    else:
        raise AssertionError('historical reuse must not become validation selection')
    (output / 'objective-admission.json').write_text(json.dumps(objective, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(rows=len(rows), completed=len(completed), objective=objective)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('prepared', 'results', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--ledger', default='study-results.json')
    consume(**vars(parser.parse_args()))
