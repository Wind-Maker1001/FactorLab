"""Descriptive validation-selected mechanism tracks; never replace the frozen finalists."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_checkpoint import load_completed
from factorlab.research.cross_sectional_combinations import combine_scores
from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_economics import replay_window, save_replay
from factorlab.research.cross_sectional_factors import forward_labels
from factorlab.research.cross_sectional_portfolios import construct_targets


def run(args):
    definition = json.loads(args.config.read_text())
    contract = definition['contract']
    panel = load_public_panel(args.data)
    symbols = definition['eligible_symbols']
    sources = prepare_execution_panel(panel, *contract['historical_scope'].split('/'))
    bars, funding, rules = ({s: source[s] for s in symbols} for source in sources[:3])
    close = panel.field('close').reindex(columns=symbols)
    returns = close.pct_change(fill_method=None)
    volatility = returns.rolling(168, min_periods=168).std()
    settings = contract['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')})
    market = returns.where(allowed.reindex_like(close)).mean(axis=1)
    beta = returns.rolling(720, min_periods=720).cov(market).div(
        market.rolling(720, min_periods=720).var(), axis=0)
    labels = forward_labels(panel, 1).reindex(columns=symbols)
    scores = {p.stem: pd.read_parquet(p).reindex(columns=symbols)
              for p in (args.factor_root/'scores').glob('*.parquet')}
    candidates = {c['id']: c for c in definition['candidates']}
    locks = json.loads((args.factor_root/'validation-locks.json').read_text())
    args.output.mkdir(parents=True, exist_ok=False)
    records = []
    for lock in locks:
        fold = lock['fold']
        original = args.economic_root/fold['id']
        completed, _ = load_completed(original)
        valid = [r for r in completed.values() if r['fully_liquidated'] and not r['default']]
        groups = {
            'best-single': [r for r in valid if not r['signal'].startswith('multi-')],
            'best-combination': [r for r in valid if r['signal'].startswith('multi-')],
        }
        for method in sorted({c['parameters']['method'] for c in candidates.values()}):
            groups['method-'+method] = [r for r in valid
                if candidates[r['candidate']]['parameters']['method'] == method]
        chosen = {name: sorted(rows, key=lambda r: (-r['net_return'], r['id']))[0]
                  for name, rows in groups.items() if rows}
        root = args.output/fold['id']
        root.mkdir()
        (root/'diagnostic-validation-lock.json').write_text(json.dumps(dict(
            fold=fold, selected=chosen, inference='DESCRIPTIVE_NOT_CANDIDATE_SELECTION'), indent=2))
        needed = {r['signal'] for r in chosen.values()}
        signals = {item['id']: scores[item['score']]*item['direction'] for item in lock['factors']
                   if item['id'] in needed}
        for method in definition['combinations']:
            if 'multi-'+method in needed:
                signals['multi-'+method], _ = combine_scores(scores, lock['factors'], fold, labels,
                    method=method, alpha=contract['portfolio']['ridge_alpha'])
        targets = {}
        for name, selected in chosen.items():
            identity = selected['id']
            if identity not in targets:
                signal = signals[selected['signal']]
                targets[identity] = construct_targets(signal, volatility.reindex(signal.index),
                    beta.reindex(signal.index), **candidates[selected['candidate']]['parameters'])
            for case in contract['cost_cases']:
                path = root/identity/case['id']
                existing = (args.adverse_root if case['id'] == 'adverse_funding'
                            else args.economic_root)/fold['id']/identity/case['id']
                if (existing/'summary.json').exists():
                    path = existing
                elif not (path/'audit.json').exists():
                    result = replay_window(bars, funding, rules, targets[identity], fold['test'], definition, case)
                    save_replay(path, result)
                    audit = audit_replay(result, funding,
                        capital=contract['portfolio']['initial_capital_usdt'],
                        start=fold['test'][0], end=fold['test'][1],
                        tolerance=contract['independent_audit']['tolerance_usdt'],
                        adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.))
                    (path/'audit.json').write_text(json.dumps(audit, indent=2))
                    if not audit['passed']:
                        raise ValueError(f'diagnostic audit failed: {path}')
                records.append(dict(fold=fold['id'], track=name, id=identity, case=case['id'],
                                    path=str(path.resolve())))
        print(json.dumps(dict(fold=fold['id'], diagnostic_tracks=len(chosen))), flush=True)
    (args.output/'paths.json').write_text(json.dumps(records, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'factor-root', 'economic-root', 'adverse-root', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
