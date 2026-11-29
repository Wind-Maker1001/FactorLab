"""Descriptive asset, side, exposure and time concentration of frozen rank tracks."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel


def run(args):
    definition = json.loads(args.config.read_text())
    contract = definition['contract']
    panel = load_public_panel(args.data)
    _, sources, _, _ = prepare_execution_panel(panel, *contract['historical_scope'].split('/'))
    funding = {s: sources[s] for s in definition['eligible_symbols']}
    paths, assets, daily_rows, sides = [], [], [], []
    for lock_path in sorted(args.economic_root.glob('fold-*/economic-validation-lock.json')):
        lock = json.loads(lock_path.read_text())
        fold = lock['fold']
        market = pd.read_csv(args.benchmarks/fold['id']/'DYNAMIC_EQUAL_WEIGHT'/'base'/'daily.csv',
                             index_col=0, parse_dates=True)['return']
        for rank, selected in enumerate(lock['selected'], 1):
            for case in contract['cost_cases']:
                root = (args.adverse_root if case['id'] == 'adverse_funding' else args.economic_root)
                root = root/fold['id']/selected['id']/case['id']
                daily = pd.read_csv(root/'daily.csv', index_col=0, parse_dates=True)
                fills = pd.read_csv(root/'fills.csv')
                fills['timestamp'] = pd.to_datetime(fills.timestamp, utc=True)
                terminal = json.loads((root/'terminal.json').read_text())
                summary = json.loads((root/'summary.json').read_text())
                quantities = {}
                for fill in fills.itertuples():
                    quantities[fill.symbol] = quantities.get(fill.symbol, Decimal(0))+Decimal(str(fill.quantity))*(
                        1 if fill.side == 'BUY' else -1)
                residuals = {s: float(q) for s, q in quantities.items() if q}
                audit = audit_replay(dict(fills=fills, terminal=terminal, metrics=summary, residuals=residuals),
                    funding, capital=contract['portfolio']['initial_capital_usdt'],
                    start=fold['test'][0], end=fold['test'][1],
                    tolerance=contract['independent_audit']['tolerance_usdt'],
                    adverse_hourly_rate_shift=case.get('adverse_hourly_rate_shift', 0.))
                if not audit['passed']:
                    raise ValueError(f'attribution audit failed: {root}')
                identity = dict(fold=fold['id'], rank=rank, case=case['id'], id=selected['id'])
                for side, amounts in audit['side_attribution'].items():
                    sides.append(dict(**identity, side=side, **amounts))
                attribution = json.loads((root/'attribution.json').read_text())
                for symbol, pnl in attribution.items():
                    assets.append(dict(**identity, symbol=symbol, net_pnl=pnl))
                slippage = float(fills['slippage_usdt'].sum())
                snapshots = pd.read_parquet(root/'snapshots.parquet')
                opened = snapshots.loc[snapshots.phase.eq('open')]
                exposure = opened[['long_notional', 'short_notional', 'net_notional']].div(opened.equity, axis=0)
                paths.append(dict(**identity, **summary, slippage_usdt=slippage,
                    mean_long=float(exposure.long_notional.mean()), mean_short=float(exposure.short_notional.mean()),
                    mean_net_hourly=float(exposure.net_notional.mean()),
                    max_abs_net=float(exposure.net_notional.abs().max()),
                    attribution_error_usdt=abs(sum(attribution.values())-(terminal['equity']-
                        contract['portfolio']['initial_capital_usdt']))))
                for time, row in daily.iterrows():
                    daily_rows.append(dict(**identity, timestamp=time.isoformat(), return_value=row['return'],
                        market_control_return=market.loc[time], net=row['net'], gross=row['gross']))
    args.output.mkdir(parents=True, exist_ok=False)
    pd.DataFrame(paths).to_csv(args.output/'path-attribution.csv', index=False)
    pd.DataFrame(assets).to_csv(args.output/'asset-attribution.csv', index=False)
    pd.DataFrame(sides).to_csv(args.output/'side-attribution.csv', index=False)
    daily = pd.DataFrame(daily_rows)
    daily.to_csv(args.output/'daily-exposure-returns.csv', index=False)
    concentration = []
    for (rank, case), group in daily.groupby(['rank', 'case']):
        values = group[['return_value', 'market_control_return']].dropna()
        design = np.column_stack([np.ones(len(values)), values.market_control_return])
        alpha, beta = np.linalg.lstsq(design, values.return_value, rcond=None)[0]
        returns = values.return_value
        ordered = returns.sort_values()
        tail = max(1, int(np.ceil(len(returns)*.05)))
        item = dict(rank=int(rank), case=case, days=len(returns),
            descriptive_control_beta=float(beta), descriptive_daily_alpha=float(alpha),
            worst_5pct_compound=float((1+ordered.iloc[:tail]).prod()-1),
            best_5pct_compound=float((1+ordered.iloc[-tail:]).prod()-1),
            without_best_5pct_compound=float((1+ordered.iloc[:-tail]).prod()-1),
            up_control_days_mean=float(values.loc[values.market_control_return.gt(0), 'return_value'].mean()),
            down_control_days_mean=float(values.loc[values.market_control_return.le(0), 'return_value'].mean()))
        concentration.append(item)
    (args.output/'concentration.json').write_text(json.dumps(dict(tracks=concentration,
        inference='DESCRIPTIVE_NOT_PROMOTION_EVIDENCE',
        beta_control='MATCHED_DYNAMIC_EQUAL_WEIGHT_NET_RETURN_NOT_EXCHANGE_MARKET_INDEX',
        side_pnl='REALIZED_PRICE_PNL_MINUS_FEES_PLUS_FUNDING; RESIDUAL_UNREALIZED_EXCLUDED'), indent=2))
    print(json.dumps(dict(paths=len(paths), independent_audits_passed=True,
        max_asset_attribution_error_usdt=max(p['attribution_error_usdt'] for p in paths))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'economic-root', 'adverse-root', 'benchmarks', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
