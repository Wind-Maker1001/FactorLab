"""Prepare and freeze explicit research inputs, or execute a frozen campaign."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.multi_mechanism import walk_forward_dates, run_registered


def freeze(config_path, data_root, output):
    from factorlab.research.multi_mechanism_signals import candidates, controls
    definition = json.loads(Path(config_path).read_text(encoding='utf-8'))
    root, output = Path(data_root), Path(output)
    output.mkdir(parents=True, exist_ok=False)
    qualification = json.loads((root/'qualification_manifest.json').read_text(encoding='utf-8'))
    symbols = [s for s, q in qualification['symbols'].items() if q['research_data_eligible']]
    arrays, rules, source_files = {}, {}, {}
    dates = None
    for symbol in symbols:
        bars_path, funding_path = root/symbol/'bars_1h.parquet', root/symbol/'funding.parquet'
        bars, funds = pd.read_parquet(bars_path), pd.read_parquet(funding_path)
        index = pd.DatetimeIndex(bars.open_time)
        # Only whole UTC days enter daily score comparisons.
        mask = (index >= index[0].ceil('D')) & (index < index[-1].floor('D'))
        bars, index = bars.loc[mask], index[mask]
        if dates is not None and not dates.equals(index):
            raise ValueError('Eligible assets must have an identical complete UTC panel')
        dates = index
        arrays[f'bars_{symbol}'] = bars[['open','high','low','close','volume']].astype(float).to_numpy()
        arrays[f'funding_{symbol}'] = np.column_stack([
            funds.funding_time.astype('int64').to_numpy()/1e6,
            funds.funding_rate.astype(float),funds.mark_price.astype(float)])
        raw_rules = json.loads((root/symbol/'current_rules.json').read_text(encoding='utf-8'))
        filters = {r['filterType']:r for r in raw_rules['filters']}
        lot = filters['LOT_SIZE']
        rules[symbol] = dict(stepSize=lot['stepSize'],minQty=lot['minQty'],
            minNotional=filters['MIN_NOTIONAL'].get('notional',filters['MIN_NOTIONAL'].get('minNotional')),
            tickSize=filters['PRICE_FILTER']['tickSize'])
        source_files[symbol] = dict(bars={'path':str(bars_path),'sha256':file_hash(bars_path)},
            funding={'path':str(funding_path),'sha256':file_hash(funding_path)},
            rules={'path':str(root/symbol/'current_rules.json'),'sha256':file_hash(root/symbol/'current_rules.json')})
    if not symbols:
        raise ValueError('No eligible historical panels; qualification retained at source')
    arrays['timestamps'] = dates.asi8
    np.savez_compressed(output/'data.npz', **arrays)
    definition.update(status='FROZEN', symbols=symbols, rules=rules,
        data_shape={'rows':len(dates),'assets':len(symbols)},
        data_manifest=source_files, data_sha256=file_hash(output/'data.npz'),
        candidate_registry=candidates(),
        controls=controls())
    definition['execution']['historical_rules_status'] = 'CONDITIONAL_CURRENT_RULES_NOT_HISTORICALLY_VERIFIED'
    definition['data_range'] = [dates[0].isoformat(),(dates[-1]+pd.Timedelta(hours=1)).isoformat()]
    definition['folds'] = walk_forward_dates(*definition['data_range'], definition['walk_forward'])
    definition['family_size'] = len(definition['candidate_registry'])*(len(symbols)+1)*max(1,len(definition['folds']))*2
    definition['selection_policy']['resamples'] = max(20000,200*definition['family_size'])
    definition['excluded_symbols'] = {s:q for s,q in qualification['symbols'].items() if s not in symbols}
    definition['oos_eligibility'] = 'HISTORICAL_REUSE_PSEUDO_OOS'
    write_json(output/'definition.json',definition)
    write_json(output/'qualification.json',qualification)
    return definition


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage',choices=['freeze','history'],required=True)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--commit')
    args=parser.parse_args()
    if args.stage=='freeze':
        result=freeze(args.config,args.data,args.output)
        print(json.dumps({'symbols':result['symbols'],'folds':len(result['folds']),'output':str(args.output)}))
    else:
        if not args.commit:
            parser.error('--commit is required for history; prefer the registered installed-wheel worker')
        args.output.mkdir(parents=True,exist_ok=False)
        print(json.dumps(run_registered(args.config,args.data,args.output,stage='history',device='cpu',commit=args.commit)))


if __name__=='__main__':
    main()
