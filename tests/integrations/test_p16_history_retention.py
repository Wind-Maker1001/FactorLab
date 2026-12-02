from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost


def test_retention_keeps_shared_window_and_unconsumed_historical_batches():
    start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    at = lambda hour: (start + timedelta(hours=hour)).isoformat()
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at)')
        db.execute('CREATE TABLE demo_history_warmup(instance_id,package_id,cursor_at,end_at)')
        db.executemany('INSERT INTO demo_instance_bars VALUES(?,?,?)',
            [('BTCUSDT', 3600, at(i)) for i in range(1, 2001)])
        db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?)', ('one', 'version', at(10), at(40)))
        runtime = SimpleNamespace(package_id='version', strategy=SimpleNamespace(spec=SimpleNamespace(
            symbols=['BTCUSDT'], data={'warmup_bars': 1440}, schedule={'interval_seconds': 3600})))
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.session = SimpleNamespace(_now=lambda: start + timedelta(hours=40))
        host.owner = SimpleNamespace(instances={'one': (runtime, None)},
            execution=SimpleNamespace(store=SimpleNamespace(db=db, transaction=lambda: db)))
        host._prune_bar_history({('BTCUSDT', 3600): 1440})
        retained = {row[0] for row in db.execute('SELECT closed_at FROM demo_instance_bars')}
        assert retained == {at(i) for i in range(11, 41)} | {at(i) for i in range(561, 2001)}
        db.execute('UPDATE demo_history_warmup SET cursor_at=end_at')
        host._prune_bar_history({('BTCUSDT', 3600): 1440})
        assert db.execute('SELECT count(*) FROM demo_instance_bars').fetchone()[0] == 1440
        assert db.execute('SELECT MIN(closed_at) FROM demo_instance_bars').fetchone()[0] == at(561)
