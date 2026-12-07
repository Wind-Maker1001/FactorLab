"""Run two bounded synthetic package variants through installed parallel workers."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import runpy
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--collect-only', action='store_true', help='Export the retained completed run without executing it again')
    args = parser.parse_args()
    import factorlab
    from importlib.resources import files
    from factorlab.research.strategy_component_study import prepare_study, run_study, search_evidence
    assert 'site-packages' in str(Path(factorlab.__file__))
    assert json.loads(files('factorlab.resources').joinpath('research-build.json').read_text())['commit'] == args.commit
    if args.collect_only:
        report = json.loads((args.output / 'runs/study-results.json').read_text(encoding='utf-8'))
        export_search(args.output, report)
        return
    args.output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(args.repo))
    fixture = runpy.run_path(str(args.repo / 'tests/research/test_strategy_components.py'))['study_fixture']
    inputs, factory, configuration = fixture(args.output)
    inputs['reference_observations'].write_text('{}', encoding='utf-8')

    def manifest(configuration):
        result = factory(configuration)
        result['code_commit'] = args.commit
        return result

    candidates = [dict(candidate_id=name, configuration=dict(configuration, lookback=window),
                       coordinates=dict(lookback=window), selectable=True)
                  for name, window in [('short', 3), ('long', 6), ('invalid', 0)]]
    prepared = args.output / 'prepared'
    prepare_study(args.repo / 'examples/strategy_package_research', manifest, candidates, inputs,
                  prepared, commit=args.commit)
    os.environ['FACTORLAB_RESEARCH_STRATEGY_ROOT'] = str(prepared / 'releases')
    report = run_study(prepared / 'study-plan.json', args.output / 'runs', workers=2)
    assert [item['status'] for item in report['candidates']] == ['COMPLETED', 'COMPLETED', 'NOT_COMPUTABLE'], report
    assert report['candidates'][0]['package_id'] != report['candidates'][1]['package_id']
    checkpoints = list((args.output / 'runs').glob('**/checkpoint.json'))
    assert len(checkpoints) == 2
    assert all(json.loads(path.read_text())['committed_count'] > 0 for path in checkpoints)
    export_search(args.output, report)


def export_search(output, report):
    from factorlab.research.strategy_component_study import search_evidence
    evidence = search_evidence(report, search_id='p22-r01-controlled', scope='all three declared synthetic attempts',
        return_definition='controlled synthetic replay net NAV', cost_definition='controlled fixture fees',
        window_id='controlled fixture', source_receipts={'plan': 'prepared/study-plan.json'}, window_role='TEST')
    with (output / 'search-evidence.json').open('x', encoding='utf-8') as stream:
        json.dump(asdict(evidence), stream, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
