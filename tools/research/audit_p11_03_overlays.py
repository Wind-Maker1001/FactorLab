"""Independent FIFO, cash and event-time funding checks of supplemental overlay cells."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import numpy as np
import pandas as pd

from factorlab.experiments.grid_exposure_benchmark import fifo_control
from factorlab.research.automatic import write_json
from factorlab.research.multi_mechanism import load_panel


def audit(source, definition, data, output):
    source = Path(source)
    frozen = json.loads(Path(definition).read_text())
    original = frozen['original']
    bars, funding = load_panel(data, original)
    cells = pd.read_csv(source/'cells.csv')
    valid = cells[cells.status.eq('SUCCEEDED')].reset_index(drop=True)
    if valid.empty:
        raise ValueError('No successful cells to independently audit')
    rng = np.random.default_rng(130363)
    random = set(rng.choice(len(valid), min(8, len(valid)), replace=False).tolist())
    extrema = {int(valid.net_return.idxmin()), int(valid.net_return.idxmax())}
    stress = set(valid.index[valid['case'].eq('execution_stress')][:4].tolist())
    records = []
    for idx in sorted(random | extrema | stress):
        row = valid.iloc[idx]
        root = source/row.relative_path
        fills = pd.read_csv(root/'fills.csv', parse_dates=['timestamp'])
        daily = pd.read_csv(root/'daily.csv', index_col=0, parse_dates=True)
        fold = next(f for f in original['folds'] if f['id'] == row.fold)
        start, end = map(pd.Timestamp, fold['test'])
        pnl, settled, realized, paid_fees = 0., 0., 0., 0.
        residuals = {}
        for symbol, frame in bars.items():
            group = fills[fills.symbol.eq(symbol)].rename(columns={
                'quantity': 'executed_shares', 'price': 'execution_price'})
            mark = float(frame.loc[frame.index < end, 'close'].iloc[-1])
            fifo = fifo_control(group, mark)
            pnl += fifo['sold_fifo_net'] + fifo['residual_net']
            # Independently track moving-average entry for derivative cash P&L.
            quantity, basis = 0., 0.
            for fill in group.itertuples():
                q, price = float(fill.executed_shares), float(fill.execution_price)
                paid_fees += float(fill.fee)
                if fill.side == 'BUY':
                    basis = (quantity*basis + q*price)/(quantity+q)
                    quantity += q
                else:
                    realized += q*(price-basis)
                    quantity -= q
            residuals[symbol] = quantity
            for event in funding[symbol].loc[lambda f: (f.timestamp >= start) & (f.timestamp < end)].itertuples():
                prior = group.loc[group.timestamp < event.timestamp]
                held = prior.executed_shares.where(prior.side.eq('BUY'), -prior.executed_shares).sum()
                settled -= float(held)*float(event.mark)*float(event.rate)
        expected_nav = original['initial_capital_usdt'] + pnl + settled
        expected_cash = original['initial_capital_usdt'] + realized - paid_fees + settled
        actual = daily.iloc[-1]
        nav_error = abs(expected_nav-float(actual.equity))
        cash_error = abs(expected_cash-float(actual.cash))
        funding_error = abs(settled-float(actual.funding))
        records.append(dict(fold=row.fold, base_id=row.base_id, arm=row.arm, case=row['case'],
            relative_path=row.relative_path, random_sample=idx in random,
            extreme_sample=idx in extrema, stress_sample=idx in stress,
            independent_terminal_nav=expected_nav, independent_terminal_cash=expected_cash,
            independent_funding=settled, independent_residuals=residuals,
            nav_absolute_error=nav_error, cash_absolute_error=cash_error,
            funding_absolute_error=funding_error,
            passed=max(nav_error, cash_error, funding_error) <= 1e-6))
    result = dict(method='Existing FIFO plus separately reconstructed derivative cash and funding',
        seed=130363, sampling='Random plus purposeful extrema/stress, not a probability estimate',
        tolerance_usdt=1e-6, cases=records, passed=all(x['passed'] for x in records))
    write_json(output, result)
    if not result['passed']:
        raise ValueError('Independent overlay cash/FIFO/funding reconciliation failed')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'definition', 'data', 'output'):
        parser.add_argument('--'+name, required=True, type=Path)
    args = parser.parse_args()
    audit(args.source, args.definition, args.data, args.output)
