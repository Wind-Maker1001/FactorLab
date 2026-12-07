"""Local wire protocols through the production stream, SQLite, cache and inputs."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
from websockets.asyncio.server import serve

from factorlab.integrations.alpaca import cloud_runtime
from factorlab.integrations.alpaca.market_data.cache import MarketCache, Series
from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
from factorlab.integrations.alpaca.market_data.inputs import Instrument
from factorlab.integrations.alpaca.market_data.service import MarketDataService
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
from factorlab.integrations.alpaca.market_data.stream import AlpacaStream, FEED_URLS
from factorlab.integrations.alpaca.strategy_data import StrategyData, _bar_window


_EXIT_BEFORE_POINTER = r'''
import os
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import pandas as pd
from factorlab.integrations.alpaca.market_data.cache import MarketCache
from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
from factorlab.integrations.alpaca.market_data.inputs import Instrument
from factorlab.integrations.alpaca.market_data.service import MarketDataService
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
root = Path(sys.argv[2])
client = MarketDataClient(Credentials('local-test', 'local-secret'), feed='iex',
                          now=lambda: pd.Timestamp(sys.argv[4]).to_pydatetime())
client.data_url = sys.argv[3]
calendar = AlpacaSessionCalendar([dict(date='2026-12-07', open='09:30', close='16:00')],
    coverage_start='2026-12-07', coverage_end='2026-12-07')
service = MarketDataService(client, MarketCache(root / 'cache'), calendar)
service.phase_history_clients = {'POST_MARKET': client}
service.stream_path = root / 'market-stream.sqlite3'
replace = os.replace

def interrupt_pointer(source, destination):
    if Path(destination).name == sys.argv[5] + '.json':
        # All generation writes and fsyncs have completed; SQLite is already
        # committed. Exit without finally blocks or explicit lock release.
        os._exit(73)
    return replace(source, destination)

os.replace = interrupt_pointer
instrument = Instrument('spy', 'SPY', pd.Timestamp('2026-12-07T21:30Z'))
service.history(instrument, '2026-12-07', '2026-12-07',
                timeframe='1Min', allowed_phases=['POST_MARKET'])
raise SystemExit('expected pointer publication was not reached')
'''


def test_real_wire_worker_sqlite_cache_provider_and_strategy_input(tmp_path, monkeypatch):
    start = pd.Timestamp('2026-12-07T21:00Z')  # 16:00 ET, POST_MARKET
    cutoff = start + pd.Timedelta(minutes=30)
    instant = [cutoff.to_pydatetime()]
    requests = []

    def clock():
        instant[0] += timedelta(microseconds=1)
        return instant[0]

    def bar(minute, close=100, *, channel='b'):
        return dict(T=channel, S='SPY', t=(start + pd.Timedelta(minutes=minute)).isoformat(),
                    o=100, h=max(101, close), l=99, c=close, v=10)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            assert parsed.path == '/v2/stocks/bars'
            query = parse_qs(parsed.query)
            a, b = pd.Timestamp(query['start'][0]), pd.Timestamp(query['end'][0])
            requests.append((a, b))
            rows = [bar(i) for i in range(30) if i != 1 and a <= start + pd.Timedelta(minutes=i) <= b]
            payload = json.dumps(dict(bars={'SPY': rows}, next_page_token=None)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    http_thread = threading.Thread(target=http.serve_forever, daemon=True)
    http_thread.start()
    monkeypatch.setattr(MarketDataClient, 'data_url', f'http://127.0.0.1:{http.server_port}')
    original_client = MarketDataClient
    monkeypatch.setattr(cloud_runtime, 'MarketDataClient', partial(original_client, now=clock))
    monkeypatch.setattr(cloud_runtime, 'now', clock)

    async def scenario():
        updates = asyncio.Queue()
        second_allowed = asyncio.Event()
        connections = []
        subscription_messages = []

        async def handler(socket):
            connections.append(socket)
            number = len(connections)
            await socket.send(json.dumps([dict(T='success', msg='connected')]))
            assert json.loads(await socket.recv())['action'] == 'auth'
            await socket.send(json.dumps([dict(T='success', msg='authenticated')]))
            subscription = json.loads(await socket.recv())
            subscription_messages.append(subscription)
            await socket.send(json.dumps([dict(T='subscription', **{
                key: value for key, value in subscription.items() if key != 'action'})]))
            if number == 1:
                await socket.send(json.dumps([bar(0), bar(0), bar(1), bar(0, 102, channel='u')]))
                await socket.close()
            else:
                await second_allowed.wait()
                # Earlier event time is still a new, later-received revision.
                await socket.send(json.dumps([bar(0, 103, channel='u')]))
                await socket.wait_closed()

        async with serve(handler, '127.0.0.1', 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setitem(FEED_URLS, 'iex', f'ws://127.0.0.1:{port}')

            async def reconnect_without_delay(_):
                return None

            monkeypatch.setattr(cloud_runtime, 'AlpacaStream', partial(AlpacaStream,
                clock=clock, sleep=reconnect_without_delay))

            class ObservedWorker(cloud_runtime.MarketWorker):
                def update(self, **values):
                    super().update(**values)
                    if values.get('last_event_at') is not None:
                        updates.put_nowait(values)

            worker = ObservedWorker(SimpleNamespace(key_id='local-test', secret_key='local-secret'),
                                    tmp_path, ['SPY'], threading.Event(), feed='iex')
            task = asyncio.create_task(worker.consume())
            try:
                for _ in range(3):  # Duplicate bar is suppressed by the real stream.
                    await asyncio.wait_for(updates.get(), 5)
                with sqlite3.connect(tmp_path / 'market-stream.sqlite3') as db:
                    assert db.execute("SELECT channel,COUNT(*) FROM events WHERE channel!='rest-bars' GROUP BY channel ORDER BY channel").fetchall() == [('bars', 2), ('updatedBars', 1)]
                    assert db.execute('SELECT COUNT(*) FROM demand_cursors').fetchone()[0] == 1

                calendar = AlpacaSessionCalendar([dict(date='2026-12-07', open='09:30', close='16:00')],
                    coverage_start='2026-12-07', coverage_end='2026-12-07')
                client = original_client(Credentials('local-test', 'local-secret'), feed='iex', now=clock)
                cache_root = tmp_path / 'cache'
                cache = MarketCache(cache_root)
                service = MarketDataService(client, cache, calendar)
                service.phase_history_clients = {'POST_MARKET': client}
                service.phase_history_feeds = {'POST_MARKET': 'iex'}
                service.stream_path = tmp_path / 'market-stream.sqlite3'
                instrument = Instrument('spy', 'SPY', cutoff)
                policy = dict(version='EXH_V1', decision_phases=['POST_MARKET'])

                def history():
                    return service.history(instrument, '2026-12-07', '2026-12-07',
                                           timeframe='1Min', allowed_phases=['POST_MARKET'])

                first = history()
                assert len(first) == 30  # HTTP deliberately never supplies minute 1.
                assert first.loc[first.opened_at.eq(start), 'close'].item() == 102
                scope = f'POST_MARKET:2026-12-07:{calendar.phase_at(start).start.isoformat()}'
                series = Series('spy', 'SPY', '1Min', 'iex', 'raw', '2026-12-07', scope)
                frozen_provider = cache.provider(series)
                _, before = cache.load(series)
                assert before['minute_state']['missing'] == []

                from examples.alpaca_balanced.strategy import BalancedPortfolio
                from factorlab.integrations.alpaca.strategy_runtime import AlpacaInstance
                from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
                from factorlab.trading.storage import dumps
                from test_alpaca_signed_execution import OfflineMarginBroker

                spec = BalancedPortfolio('paper', symbols=['SPY'], interval_seconds=60).describe()
                spec = replace(spec, schedule=dict(spec.schedule, phase_policy=policy),
                    data=dict(spec.data, phase_feeds={'POST_MARKET': 'iex'},
                              phase_history_feeds={'POST_MARKET': 'iex'}))
                binding = dict(market='ALPACA_US_EQUITY', account_id='paper',
                    strategy_id=spec.strategy_id, instance_id='stream-e2e', allocation_id='stream-e2e')
                store = PortfolioStore(tmp_path / 'portfolio.sqlite3')
                try:
                    executor = PortfolioExecutor(OfflineMarginBroker(), store, quote_currency='USD', clock=clock)
                    executor.allocate(account_id='paper', strategy_id='stream-e2e', allocation_id='stream-e2e',
                        capital=Decimal(100), initial_cash=Decimal(100), official_equity=Decimal(100))
                    assets = SimpleNamespace(instruments=lambda _: [instrument])
                    runtime = SimpleNamespace(strategy=SimpleNamespace(binding={}))
                    runner = SimpleNamespace(store=store)
                    window = SimpleNamespace(session='2026-12-07',
                        signal_cutoff=start + pd.Timedelta(minutes=1), interval_seconds=60, event_id='post-first')
                    account = SimpleNamespace(account_id='paper', observed_at=clock())
                    instance = AlpacaInstance(tmp_path / 'instance', binding, 'wire-test-package', spec,
                        runtime, runner, StrategyData(assets, clock=clock), clock=clock)
                    frozen_event = dumps(instance.event(service, window, account))
                finally:
                    store.close()
                event_file = next((tmp_path / 'instance' / 'events').glob('*.json'))
                frozen_bytes = event_file.read_bytes()

                second_allowed.set()
                await asyncio.wait_for(updates.get(), 5)
                assert len(connections) == 2
                assert subscription_messages[0] == subscription_messages[1]
                assert subscription_messages[0]['updatedBars'] == ['SPY']

                # The durable SQLite commit precedes cache publication. A failed
                # publication cannot advance the manifest's observation cursor.
                original_publish = cache.publish

                def interrupted_publish(*args, **kwargs):
                    raise OSError('injected publication failure after stream commit')

                monkeypatch.setattr(cache, 'publish', interrupted_publish)
                with pytest.raises(OSError, match='publication failure'):
                    history()
                _, after_failure = cache.load(series)
                assert after_failure['minute_state']['observation_cursor'] == before['minute_state']['observation_cursor']
                monkeypatch.setattr(cache, 'publish', original_publish)
                pointer = cache_root / (series.key + '.json')
                pointer_before_crash = pointer.read_bytes()
                child = subprocess.run([sys.executable, '-I', '-c', _EXIT_BEFORE_POINTER,
                    str(Path(inspect.getfile(MarketCache)).parents[4]), str(tmp_path),
                    f'http://127.0.0.1:{http.server_port}', instant[0].isoformat(), series.key],
                    capture_output=True, text=True, timeout=20)
                assert child.returncode == 73, child.stdout + child.stderr
                assert pointer.read_bytes() == pointer_before_crash
                assert len(list(cache_root.glob(series.key + '-*.pointer'))) == 1
                with sqlite3.connect(tmp_path / 'market-stream.sqlite3') as db:
                    newest = json.loads(db.execute("SELECT payload FROM events WHERE channel='updatedBars' ORDER BY id DESC LIMIT 1").fetchone()[0])
                    assert newest['c'] == 103

                service.cache = MarketCache(cache_root)
                publishing = threading.Event()
                release_publication = threading.Event()
                new_reader_started = threading.Event()
                resumed_publish = service.cache.publish

                def paused_publication(*args, **kwargs):
                    publishing.set()
                    assert release_publication.wait(5)
                    return resumed_publish(*args, **kwargs)

                def read_new_provider():
                    new_reader_started.set()
                    return service.cache.provider(series).read('2026-12-07', '2026-12-07')

                monkeypatch.setattr(service.cache, 'publish', paused_publication)
                with ThreadPoolExecutor(max_workers=3) as readers:
                    publication = readers.submit(history)
                    assert publishing.wait(5)
                    try:
                        old_read = readers.submit(frozen_provider.read, '2026-12-07', '2026-12-07')
                        new_read = readers.submit(read_new_provider)
                        assert new_reader_started.wait(5)
                        # The old Arrow snapshot remains readable while another
                        # thread holds the series publication transaction lock.
                        frozen = old_read.result(timeout=5)
                        assert frozen.loc[frozen.opened_at.eq(start), 'close'].item() == 102
                    finally:
                        release_publication.set()
                    revised = publication.result(timeout=10)
                    new_snapshot = new_read.result(timeout=10)
                monkeypatch.setattr(service.cache, 'publish', resumed_publish)
                assert revised.loc[revised.opened_at.eq(start), 'close'].item() == 103
                assert new_snapshot.loc[new_snapshot.opened_at.eq(start), 'close'].item() == 103
                assert list(cache_root.glob(series.key + '-*.pointer')) == []
                data = StrategyData(None, clock=clock)
                expected = _bar_window(calendar, start + pd.Timedelta(minutes=1), 60, 1,
                                       phase_policy=policy)
                inputs = data._bars(service, instrument, expected, 60, 1, phase_policy=policy)
                assert inputs[0]['close'] == 103
                restarted_instance = AlpacaInstance(tmp_path / 'instance', binding, 'wire-test-package', spec,
                    runtime, None, None, clock=clock)
                assert dumps(restarted_instance.event(service, window, account)) == frozen_event
                assert event_file.read_bytes() == frozen_bytes
                assert len(list(event_file.parent.glob('*.json'))) == 1
                with sqlite3.connect(tmp_path / 'market-stream.sqlite3') as db:
                    assert db.execute('SELECT COUNT(*) FROM gaps').fetchone()[0] >= 2
                assert requests
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            with sqlite3.connect(tmp_path / 'market-stream.sqlite3') as db:
                saved_through = pd.Timestamp(db.execute('SELECT through FROM demand_cursors').fetchone()[0])
            request_count = len(requests)
            restarted_worker = ObservedWorker(SimpleNamespace(key_id='local-test', secret_key='local-secret'),
                tmp_path, ['SPY'], threading.Event(), feed='iex')
            restarted_task = asyncio.create_task(restarted_worker.consume())
            try:
                await asyncio.wait_for(updates.get(), 5)
                assert len(connections) == 3
                assert requests[request_count][0] == saved_through
                assert subscription_messages[2] == subscription_messages[0]
            finally:
                restarted_task.cancel()
                await asyncio.gather(restarted_task, return_exceptions=True)
    try:
        asyncio.run(scenario())
    finally:
        http.shutdown()
        http.server_close()
        http_thread.join(timeout=5)
