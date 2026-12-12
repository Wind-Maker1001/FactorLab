"""Single writer per SQLite account. Only READY proves no send was attempted."""
import json
from copy import deepcopy
import os
import time
from itertools import islice
import sqlite3
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

from .ledger import Account
from .simulation import decision, report, simulate, stream
from .venues import Venue


class Journal(ExitStack):
    def __init__(self, path, account):
        super().__init__()
        try:
            lock = self.enter_context(open(str(path) + '.lock', 'a+b'))
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(path)
            self.callback(self.db.close)
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, body TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS fills ON events(json_extract(body,'$.fid'))
                    WHERE json_extract(body,'$.kind')='fill';
                CREATE TABLE IF NOT EXISTS checkpoint(id INTEGER PRIMARY KEY, seq INTEGER, body TEXT);
            """)
            self.account = account
            offset = 0
            saved = self.db.execute('SELECT seq, body FROM checkpoint').fetchone()
            if saved:
                seq, raw = saved
                data = json.loads(raw)
                if data['asset'] != self.account.asset:
                    raise ValueError('wrong account')
                # Pre-attribution pool snapshots omit all owner flows before seq.
                if 'flows' in data:
                    self.restore(data)
                    offset = seq
            cursor = self.db.execute('SELECT body FROM events WHERE seq>? ORDER BY seq', (offset,))
            while page := cursor.fetchmany(512):
                for raw, in page:
                    self.apply(json.loads(raw))
        except BaseException:
            self.close()
            raise

    def append(self, event):
        self.append_many([event])

    def append_many(self, events):
        batch = list(events)
        with self.db:
            self.db.executemany('INSERT INTO events(body) VALUES(?)',
                                ((json.dumps(e),) for e in batch))
        for event in batch:
            self.apply(event)

    def checkpoint(self, interrupt=False):
        # The venue cursor covers the immutable prefix, including its execution IDs.
        raw = self.dump()
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO checkpoint SELECT 1,coalesce(max(seq),0),? FROM events',
                            (raw,))
            if interrupt:
                raise InterruptedError('checkpoint')


    def apply(self, event):
        self.account.apply(event)

    def dump(self):
        return json.dumps(vars(self.account.pool), default=str)

    def restore(self, data):
        a = self.account.pool
        if 'basis' in data:
            data['cost'] = {a.asset: data.pop('basis')}
            data['marks'] = {a.asset: data.pop('price')}
            data['positions'] = {a.asset: data['positions']}
            for order in data['pending'].values():
                order.update(symbol=a.asset, filled=0)
                if 'expires_at' in order:
                    order['send_before'] = order.pop('expires_at')
        for key, value in vars(a).items():
            if isinstance(value, Decimal) and key in data:
                data[key] = Decimal(data[key])
        for name in ('cost', 'marks', 'flows'):
            data[name] = {k: Decimal(v) for k, v in data.get(name, {}).items()}
        vars(a).update(data)

    def facts(self, venue, now=None):
        rows = venue.facts(self.account.remote_cursor)
        fresh = set()
        for event in rows:
            if now is not None and venue.records_receipt:
                event['received_at'] = now
            if event['kind'] == 'fill':
                fid = event['fid']
                if fid in fresh or self.db.execute(
                    "SELECT 1 FROM events WHERE json_extract(body,'$.kind')='fill' "
                    "AND json_extract(body,'$.fid')=?", (fid,)
                ).fetchone():
                    event = dict(kind='duplicate', seq=event['seq'])
                else:
                    fresh.add(fid)
            yield event

    def receive(self, venue, now=None, *, collect=False):
        events = self.facts(venue, now)
        fills = []
        while page := list(islice(events, 256)):
            self.append_many(page)
            if collect:
                fills.extend({k: v for k, v in event.items() if k != 'seq'}
                             for event in page if event['kind'] == 'fill')
        return fills

    def restart(self, venue, now, stop=None):
        self.receive(venue, now)
        sent = False
        for oid, order in list(self.account.pending.items()):
            if order['status'] == 'UNKNOWN' and venue.absent(oid, order):
                self.append(dict(kind='terminal', oid=oid, cumulative=0,
                                 reason='confirmed_absent', ended_at=now))
            if order['status'] != 'READY':
                continue
            if now >= order['send_before'] or (order.get('end') is not None and now >= order['end']):
                self.append(dict(kind='terminal', oid=oid, cumulative=0, reason='unsent', ended_at=now))
                continue
            self.append(dict(kind='sending', oid=oid))
            if stop == 'unknown':
                raise InterruptedError(stop)
            venue.send(oid, order, now)
            sent = True
            if stop == 'accepted':
                raise InterruptedError(stop)
        if sent:
            self.receive(venue, now)
        return True


class Book(Journal):
    def __init__(self, path, asset):
        super().__init__(path, Account(asset))

    def trace(self):
        projection = Account(self.account.asset)
        fills = []
        current = None
        for raw, in self.db.execute('SELECT body FROM events ORDER BY seq'):
            event = json.loads(raw)
            if event['kind'] == 'mark' and current is not None:
                yield dict(**current, **projection.snapshot())
                fills = []
                current = None
            projection.apply(event)
            if event['kind'] == 'fill':
                fills.append({k: v for k, v in event.items() if k != 'seq'})
            elif event['kind'] == 'decision':
                current = dict(time=projection.time, targets=event['targets'], order=event['order'], fills=fills)
        if current is not None:
            yield dict(**current, **projection.snapshot())

    def reconcile(self, venue):
        return self.receive(venue, collect=True)

    def resume(self, venue, now, stop=None):
        return self.restart(venue, now, stop)


def execute(book, venue, events, package, decide):
    account = book.account
    for tick, forecast in events:
        now = tick['time']
        if now <= account.time:
            continue
        if any(o['status'] != 'LIVE' for o in account.pending.values()):
            book.resume(venue, now)
        venue.trade(tick)
        batch = [dict(kind='mark', price=tick['price'], time=now, funding=tick.get('funding', 0)),
                 *book.facts(venue)]
        preview = deepcopy(account)
        for event in batch:
            preview.apply(event)
        fills = [{k: v for k, v in event.items() if k != 'seq'} for event in batch if event['kind'] == 'fill']
        targets, state, order = decision(preview, tick, forecast, package, decide)
        batch.append(dict(kind='decision', state=state, order=order, targets=targets))
        book.append_many(batch)
        if order:
            book.resume(venue, now)
        position, cash, basis = venue.db.execute('SELECT position,cash,basis FROM balance').fetchone()
        count = venue.db.execute('SELECT count(*) FROM orders').fetchone()[0]
        if (position, Decimal(cash), Decimal(basis), count) != (
            account.position, account.cash, account.basis, account.count
        ):
            raise ValueError(f'{account.asset} remote account diverged at {now}')
        yield dict(time=now, targets=targets, order=order, fills=fills, **account.snapshot())


def replay(output, decide):
    directory = Path(output)
    frozen = json.loads((directory / 'rules.json').read_text(encoding='utf8'))
    results = {}
    for asset, package in frozen['assets'].items():
        events = list(stream(directory, asset, package.get('forecasts', ())))
        with Book(directory / f'{asset}.sqlite', asset) as book:
            remote = Venue(directory / f'{asset}-venue.sqlite', asset)
            book.callback(remote.db.close)
            path = directory / f'{asset}-execution.json'
            if events and book.account.time == events[-1][0]['time']:
                book.resume(remote, book.account.time)
            for _ in execute(book, remote, events, package, decide):
                pass
            trace = list(book.trace())
            for expected, actual in zip(simulate(events, asset, package, decide), trace, strict=True):
                if expected != actual:
                    raise ValueError(f"{asset} diverged at {expected['time']}: {actual} vs {expected}")
            path.write_text(json.dumps(trace), encoding='utf8')
            book.checkpoint()
            results[asset] = report(trace)
    return results


def recover(output, now=None):
    directory = Path(output)
    results = {}
    for asset in ('stock', 'perp'):
        with Book(directory / f'{asset}.sqlite', asset) as book:
            venue = Venue(directory / f'{asset}-venue.sqlite', asset)
            book.callback(venue.db.close)
            try:
                book.resume(venue, int(time.time()) if now is None else now)
            except ConnectionError:
                results[asset] = {'risk': 'UNRECONCILED'}
            else:
                results[asset] = book.account.snapshot()
    return results
