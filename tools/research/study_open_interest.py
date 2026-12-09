"""Fixed descriptive OI diagnostics; no strategy search or historical PIT claim."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import pandas as pd
from factorlab.compute.operators import returns
from factorlab.research.data_versions import ResearchDataAdapter
from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.cross_sectional_factors import factors, definitions, forward_labels
from factorlab.research.cross_sectional_statistics import daily_diagnostics, summarize
from factorlab.research.open_interest import coverage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market', type=Path, required=True)
    parser.add_argument('--oi', type=Path, required=True)
    parser.add_argument('--market-version')
    parser.add_argument('--oi-version')
    parser.add_argument('--symbols', nargs='+', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True, help='Exclusive UTC date')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    market = ResearchDataAdapter(args.market, args.market_version)
    oi_source = ResearchDataAdapter(args.oi, args.oi_version)
    start, end = pd.Timestamp(args.start, tz='UTC'), pd.Timestamp(args.end, tz='UTC')
    if start >= end or len(set(args.symbols)) != len(args.symbols) or len(args.symbols) < 3:
        parser.error('require increasing dates and at least three unique symbols')
    grid = pd.date_range(start, end, freq='h', inclusive='left')
    bars, funding, oi = {}, {}, {}
    stats = {}
    for symbol in args.symbols:
        query = dict(symbol=symbol, security_id=None, start=args.start,
                     end=(end - pd.Timedelta(days=1)).strftime('%Y-%m-%d'), knowledge_as_of=None)
        fields = ['open', 'high', 'low', 'close', 'volume', 'quote_volume',
                  'taker_buy_volume', 'taker_buy_quote_volume']
        bars[symbol] = market.read('hourly_bars', **query).data.set_index('open_time')[fields].reindex(grid).astype(float)
        funding[symbol] = market.read('funding_rates', **query).data.rename(
            columns={'funding_time': 'timestamp', 'funding_rate': 'rate', 'mark_price': 'mark'})
        funding[symbol][['rate', 'mark']] = funding[symbol][['rate', 'mark']].astype(float)
        oi[symbol] = oi_source.read('open_interest', **query).data
        stats[symbol] = coverage(oi[symbol], start, end)
    panel = ResearchPanel(bars, funding, {}, [], open_interest=oi)
    retrospective = panel.oi_field(grid, retrospective=True)
    strict = panel.oi_field(grid)
    # Requiring all intervening hourly observations prevents endpoint-only gap bridges.
    change = returns(retrospective, 24).where(retrospective.notna().rolling(25).sum().eq(25))
    close = panel.field('close')
    price = returns(close, 24).where(close.notna().rolling(25).sum().eq(25))
    allowed = close.gt(0) & panel.field('quote_volume').gt(0)
    specs = [spec for spec in definitions() if spec['id'] in {'funding_sum_24', 'illiquidity_168'}]
    existing = factors(panel, allowed, specs)
    signals = {'oi_change_24': change, 'oi_price_joint_24': change * price,
               'oi_funding_joint_24': change * existing['funding_sum_24']}
    labels = forward_labels(panel, 1)
    daily_index = grid[grid.hour == 23]
    result = {}
    for name, values in signals.items():
        daily = daily_diagnostics(values.reindex(daily_index), labels.reindex(daily_index), min_assets=3, groups=3)
        illiquid = existing['illiquidity_168'].reindex_like(values)
        cross_corr = values.rank(axis=1).corrwith(illiquid.rank(axis=1), axis=1)
        result[name] = dict(valid_ic_days=int(daily.rank_ic.notna().sum()),
            mean_rank_ic=float(daily.rank_ic.mean()), mean_ic=float(daily.ic.mean()),
            mean_rank_correlation_illiquidity_168=float(cross_corr.reindex(daily_index).mean()),
            hourly_observations=int(values.notna().sum().sum()),
            uncertainty=json.loads(pd.DataFrame(summarize(daily, horizon_days=1,
                identity=f'p19-05/{name}', inference={})).to_json(orient='records')))
    output = dict(scope='RETROSPECTIVE_DESCRIPTIVE_ONLY;REUSED_HISTORY;NOT_INCREMENTAL_ALPHA',
        start=start.isoformat(), end_exclusive=end.isoformat(), symbols=args.symbols,
        market_version=market.manifest['version_id'], oi_version=oi_source.manifest['version_id'],
        coverage=stats, strict_pit_hourly_observations=int(strict.notna().sum().sum()),
        retrospective_hourly_observations=int(retrospective.notna().sum().sum()),
        signals=result, design=dict(oi_change_hours=24, label_days=1, daily_bar_hour=23,
        min_assets=3, groups=3, illiquidity_hours=168, max_oi_age='5min',
        inference='EXISTING_DEFAULTS:HAC20;MBB20;2000_REPS;SEED42;EXPLORATORY_NOT_CONFIRMATORY',
        decision_time='BAR_OPEN_PLUS_1H;STRICT_EARLIER_OBSERVATIONS',
        interpretation='JOINT_PRODUCTS_ARE_DESCRIPTIVE_NOT_STRATEGY_SELECTION'))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps(output, indent=2, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
