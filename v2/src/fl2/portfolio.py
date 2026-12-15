"""One cash or cross-margin pool. Targets are long integer lots per strategy instance."""
import json
from decimal import Decimal as D
from pathlib import Path

from .alpaca import Alpaca
from .exchange import Exchange
from .execution import Journal
from .ledger import Pool


class ReportConflict(ValueError):
    """A delivered local Exchange report differs from its durable source."""


class Portfolio(Journal):
    def __init__(self, directory, asset, cash=10000):
        root = Path(directory)
        super().__init__(root / f'{asset}-pool.sqlite', Pool(asset, cash))
        self.venue = Exchange(root / f'{asset}-market.sqlite', self.account.market)
        self.callback(self.venue.db.close)
        if not self.db.execute('SELECT 1 FROM events LIMIT 1').fetchone():
            self.append(dict(kind='opening', cash=str(cash)))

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
            original = next(source, None)
            if original is None or original[0] != expected:
                raise ReportConflict(f'missing original Exchange report {expected}')
            body = json.loads(original[1])
            body.pop('received_at', None)
            body['seq'] = expected
            if 'received_at' in event:
                body['received_at'] = event['received_at']
            if event != body or any(type(event[k]) is not type(v) for k,v in body.items()):
                raise ReportConflict(f'conflicting Exchange report {expected}')
            yield body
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
