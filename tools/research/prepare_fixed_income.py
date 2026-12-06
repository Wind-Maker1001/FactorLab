"""Prepare separate controlled-risk and existing-data-qualification research tasks."""
import argparse
from datetime import date, timedelta
import json
from math import exp
from pathlib import Path


def prepare(output, commit):
    output.mkdir(parents=True, exist_ok=False)
    def save(name,value):
        (output/name).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    start,end=date(2024,1,1),date(2035,1,1)
    calendar=dict(identity='CONTROL_ALL_DATES_NOT_MARKET_CALENDAR',start=start.isoformat(),end=end.isoformat(),
        business_dates=[(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)])
    curve=dict(identity='CONTROL_FLAT_4PCT',as_of='2024-01-01T00:00:00+00:00',built_at='2024-01-01T00:00:00+00:00',
        source='CONTROLLED_NOT_MARKET_QUOTES',currency='USD',instruments=['CONTROL_1Y','CONTROL_3Y','CONTROL_10Y'],
        quote_convention='continuous_zero_decimal_ACT365F',times=[0,1,3,10],discounts=[1,exp(-.04),exp(-.12),exp(-.4)],
        qualification='CONTROLLED')
    positions=[]
    for identity,year,coupon,frequency,kind,quantity in [('FIXED2',2026,.03,2,'fixed',10),
        ('FIXED5',2029,.06,2,'fixed',20),('ZERO8',2032,0,0,'zero',5)]:
        positions.append(dict(bond=dict(identity=identity,currency='USD',face=100,coupon=coupon,frequency=frequency,
            issue='2024-01-01',maturity=f'{year}-01-01',day_count='ACT/365F' if kind=='zero' else 'ACT/ACT ICMA',
            kind=kind),quantity=quantity))
    save('controlled-data.json',dict(calendar=calendar,curve=curve,positions=positions))
    scenarios=[dict(id=name,node_shifts=shifts) for name,shifts in [
        ('parallel-up-100bp',[.01,.01,.01]),('parallel-down-100bp',[-.01,-.01,-.01]),
        ('steepening',[-.01,-.005555555555555556,.01]),
        ('flattening',[.01,.005555555555555556,-.01]),('key-3y-up-25bp',[0,.0025,0])]]
    save('controlled-definition.json',dict(schema_version=1,qualification='CONTROLLED',settlement='2024-03-17',
        scenarios=scenarios,data_identity='CONTROL_FIXED_INCOME_2205',limitations=['Invented curve and calendar; not empirical research']))
    save('qualification-definition.json',dict(schema_version=1,qualification='DATA_LIMITED',settlement=None,scenarios=[],
        data_identity='EXISTING_ASSET_INVENTORY_P22_05',limitations=['No qualified curve and bond observation binding in checked inventories']))
    save('qualification-data.json',dict(candidates=[
        dict(source='BigQuant',evidence='docs/validation/tri-source/assets/inventory.csv',status='NAME_HINT_NOT_CERTIFIED_MEANING',detail='cbond/future/index ZIP categories do not establish sovereign curve observations'),
        dict(source='CSMAR',evidence='docs/data/DATA_ASSET_INVENTORY.md',status='DATA_LIMITED',detail='documented equity tables do not supply bond cashflow or curve contracts'),
        dict(source='RESSET',evidence='E:/FactorLabData/inventory_v2/files.csv',status='NOT_LOCATED_IN_CHECKED_SCOPE',detail='no matching fixed-income dataset located in checked older inventory'),
        dict(source='Public_government_curves',evidence='docs/validation/p22-05/DATA_QUALIFICATION.md',status='NOT_LOCATED_IN_CHECKED_SCOPE',detail='no locally qualified time/tenor panel bound')],
        missing_requirements=['immutable source/version and licensed-use identity','bond cashflow contracts and complete payment calendar',
            'quote and publication timestamps/vintages','DF/zero/par quote type with units/compounding/day count',
            'tenor coverage and missing/duplicate diagnostics']))
    tasks=[dict(id=name,entry='fixed_income',parameters={},inputs=dict(definition=name+'-definition.json',data=name+'-data.json'),
        device='cpu',memory_budget_mb=1024,gpu_memory_limit_mb=None,timeout_seconds=300,
        outputs=['definition.json','study.json']) for name in ('controlled','qualification')]
    save('manifest.json',dict(schema_version=1,commit=commit,timeout_seconds=900,budget_cu=0,tasks=tasks))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--commit',required=True)
    args=parser.parse_args()
    prepare(args.output,args.commit)


if __name__=='__main__':
    main()
