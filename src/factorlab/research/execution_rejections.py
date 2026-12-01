"""Original rejection evidence, independent of subsequent residual plan states."""
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

from factorlab.trading.contracts import OrderStatus
from factorlab.trading.storage import decode


def plan_rejections(store, identity):
    """Recover rejected children without replaying execution or counting residual labels.

    Quantity is the unfilled remainder at the original rejection. A price supplied
    by the caller may value it, but the result is not a return attribution.
    """
    children = {child['record'].snapshot.intent.client_order_id: child
                for child in store.orders(identity)}
    return _rejections(children, store.confirmations(identity))


def recover_rejections(database, account_id):
    """Read existing account rejection evidence without opening a writable store."""
    connection = sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        children = {child['record'].snapshot.intent.client_order_id: child
                    for payload, in connection.execute(
                        'SELECT o.payload FROM portfolio_orders o '
                        'JOIN portfolio_plans p ON p.id=o.plan WHERE p.account=?', (account_id,))
                    for child in (decode(json.loads(payload)),)}
        events = (decode(json.loads(payload)) for payload, in connection.execute(
            'SELECT payload FROM portfolio_confirmations WHERE account=? ORDER BY rowid', (account_id,)))
        return _rejections(children, events)
    finally:
        connection.close()


def _rejections(children, events):
    result = {}
    for event in events:
        if event.status != OrderStatus.REJECTED or event.client_order_id not in children:
            continue
        child_id = event.client_order_id
        intent = children[child_id]['record'].snapshot.intent
        if child_id not in result:
            result[child_id] = dict(
                child_id=child_id, symbol=intent.instrument_id,
                source=event.source, event_id=event.event_id,
                event_time=event.event_time,
                requested_quantity=intent.quantity,
                rejected_quantity=intent.quantity - event.cumulative_filled_quantity,
                current_status=children[child_id]['record'].snapshot.status.value)
    return tuple(result.values())


def rejection_receipt(store, identity, residual_reasons):
    """Keep source evidence and current residual reasons in separate receipt fields."""
    evidence = plan_rejections(store, identity)
    sources = {}
    for row in evidence:
        values = sources.setdefault(row['symbol'], [])
        if row['source'] not in values:
            values.append(row['source'])
    return dict(rejection_events=evidence, rejection_sources=sources,
                residual_reasons=dict(residual_reasons))


def summarize_rejections(rejections, prices):
    """Aggregate unique rejected children by source at caller-provided mark prices."""
    seen = set()
    result = {}
    for rejection in rejections:
        child_id = rejection['child_id']
        if child_id in seen:
            continue
        seen.add(child_id)
        source = rejection['source']
        row = result.setdefault(source, dict(child_count=0, rejected_quantity=Decimal(0),
                                             unfilled_mid_notional=Decimal(0)))
        quantity = rejection['rejected_quantity']
        row['child_count'] += 1
        row['rejected_quantity'] += quantity
        row['unfilled_mid_notional'] += quantity * prices[child_id]
    return result
