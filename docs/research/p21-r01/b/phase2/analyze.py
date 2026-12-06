"""Frozen, bounded common-window allocation sensitivity; historical exploration."""
import argparse
import json
import math
from pathlib import Path
import sys
import platform
import hashlib
import traceback

import numpy as np
import pandas as pd


def metrics(x):
    x = np.asarray(x)
    nav = np.r_[1., np.cumprod(1 + x)]
    return dict(observations=len(x), cumulative_return=float(nav[-1]-1),
                annualized_volatility=float(x.std(ddof=1)*np.sqrt(252)),
                daily_cvar95=float(loss_tail(-x, .95)[1]),
                maximum_drawdown=float(np.max(1-nav/np.maximum.accumulate(nav))))


def replay(returns, available, method, lookback, every, bps):
    capital = np.zeros(2)
    cash = 10000.
    rows, decisions = [], []
    last = None
    prior_cov = None
    try:
        for position in range(252, len(returns)):
            at = returns.index[position]
            before = float(cash+capital.sum())
            cost = 0.
            if last is None or (method != 'fixed_initial' and position-last >= every):
                eligible = np.flatnonzero((returns.index < at) & (available < at).to_numpy())
                history = returns.iloc[eligible[-lookback:]]
                cov = history.cov().to_numpy()
                half = len(history)//2
                proxy = float(np.linalg.norm(history.iloc[:half].cov().to_numpy()-history.iloc[half:].cov().to_numpy())/np.linalg.norm(cov))
                if method == 'fixed_initial':
                    weights = np.full(2,.475)
                    identity = None
                else:
                    solved = PortfolioOptimizer(OptimizerConfig(objective=method, investment=.95,
                        max_weight=1., return_period='daily')).optimize(OptimizationInput(
                        symbols=tuple(returns.columns),decision_time=at,returns=history,
                        previous_weights=pd.Series(capital/before,index=returns.columns)))
                    weights = solved.target_weights.reindex(returns.columns).to_numpy()
                    identity = solved.input_identity
                lo, hi = 0., before
                rate = bps/10000
                for _ in range(64):
                    nav = (lo+hi)/2
                    if nav+rate*np.abs(nav*weights-capital).sum() > before:
                        hi = nav
                    else:
                        lo = nav
                nav = (lo+hi)/2
                notional = float(np.abs(nav*weights-capital).sum())
                cost = rate*notional
                capital = nav*weights
                cash = nav*.05
                decisions.append(dict(at=str(at),weights=weights.tolist(),turnover=notional/before,
                    notional_usd=notional,cost_usd=cost,input_identity=identity,
                    covariance=cov.tolist(),covariance_half_discrepancy_proxy=proxy,
                    covariance_relative_change=None if prior_cov is None else float(np.linalg.norm(cov-prior_cov)/np.linalg.norm(prior_cov))))
                prior_cov = cov
                last = position
            contributions = capital*returns.iloc[position].to_numpy()/before
            capital *= 1+returns.iloc[position].to_numpy()
            after = float(cash+capital.sum())
            rows.append(dict(at=str(at),net_return=after/before-1,equity=after,cash=float(cash),
                cost_usd=cost,contributions=contributions.tolist(),cost_fraction=cost/before))
        status, failure = 'COMPLETED', None
    except Exception as error:
        status, failure = 'FAILED', dict(type=type(error).__name__,message=str(error),traceback=traceback.format_exc())
    return dict(status=status,failure=failure,method=method,lookback=lookback,rebalance_every=every,
                cost_bps=bps,daily=rows,decisions=decisions)


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--source-repo',type=Path,required=True)
    parser.add_argument('--study-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--resume',type=Path)
    args = parser.parse_args()
    sys.path.insert(0,str(args.source_repo/'src'))
    global PortfolioOptimizer, OptimizerConfig, OptimizationInput, loss_tail
    from factorlab.portfolio.optimizer import PortfolioOptimizer, OptimizerConfig, OptimizationInput
    from factorlab.research.monte_carlo import _loss_tail as loss_tail
    from factorlab.research.monte_carlo.resampling import stationary_indices
    from factorlab.research.real_model_study import hac_mean_se
    from factorlab.research.cross_strategy.study import AllocationProtocol
    protocol_path = Path(__file__).with_name('protocol.json')
    protocol = json.loads(protocol_path.read_text())
    cohort = json.loads((args.study_root/'cohort.json').read_text())
    sources = [Path(cohort['source_package'])/p for p in cohort['source_files']]
    frames = [pd.read_parquet(p) for p in sources]
    if not frames[0].index.equals(frames[1].index):
        raise ValueError('source calendars differ')
    returns = pd.DataFrame({k:f.net_daily for k,f in zip(('v179','v182'),frames)})
    returns.index = pd.to_datetime(returns.index,utc=True).normalize()
    if len(returns) != 977 or not np.isfinite(returns.to_numpy()).all():
        raise ValueError('frozen cohort differs or has missing/nonfinite returns')
    available = pd.Series(returns.index+pd.Timedelta(hours=23,minutes=59),index=returns.index)
    try:
        AllocationProtocol(rebalance_every=1)
        gap = {'status':'ACCEPTED'}
    except ValueError as error:
        gap = {'status':'REJECTED','command':'AllocationProtocol(rebalance_every=1)', 'message':str(error)}
    paths = [protocol_path,args.study_root/'study.json',args.study_root/'protocol.json',args.study_root/'cohort.json',*sources,
             args.source_repo/'src/factorlab/research/cross_strategy/study.py',
             args.source_repo/'src/factorlab/portfolio/optimizer.py']
    output = dict(protocol=protocol,qualification=cohort,formal_daily_interface=gap,
        environment=dict(python=sys.version,platform=platform.platform(),numpy=np.__version__,pandas=pd.__version__),
        inputs=[dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths],
        evaluation=dict(warmup=252,observations=len(returns)-252,first=str(returns.index[252]),last=str(returns.index[-1])),arms={})
    previous = json.loads(args.resume.read_text()) if args.resume else None
    if previous:
        output['prior_attempt'] = dict(path=str(args.resume),environment=previous['environment'],completion=previous['completion'],prior_attempt=previous.get('prior_attempt'))
        output['arms'].update({k:v for k,v in previous['arms'].items() if v['status']=='COMPLETED'})
    for bps in protocol['transfer_cost_bps']:
        for lookback,every in protocol['configurations']:
            for method in protocol['methods']:
                key = f'{method}_L{lookback}_R{every}_C{bps}'
                if key not in output['arms']:
                    output['arms'][key] = replay(returns,available,method,lookback,every,bps)
        key = f'fixed_initial_C{bps}'
        if key not in output['arms']:
            output['arms'][key] = replay(returns,available,'fixed_initial',126,21,bps)
    draws = stationary_indices(725,725,999,mean_block_length=20.,seed=2102)
    for key, arm in output['arms'].items():
        if arm['status'] != 'COMPLETED':
            continue
        rows = arm['daily']
        x = np.array([r['net_return'] for r in rows])
        anchor = output['arms'][f'equal_L126_R21_C{arm["cost_bps"]}']
        y = np.array([r['net_return'] for r in anchor['daily']])
        tail_anchor = output['arms']['equal_L126_R21_C5']
        tail = np.argsort([r['net_return'] for r in tail_anchor['daily']],kind='stable')[:math.ceil(.05*len(y))]
        weights = np.array([d['weights'] for d in arm['decisions']])
        last_decision = arm['decisions'][-1]
        last_start = next(i for i,r in enumerate(rows) if r['at']==last_decision['at'])
        transfer_before = 10000. if last_start==0 else rows[last_start-1]['equity']
        terminal_capital = np.array(last_decision['weights'])*(transfer_before-last_decision['cost_usd'])*(1+returns.iloc[252+last_start:]).prod().to_numpy()
        changes = [d['covariance_relative_change'] for d in arm['decisions'][1:]]
        dx = x-y
        samples_x,samples_y = x[draws],y[draws]
        arm['metrics'] = metrics(x)
        arm['diagnostics'] = dict(decisions=len(weights),weight_mean=weights.mean(axis=0).tolist(),
            weight_std=weights.std(axis=0).tolist(),weight_min=weights.min(axis=0).tolist(),weight_max=weights.max(axis=0).tolist(),
            mean_adjacent_target_l1=float(np.abs(np.diff(weights,axis=0)).sum(axis=1).mean()) if len(weights)>1 else None,
            mean_covariance_relative_change=float(np.mean(changes)) if changes else None,
            mean_covariance_half_discrepancy_proxy=float(np.mean([d['covariance_half_discrepancy_proxy'] for d in arm['decisions']])),
            summed_pretransfer_nav_turnover=float(sum(d['turnover'] for d in arm['decisions'])),
            notional_over_initial=float(sum(d['notional_usd'] for d in arm['decisions'])/10000),
            entry_cost_usd=arm['decisions'][0]['cost_usd'],
            subsequent_cost_usd=float(sum(d['cost_usd'] for d in arm['decisions'][1:])),
            terminal_sleeve_weights=(terminal_capital/rows[-1]['equity']).tolist(),
            terminal_cash_weight=rows[-1]['cash']/rows[-1]['equity'],
            common_anchor_tail_dates=[rows[i]['at'] for i in tail],common_tail_mean_loss=float(-x[tail].mean()),
            common_tail_components=(-np.array([r['contributions'] for r in rows])[tail].mean(axis=0)).tolist(),
            common_tail_cost=float(np.mean([rows[i]['cost_fraction'] for i in tail])))
        arm['paired_vs_anchor_equal_same_cost'] = dict(mean_daily_difference=float(dx.mean()),hac_se=float(hac_mean_se(dx)),
            mean_difference_interval95=np.quantile(samples_x.mean(axis=0)-samples_y.mean(axis=0),[.025,.975]).tolist(),
            annualized_volatility_difference=float((x.std(ddof=1)-y.std(ddof=1))*np.sqrt(252)),
            volatility_difference_interval95=np.quantile((samples_x.std(axis=0,ddof=1)-samples_y.std(axis=0,ddof=1))*np.sqrt(252),[.025,.975]).tolist())
        arm['chronological_thirds'] = [dict(first=rows[idx[0]]['at'],last=rows[idx[-1]]['at'],
             sleeve_correlation=float(returns.iloc[252+idx].corr().iloc[0,1]),**metrics(x[idx])) for idx in np.array_split(np.arange(725),3)]
    output['completion'] = dict(declared=42,completed=sum(a['status']=='COMPLETED' for a in output['arms'].values()),
                                failed={k:a['failure'] for k,a in output['arms'].items() if a['status']!='COMPLETED'})
    args.output.write_text(json.dumps(output,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(evaluation=output['evaluation'],completion=output['completion'],formal_daily_interface=gap,
        summaries={k:dict(**a.get('metrics',{}),cost=a.get('diagnostics',{}).get('subsequent_cost_usd'),
            stability=a.get('diagnostics',{}).get('mean_adjacent_target_l1')) for k,a in output['arms'].items()}),indent=2))


if __name__ == '__main__':
    main()
