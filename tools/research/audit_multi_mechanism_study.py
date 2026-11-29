"""Independent FIFO and event-time funding reconciliation of persisted Paper fills."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd

from factorlab.experiments.grid_exposure_benchmark import fifo_control
from factorlab.research.multi_mechanism import load_panel
from factorlab.research.automatic import write_json


def audit(source, definition_path, data_path, output):
    definition=json.loads(Path(definition_path).read_text())
    bars,funding=load_panel(data_path,definition)
    cells=pd.read_csv(Path(source)/'candidate-results.csv')
    cells=cells[cells.stage.eq('test') & ~cells.candidate_id.eq('CASH')].reset_index(drop=True)
    rng=np.random.default_rng(130363)
    random=set(rng.choice(len(cells),size=min(8,len(cells)),replace=False).tolist())
    extreme={int(cells.net_return.idxmin()),int(cells.net_return.idxmax())}
    stress=set(cells.index[cells['case'].eq('execution_stress')][:4].tolist())
    records=[]
    for idx in sorted(random|extreme|stress):
        row=cells.iloc[idx]
        root=Path(source)/row.fold/f'{row.candidate_id}-{row["case"]}'
        fills=pd.read_csv(root/'fills.csv',parse_dates=['timestamp'])
        daily=pd.read_csv(root/'daily.csv',index_col=0,parse_dates=True)
        window=next(f['test'] for f in definition['folds'] if f['id']==row.fold)
        start,end=map(pd.Timestamp,window)
        total=0.;booked_funding=0.
        for symbol,frame in bars.items():
            group=fills[fills.symbol.eq(symbol)].copy()
            group=group.rename(columns={'quantity':'executed_shares','price':'execution_price'})
            mark=float(frame.loc[frame.index<end].close.iloc[-1])
            fifo=fifo_control(group,mark)
            total+=fifo['sold_fifo_net']+fifo['residual_net']
            events=funding[symbol]
            for event in events.loc[(events.timestamp>=start)&(events.timestamp<end)].itertuples():
                previous=group.loc[group.timestamp<event.timestamp]
                held=(previous.executed_shares.where(previous.side.eq('BUY'),-previous.executed_shares)).sum()
                booked_funding-=float(held)*float(event.mark)*float(event.rate)
        expected=definition['initial_capital_usdt']+total+booked_funding
        actual=float(daily.equity.iloc[-1])
        difference=abs(expected-actual)
        records.append(dict(fold=row.fold,candidate_id=row.candidate_id,case=row['case'],
            selection=['random' if idx in random else None,'extreme' if idx in extreme else None,
                       'execution_stress' if idx in stress else None],
            fifo_terminal_equity=expected,paper_terminal_equity=actual,absolute_difference=difference,
            independent_funding=booked_funding,paper_funding=float(daily.funding.iloc[-1]),
            passed=difference<=1e-6 and abs(booked_funding-float(daily.funding.iloc[-1]))<=1e-6))
    result=dict(method='Existing independent FIFO helper plus settlement-before-exact-tie fill reconstruction',
        seed=130363,sampling='Independent random plus purposeful extrema/stress; not a population probability estimator',
        tolerance_usdt=1e-6,cases=records,passed=all(r['passed'] for r in records))
    write_json(output,result)
    if not result['passed']:
        raise ValueError('Persisted Paper/FIFO funding reconciliation failed')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('source','definition','data','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(audit(args.source,args.definition,args.data,args.output)))
