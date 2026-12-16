"""One cash or cross-margin pool. Targets are long integer lots per strategy instance."""
import json
import sqlite3
from contextlib import closing
from functools import wraps
from uuid import uuid4
from decimal import Decimal as D
from pathlib import Path

from .alpaca import Alpaca
from .amounts import ledger_context
from .exchange import Exchange
from .execution import Journal, _same_fill
from .ledger import Pool


class ReportConflict(ValueError):
    """A delivered local Exchange report differs from its durable source."""


def _recovery_turn(method):
    # Nested cancellation and dispatch syncs share queries only for the same submission.
    @wraps(method)
    @ledger_context()
    def run(self, *args, **kwargs):
        if self._adapter is None or self._inspected is not None:
            return method(self, *args, **kwargs)
        self._inspected = {}
        try:
            return method(self, *args, **kwargs)
        finally:
            self._inspected = None
    return run


class Portfolio(Journal):
    _inspected = None

    @ledger_context()
    def __init__(self, directory, asset, cash=10000, *, adapter=None):
        self._adapter = adapter
        scope = None if adapter is None else dict(adapter.scope)
        if adapter is not None and scope['venue'] != {'stock':'alpaca','perp':'usdm'}[asset]:
            raise ValueError('wrong adapter market')
        root = Path(directory).absolute()
        pool = root / f'{asset}-pool.sqlite'
        market = root / f'{asset}-market.sqlite'
        account = Pool(asset, cash)
        protocol = account.market

        def check_pair():
            # Run under the journal writer lock, before either schema can be created.
            if not pool.exists() and not market.exists():
                return
            if not pool.is_file() or not market.is_file():
                raise ValueError('missing simulation database')
            with closing(sqlite3.connect(pool.as_uri()+'?mode=ro', uri=True)) as db:
                first = db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()
                if not first or (opening := json.loads(first[0])).get('kind') != 'opening':
                    raise ValueError('incomplete simulation opening')
                if opening.get('adapter_scope') != scope:
                    raise ValueError('adapter scope mismatch')
                if adapter is not None and opening.get('shared_utc', False) != adapter.shared_utc:
                    raise ValueError('adapter clock basis mismatch')
                identity = opening.get('simulation_id')
                saved = db.execute("SELECT json_extract(body,'$.simulation_id') FROM checkpoint").fetchone()
                if saved and saved[0] != identity:
                    raise ValueError('checkpoint simulation mismatch')
            with closing(sqlite3.connect(market.as_uri()+'?mode=ro', uri=True)) as db:
                tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {'reports', 'clock', 'equities' if asset == 'stock' else 'futures'} <= tables:
                    raise ValueError('incomplete or wrong simulation market')
                if 'simulation' in tables:
                    pair = db.execute('SELECT asset, id FROM simulation').fetchall()
                    if not identity or opening.get('asset') != asset or pair != [(asset, identity)]:
                        raise ValueError('simulation pair mismatch')
                elif 'simulation_id' in opening:
                    raise ValueError('missing simulation identity')

        super().__init__(pool, account, before_open=check_pair)
        try:
            existing = self.db.execute('SELECT 1 FROM events LIMIT 1').fetchone()
            if existing:
                with closing(sqlite3.connect(market.as_uri()+'?mode=ro', uri=True)) as db:
                    self._check_prefix(db, account.remote_cursor)
            if adapter is not None:
                self.db.execute("""
                    CREATE INDEX IF NOT EXISTS closed_oid ON events(json_extract(body,'$.oid'))
                    WHERE json_extract(body,'$.kind') IN ('fill','terminal')
                """)
                self.db.execute("""
                    CREATE INDEX IF NOT EXISTS proof_seq ON events(seq)
                    WHERE json_extract(body,'$.kind') IN ('accept','fill')
                """)
                if asset == 'perp':
                    self.db.execute("""
                        CREATE INDEX IF NOT EXISTS income_seq ON events(seq)
                        WHERE json_extract(body,'$.kind') IN ('funding_notice','funding')
                    """)
                    # A nonempty JSON object necessarily has a member separator.
                    self.db.execute("""
                        CREATE INDEX IF NOT EXISTS orders_seq ON events(seq)
                        WHERE json_extract(body,'$.kind')='decision'
                          AND instr(json_extract(body,'$.orders'), ':') > 0
                    """)
                    self.db.execute("""
                        CREATE INDEX IF NOT EXISTS scope_seq ON events(seq)
                        WHERE json_type(body,'$.adapter_scope') IS NOT NULL
                           OR json_type(body,'$.venue') IS NOT NULL
                           OR json_type(body,'$.environment') IS NOT NULL
                           OR json_type(body,'$.account') IS NOT NULL
                    """)
            self.venue = Exchange(market, protocol)
            self.callback(self.venue.db.close)
            if not existing:
                identity = uuid4().hex
                with self.venue.db as db:
                    db.execute('CREATE TABLE simulation(asset TEXT NOT NULL, id TEXT NOT NULL)')
                    db.execute('INSERT INTO simulation VALUES(?,?)', (asset, identity))
                # Commit opening last: interrupted pairs never qualify as legacy accounts.
                opening = dict(kind='opening', cash=str(cash), asset=asset, simulation_id=identity)
                if scope is not None:
                    opening.update(adapter_scope=scope, shared_utc=adapter.shared_utc)
                self.append(opening)
        except BaseException:
            self.close()
            raise

    def _clock(self, now):
        return max(now, self.venue.time, self.account.time, self.account.decision_time, self.account.control_time)

    def _control(self, now, state, allowed):
        if type(now) is not int or now < self._clock(now):
            raise ValueError('nondecreasing integer control time required')
        if self.account.control not in allowed:
            raise ValueError('incompatible account control state')
        events = [dict(kind='account_control', time=now, state=state)]
        if state != 'RUNNING':
            # Only READY precedes the durable sending record. Retire it in
            # the same transaction so a later restart cannot send old intent.
            events.extend(dict(kind='terminal', oid=oid, cumulative=0, reason='unsent', ended_at=now)
                          for oid, order in self.account.pending.items() if order['status'] == 'READY')
        self.append_many(events)

    def stop(self, now):
        self._control(now, 'STOPPED', ('RUNNING', 'STOPPED'))

    def halt(self, now):
        self._control(now, 'HALTED', ('RUNNING', 'STOPPED', 'HALTED'))

    def clear_stop(self, now):
        self._control(now, 'RUNNING', ('STOPPED',))

    def clear_halt(self, now):
        self._control(now, 'RUNNING', ('HALTED',))

    def _check_prefix(self, db, cursor):
        with closing(db.cursor()) as source, closing(self.db.cursor()) as receipts:
            source.execute('SELECT seq,body FROM reports WHERE seq<=? ORDER BY seq', (cursor,))
            receipts.execute("SELECT seq,body FROM events WHERE json_extract(body,'$.seq') IS NOT NULL ORDER BY seq")
            for expected in range(1, cursor + 1):
                row = next(receipts, None)
                if row is None or (event := json.loads(row[1]))['seq'] != expected:
                    raise ReportConflict(f'missing Pool receipt {expected}')
                original = next(source, None)
                if event['kind'] == 'duplicate' and original and original[0] == expected:
                    # Older duplicate receipts retained only the sequence, not the fill ID.
                    fill = json.loads(original[1])
                    if fill['kind'] == 'fill':
                        first = self.db.execute("SELECT body FROM events WHERE json_extract(body,'$.kind')='fill' "
                                                "AND json_extract(body,'$.fid')=? AND seq<?", (fill['fid'], row[0])).fetchone()
                        if first and _same_fill(json.loads(first[0]), fill):
                            continue
                # Exact extension proves equality after replacing the two local fields.
                # Other encodings and non-reflexive NaN values need the semantic comparison.
                received = event.get('received_at')
                if (original and original[0] == expected and type(received) is int
                        and isinstance(raw := original[1], str) and raw.endswith('}') and 'NaN' not in raw
                        and row[1] == raw[:-1] + f', "seq": {expected}, "received_at": {received}}}'):
                    continue
                self._checked_report(original, expected, event)
            if next(receipts, None) is not None:
                raise ReportConflict('Pool receipts exceed restored cursor')

    @staticmethod
    def _checked_report(original, expected, event):
        if original is None or original[0] != expected:
            raise ReportConflict(f'missing original Exchange report {expected}')
        body = json.loads(original[1])
        body.pop('received_at', None)
        body['seq'] = expected
        if 'received_at' in event:
            body['received_at'] = event['received_at']
        if event != body or any(type(event[k]) is not type(v) for k,v in body.items()):
            raise ReportConflict(f'conflicting Exchange report {expected}')
        return body

    def _reports(self, venue):
        # Only the local Exchange report sequence is dense, not execution IDs.
        expected = self.account.remote_cursor + 1
        source = None
        for event in super()._reports(venue):
            if type(event['seq']) is not int or event['seq'] != expected:
                break
            if source is None:
                source = venue.db.execute('SELECT seq,body FROM reports WHERE seq>=? ORDER BY seq',
                                          (expected,))
            yield self._checked_report(next(source, None), expected, event)
            expected += 1

    def _check_tail(self, venue):
        # A new report can reuse a missing sequence before the next sync.
        tail = venue.report_tail
        if tail < self.account.remote_cursor:
            raise ReportConflict(f'Exchange report tail {tail} behind cursor {self.account.remote_cursor}')
        return tail

    @_recovery_turn
    def receive(self, venue, now=None, *, collect=False, direct=None, recover=None):
        if self._adapter is not None:
            for oid, order in self.account.pending.items():
                if order['status'] != 'UNKNOWN' or self._inspected.get(oid) == order['attempt']:
                    continue
                observation = self._adapter.inspect(oid, order)
                self._inspected[oid] = order['attempt']
                if observation is not None:
                    self.append(observation)
            def validate(proven, on_duplicate):
                verified = True
                def checked():
                    nonlocal verified
                    for event in self.facts(venue, now, on_duplicate=on_duplicate):
                        if event['kind'] in ('fill', 'terminal') and not proven(event):
                            verified = False
                        yield event
                # Include committed but unapplied receipts before the staged deliveries.
                if self._project_reports(checked(), final=True) != venue.report_tail:
                    raise ReportConflict('incomplete external report prefix')
                return verified
            result = self._adapter.receive(venue, self.account.pending, self.account.remote_cursor, self.db, validate, direct, recover)
            if not result:
                return None
            evidence, complete = result
        fills = super().receive(venue, now, collect=collect)
        if self._adapter is not None:
            self._adapter.resolve(venue, evidence)
            if not complete:
                return None
        return fills

    def _sync(self, venue, now, *, recover=None):
        if not venue.online:
            return False
        if self._adapter is not None:
            self._check_tail(venue)
            generation = self._adapter.generation
        if self.receive(venue, now, recover=recover) is None:
            return False
        if self.account.remote_cursor != self._check_tail(venue):
            return False
        if self._adapter is not None:
            cut = self._adapter.cut(venue)
            if generation != cut[0] or not venue.online:
                return False
        return True

    def _unresolved(self):
        return any(o['status'] not in ('READY', 'LIVE') or 'cancel_id' in o
                   for o in self.account.pending.values())

    def _admit_external(self, venue, now, cut, oid=None):
        if self._unresolved() or cut != self._adapter.cut(venue):
            return False
        options = dict(post=self.append_many, generation=cut[0]) if self.account.asset == 'perp' else {}
        if not self._adapter.recovered(venue, self.account, self.db, oid, **options):
            return False
        # Detect reports arriving during capture. Only the venue can make submission atomic.
        return self._sync(venue, now) and cut == self._adapter.cut(venue) and not self._unresolved()

    @_recovery_turn
    def restart(self, venue, now, stop=None):
        if self.account.control != 'RUNNING':
            return False
        for oid, order in tuple(self.account.pending.items()):
            if 'cancel_requested' in order and order['status'] == 'LIVE':
                if not self.reconcile(now):
                    return False
                current = self.account.pending.get(oid)
                if current and current['status'] == 'LIVE' and 'cancel_requested' in current:
                    self.cancel(oid, now)
        return super().restart(venue, self._clock(now), stop)

    def reconcile(self, now):
        return self._sync(self.venue, self._clock(now))

    def recover_fills(self, oid, now):
        """Report completion of an eligible order, not account admission. Never send or cancel."""
        if self._adapter is None:
            return 'unavailable'
        order = self.account.pending.get(oid)
        if not order or order['status'] != 'AWAITING_FILLS':
            self.reconcile(now)
            return 'inactive'
        # Synchronization can fail after this order's fills have committed.
        self._sync(self.venue, self._clock(now), recover=oid)
        return 'recovered' if oid not in self.account.pending else 'unavailable'

    def resume(self, now):
        return self.restart(self.venue, now)

    def _advance(self, now, ticks, reports=()):
        if self._adapter is None:
            return self.venue.trade(now, ticks, reports)
        if reports:
            raise ValueError('simulation actions on external venue')
        return self.venue.quotes(now, ticks)

    def _cancel_response(self, now, direct=None):
        if direct is None:
            return self.account.pending if self.reconcile(now) else None
        return self.receive(self.venue, self._clock(now), direct=direct) is not None

    @_recovery_turn
    def recover_cancel(self, oid, now):
        """Return only the cancellation query status, never dispatch a retry.

        Account-wide synchronization runs first. Even an unavailable query
        can therefore follow posted fills or terminals for other orders.
        """
        if self._adapter is None or not self.reconcile(now):
            return 'unavailable'
        order = self.account.pending.get(oid)
        if not order or order['status'] != 'LIVE' or 'cancel_id' not in order:
            return 'inactive'
        result = self._adapter.recover_cancel(self.venue, oid, order, lambda direct=None: self._cancel_response(now, direct), self.db)
        self.receive(self.venue, self._clock(now))
        return result

    @_recovery_turn
    def cancel(self, oid, now):
        if self.account.control == 'RUNNING' and self.venue.online:
            self._check_tail(self.venue)
            if self._adapter is None:
                self.venue.cancel(oid, self._clock(now))
            elif self.reconcile(now):
                order = self.account.pending.get(oid)
                if order and order['status'] == 'LIVE' and 'cancel_id' not in order:
                    request = self._adapter.cancel_request(oid, order)
                    self.append(dict(request, kind='cancel_attempt', time=self._clock(now)))
                    self._adapter.cancel(self.venue, request,
                                         lambda direct=None: self._cancel_response(now, direct), self.db, order)
            self.reconcile(now)

    @_recovery_turn
    def minute(self, now, ticks, targets, *, tif='GTC', end=None, send_before=None, states=None, actions=(), intents=None, cancels=None):
        if tif not in ('DAY', 'IOC', 'GTC') or tif == 'DAY' and (end is None or self.account.market != Alpaca):
            raise ValueError('DAY requires an equity session close')
        if self.account.control != 'RUNNING':
            return False
        if now <= self.account.decision_time:
            return self.resume(now)
        if now < self._clock(now):
            self.resume(now)
            return False
        reports = ()
        if actions or self.account.actions:
            from .actions import prepare
            if now > self.venue.time:
                if not self.reconcile(now):
                    return False
                reports = prepare(self, ticks, now, actions)
        self._check_tail(self.venue)
        tradable = self._advance(now, ticks, reports)
        if not self.resume(now):
            return False
        if now < self.account.time:
            return False
        if states is not None:
            if not isinstance(states, dict) or not all(isinstance(k, str) for k in states):
                raise ValueError('expected states keyed by instance')
            states = json.loads(json.dumps(states, allow_nan=False))
        if intents or any('intent' in o for o in self.account.pending.values()):
            independent = {item['symbol'] for items in (intents or {}).values() for item in items}
            aggregate = set(targets)
            for order in self.account.pending.values():
                (independent if 'intent' in order else aggregate).add(order['symbol'])
            if independent & aggregate:
                raise ValueError('cannot mix targets and independent orders on the same symbol')
        for quantities in targets.values():
            self.account.validate_targets(quantities)
        deadline = now + 60 if send_before is None else send_before
        orders, results = {}, {}
        expired = now >= deadline or (end is not None and now >= end)
        if not expired:
            available = self.account.available
            for symbol in sorted(targets):
                if symbol not in tradable:
                    continue
                order = self.account.plan(symbol, targets[symbol], available, tif, end, deadline)
                if order:
                    oid = f'{symbol}-{now}'
                    orders[oid] = order
                    available -= abs(order['qty']) * D(order['reserve'])
        active = {(owner, o['intent']): oid for oid, o in self.account.pending.items()
                  if 'intent' in o for owner in o['owners']}
        for owner in sorted(intents or {}):
            for index, item in enumerate(intents[owner]):
                symbol, key = item['symbol'], item['key']
                if not isinstance(key, str) or not key or symbol not in ticks:
                    raise ValueError('invalid order key or missing symbol quote')
                price = self.account.validate_intent(item['qty'], item['limit'])
                result = dict(index=index, key=key, symbol=symbol, status='not_admitted')
                results.setdefault(owner, []).append(result)
                if expired:
                    result['reason'] = 'expired'
                elif (owner, key) in active:
                    result.update(reason='active_key', existing_oid=active[owner, key])
                elif symbol not in tradable:
                    result['reason'] = 'not_tradable'
                else:
                    order, reason = self.account.independent(owner, symbol, item['qty'], price,
                                                             available, tif, end, deadline, orders.values())
                    if not order:
                        result['reason'] = reason
                        continue
                    oid = f'{symbol}-{now}-{len(orders)}'
                    order['intent'] = key
                    orders[oid] = order
                    active[owner, key] = oid
                    available -= self.account.reservation(order)
                    result.update(status='accepted', oid=oid)
        event = dict(kind='decision', time=now, orders=orders)
        if results:
            event['order_results'] = results
        if cancels:
            event['cancels'] = {}
            for oid, owner in cancels.items():
                order = self.account.pending.get(oid)
                if order is None:
                    continue
                if 'intent' not in order or set(order['owners']) != {owner}:
                    raise ValueError(f'{owner}: foreign cancellation')
                event['cancels'][oid] = owner
        clipped = {symbol: {owner: q for owner, q in lots.items() if q < 0}
                   for symbol, lots in targets.items() if any(q < 0 for q in lots.values())}
        if clipped:
            event['long_only_clipped_to_zero'] = clipped
        if states:
            event['states'] = states
        self.append(event)
        if orders or event.get('cancels'):
            sent = self.resume(now)
            if self._adapter is not None:
                return sent
        return True
