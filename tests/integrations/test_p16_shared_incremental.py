from dataclasses import asdict
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_market_collection import DemoSymbolCollections
from factorlab.trading.storage import dumps
from test_p16_market_data import Reader


def test_two_instances_share_30_symbol_warmup_and_increment_only_one_hour():
    symbols = [f'ASSET{i}USDT' for i in range(30)]
    readers = {symbol: Reader(1440) for symbol in symbols}
    requirements = []
    def collect(symbol, interval, *, after, history_limit):
        requirements.append((symbol, after, history_limit))
        return DemoSymbolCollections._read_bars(readers[symbol], symbol, interval, after, history_limit)
    spec = SimpleNamespace(symbols=symbols,
        data={'data_types': ['closed_bar'], 'history_limit': 1, 'warmup_bars': 1440},
        schedule={'kind': 'interval', 'interval_seconds': 3600})
    runtime = lambda package: SimpleNamespace(package_id=package, strategy=SimpleNamespace(spec=spec))
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload,'
                   'PRIMARY KEY(symbol,interval_seconds,closed_at))')
        db.execute('CREATE TABLE demo_history_warmup(instance_id,package_id,cursor_at,end_at)')
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(instances={'one': (runtime('one'), None), 'two': (runtime('two'), None)},
            market_sources=SimpleNamespace(bars=collect),
            execution=SimpleNamespace(store=SimpleNamespace(db=db, transaction=lambda: db)))
        host.warmup = SimpleNamespace(step=Mock())
        host.session = SimpleNamespace(_now=lambda: datetime.fromtimestamp(
            readers[symbols[0]].server / 1000, timezone.utc))
        host.closed_bar = lambda bar, *, historical=False, replay_acknowledged=True: db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
            (bar.symbol, bar.interval_seconds, bar.closed_at.isoformat(), dumps(asdict(bar))))
        host.collect_bars()
        assert len(requirements) == 30
        assert all(after == 0 and limit == 1440 for _, after, limit in requirements)
        assert sum(len(reader.calls) for reader in readers.values()) == 90
        assert db.execute('SELECT count(*) FROM demo_instance_bars').fetchone()[0] == 43200
        for reader in readers.values():
            reader.server += 3600000
        host.collect_bars()
        assert len(requirements) == 60
        assert all(after == 1440 * 3600000 for _, after, _ in requirements[30:])
        assert sum(len(reader.calls) for reader in readers.values()) == 120
        assert all(reader.calls[-1]['limit'] == 1 for reader in readers.values())
        assert db.execute('SELECT count(*) FROM demo_instance_bars').fetchone()[0] == 43200
        assert db.execute('SELECT MIN(closed_at) FROM demo_instance_bars').fetchone()[0] == (
            datetime.fromtimestamp(2 * 3600, timezone.utc).isoformat())
