"""Run a frozen basis account from explicit paired-input manifest paths."""
import argparse
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path

import pandas as pd

from factorlab.research.p16_basis_carry import VARIANTS, run


def frame(path, time_column):
    path = Path(path)
    value = pd.read_parquet(path) if path.suffix == '.parquet' else pd.read_csv(path)
    if time_column in value:
        value.index = pd.to_datetime(value.pop(time_column), utc=True)
    else:
        value.index = pd.to_datetime(value.index, utc=True)
    return value.sort_index()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', required=True)
    parser.add_argument('--inputs', required=True)
    parser.add_argument('--window', choices=('research', 'validation', 'test'), required=True)
    parser.add_argument('--variant', choices=VARIANTS, required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    protocol = json.loads(Path(args.protocol).read_text(encoding='utf-8'))
    if protocol['status'] != 'FROZEN':
        raise ValueError('freeze the protocol before computing candidate outcomes')
    config = protocol['basis_carry']
    expected = dict(capital_usdt=10000, spot_initial_cash_usdt=5000,
        perpetual_initial_cash_usdt=5000, per_leg_target_fraction_of_total_capital=.4,
        hedges=5, holding_hours=72, funding_lookback_hours=168, wallet_transfers=False)
    if any(config[k] != v for k, v in expected.items()):
        raise ValueError('protocol does not match the frozen implemented basis policy')
    inputs = json.loads(Path(args.inputs).read_text(encoding='utf-8'))
    spot = {s: frame(row['spot_bars'], 'open_time') for s, row in inputs['assets'].items()}
    perp = {s: frame(row['perpetual_bars'], 'open_time') for s, row in inputs['assets'].items()}
    funding = {s: pd.read_csv(row['funding']) for s, row in inputs['assets'].items()}
    spot_rules = {s: row['spot_rules'] for s, row in inputs['assets'].items()}
    perp_rules = {s: row['perpetual_rules'] for s, row in inputs['assets'].items()}
    eligible = frame(inputs['eligibility'], 'open_time')
    for s in spot:
        columns = ['open', 'high', 'low', 'close', 'volume']
        spot[s] = spot[s][columns].apply(pd.to_numeric)
        perp[s] = perp[s][columns].apply(pd.to_numeric)
        if not eligible[s].isin([True, False, 0, 1]).all():
            raise ValueError('eligibility must contain boolean/0/1 values')
    start, exclusive_end = config['windows_fixed_before_outcomes'][args.window]
    result = run(spot, perp, funding, spot_rules, perp_rules, eligible,
                 start, exclusive_end, args.variant, **inputs['execution'])
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    for key in ('daily', 'fills', 'weights', 'hedge_mismatch_after_fills'):
        result[key].to_csv(output / (key + '.csv'))
    for key in ('summary', 'capital_policy', 'residuals', 'execution_constraints', 'selections', 'snapshots', 'audit'):
        (output / (key + '.json')).write_text(json.dumps(result[key], default=lambda value: asdict(value) if is_dataclass(value) else str(value), indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
