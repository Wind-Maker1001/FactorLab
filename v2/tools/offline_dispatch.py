"""Dispatch explicitly scheduled synthetic quotes to already-open offline Hosts."""
from offline_soak import _schedule


async def dispatch(hosts, *, start, slots, interval, due, quotes, clock, until,
                   wall_interval=None, observe=None):
    """Run one absolute-clock schedule; due maps market names to integer timestamps."""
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

    events = []

    def sample(index, skipped, lag):
        before = clock()
        now = start + index * interval
        status = {}
        for asset in schedule.get(now, ()):
            host = hosts[asset]
            try:
                ticks = quotes(asset, now)
            except ConnectionError:
                status[asset] = 'feed_disconnected'
                continue
            if not ticks:
                raise ValueError(f'{asset} at {now}: missing due quotes')
            portfolio = host.portfolio
            try:
                decided = host.tick(now, ticks)
            except ConnectionError:
                # A strategy may itself raise ConnectionError. Only a journalled
                # unresolved submission is evidence of lost acknowledgement.
                if not any(o['status'] == 'UNKNOWN' for o in portfolio.account.pending.values()):
                    raise
                status[asset] = 'unknown'
            else:
                if decided:
                    status[asset] = 'decided'
                elif not portfolio.venue.online:
                    status[asset] = 'disconnected'
                else:
                    status[asset] = 'no_decision'
        event = dict(time=now, skipped=skipped, lag=lag, markets=status)
        if observe is None:
            events.append(event)
        else:
            observe(event, before)

    tail = await _schedule(slots, interval if wall_interval is None else wall_interval, clock, until, sample)
    return dict(events=events, skipped_tail=tail)
