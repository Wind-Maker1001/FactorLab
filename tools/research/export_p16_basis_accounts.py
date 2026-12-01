"""Export frozen paired targets for the existing registered CPU account runner."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))

import numpy as np
import pandas as pd
from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.p16_basis_carry import signals, VARIANTS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    protocol = json.loads((args.inputs/'protocol.json').read_text())
    manifest = json.loads((args.inputs/'manifest.json').read_text())
    original = json.loads((root/protocol['original_config']).read_text())
    commit = subprocess.check_output(['git','rev-parse','HEAD'], cwd=root, text=True).strip()
    def bars(path):
        result = pd.read_parquet(path)
        result.index = pd.to_datetime(result.index, utc=True)
        return result
    spot = {s:bars(r['spot_bars']) for s,r in manifest['assets'].items()}
    perp = {s:bars(r['perpetual_bars']) for s,r in manifest['assets'].items()}
    funding = {s:pd.read_csv(r['funding']) for s,r in manifest['assets'].items()}
    for events in funding.values():
        events['timestamp'] = pd.to_datetime(events.timestamp, utc=True, format='ISO8601')
    eligible = bars(manifest['eligibility'])
    symbols = sorted([f'{leg}:{s}' for s in spot for leg in ('spot','perp')])
    rules = {f'{leg}:{s}':row['spot_rules' if leg=='spot' else 'perpetual_rules']
        for s,row in manifest['assets'].items() for leg in ('spot','perp')}
    execution = original['execution']
    contract = dict(execution=execution, portfolio=dict(initial_capital_usdt=10000,
        spot_initial_capital_usdt=5000, spot_symbols=[s for s in symbols if s.startswith('spot:')],
        reserve_trigger_initial_capital_fraction=.1, reserve_restore_initial_capital_fraction=.2))
    args.output.mkdir(parents=True, exist_ok=False)
    tasks = []
    for window,(start,end) in protocol['basis_carry']['windows_fixed_before_outcomes'].items():
        grid = pd.date_range(start,pd.Timestamp(end)-pd.Timedelta(hours=1),freq='h')
        arrays = dict(timestamps=grid.as_unit('ns').asi8)
        for s in spot:
            arrays['bars_spot:'+s] = spot[s].reindex(grid).to_numpy(dtype=float)
            arrays['bars_perp:'+s] = perp[s].reindex(grid).to_numpy(dtype=float)
            arrays['funding_spot:'+s] = np.empty((0,3))
            events = funding[s]
            preceding = events.loc[events.timestamp < grid[0]].tail(1)
            events = pd.concat([preceding, events.loc[events.timestamp.between(grid[0],pd.Timestamp(end))]])
            arrays['funding_perp:'+s] = np.column_stack([
                pd.DatetimeIndex(events.timestamp).as_unit('ms').asi8,events.rate,events.mark])
        for variant in VARIANTS:
            targets,selections = signals(spot,perp,funding,eligible,start,end,variant)
            arrays['target_timestamps'] = targets.index.as_unit('ns').asi8
            arrays['targets_a'] = targets.reindex(columns=symbols).to_numpy(dtype=float)
            task_id = window+'--basis--'+variant
            data_path = args.output/(task_id+'.npz')
            np.savez(data_path,**arrays)
            replays = [dict(id=task_id+'--'+case['id'],target_key='a',window=[start,end],
                case=case,capture_details=True) for case in original['cost_cases']]
            definition = dict(status='FROZEN',code_commit=commit,data_sha256=file_hash(data_path),
                symbols=symbols,rules=rules,contract=contract,replays=replays,
                data_shape=dict(rows=len(grid),assets=len(symbols)))
            write_json(args.output/(task_id+'.json'),definition)
            tasks.append(dict(id=task_id,entry='multi_mechanism',device='cpu',
                parameters=dict(stage='cross_sectional_replay',workers=3),
                inputs=dict(definition=task_id+'.json',data=task_id+'.npz'),
                memory_budget_mb=8192,gpu_memory_limit_mb=None,timeout_seconds=57600,
                outputs=['cross-sectional-replays.json']+[f'captures/{i}/{name}'
                    for i in range(3) for name in ('daily.csv','fills.csv','audit.json')]))
    write_json(args.output/'manifest.json',dict(schema_version=1,commit=commit,
        timeout_seconds=172800,budget_cu=0,tasks=tasks))
    write_json(args.output/'source-binding.json',{str(p.relative_to(root)):file_hash(p)
        for p in [Path(__file__),root/'src/factorlab/research/p16_basis_carry.py',
            root/'src/factorlab/research/multi_mechanism_execution.py',
            root/'src/factorlab/research/cross_sectional_economics.py',
            root/'src/factorlab/research/cross_sectional_audit.py',
            root/'src/factorlab/research/cross_sectional_registered.py',
            root/'src/factorlab/research/cross_sectional_parallel.py',
            root/'src/factorlab/trading/paper.py',
            root/'src/factorlab/trading/contracts.py',
            root/'src/factorlab/trading/control.py']})


if __name__ == '__main__':
    main()
