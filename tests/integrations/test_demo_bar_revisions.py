from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
import json
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime
from factorlab.integrations.binance_futures_trading.demo_strategy_release import ReleaseConsumer, LEGACY
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import decode
from factorlab.trading.strategy import ClosedBar
from test_binance_demo_execution import setup, NOW
from test_demo_market_feed import make, Transport, bar as raw_bar, SOURCE


@contextmanager
def host_at(path):
    adapter, gateway, controller, _ = setup(paper=path / 'controller.sqlite3')
    try:
        with ExitStack() as stack:
            stack.enter_context(closing(PortfolioStore(path / 'portfolio.sqlite3')))
            runtime = stack.enter_context(closing(DemoRuntime(path)))
            yield DemoInstanceHost(SimpleNamespace(adapter=adapter, gateway=gateway,
                controller=controller, _now=lambda: NOW, instance_owner=None, status=lambda: {}),
                runtime, SimpleNamespace(instances=lambda: []), path / 'releases', path,
                stack, SimpleNamespace(desired=lambda: 'RUNNING'))
    finally:
        controller.store.close()
        adapter.store.close()


def release(host, callback, monkeypatch):
    monkeypatch.setattr('factorlab.integrations.binance_futures_trading.demo_fresh_capital.legacy_disabled', lambda _: False)
    consumer = ReleaseConsumer.__new__(ReleaseConsumer)
    consumer.instance_host = host
    consumer.store = SimpleNamespace(snapshot=lambda: dict(active=LEGACY), pending=lambda: None,
                                     activation_callback=lambda: None)
    consumer.base = SimpleNamespace(bridge=SimpleNamespace(session=host.session), running=True,
        closed_bar=callback, historical_bar=callback, quote=lambda _: None)
    consumer.history_watermark = lambda: None
    return consumer


def test_bar_revision_evidence_survives_reopen_and_preserves_original(tmp_path):
    original = ClosedBar('NVDAUSDT', NOW-timedelta(minutes=1), NOW,
        D('157.03'), D('157.06'), D('156.75'), D('157.03'), D('35.36'), 60, SOURCE)
    revised = replace(original, high=D('157.10'), close=D('157.10'), volume=D('35.58'), received_at=NOW)
    with host_at(tmp_path) as host:
        host.closed_bar(original, historical=True)
        saved = host.owner.execution.store.db.execute('SELECT payload FROM demo_instance_bars').fetchone()[0]
    with host_at(tmp_path) as host:
        assert host.freeze_bar(revised) == original
        assert host.freeze_bar(replace(revised, received_at=NOW+timedelta(seconds=1))) == original
        assert host.freeze_bar(replace(revised, high=D('157.11'))) == original
        db = host.owner.execution.store.db
        assert db.execute('SELECT payload FROM demo_instance_bars').fetchone()[0] == saved
        evidence = [decode(json.loads(row[0])) for row in db.execute('SELECT payload FROM demo_instance_bar_revisions')]
        assert len(evidence) == 2
        assert all(value['original']['close'] == original.close for value in evidence)
        assert {value['revision']['high'] for value in evidence} == {D('157.10'), D('157.11')}
        assert all(value['observed_at'] == NOW for value in evidence)
        with pytest.raises(SafetyBlocked, match='confirmed causal'):
            host.freeze_bar(replace(revised, complete=False))
        with pytest.raises(SafetyBlocked, match='confirmed causal'):
            host.freeze_bar(replace(revised, source='OTHER'))
        with pytest.raises(SafetyBlocked, match='confirmed causal'):
            host.freeze_bar(replace(revised, opened_at=NOW, closed_at=NOW+timedelta(minutes=1),
                                    received_at=NOW+timedelta(minutes=1)))


def test_optional_bar_metadata_enriches_without_economic_revision(tmp_path):
    original = ClosedBar('NVDAUSDT', NOW-timedelta(minutes=1), NOW,
        D(100), D(102), D(99), D(101), D(4), 60, SOURCE)
    enriched = replace(original, quote_volume=D(403), available_at=NOW, received_at=NOW,
                       exchange_closed_at=NOW-timedelta(milliseconds=1))
    with host_at(tmp_path) as host:
        host.freeze_bar(original)
        assert host.freeze_bar(enriched) == enriched
        assert host.freeze_bar(original) == enriched
        assert host.owner.execution.store.db.execute('SELECT count(*) FROM demo_instance_bar_revisions').fetchone()[0] == 0


@pytest.mark.parametrize('historical', [False, True])
def test_release_downstream_replays_original_after_interrupted_delivery(tmp_path, monkeypatch, historical):
    original = ClosedBar('NVDAUSDT', NOW-timedelta(minutes=1), NOW,
        D(100), D(102), D(99), D(101), D(4), 60, SOURCE)
    seen = []
    def interrupted(bar):
        seen.append(bar)
        raise RuntimeError('downstream interrupted')
    with host_at(tmp_path) as host:
        consumer = release(host, interrupted, monkeypatch)
        callback = consumer.historical_bar if historical else consumer.closed_bar
        with pytest.raises(RuntimeError, match='downstream interrupted'):
            callback(original)
    with host_at(tmp_path) as host:
        consumer = release(host, seen.append, monkeypatch)
        callback = consumer.historical_bar if historical else consumer.closed_bar
        callback(replace(original, close=D(102), volume=D(5)))
        assert seen == [original, original]
        assert host.owner.execution.store.db.execute('SELECT count(*) FROM demo_instance_bar_revisions').fetchone()[0] == 1


def test_feed_ack_follows_original_bar_replay_after_restart(tmp_path, monkeypatch):
    seen = []
    def interrupted(bar):
        seen.append(bar)
        raise RuntimeError('downstream interrupted')
    transport = Transport()
    with host_at(tmp_path) as host:
        consumer = release(host, interrupted, monkeypatch)
        feed, _, _ = make(tmp_path, transport=transport, consumer=consumer)
        with closing(feed), pytest.raises(RuntimeError, match='downstream interrupted'):
            feed.poll()
        with closing(sqlite3.connect(tmp_path / 'cursor.sqlite')) as db:
            assert db.execute('SELECT bar FROM cursor').fetchone()[0] is None
    revised = raw_bar(120000)
    revised[4], revised[5] = '102', '5'
    transport.rows = [revised]
    with host_at(tmp_path) as host:
        consumer = release(host, seen.append, monkeypatch)
        feed, _, _ = make(tmp_path, transport=transport, consumer=consumer)
        with closing(feed):
            assert feed.poll() == dict(bars=1, quotes=1)
            assert feed.watermarks()[0] == 180000
        assert seen[0].same_market_data(seen[1])
        assert seen[1].close == D('101.00000001')
        assert host.owner.execution.store.db.execute('SELECT count(*) FROM demo_instance_bar_revisions').fetchone()[0] == 1
