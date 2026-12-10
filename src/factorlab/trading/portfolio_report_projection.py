"""Durable lifecycle totals; full execution details remain journal queries."""
from dataclasses import replace
from decimal import Decimal
import json

from .contracts import ZERO, Side
from .capital_apportionment import exact_sum
from .portfolio_accounting import build_portfolio_report
from .storage import decode, dumps


def _cash_contribution(kind, value):
    if kind == 'action':
        return value['cash_flow']
    snapshot = value['record'].snapshot
    notional = value.get('filled_notional', ZERO)
    return exact_sum((notional if snapshot.intent.side == Side.SELL else notional.copy_negate(),
                      snapshot.cumulative_fee.copy_negate()))


def read_only_economic_cash_flow(db, account, strategy):
    """Rebuild cash from source snapshots without updating durable projections."""
    orders = db.execute('SELECT o.payload FROM portfolio_orders o JOIN portfolio_plans p '
                        'ON p.id=o.plan WHERE p.account=? AND p.strategy=?', (account, strategy))
    actions = db.execute('SELECT payload FROM portfolio_corporate_actions '
                         'WHERE account=? AND strategy=?', (account, strategy))
    return exact_sum(_cash_contribution(kind, decode(json.loads(payload)))
                     for kind, rows in (('order', orders), ('action', actions))
                     for payload, in rows)


def economic_cash_flow(db, account, strategy):
    """Project snapshot cash contributions in the caller's write transaction.

    Confirmation-only replay cannot represent zero-fill notional corrections.
    Source triggers also cover migration and writer-backed reducer mutations.
    """
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='portfolio_cash_totals'").fetchone():
        db.execute('CREATE TABLE portfolio_cash_totals(account TEXT,strategy TEXT,amount TEXT NOT NULL,PRIMARY KEY(account,strategy))')
        db.execute('CREATE TABLE portfolio_cash_sources(kind TEXT,identity TEXT,account TEXT,strategy TEXT,amount TEXT NOT NULL,PRIMARY KEY(kind,identity))')
        db.execute('CREATE TABLE portfolio_cash_dirty(kind TEXT,identity TEXT,PRIMARY KEY(kind,identity))')
        db.execute('CREATE INDEX portfolio_cash_order_plan_active ON portfolio_orders(plan,active)')
        for table, kind, key in (('portfolio_orders', 'order', 'id'),
                                  ('portfolio_corporate_actions', 'action', None)):
            for operation in ('INSERT', 'UPDATE', 'DELETE'):
                refs = ('OLD', 'NEW') if operation == 'UPDATE' else (('OLD',) if operation == 'DELETE' else ('NEW',))
                condition = ' WHEN OLD.payload IS NOT NEW.payload OR OLD.plan IS NOT NEW.plan OR OLD.id IS NOT NEW.id' if operation == 'UPDATE' and kind == 'order' else (
                    ' WHEN OLD.payload IS NOT NEW.payload OR OLD.account IS NOT NEW.account OR OLD.strategy IS NOT NEW.strategy OR OLD.event IS NOT NEW.event' if operation == 'UPDATE' else '')
                def identity(ref):
                    return f'{ref}.{key}' if key else f'json_array({ref}.account,{ref}.strategy,{ref}.event)'
                body = ''.join(f"INSERT OR IGNORE INTO portfolio_cash_dirty VALUES ('{kind}',{identity(ref)});" for ref in refs)
                db.execute(f'CREATE TRIGGER portfolio_cash_{kind}_{operation.lower()} AFTER {operation} ON {table}{condition} BEGIN {body} END')
            source_key = key or 'json_array(account,strategy,event)'
            db.execute(f"INSERT INTO portfolio_cash_dirty SELECT '{kind}',{source_key} FROM {table}")
        for operation in ('INSERT', 'UPDATE', 'DELETE'):
            refs = ('OLD', 'NEW') if operation == 'UPDATE' else (('OLD',) if operation == 'DELETE' else ('NEW',))
            condition = ' WHEN OLD.account IS NOT NEW.account OR OLD.strategy IS NOT NEW.strategy OR OLD.id IS NOT NEW.id' if operation == 'UPDATE' else ''
            body = ''.join(f"INSERT OR IGNORE INTO portfolio_cash_dirty SELECT 'order',id FROM portfolio_orders WHERE plan={ref}.id;" for ref in refs)
            db.execute(f'CREATE TRIGGER portfolio_cash_plan_{operation.lower()} AFTER {operation} ON portfolio_plans{condition} BEGIN {body} END')

    def post(owner, amount):
        row = db.execute('SELECT amount FROM portfolio_cash_totals WHERE account=? AND strategy=?', owner).fetchone()
        total = exact_sum((Decimal(row[0]) if row else ZERO, amount))
        db.execute('INSERT INTO portfolio_cash_totals VALUES (?,?,?) ON CONFLICT(account,strategy) DO UPDATE SET amount=excluded.amount', (*owner, str(total)))

    def dirty_sources():
        while batch := db.execute('SELECT kind,identity FROM portfolio_cash_dirty LIMIT 100').fetchall():
            yield from batch

    for kind, identity in dirty_sources():
        previous = db.execute('SELECT account,strategy,amount FROM portfolio_cash_sources WHERE kind=? AND identity=?', (kind, identity)).fetchone()
        if kind == 'order':
            current = db.execute('SELECT p.account,p.strategy,o.payload FROM portfolio_orders o JOIN portfolio_plans p ON p.id=o.plan WHERE o.id=?', (identity,)).fetchone()
        else:
            current = db.execute("SELECT account,strategy,payload FROM portfolio_corporate_actions WHERE account=json_extract(?,'$[0]') AND strategy=json_extract(?,'$[1]') AND event=json_extract(?,'$[2]')", (identity, identity, identity)).fetchone()
        if current:
            value = decode(json.loads(current[2]))
            amount = _cash_contribution(kind, value)
            owner = current[:2]
            if previous and previous[:2] == owner:
                delta = exact_sum((amount, Decimal(previous[2]).copy_negate()))
                if delta:
                    post(owner, delta)
            else:
                if previous:
                    post(previous[:2], Decimal(previous[2]).copy_negate())
                post(owner, amount)
            db.execute('INSERT INTO portfolio_cash_sources VALUES (?,?,?,?,?) ON CONFLICT(kind,identity) DO UPDATE SET account=excluded.account,strategy=excluded.strategy,amount=excluded.amount', (kind, identity, *owner, str(amount)))
        elif previous:
            post(previous[:2], Decimal(previous[2]).copy_negate())
            db.execute('DELETE FROM portfolio_cash_sources WHERE kind=? AND identity=?', (kind, identity))
        db.execute('DELETE FROM portfolio_cash_dirty WHERE kind=? AND identity=?', (kind, identity))
    row = db.execute('SELECT amount FROM portfolio_cash_totals WHERE account=? AND strategy=?', (account, strategy)).fetchone()
    return Decimal(row[0]) if row else ZERO


def _schema(db):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='portfolio_report_progress'").fetchone()
    if exists:
        return
    db.execute('CREATE TABLE portfolio_report_progress(account TEXT,strategy TEXT,through INTEGER NOT NULL,revision INTEGER NOT NULL,initial TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(account,strategy))')
    db.execute('CREATE TABLE portfolio_report_orders(account TEXT,strategy TEXT,client_id TEXT,quantity TEXT NOT NULL,fee TEXT NOT NULL,notional TEXT NOT NULL,PRIMARY KEY(account,strategy,client_id))')
    db.execute('CREATE TABLE portfolio_report_revisions(account TEXT,strategy TEXT,revision INTEGER NOT NULL,PRIMARY KEY(account,strategy))')
    db.execute('CREATE INDEX portfolio_report_new_events ON portfolio_confirmations(account)')
    for operation in ('INSERT', 'UPDATE', 'DELETE'):
        source = 'OLD' if operation == 'DELETE' else 'NEW'
        db.execute(f'''CREATE TRIGGER portfolio_report_actions_{operation.lower()} AFTER {operation} ON portfolio_corporate_actions
            BEGIN INSERT INTO portfolio_report_revisions VALUES ({source}.account,{source}.strategy,1)
            ON CONFLICT(account,strategy) DO UPDATE SET revision=revision+1; END''')
    db.execute('INSERT INTO portfolio_report_revisions SELECT account,strategy,1 FROM portfolio_corporate_actions GROUP BY account,strategy')


def lifecycle_report(store, *, request, starting_inventory, account, official_equity,
                     adjustments, initial_capital, derivatives=False, reduce_only=False):
    """Replay newly committed confirmations, returning totals without lifetime fills.

    The caller owns the transaction. A new effective-time corporate action or a
    changed initial basis rebuilds this projection from retained journal facts.
    """
    db = store.db
    _schema(db)
    owner = (request['account'], request['strategy'])
    initial = dumps(dict(inventory={symbol: (value.quantity, value.cost_basis)
                                    for symbol, value in starting_inventory.items()}, derivatives=derivatives))
    revision_row = db.execute('SELECT revision FROM portfolio_report_revisions WHERE account=? AND strategy=?', owner).fetchone()
    revision = revision_row[0] if revision_row else 0
    saved = db.execute('SELECT through,revision,initial,payload FROM portfolio_report_progress WHERE account=? AND strategy=?', owner).fetchone()
    rebuild = saved is None or saved[1] != revision or saved[2] != initial
    if rebuild:
        through, state = 0, {}
        db.execute('DELETE FROM portfolio_report_orders WHERE account=? AND strategy=?', owner)
    else:
        through, state = saved[0], decode(json.loads(saved[3]))
    actions = []
    if rebuild:
        actions = [decode(json.loads(row[0])) for row in db.execute(
            'SELECT payload FROM portfolio_corporate_actions WHERE account=? AND strategy=? ORDER BY rowid', owner)]
    timed = sorted((action for action in actions if 'effective_at' in action), key=lambda action: action['effective_at'])
    anchors = {}
    for action in actions:
        if 'effective_at' not in action:
            anchors.setdefault(action['after_event_id'], []).append(action)
    def symbols(action):
        return {action['symbol']} | {item['symbol'] for item in action.get('allocations', ())}
    timed_symbols = set().union(*(symbols(action) for action in timed))
    if any(symbols(action) & timed_symbols for group in anchors.values() for action in group):
        raise ValueError('cannot mix effective-time and legacy anchored corporate actions')
    last_event_time = state.get('last_event_time')
    through_end = db.execute('SELECT coalesce(max(rowid),0) FROM portfolio_confirmations WHERE account=?', (owner[0],)).fetchone()[0]
    ordering = "json_extract(payload,'$.fields.event_time.utc'),rowid" if timed else 'rowid'
    cursor = db.execute('SELECT rowid,payload FROM portfolio_confirmations WHERE account=? AND rowid>? AND rowid<=? ORDER BY ' + ordering,
                        (owner[0], through, through_end))
    common = dict(starting_inventory=starting_inventory, account=account, prices={}, official_equity=official_equity,
                  target_weights={}, fees_in_basis=not derivatives)

    def apply(event=None, order=None, action=None):
        nonlocal last_event_time
        if event is None:
            if 'effective_at' in action:
                at = action['effective_at']
                last_event_time = max(last_event_time, at) if last_event_time is not None else at
            if 'after_event_id' in action:
                action = {**action, 'after_event_id': None}
            build_portfolio_report(intents=(), events=(), reference_prices={}, corporate_actions=(action,),
                                   accounting_state=state, reduce_only=True, **common)
            return
        intent = order['record'].snapshot.intent
        key = intent.client_order_id
        previous = db.execute('SELECT quantity,fee,notional FROM portfolio_report_orders WHERE account=? AND strategy=? AND client_id=?',
                              (*owner, key)).fetchone()
        state['cumulative'] = {key: (Decimal(previous[0]), Decimal(previous[1]))} if previous else {}
        state['notionals'] = {key: Decimal(previous[2])} if previous else {}
        build_portfolio_report(intents=(intent,), events=(event,), reference_prices={key: order['reference_price']},
                               accounting_state=state, reduce_only=True, **common)
        quantity, fee = state['cumulative'].get(key, (ZERO, ZERO))
        amount = state['notionals'].get(key, ZERO)
        db.execute('INSERT INTO portfolio_report_orders VALUES (?,?,?,?,?,?) ON CONFLICT(account,strategy,client_id) DO UPDATE SET quantity=excluded.quantity,fee=excluded.fee,notional=excluded.notional',
                   (*owner, key, str(quantity), str(fee), str(amount)))
        state.pop('cumulative', None)
        state.pop('notionals', None)

    mixed = bool(timed and anchors)
    deferred_anchors = []
    anchor_time = None
    for action in anchors.pop(None, ()):
        apply(action=action)
    for batch in iter(lambda: cursor.fetchmany(100), []):
        for _, payload in batch:
            event = decode(json.loads(payload))
            row = db.execute('SELECT p.strategy,o.payload FROM portfolio_orders o JOIN portfolio_plans p ON p.id=o.plan WHERE o.id=? AND p.account=?',
                             (event.client_order_id, owner[0])).fetchone()
            if row is None or row[0] != owner[1]:
                continue
            # Newly received historical events may change a corporate-action boundary.
            if not rebuild and last_event_time is not None and event.event_time <= last_event_time and revision:
                db.execute('DELETE FROM portfolio_report_progress WHERE account=? AND strategy=?', owner)
                return lifecycle_report(store, request=request, starting_inventory=starting_inventory, account=account,
                                        official_equity=official_equity, adjustments=adjustments,
                                        initial_capital=initial_capital, derivatives=derivatives, reduce_only=reduce_only)
            if deferred_anchors and event.event_time != anchor_time:
                for action in deferred_anchors:
                    apply(action=action)
                deferred_anchors.clear()
            while timed and timed[0]['effective_at'] <= event.event_time:
                apply(action=timed.pop(0))
            apply(event=event, order=decode(json.loads(row[1])))
            attached = anchors.pop(event.event_id, ())
            if mixed:
                deferred_anchors.extend(attached)
                anchor_time = event.event_time
            else:
                for action in attached:
                    apply(action=action)
            last_event_time = max(last_event_time, event.event_time) if last_event_time is not None else event.event_time
    for action in deferred_anchors:
        apply(action=action)
    for action in timed:
        apply(action=action)
    if anchors:
        raise ValueError('corporate action lacks its confirmation boundary')
    state['last_event_time'] = last_event_time
    db.execute('INSERT INTO portfolio_report_progress VALUES (?,?,?,?,?,?) ON CONFLICT(account,strategy) DO UPDATE SET through=excluded.through,revision=excluded.revision,initial=excluded.initial,payload=excluded.payload',
               (*owner, through_end, revision, initial, dumps(state)))
    if reduce_only:
        return state
    result = build_portfolio_report(starting_inventory=starting_inventory, intents=(), events=(), reference_prices={},
        account=account, prices={p.instrument_id: p.mark_price for p in account.positions}, official_equity=official_equity,
        target_weights=request['weights'], adjustments=adjustments, economic_multipliers=request['multipliers'],
        initial_capital=initial_capital, quote_currency='USD', fees_in_basis=not derivatives, accounting_state=state)
    return replace(result, fills=())
