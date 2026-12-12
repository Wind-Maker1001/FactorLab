"""Single writer per SQLite account. Only READY proves no send was attempted."""
import json
from copy import deepcopy
import os
import time
import sqlite3
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

from .ledger import Account
from .simulation import decision, report, simulate, stream
from .venues import Venue


def apply(a, event):
    data = event.copy()
    kind = data.pop('kind')
    if 'seq' in data:
        a.remote_cursor = data.pop('seq')
    if kind == 'duplicate':
        return
    if kind == 'decision':
        a.state = data['state']
        if data['order']:
            a.order(**data['order'])
    elif kind == 'sending':
        a.pending[data['oid']]['status'] = 'UNKNOWN'
    elif kind == 'accept':
        a.pending[data['oid']]['status'] = 'LIVE'
        a.count += 1
    elif kind == 'mark':
        a.mark(**data)
    elif kind == 'cancel':
        a.cancel(**data)
    elif kind == 'fill':
        a.fill(**data)
        # The journal's unique index persists identity across projection rebuilds.
        a.seen.clear()
    else:
        raise ValueError(kind)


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
                offset, raw = saved
                self.restore(raw)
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


class Book(Journal):
    def __init__(self, path, asset):
        super().__init__(path, Account(asset))

    def apply(self, event):
        apply(self.account, event)

    def restore(self, raw):
        data = json.loads(raw)
        if data['asset'] != self.account.asset:
            raise ValueError('wrong account')
        for key, value in vars(self.account).items():
            if isinstance(value, Decimal):
                data[key] = Decimal(data[key])
        data['flows'] = {k: Decimal(v) for k, v in data['flows'].items()}
        self.account.__dict__.update(data)

    def dump(self):
        data = vars(self.account).copy()
        del data['seen']
        raw = json.dumps(data, default=str)
        return raw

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
            apply(projection, event)
            if event['kind'] == 'fill':
                fills.append({k: v for k, v in event.items() if k != 'seq'})
            elif event['kind'] == 'decision':
                current = dict(time=projection.time, targets=event['targets'], order=event['order'], fills=fills)
        if current is not None:
            yield dict(**current, **projection.snapshot())

    def facts(self, venue):
        fresh = set()
        for event in venue.facts(self.account.remote_cursor):
            if event['kind'] == 'fill':
                fid = event['fid']
                if fid in fresh or self.db.execute(
                    "SELECT 1 FROM events WHERE json_extract(body,'$.kind')='fill' "
                    "AND json_extract(body,'$.fid')=?", (fid,)
                ).fetchone():
                    yield dict(kind='duplicate', seq=event['seq'])
                    continue
                fresh.add(fid)
            yield event

    def reconcile(self, venue):
        fills = []
        for event in self.facts(venue):
            self.append(event)
            if event['kind'] == 'fill':
                fills.append({k: v for k, v in event.items() if k != 'seq'})
        return fills

    def resume(self, venue, now, stop=None):
        self.reconcile(venue)
        for oid, order in list(self.account.pending.items()):
            if order['status'] != 'READY':
                continue
            if now >= order.get('send_before', order.get('expires_at')):
                self.append(dict(kind='cancel', oid=oid))
                continue
            self.append(dict(kind='sending', oid=oid))
            if stop == 'unknown':
                raise InterruptedError(stop)
            venue.send(oid, order)
            if stop == 'accepted':
                raise InterruptedError(stop)
            self.reconcile(venue)


def execute(book, venue, events, package):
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
            apply(preview, event)
        fills = [{k: v for k, v in event.items() if k != 'seq'} for event in batch if event['kind'] == 'fill']
        targets, state, order = decision(preview, tick, forecast, package)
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


def replay(output):
    directory = Path(output)
    frozen = json.loads((directory / 'rules.json').read_text(encoding='utf8'))
    results = {}
    for asset in ('stock', 'perp'):
        package = frozen['assets'][asset]
        events = list(stream(directory, asset, package['model'], package['forecasts']))
        with Book(directory / f'{asset}.sqlite', asset) as book:
            remote = Venue(directory / f'{asset}-venue.sqlite', asset)
            book.callback(remote.db.close)
            path = directory / f'{asset}-execution.json'
            if events and book.account.time == events[-1][0]['time']:
                book.resume(remote, book.account.time)
            for _ in execute(book, remote, events, package):
                pass
            trace = list(book.trace())
            for expected, actual in zip(simulate(events, asset, package), trace, strict=True):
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
