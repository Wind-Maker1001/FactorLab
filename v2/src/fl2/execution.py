"""Single writer per SQLite account. Only READY proves no send was attempted."""
import json
from copy import copy, deepcopy
import os
import time
from tempfile import gettempdir, mkdtemp
from .publication import identity
from itertools import islice
import sqlite3
from contextlib import ExitStack, closing
from decimal import Decimal
from pathlib import Path

from .amounts import ledger_context
from .ledger import Account, terminal_evidence
from .simulation import decision, report, simulate, stream
from .quotes import quote
from .venues import Venue


class SendTimeout(TimeoutError):
    pass


class SendDisconnected(ConnectionError):
    pass


def send_order(oid, submission, send, *args):
    try:
        return send(*args)
    except (ConnectionError, TimeoutError) as cause:
        error = SendTimeout if isinstance(cause, TimeoutError) else SendDisconnected
        failure = error(*cause.args)
        failure.oid = oid
        failure.submission = submission
        raise failure from cause


class FillConflict(ValueError):
    """A previously observed execution identity has contradictory economics."""


def _same_fill(first, event):
    # Receipt timestamps and report sequences belong to deliveries, not trades.
    for key in ('oid', 'symbol', 'qty', 'executed_at', 'settle_at', 'allocation_seq'):
        if type(first.get(key)) is not type(event.get(key)) or first.get(key) != event.get(key):
            return False
    return all(Decimal(str(first[key])) == Decimal(str(event[key])) for key in ('price', 'fee'))


class ReportConflict(ValueError):
    """A delivered local Exchange report differs from its durable source."""


def _compatible_close(account, data, seq):
    # Old writers preserve unknown snapshot fields even after posting new fills.
    return (account.asset != 'perp' or account.market.unit == 1
            or data.get('exact_close_seq') == seq)


def _load_journal(db, account, apply):
    offset = 0
    saved = db.execute('SELECT seq, body FROM checkpoint').fetchone()
    if saved:
        seq, raw = saved
        data = json.loads(raw)
        if data['asset'] != account.asset:
            raise ValueError('wrong account')
        # Pre-attribution pool snapshots omit all owner flows before seq.
        # A prior flat residual can already be embedded in a reopened position.
        if 'flows' in data and (data['asset'] != 'stock' or 'actions' in data):
            if data.get('exact_flow_seq') == seq and _compatible_close(account, data, seq):
                _restore_pool(account.pool, data, db, seq)
            else:
                # Rebuild basis and owner flows, not the checkpoint's claim about delivered reports.
                _replay_events(db.execute('SELECT body FROM events WHERE seq<=? ORDER BY seq', (seq,)), apply)
                if account.remote_cursor > data['remote_cursor']:
                    raise ReportConflict('Pool receipts exceed restored cursor')
                if account.remote_cursor < data['remote_cursor']:
                    raise ReportConflict(f'missing Pool receipt {account.remote_cursor + 1}')
            offset = seq
    _replay_events(db.execute('SELECT body FROM events WHERE seq>? ORDER BY seq', (offset,)), apply)


def _replay_events(cursor, apply):
    while page := cursor.fetchmany(512):
        for raw, in page:
            apply(json.loads(raw))


def _restore_pool(a, data, db, seq):
    # Older writers can carry unknown fields through a later terminal update.
    if data.pop('terminal_evidence_seq', None) != seq:
        waiting = {oid: order for oid, order in data['pending'].items() if order['status'] == 'AWAITING_FILLS'}
        for order in waiting.values():
            order['terminal_evidence'] = {}
        if waiting:
            for body, in db.execute("SELECT body FROM events WHERE seq<=? AND json_extract(body,'$.kind')='terminal' "
                                    "ORDER BY seq DESC", (seq,)):
                event = json.loads(body)
                order = waiting.pop(event['oid'], None)
                if order is not None and event['cumulative'] == order.get('terminal'):
                    order['terminal_evidence'] = terminal_evidence(event)
                if not waiting:
                    break
    data.pop('exact_close_seq', None)
    data.pop('exact_flow_seq', None)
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
    # Older checkpoints retained late sale receipts until the next mark.
    a.unsettled = [v for v in a.unsettled if v[0] > a.time]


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
            _load_journal(self.db, account, self.apply)
        except BaseException:
            self.close()
            raise

    def append(self, event):
        self.append_many([event])

    def _closed_quantities(self, oids):
        return dict(self.db.execute("""
            SELECT json_extract(body,'$.oid'), sum(CASE json_extract(body,'$.kind')
                       WHEN 'fill' THEN abs(json_extract(body,'$.qty'))
                       WHEN 'terminal' THEN 0 END)
            FROM events WHERE json_extract(body,'$.oid') IN (SELECT value FROM json_each(?))
              AND json_extract(body,'$.kind') IN ('fill','terminal')
            GROUP BY 1
        """, (json.dumps(list(oids)),)))

    def _project_reports(self, batch, *, final=False):
        pool = self.account.pool
        # Project a receipt page, not the journal or policy history.
        projected = copy(pool)
        for name in ('state', 'flows', 'marks', 'cost', 'unsettled', 'positions', 'pending', 'actions', 'legacy_dividends'):
            setattr(projected, name, getattr(pool, name).copy())
        projection = projected
        if self.account is not pool:
            projection = copy(self.account)
            projection.pool = projected

        def reports():
            events = iter(batch)
            while page := list(islice(events, 256)):
                retired = {e['oid'] for e in page if e['kind'] == 'terminal' and e['oid'] not in pool.pending}
                history = self._closed_quantities(retired) if retired else {}
                for event in page:
                    yield event, history

        closed = {}
        for event, history in reports():
            oid = event.get('oid')
            order = projected.pending.get(oid)
            if order is not None and order is pool.pending.get(oid):
                order = projected.pending[oid] = deepcopy(order)
            if event['kind'] == 'fill':
                if order and getattr(self, '_adapter', None) is not None:
                    rank = event.get('allocation_seq')
                    previous = order.get('allocation_seq', 0 if not order['filled'] else None)
                    if previous is None or type(rank) is not int or rank != previous + 1:
                        raise FillConflict('unverified execution allocation order')
                symbol = event.get('symbol', pool.asset)
                if symbol in pool.positions and projected.positions.get(symbol) is pool.positions[symbol]:
                    projected.positions[symbol] = pool.positions[symbol].copy()
            if (final and event['kind'] == 'terminal' and order is not None
                    and 'terminal' in order and event['cumulative'] != order['terminal']):
                raise ValueError('conflicting final cumulative quantity')
            if event['kind'] == 'terminal' and order is None:
                if type(event['cumulative']) is not int or event['cumulative'] != closed.get(oid, history.get(oid)):
                    raise ValueError('conflicting closed order cumulative quantity')
            projection.apply(event)
            if order is not None and oid not in projected.pending:
                closed[oid] = order['filled']
        return projected.remote_cursor

    def append_many(self, events, *, preview=None):
        batch = list(events)
        if preview is not None:
            preview.apply(batch[-1])
        elif any(e['kind'] == 'fill' or 'seq' in e and e['kind'] != 'accept' for e in batch):
            self._project_reports(batch)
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
        pool = self.account.pool
        seq = self._event_seq()
        data = dict(vars(pool), exact_flow_seq=seq)
        if any('terminal_evidence' in order for order in pool.pending.values()):
            data['terminal_evidence_seq'] = seq
        if pool.asset == 'perp' and pool.market.unit != 1:
            data['exact_close_seq'] = seq
        return json.dumps(data, default=str)

    def _event_seq(self):
        return self.db.execute('SELECT coalesce(max(seq),0) FROM events').fetchone()[0]

    def restore(self, data):
        seq = self._event_seq()
        if not _compatible_close(self.account, data, seq):
            raise ValueError('incompatible close basis; reopen from journal')
        if data.get('exact_flow_seq') != seq:
            raise ValueError('incompatible owner flows; reopen from journal')
        _restore_pool(self.account.pool, data, self.db, seq)

    def _reports(self, venue):
        return venue.facts(self.account.remote_cursor)

    def facts(self, venue, now=None, *, on_duplicate=None):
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
                if on_duplicate is not None:
                    on_duplicate(event, first)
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

    def _expire_unsent(self, oid, order, now):
        if now < order['send_before'] and (order.get('end') is None or now < order['end']):
            return False
        self.append(dict(kind='terminal', oid=oid, cumulative=0, reason='unsent', ended_at=now))
        return True

    def restart(self, venue, now, stop=None):
        if not self._sync(venue, now):
            return False
        sent = False
        adapter = getattr(self, '_adapter', None)
        if adapter is not None:
            cut = adapter.cut(venue)
            if not self._admit_external(venue, now, cut):
                return False
        for oid, order in list(self.account.pending.items()):
            if adapter is None and order['status'] == 'UNKNOWN' and venue.absent(oid, order):
                self.append(dict(kind='terminal', oid=oid, cumulative=0,
                                 reason='confirmed_absent', ended_at=now))
            if order['status'] != 'READY':
                continue
            current = now if adapter is None else adapter.deadline_time(self._clock(now))
            if self._expire_unsent(oid, order, current):
                continue
            sending = dict(kind='sending', oid=oid)
            if adapter is not None:
                if not self._sync(venue, now) or not self._admit_external(venue, now, cut, oid):
                    return False
            # A held opening is still READY. Keep recovery and later reductions runnable.
            if not self.account.pool.dispatchable(order):
                continue
            if adapter is not None:
                attempt = adapter.attempt(oid, order)
                current = adapter.deadline_time(self._clock(now), attempt)
                if self._expire_unsent(oid, order, current):
                    continue
                sending['attempt'] = attempt
            self.append(sending)
            if stop == 'unknown':
                raise InterruptedError(stop)
            if adapter is None:
                send_order(oid, order, venue.send, oid, order, now)
            else:
                # Only this stack knows the committed attempt has not entered transport.
                # The local deadline cannot constrain venue acceptance.
                if self._expire_unsent(oid, order, adapter.deadline_time(self._clock(now))):
                    continue
                adapter.send(venue, order['attempt'])
            sent = True
            if stop == 'accepted':
                raise InterruptedError(stop)
        if sent and not self._sync(venue, now):
            return False
        return adapter is None or not self._unresolved()


def _fill_time(event):
    # Legacy offline Venue identifies each fill by <order id>:<market timestamp>.
    if 'executed_at' in event:
        return event['executed_at']
    prefix, _, stamp = event['fid'].rpartition(':')
    if prefix == event['oid'] and stamp.isdecimal():
        return int(stamp)
    return -1


class Book(Journal):
    def __init__(self, path, asset):
        def check_type():
            journal = Path(path).absolute()
            if not journal.is_file():
                return
            # Under the journal writer lock, a clean main file needs no WAL side files.
            uri = journal.as_uri() + '?mode=ro'
            if not any(Path(str(journal) + suffix).exists() for suffix in ('-wal', '-journal')):
                uri += '&immutable=1'
            with closing(sqlite3.connect(uri, uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='events'").fetchone():
                    first = db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()
                    if first and json.loads(first[0])['kind'] == 'opening':
                        raise ValueError('expected Book journal, got Portfolio')

        super().__init__(path, Account(asset), before_open=check_type)

    def _preposted(self):
        # Explicit recovery can post fills before the corresponding marks arrive.
        for raw, in self.db.execute('SELECT body FROM events ORDER BY seq DESC'):
            event = json.loads(raw)
            if event['kind'] == 'mark':
                yield from event.get('ahead', ())
                break
            if event['kind'] == 'fill':
                yield _fill_time(event), event['qty']

    def _market_batch(self, venue, tick, remote_time):
        now = tick['time']
        mark = dict(kind='mark', price=tick['price'], time=now, funding=tick.get('funding', 0))
        if remote_time <= self.account.time:
            return [mark, *self.facts(venue)]
        ahead = [(t, q) for t, q in self._preposted() if t >= now]
        if ahead:
            mark['preposted'] = sum(q for _, q in ahead)
            mark['ahead'] = [(t, q) for t, q in ahead if t > now]
        batch = []
        split = None
        for event in self.facts(venue):
            if event['kind'] == 'fill':
                stamp = _fill_time(event)
                if stamp > now:
                    break
                if stamp == now and split is None:
                    split = len(batch)
            batch.append(event)
        batch.insert(len(batch) if split is None else split, mark)
        return batch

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
        if now < self.account.time or now < venue.db.execute('SELECT time FROM clock').fetchone()[0]:
            return False
        return self.restart(venue, now, stop)


def execute(book, venue, events, package, decide):
    account = book.account
    for tick, forecast in events:
        now = tick['time']
        if now <= account.time:
            # A committed decision may still await its first dispatch or acknowledgement.
            if now == account.time and any(o['status'] in ('READY', 'UNKNOWN') for o in account.pending.values()):
                book.resume(venue, now)
            continue
        with ledger_context():
            quote(tick)
        remote_time = venue.db.execute('SELECT time FROM clock').fetchone()[0]
        if remote_time < now and any(o['status'] != 'LIVE' for o in account.pending.values()):
            book.resume(venue, now)
        if remote_time == now:
            # Expire before planning, but dispatch only after the mark and its fills commit.
            for oid, pending in list(account.pending.items()):
                if pending['status'] == 'READY':
                    book._expire_unsent(oid, pending, now)
        venue.trade(tick)
        batch = book._market_batch(venue, tick, remote_time)
        if remote_time > now:
            # Replay accounting only; no order can be sent into a past market cut.
            book.append_many(batch)
            continue
        preview = deepcopy(account)
        for event in batch:
            preview.apply(event)
        fills = [{k: v for k, v in event.items() if k != 'seq'} for event in batch if event['kind'] == 'fill']
        targets, state, order = decision(preview, tick, forecast, package, decide)
        batch.append(dict(kind='decision', state=state, order=order, targets=targets))
        book.append_many(batch, preview=preview)
        if order or (remote_time == now and any(o['status'] == 'READY' for o in account.pending.values())):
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
