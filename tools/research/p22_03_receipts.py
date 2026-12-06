"""Validate registered terminal records and summarize installed-worker evidence."""
import argparse
from collections import Counter
import json
from pathlib import Path
from factorlab.experiments.tracker import ExperimentTracker


def audit(batch):
    state=json.loads((batch/'state.json').read_text(encoding='utf-8'))
    tracker=ExperimentTracker(batch/'tracker')
    workers=[]
    for outcome in state['outcomes']:
        identity=outcome['tracker']['run_id']
        record=tracker.get_run(identity)
        run=record['payload']['run']
        if run['status'] != outcome['state']:
            raise ValueError('terminal status mismatch: '+identity)
        directory=batch/outcome['id']
        environment=json.loads((directory/'environment.json').read_text(encoding='utf-8')) if (directory/'environment.json').exists() else {}
        if environment and ('site-packages' not in environment['factorlab'].lower() or not environment['dependency_constraints_validated']):
            raise ValueError('worker did not use validated installed distribution')
        workers.append(dict(task=outcome['id'],state=outcome['state'],python=environment.get('python'),
            installed_distribution=bool(environment),artifacts=list(run['artifacts']),
            tracker_qualification=run['qualification'],elapsed_seconds=outcome.get('elapsed_seconds')))
    return dict(state=state['state'],elapsed_seconds=state['elapsed_seconds'],
        statuses=dict(Counter(o['state'] for o in state['outcomes'])),workers=workers,
        bundle_files=[dict(name=name,bytes=(batch/name).stat().st_size) for name in ('report.json','samples.npz')],
        bundled_artifacts=len(json.loads((batch/'report.json').read_text(encoding='utf-8'))['artifact_manifest']))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=audit(args.batch)
    args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='workers'}))


if __name__=='__main__':
    main()
