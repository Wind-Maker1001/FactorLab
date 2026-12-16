"""Capture one local USD-M journal cut for external funding comparisons."""
from contextlib import ExitStack
from functools import partial
import json
import os

from unknown_audit import _scope

from funding_compare import compare_pages
from funding_snapshot import _reader


def _capture_events(db):
    first = db.execute('SELECT seq, body FROM events ORDER BY seq LIMIT 1').fetchone()
    if not first or 'adapter_scope' not in json.loads(first[1]):
        return tuple(json.loads(body) for body, in db.execute('SELECT body FROM events ORDER BY seq'))
    # Keep scope witnesses in insertion order, including labels on decision orders.
    # A nonempty orders object necessarily contains a member separator.
    rows = db.execute("""
        SELECT body FROM events WHERE seq IN (
            SELECT seq FROM events WHERE json_extract(body,'$.kind') IN ('funding_notice','funding')
            UNION ALL SELECT seq FROM events WHERE json_extract(body,'$.kind')='decision'
                AND instr(json_extract(body,'$.orders'), ':') > 0
            UNION ALL SELECT seq FROM events WHERE json_type(body,'$.adapter_scope') IS NOT NULL
               OR json_type(body,'$.venue') IS NOT NULL
               OR json_type(body,'$.environment') IS NOT NULL
               OR json_type(body,'$.account') IS NOT NULL
        )
        ORDER BY seq
    """)
    return tuple(json.loads(body) for body, in rows)


def capture(portfolio, *, attribution=None):
    """Call on the Host writer thread between slots. Return a reusable comparison
    callable; no WAL transaction survives capture. External and journal coverage
    are independent inputs, not inferred from the captured payment sequence IDs.
    This is a Pool cut only, not a simultaneous Exchange snapshot.

    attribution is an independently authenticated local export binding venue,
    environment and account to database=(st_dev, st_ino), event_seq and
    remote_cursor. Restored copies require their own attestation. Neither a
    simulation identifier nor an audit request establishes that binding.
    """
    if portfolio.account.asset != 'perp':
        raise ValueError('USD-M portfolio required')
    proof = dict(attribution or {})
    with ExitStack() as stack:
        db = _reader(stack, portfolio.db)
        last, cursor = db.execute("""
            SELECT coalesce(max(seq),0), coalesce((SELECT json_extract(body,'$.seq')
                FROM events WHERE json_extract(body,'$.seq') IS NOT NULL
                ORDER BY seq DESC LIMIT 1),0) FROM events
        """).fetchone()
        events = _capture_events(db)
        scope = _scope(proof)
        if scope:
            path = db.execute('PRAGMA database_list').fetchone()[2]
            stat = os.stat(path)
            cut = dict(database=(stat.st_dev, stat.st_ino), event_seq=last, remote_cursor=cursor)
            if not stat.st_ino or not cut.keys() <= proof.keys():
                scope = None
            elif any(proof[k] != value for k, value in cut.items()):
                raise ValueError('local attribution cut conflict')
    return partial(_compare, last, cursor, events, scope)


def _compare(last, cursor, events, scope, account, symbol, orders, pages, **options):
    requested = _scope(dict(account=account, venue=options.get('venue'),
                            environment=options.get('environment')))
    attribution = 'verified' if scope else 'unverified'
    if scope and requested and scope != requested:
        attribution = 'conflict'
        result = dict(ready=False, scope='conflict', reason='foreign capture scope',
                      rows={}, interval_complete=False, interval_matched=False)
    else:
        result = compare_pages(account, symbol, events, orders, pages, **options)
        if not scope and result['scope'] != 'conflict':
            result.setdefault('reason', 'unverified local attribution')
            result.update(scope='unverified', interval_complete=False, interval_matched=False)
            for row in result['rows'].values():
                if row['link'] == 'verified':
                    row['link'] = 'unverified'
                row['owners_matched'] = None
    cut = dict(event_seq=last, remote_cursor=cursor)
    if events and 'adapter_scope' in events[0]:
        cut['notice_seqs'] = [e['seq'] for e in events if e['kind'] == 'funding_notice'
                              and 'delivery' in e and e['income']['symbol'] == symbol]
    else:
        cut['funding_seqs'] = [e['seq'] for e in events if e['kind'] == 'funding' and e['symbol'] == symbol]
    return dict(result, capture_attribution=attribution, local_cut=cut)
