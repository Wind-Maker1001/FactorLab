from copy import deepcopy
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from urllib.error import HTTPError, URLError

import pytest

from factorlab.integrations.app_health import UNITS, VALID_FOR_SECONDS
from factorlab.integrations.app_health_email import EmailDelivery, LEDGER_BLOB
from factorlab.integrations.app_health_watch import DEFAULT_EXPECTED_ROLES, STATE_BLOB, watch_once


NOW = datetime(2026, 12, 8, tzinfo=UTC)
EVENT = dict(incident_id='incident-one', kind='FAULT', revision=0,
             node='demo-01', channel='APPLICATION', event_id='event-one')


class Blobs:
    def __init__(self):
        self.values = {}
        self.etags = {}

    def get_versioned(self, name):
        return deepcopy(self.values.get(name)), self.etags.get(name)

    def put_versioned(self, name, value, etag):
        if self.etags.get(name) != etag:
            raise HTTPError(name, 412, 'condition', {}, None)
        self.values[name] = deepcopy(value)
        self.etags[name] = (etag or 0) + 1
        return self.etags[name]

    def audit(self):
        return next(value for key, value in self.values.items() if key != LEDGER_BLOB)


class Response(BytesIO):
    def __init__(self, value):
        super().__init__(json.dumps(value).encode())


def delivery(blobs, responses, *, now=NOW):
    calls = []

    def open_url(request, timeout):
        calls.append(request)
        value = responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return Response(value)

    return EmailDelivery(blobs, 'https://fixture.communication.azure.com', 'sender@example.com',
                         'receiver@example.com', token=lambda resource: 'fixture-token',
                         open_url=open_url, clock=lambda: now), calls


def test_provider_acceptance_not_delivery_and_restart_queries_original_operation():
    blobs = Blobs()
    send, calls = delivery(blobs, [{}])
    assert not send(EVENT)
    first = blobs.audit()
    assert first['provider_accepted'] and not first['delivery_confirmed']
    assert calls[0].get_header('Repeatability-request-id') == first['request_id']
    assert calls[0].get_header('Repeatability-first-sent') == 'Tue, 08 Dec 2026 00:00:00 GMT'
    resumed, queries = delivery(blobs, [{'status': 'Succeeded'}], now=NOW + timedelta(minutes=1))
    assert resumed(EVENT)
    assert queries[0].method == 'GET'
    assert first['operation_id'] in queries[0].full_url
    assert not blobs.audit()['delivery_confirmed']
    assert resumed(dict(EVENT, event_id='renewed-id'))
    assert len(queries) == 1


def test_uncertain_send_replays_only_original_request_after_status_not_found():
    blobs = Blobs()
    send, original = delivery(blobs, [URLError('lost response')])
    assert not send(EVENT)
    resumed, calls = delivery(blobs, [HTTPError('', 404, 'not found', {}, None), {}],
                              now=NOW + timedelta(minutes=1))
    assert not resumed(EVENT)
    assert [call.method for call in calls] == ['GET', 'POST']
    assert calls[1].data == original[0].data
    assert calls[1].headers == original[0].headers
    assert blobs.audit()['post_attempts'] == 2


def test_uncertain_send_outside_window_is_retained_without_resend():
    blobs = Blobs()
    send, _ = delivery(blobs, [URLError('lost response')])
    assert not send(EVENT)
    resumed, calls = delivery(blobs, [HTTPError('', 404, 'not found', {}, None)],
                              now=NOW + timedelta(minutes=6))
    assert not resumed(EVENT)
    assert blobs.audit()['state'] == 'DELIVERY_UNKNOWN'
    assert [call.method for call in calls] == ['GET']
    assert not resumed(EVENT)
    assert len(calls) == 1


def test_persisted_claim_before_network_is_recovered_by_get():
    blobs = Blobs()
    def interrupted(request, timeout):
        raise KeyboardInterrupt
    send = EmailDelivery(blobs, 'https://fixture.communication.azure.com', 's', 'r',
                         token=lambda _: 'token', open_url=interrupted, clock=lambda: NOW)
    with pytest.raises(KeyboardInterrupt):
        send(EVENT)
    resumed, calls = delivery(blobs, [{'status': 'Succeeded'}], now=NOW + timedelta(minutes=1))
    assert resumed(EVENT)
    assert calls[0].method == 'GET'


@pytest.mark.parametrize('status', [401, 403, 400])
def test_definite_send_rejection_is_audited_without_permission_expansion(status):
    blobs = Blobs()
    send, calls = delivery(blobs, [HTTPError('', status, 'rejected', {}, None)])
    assert not send(EVENT)
    assert blobs.audit()['state'] == 'FAILED'
    assert blobs.audit()['last_http_status'] == status
    assert not send(EVENT)
    assert len(calls) == 1


def test_send_budget_preserves_pending_without_external_post():
    blobs = Blobs()
    blobs.put_versioned(LEDGER_BLOB, {'month': '2026-12', 'send_count': 120, 'POST': [], 'GET': []}, None)
    send, calls = delivery(blobs, [])
    assert not send(EVENT)
    assert blobs.audit()['state'] == 'PENDING'
    assert blobs.audit()['first_sent'] is None
    assert not calls
    resumed, calls = delivery(blobs, [{}], now=datetime(2027, 1, 1, tzinfo=UTC))
    assert not resumed(EVENT)
    assert len(calls) == 1


def test_hourly_quota_preserves_pending_without_external_post():
    blobs = Blobs()
    blobs.put_versioned(LEDGER_BLOB, {'month': '2026-12', 'send_count': 10,
                                   'POST': [NOW.isoformat()] * 10, 'GET': []}, None)
    send, calls = delivery(blobs, [])
    assert not send(EVENT)
    assert not calls
    assert blobs.audit()['state'] == 'PENDING'


def test_status_queries_are_bounded_and_audit_retained():
    blobs = Blobs()
    send, _ = delivery(blobs, [{}])
    assert not send(EVENT)
    for index in range(1, 5):
        resumed, calls = delivery(blobs, [{'status': 'Running'}], now=NOW + timedelta(minutes=index))
        assert not resumed(EVENT)
        assert len(calls) == 1
    resumed, calls = delivery(blobs, [], now=NOW + timedelta(minutes=5))
    assert not resumed(EVENT)
    assert not calls
    assert blobs.audit()['state'] == 'DELIVERY_UNKNOWN'


def test_replay_window_is_rechecked_after_slow_status_query():
    blobs = Blobs()
    send, _ = delivery(blobs, [URLError('lost response')])
    assert not send(EVENT)
    clock = [NOW + timedelta(minutes=4, seconds=59)]
    calls = []

    def slow_status(request, timeout):
        calls.append(request)
        clock[0] += timedelta(seconds=2)
        raise HTTPError('', 404, 'not found', {}, None)

    resumed = EmailDelivery(blobs, 'https://fixture.communication.azure.com', 's', 'r',
                            token=lambda _: 'token', open_url=slow_status, clock=lambda: clock[0])
    assert not resumed(EVENT)
    assert [call.method for call in calls] == ['GET']
    assert blobs.audit()['state'] == 'DELIVERY_UNKNOWN'


def test_retained_recovery_then_recurrent_fault_stays_ordered_and_queryable():
    blobs = Blobs()
    seen = []

    class Status:
        fault = True
        now = NOW

        def get(self, name):
            node = name.removesuffix('.json')
            applications = {unit: {'major_fault_codes': []} for unit in UNITS}
            if self.fault and node == 'demo-01':
                applications['binance']['major_fault_codes'] = ['READINESS_BLOCKED']
            return dict(schema_version=1, node=node, role=DEFAULT_EXPECTED_ROLES[node],
                        sampled_at_utc=self.now.isoformat(), valid_for_seconds=VALID_FOR_SECONDS,
                        applications=applications)

    status = Status()
    acknowledge = [True]

    def deliver(event):
        seen.append((event['kind'], event['revision']))
        return acknowledge[0]

    def tick(fault):
        status.fault = fault
        status.now += timedelta(minutes=1)
        watch_once(status, blobs, deliver, now=status.now, retain_pending=True)

    tick(True)
    tick(False)
    acknowledge[0] = False
    tick(False)
    original = deepcopy(blobs.values[STATE_BLOB]['demo-01/APPLICATION'])
    tick(True)
    incident = blobs.values[STATE_BLOB]['demo-01/APPLICATION']
    assert [(e['kind'], e['revision']) for e in incident['pending']] == [('RECOVERY', 1), ('FAULT', 2)]
    assert incident['pending'][0] == original['pending'][0]
    assert incident['incident_id'] == original['incident_id']
    acknowledge[0] = True
    tick(True)
    assert seen[-2:] == [('RECOVERY', 1), ('FAULT', 2)]
    tick(False)
    tick(False)
    assert seen[-1] == ('RECOVERY', 3)
    assert blobs.values[STATE_BLOB]['demo-01/APPLICATION']['incident_id'] is None


def test_conditional_claim_conflict_does_not_send():
    class Conflict(Blobs):
        def put_versioned(self, name, value, etag):
            raise HTTPError(name, 412, 'competing worker', {}, None)
    send, calls = delivery(Conflict(), [])
    assert not send(EVENT)
    assert not calls
