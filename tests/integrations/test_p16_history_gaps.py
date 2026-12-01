from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost


def test_shared_history_repairs_only_first_contiguous_gap():
    start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    width = timedelta(hours=1)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at)')
        missing = {3, 4, 800}
        db.executemany('INSERT INTO demo_instance_bars VALUES(?,?,?)',
            [('BTCUSDT', 3600, (start + i * width).isoformat())
             for i in range(1, 1441) if i not in missing])
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(execution=SimpleNamespace(store=SimpleNamespace(db=db)))
        latest = SimpleNamespace(closed_at=start + 1440 * width)
        request = lambda: host._bar_request('BTCUSDT', 3600, latest, 1440, require_full=True)
        assert request() == (round((start + 2 * width).timestamp() * 1000), 2)
        db.executemany('INSERT INTO demo_instance_bars VALUES(?,?,?)',
            [('BTCUSDT', 3600, (start + i * width).isoformat()) for i in (3, 4)])
        assert request() == (round((start + 799 * width).timestamp() * 1000), 1)
        db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?)',
            ('BTCUSDT', 3600, (start + 800 * width).isoformat()))
        assert request() == (round(latest.closed_at.timestamp() * 1000), 1440)
        assert host._bar_request('ETHUSDT', 3600, None, 1440, require_full=True) == (None, 1440)


def test_short_persisted_window_requests_only_missing_prefix():
    end = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at)')
        db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?)', ('BTCUSDT', 3600, end.isoformat()))
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(execution=SimpleNamespace(store=SimpleNamespace(db=db)))
        assert host._bar_request('BTCUSDT', 3600, SimpleNamespace(closed_at=end), 1440,
            require_full=True) == (round((end - timedelta(hours=1440)).timestamp() * 1000), 1439)
