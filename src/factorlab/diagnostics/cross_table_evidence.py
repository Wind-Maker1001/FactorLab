from __future__ import annotations
import csv
import json
import pandas as pd



def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def write_csv(path, records):
    columns = list(dict.fromkeys(k for row in records for k in row))
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(records)


def price_join(members, prices):
    """Count candidates before joining; never pick a duplicate's preferred row."""
    counts = prices.groupby(['date', 'symbol']).size().rename('price_candidates')
    unique = prices.loc[~prices.duplicated(['date', 'symbol'], keep=False)]
    missing = unique.set_index(['date', 'symbol'])[['open', 'high', 'low', 'close']].isna().any(axis=1)
    result = members.merge(counts, on=['date', 'symbol'], how='left', validate='many_to_one')
    result['price_candidates'] = result.price_candidates.fillna(0).astype(int)
    result['price_state'] = 'MATCHED'
    result.loc[result.price_candidates.eq(0), 'price_state'] = 'NO_PRICE_KEY'
    result.loc[result.price_candidates.gt(1), 'price_state'] = 'DUPLICATE_PRICE_KEY'
    keys = pd.MultiIndex.from_frame(result[['date', 'symbol']])
    result.loc[result.price_candidates.eq(1) & missing.reindex(keys, fill_value=False).to_numpy(), 'price_state'] = 'MISSING_OHLC'
    return result


def knowledge_state(public_at, available_at, decision_at, *, version_linked):
    """Date-only disclosure does not prove intraday availability or value vintage."""
    if public_at is not None and pd.Timestamp(public_at) > pd.Timestamp(decision_at):
        return 'FUTURE_PUBLICATION'
    if available_at is not None and pd.Timestamp(available_at) > pd.Timestamp(decision_at):
        return 'FUTURE_PROVIDER_AVAILABILITY'
    if public_at is None or available_at is None or not version_linked:
        return 'PIT_UNKNOWN'
    return 'KNOWN_BY_DECISION'


def event_state(*, observed, terms_matched=False, implementation_verified=False, payment_verified=False):
    """A matching price/date or planned payment never supplies settlement proof."""
    if not observed:
        return 'UNRESOLVED'
    if not implementation_verified:
        return 'TERMS_MATCHED' if terms_matched else 'EVENT_CANDIDATE'
    return 'PAYMENT_VERIFIED' if payment_verified else 'IMPLEMENTATION_VERIFIED'


def interval_conflicts(frame, symbol='instrument', start='start_date', end='end_date'):
    """Inclusive-end overlap candidates; endpoint convention still needs a contract."""
    result = []
    for key, group in frame.groupby(symbol):
        group = group.sort_values(start)
        max_end = None
        for row in group.to_dict('records'):
            lo, hi = row[start], row[end]
            if pd.notna(lo) and max_end is not None and lo <= max_end:
                result.append((key, str(lo)[:10]))
            if pd.isna(hi):
                hi = pd.Timestamp.max
            max_end = hi if max_end is None else max(max_end, hi)
    return result


def identity_timeline(private, output, *, start, end, source):
    """Join every member-day to name/lifecycle intervals without a Cartesian product."""
    from bisect import bisect_right
    members = pd.read_parquet(private/'members.parquet')
    names = pd.read_parquet(private/'identity-names.parquet')
    basic = pd.read_parquet(private/'identity-basic.parquet').set_index('instrument')
    groups = {symbol: g.sort_values('start_date').to_dict('records') for symbol,g in names.groupby('instrument')}
    records = []
    for symbol,g in members.groupby('symbol'):
        intervals = groups.get(symbol,[])
        starts = [str(r['start_date'])[:10] for r in intervals]
        for d in g.date:
            index = bisect_right(starts,d)-1
            state = 'NAME_INTERVAL_UNKNOWN'
            if index>=0:
                hi = intervals[index]['end_date']
                state = 'DATED_NAME_OBSERVATION' if pd.isna(hi) or d<=str(hi)[:10] else 'NAME_INTERVAL_GAP'
            listed = None
            if symbol in basic.index:
                listed = basic.at[symbol,'list_date']
            records.append(dict(date=d,symbol=symbol,name_state=state,
                                before_snapshot_listing=bool(pd.notna(listed) and d<str(listed)[:10])))
    frame = pd.DataFrame(records)
    frame.to_parquet(private/'membership-name-timeline.parquet',index=False)
    summary = dict(denominator=len(frame),name_states=frame.name_state.value_counts().to_dict(),
                   before_snapshot_listing=int(frame.before_snapshot_listing.sum()),
                   interval_convention='INCLUSIVE_CANDIDATE; SUPPLIER_ENDPOINT_CONVENTION_UNKNOWN',
                   identity_certification='IDENTITY_UNKNOWN')
    verification = json.loads((output/'verification.json').read_text(encoding='utf-8'))
    verification['identity']['member_name_timeline'] = summary
    dump(output/'verification.json',verification)
    coverage = pd.read_csv(output/'join-coverage.csv',keep_default_na=False).to_dict('records')
    for state,count in summary['name_states'].items():
        coverage.append(dict(relation='membership_name_timeline',source=source,scope=start+'..'+end,
                             status=state,denominator=len(frame),count=count,unit='member_days'))
    write_csv(output/'join-coverage.csv',coverage)
    print(json.dumps(summary),flush=True)
