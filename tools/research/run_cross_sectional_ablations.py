"""Paid-account ablations of the primary frozen rank; no retuning or promotion selection."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_economics import replay_window, save_replay
from factorlab.research.multi_mechanism import walk_forward_dates


def run(args):
    definition = json.loads(args.config.read_text())
    contract = definition['contract']
    if json.loads((args.economic_root/'contract.json').read_text()) != definition:
        raise ValueError('ablations require the unchanged economic contract')
    paths = sorted(args.economic_root.glob('fold-*/economic-validation-lock.json'))
    locks = [json.loads(path.read_text()) for path in paths]
    start, end = map(pd.Timestamp, contract['historical_scope'].split('/'))
    if [lock['fold'] for lock in locks] != walk_forward_dates(start, end, contract['walk_forward']):
        raise ValueError('ablations require all frozen folds')
    panel = load_public_panel(args.data)
    settings = contract['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')})
    volatility = panel.field('close').pct_change(fill_method=None).rolling(168, min_periods=168).std()
    sources = prepare_execution_panel(panel, start, end)
    bars, funding, rules = ({s: source[s] for s in definition['eligible_symbols']} for source in sources[:3])
    args.output.mkdir(parents=True, exist_ok=False)
    records, tracks = [], {}
    for path, lock in zip(paths, locks):
        fold = lock['fold']
        if not lock['selected']:
            raise ValueError('primary-rank ablations unavailable without a locked primary candidate')
        selected = lock['selected'][0]
        original = pd.read_parquet(path.parent/(selected['id']+'-targets.parquet'))
        scenarios = dict(long_side=original.clip(lower=0), short_side=original.clip(upper=0))
        for name, excluded in [('without_btc', ['BTCUSDT']), ('without_eth', ['ETHUSDT']),
                               ('without_btc_eth', ['BTCUSDT', 'ETHUSDT'])]:
            target = original.copy()
            target.loc[:, target.columns.intersection(excluded)] = 0.
            scenarios[name] = target
        if args.gross_controls:
            admitted = allowed.reindex(index=original.index, columns=original.columns).fillna(False)
            equal = admitted.astype(float)
            inverse = (1/volatility.reindex_like(original)).where(admitted).where(
                volatility.reindex_like(original).gt(0)).fillna(0.)
            gross = original.abs().sum(axis=1)
            scenarios = {name: raw.div(raw.sum(axis=1).replace(0., float('nan')), axis=0).mul(
                gross, axis=0).fillna(0.) for name, raw in (
                    ('target_gross_equal_weight', equal), ('target_gross_inverse_volatility', inverse))}
        for name, target in scenarios.items():
            for case in contract['cost_cases']:
                result = replay_window(bars, funding, rules, target, fold['test'], definition, case)
                root = args.output/fold['id']/name/case['id']
                save_replay(root, result)
                audit = audit_replay(result, funding, capital=contract['portfolio']['initial_capital_usdt'],
                    start=fold['test'][0], end=fold['test'][1],
                    tolerance=contract['independent_audit']['tolerance_usdt'],
                    adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.))
                (root/'audit.json').write_text(json.dumps(audit, indent=2))
                if not audit['passed']:
                    raise ValueError(f'ablation independent audit failed: {root}')
                tracks.setdefault((name, case['id']), []).append(result['daily']['return'])
                records.append(dict(fold=fold['id'], scenario=name, case=case['id'],
                    original_id=selected['id'], audit_passed=True, **result['metrics']))
        print(json.dumps(dict(fold=fold['id'], ablation_paths=len(scenarios)*len(contract['cost_cases']))), flush=True)
    summaries = []
    for (name, case), parts in tracks.items():
        values = pd.concat(parts).sort_index()
        if not values.index.is_unique:
            raise ValueError('ablation dates overlap')
        complete = values.notna().all()
        summaries.append(dict(scenario=name, case=case, days=len(values), valid_days=int(values.notna().sum()),
            compounded_return=float((1+values).prod()-1) if complete else None))
        values.to_csv(args.output/(name+'-'+case+'-returns.csv'))
    (args.output/'summary.json').write_text(json.dumps(dict(paths=records, tracks=summaries,
        primary_validation_rank=1, gross_rescaled=False,
        interpretation='DESCRIPTIVE_TARGET_GROSS_MATCH_NOT_NET_BETA_OR_REALIZED_EXPOSURE_MATCH' if args.gross_controls
            else 'DESCRIPTIVE_ACCOUNT_REPLAY_NOT_EXPOSURE_MATCHED_ALPHA_OR_NEW_CANDIDATE',
        position_selection='CAUSAL_ELIGIBLE_LONG_ONLY_CONTROLS_SAME_REQUESTED_GROSS' if args.gross_controls
            else 'ORIGINAL_TARGETS_WITH_SIDES_OR_NAMED_ASSETS_ZEROED_NO_RESELECTION'), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'economic-root', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--gross-controls', action='store_true')
    run(parser.parse_args())
