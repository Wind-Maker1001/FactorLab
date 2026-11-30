"""Prepare reusable causal market features for an explicitly selected data version."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.dataset.identity import seal
from factorlab.research.cross_sectional_data import load_public_panel, eligibility
from factorlab.research.cross_sectional_factors import definitions, factors, market_breadth
from factorlab.research.feature_cache import FeatureCache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True, help='Research JSON containing explicit universe eligibility parameters')
    parser.add_argument('--output', type=Path, required=True, help='New preparation receipt JSON; never overwrites')
    parser.add_argument('--factors', nargs='+', help='Known factor IDs; default is the existing complete family')
    parser.add_argument('--breadth', action='store_true', help='Additional market state, outside the frozen historical factor family')
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    universe = config['universe']
    settings = {k: universe[k] for k in ('min_history_hours', 'liquidity_hours',
        'min_quote_volume', 'completeness_fraction', 'max_assets')}
    specs = definitions()
    if args.factors:
        by_id = {spec['id']: spec for spec in specs}
        specs = [by_id[name] for name in args.factors]
    panel = load_public_panel(args.data, version=args.version)
    cache = FeatureCache(args.cache, dataset_version=panel.data_version['version_id'],
                         context=panel.source_identity)
    allowed = eligibility(panel, **settings)
    result = factors(panel, allowed, specs, cache=cache)
    if args.breadth:
        result['market_breadth'] = market_breadth(panel, allowed, cache=cache)
    receipt = seal(dict(dataset_version=panel.data_version['version_id'],
        source_identity=panel.source_identity, universe=settings, definitions=specs,
        cache_root=str(args.cache.resolve()), statistics=dict(cache.stats), events=cache.events,
        availability='AFTER_BAR_CLOSE;NEXT_OPEN_EXECUTION;NO_FUTURE_LABELS',
        observations={name: int(frame.notna().sum().sum()) for name, frame in result.items()}))
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(receipt, stream, indent=2, allow_nan=False)
    print(json.dumps(dict(dataset_version=receipt['dataset_version'], statistics=receipt['statistics'],
                         receipt=str(args.output))), flush=True)


if __name__ == '__main__':
    main()
