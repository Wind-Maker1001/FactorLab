"""Reproduce P19-04 local evidence through the registered workload implementation."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


def prepare(package, output):
    from factorlab.experiments.strategy_workloads import save_market_inputs
    from factorlab.research.external_validation.config import WindowSpec
    from factorlab.research.external_validation.replay import load_market_panel
    window = WindowSpec('p19-04-target', '2023-01-01', '2026-11-23',
                        'fixtures/target', 'fixtures/target/benchmark.parquet',
                        'HISTORICAL_REUSE', False)
    market = load_market_panel(package, window)
    quality = {}
    for name in ('opening', 'high', 'low', 'close', 'volume'):
        frame = getattr(market, name)
        quality[name] = dict(shape=list(frame.shape), missing=int(frame.isna().sum().sum()),
                             nonpositive=int((frame <= 0).sum().sum()))
    quality['dates'] = [str(market.close.index[0]), str(market.close.index[-1])]
    valid = market.close.notna()
    quality['invalid_ohlc'] = int(((market.low > np.minimum(market.opening, market.close)) |
                                 (market.high < np.maximum(market.opening, market.close))).sum().sum())
    quality['partial_ohlcv'] = int(sum((getattr(market, name).notna() != valid).sum().sum()
                                      for name in ('opening', 'high', 'low', 'volume')))
    corrections = []
    for field, boundary in (('high', np.maximum(market.opening, market.close)),
                            ('low', np.minimum(market.opening, market.close))):
        frame = getattr(market, field)
        bad = frame < boundary if field == 'high' else frame > boundary
        for i, j in zip(*np.where(bad)):
            old, new = float(frame.iat[i, j]), float(boundary.iat[i, j])
            if abs(old - new) > abs(np.spacing(new)) or frame.index[i] >= pd.Timestamp(window.start):
                raise ValueError('Only one-ULP pre-evaluation boundary normalization is authorized')
            corrections.append(dict(date=str(frame.index[i]), symbol=str(frame.columns[j]),
                                    field=field, original=old, normalized=new))
            frame.iat[i, j] = new
    quality['warmup_boundary_normalizations'] = corrections
    output.mkdir(parents=True)
    (output / 'input-quality.json').write_text(json.dumps(quality, indent=2) + '\n')
    save_market_inputs(market, window, output / 'inputs', strategies=('v179', 'v182'),
                       execution=dict(initial_capital=300000., fee_rate=.001,
                                      slippage_bps=0., rebalance_deadband=.005,
                                      volume_cap_ratio=.001, fill_ratio=1., execution_delay_days=0,
                                      open_price_mode='float64', gross_cap=.9))
    print(json.dumps(quality), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--package', type=Path)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--paths', type=int, default=2)
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--seed', type=int, default=1904)
    parser.add_argument('--output-level', default='summary', choices=('summary', 'standard', 'full'))
    args = parser.parse_args()
    if args.package:
        prepare(args.package, args.output)
    else:
        from factorlab.experiments.permutation_workloads import run_permutation_replay
        result = run_permutation_replay(args.inputs / 'definition.json', args.inputs / 'market.npz',
            args.output, paths=args.paths, workers=args.workers, seed=args.seed,
            output_level=args.output_level)
        print(json.dumps(dict(status=result['status'], observed=result['observed'],
                              family=result['family'], performance=result['performance'])), flush=True)


if __name__ == '__main__':
    main()
