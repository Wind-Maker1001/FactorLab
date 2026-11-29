"""Audit persisted historical cross-sectional fills against independent ledgers."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel


def run(args):
    definition = json.loads(args.config.read_text(encoding='utf-8'))
    panel = load_public_panel(args.data)
    _, all_funding, _, _ = prepare_execution_panel(panel, *definition['contract']['historical_scope'].split('/'))
    funding = {symbol: all_funding[symbol] for symbol in definition['eligible_symbols']}
    reports = []
    for lock_path in sorted(args.results.glob('fold-*/economic-validation-lock.json')):
        lock = json.loads(lock_path.read_text(encoding='utf-8'))
        for selected in lock['selected']:
            for case in definition['contract']['cost_cases']:
                root = lock_path.parent/selected['id']/case['id']
                if not (root/'attribution.json').exists():
                    continue
                fills = pd.read_csv(root/'fills.csv')
                fills['timestamp'] = pd.to_datetime(fills.timestamp, utc=True)
                terminal = json.loads((root/'terminal.json').read_text(encoding='utf-8'))
                summary = json.loads((root/'summary.json').read_text(encoding='utf-8'))
                snapshots = pd.read_parquet(root/'snapshots.parquet')
                final_snapshots = snapshots.loc[snapshots.phase.eq('terminal')]
                if len(final_snapshots) != 1:
                    raise ValueError(f'expected one terminal snapshot: {root}')
                if final_snapshots.iloc[0].cash != terminal['cash']:
                    raise ValueError(f'terminal snapshot differs from receipt: {root}')
                # Final positions are reconstructed from signed fills, independently
                # of the broker; this also supports explicit residual inventory.
                quantities = {}
                for fill in fills.itertuples():
                    change = Decimal(str(fill.quantity))*(1 if fill.side == 'BUY' else -1)
                    quantities[fill.symbol] = quantities.get(fill.symbol, Decimal(0))+change
                residuals = {s: float(q) for s, q in quantities.items() if q}
                result = dict(fills=fills, terminal=terminal,
                    metrics=dict(fees=summary['fees'], funding=summary['funding']), residuals=residuals)
                report = audit_replay(result, funding,
                    capital=definition['contract']['portfolio']['initial_capital_usdt'],
                    start=lock['fold']['test'][0], end=lock['fold']['test'][1],
                    tolerance=definition['contract']['independent_audit']['tolerance_usdt'])
                reports.append(dict(path=str(root.relative_to(args.results)), **report))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/'paths.json').write_text(json.dumps(reports, indent=2), encoding='utf-8')
    summary = dict(audited_paths=len(reports), failed_paths=sum(not row['passed'] for row in reports),
        all_audited_paths_pass=bool(reports) and all(row['passed'] for row in reports),
        entire_study_audit_complete=False)
    (args.output/'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'results', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
