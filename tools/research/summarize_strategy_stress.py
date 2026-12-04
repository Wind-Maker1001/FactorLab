"""Publish compact financial evidence from retained native-replay receipts."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))

from factorlab.experiments.strategy_stress import write_json
from factorlab.metrics.robustness import holm_adjust
from factorlab.research.strategy_stress.adapters import ReplayResult
from factorlab.research.strategy_stress.evaluation import evaluate_replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign', type=Path, action='append', required=True)
    parser.add_argument('--failed-pilot', type=Path, action='append', default=[])
    parser.add_argument('--equivalence', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    runs, inference, comparisons, baselines = {}, [], [], {}
    resources, identities, cost_search = [], [], {}
    for campaign in args.campaign:
        report = json.loads((campaign/'result.json').read_text())
        study = json.loads((campaign/'study.json').read_text())
        resources.append(report['resources'])
        # Portable bindings exclude machine-specific input locations.
        identity = study['input_identity']
        if all(isinstance(v, dict) for v in identity.values()):
            identities.append(identity)
        if any(len(s['components']) == 1 and s['components'][0]['kind'] == 'fees'
               for s in report['resource_policy']['scenarios']):
            cost_search.update(report['break_even_fee_multiplier'])
        for row in report['runs']:
            key = (row['strategy'], row['path_id'], row['scenario'])
            if row['status'] == 'COMPLETED':
                folder = campaign/row['strategy']/str(row['path_id'])/row['scenario']
                daily, fills = pd.read_parquet(folder/'daily.parquet'), pd.read_parquet(folder/'fills.parquet')
                capital = float(daily.equity.iloc[0]/(1+daily.net_return.iloc[0]))
                replay = ReplayResult(None, daily, fills, capital, row['diagnostics'])
                row['metrics'] = evaluate_replay(replay, periods_per_year=252 if row['strategy']=='signal_v179' else 365)
                row['booked_fees'] = float(fills.fee.sum())
                row['slippage_cost'] = row['metrics']['costs']-row['booked_fees']
                row['funding_cashflow'] = row['diagnostics'].get('funding')
                row['initial_capital'] = capital
                row['historical_slots'] = len(daily)
                row['first_valuation'] = str(daily.index[0])
                row['last_valuation'] = str(daily.index[-1])
                if row['scenario']=='baseline':
                    base_key = key[:2]
                    if base_key in baselines:
                        pd.testing.assert_frame_equal(daily, baselines[base_key], check_exact=True)
                    baselines[base_key] = daily
            if key not in runs:
                runs[key] = row
        inference.extend(report['primary_inference'])
        comparisons.extend(report['comparisons'])
    adjusted = holm_adjust([np.nan if r['hac_p_value'] is None else r['hac_p_value'] for r in inference],
                           family_size=len(inference))
    for row, value in zip(inference, adjusted):
        row['holm_p_value'] = value
    comparisons = [r for r in comparisons if r['metric'] in ('net_return','sharpe','sortino','max_drawdown','cvar')]
    attribution = []
    for key, row in runs.items():
        if row['status'] != 'COMPLETED' or row['scenario']=='baseline':
            continue
        base = runs[key[:2]+('baseline',)]
        deltas = {metric: row['metrics'][metric]-base['metrics'][metric] for metric in row['metrics']}
        for metric, delta in deltas.items():
            if metric not in ('net_return','sharpe','sortino','max_drawdown','cvar'):
                comparisons.append(dict(strategy=key[0], path_id=key[1], scenario=key[2], metric=metric,
                    delta=delta, bootstrap_status='NOT_APPLICABLE_EXECUTION_DIAGNOSTIC'))
        funding = row['funding_cashflow'] if isinstance(row['funding_cashflow'], (int,float)) else 0.
        base_funding = base['funding_cashflow'] if isinstance(base['funding_cashflow'], (int,float)) else 0.
        fees = row['booked_fees']-base['booked_fees']
        slip = row['slippage_cost']-base['slippage_cost']
        cash_delta = deltas['net_return']*row['initial_capital']
        attribution.append(dict(strategy=key[0], path_id=key[1], scenario=key[2],
            terminal_equity_delta=cash_delta, booked_fee_delta=fees, slippage_delta=slip,
            funding_cashflow_delta=funding-base_funding,
            residual_price_exposure_and_other_effects=cash_delta+fees+slip-(funding-base_funding)))
    failures = [row for path in args.failed_pilot for row in json.loads(path.read_text()) if row['status']=='FAILED']
    evidence = dict(schema_version=1, runs=list(runs.values()), comparisons=comparisons,
        primary_inference=inference, family_size=len(inference), resources=resources,
        attribution=attribution, attribution_interpretation='booked effects and algebraic residual; not additive causal scenario contributions',
        break_even_fee_multiplier=cost_search, input_identities=identities,
        zero_stress=json.loads(args.equivalence.read_text()), retained_failed_pilots=failures,
        historical_evidence='HISTORICAL_REUSE_NOT_FRESH_OOS')
    write_json(args.output, evidence)
    print(json.dumps(dict(runs=len(runs), family_size=len(inference),
        statuses={s:sum(r['status']==s for r in runs.values()) for s in ('COMPLETED','UNSUPPORTED','FAILED','ACCOUNT_EXIT')})), flush=True)


if __name__ == '__main__':
    main()
