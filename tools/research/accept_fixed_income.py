"""Run the installed fixed-income discovery/Runner/Tracker path outside the source tree."""
import argparse
import importlib.metadata as metadata
from importlib.resources import files
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter


def accept(input_root, output, receipt):
    from factorlab.experiments.tracker import ExperimentTracker
    output.mkdir(parents=True,exist_ok=False)
    prefix=[sys.executable,'-I','-m','factorlab.experiments.research_batch']
    steps=[]
    def run(name,args):
        started=perf_counter()
        result=subprocess.run(prefix+args,cwd=output,capture_output=True,text=True,encoding='utf-8')
        (output/(name+'.stdout')).write_text(result.stdout,encoding='utf-8')
        (output/(name+'.stderr')).write_text(result.stderr,encoding='utf-8')
        steps.append(dict(name=name,command=prefix+args,exit_code=result.returncode,wall_seconds=perf_counter()-started))
        if result.returncode:
            raise RuntimeError(name+' failed: '+result.stdout+'\n'+result.stderr)
        return result.stdout
    input_root=input_root.resolve()
    manifest=input_root/'manifest.json'
    run('capabilities',['capabilities','--json'])
    run('describe',['describe','fixed_income','--json'])
    run('validate',['validate','--manifest',str(manifest),'--json'])
    run('plan',['plan','--manifest',str(manifest),'--json'])
    run('local',['local','--manifest',str(manifest),'--output',str(output/'batch')])
    report=json.loads((output/'batch/report.json').read_text(encoding='utf-8'))
    if [x['state'] for x in report['outcomes']]!=['SUCCEEDED','SUCCEEDED']:
        raise RuntimeError('both independent research tasks must succeed')
    tracker=output/'batch/tracker'
    run('results',['results','--tracker',str(tracker),'--limit','20','--json'])
    records=ExperimentTracker(tracker,readonly=True).query(model='fixed_income',status='SUCCEEDED')
    if len(records)!=2:
        raise RuntimeError('two completed Tracker runs required')
    for i,record in enumerate(records):
        run('result-'+str(i),['result',record['id'],'--tracker',str(tracker),'--json'])
        run('reproduce-'+str(i),['reproduce',record['id'],'--tracker',str(tracker),'--json'])
    studies={name:json.loads((output/'batch'/name/'study.json').read_text(encoding='utf-8'))
             for name in ('controlled','qualification')}
    if studies['controlled']['qualification']!='CONTROLLED' or studies['qualification']['qualification']!='DATA_LIMITED':
        raise RuntimeError('financial qualification changed')
    if studies['qualification']['metrics'] is not None:
        raise RuntimeError('incomplete market data must not produce risk metrics')
    result=dict(schema_version=1,python=sys.version,executable=sys.executable,installed_package=str(files('factorlab')),
        source_commit=json.loads(manifest.read_text())['commit'],
        versions={x:metadata.version(x) for x in ('factorlab','numpy','pandas','scipy','psutil')},
        steps=steps,outcomes=[x['state'] for x in report['outcomes']],
        studies={name:{key:study[key] for key in ('qualification','metrics','performance')} for name,study in studies.items()},
        tracker_runs=[dict(id=r['id'],status=r['payload']['run']['status'],
            financial_qualification=r['payload']['run']['validation']['financial_qualification'],
            metrics=r['payload']['run']['portfolio_metrics']) for r in records])
    receipt.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(outcomes=result['outcomes'],receipt=str(receipt)),indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--receipt',type=Path,required=True)
    args=parser.parse_args()
    accept(args.input,args.output.resolve(),args.receipt.resolve())


if __name__=='__main__':
    main()
