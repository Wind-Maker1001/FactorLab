"""Describe realized account beta and calendar stability without selecting candidates."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_data import load_public_panel


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('data','liquidity','basis','output'):
        p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args()
    panel=load_public_panel(a.data)
    close=panel.field('close').resample('D').last()
    returns=close.pct_change(fill_method=None)
    benchmarks={'btc':returns['BTCUSDT'],'observed_equal_weight':returns.mean(axis=1)}
    rows=[]
    for line,root in [('liquidity',a.liquidity),('basis',a.basis)]:
        for report in sorted(root.glob('*/cross-sectional-replays.json')):
            run=json.loads(report.read_text())
            for i,outcome in enumerate(run['paths']):
                capture=report.parent/'captures'/str(i)
                daily=pd.read_csv(capture/'daily.csv',index_col=0)
                daily.index=pd.to_datetime(daily.index,utc=True).normalize()
                r=daily['return']
                beta={}
                for name,b in benchmarks.items():
                    paired=pd.concat([r.rename('account'),b.rename('benchmark')],axis=1).reindex(r.index).dropna()
                    variance=paired.benchmark.var()
                    beta[name]=float(paired.account.cov(paired.benchmark)/variance)
                periods=[]
                for year,part in r.groupby(r.index.year):
                    periods.append(dict(year=int(year),days=len(part),net_return=float((1+part).prod()-1)))
                attr=json.loads((capture/'attribution.json').read_text())
                combined={}
                for symbol,value in attr.items():
                    asset=symbol.split(':',1)[-1]
                    combined[asset]=combined.get(asset,0)+value
                total=sum(abs(v) for v in combined.values())
                ordered=sorted(combined.items(),key=lambda x:-abs(x[1]))
                rows.append(dict(line=line,id=outcome['id'],realized_daily_beta=beta,
                    annualized_daily_volatility=float(r.std(ddof=1)*np.sqrt(365)),
                    calendar_year_segments=periods,
                    largest_absolute_asset_pnl=ordered[:5],
                    top_five_absolute_asset_pnl_fraction=(sum(abs(v) for _,v in ordered[:5])/total if total else 0),
                    concentration_definition='REALIZED_PRICE_PLUS_FUNDING_NOT_POSITION_WEIGHT',
                    beta_benchmark_status='DESCRIPTIVE_CURRENT_SURVEY_OBSERVED_RETURNS_NOT_INVESTABLE_BENCHMARK'))
    write_json(a.output,dict(accounts=rows,selection_use=False))


if __name__=='__main__':
    main()
