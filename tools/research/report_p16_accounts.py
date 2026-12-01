"""Audit basis captures and retain the complete predeclared eighteen-test family."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))

import numpy as np
import pandas as pd
from factorlab.metrics.robustness import RobustnessOptions, mean_uncertainty, holm_adjust
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_remediation import audit_capture
from factorlab.research.multi_mechanism import load_panel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('protocol','liquidity','basis-definitions','basis-results','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    protocol = json.loads(args.protocol.read_text())
    liquidity = json.loads(args.liquidity.read_text())
    primary = list(liquidity['primary'])
    accounts = []
    options = RobustnessOptions(holding_days=3,**protocol['inference'])
    for window,(start,end) in protocol['basis_carry']['windows_fixed_before_outcomes'].items():
        daily = {}
        for variant in ('candidate','funding_only','basis_only'):
            task_id = window+'--basis--'+variant
            definition_path = args.basis_definitions/(task_id+'.json')
            definition = json.loads(definition_path.read_text())
            matches = list((args.basis_results/task_id).rglob('cross-sectional-replays.json'))
            if len(matches)!=1:
                raise ValueError('exactly one registered result required: '+task_id)
            run = json.loads(matches[0].read_text())
            _,funding = load_panel(args.basis_definitions/(task_id+'.npz'),definition)
            for i,(task,outcome) in enumerate(zip(definition['replays'],run['paths'],strict=True)):
                capture = matches[0].parent/'captures'/str(i)
                audit = audit_capture(capture,task,funding,definition)
                accounts.append(dict(id=task['id'],audit=audit,summary=outcome['summary'],
                    research_summary=outcome['research_summary']))
                if task['case']['id']=='base':
                    frame = pd.read_csv(capture/'daily.csv',index_col=0)
                    frame.index = pd.to_datetime(frame.index,utc=True).normalize()
                    daily[variant] = frame['return']
        calendar = pd.date_range(start,end,freq='D',inclusive='left')
        for control in ('funding_only','basis_only'):
            excess = daily['candidate'].reindex(calendar)-daily[control].reindex(calendar)
            result = mean_uncertainty(excess.to_numpy(),signal_dates=len(calendar),options=options,
                identity='p16-r01/basis/'+window+'/'+control)
            p = result['hac_p_value']
            primary.append(dict(line='basis_carry',window=window,candidate='spot_perpetual_basis_carry',
                control='same_hedge_'+control,metric='base_account_daily_net_excess',
                alternative='GREATER_THAN_ZERO',primary_p_value=(
                    p/2 if result['mean']>0 else 1-p/2) if np.isfinite(p) else None,**result))
        for control in protocol['equity_perpetual_carry']['controls']:
            primary.append(dict(line='equity_perpetual_carry',window=window,
                candidate='equity_perpetual_funding_carry',control=control,
                status='INSUFFICIENT_NONOVERLAPPING_HISTORICAL_WINDOWS',primary_p_value=None))
    adjusted = holm_adjust([np.nan if r['primary_p_value'] is None else r['primary_p_value']
        for r in primary],18)
    for row,p in zip(primary,adjusted,strict=True):
        row['holm_p_value'] = float(p) if np.isfinite(p) else None
        row['holm_reject'] = bool(p<=.05) if np.isfinite(p) else False
    clean = json.loads(pd.DataFrame(primary).to_json(orient='records',double_precision=15))
    write_json(args.output,dict(primary_family_size=18,primary=clean,basis_accounts=accounts,
        historical_research_is_fresh_oos=False,automatic_promotion=False,
        equity_coverage_status='140_COMPLETE_BREADTH_DAYS_LESS_THAN_3_TIMES_60'))


if __name__=='__main__':
    main()
