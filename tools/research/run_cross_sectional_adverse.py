"""Replay prelocked selected portfolios under frozen adverse funding, without reselection."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_economics import replay_window, save_replay
from factorlab.research.multi_mechanism import walk_forward_dates


def run(args):
    definition = json.loads(args.config.read_text())
    contract = definition['contract']
    if json.loads((args.economic_root/'contract.json').read_text()) != definition:
        raise ValueError('adverse replay requires the unchanged economic contract')
    start, end = map(pd.Timestamp, contract['historical_scope'].split('/'))
    expected = walk_forward_dates(start, end, contract['walk_forward'])
    lock_paths = sorted(args.economic_root.glob('fold-*/economic-validation-lock.json'))
    locks = [json.loads(path.read_text()) for path in lock_paths]
    if [lock['fold'] for lock in locks] != expected:
        raise ValueError('adverse replay requires every frozen walk-forward fold')
    panel = load_public_panel(args.data)
    sources = prepare_execution_panel(panel, *contract['historical_scope'].split('/'))
    bars, funding, rules = ({s: source[s] for s in definition['eligible_symbols']}
                            for source in sources[:3])
    case = next(c for c in contract['cost_cases'] if c['id'] == 'adverse_funding')
    args.output.mkdir(parents=True, exist_ok=False)
    reports = []
    for path, lock in zip(lock_paths, locks):
        fold = lock['fold']
        for rank, selected in enumerate(lock['selected'], 1):
            target = pd.read_parquet(path.parent/(selected['id']+'-targets.parquet'))
            result = replay_window(bars, funding, rules, target, fold['test'], definition, case)
            root = args.output/fold['id']/selected['id']/case['id']
            save_replay(root, result)
            audit = audit_replay(result, funding, capital=contract['portfolio']['initial_capital_usdt'],
                start=fold['test'][0], end=fold['test'][1],
                tolerance=contract['independent_audit']['tolerance_usdt'],
                adverse_hourly_rate_shift=case['adverse_hourly_rate_shift'])
            (root/'audit.json').write_text(json.dumps(audit, indent=2))
            reports.append(dict(fold=fold['id'], validation_rank=rank, id=selected['id'],
                                audit_passed=audit['passed'], **result['metrics']))
            if not audit['passed']:
                raise ValueError(f'adverse funding independent audit failed: {root}')
        print(json.dumps(dict(fold=fold['id'], selected_paths=len(lock['selected']))), flush=True)
    (args.output/'summary.json').write_text(json.dumps(dict(paths=reports,
        selection='UNCHANGED_PRETEST_VALIDATION_LOCK', adverse_funding_complete=True), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'economic-root', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
