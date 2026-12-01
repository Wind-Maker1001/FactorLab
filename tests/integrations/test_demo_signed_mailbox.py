from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace
import sqlite3
from factorlab.trading.storage import dumps
from factorlab.integrations.binance_futures_trading.demo_instance_owner import DemoInstanceOwner

import pytest

from factorlab.integrations.binance_futures_trading.demo_portfolio_consumer import DemoPortfolioConsumer
from factorlab.integrations.binance_futures_trading.tradfi_tasks import PortfolioTask, TaskMailbox
from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime


def task(allocation='signed-validation', weights=None):
    now = datetime.now(timezone.utc)
    return PortfolioTask('short', allocation, 'acceptance', now.isoformat(),
        (now + timedelta(minutes=2)).isoformat(), D(10),
        {'NVDAUSDT': D('-.6')} if weights is None else weights, 'ACCEPTANCE')


@pytest.mark.skipif(__import__('os').name == 'nt', reason='POSIX file permissions')
def test_mailbox_creates_private_database_with_public_umask(tmp_path):
    import os
    import stat

    path = tmp_path / 'mailbox.sqlite3'
    previous = os.umask(0o022)
    try:
        mailbox = TaskMailbox(path)
        try:
            mailbox.submit(task())
            for file in tmp_path.iterdir():
                assert stat.S_IMODE(file.stat().st_mode) == 0o600
        finally:
            mailbox.close()
    finally:
        os.umask(previous)


@pytest.mark.skipif(__import__('os').name == 'nt', reason='POSIX SQLite file locks')
def test_reopening_mailbox_preserves_existing_sqlite_locks(tmp_path):
    import subprocess
    import sys

    probe = '''import sqlite3, sys
connection = sqlite3.connect(sys.argv[1], timeout=0)
connection.execute('PRAGMA locking_mode=EXCLUSIVE')
try:
    connection.execute('SELECT * FROM portfolio_tasks').fetchall()
except sqlite3.OperationalError as error:
    if str(error) != 'database is locked':
        raise
    print('LOCKED')
else:
    print('EXCLUSIVE')
finally:
    connection.close()
'''
    path = tmp_path / 'mailbox.sqlite3'
    mailbox = TaskMailbox(path)
    try:
        for reopen in (False, True):
            if reopen:
                other = TaskMailbox(path)
                other.close()
            result = subprocess.run([sys.executable, '-c', probe, str(path)],
                                    check=True, capture_output=True, text=True)
            assert result.stdout.strip() == 'LOCKED'
    finally:
        mailbox.close()


def test_signed_mailbox_gross_budget_and_legacy_boundary():
    assert task().payload()['weights'] == {'NVDAUSDT': '-0.6'}
    with pytest.raises(ValueError, match='gross'):
        task(weights={'NVDAUSDT': D('-.6'), 'ADAUSDT': D('.6')}).payload()
    with pytest.raises(ValueError, match='legacy'):
        task('tradfi-qqq-spy-test', {'QQQUSDT': D('-.5'), 'SPYUSDT': D('.5')}).payload()


def test_reset_disables_legacy_not_qualified_dynamic_owner(tmp_path, monkeypatch):
    monkeypatch.setattr('factorlab.integrations.binance_futures_trading.demo_fresh_capital.legacy_disabled', lambda _: True)
    accepted = []
    session = SimpleNamespace(_now=lambda: datetime.now(timezone.utc),
        instance_owner=SimpleNamespace(accept_task=lambda payload:
        (accepted.append(payload) or 'ACCEPTED', {'journal': 'original-owner'})))
    runtime = DemoRuntime(tmp_path)
    consumer = DemoPortfolioConsumer(session, runtime, tmp_path)
    mailbox = TaskMailbox(consumer.mailbox_path)
    try:
        from dataclasses import replace
        legacy = replace(task('tradfi-qqq-spy-test',
                              {'QQQUSDT': D('.5'), 'SPYUSDT': D(0)}), task_id='legacy')
        mailbox.submit(legacy)
        mailbox.submit(task())
        consumer._poll()
        assert len(accepted) == 1
        assert accepted[0]['weights'] == {'NVDAUSDT': '-0.6'}
        statuses = {entry['task_id']: entry['status'] for entry in mailbox.snapshot()}
        assert statuses == {'legacy': 'QUEUED', 'short': 'ACCEPTED'}
    finally:
        mailbox.close()
        runtime.close()


def test_signed_owner_poll_collects_and_requires_frozen_delta_symbols(monkeypatch):
    monkeypatch.setattr('factorlab.trading.capital_cli.process_command', lambda *args: None)
    at = datetime.now(timezone.utc)
    accepted = dict(receipt=dict(binding=dict(account_id='account', instance_id='signed')),
                    intents=[], quantity_deltas={'NVDAUSDT': D('-.04')})
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE demo_instance_outbox(id TEXT,payload TEXT,completed INTEGER)')
    db.execute('INSERT INTO demo_instance_outbox VALUES(?,?,0)', ('decision', dumps(accepted)))
    capital = SimpleNamespace(capital_balance=lambda *args: (D(0), D(0), D(0), False))
    collected, advanced = [], []
    facts = SimpleNamespace(account_id='account', usdt=lambda: dict(walletBalance=D(100), unrealizedProfit=D(0)))
    session = SimpleNamespace(adapter=SimpleNamespace(account_id='account', read_facts=lambda: facts), _now=lambda: at,
        symbol_context=lambda symbol: SimpleNamespace(rules=SimpleNamespace(filters={
            'LOT_SIZE': {'stepSize': '.01'}, 'MIN_NOTIONAL': {'notional': '5'},
            'PRICE_FILTER': {'tickSize': '.01'}})),
        _fresh_book=lambda payload, symbol: dict(bidPrice=D(150), askPrice=D('150.01'), time_utc=at))
    executor = SimpleNamespace(store=capital, capital=None, enforce_portfolio_risk=lambda *args: None)
    execution = SimpleNamespace(session=session, store=SimpleNamespace(db=db), executor=executor,
        advance=lambda decision_id, **kwargs: advanced.append((decision_id, kwargs)) or 'advanced')
    owner = DemoInstanceOwner(session, execution)
    owner.market_sources = SimpleNamespace(require=lambda symbols: collected.append(symbols), book=lambda symbol: {})
    try:
        assert owner.advance(equity=D(100), quotes={}, rules={}, now=at) == {}
        assert not advanced
        assert owner.poll() == {'decision': 'advanced'}
        assert collected == [{'NVDAUSDT'}]
        assert set(advanced[0][1]['quotes']) == {'NVDAUSDT'}
        assert set(advanced[0][1]['rules']) == {'NVDAUSDT'}
    finally:
        db.close()
