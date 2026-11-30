"""P15-R01 descriptive historical mechanisms; no strategy fitting or selection."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty
from factorlab.research.alpha_discovery import mechanism_scores
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_data import eligibility, load_public_panel, settled_funding
from factorlab.research.cross_sectional_factors import forward_labels, mature_slice
from factorlab.research.cross_sectional_statistics import daily_diagnostics

ROOT = Path(__file__).resolve().parents[2]
RELATIONS = ('funding_persistence_24h', 'past168_future72_funding', 'past168_future72_price')
STATES = ('all', 'breadth_down', 'breadth_mixed', 'breadth_up')
METRICS = ('ic', 'rank_ic', 'top_bottom', 'group_1', 'group_2', 'group_3', 'group_4', 'group_5')


def load_bound_panel(contract):
    """Verify original input bindings and append only the frozen terminal tail."""
    root = Path(contract['data_root'])
    for name, identity in contract['input_identity'].items():
        if file_hash(root / name) != identity:
            raise ValueError('original input binding changed: ' + name)
    terminal = Path(contract['terminal_funding_root'])
    for name, identity in contract['terminal_funding_identity'].items():
        if file_hash(terminal / name) != identity:
            raise ValueError('terminal input binding changed: ' + name)
    panel = load_public_panel(root)
    end = pd.Timestamp(contract['config']['data']['end'])
    for symbol, events in panel.funding.items():
        tail = pd.read_parquet(terminal / symbol / 'funding.parquet').rename(columns={
            'funding_time': 'timestamp', 'funding_rate': 'rate', 'mark_price': 'mark'})
        tail['timestamp'] = pd.to_datetime(tail.timestamp, utc=True)
        tail[['rate', 'mark']] = tail[['rate', 'mark']].astype(float)
        panel.funding[symbol] = pd.concat([events.loc[events.timestamp < end],
            tail.loc[tail.timestamp >= end]], ignore_index=True).sort_values('timestamp')
    return panel


def future_funding(panel, decisions, hours):
    """Observed rate sums on (entry open, horizon open], not a cash-flow return."""
    sums, counts = {}, {}
    entry = decisions + pd.Timedelta(hours=1)
    end = entry + pd.Timedelta(hours=hours)
    for symbol, events in panel.funding.items():
        times = pd.DatetimeIndex(events.timestamp)
        left = times.searchsorted(entry, side='right')
        right = times.searchsorted(end, side='right')
        cumulative = np.r_[0., events.rate.to_numpy().cumsum()]
        sums[symbol] = cumulative[right] - cumulative[left]
        counts[symbol] = right - left
    return pd.DataFrame(sums, index=decisions), pd.DataFrame(counts, index=decisions)


def analyze(contract_path, output):
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    config = contract['config']
    output.mkdir(parents=True, exist_ok=False)
    # The family is written before outcomes, including empty subgroup tests.
    family = [dict(window=window, state=state, relation=relation, metric=metric)
              for window in config['windows'] for state in STATES
              for relation in RELATIONS for metric in METRICS]
    protocol = dict(study='P15-R01', status='HISTORICAL_REUSE_DESCRIPTIVE_NOT_FRESH_OOS',
        created_utc=datetime.now(timezone.utc).isoformat(),
        original_contract_sha256=file_hash(contract_path), original_code_commit=contract['code_commit'],
        config=config, family=family, family_size=len(family), alternative='TWO_SIDED_ZERO_MEAN',
        adjustment='HOLM_OVER_ALL_WINDOWS_STATES_RELATIONS_AND_METRICS',
        inference=config['inference'], observational_unit='DAILY_CROSS_SECTION_NOT_ASSET_DAY',
        missing_policy='CALENDAR_PRESERVED_NO_IMPUTATION; GROUP_MISSING_IF_ANY_MEMBER_LABEL_MISSING',
        quantiles='AVERAGE_PERCENTILE_RANK_CEILING_TIMES_5; TIES_NEVER_SPLIT',
        timing='SIGNAL_AFTER_COMPLETED_23_UTC_BAR; FUNDING_STRICTLY_BEFORE_NEXT_OPEN',
        funding_label='OBSERVED_RATE_SUM_(ENTRY_OPEN,HORIZON_OPEN]; NOT_MARK_WEIGHTED_PNL',
        persistence='LATEST_KNOWN_RATE_VS_LATEST_KNOWN_RATE_24_HOURS_LATER',
        states='KNOWN_168H_POSITIVE_PRICE_BREADTH: DOWN<0.3, MIXED[0.3,0.7], UP>0.7',
        liquidity='PRIOR_720_COMPLETED_HOURLY_QUOTE_VOLUME_SUM_SHIFTED_ONE_HOUR; NOT_MARKET_CAP',
        beta='TRAILING_720H_HOURLY_BETA_TO_DYNAMIC_ELIGIBLE_EQUAL_WEIGHT_MARKET_SHIFTED_ONE_HOUR',
        diagnostics_only=['quantile beta/liquidity', 'funding sign flips', 'event counts',
                          'quantile counts and missing labels', 'extreme forward asset price moves'],
        interpretation='ASSOCIATIONS_AND_RISK_EXPOSURES_ONLY; NO_CAUSAL_CLAIMS; NO_PARAMETER_SEARCH',
        source_identity={name: file_hash(ROOT / name) for name in (
            'tools/research/analyze_funding_carry.py', 'src/factorlab/research/alpha_discovery.py',
            'src/factorlab/research/cross_sectional_data.py',
            'src/factorlab/research/cross_sectional_factors.py',
            'src/factorlab/research/cross_sectional_statistics.py',
            'src/factorlab/metrics/robustness.py')})
    write_json(output / 'protocol.json', protocol)
    panel = load_bound_panel(contract)
    allowed = eligibility(panel, **config['universe'])
    scores, _, beta, breadth = mechanism_scores(panel, allowed)
    past = -scores['negative_funding_sum_168']
    known, _ = settled_funding(panel, allowed.index)
    decisions = allowed.index[allowed.index.hour == config['decision_hour_utc']]
    future, counts = future_funding(panel, decisions, config['horizon_days'] * 24)
    price = forward_labels(panel, config['horizon_days']).reindex(decisions)
    # The same complete hourly path qualifies both outcome types; absent events
    # stay visible in event counts, not synthesized at an assumed 8h cadence.
    future = future.where(price.notna())
    next_rate = known.shift(-24).reindex(decisions).where(price.notna())
    liquidity = panel.field('quote_volume').reindex_like(allowed).shift(1).rolling(720).sum()
    lag_beta = beta.shift(1)
    relations = {
        'funding_persistence_24h': (known.reindex(decisions).where(allowed.reindex(decisions)), next_rate),
        'past168_future72_funding': (past.reindex(decisions), future),
        'past168_future72_price': (past.reindex(decisions), price),
    }
    options = RobustnessOptions(holding_days=config['horizon_days'], **config['inference'])
    summary, quantiles, extremes, daily_rows = [], [], [], []
    for window, (start, end) in config['windows'].items():
        selected = mature_slice(past.reindex(decisions), start, end, config['horizon_days']).index
        state_value = breadth.reindex(selected)
        state_masks = dict(all=pd.Series(True, index=selected),
            breadth_down=state_value.lt(.3), breadth_mixed=state_value.between(.3, .7),
            breadth_up=state_value.gt(.7))
        for relation, (signal, label) in relations.items():
            diagnostics = daily_diagnostics(signal.reindex(selected), label,
                min_assets=config['minimum_assets'], groups=config['groups'])
            diagnostics.to_csv(output / f'{window}-{relation}-daily.csv')
            for state, mask in state_masks.items():
                for metric in METRICS:
                    values = diagnostics[metric].where(mask)
                    summary.append(dict(window=window, state=state, relation=relation, metric=metric,
                        **mean_uncertainty(values.to_numpy(), signal_dates=int(mask.sum()),
                            options=options, identity=f'p15-r01/{window}/{state}/{relation}/{metric}')))
        for timestamp in selected:
            signal = past.loc[timestamp].dropna()
            bucket = np.ceil(signal.rank(method='average', pct=True) * config['groups']).clip(1, config['groups'])
            state = ('breadth_down' if state_value[timestamp] < .3 else
                     'breadth_up' if state_value[timestamp] > .7 else 'breadth_mixed')
            for group in range(1, config['groups'] + 1):
                names = bucket.index[bucket.eq(group)]
                observed_price = price.loc[timestamp].reindex(names)
                observed_funding = future.loc[timestamp].reindex(names)
                known_sign = np.sign(signal.reindex(names))
                flip = (known_sign * np.sign(observed_funding)).lt(0).where(observed_funding.notna())
                quantiles.append(dict(window=window, timestamp=timestamp, state=state, group=group,
                    assets=len(names), distinct_funding=int(signal.reindex(names).nunique()),
                    missing_price=int(observed_price.isna().sum()),
                    missing_funding=int(observed_funding.isna().sum()),
                    past168_funding=signal.reindex(names).mean(),
                    future72_funding=observed_funding.mean() if len(names) and observed_funding.notna().all() else np.nan,
                    future72_price=observed_price.mean() if len(names) and observed_price.notna().all() else np.nan,
                    lag_beta=lag_beta.loc[timestamp].reindex(names).mean(),
                    lag_quote_volume_720h=liquidity.loc[timestamp].reindex(names).mean(),
                    funding_sign_flip_fraction=flip.mean(),
                    zero_future_events=int(counts.loc[timestamp].reindex(names).eq(0).sum()),
                    mean_future_events=counts.loc[timestamp].reindex(names).mean()))
            for symbol in signal.index:
                daily_rows.append(dict(window=window, timestamp=timestamp, symbol=symbol,
                    group=int(bucket[symbol]), state=state, past168_funding=signal[symbol],
                    future72_funding=future.at[timestamp, symbol], future72_price=price.at[timestamp, symbol],
                    lag_beta=lag_beta.at[timestamp, symbol],
                    lag_quote_volume_720h=liquidity.at[timestamp, symbol],
                    future_event_count=int(counts.at[timestamp, symbol])))
        asset = pd.DataFrame([row for row in daily_rows if row['window'] == window])
        extremes.extend(asset.nlargest(20, 'future72_price').assign(tail='largest_rises').to_dict('records'))
        extremes.extend(asset.nsmallest(20, 'future72_price').assign(tail='largest_falls').to_dict('records'))
    result = pd.DataFrame(summary)
    result['holm_p_value'] = holm_adjust(result.hac_p_value, family_size=len(family))
    result.to_csv(output / 'inference.csv', index=False)
    quantile = pd.DataFrame(quantiles)
    quantile.to_csv(output / 'quantiles-daily.csv', index=False)
    quantile.groupby(['window', 'state', 'group']).mean(numeric_only=True).to_csv(output / 'quantiles-summary.csv')
    pd.DataFrame(daily_rows).to_parquet(output / 'asset-decisions.parquet', index=False)
    pd.DataFrame(extremes).to_csv(output / 'extreme-price-moves.csv', index=False)
    pd.DataFrame(panel.qualification).to_csv(output / 'qualification.csv', index=False)
    compact = result.loc[result.state.eq('all') & result.metric.isin(['rank_ic', 'top_bottom']),
        ['window', 'relation', 'metric', 'mean', 'valid_dates', 'status', 'holm_p_value',
         'bootstrap_ci_lower', 'bootstrap_ci_upper']]
    write_json(output / 'summary.json', dict(family_size=len(family),
        asset_decisions=len(daily_rows), rows=json.loads(compact.to_json(orient='records'))))
    print(compact.to_string(index=False), flush=True)
    print(f'Evidence: {output}; family={len(family)}; asset decisions={len(daily_rows)}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    analyze(args.contract, args.output)


if __name__ == '__main__':
    main()
