"""Matched fold-start BH lifecycles using existing paid-exit account policies."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_economics import save_replay
from factorlab.research.multi_mechanism_execution import replay


def run(args):
    definition = json.loads(args.config.read_text())
    contract = definition['contract']
    panel = load_public_panel(args.data)
    bars, funding, rules, _ = prepare_execution_panel(panel, *contract['historical_scope'].split('/'))
    settings = contract['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')})
    locks = json.loads((args.factor_root/'validation-locks.json').read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    reports = []
    for lock in locks:
        fold = lock['fold']
        start, end = map(pd.Timestamp, fold['test'])
        decision = start-pd.Timedelta(hours=1)
        symbols = [s for s in definition['eligible_symbols'] if allowed.loc[decision, s]]
        # Only fold-start eligibility determines membership; later listings are
        # not substituted into a buy-and-hold benchmark.
        grid = pd.date_range(start, end-pd.Timedelta(hours=1), freq='h')
        observed = {s: bars[s].reindex(grid) for s in symbols}
        for symbol, frame in observed.items():
            if frame.isna().any().any():
                raise ValueError(f'BH requires unresolved held-history valuation: {symbol} {fold["id"]}')
        scoped_funding = {s: funding[s] for s in symbols}
        scoped_rules = {s: rules[s] for s in symbols}
        for lifecycle in ('BH-A', 'BH-B'):
            # P11-05's frozen 80% opening gross applies to both lifecycle policies.
            target = pd.DataFrame(contract['portfolio']['target_gross']/len(symbols),
                                  index=[decision], columns=symbols)
            for case in contract['cost_cases']:
                if args.case and case['id'] != args.case:
                    continue
                costs = contract['execution']
                result = replay(observed, target, scoped_funding, scoped_rules, start,
                    end-pd.Timedelta(hours=1), capital=contract['portfolio']['initial_capital_usdt'],
                    fee_rate=costs['fee_rate']*case['fee_multiplier'],
                    slippage_bps=costs['slippage_bps']*case['slippage_multiplier'],
                    participation=costs['participation']*case['capacity_multiplier'],
                    fill_ratio=case['fill_ratio'], delay_bars=case['delay_bars'], lifecycle=lifecycle,
                    adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.))
                root = args.output/fold['id']/lifecycle/case['id']
                save_replay(root, result)
                audit = audit_replay(result, scoped_funding,
                    capital=contract['portfolio']['initial_capital_usdt'], start=start, end=end,
                    tolerance=contract['independent_audit']['tolerance_usdt'],
                    adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.))
                (root/'audit.json').write_text(json.dumps(audit, indent=2))
                reports.append(dict(fold=fold['id'], lifecycle=lifecycle, case=case['id'],
                    symbols=symbols, audit_passed=audit['passed'], termination=result['terminal']['termination']))
                if not audit['passed']:
                    raise ValueError(f'BH independent audit failed: {root}')
        print(json.dumps(dict(fold=fold['id'], case=args.case or 'all')), flush=True)
    (args.output/'summary.json').write_text(json.dumps(dict(paths=reports,
        adverse_funding_complete=args.case in (None, 'adverse_funding'), initial_gross=.8), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'factor-root', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--case', choices=['base', 'double_cost', 'execution_stress', 'adverse_funding'])
    run(parser.parse_args())
