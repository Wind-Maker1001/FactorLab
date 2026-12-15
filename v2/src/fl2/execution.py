"""Single writer per SQLite account. Only READY proves no send was attempted."""
import json
from copy import copy, deepcopy
import os
import time
from tempfile import gettempdir, mkdtemp
from .publication import identity
from itertools import islice
import sqlite3
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

from .ledger import Account
from .simulation import decision, report, simulate, stream
from .quotes import quote
from .venues import Venue


class FillConflict(ValueError):
    """A previously observed execution identity has contradictory economics."""


def _same_fill(first, event):
    # Receipt timestamps and report sequences belong to deliveries, not trades.
    for key in ('oid', 'symbol', 'qty', 'executed_at', 'settle_at'):
        if type(first.get(key)) is not type(event.get(key)) or first.get(key) != event.get(key):
            return False
    return all(Decimal(str(first[key])) == Decimal(str(event[key])) for key in ('price', 'fee'))


class Journal(ExitStack):
    def __init__(self, path, account, *, before_open=None):
        super().__init__()
        try:
            lock = self.enter_context(open(str(path) + '.lock', 'a+b'))
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if before_open is not None:
                before_open()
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
                if 'flows' in data and (data['asset'] != 'stock' or 'actions' in data):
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

    def _closed_quantity(self, oid):
        # Only a terminal replay for an already retired order needs history.
        row = self.db.execute("""
            SELECT sum(CASE json_extract(body,'$.kind')
                       WHEN 'fill' THEN abs(json_extract(body,'$.qty'))
                       WHEN 'terminal' THEN 0 END)
            FROM events WHERE json_extract(body,'$.oid')=?
        """, (oid,)).fetchone()
        return row[0]

    def append_many(self, events, *, preview=None):
        batch = list(events)
        if preview is not None:
            preview.apply(batch[-1])
        elif any(e['kind'] == 'fill' or 'seq' in e and e['kind'] != 'accept' for e in batch):
            pool = self.account.pool
            # Project a receipt page, not the journal or policy history.
            projected = copy(pool)
            for name in ('state', 'flows', 'marks', 'cost', 'unsettled', 'positions', 'pending', 'actions', 'legacy_dividends'):
                setattr(projected, name, getattr(pool, name).copy())
            for e in batch:
                oid = e.get('oid')
                if oid in pool.pending:
                    projected.pending[oid] = deepcopy(pool.pending[oid])
                if e['kind'] == 'fill':
                    symbol = e.get('symbol', pool.asset)
                    if symbol in pool.positions:
                        projected.positions[symbol] = pool.positions[symbol].copy()
            projection = projected
            if self.account is not pool:
                projection = copy(self.account)
                projection.pool = projected
            closed = {}
            for event in batch:
                oid = event.get('oid')
                order = projected.pending.get(oid)
                if event['kind'] == 'terminal' and order is None:
                    if oid not in closed:
                        closed[oid] = self._closed_quantity(oid)
                    if type(event['cumulative']) is not int or event['cumulative'] != closed[oid]:
                        raise ValueError('conflicting closed order cumulative quantity')
                projection.apply(event)
                if order is not None and oid not in projected.pending:
                    closed[oid] = order['filled']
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

    def _reports(self, venue):
        return venue.facts(self.account.remote_cursor)

    def facts(self, venue, now=None):
        cursor = self.account.remote_cursor
        fresh = {}
        for event in self._reports(venue):
            if now is not None and venue.records_receipt:
                event['received_at'] = now
            if event['kind'] == 'fill':
                # Once a page commits, the existing fills index covers it.
                if cursor != self.account.remote_cursor:
                    fresh.clear()
                    cursor = self.account.remote_cursor
                fid = event['fid']
                first = fresh.get(fid)
                if first is None:
                    saved = self.db.execute(
                        "SELECT body FROM events WHERE json_extract(body,'$.kind')='fill' "
                        "AND json_extract(body,'$.fid')=?", (fid,)
                    ).fetchone()
                    if saved is None:
                        fresh[fid] = event
                        yield event
                        continue
                    first = json.loads(saved[0])
                if not _same_fill(first, event):
                    raise FillConflict(f"conflicting fill {fid} at report {event['seq']}")
                event = dict(kind='duplicate', seq=event['seq'])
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

    def _sync(self, venue, now):
        self.receive(venue, now)
        return True

    def restart(self, venue, now, stop=None):
        if not self._sync(venue, now):
            return False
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
        return not sent or self._sync(venue, now)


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
        quote(tick)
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
        book.append_many(batch, preview=preview)
        if order:
            book.resume(venue, now)
        position, cash, basis = venue.db.execute('SELECT position,cash,basis FROM balance').fetchone()
        count = venue.db.execute('SELECT count(*) FROM orders').fetchone()[0]
        if (position, Decimal(cash), Decimal(basis), count) != (
            account.position, account.cash, account.basis, account.count
        ):
            raise ValueError(f'{account.asset} remote account diverged at {now}')
        yield dict(time=now, targets=targets, order=order, fills=fills, **account.snapshot())


class Replay(dict):
    def __init__(self, run):
        super().__init__()
        self.run = run


def _files(run):
    files = {}
    for path in run.iterdir():
        st = path.lstat()
        if (not path.is_file() or path.is_symlink() or st.st_nlink != 1 or
                getattr(st, 'st_file_attributes', 0) & 1024):
            raise ValueError(f'aliased simulation file: {path}')
        if path.name.endswith(('.sqlite', '.lock')):
            files[path.name] = [st.st_dev, st.st_ino]
    return files


def _implementation(function, resume):

    if hasattr(function, 'components'):
        return {owner: [version, _implementation(component, resume)]
                for owner, (version, component) in function.components.items()}
    release = getattr(function, 'release', None)
    if isinstance(release, str) and release.strip():
        return ['release', release]
    if resume:
        raise ValueError('ambiguous simulation identity: provide an immutable release')
    return None


def _workspace(source, frozen, resume, decide):
    assets = sorted(frozen['assets'])
    if not assets or set(assets) - {'stock', 'perp'}:
        raise ValueError('unsupported simulation market')
    binding = identity([_implementation(decide, resume), json.dumps(frozen, sort_keys=True),
                        json.loads((source / 'minutes.json').read_text(encoding='utf8'))])
    run = Path(resume) if resume else Path(mkdtemp(prefix='fl2-sim-'))
    marker = run / 'simulation.json'
    if resume:
        if (run.parent != Path(gettempdir()) or not run.name.startswith('fl2-sim-')
                or run.resolve() != run or not marker.is_file()
                or run.samefile(source)):
            raise ValueError('not an independent simulation')
    else:
        for asset in assets:
            with Book(run / f'{asset}.sqlite', asset):
                Venue(run / f'{asset}-venue.sqlite', asset).db.close()
    st = run.stat()
    manifest = dict(environment='simulation', venue='offline', run=str(run), directory=[st.st_dev, st.st_ino],
                    accounts=assets, inputs=binding, files=_files(run))
    if resume:
        if json.loads(marker.read_text(encoding='utf8')) != manifest:
            raise ValueError('incompatible simulation identity or inputs')
    else:
        marker.write_text(json.dumps(manifest), encoding='utf8')
    return run


def prepare(output, decide, *, resume=None, bind=None):
    """Open a validated simulation or allocate one before starting the replay clock."""
    directory = Path(output)
    frozen = json.loads((directory / 'rules.json').read_text(encoding='utf8'))
    if bind:
        bind(frozen)
    return _workspace(directory, frozen, resume, decide), frozen


def replay(output, decide, *, resume=None, bind=None):
    directory = Path(output)
    run, frozen = prepare(output, decide, resume=resume, bind=bind)
    results = Replay(run)
    for asset, package in frozen['assets'].items():
        events = list(stream(directory, asset, package.get('forecasts', ())))
        with Book(run / f'{asset}.sqlite', asset) as book:
            remote = Venue(run / f'{asset}-venue.sqlite', asset)
            book.callback(remote.db.close)
            path = run / f'{asset}-execution.json'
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
    assets = [a for a in ('stock', 'perp') if (directory / f'{a}.sqlite').is_file()]
    if not assets or (directory / 'simulation.json').exists() or any(
            not (directory / f'{a}-venue.sqlite').is_file() for a in assets):
        raise ValueError('expected existing execution account and venue')
    for asset in assets:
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
