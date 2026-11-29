"""Execute matched dynamic benchmarks under the frozen economic contract."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_benchmarks import benchmark_targets
from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_economics import replay_window, save_replay


def run(args):
    definition = json.loads(args.config.read_text(encoding='utf-8'))
    contract = definition['contract']
    panel = load_public_panel(args.data)
    symbols = definition['eligible_symbols']
    settings = contract['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')})
    index = allowed.index[allowed.index.hour == contract['factor_processing']['decision_hour_utc']]
    start, end = map(pd.Timestamp, contract['historical_scope'].split('/'))
    index = index[(index >= start) & (index < end)]
    targets = benchmark_targets(panel, allowed, symbols, index,
        gross=contract['portfolio']['target_gross'])
    all_bars, all_funding, all_rules, _ = prepare_execution_panel(panel, start, end)
    bars, funding, rules = ({s: source[s] for s in symbols} for source in (all_bars, all_funding, all_rules))
    locks = json.loads((args.factor_root/'validation-locks.json').read_text(encoding='utf-8'))
    args.output.mkdir(parents=True, exist_ok=True)
    for lock in locks:
        fold = lock['fold']
        for name, weights in targets.items():
            for case in contract['cost_cases']:
                if args.case and case['id'] != args.case:
                    continue
                root = args.output/fold['id']/name/case['id']
                if (root/'audit.json').exists():
                    continue
                result = replay_window(bars, funding, rules, weights, fold['test'], definition, case)
                audit = audit_replay(result, funding,
                    capital=contract['portfolio']['initial_capital_usdt'],
                    start=fold['test'][0], end=fold['test'][1],
                    tolerance=contract['independent_audit']['tolerance_usdt'],
                    adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.))
                save_replay(root, result)
                (root/'audit.json').write_text(json.dumps(audit, indent=2), encoding='utf-8')
                if not audit['passed']:
                    raise ValueError(f'independent benchmark audit failed: {root}')
        print(json.dumps(dict(fold=fold['id'], dynamic_benchmarks=len(targets), case=args.case or 'all')), flush=True)
    (args.output/'scope.json').write_text(json.dumps(dict(dynamic_benchmarks_complete=not args.case,
        bh_lifecycles_complete=False, adverse_funding_complete=args.case in (None, 'adverse_funding'),
        scope='CONDITIONAL_EXECUTION_SUBSET_NOT_WHOLE_UNIVERSE'), indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'factor-root', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--case', choices=['base', 'double_cost', 'execution_stress', 'adverse_funding'])
    run(parser.parse_args())
