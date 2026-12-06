"""Run the frozen allocation protocol on existing matched account evidence."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
import psutil

from factorlab.research.cross_strategy.study import AllocationProtocol, replay_allocations
from factorlab.research.cross_strategy.stress import JointStress, transform_returns
from factorlab.research.monte_carlo import _loss_tail
from factorlab.metrics.risk import compound_nav, maximum_drawdown


def run(package, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    frames = {name: pd.read_parquet(Path(package)/f'accounts/{name}/target/normal/daily.parquet')
              for name in ('v179', 'v182')}
    if not frames['v179'].index.equals(frames['v182'].index):
        raise ValueError('frozen account calendars differ')
    frame = pd.DataFrame({name: values.net_daily for name, values in frames.items()})
    frame.index = pd.to_datetime(frame.index, utc=True)
    # Session returns start before their end mark. Release is modeled, not an
    # invented historical acquisition receipt; qualification retains that limit.
    frame.index = frame.index.normalize()
    releases = pd.Series(frame.index+pd.Timedelta(hours=23, minutes=59), index=frame.index)
    protocol = AllocationProtocol(qualification='HISTORICAL_REUSE_MODELED_AVAILABILITY')
    (output/'protocol.json').write_text(json.dumps(asdict(protocol), indent=2), encoding='utf-8')
    evidence = {'source_package': str(package), 'source_files': [f'accounts/{s}/target/normal/daily.parquet' for s in frames],
        'observations': len(frame), 'first': str(frame.index[0]), 'last': str(frame.index[-1]),
        'availability': 'MODELED_SESSION_END_2359_UTC_NOT_HISTORICAL_ACQUISITION',
        'strict_pit_qualification': 'DATA_LIMITED',
        'cross_market_cohort': 'DATA_LIMITED_NO_COMMON_FX_CAPITAL_EXECUTION_EVIDENCE',
        'shared_execution': 'DATA_LIMITED_INDEPENDENT_ACCOUNT_RETURNS_ONLY'}
    (output/'cohort.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    started = perf_counter()
    result = replay_allocations(frame, releases, protocol)
    result['economic_metrics'] = {}
    for method, arm in result['methods'].items():
        if arm['status'] != 'COMPLETED':
            continue
        values = np.array([row['net_return'] for row in arm['daily']])
        nav = compound_nav(values)
        var, cvar = _loss_tail(-values, .95)
        vol = values.std(ddof=1)
        result['economic_metrics'][method] = dict(net_return=float(np.prod(1+values)-1),
            annualized_volatility=float(vol*np.sqrt(252)), sharpe=float(values.mean()/vol*np.sqrt(252)) if vol else None,
            maximum_drawdown=float(maximum_drawdown(nav)), var95=float(var), cvar95=float(cvar),
            transfer_cost=sum(row['cost'] for row in arm['daily']),
            mean_capital_employed=float(np.mean([row['capital_employed'] for row in arm['daily']])),
            mean_budget_deviation=float(np.mean([row['risk_budget_deviation'] for row in arm['decisions']
                                                if row['risk_budget_deviation'] is not None])))
    stress = {}
    scenarios = [JointStress('baseline', 'baseline'), JointStress('correlation', 'correlation', .5),
        JointStress('volatility', 'volatility', 1.5), JointStress('common_loss', 'common_loss', .1),
        JointStress('strategy_loss', 'strategy_loss', .2, 'v179'),
        JointStress('funding', 'funding_reversal'), JointStress('liquidity', 'liquidity_execution'),
        JointStress('asset', 'asset_loss')]
    for scenario in scenarios:
        transformed = transform_returns(frame, scenario)
        if transformed['status'] != 'COMPLETED':
            stress[scenario.scenario_id] = {k: v for k, v in transformed.items() if k != 'returns'}
            continue
        stressed = transformed['returns']
        # Freeze the actually scheduled allocation decisions. This is sensitivity
        # of fixed policy decisions, not strategy or optimizer re-estimation.
        arms = {}
        for method, arm in result['methods'].items():
            if arm['status'] != 'COMPLETED':
                arms[method] = {'status': arm['status']}; continue
            capital = np.zeros(frame.shape[1]); cash = protocol.initial_capital
            decisions = {row['at']: row for row in arm['decisions']}
            daily = []
            for row in arm['daily']:
                at = pd.Timestamp(row['at'])
                before = float(cash+capital.sum())
                if row['at'] in decisions:
                    weights = np.array([decisions[row['at']]['weights'][name] for name in frame.columns])
                    rate = protocol.transfer_cost_bps/10000
                    lo, hi = 0., before
                    for _ in range(64):
                        nav = (lo+hi)/2
                        if nav+rate*np.abs(nav*weights-capital).sum() > before:
                            hi = nav
                        else:
                            lo = nav
                    nav = (lo+hi)/2
                    capital = nav*weights; cash = nav*(1-protocol.investment)
                capital *= 1+stressed.loc[at].to_numpy()
                daily.append(float((cash+capital.sum())/before-1))
            values = np.asarray(daily)
            arms[method] = {'status': 'COMPLETED', 'net_return': float(np.prod(1+values)-1),
                'annualized_volatility': float(values.std(ddof=1)*np.sqrt(252)),
                'maximum_drawdown': float(maximum_drawdown(compound_nav(values))),
                'cvar95': float(_loss_tail(-values, .95)[1])}
        stress[scenario.scenario_id] = {'status': 'COMPLETED', 'estimand': 'FROZEN_ALLOCATION_RETURN_STRESS', 'methods': arms}
    result['stress'] = stress
    result['performance'] = {'elapsed_seconds': perf_counter()-started,
        'process_peak_rss_bytes': psutil.Process().memory_info().peak_wset,
        'observations': len(frame), 'strategies': len(frame.columns), 'bootstrap_paths': protocol.bootstrap_paths}
    (output/'study.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps({'performance': result['performance'], 'metrics': result['economic_metrics'],
                      'inference': result['inference']}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--package', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    run(args.package, args.output)
