"""Frozen Grid path experiment on its exact historical snapshot."""
import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from factorlab.experiments.grid_permutation import load_frozen_market, read_frozen, replay_grid
from factorlab.experiments.grid_monte_carlo import _peak_rss_bytes
from factorlab.research.permutation import empirical_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--paths', type=int, default=100)
    parser.add_argument('--seed', type=int, default=1904)
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    frozen = read_frozen(args.config)
    market, identity = load_frozen_market(args.snapshot, frozen)
    bounds = dict(start=str(market.close.index[0]), end=str(market.close.index[-1]))
    start = perf_counter()
    actual = replay_grid(market, frozen, seed=args.seed, path_id=0, variant=None,
                         data_identity=identity, **bounds)
    observed = dict(net_return=actual['statistics']['net_return'],
                    negative_max_drawdown=-actual['statistics']['max_drawdown'])
    ledger = []
    for variant in ('joint_bar', 'independent_template'):
        for path_id in range(args.paths):
            started = perf_counter()
            try:
                result = replay_grid(market, frozen, seed=args.seed, path_id=path_id,
                                     variant=variant, data_identity=identity, **bounds)
                row = dict(path_id=path_id, variant=variant, status='completed', statistics=dict(
                    net_return=result['statistics']['net_return'],
                    negative_max_drawdown=-result['statistics']['max_drawdown']),
                    totals=result['result']['totals'])
            except Exception as error:
                row = dict(path_id=path_id, variant=variant, status='failed', statistics={},
                           reason=str(error), error_type=type(error).__name__)
            row['wall_seconds'] = perf_counter() - started
            ledger.append(row)
    reports = {variant: empirical_report(observed, [r for r in ledger if r['variant'] == variant],
        seed=args.seed, null_hypothesis=variant, requested_paths=args.paths)
        for variant in ('joint_bar', 'independent_template')}
    result = dict(schema_version=1, window_role='HISTORICAL_REUSE', frozen=frozen,
                  identity=identity, semantics=actual['semantics'], observed=observed,
                  observed_totals=actual['result']['totals'], paths=ledger, reports=reports,
                  performance=dict(wall_seconds=perf_counter()-start, peak_rss_bytes=_peak_rss_bytes()))
    args.output.mkdir(parents=True)
    (args.output / 'result.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps(dict(observed=observed, performance=result['performance'])), flush=True)


if __name__ == '__main__':
    main()
