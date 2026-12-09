"""Offline regressions for credential and SQLite boundary fixes."""
import json
import io
from email.message import Message
from urllib.request import BaseHandler, build_opener
from urllib.response import addinfourl
import os
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.experiments.research_catalog import Catalog
from factorlab.integrations.alpaca.cloud_runtime import RuntimeStore
from factorlab.integrations.alpaca.market_data.client import Credentials as AlpacaCredentials, MarketDataError
from factorlab.integrations.binance_futures_trading.demo_credentials import DemoCredentialStore, DemoCredentialStoreError
from factorlab.integrations.binance_futures_trading.protocol import Credentials, Environment


@pytest.mark.parametrize('value', ['a\0b', 'a\rb', 'a\nb', 'a\x7fb'])
def test_credential_controls(value):
    with pytest.raises(ValueError):
        Credentials(value, 'fake-secret', Environment.DEMO)


def test_windows_encoding_boundary():
    store = object.__new__(DemoCredentialStore)
    store.reference = 'fake'
    writes = []
    store._write = lambda *args: writes.append(args)
    with pytest.raises(DemoCredentialStoreError):
        store.write(SimpleNamespace(key='a\0b', secret='fake', environment=Environment.DEMO))
    assert writes == []
    store._read = lambda _: b'fake\0secret\0extra'
    with pytest.raises(DemoCredentialStoreError):
        store.read()
    store._read = lambda _: b'fake\0secret'
    assert store.read() == Credentials('fake', 'secret', Environment.DEMO)


@pytest.mark.parametrize('payload', ['fake-secret-invalid-json', '[]', '{"key": "fake"}'])
def test_dpapi_errors_have_no_plaintext_context(monkeypatch, payload):
    monkeypatch.setattr('subprocess.run', lambda *a, **k: SimpleNamespace(returncode=0, stdout=payload))
    with pytest.raises(MarketDataError) as caught:
        AlpacaCredentials.from_dpapi('fake.xml')
    assert caught.value.__context__ is None
    assert payload not in str(caught.value)


def test_special_catalog_path_and_connection_release(tmp_path):
    path = tmp_path / ('catalog # %.sqlite' if os.name == 'nt' else 'catalog # % ?.sqlite')
    Catalog(path, create=True).status()
    path.unlink()


def test_ledger_uri_special_path_and_query_error_release(tmp_path):
    from factorlab.research.binance_model_study import ledger_summary
    path = tmp_path / ('ledger # % 数据.sqlite' if os.name == 'nt' else 'ledger # % ? 数据.sqlite')
    replay = {'fill_confirmations': [], 'order_records': [],
              'equity_curve': [{'time': '2026-01-01T00:00:00Z'}],
              'account': {'positions': []}}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE events(payload TEXT)')
        db.execute('INSERT INTO events VALUES(?)', (json.dumps({'kind': 'TARGET_REJECTED', 'reason': 'synthetic'}),))
    assert ledger_summary(path, replay)['rejection_reasons'] == {'synthetic': 1}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('DROP TABLE events')
    with pytest.raises(sqlite3.OperationalError, match='no such table'):
        ledger_summary(path, replay)
    path.unlink()


def test_catalog_schema_failure_rolls_back_all_new_tables(tmp_path):
    path = tmp_path / 'catalog.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE VIEW entries AS SELECT 1')
    with pytest.raises(sqlite3.OperationalError):
        Catalog(path, create=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    path.unlink()


@pytest.mark.parametrize('location', ['https://destination.invalid/stolen', 'http://destination.invalid/stolen'])
@pytest.mark.parametrize('method', ['GET', 'POST'])
def test_real_urllib_redirect_destination_never_called(monkeypatch, location, method):
    from factorlab.integrations.alpaca.market_data import client as market
    from factorlab.integrations.binance_futures_trading import demo_cloud_monitor as monitor
    from factorlab.integrations.binance.client import _NoRedirect as BinanceNoRedirect
    from factorlab.integrations.alpaca.http import _NoRedirect as AlpacaNoRedirect
    from urllib.request import Request
    from urllib.error import HTTPError

    calls = []

    class SyntheticTransport(BaseHandler):
        handler_order = 100

        def https_open(self, request):
            calls.append(request.full_url)
            headers = Message()
            headers['Location'] = location
            response = addinfourl(io.BytesIO(b'{}'), headers, request.full_url, 302)
            response.msg = 'Found'
            return response

        http_open = https_open

    no_redirect = AlpacaNoRedirect if method == 'GET' else BinanceNoRedirect
    opener = build_opener(SyntheticTransport(), no_redirect())
    request = Request('https://origin.invalid/start', data=b'{}' if method == 'POST' else None,
                      headers={'Authorization': 'Bearer fake-secret'}, method=method)
    with pytest.raises(HTTPError):
        opener.open(request)
    assert calls == ['https://origin.invalid/start']
    if method == 'GET':
        monkeypatch.setattr(market, 'build_opener', lambda handler: build_opener(SyntheticTransport(), handler))
        assert market.transport(request.full_url, {'APCA-API-SECRET-KEY': 'fake'}, 1).status == 302
        assert calls == [request.full_url, request.full_url]
    else:
        monkeypatch.setattr(monitor, 'build_opener', lambda handler: build_opener(SyntheticTransport(), handler))
        config = monitor.AlertDeliveryConfig(webhook_url=request.full_url, bearer_token='fake')
        assert monitor.post_webhook({'status': 'fake'}, config)['http_status'] == 302
        assert calls == [request.full_url, request.full_url]


@pytest.mark.parametrize('member_kind', ['regular', 'traversal', 'symlink', 'hardlink', 'fifo'])
def test_snapshot_quotes_shell_values_and_rejects_tar_escape(tmp_path, monkeypatch, member_kind):
    import importlib.util
    import shlex
    import tarfile
    from pathlib import Path

    source = Path(__file__).parents[1] / 'tools/research/capture_demo_ro_snapshot.py'
    spec = importlib.util.spec_from_file_location('snapshot_capture_test', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    commands = []
    output = tmp_path / 'fresh'
    root = "/var/tmp/exclusive' root"

    def run(command, **kwargs):
        commands.append(command)
        if command[0] == 'scp':
            assert '-O' in command
            assert shlex.split(command[-2].split(':', 1)[1]) == [root + '/snapshot.tar.gz']
            with tarfile.open(command[-1], 'w:gz') as archive:
                member = tarfile.TarInfo('../escaped' if member_kind == 'traversal' else 'snapshot.txt')
                if member_kind in ('regular', 'traversal'):
                    member.size = 1
                    archive.addfile(member, io.BytesIO(b'x'))
                else:
                    member.type = {'symlink': tarfile.SYMTYPE, 'hardlink': tarfile.LNKTYPE,
                                   'fifo': tarfile.FIFOTYPE}[member_kind]
                    member.linkname = '../escaped'
                    archive.addfile(member)
        return SimpleNamespace(stdout=root if command[-1] == 'mktemp -d' else '')

    monkeypatch.setattr(module, '_run', run)
    monkeypatch.setattr(module.subprocess, 'run', lambda command, **kwargs: commands.append(command))
    state = "/state/with ' quote"
    arguments = dict(ssh_host='fake.invalid', ssh_user='fake', ssh_key=tmp_path/'key',
                     output_dir=output, remote_state_root=state)
    if member_kind == 'regular':
        assert module.capture_ssh_snapshot(**arguments) == output
        assert (output / 'snapshot.txt').read_bytes() == b'x'
    else:
        with pytest.raises(tarfile.FilterError):
            module.capture_ssh_snapshot(**arguments)
    assert not (tmp_path / 'escaped').exists()
    assert any(shlex.quote(state) in command[-1] for command in commands)
    assert not any('/tmp/r08-' in command[-1] for command in commands)
    assert shlex.quote(root) in commands[-1][-1]


def test_runtime_failed_initialization_is_atomic(tmp_path):
    path = tmp_path / 'runtime.sqlite3'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE VIEW metadata AS SELECT 1')
    with pytest.raises(sqlite3.OperationalError):
        RuntimeStore(tmp_path)
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 0
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    path.unlink()
