"""Collect registered study outputs and fixed-family inference without selecting fits."""
import argparse
import json
from pathlib import Path
import numpy as np
from factorlab.metrics.robustness import holm_adjust


def collect(manifest_path, batch, output):
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    studies=[]
    families={}
    for task in manifest['tasks']:
        definition=json.loads((manifest_path.parent/task['inputs']['definition']).read_text(encoding='utf-8'))
        path=batch/task['id']/'study.json'
        study=json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
        hypothesis=definition['hypotheses'][0]
        family=tuple(definition['family'])
        coefficient=definition.get('primary_coefficient')
        result=study['result'] if study else {}
        estimate=result.get('coefficients',{}).get(coefficient,{})
        row=dict(task=task['id'],hypothesis=hypothesis,method=definition['method'],
            qualification=definition['qualification'],inference=definition.get('inference','engineering'),
            primary_coefficient=coefficient,status=result.get('status', 'COMPLETED' if study else 'MISSING'),
            coefficients=result.get('coefficients'),covariance=result.get('covariance'),
            diagnostics=result.get('diagnostics'),sample=result.get('sample'),
            performance=study.get('performance') if study else None,
            failures=result.get('failures'),qualification_reasons=result.get('qualification_reasons'),
            family_size=len(family))
        if coefficient and definition.get('inference','frozen_family_test')=='frozen_family_test':
            families.setdefault(family,{})[hypothesis]=(row,estimate.get('p_value'))
            value=estimate.get('estimate')
            row['effect_for_one_bp_regressor']=None if value is None else value*.0001
        if definition['method']=='rolling':
            row['coefficient_path']=[dict(window_end=w['window_end'],available_at=w.get('available_at'),status=w['status'],
                coefficients=w.get('coefficients'),sample=w.get('sample')) for w in result.get('windows',[])]
        if definition['method']=='event':
            row['event_results']=result
        studies.append(row)
    denominator=[]
    for family,members in families.items():
        pvalues=[members.get(h,(None,None))[1] for h in family]
        adjusted=holm_adjust([np.nan if p is None else p for p in pvalues],family_size=len(family))
        for hypothesis,p,adjusted_p in zip(family,pvalues,adjusted):
            record=dict(hypothesis=hypothesis,family=list(family),family_size=len(family),
                raw_p_value=p,holm_p_value=float(adjusted_p) if np.isfinite(adjusted_p) else None)
            denominator.append(record)
            if hypothesis in members:
                members[hypothesis][0]['holm_p_value']=record['holm_p_value']
    output.mkdir(parents=True,exist_ok=False)
    def save(name,value):
        (output/name).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    save('results.json',dict(commit=manifest['commit'],studies=studies))
    save('test-denominator.json',denominator)
    performance=dict(tasks=len(studies),worker_cpu_seconds=sum((r['performance'] or {}).get('cpu_seconds',0) for r in studies),
        worker_wall_seconds=sum((r['performance'] or {}).get('wall_seconds',0) for r in studies),
        worker_peak_working_set_bytes=max((r['performance'] or {}).get('peak_working_set_bytes',0) or 0 for r in studies),
        batch_storage_bytes=sum(p.stat().st_size for p in batch.rglob('*') if p.is_file()),
        input_storage_bytes=sum(p.stat().st_size for p in manifest_path.parent.iterdir() if p.is_file()))
    save('performance.json',performance)
    print(json.dumps(performance))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--batch',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    collect(args.manifest,args.batch,args.output)


if __name__=='__main__':
    main()
