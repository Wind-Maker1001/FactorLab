"""Summarize independently executed funding-carry accounts and sleeve risks."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import pandas as pd

from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_neutrality import performance
from factorlab.research.funding_carry import price_attribution
from factorlab.research.monte_carlo import _loss_tail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replays', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for batch in args.replays:
        for root in sorted(batch.iterdir()):
            daily = pd.read_csv(root / 'daily.csv', index_col=0, parse_dates=True)
            fills = pd.read_csv(root / 'fills.csv')
            audit = json.loads((root / 'independent-audit.json').read_text())
            terminal = json.loads((root / 'terminal.json').read_text())
            contributions = pd.Series(json.loads((root / 'attribution.json').read_text()), dtype=float)
            stats = performance(daily['return'])
            var, cvar = _loss_tail(-daily['return'].to_numpy(), .95)
            prices = price_attribution(fills)
            for side in prices.index:
                prices.loc[side, 'funding'] = audit['side_attribution'][side]['funding']
            prices['net_pnl'] = prices.actual_price_pnl + prices.funding - prices.fees
            prices.to_csv(args.output / (batch.name + '-' + root.name + '-sides.csv'))
            rows.append(dict(case=batch.name, identity=root.name, **stats,
                var95_daily_loss=var, cvar95_daily_loss=cvar,
                mean_gross=float(daily.gross.mean()), mean_net=float(daily.net.mean()),
                max_gross=float(daily.gross.max()),
                traded_notional_over_initial_capital=float((fills.quantity*fills.reference_price).sum()/10000),
                actual_price_pnl=float(prices.actual_price_pnl.sum()),
                funding=float(prices.funding.sum()), fees=float(prices.fees.sum()),
                slippage=float(prices.slippage.sum()),
                largest_absolute_asset_share=float(contributions.abs().max()/contributions.abs().sum()),
                largest_absolute_asset=contributions.abs().idxmax(),
                largest_positive_asset_pnl=float(contributions.max()),
                worst_asset_pnl=float(contributions.min()),
                worst_daily_return=float(daily['return'].min()),
                final_equity=terminal['equity'], independent_audit=audit['passed']))
    pd.DataFrame(rows).to_csv(args.output / 'account-risk-summary.csv', index=False)
    write_json(args.output / 'account-risk-summary.json', rows)
    print(json.dumps(rows), flush=True)


if __name__ == '__main__':
    main()
