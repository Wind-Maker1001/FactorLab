"""Credential-free TradFi observation and scheduling alongside the sole Execute owner."""
from __future__ import annotations

import argparse
import hashlib
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import signal
import sqlite3
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from .demo_cloud_storage import atomic_json
from .demo_market_feed import FeedPaused
from .tradfi_tasks import TaskMailbox

DEMO_PUBLIC = 'https://demo-fapi.binance.com'


class ObservationLedger:
    def __init__(self, root):
        self.root = Path(root)
        self.db = sqlite3.connect(self.root / 'observations.sqlite3')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS samples (
            observed_at TEXT PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL)''')
        self.db.execute('CREATE INDEX IF NOT EXISTS samples_day ON samples(day)')
        self.db.execute('''CREATE TABLE IF NOT EXISTS lifecycle (
            id INTEGER PRIMARY KEY CHECK(id=1), starts INTEGER NOT NULL,
            disconnects INTEGER NOT NULL, recoveries INTEGER NOT NULL,
            disconnected INTEGER NOT NULL)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS daily_summary (
            day TEXT PRIMARY KEY, samples INTEGER NOT NULL,
            first_observed_at TEXT NOT NULL, market_failure_samples INTEGER NOT NULL)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS summary_watermark (
            id INTEGER PRIMARY KEY CHECK(id=1), sample_rowid INTEGER NOT NULL)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS receipt_sets (
            digest TEXT PRIMARY KEY, payload TEXT NOT NULL)''')
        with self.db:
            self._update_summary()
            self.db.execute('INSERT OR IGNORE INTO lifecycle VALUES (1,0,0,0,0)')
            self.db.execute('UPDATE lifecycle SET starts=starts+1 WHERE id=1')

    def _update_summary(self):
        watermark = self.db.execute(
            'SELECT sample_rowid FROM summary_watermark WHERE id=1').fetchone()
        after = 0 if watermark is None else watermark[0]
        self.db.execute('''INSERT INTO daily_summary
            SELECT day, count(*), min(observed_at),
                   sum(json_extract(payload, '$.market_error') IS NOT NULL)
            FROM samples WHERE rowid>? GROUP BY day
            ON CONFLICT(day) DO UPDATE SET
                samples=daily_summary.samples+excluded.samples,
                first_observed_at=min(daily_summary.first_observed_at,excluded.first_observed_at),
                market_failure_samples=daily_summary.market_failure_samples+excluded.market_failure_samples''',
            (after,))
        self.db.execute('''INSERT INTO summary_watermark VALUES
            (1, (SELECT coalesce(max(rowid),0) FROM samples))
            ON CONFLICT(id) DO UPDATE SET sample_rowid=excluded.sample_rowid''')

    def rebuild_summary(self):
        """Atomically rebuild derived daily statistics from retained source samples."""
        with self.db:
            self.db.execute('DELETE FROM daily_summary')
            self.db.execute('DELETE FROM summary_watermark')
            self._update_summary()

    def observation(self, observed_at):
        """Read a historical sample, resolving immutable or legacy inline receipts."""
        payload = json.loads(self.db.execute(
            'SELECT payload FROM samples WHERE observed_at=?', (observed_at,)).fetchone()[0])
        if 'receipt_set_sha256' in payload:
            digest = payload.pop('receipt_set_sha256')
            receipts = self.db.execute(
                'SELECT payload FROM receipt_sets WHERE digest=?', (digest,)).fetchone()[0]
            if hashlib.sha256(receipts.encode('utf-8')).hexdigest() != digest:
                raise ValueError('Receipt-set SHA-256 mismatch')
            payload['receipts'] = json.loads(receipts)
        return payload

    def record(self, snapshot):
        connected = snapshot['market_error'] is None
        with self.db:
            previous = self.db.execute('SELECT disconnected FROM lifecycle WHERE id=1').fetchone()[0]
            if connected and previous:
                self.db.execute('UPDATE lifecycle SET recoveries=recoveries+1, disconnected=0 WHERE id=1')
            elif not connected and not previous:
                self.db.execute('UPDATE lifecycle SET disconnects=disconnects+1, disconnected=1 WHERE id=1')
            starts, disconnects, recoveries = self.db.execute(
                'SELECT starts,disconnects,recoveries FROM lifecycle WHERE id=1').fetchone()
            snapshot.update(starts=starts, disconnects=disconnects, recoveries=recoveries)
            day = datetime.fromisoformat(snapshot['observed_at']).astimezone(
                ZoneInfo('America/New_York')).date().isoformat()
            history = dict(snapshot)
            history['quotes'] = {symbol: {key: quote[key] for key in ('time', 'fresh') if key in quote}
                                 for symbol, quote in snapshot['quotes'].items()}
            if 'receipts' in history:
                receipts = json.dumps(history.pop('receipts'), ensure_ascii=True,
                                      sort_keys=True, separators=(',', ':'))
                digest = hashlib.sha256(receipts.encode('utf-8')).hexdigest()
                self.db.execute('INSERT OR IGNORE INTO receipt_sets VALUES (?,?)',
                                (digest, receipts))
                history['receipt_set_sha256'] = digest
            self.db.execute('INSERT INTO samples VALUES (?,?,?)',
                            (snapshot['observed_at'], day, json.dumps(history)))
            self._update_summary()
            count, first, failures = self.db.execute(
                '''SELECT samples, first_observed_at, market_failure_samples
                   FROM daily_summary WHERE day=?''', (day,)).fetchone()
        atomic_json(self.root / 'tradfi-health.json', snapshot)
        daily = {'day': day, 'samples': count, 'first_observed_at': first,
                 'last': snapshot, 'market_failure_samples': failures,
                 'execution_owner': 'factorlab-demo-execute.service',
                 'execution_status': snapshot['execution_status'],
                 'stock_reference_return': None, 'contract_strategy_return': None,
                 'execution_cost': None}
        atomic_json(self.root / ('daily-' + day + '.json'), daily)

    def close(self):
        self.db.close()


def public_get(path, params=None):
    query = '' if params is None else '?' + urlencode(params)
    with urlopen(DEMO_PUBLIC + path + query, timeout=15) as response:
        return json.load(response)


def collect_market(symbols):
    quotes = {}
    for symbol in symbols:
        raw = public_get('/fapi/v1/ticker/bookTicker', {'symbol': symbol})
        quotes[symbol] = {k: raw[k] for k in ('symbol', 'bidPrice', 'bidQty', 'askPrice', 'askQty', 'time')}
    return quotes


def projected_market(health_path, symbols, now):
    """Consume the owner's public projection without account or network access."""
    from .demo_market_collection import METADATA_REFRESH_SECONDS
    from factorlab.integrations.binance.market import TRADFI_CONTRACT_TYPES
    payload = json.loads(Path(health_path).read_text(encoding='utf-8'))
    if not 0 <= now.timestamp() - payload['heartbeat_at'] <= 90:
        raise FeedPaused('STALE_MARKET_HEARTBEAT')
    market = payload.get('market_data')
    if (not isinstance(market, dict) or market.get('source') != 'BINANCE_USDM_DEMO_REST'
            or market.get('metadata_observed_at') is None
            or payload.get('status') in {'STOPPED', 'HALTED', 'EXITED'}):
        raise FeedPaused('MARKET_PROJECTION_UNAVAILABLE')
    metadata_at = datetime.fromisoformat(market['metadata_observed_at'])
    if not 0 <= (now - metadata_at).total_seconds() < METADATA_REFRESH_SECONDS:
        raise FeedPaused('STALE_METADATA')
    quotes = {}
    for symbol in set(symbols):
        if symbol in market['unavailable']:
            raise FeedPaused(market['unavailable'][symbol])
        row = market['instruments'].get(symbol)
        if row is None:
            raise FeedPaused('SYMBOL_UNAVAILABLE')
        if row['contractType'] not in TRADFI_CONTRACT_TYPES or row['status'] != 'TRADING':
            raise FeedPaused('TRADFI_NOT_TRADING')
        quote = market['quotes'].get(symbol)
        if quote is None or not 0 <= now.timestamp() - quote['time'] / 1000 <= 5:
            raise FeedPaused('STALE_OR_FUTURE_QUOTE')
        quotes[symbol] = dict(quote)
    return quotes


def account_projection(health_path, now):
    try:
        health = json.loads(Path(health_path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'fresh': False, 'reason': 'EXECUTE_HEALTH_MISSING'}
    heartbeat = health.get('heartbeat_at')
    # Existing Execute heartbeat timestamps are Unix seconds.
    age = None if heartbeat is None else now.timestamp() - heartbeat
    from .adapter import ACCOUNT_READ_SECONDS
    account_age = health.get('account_age_seconds')
    fresh = (age is not None and 0 <= age <= 90
             and health.get('account_recovered') is True
             and account_age is not None and 0 <= account_age + age <= ACCOUNT_READ_SECONDS
             and health['status'] not in {'EXITED', 'STOPPED', 'HALTED'})
    keys = ('status', 'reason', 'mode', 'desired', 'last_reconciled_at', 'last_valid_market_at',
            'campaign', 'global_budget', 'unknown_count', 'open_orders')
    result = {k: health.get(k) for k in keys}
    result.update(fresh=fresh, heartbeat_age_seconds=age)
    for key in ('equity', 'nav_usdt', 'positions'):
        result[key] = health.get(key) if fresh else None
    return result


def run(args):
    stopped = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    ledger = ObservationLedger(args.state_root)
    mailbox = None if args.task_db is None else TaskMailbox(args.task_db)
    config = None if args.task_config is None else json.loads(args.task_config.read_text(encoding='utf-8'))
    if config is not None:
        from factorlab.cross_market.calendar import us_calendar
        from .tradfi_schedule import WeeklySchedule
        from .tradfi_dispatch import dispatch
    started = datetime.now(timezone.utc)
    calendar_day = None
    schedule = None
    try:
        while not stopped.is_set():
            now = datetime.now(timezone.utc)
            if config is not None and calendar_day != now.date():
                schedule = WeeklySchedule(us_calendar(now.date() - timedelta(days=14), now.date() + timedelta(days=400)))
                calendar_day = now.date()
            receipts = [] if mailbox is None else mailbox.snapshot()
            completed_session = max((r['session'] for r in receipts
                                     if r['task_type'] == 'SCHEDULED' and r['status'] == 'COMPLETED'), default=None)
            window = (None if schedule is None else
                      schedule.next_window(now, completed_session=completed_session))
            error = None
            try:
                quotes = (projected_market(args.execute_health, args.symbols, now)
                          if getattr(args, 'market_source', 'public') == 'execute-health'
                          else collect_market(set(args.symbols)))
            except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError, FeedPaused) as exc:
                quotes = {}
                error = str(exc) if isinstance(exc, FeedPaused) else type(exc).__name__
            observed = datetime.now(timezone.utc)
            for quote in quotes.values():
                quote['age_seconds'] = observed.timestamp() - quote['time'] / 1000
                quote['fresh'] = 0 <= quote['age_seconds'] <= 90
            target = None if config is None else dispatch(
                mailbox, config, window, quotes, observed, acceptance_task_id=args.acceptance_task_id)
            receipts = [] if mailbox is None else mailbox.snapshot()
            snapshot = {'schema_version': 1, 'mode': 'READ_ONLY_SIGNAL_OBSERVER' if config is None else 'SIGNAL_PRODUCER',
                        'started_at': started.isoformat(), 'observed_at': observed.isoformat(),
                        'uptime_seconds': (observed - started).total_seconds(),
                        'quotes': quotes, 'market_error': error,
                        'account': account_projection(args.execute_health, observed),
                        'schedule': None if window is None else {'session': window.session, 'opens_at': window.opens_at.isoformat(),
                                     'closes_at': window.closes_at.isoformat(),
                                     'history_through': window.history_through,
                                     'calendar_version': window.calendar_version},
                        'last_successful_rebalance': max((r['recorded_at'] for r in receipts
                                                          if r['status'] == 'COMPLETED' and r['task_type'] == 'SCHEDULED'), default=None),
                        'last_successful_acceptance': max((r['recorded_at'] for r in receipts
                                                           if r['status'] == 'COMPLETED' and r['task_type'] == 'ACCEPTANCE'), default=None),
                        'target': target, 'receipts': receipts,
                        'target_status': 'NO_STRATEGY_CONFIGURED' if target is None else target['status'],
                        'execution_status': 'AWAITING_SHARED_ACCOUNT_EXECUTION_INTERFACE' if not receipts else receipts[-1]['status']}
            ledger.record(snapshot)
            print(json.dumps({'observed_at': snapshot['observed_at'], 'symbols': list(quotes),
                              'market_error': error, 'account_fresh': snapshot['account']['fresh'],
                              'next_session': None if window is None else window.session}), flush=True)
            stopped.wait(args.poll_seconds)
    finally:
        if mailbox is not None:
            mailbox.close()
        ledger.close()


def health(root, now):
    try:
        snapshot = json.loads((Path(root) / 'tradfi-health.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'healthy': False, 'reason': 'NO_HEARTBEAT'}
    age = (now - datetime.fromisoformat(snapshot['observed_at'])).total_seconds()
    market_fresh = bool(snapshot['quotes']) and all(
        0 <= now.timestamp() - q['time'] / 1000 <= 90 for q in snapshot['quotes'].values())
    return {'healthy': 0 <= age <= 90 and snapshot['market_error'] is None and market_fresh,
            'heartbeat_age_seconds': age, 'market_fresh': market_fresh,
            'mode': snapshot['mode'], 'execution_status': snapshot['execution_status'],
            'target_status': snapshot['target_status']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--execute-health', type=Path)
    parser.add_argument('--symbols', nargs='+')
    parser.add_argument('--market-source', choices=('public', 'execute-health'), default='public')
    parser.add_argument('--health', action='store_true')
    parser.add_argument('--poll-seconds', type=float, default=30)
    parser.add_argument('--task-db', type=Path)
    parser.add_argument('--task-config', type=Path)
    parser.add_argument('--acceptance-task-id')
    args = parser.parse_args(argv)
    if args.health:
        result = health(args.state_root, datetime.now(timezone.utc))
        print(json.dumps(result))
        raise SystemExit(0 if result['healthy'] else 1)
    if args.execute_health is None or not args.symbols:
        parser.error('execute-health and symbols are required for observation')
    if args.task_config is not None and args.task_db is None:
        parser.error('task-config requires task-db')
    if args.acceptance_task_id is not None and args.task_config is None:
        parser.error('acceptance-task-id requires explicit task-config')
    if args.poll_seconds <= 0:
        parser.error('poll-seconds must be positive')
    if not args.state_root.is_absolute() or not args.state_root.is_dir():
        parser.error('state-root must be an existing absolute directory')
    from factorlab.integrations.binance.market import symbol_name
    try:
        args.symbols = list(dict.fromkeys(symbol_name(symbol) for symbol in args.symbols))
    except ValueError as error:
        parser.error(str(error))
    run(args)


if __name__ == '__main__':
    main()
