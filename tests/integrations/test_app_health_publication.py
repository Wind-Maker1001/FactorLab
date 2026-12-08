from copy import deepcopy
from datetime import UTC, datetime, timedelta
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
import json
from subprocess import CompletedProcess
from urllib.error import HTTPError, URLError

import pytest

from factorlab.integrations import app_health
from factorlab.integrations.app_health_watch import (
    DEFAULT_EXPECTED_ROLES, STATE_BLOB, observations, watch_once,
)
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
        campaign={'enabled': True}, grid={'state': 'DISABLED', 'effective': 'RUNNING', 'running': True},
        strategy_release={'active_protocol': 'V2_INSTANCES_ONLY', 'instance_runtime': {
            'fixture_instance_one': {'state': 'RUNNING'}, 'fixture_instance_two': {'state': 'RUNNING'},
        }},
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


@pytest.mark.parametrize(('strategy', 'execution'), [
    ({'state': 'RUNNING'}, {'state': 'BLOCKED', 'reasons': {'fixture_symbol': 'RECONCILE_REQUIRED'}}),
    ({'state': 'PREVIOUS_TASK_RECONCILIATION_REQUIRED'}, {'state': 'RECONCILING'}),
    ({'state': 'BLOCKED_INSTANCES', 'instances': {
        'fixture_instance': {'state': 'PREVIOUS_TASK_RECONCILIATION_REQUIRED'},
    }}, {'state': 'BLOCKED_INSTANCES'}),
])
def test_alpaca_task_reconciliation_survives_account_recovery(tmp_path, strategy, execution):
    sample = dict(
        heartbeat=NOW.isoformat(), healthy=True, trade_stream='CONNECTED', account_recovered=True,
        market_available=False, market={'state': 'STOPPED'}, schedule={'market_open': False},
        error=None, strategy=strategy, execution=dict(enabled=True, task='fixture_task', **execution),
    )
    write_receipt(tmp_path, 'health.json', sample)
    published = app_health.alpaca_health(tmp_path, 'RUNNING', NOW)
    assert published['reconciliation'] == 'RECONCILED'
    assert published['task_reconciliation'] == 'RECONCILE_REQUIRED'
    assert published['major_fault_codes'] == ['RECONCILE_REQUIRED']
    assert published['strategy_state'] == strategy['state']
    assert published['execution_state'] == execution['state']
    assert 'fixture_' not in json.dumps(published)
    blobs = IsolatedBlobs()
    write_status(blobs, 'demo-01', NOW)
    receipt = blobs.get('demo-01.json')
    receipt['applications']['alpaca'] = published
    assert observations('demo-01', receipt, NOW) == (NOW, [], ['ALPACA_RECONCILE_REQUIRED'])


@pytest.mark.parametrize(('execution', 'expected'), [
    ({}, 'UNKNOWN'),
    ({'enabled': True, 'state': 'IDLE'}, 'UNKNOWN'),
    ({'enabled': True, 'state': 'COMPLETE'}, 'RECONCILED'),
    ({'enabled': False, 'state': 'WAITING_E03_HANDOVER'}, 'NOT_APPLICABLE'),
])
def test_alpaca_task_reconciliation_needs_independent_evidence(tmp_path, execution, expected):
    write_receipt(tmp_path, 'health.json', dict(
        heartbeat=NOW.isoformat(), healthy=True, trade_stream='CONNECTED', account_recovered=True,
        market_available=True, market={'state': 'CONNECTED'}, schedule={'market_open': False},
        error=None, strategy={'state': 'fixture_private_state'}, execution=execution,
    ))
    published = app_health.alpaca_health(tmp_path, 'RUNNING', NOW)
    assert published['task_reconciliation'] == expected
    assert published['strategy_state'] == 'UNKNOWN'
    assert published['major_fault_codes'] == []
    assert 'fixture_' not in json.dumps(published)


@pytest.mark.parametrize('age', [6, 89, 91])
def test_binance_observation_health_does_not_grant_instant_admission(tmp_path, monkeypatch, age):
    monkeypatch.setattr(demo_cloud_runtime, 'time', NOW.timestamp)
    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', live_service)
    write_receipt(tmp_path, 'cloud-health.json', dict(
        heartbeat_at=NOW.timestamp(), started_at=NOW.timestamp() - 100, pid=7,
        mode='EXECUTE', status='RUNNING', desired='RUNNING',
        market_batch_age_seconds=age, account_age_seconds=age,
        account_recovered=True, unknown_count=0, campaign={'enabled': True},
        grid={'state': 'RUNNING', 'running': True, 'live_bar': True},
        global_budget={'state': 'RUNNING', 'remaining_posts': 100, 'remaining_notional': '100'},
    ))
    sample, ready = demo_cloud_runtime.evaluate_health(tmp_path, unit=app_health.UNITS['binance'])
    assert not ready and not sample['dispatch_eligible']
    assert not sample['account_recovered'] and not sample['market_fresh']
    assert sample['operational_healthy'] is (age <= 90)
    published = app_health.binance_health(tmp_path, 'RUNNING', NOW)
    if age <= 90:
        assert published['major_fault_codes'] == []
        assert published['fault_codes'] == ['READINESS_BLOCKED']
    else:
        assert published['major_fault_codes'] == ['MARKET_STALE', 'RECONCILIATION_UNCONFIRMED']


def test_standby_and_primary_use_same_unit_evidence(tmp_path, monkeypatch):
    state = dict(
        available=True, active_state='inactive', load_state='masked',
    )
    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', lambda unit: state)
    standby = app_health.sample_node('arm-01', 'STANDBY', tmp_path, NOW)
    assert observations('arm-01', standby, NOW) == (NOW, [], [])
    assert standby['applications']['binance']['risk'] == 'NOT_APPLICABLE'

    primary = app_health.sample_node('demo-01', 'PRIMARY', tmp_path, NOW)
    assert observations('demo-01', primary, NOW)[2] == [
        'ALPACA_SERVICE_UNAVAILABLE', 'BINANCE_SERVICE_UNAVAILABLE', 'TRADFI_SERVICE_UNAVAILABLE',
    ]

    state['load_state'] = 'loaded'
    unmasked = app_health.sample_node('arm-01', 'STANDBY', tmp_path, NOW)
    assert observations('arm-01', unmasked, NOW)[2] == [
        'ALPACA_STANDBY_STATE_UNEXPECTED', 'BINANCE_STANDBY_STATE_UNEXPECTED',
        'TRADFI_STANDBY_STATE_UNEXPECTED',
    ]


class IsolatedBlobs:
    def __init__(self):
        self.blobs = {}
        self.versions = {}

    def get_versioned(self, name):
        return self.get(name), self.versions.get(name)

    def put_versioned(self, name, value, etag):
        if self.versions.get(name) != etag:
            raise HTTPError(name, 412, 'conditional write conflict', Message(), None)
        self.put(name, value)
        self.versions[name] = self.versions.get(name, 0) + 1
        return self.versions[name]

    def get(self, name):
        return deepcopy(self.blobs.get(name))

    def put(self, name, value):
        self.blobs[name] = deepcopy(value)


def write_status(blobs, node, at, faults=(), *, role=None):
    applications = {app: app_health.component('RUNNING') for app in app_health.UNITS}
    applications['alpaca']['major_fault_codes'] = list(faults)
    if role is None:
        role = DEFAULT_EXPECTED_ROLES[node]
    blobs.put(f'{node}.json', dict(node=node, schema_version=1, role=role,
                                 sampled_at_utc=at.isoformat(), valid_for_seconds=180,
                                 applications=applications))


@pytest.mark.parametrize(('journal_result', 'expected'), [
    (0, 'BINANCE_PROTECTION_STOP'), (1, 'BINANCE_SERVICE_UNAVAILABLE'),
])
def test_binance_failed_invocation_sends_corresponding_cloud_alert(tmp_path, monkeypatch, journal_result, expected):
    def unit_state(unit):
        if unit == app_health.UNITS['binance']:
            return dict(available=True, active_state='failed', exec_main_status=78, invocation_id='current')
        return dict(available=True, active_state='inactive', load_state='masked')

    def journal(command, **kwargs):
        assert f'_SYSTEMD_UNIT={app_health.UNITS["binance"]}' in command
        assert '_SYSTEMD_INVOCATION_ID=current' in command
        output = '{"event":"grid_start_refused","reason":"SAFETY_BLOCKED"}' if journal_result == 0 else ''
        return CompletedProcess(command, journal_result, stdout=output)

    monkeypatch.setattr(demo_cloud_runtime, 'systemd_unit_state', unit_state)
    monkeypatch.setattr(app_health.subprocess, 'run', journal)
    source = IsolatedBlobs()
    outbox = IsolatedBlobs()
    source.put('demo-01.json', app_health.sample_node('demo-01', 'PRIMARY', tmp_path, NOW))
    write_status(source, 'arm-01', NOW)
    deliveries = []

    def deliver(event):
        deliveries.append(event)
        return True

    watch_once(source, outbox, deliver, now=NOW)
    assert len(deliveries) == 1
    assert deliveries[0]['kind'] == 'FAULT'
    assert expected in deliveries[0]['fault_codes']
    assert 'current' not in json.dumps(deliveries[0])


def test_watch_transport_retries_same_id_and_confirms_recovery():
    status, state = IsolatedBlobs(), IsolatedBlobs()
    attempts = []
    relay_accepting = False
    config = AlertDeliveryConfig(webhook_url='https://mail.example.invalid/wake', bearer_token='fixture')

    def mail(request, *, timeout):
        event = json.loads(request.data)
        key = f"{event['node']}/{event['channel']}"
        assert state.get(STATE_BLOB)[key]['pending'][0] == event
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
    assert transition_key(events[0]) == transition_key(events[1])
    assert all(event['channel'] == 'PUBLICATION' for event in events)
    assert tick(14, demo_connected=True) == []
    recovery = tick(15, demo_connected=True)[0]
    assert recovery['channel'] == 'PUBLICATION' and recovery['kind'] == 'RECOVERY'
    assert tick(16, demo_connected=True) == []
    print(f"isolated expiry {expired['event_id']}; reissue {reissued['event_id']}; "
          f"publication recovery {recovery['event_id']}")


@pytest.mark.parametrize(('failure', 'publication_code'), [
    (403, 'STATUS_READ_UNAVAILABLE'),
    (404, 'STATUS_READ_UNAVAILABLE'),
    ('missing_blob', 'STATUS_MISSING'),
    (503, 'STATUS_READ_UNAVAILABLE'),
    (TimeoutError(), 'STATUS_READ_UNAVAILABLE'),
    (URLError('fixture network failure'), 'STATUS_READ_UNAVAILABLE'),
    (IncompleteRead(b''), 'STATUS_READ_UNAVAILABLE'),
    (b'{', 'STATUS_INVALID'),
    (b'\xff', 'STATUS_INVALID'),
])
def test_status_blob_failure_still_reads_and_alerts_for_other_node(monkeypatch, failure, publication_code):
    receipts, state = IsolatedBlobs(), IsolatedBlobs()
    reads, events = [], []
    write_status(receipts, 'arm-01', NOW, ('STANDBY_STATE_UNEXPECTED',))

    def wire(request, *, timeout):
        name = request.full_url.rsplit('/', 1)[-1]
        reads.append(name)
        if name == 'arm-01.json':
            return BytesIO(json.dumps(receipts.get(name)).encode())
        if isinstance(failure, Exception):
            raise failure
        if isinstance(failure, bytes):
            return BytesIO(failure)
        headers = Message()
        if failure == 'missing_blob':
            headers['x-ms-error-code'] = 'BlobNotFound'
            raise HTTPError(request.full_url, 404, 'fixture', headers, None)
        raise HTTPError(request.full_url, failure, 'fixture', headers, None)

    def deliver(event):
        events.append(event)
        return True

    monkeypatch.setattr(app_health, 'direct_https', wire)
    status = app_health.BlobStore('fixtureaccount', 'factorlab-app-health', 'fixture-token')
    watch_once(status, state, deliver, now=NOW)
    assert reads == ['demo-01.json', 'arm-01.json']
    publication, application = events
    assert (publication['node'], publication['channel'], publication['kind']) == ('demo-01', 'PUBLICATION', 'FAULT')
    assert publication['application_health'] == 'UNKNOWN'
    assert publication['fault_codes'] == [publication_code]
    assert (application['node'], application['channel'], application['fault_codes']) == (
        'arm-01', 'APPLICATION', ['ALPACA_STANDBY_STATE_UNEXPECTED'],
    )


@pytest.mark.parametrize('method', ['get_versioned', 'put_versioned'])
def test_watch_state_storage_failure_propagates_before_delivery(monkeypatch, method):
    status, state = IsolatedBlobs(), IsolatedBlobs()
    events = []

    def fail(*args):
        raise TimeoutError('watch state unavailable')

    monkeypatch.setattr(state, method, fail)
    with pytest.raises(TimeoutError, match='watch state unavailable'):
        watch_once(status, state, events.append, now=NOW)
    assert events == []


def test_watch_requires_configured_roles_and_accepts_explicit_switch():
    status = IsolatedBlobs()
    events = []
    write_status(status, 'demo-01', NOW, role='STANDBY')
    write_status(status, 'arm-01', NOW, role='PRIMARY')

    watch_once(status, IsolatedBlobs(), events.append, now=NOW)
    assert [event['node'] for event in events] == ['demo-01', 'arm-01']
    assert all(event['channel'] == 'PUBLICATION' and event['application_health'] == 'UNKNOWN'
               and event['fault_codes'] == ['STATUS_ROLE_MISMATCH'] for event in events)

    switched = {'demo-01': 'STANDBY', 'arm-01': 'PRIMARY'}
    assert watch_once(status, IsolatedBlobs(), events.append, now=NOW, expected_roles=switched) == []
    with pytest.raises(ValueError, match='expected roles'):
        watch_once(status, IsolatedBlobs(), events.append, now=NOW, expected_roles={'arm-01': 'PRIMARY'})


def test_unknown_breaks_recovery_and_duplicates_and_old_samples_do_not_count(monkeypatch):
    status, state = IsolatedBlobs(), IsolatedBlobs()
    events = []
    accepting_recovery = False

    def deliver(event):
        events.append(event)
        return event['kind'] != 'RECOVERY' or accepting_recovery

    get_status = status.get
    timeout = False

    def get(name):
        if timeout and name == 'demo-01.json':
            raise TimeoutError('fixture demo read timed out')
        return get_status(name)

    monkeypatch.setattr(status, 'get', get)

    def tick(seconds, *, sample=None, faults=()):
        at = NOW + timedelta(seconds=seconds)
        write_status(status, 'arm-01', at)
        if sample is not None:
            write_status(status, 'demo-01', NOW + timedelta(seconds=sample), faults)
        return watch_once(status, state, deliver, now=at)

    assert tick(0, sample=0, faults=('TRADE_STREAM_UNAVAILABLE',))[0]['delivered']
    original = events[-1]
    assert tick(60, sample=60) == []
    rejected_recovery, = tick(120, sample=120)
    assert rejected_recovery['kind'] == 'RECOVERY' and not rejected_recovery['delivered']

    timeout = True
    publication_fault, = tick(130)
    assert publication_fault['channel'] == 'PUBLICATION'
    assert state.get(STATE_BLOB)['demo-01/APPLICATION']['incident_id'] == original['incident_id']

    timeout = False
    accepting_recovery = True
    assert tick(140) == []  # Same generation as the last sample before the timeout.
    assert tick(150, sample=60) == []  # An older generation must not start recovery.
    assert tick(180, sample=180) == []
    assert tick(190) == []
    publication_recovery, application_recovery = tick(240, sample=240)
    assert (publication_recovery['channel'], publication_recovery['kind']) == ('PUBLICATION', 'RECOVERY')
    assert (application_recovery['channel'], application_recovery['kind']) == ('APPLICATION', 'RECOVERY')
    assert application_recovery['event_id'] == rejected_recovery['event_id']
    assert events[-1]['incident_id'] == original['incident_id']


def transition_key(event):
    return event['incident_id'], event['kind'], event['revision']


def test_escalation_survives_pending_fault_and_has_its_own_retry_identity():
    status, state = IsolatedBlobs(), IsolatedBlobs()
    attempts = []
    accepted_kinds = set()

    def deliver(event):
        attempts.append(deepcopy(event))
        return event['kind'] in accepted_kinds

    def tick(minute, *faults):
        at = NOW + timedelta(minutes=minute)
        write_status(status, 'demo-01', at, faults)
        write_status(status, 'arm-01', at)
        return watch_once(status, state, deliver, now=at)

    first_code = 'TRADE_STREAM_UNAVAILABLE'
    second_code = 'RECONCILIATION_UNCONFIRMED'
    tick(0, first_code)
    initial = attempts[-1]
    tick(1, first_code, second_code)
    assert attempts[-1] == initial
    accepted_kinds.add('FAULT')
    tick(2, first_code, second_code)
    assert attempts[-2] == initial
    escalation = attempts[-1]
    assert transition_key(escalation) == (initial['incident_id'], 'ESCALATION', 1)
    assert escalation['event_id'] != initial['event_id']
    assert set(escalation['fault_codes']) == {f'ALPACA_{first_code}', f'ALPACA_{second_code}'}

    tick(3, first_code, second_code)
    assert attempts[-1] == escalation
    accepted_kinds.add('ESCALATION')
    tick(11, first_code, second_code)
    reissued = attempts[-1]
    assert reissued['event_id'] != escalation['event_id']
    assert transition_key(reissued) == transition_key(escalation)
    assert tick(12, first_code) == []
    assert tick(13, first_code, second_code) == []
    tick(14, second_code, 'MARKET_STALE')
    assert transition_key(attempts[-1]) == (initial['incident_id'], 'ESCALATION', 2)


def test_recovery_preserves_unsent_fault_and_escalation_across_restart():
    status, state = IsolatedBlobs(), IsolatedBlobs()
    attempts = []

    def reject(event):
        attempts.append(deepcopy(event))
        return False

    def tick(minute, faults=(), deliver=reject):
        at = NOW + timedelta(minutes=minute)
        write_status(status, 'demo-01', at, faults)
        write_status(status, 'arm-01', at)
        return watch_once(status, state, deliver, now=at)

    tick(0, ('TRADE_STREAM_UNAVAILABLE',))
    fault_id = attempts[-1]['event_id']
    tick(1, ('TRADE_STREAM_UNAVAILABLE', 'RECONCILIATION_UNCONFIRMED'))
    tick(2)
    tick(3)
    pending = state.get(STATE_BLOB)['demo-01/APPLICATION']['pending']
    assert [event['kind'] for event in pending] == ['FAULT', 'ESCALATION', 'RECOVERY']
    assert pending[0]['event_id'] == fault_id
    assert [event['revision'] for event in pending] == [0, 1, 2]
    assert len({event['incident_id'] for event in pending}) == 1
    # A new invocation reads only durable state, not a retained watcher instance.
    delivered = []
    outcomes = tick(4, deliver=lambda event: delivered.append(deepcopy(event)) or True)
    assert [event['kind'] for event in delivered] == ['FAULT', 'ESCALATION', 'RECOVERY']
    assert [event['event_id'] for event in delivered] == [event['event_id'] for event in pending]
    assert all(outcome['delivered'] for outcome in outcomes)
    assert state.get(STATE_BLOB)['demo-01/APPLICATION']['incident_id'] is None


def test_expired_unreported_faults_are_not_renewed_after_confirmed_recovery():
    status, state = IsolatedBlobs(), IsolatedBlobs()
    attempts = []

    def tick(minute, faults=(), accepting=False):
        at = NOW + timedelta(minutes=minute)
        write_status(status, 'demo-01', at, faults)
        write_status(status, 'arm-01', at)
        return watch_once(status, state,
                          lambda event: attempts.append(deepcopy(event)) or accepting, now=at)

    tick(0, ('TRADE_STREAM_UNAVAILABLE',))
    tick(1, ('TRADE_STREAM_UNAVAILABLE', 'RECONCILIATION_UNCONFIRMED'))
    tick(2)
    tick(3)
    before = len(attempts)
    assert tick(12, accepting=True) == []
    assert len(attempts) == before
    closed = state.get(STATE_BLOB)['demo-01/APPLICATION']
    assert closed['incident_id'] is None and closed['pending'] == []


def test_new_fault_removes_only_queued_recovery():
    status, state = IsolatedBlobs(), IsolatedBlobs()

    def tick(minute, faults=()):
        at = NOW + timedelta(minutes=minute)
        write_status(status, 'demo-01', at, faults)
        write_status(status, 'arm-01', at)
        watch_once(status, state, lambda event: False, now=at)
        return state.get(STATE_BLOB)['demo-01/APPLICATION']['pending']

    tick(0, ('TRADE_STREAM_UNAVAILABLE',))
    tick(1, ('TRADE_STREAM_UNAVAILABLE', 'RECONCILIATION_UNCONFIRMED'))
    tick(2)
    pending = tick(3)
    assert [event['kind'] for event in pending] == ['FAULT', 'ESCALATION', 'RECOVERY']
    resumed = tick(4, ('TRADE_STREAM_UNAVAILABLE',))
    assert resumed == pending[:2]


def test_outbox_conditional_conflict_prevents_delivery(monkeypatch):
    status, state = IsolatedBlobs(), IsolatedBlobs()
    write_status(status, 'demo-01', NOW, ('TRADE_STREAM_UNAVAILABLE',))
    write_status(status, 'arm-01', NOW)
    original = state.put_versioned

    def competing_write(name, value, etag):
        original(name, {'other_invocation': True}, etag)
        return original(name, value, etag)

    monkeypatch.setattr(state, 'put_versioned', competing_write)
    delivered = []
    with pytest.raises(HTTPError) as caught:
        watch_once(status, state, delivered.append, now=NOW)
    assert caught.value.code == 412
    assert delivered == []
    assert state.get(STATE_BLOB) == {'other_invocation': True}


def test_relay_acceptance_before_ack_failure_retries_same_durable_event(monkeypatch):
    status, state = IsolatedBlobs(), IsolatedBlobs()
    write_status(status, 'demo-01', NOW, ('TRADE_STREAM_UNAVAILABLE',))
    write_status(status, 'arm-01', NOW)
    original = state.put_versioned
    calls = 0

    def fail_ack(name, value, etag):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise TimeoutError('acknowledgement interrupted')
        return original(name, value, etag)

    monkeypatch.setattr(state, 'put_versioned', fail_ack)
    accepted = []
    deliver = lambda event: accepted.append(deepcopy(event)) or True
    with pytest.raises(TimeoutError, match='acknowledgement interrupted'):
        watch_once(status, state, deliver, now=NOW)
    durable = state.get(STATE_BLOB)['demo-01/APPLICATION']['pending'][0]
    assert durable['event_id'] == accepted[0]['event_id']
    monkeypatch.setattr(state, 'put_versioned', original)
    watch_once(status, state, deliver, now=NOW)
    assert len(accepted) == 2
    assert accepted[0] == accepted[1]
    assert state.get(STATE_BLOB)['demo-01/APPLICATION']['pending'] == []


def test_blob_conditional_wire_contract(monkeypatch):
    requests = []

    class Response(BytesIO):
        headers = {'ETag': '"version-2"'}

    def wire(request, *, timeout):
        requests.append(request)
        return Response(b'{}')

    monkeypatch.setattr(app_health, 'direct_https', wire)
    blobs = app_health.BlobStore('fixtureaccount', 'factorlab-app-health-monitor', 'fixture')
    assert blobs.get_versioned(STATE_BLOB) == ({}, '"version-2"')
    assert blobs.put_versioned(STATE_BLOB, {}, None) == '"version-2"'
    assert requests[-1].get_header('If-none-match') == '*'
    blobs.put_versioned(STATE_BLOB, {}, '"version-2"')
    assert requests[-1].get_header('If-match') == '"version-2"'
    assert requests[-1].get_header('If-none-match') is None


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
        available=True, active_state='inactive', load_state='masked',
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
