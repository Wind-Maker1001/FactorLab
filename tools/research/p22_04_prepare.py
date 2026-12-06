"""Prepare explicit controlled probability experiments and an evidence-limited audit."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2)+'\n', encoding='utf-8')


def prepare(output, audit_path, commit):
    output.mkdir(parents=True, exist_ok=True)
    audit = json.loads(audit_path.read_text(encoding='utf-8'))
    pd.DataFrame(audit['observations']).to_csv(output/'real-observations.csv', index=False)
    write_json(output/'real-definition.json', audit['definition'])
    rng = np.random.default_rng(2204)
    rows, events = [], []
    for role, year in enumerate((2017, 2020, 2023)):
        for i in range(240):
            anchor = pd.Timestamp(f'{year}-01-01T00:00:00Z') + pd.Timedelta(days=i//8)
            x = rng.normal(size=3)
            probability = 1/(1+np.exp(-(-1.8 + x[0]*1.1-x[1]*.7+x[2]*.3)))
            label = int(rng.random() < probability)
            issuer = f'CONTROL-{role}-{i:04}'
            end = anchor + pd.Timedelta(days=365)
            rows.append(dict(issuer_id=issuer, observation_at=anchor.isoformat(),
                leverage=float(x[0]), liquidity=float(x[1]), profitability=float(x[2]),
                eligibility_start=f'{year-2}-01-01T00:00:00Z', eligibility_end=f'{year+3}-01-01T00:00:00Z',
                eligibility_known_at=f'{year-1}-12-01T00:00:00Z',
                eligibility_source='CONTROLLED simulated historical register',
                features_available_at=(anchor-pd.Timedelta(days=2)).isoformat(),
                feature_source='CONTROLLED simulated original disclosure',
                followup_start=anchor.isoformat(), followup_end=end.isoformat(),
                followup_known_at=(end+pd.Timedelta(days=1)).isoformat(),
                followup_source='CONTROLLED exhaustive simulated endpoint register',
                coverage_event_types='["company_default"]'))
            if label:
                happened = anchor+pd.Timedelta(days=int(rng.integers(1,365)))
                events.append(dict(issuer_id=issuer,event_id='event-'+issuer,event_group_id='group-'+issuer,
                    event_type='company_default',occurred_at=happened.isoformat(),
                    public_at=(happened+pd.Timedelta(days=1)).isoformat(),
                    source='CONTROLLED simulated event evidence'))
    pd.DataFrame(rows).to_csv(output/'controlled-observations.csv', index=False)
    pd.DataFrame(events).to_csv(output/'controlled-events.csv', index=False)
    base = dict(schema_version=1, method='pd', qualification='CONTROLLED',
                target_event='company_default', horizon_days=365, label_definition='controlled-first-company-default-365d-v1',
                cohort_id='CONTROLLED-disjoint-issuer-chronological-720-seed2204', data_version='controlled-seed2204-v1',
                as_of='2026-01-01T00:00:00Z', features=['leverage','liquidity','profitability'],
                split=dict(train_end='2019-01-01T00:00:00Z',calibration_end='2022-01-01T00:00:00Z',
                           test_end='2024-01-01T00:00:00Z',evaluation_as_of='2025-01-01T00:00:00Z'),
                sample_requirements={f'min_{role}_{kind}': n for role in ('train','calibration','test')
                                     for kind,n in [('issuers',200),('events',20),('nonevents',100)]},
                evaluation=dict(bins=10,risk_groups=5,window='Q'))
    variants = [('logistic', 'logistic', {'penalty':'none'}, 'none'),
                ('logistic-l2','logistic',{'penalty':'l2','C':.5},'none'),
                ('logistic-calibrated','logistic',{'penalty':'l2','C':.5},'sigmoid'),
                ('lightgbm','lightgbm',{'n_estimators':30,'n_jobs':1,'verbosity':-1},'sigmoid'),
                ('xgboost','xgboost',{'n_estimators':30,'n_jobs':1,'max_depth':2},'sigmoid')]
    tasks = []
    def task(name, definition_file, inputs):
        return dict(id=name,entry='credit_risk',parameters={},inputs={'definition':definition_file,**inputs},
                    device='cpu',memory_budget_mb=4096,gpu_memory_limit_mb=None,timeout_seconds=180,
                    outputs=['definition.json','study.json'])
    tasks.append(task('real-cohort-audit','real-definition.json',{'data':'real-observations.csv'}))
    for name,model,options,calibration in variants:
        spec = {**base,'model':model,'options':options,'calibration_method':calibration}
        write_json(output/(name+'.json'),spec)
        tasks.append(task('controlled-'+name,name+'.json',
                         {'data':'controlled-observations.csv','events':'controlled-events.csv'}))
    extra = []
    survival = pd.DataFrame(dict(origin=['2020-01-01T00:00:00Z']*8,entry=[0.]*8,
        duration=[1.,2.,3.,4.,5.,6.,7.,8.],event=[1,2,0,1,2,0,0,0],
        source=['CONTROLLED exhaustive first-event registry']*8))
    endpoint = pd.to_datetime(survival.origin,utc=True)+pd.to_timedelta(survival.duration,unit='D')
    survival['event_time']=endpoint
    survival['censor_time']=endpoint
    survival['known_at']=endpoint
    extra.append(('survival',survival,dict(origin_col='origin',entry_col='entry',duration_col='duration',
        event_col='event',source_col='source',event_time_col='event_time',censor_time_col='censor_time',
        known_at_col='known_at',as_of=base['as_of'],competing_events=[2])))
    ratings = pd.DataFrame(dict(issuer=['CONTROL-A','CONTROL-B','CONTROL-C','CONTROL-D'],
        start=['2020-01-01T00:00:00Z']*4,end=['2020-12-31T00:00:00Z']*4,
        initial=['A','A','A','D'],final=['A','D','A','D'],start_known=['2019-12-31T00:00:00Z']*4,
        end_known=['2021-01-01T00:00:00Z']*4,coverage_start=['2020-01-01T00:00:00Z']*4,
        coverage_end=['2020-12-31T00:00:00Z']*4,coverage_known=['2021-01-01T00:00:00Z']*4,
        source=['CONTROLLED rating registry']*4))
    extra.append(('ratings',ratings,dict(issuer_col='issuer',start_col='start',end_col='end',
        start_rating_col='initial',end_rating_col='final',scale=['A','D'],default_rating='D',horizon_days=365,
        start_known_at_col='start_known',end_known_at_col='end_known',source_col='source',
        coverage_start_col='coverage_start',coverage_end_col='coverage_end',coverage_known_at_col='coverage_known',
        as_of=base['as_of'])))
    portfolio=pd.DataFrame(dict(issuer=['CONTROL-A','CONTROL-A','CONTROL-B'],pd=[.1,.1,.2],
        lgd=[.4,.4,.5],ead=[50.,50.,200.],stress=[.2,.2,.4],industry=['X','X','Y'],
        rating=['A','A','B'],maturity=['1Y','2Y','1Y']))
    extra.append(('portfolio',portfolio,dict(issuer_col='issuer',currency='CNY',horizon_days=365,
        pd_col='pd',lgd_col='lgd',ead_col='ead',pd_source='CONTROLLED user assumption',
        lgd_source='CONTROLLED user assumption, not real recovery',ead_source='CONTROLLED user assumption, not real exposure',
        scenario_pd_cols={'predefined-double-PD':'stress'},industry_col='industry',rating_col='rating',maturity_col='maturity')))
    financial=pd.DataFrame(dict(ca=[40.],cl=[20.],assets=[100.],liabilities=[50.],re=[10.],ebit=[15.],equity=[80.],sales=[120.]))
    extra.append(('financial',financial,dict(columns=dict(current_assets='ca',current_liabilities='cl',total_assets='assets',
        total_liabilities='liabilities',retained_earnings='re',ebit='ebit',market_equity='equity',sales='sales'),
        units='consistent_currency',model='altman_public_manufacturing',domain='public_manufacturing')))
    for method,frame,options in extra:
        frame.to_csv(output/(method+'.csv'),index=False)
        name='controlled-'+method
        spec={**audit['definition'],'method':method,'qualification':'CONTROLLED',
              'cohort_id':'CONTROLLED-'+method+'-v1','data_version':'controlled-'+method+'-v1',
              'as_of':base['as_of'],'options':options}
        write_json(output/(name+'.json'),spec)
        tasks.append(task(name,name+'.json',{'data':method+'.csv'}))
    write_json(output/'manifest.json',dict(schema_version=1,commit=commit,timeout_seconds=1200,budget_cu=0,tasks=tasks))
    print(json.dumps(dict(tasks=len(tasks),controlled_observations=len(rows),controlled_events=len(events),seed=2204)))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--audit',type=Path,required=True)
    parser.add_argument('--commit',required=True)
    args=parser.parse_args()
    prepare(args.output,args.audit,args.commit)


if __name__=='__main__':
    main()
