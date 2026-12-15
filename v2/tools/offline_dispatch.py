"""Dispatch explicitly scheduled synthetic quotes to already-open offline Hosts."""
from offline_soak import _schedule


async def dispatch(hosts, *, start, slots, interval, due, quotes, clock, until,
                   wall_interval=None, observe=None, instance_due=None, forecasts=None, wall_start=None):
    """Run one absolute-clock schedule; due maps market names to integer timestamps.

    forecasts(asset, now) supplies a publication window or None for the actual slot.
    Optional event['unavailable'] maps markets to this tick's instance reasons.
    """
    if type(start) is not int or any(type(v) is not int or v <= 0 for v in (slots, interval)):
        raise ValueError('integer start and positive integer slots and interval required')
    if hosts.keys() != due.keys():
        raise ValueError('explicit schedule required for each host')
    schedule = {}
    for asset, times in due.items():
        if hosts[asset].portfolio.account.asset != asset:
            raise ValueError('host market mismatch')
        previous = start - interval
        for t in times:
            if (type(t) is not int or t <= previous or not start <= t < start + slots * interval
                    or (t - start) % interval):
                raise ValueError('expected strictly increasing due times on the dispatch grid')
            schedule.setdefault(t, []).append(asset)
            previous = t

    # An opted-in market must specify all its slots, including trading-only slots.
    selections = {}
    if instance_due is not None:
        for asset, by_time in instance_due.items():
            if asset not in hosts or by_time.keys() != {t for t in schedule if asset in schedule[t]}:
                raise ValueError("instance_due must cover the selected market schedule exactly")
            for t, owners in by_time.items():
                if type(t) is not int or not isinstance(owners, (set, frozenset)):
                    raise ValueError("expected integer UTC slots and sets of instances")
                selections[asset, t] = frozenset(owners)

    events = []

    def sample(index, skipped, lag):
        before = clock()
        now = start + index * interval
        status = {}
        unavailable = {}
        gaps = []
        for asset in schedule.get(now, ()):
            host = hosts[asset]
            portfolio = host.portfolio
            control = portfolio.account.control
            if portfolio.account.decision_time == now:
                # A replay still owes reconciliation, but not quotes or a callback.
                if control == 'RUNNING':
                    if (not portfolio.resume(now) and portfolio.venue.online
                            and portfolio.account.remote_cursor < portfolio.venue.report_tail):
                        gaps.append(asset)
                status[asset] = 'already_committed'
                continue
            if control != 'RUNNING':
                status[asset] = control.lower()
                continue
            try:
                ticks = quotes(asset, now)
            except ConnectionError:
                status[asset] = 'feed_disconnected'
                continue
            if not ticks:
                raise ValueError(f'{asset} at {now}: missing due quotes')
            selected = selections.get((asset, now))
            options = {} if selected is None else {'due': selected}
            if forecasts is not None:
                options['forecast'] = forecasts(asset, now)
            try:
                decided = host.tick(now, ticks, **options)
            except ConnectionError:
                # A strategy may itself raise ConnectionError. Only a journalled
                # unresolved submission is evidence of lost acknowledgement.
                if not any(o['status'] == 'UNKNOWN' for o in portfolio.account.pending.values()):
                    raise
                status[asset] = 'unknown'
            else:
                gap = portfolio.venue.online and portfolio.account.remote_cursor < portfolio.venue.report_tail
                if gap:
                    gaps.append(asset)
                if decided:
                    status[asset] = 'decided'
                elif not portfolio.venue.online:
                    status[asset] = 'disconnected'
                elif gap:
                    status[asset] = 'report_gap'
                else:
                    status[asset] = 'no_decision'
            if forecasts is not None and host.unavailable:
                unavailable[asset] = host.unavailable.copy()
        event = dict(time=now, skipped=skipped, lag=lag, markets=status)
        if gaps:
            event['report_gaps'] = gaps
        if unavailable:
            event['unavailable'] = unavailable
        if observe is None:
            events.append(event)
        else:
            observe(event, before)

    tail = await _schedule(slots, interval if wall_interval is None else wall_interval, clock, until, sample, start=wall_start)
    return dict(events=events, skipped_tail=tail)
