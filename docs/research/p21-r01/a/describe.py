"""Bounded, protocol-bound descriptive reads through the existing research adapter."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import sys
import traceback


def stats(s):
    s = s.dropna()
    return {'n': len(s), **{k: (float(getattr(s, k)()) if len(s) else None)
                            for k in ('mean', 'median', 'min', 'max')}}


def main():
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--repo', type=Path, required=True)
    p.add_argument('--bindings', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    protocol = Path(__file__).with_name('protocol.json').read_bytes()
    contract = json.loads(protocol)
    result = {'protocol_sha256': hashlib.sha256(protocol).hexdigest(),
              'started_utc': datetime.now(timezone.utc).isoformat(), 'command': sys.argv,
              'status': 'RUNNING', 'markets': {}, 'pairs': {}, 'failures': []}
    try:
        sys.path.insert(0, str(a.repo / 'src'))
        import pandas as pd
        from factorlab.data.hub.hub import DataHub
        from factorlab.data.hub.research import ResearchDataAdapter
        bindings = json.loads(a.bindings.read_text(encoding='utf-8'))
        result['bindings'] = bindings
        grid = pd.date_range(contract['window']['start'], contract['window']['end_exclusive'],
                             freq='h', inclusive='left')
        frames = {}
        for name, b in bindings.items():
            try:
                adapter = ResearchDataAdapter(b['root'], b['version'])
                hub = DataHub({name: adapter})
                bars = hub.read(name, 'hourly_bars', symbol=b['symbol'],
                                start='2026-09-07', end='2026-12-05')
                funding = hub.read(name, 'funding_rates', symbol=b['symbol'],
                                   start='2026-09-07', end='2026-12-05')
                x, f = bars.data, funding.data
                interval = f.funding_time.diff().dt.total_seconds().div(3600)
                result['markets'][name] = {
                    'version': adapter.manifest['version_id'],
                    'bars': len(x), 'first_bar': str(x.open_time.min()), 'last_bar': str(x.open_time.max()),
                    'first_funding': str(f.funding_time.min()), 'last_funding': str(f.funding_time.max()),
                    'manifest_source_identity': adapter.manifest['source_identity'],
                    'missing_hours': len(grid.difference(x.open_time)),
                    'duplicate_hours': int(x.open_time.duplicated().sum()),
                    'funding_events': len(f), 'duplicate_funding': int(f.funding_time.duplicated().sum()),
                    'funding_interval_hours': stats(interval),
                    'funding_mark_nonmissing': int(f.mark_price.notna().sum()),
                    'bar_metadata': asdict(bars.metadata), 'funding_metadata': asdict(funding.metadata)}
                frames[name] = (x.set_index('open_time').close.astype(float),
                                f.set_index('funding_time').funding_rate.astype(float))
            except Exception:
                result['failures'].append({'stage': name, 'traceback': traceback.format_exc()})
        for left, right in itertools.combinations(frames, 2):
            lc, lf = frames[left]
            rc, rf = frames[right]
            close = pd.concat({left: lc, right: rc}, axis=1).dropna()
            rate = pd.concat({left: lf, right: rf}, axis=1).dropna()
            day_count = close.resample('D').count()
            complete = day_count.eq(24).all(axis=1)
            day_close = close.resample('D').last().loc[complete]
            returns = day_close.pct_change(fill_method=None)
            returns.loc[day_close.index.to_series().diff().ne(pd.Timedelta(days=1)), :] = float('nan')
            sums = pd.concat({left: lf.resample('D').sum(min_count=1),
                              right: rf.resample('D').sum(min_count=1)}, axis=1)
            counts = pd.concat({left: lf.resample('D').count(), right: rf.resample('D').count()}, axis=1)
            daily = sums.loc[sums.index.intersection(day_close.index)].dropna()
            result['pairs'][left + '__' + right] = {
                'common_settlement_rate_difference': stats(rate[left] - rate[right]),
                'relative_close_difference': stats(close[left] / close[right] - 1),
                'complete_common_price_days': int(complete.sum()),
                'daily_close_return_correlation': float(returns[left].corr(returns[right])) if len(returns.dropna()) > 1 else None,
                'daily_observed_rate_sum_difference': stats(daily[left] - daily[right]),
                'daily_funding': [{'day': str(t), 'left_sum': float(row[left]), 'right_sum': float(row[right]),
                                   'left_events': int(counts.loc[t, left]), 'right_events': int(counts.loc[t, right])}
                                  for t, row in daily.iterrows()],
                'daily_interpretation': 'Observed events only: complete bars do not prove complete funding schedules.'}
        result['status'] = 'DATA_LIMITED' if result['failures'] or len(frames) < 3 else 'DESCRIPTIVE_ONLY'
    except Exception:
        result['status'] = 'DATA_LIMITED'
        result['failures'].append({'stage': 'setup', 'traceback': traceback.format_exc()})
    result['finished_utc'] = datetime.now(timezone.utc).isoformat()
    with a.output.open('x', encoding='utf-8') as out:
        json.dump(result, out, indent=2, default=str, allow_nan=False)
        out.write('\n')
    print(json.dumps({'status': result['status'], 'markets': list(result['markets']), 'failures': result['failures']}, default=str))


if __name__ == '__main__':
    main()
