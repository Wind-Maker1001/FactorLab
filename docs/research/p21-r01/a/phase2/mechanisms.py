"""Frozen descriptive mechanisms, reusing the formal economics event ledger."""
import argparse
from decimal import Decimal as D
import itertools
import json
from pathlib import Path
import sys


def main():
    p = argparse.ArgumentParser(__doc__)
    for name in ('repo', 'bindings', 'study', 'summary', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    a = p.parse_args()
    protocol = json.loads(Path(__file__).with_name('protocol.json').read_text())
    sys.path.insert(0, str(a.repo / 'src'))
    import numpy as np
    import pandas as pd
    from factorlab.research.market_economics.data import load_venue
    from factorlab.research.market_economics.attribution import decompose_price
    from factorlab.data.hub.hub import DataHub
    from factorlab.data.hub.research import ResearchDataAdapter

    def stats(values):
        v = pd.Series(values, dtype=float).dropna()
        return dict(n=len(v), mean=None if v.empty else float(v.mean()),
                    median=None if v.empty else float(v.median()),
                    min=None if v.empty else float(v.min()), max=None if v.empty else float(v.max()))

    bindings = json.loads(a.bindings.read_text())
    frames, source_counts = {}, {}
    for name, binding in bindings.items():
        if name in ('gate', 'bitget'):
            data = load_venue(binding['root'], binding['version'], binding['symbol'])
            bars, funding = data.bars, data.funding
        else:
            hub = DataHub({name: ResearchDataAdapter(binding['root'], binding['version'])})
            bars = hub.read(name, 'hourly_bars', symbol=binding['symbol'], start='2026-09-07', end='2026-12-05').data
            funding = hub.read(name, 'funding_rates', symbol=binding['symbol'], start='2026-09-07', end='2026-12-05').data
        close = bars.set_index('open_time').close.astype(float).sort_index()
        close.index += pd.Timedelta(hours=1)
        rate = funding.set_index('funding_time').funding_rate.astype(float).sort_index()
        frames[name] = close, rate, bars
        source_counts[name] = dict(bars=len(bars), funding=len(funding), marks=int(funding.mark_price.notna().sum()))

    pairs = {}
    for left, right in itertools.combinations(frames, 2):
        lc, lf, _ = frames[left]
        rc, rf, _ = frames[right]
        shared = pd.concat({'left': lf, 'right': rf}, axis=1).dropna()
        spread = shared.right - shared.left
        signs = np.sign(spread).astype(int).tolist()
        times = list(shared.index)
        runs, reversals = [], []
        i = 0
        while i < len(signs):
            j = i + 1
            while j < len(signs) and signs[j] == signs[i] and signs[i] != 0:
                j += 1
            runs.append(dict(sign=signs[i], events=j-i, start=str(times[i]), last=str(times[j-1]),
                             observed_span_hours=(times[j-1]-times[i]).total_seconds()/3600,
                             left_censored=i == 0, right_censored=j == len(signs)))
            i = j
        for i, sign in enumerate(signs):
            if sign == 0:
                continue
            opposite = next((j for j in range(i+1, len(signs)) if signs[j] == -sign), None)
            reversals.append(dict(origin=str(times[i]), sign=sign, opposite_time=None if opposite is None else str(times[opposite]),
                                  observed_hours=None if opposite is None else (times[opposite]-times[i]).total_seconds()/3600,
                                  censor_hours=(times[-1]-times[i]).total_seconds()/3600 if opposite is None else None))
        relative = np.log(lc / rc)
        horizons = {}
        for h in protocol['panels']['persistence']['horizons_hours']:
            rows = []
            for t, value in spread.items():
                end = t + pd.Timedelta(hours=h)
                origin_index = relative.index.searchsorted(t, side='right') - 1
                end_index = relative.index.searchsorted(end, side='right') - 1
                valid = (origin_index >= 0 and end <= relative.index[-1] and end_index >= 0
                         and pd.notna(relative.iloc[origin_index]) and pd.notna(relative.iloc[end_index]))
                change = float(relative.iloc[end_index]-relative.iloc[origin_index]) if valid else None
                rows.append(dict(origin=str(t), rate_difference=float(value), forward_log_relative_price=change))
            valid_rows = [r for r in rows if r['forward_log_relative_price'] is not None]
            x = pd.Series([r['rate_difference'] for r in valid_rows], dtype=float)
            y = pd.Series([r['forward_log_relative_price'] for r in valid_rows], dtype=float)
            corr = float(x.corr(y)) if len(x) > 1 and x.std() > 0 and y.std() > 0 else None
            horizons[str(h)] = dict(origins=len(rows), included=len(valid_rows), excluded_missing_endpoint=len(rows)-len(valid_rows),
                                     correlation=corr, price_change=stats(y), rows=rows)
        observed = [r['observed_hours'] for r in reversals if r['observed_hours'] is not None]
        pairs[left+'__'+right] = dict(shared_events=len(shared), left_only_events=len(lf.index.difference(rf.index)),
            right_only_events=len(rf.index.difference(lf.index)), positive=sum(s > 0 for s in signs),
            negative=sum(s < 0 for s in signs), zero=sum(s == 0 for s in signs),
            adjacent_transitions=max(0, len(signs)-1), nonzero_sign_reversals=sum(signs[i]*signs[i-1] == -1 for i in range(1,len(signs))),
            adjacent_elapsed_hours=stats(shared.index.to_series().diff().dt.total_seconds().div(3600)),
            runs=runs, reversals=reversals, reversal_observed=len(observed), reversal_censored=len(reversals)-len(observed),
            reversal_observed_hours=stats(observed), horizons= horizons)

    study = json.loads(a.study.read_text())
    summary = json.loads(a.summary.read_text())
    # Compare all retained accounting summaries without invoking replay.
    identities = []
    for case, expected in zip(study['cases'], summary['cases'], strict=True):
        identities.append(dict(scenario=case['scenario'], directions=case['directions'],
            identity_matches=case['scenario'] == expected['scenario'] and case['directions'] == expected['directions'],
            nav_difference=str(D(case['final_economic_nav'])-D(expected['scenario_economic_nav_usdt'])),
            price_difference=str(sum((D(l['price_pnl']) for l in case['legs']), D(0))-D(expected['price_pnl'])),
            funding_difference=str(sum((D(l['funding']) for l in case['legs']), D(0))-D(expected['observed_event_scenario_funding']))))
    cases = [c for c in study['cases'] if c['directions'] == [1,-1]][:2]
    zero, base = cases
    attribution = []
    for case in cases:
        legs = case['legs']
        parts = decompose_price(sum((D(l['reference_price_pnl']) for l in legs), D(0)), D(case['price_decomposition']['common_underlying_reference']))
        attribution.append(dict(scenario=case['scenario'], pnl=str(D(case['final_economic_nav'])-D(case['initial_capital'])),
            common=str(parts.reference), basis=str(parts.basis), legs=legs,
            historical_actual_net_return=None, historical_margin_requirement=None, spot_index_basis=None))
    events = {}
    null_events = flat_events = 0
    retained = []
    for leg in zero['legs']:
        for e in leg['funding_events']:
            retained.append(dict(venue=leg['venue'], **e))
            if e['amount'] is None:
                null_events += 1
                continue
            flat_events += D(e['base_position']) == 0
            row = events.setdefault(e['time'], {})
            row[leg['venue']] = D(e['amount'])
    groups = {'shared': D(0), 'gate_only': D(0), 'bitget_only': D(0)}
    union = []
    for t, values in sorted(events.items()):
        group = 'shared' if len(values) == 2 else next(iter(values))+'_only'
        net = sum(values.values(), D(0))
        groups[group] += net
        union.append(dict(time=t, group=group, net=net))
    total = sum((r['net'] for r in union), D(0))
    absolute = sum((abs(r['net']) for r in union), D(0))
    ordered = sorted(union, key=lambda r: abs(r['net']), reverse=True)
    concentration = []
    for n in (1,5,10):
        contribution = sum((r['net'] for r in ordered[:n]), D(0))
        concentration.append(dict(removed_timestamps=n, contribution=contribution, remaining=total-contribution,
            signed_share=None if total == 0 else contribution/total,
            absolute_share=None if absolute == 0 else sum((abs(r['net']) for r in ordered[:n]),D(0))/absolute))
    base_legs = base['legs']
    finance = sum((D(l['financing_cost']) for l in base_legs),D(0))
    borrow = sum((D(l['borrow_cost']) for l in base_legs),D(0))
    fees = sum((D(l['fees']) for l in base_legs),D(0))
    impact = sum((D(l['impact_embedded_in_price']) for l in base_legs),D(0))
    turnover = sum((abs(D(l['residual_base']))*D(l['entry_price']) for l in zero['legs']),D(0))
    edge = D(zero['final_economic_nav'])-D(zero['initial_capital'])
    hours = D(str((pd.Timestamp(study['holding_window']['end'])-pd.Timestamp(study['holding_window']['start'])).total_seconds()/3600))
    notional_years = finance/D('0.05')
    capital = dict(holding_hours=hours, prefunded_usdt=D(20000), prefunded_usdt_hours=D(20000)*hours,
        gross_notional_usdt_years=notional_years, average_gross_notional_usdt=notional_years*D(365*24)/hours,
        zero_edge_cost_budget_usdt=edge, entry_only_break_even_fee_bps=edge/turnover*D(10000),
        common_finance_break_even_apr_before_costs=edge/notional_years,
        common_finance_break_even_apr_after_base_fee_impact_borrow=(edge-fees-impact-borrow)/notional_years,
        base_fee=fees, base_impact=impact, base_borrow=borrow, base_finance=finance,
        prefunded_window_return=edge/D(20000), historical_minimum_margin=None)
    result = dict(protocol=protocol, command=sys.argv, bindings=bindings, study_path=str(a.study), summary_path=str(a.summary),
        source_counts=source_counts, reused_cases=len(identities), replay_invocations=0, summary_identity=identities,
        pairs=pairs, attribution=attribution,
        asynchrony=dict(retained_leg_events=len(retained), null_amount_events=null_events, flat_events=flat_events,
            union_timestamps=len(union), partitions=groups, total=total, concentration=concentration,
            union_events=union, leg_events=retained), capital=capital)
    with a.output.open('x', encoding='utf-8') as out:
        json.dump(result, out, indent=2, default=str, allow_nan=False)
        out.write('\n')
    print(json.dumps(dict(output=str(a.output), pairs={k:{f:v[f] for f in ('shared_events','positive','negative','zero','reversal_observed','reversal_censored')} for k,v in pairs.items()},
        asynchrony=groups, concentration=concentration, capital=capital),default=str,indent=2))


if __name__ == '__main__':
    main()
