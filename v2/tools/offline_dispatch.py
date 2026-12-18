"""Dispatch explicitly scheduled synthetic quotes to already-open offline Hosts."""
import json

from fl2.execution import SendDisconnected, SendTimeout
from offline_soak import _schedule


_UNKNOWN = object()


def _run(portfolio, operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except (SendDisconnected, SendTimeout) as error:
        submission = error.submission
        order = portfolio.account.pending.get(error.oid)
        if not order or order['status'] != 'UNKNOWN' or order.get('attempt', order) is not submission:
            raise
        return _UNKNOWN


def account_observation(portfolio):
    account = portfolio.account
    result = dict(cursor=account.remote_cursor, tail=portfolio.venue.report_tail, control=account.control)
    # Account obligations survive slot changes; they are not the current decision's children.
    pending = {}
    for oid, order in account.pending.items():
        item = dict(status=order['status'], reserved=str(account.reservation(order)),
                    canceling='cancel_id' in order or 'cancel_requested' in order)
        if 'terminal' in order:
            item['missing_fills'] = order['terminal'] - order['filled']
        pending[oid] = item
    result['obligations'] = dict(reserved=str(account.reserved), pending=pending)
    result['observation'] = dict(mark_time=account.time, decision_time=account.decision_time,
                                 paused_instances=sorted(k for k, state in account.state.items()
                                                         if state.get('paused')))
    return result


def _progress(portfolio, now):
    account = portfolio.account
    result = account_observation(portfolio)
    result.update(simulation_id=account.simulation_id, committed=account.decision_time == now)
    if not result['committed']:
        return result
    # The latest durable decision defines the cohort, including orders already removed from pending.
    seq, body = portfolio.db.execute(
        "SELECT seq,body FROM events WHERE json_extract(body,'$.kind')='decision' ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    orders = {oid: account.pending[oid]['status'] if oid in account.pending else 'CLOSED'
              for oid in json.loads(body)['orders']}
    if 'CLOSED' in orders.values():
        for (body,) in portfolio.db.execute('SELECT body FROM events WHERE seq>? ORDER BY seq', (seq,)):
            event = json.loads(body)
            oid = event.get('oid')
            if orders.get(oid) == 'CLOSED':
                if event['kind'] == 'accept':
                    orders[oid] = 'ACCEPTED_CLOSED'
                elif event['kind'] == 'not_accepted':
                    orders[oid] = 'NOT_ACCEPTED'
                elif event['kind'] == 'terminal' and event.get('reason') in ('unsent', 'confirmed_absent'):
                    orders[oid] = event['reason'].upper()
    accepted = sum(state in ('LIVE', 'AWAITING_FILLS', 'ACCEPTED_CLOSED') for state in orders.values())
    if not orders:
        progress = 'no_orders'
    elif accepted == len(orders):
        progress = 'accepted'
    elif accepted:
        progress = 'partial'
    elif all(state in ('READY', 'UNSENT') for state in orders.values()):
        progress = 'unsent'
    else:
        progress = 'unconfirmed'
    result.update(decision_seq=seq, orders=orders, progress=progress)
    return result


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
                    resumed = _run(portfolio, portfolio.resume, now)
                    if resumed is _UNKNOWN:
                        status[asset] = 'unknown'
                        continue
                    if (not resumed and portfolio.venue.online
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
            decided = _run(portfolio, host.tick, now, ticks, **options)
            if decided is _UNKNOWN:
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
        for asset in status:
            portfolio = hosts[asset].portfolio
            if asset not in gaps and portfolio.account.remote_cursor < portfolio.venue.report_tail:
                gaps.append(asset)
            if portfolio._adapter is None:
                continue
            detail = _progress(portfolio, now)
            event.setdefault('dispatch', {})[asset] = detail
            if detail['committed'] and status[asset] == 'no_decision':
                status[asset] = 'decided'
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
