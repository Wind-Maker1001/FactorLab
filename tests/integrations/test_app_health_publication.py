from copy import deepcopy
from datetime import UTC, datetime, timedelta
from email.message import Message
from io import BytesIO
import json
from urllib.error import HTTPError, URLError

import pytest

from factorlab.integrations import app_health
from factorlab.integrations.app_health_watch import STATE_BLOB, observations, watch_once
from factorlab.integrations.binance_futures_trading import demo_cloud_runtime
from factorlab.integrations.binance_futures_trading.demo_cloud_monitor import (
    AlertDeliveryConfig, post_webhook,
)


NOW = datetime(2026, 12, 4, tzinfo=UTC)


def write_receipt(root, name, payload):
    (root / name).write_text(json.dumps(payload), encoding='utf-8')


def live_service(unit):
    return dict(available=True, active_state='active', sub_state='running', main_pid=7)


def test_source_checkers_publish_only_health_dimensions(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_cloud_runtime, 'time', NOW.timestamp)
    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', live_service)
    write_receipt(tmp_path, 'cloud-health.json', dict(
        heartbeat_at=NOW.timestamp(), started_at=NOW.timestamp() - 10, pid=7,
        mode='EXECUTE', status='RUNNING', desired='RUNNING', market_batch_age_seconds=1,
        account_age_seconds=1, account_recovered=True, unknown_count=0,
        campaign={'enabled': True}, grid={'state': 'RUNNING', 'running': True},
        global_budget={'state': 'RUNNING', 'remaining_posts': 100, 'remaining_notional': '987654321'},
        orders=['fixture_order_id'], account_id='fixture_account_id',
        reason='fixture_exception_credentials',
    ))
    alpaca = dict(
        heartbeat=NOW.isoformat(), healthy=True, trade_stream='CONNECTED', account_recovered=True,
        market_available=True, market={'state': 'CONNECTED'}, schedule={'market_open': False},
        error=None, execution={'orders': ['fixture_order_id']},
    )
    write_receipt(tmp_path, 'health.json', alpaca)
    write_receipt(tmp_path, 'tradfi-health.json', dict(
        observed_at=NOW.isoformat(), quotes={'fixture_symbol': {'time': NOW.timestamp() * 1000}},
        market_error=None, mode='SIGNAL_PRODUCER', execution_status='fixture_order_id',
        target_status='fixture_account_id',
    ))
    receipt = app_health.sample_node('demo-01', 'PRIMARY', tmp_path, NOW)
    encoded = json.dumps(receipt)
    assert 'fixture_' not in encoded and '987654321' not in encoded
    assert observations('demo-01', receipt, NOW) == (NOW, [], [])
    assert receipt['applications']['binance'] == app_health.component(
        'RUNNING', market='FRESH', trading='REST_REACHABLE',
        reconciliation='RECONCILED', risk='BUDGET_PERMITTED',
    )
    assert receipt['applications']['alpaca']['market_freshness'] == 'CLOSED'
    assert receipt['applications']['tradfi']['trading_connection'] == 'NOT_APPLICABLE'

    alpaca.update(healthy=False, trade_stream='RECONNECTING', account_recovered=False)
    write_receipt(tmp_path, 'health.json', alpaca)
    disconnected = app_health.sample_node('demo-01', 'PRIMARY', tmp_path, NOW)
    assert disconnected['applications']['alpaca']['trading_connection'] == 'DISCONNECTED'
    assert observations('demo-01', disconnected, NOW)[2] == [
        'ALPACA_RECONCILIATION_UNCONFIRMED', 'ALPACA_TRADE_STREAM_UNAVAILABLE',
    ]


def test_standby_and_primary_use_same_unit_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', lambda unit: dict(
        available=True, active_state='inactive', load_state='masked',
    ))
    standby = app_health.sample_node('arm-01', 'STANDBY', tmp_path, NOW)
    assert observations('arm-01', standby, NOW) == (NOW, [], [])
    assert standby['applications']['binance']['risk'] == 'NOT_APPLICABLE'

    primary = app_health.sample_node('demo-01', 'PRIMARY', tmp_path, NOW)
    assert observations('demo-01', primary, NOW)[2] == [
        'ALPACA_SERVICE_UNAVAILABLE', 'BINANCE_SERVICE_UNAVAILABLE', 'TRADFI_SERVICE_UNAVAILABLE',
    ]


class IsolatedBlobs:
    def __init__(self):
        self.blobs = {}

    def get(self, name):
        return deepcopy(self.blobs.get(name))

    def put(self, name, value):
        self.blobs[name] = deepcopy(value)


def write_status(blobs, node, at, faults=()):
    applications = {app: app_health.component('RUNNING') for app in app_health.UNITS}
    applications['alpaca']['major_fault_codes'] = list(faults)
    blobs.put(f'{node}.json', dict(node=node, schema_version=1, role='PRIMARY',
                                 sampled_at_utc=at.isoformat(), valid_for_seconds=180,
                                 applications=applications))


def test_watch_transport_retries_same_id_and_confirms_recovery():
    status, state = IsolatedBlobs(), IsolatedBlobs()
    attempts = []
    relay_accepting = False
    config = AlertDeliveryConfig(webhook_url='https://mail.example.invalid/wake', bearer_token='fixture')

    def mail(request, *, timeout):
        event = json.loads(request.data)
        key = f"{event['node']}/{event['channel']}"
        assert state.get(STATE_BLOB)[key]['pending'] == event
        assert request.get_header('Authorization') == 'Bearer fixture'
        attempts.append(event)
        if not relay_accepting:
            raise URLError('fixture mail route offline')
        response = BytesIO()
        response.status = 200
        return response

    def deliver(event):
        return post_webhook(event, config, open_url=mail)['delivered']

    def tick(minute, faults=()):
        at = NOW + timedelta(minutes=minute)
        write_status(status, 'arm-01', at)
        write_status(status, 'demo-01', at, faults)
        return watch_once(status, state, deliver, now=at)

    fault = ('TRADE_STREAM_UNAVAILABLE',)
    assert tick(0) == []
    failed = tick(1, fault)[0]
    assert not failed['delivered']
    relay_accepting = True
    retry = tick(2, fault)[0]
    assert retry['delivered'] and retry['event_id'] == failed['event_id']
    assert attempts[0] == attempts[1]
    assert tick(3, fault) == []
    assert tick(4) == []
    assert watch_once(status, state, deliver, now=NOW + timedelta(minutes=4, seconds=20)) == []
    recovery = tick(5)[0]
    assert recovery['kind'] == 'RECOVERY'
    assert recovery['event_id'] != failed['event_id']
    assert attempts[0]['incident_id'] == attempts[-1]['incident_id']
    assert tick(6) == []
    print(f"isolated application fault/retry {failed['event_id']}; recovery {recovery['event_id']}")


def test_expiry_and_publication_recovery_without_vm_access():
    status, state = IsolatedBlobs(), IsolatedBlobs()
    write_status(status, 'demo-01', NOW)
    write_status(status, 'arm-01', NOW)
    events = []
    accepting = False

    def deliver(event):
        events.append(event)
        return accepting

    def tick(minute, *, demo_connected=False):
        at = NOW + timedelta(minutes=minute)
        write_status(status, 'arm-01', at)
        if demo_connected:
            write_status(status, 'demo-01', at)
        return watch_once(status, state, deliver, now=at)

    assert tick(2) == []
    expired = tick(3)[0]
    assert events[-1]['fault_codes'] == ['STATUS_EXPIRED']
    assert events[-1]['expires_at_utc'] == (NOW + timedelta(minutes=13)).isoformat()
    accepting = True
    reissued = tick(13)[0]
    assert reissued['event_id'] != expired['event_id']
    assert events[0]['incident_id'] == events[1]['incident_id']
    assert all(event['channel'] == 'PUBLICATION' for event in events)
    assert tick(14, demo_connected=True) == []
    recovery = tick(15, demo_connected=True)[0]
    assert recovery['channel'] == 'PUBLICATION' and recovery['kind'] == 'RECOVERY'
    assert tick(16, demo_connected=True) == []
    print(f"isolated expiry {expired['event_id']}; reissue {reissued['event_id']}; "
          f"publication recovery {recovery['event_id']}")


def test_blob_wire_contract_and_publish_failure(tmp_path, monkeypatch, capsys):
    requests = []

    def wire(request, *, timeout):
        requests.append(request)
        if '/metadata/' in request.full_url:
            return BytesIO(b'{"access_token": "fixture-storage-token"}')
        if request.method == 'PUT':
            raise HTTPError(request.full_url, 503, 'fixture', Message(), None)
        headers = Message()
        error_code = 'BlobNotFound' if request.full_url.endswith('arm-01.json') else 'ContainerNotFound'
        headers['x-ms-error-code'] = error_code
        raise HTTPError(request.full_url, 404, 'fixture', headers, None)

    monkeypatch.delenv('IDENTITY_ENDPOINT', raising=False)
    monkeypatch.setattr(app_health, 'direct_https', wire)
    monkeypatch.setattr(app_health, 'SOURCE_DIR', tmp_path)
    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', lambda unit: dict(
        available=True, active_state='inactive',
    ))
    assert app_health.main(['--node', 'arm-01', '--role', 'STANDBY', '--account', 'fixtureaccount']) == 1
    metadata, upload = requests
    assert metadata.get_header('Metadata') == 'true'
    assert 'resource=https%3A%2F%2Fstorage.azure.com%2F' in metadata.full_url
    assert upload.full_url == 'https://fixtureaccount.blob.core.windows.net/factorlab-app-health/arm-01.json'
    assert upload.get_header('Authorization') == 'Bearer fixture-storage-token'
    assert upload.get_header('X-ms-blob-type') == 'BlockBlob'
    assert json.loads(upload.data)['role'] == 'STANDBY'
    assert json.loads(capsys.readouterr().out) == dict(node='arm-01', status='PUBLISH_FAILED', reason='HTTP_503')
    blobs = app_health.BlobStore('fixtureaccount', 'factorlab-app-health', 'fixture-token')
    assert blobs.get('arm-01.json') is None
    with pytest.raises(HTTPError, match='404'):
        blobs.get('demo-01.json')
