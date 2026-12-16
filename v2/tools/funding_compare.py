"""Compare signed official USD-M income with the original Pool posting per owner."""
from collections import Counter
from fl2.ledger import Pool
from fl2.usdm import Futures
from funding_fills import prepare
from funding_income import convert, _id
from unknown_audit import _scope
from unknown_execution import _labels, _ScopeError
from funding_attribution import attribute, _parts, _text


def _difference(local, official):
    a, x = _parts(local)
    b, y = _parts(official)
    scale = min(x, y)
    return _text(a * 10**(x-scale) - b * 10**(y-scale), scale)


def _postings(events, symbol, scale, start, end):
    pool = Pool('perp', 0)
    for event in events:
        if event['kind'] == 'opening' and 'adapter_scope' in event:
            raise ValueError('report sequence replay requires an internal journal')
        if event['kind'] == 'binding':
            continue
        if event['kind'] != 'funding' or event['symbol'] != symbol or not start <= event['time']*scale <= end:
            pool.apply(event)
            continue
        before = pool.flows.copy()
        cash = pool.cash
        pool.apply(event)
        shares = {k: _difference(v, before.get(k, 0)) for k, v in pool.flows.items()
                  if v != before.get(k, 0)}
        yield event['seq'], (event['time']*scale, _difference(pool.cash, cash), shares)


def _external_window(events, symbol, start_ms, end_ms):
    # The correspondence export links official payments to report sequences.
    # External cash postings have no such sequence, even after a late notice.
    rows = []
    for event in events:
        if event['kind'] not in ('funding', 'funding_notice'):
            continue
        income = event['income']
        if income['symbol'] != symbol or not start_ms <= income['time'] <= end_ms:
            continue
        row = dict(symbol=symbol, id=income['id'], time_ms=income['time'], income=income['amount'])
        if event['kind'] == 'funding':
            row.update(kind='posting', debit=event['amount'])
        elif 'partial_ranks' in event:
            row.update(kind='unresolved', partial_ranks=event['partial_ranks'])
        elif 'fill_ranks' in event:
            row.update(kind='proof')
        else:
            row.update(kind='notice', seq=event['seq'], delivery=event['delivery'])
        rows.append(row)
    notices = {r['id'] for r in rows if r['kind'] == 'notice'}
    postings = {r['id'] for r in rows if r['kind'] == 'posting'}
    return dict(postings_without_notice=sorted(postings - notices),
                notices_without_posting=sorted(notices - postings),
                ready=False, reason='external postings have no report sequence links',
                rows={}, external_journal=rows, interval_complete=False, interval_matched=False)


def compare(account, symbol, events, orders, payments, *, links, start_ms, end_ms,
            local_time_unit, trade_time_unit, complete_from_flat=False, trade_ranks=None, fill_end_ms=None):
    """Supply a complete scoped Pool journal from opening, and independent payment ID
    to local funding report seq links. trade_ranks maps native symbol:tradeId to
    the same external ordering domain as payment exchange_rank. Deltas are local
    minus official, without rounding external income to simulated cents.
    """
    events = tuple(events)
    payments = tuple(payments)
    if any(type(p['time']) is not int or not start_ms <= p['time'] <= end_ms for p in payments):
        raise ValueError('payment outside comparison window')
    if fill_end_ms is None:
        fill_end_ms = end_ms
    if type(fill_end_ms) is not int or fill_end_ms < end_ms:
        raise ValueError('fill coverage ends before payment window')
    if events and 'adapter_scope' in events[0]:
        return _external_window(events, symbol, start_ms, end_ms)
    data = prepare(account, symbol, events, orders, start_ms=start_ms, end_ms=fill_end_ms,
                   lot_size=Futures.unit, fee_asset='USDT', local_time_unit=local_time_unit,
                   trade_time_unit=trade_time_unit, complete_from_flat=complete_from_flat)
    if not events or events[0]['kind'] != 'opening' or local_time_unit not in ('s','ms'):
        return dict(ready=False, reason='unverified local journal', rows={})
    if not data['ready'] and data['reason']=='unverified inventory scope':
        return dict(ready=False, reason=data['reason'], rows={})
    for fill in data.get('fills', ()):
        fid = fill['id'][:-(len(fill['owner'])+1)]
        fill['exchange_rank'] = (trade_ranks or {}).get(fid)
    external = attribute(account, symbol, data.get('opening', {}), data.get('fills', ()), payments)
    local = dict(_postings(events, symbol, 1000 if local_time_unit == 's' else 1,
                           start_ms, end_ms))
    unique = {p['id']:p for p in payments}
    counts = Counter(links.get(k) for k in unique)
    rows = {}
    unmatched = set(local)
    for key, payment in unique.items():
        seq = links.get(key)
        row = rows[key] = dict(account_matched=None, owners_matched=None, owners={})
        if type(seq) is not int or seq not in local or counts[seq] != 1:
            row['reason'] = 'unverified payment link'
            continue
        time, amount, shares = local[seq]
        if payment['asset'] != 'USDT' or payment['time'] != time:
            row['reason'] = 'payment asset or time mismatch'
            continue
        unmatched.remove(seq)
        delta = _difference(amount, payment['amount'])
        row.update(account_matched=not _parts(delta)[0], local=amount,
                   official=str(payment['amount']), difference=delta)
        if not data['ready']:
            row['reason'] = data['reason']
            continue
        if key in external['unattributed']:
            row['reason'] = external['unattributed'][key]
            continue
        target = external['allocations'][key]
        for owner in sorted(shares.keys() | target.keys()):
            actual, expected = shares.get(owner, '0'), target.get(owner, '0')
            row['owners'][owner] = dict(local=actual, official=expected,
                                        difference=_difference(actual, expected))
        row['owners_matched'] = all(not _parts(v['difference'])[0] for v in row['owners'].values())
    return dict(ready=True, rows=rows, unmatched_local=sorted(unmatched))


def _window_scope(expected, coverage, journal, pages, evidence, events):
    missing = []
    def check(row, source):
        for key, value in expected.items():
            if key in row and row[key] != value:
                raise _ScopeError(f'foreign {source} {key}')
        if not _scope(row) or not row.get('symbol'):
            missing.append(source)

    if not _scope(expected) or not expected['symbol']:
        return 'missing expected scope'
    if expected['venue'] != 'usdm':
        raise _ScopeError('expected USD-M venue')
    for record, name in ((coverage, 'income coverage'), (journal, 'journal coverage')):
        check(record or {}, name)
        if record and 'scope' in record and record['scope'] != 'FUNDING_FEE':
            raise _ScopeError(f'foreign {name} scope')
    for page in pages:
        for row in page:
            check(row, 'payment')
    for row in evidence:
        check(row, 'link')
    for event in events:
        if 'adapter_scope' in event:
            _labels(event['adapter_scope'], expected, 'opening')
        # A Pool journal can contain multiple instruments in the same account.
        _labels(event, expected, 'event')
        if event['kind'] == 'decision':
            for order in event['orders'].values():
                _labels(order, expected, 'decision order')
    if missing:
        return 'missing scope: ' + ', '.join(dict.fromkeys(missing))


def compare_pages(account, symbol, events, orders, pages, *, start_ms, end_ms,
                  local_time_unit, trade_time_unit, coverage=None, journal_coverage=None,
                  evidence=(), complete_from_flat=False, trade_ranks=None,
                  venue=None, environment=None, fill_end_ms=None):
    """Compare an inclusive effective-time window, not the receipt-time interval.

    Both coverage declarations, payment captures and correspondence records carry
    independent venue/environment/account/symbol labels. fill_end_ms optionally
    extends the complete execution history, not the payment interval.
    Supply independent income coverage as in funding_income.convert, and a scoped
    journal export attesting completeness through late postings (same window keys,
    scope FUNDING_FEE, seqs inventory). Evidence is an independent correspondence
    export of account, symbol, tranId, time (UTC ms), asset, seq and optional
    exchange_rank. Never derive these attestations from the input pages or infer
    correspondence from equal amounts. A verified empty window needs both exports.
    """
    expected = dict(venue=venue, environment=environment, account=account, symbol=symbol)
    events, evidence = tuple(events), tuple(evidence)
    pages = [tuple(page) for page in pages]
    try:
        reason = _window_scope(expected, coverage, journal_coverage, pages, evidence, events)
    except _ScopeError as exc:
        return dict(ready=False, scope='conflict', reason=str(exc), rows={},
                    interval_complete=False, interval_matched=False)
    external = events and 'adapter_scope' in events[0]
    if reason and not external:
        return dict(ready=False, scope='unverified', reason=reason, rows={},
                    interval_complete=False, interval_matched=False)
    batch = convert(account, symbol, pages, start_ms=start_ms, end_ms=end_ms, coverage=coverage)
    source = batch['coverage']
    if external:
        # Official export membership does not link tranId to an adapter income ID.
        return dict(_external_window(events, symbol, start_ms, end_ms), scope='unverified',
                    income_coverage=source)
    records, conflicts = {}, set()
    for record in evidence:
        key = 'funding:FUNDING_FEE:' + _id(record['tranId'])
        if records.setdefault(key, record) != record:
            conflicts.add(key)
    counts = Counter(e.get('seq') for e in records.values())
    links, status = {}, {}
    for payment in batch['payments']:
        key = payment['id']
        record = records.get(key, {})
        seq = record.get('seq')
        fields = ('account', 'symbol', 'asset', 'time')
        if (key in conflicts or any(k in record and record[k] != payment[k] for k in fields)
                or type(seq) is int and counts[seq] > 1
                or key.removeprefix('funding:FUNDING_FEE:') in source.get('extra', ())):
            status[key] = 'conflict'
        elif type(seq) is not int or not all(k in record for k in fields):
            status[key] = 'unverified'
        else:
            links[key] = seq
            payment['exchange_rank'] = record.get('exchange_rank')
            status[key] = 'verified'
    result = compare(account, symbol, events, orders, batch['payments'], links=links,
                     start_ms=start_ms, end_ms=end_ms, local_time_unit=local_time_unit,
                     trade_time_unit=trade_time_unit, complete_from_flat=complete_from_flat,
                     trade_ranks=trade_ranks, fill_end_ms=fill_end_ms)
    rows = result['rows']
    observed = set(result.get('unmatched_local', ()))
    for key, row in rows.items():
        if row.get('reason') == 'payment asset or time mismatch':
            status[key] = 'conflict'
        elif row['account_matched'] is None and status[key] == 'verified':
            status[key] = 'unverified'
        elif row['account_matched'] is not None:
            observed.add(links[key])
        row['link'] = status[key]
        if status[key] == 'conflict':
            row['reason'] = 'contradictory payment link'
    journal = journal_coverage or {}
    seqs = journal.get('seqs')
    lo, hi = journal.get('covered_from_ms'), journal.get('covered_through_ms')
    scoped = (journal.get('complete') is True and journal.get('scope') == 'FUNDING_FEE'
              and journal.get('account') == account and journal.get('symbol') == symbol
              and type(lo) is int and type(hi) is int and 0 <= lo <= start_ms <= end_ms <= hi
              and isinstance(seqs, (list, tuple)) and all(type(n) is int for n in seqs))
    local = dict(complete=bool(result['ready'] and scoped and set(seqs) == observed))
    if scoped:
        local.update(missing=sorted(set(seqs)-observed), extra=sorted(observed-set(seqs)))
    complete = (source['complete'] and local['complete'] and not result['unmatched_local']
                and set(records) == set(rows) and all(row['link']=='verified' for row in rows.values()))
    matched = complete and all(row['account_matched'] and row['owners_matched'] for row in rows.values())
    return dict(result, scope='verified', income_coverage=source, journal_coverage=local,
                interval_complete=complete, interval_matched=bool(matched))
