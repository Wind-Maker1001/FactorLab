"""One cash or cross-margin pool. Targets are long integer lots per strategy instance."""
import json
import sqlite3
from contextlib import closing
from uuid import uuid4
from decimal import Decimal as D
from pathlib import Path

from .alpaca import Alpaca
from .exchange import Exchange
from .execution import Journal, _same_fill
from .ledger import Pool


class ReportConflict(ValueError):
    """A delivered local Exchange report differs from its durable source."""


class Portfolio(Journal):
    def __init__(self, directory, asset, cash=10000):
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
            if account.remote_cursor:
                with closing(sqlite3.connect(market.as_uri()+'?mode=ro', uri=True)) as db:
                    self._check_prefix(db, account.remote_cursor)
            self.venue = Exchange(market, protocol)
            self.callback(self.venue.db.close)
            if not self.db.execute('SELECT 1 FROM events LIMIT 1').fetchone():
                identity = uuid4().hex
                with self.venue.db as db:
                    db.execute('CREATE TABLE simulation(asset TEXT NOT NULL, id TEXT NOT NULL)')
                    db.execute('INSERT INTO simulation VALUES(?,?)', (asset, identity))
                # Commit opening last: interrupted pairs never qualify as legacy accounts.
                self.append(dict(kind='opening', cash=str(cash), asset=asset, simulation_id=identity))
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

    def _sync(self, venue, now):
        if not venue.online:
            return False
        self.receive(venue, now)
        return self.account.remote_cursor == self._check_tail(venue)

    def restart(self, venue, now, stop=None):
        if self.account.control != 'RUNNING':
            return False
        return super().restart(venue, self._clock(now), stop)

    def reconcile(self, now):
        return self._sync(self.venue, self._clock(now))

    def resume(self, now):
        return self.venue.online and self.restart(self.venue, now)

    def cancel(self, oid, now):
        if self.account.control == 'RUNNING' and self.venue.online:
            self._check_tail(self.venue)
            self.venue.cancel(oid, self._clock(now))
            self.reconcile(now)

    def minute(self, now, ticks, targets, *, tif='GTC', end=None, send_before=None, states=None, actions=()):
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
        tradable = self.venue.trade(now, ticks, reports)
        if not self.resume(now):
            return False
        if now < self.account.time:
            return False
        if states is not None:
            if not isinstance(states, dict) or not all(isinstance(k, str) for k in states):
                raise ValueError('expected states keyed by instance')
            states = json.loads(json.dumps(states, allow_nan=False))
        for quantities in targets.values():
            self.account.validate_targets(quantities)
        deadline = now + 60 if send_before is None else send_before
        orders = {}
        if now < deadline and (end is None or now < end):
            available = self.account.available
            for symbol in sorted(targets):
                if symbol not in tradable:
                    continue
                order = self.account.plan(symbol, targets[symbol], available, tif, end, deadline)
                if order:
                    oid = f'{symbol}-{now}'
                    orders[oid] = order
                    available -= abs(order['qty']) * D(order['reserve'])
        event = dict(kind='decision', time=now, orders=orders)
        clipped = {symbol: {owner: q for owner, q in lots.items() if q < 0}
                   for symbol, lots in targets.items() if any(q < 0 for q in lots.values())}
        if clipped:
            event['long_only_clipped_to_zero'] = clipped
        if states:
            event['states'] = states
        self.append(event)
        if orders:
            self.resume(now)
        return True
