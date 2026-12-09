from copy import deepcopy
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from urllib.error import HTTPError, URLError

import pytest

from factorlab.integrations.app_health import UNITS, VALID_FOR_SECONDS
from factorlab.integrations.app_health_email import EmailDelivery, LEDGER_BLOB
from factorlab.integrations.app_health_watch import (
    DEFAULT_EXPECTED_ROLES, STATE_BLOB, DeliveryResult, enqueue, watch_once,
)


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


@pytest.mark.parametrize('now,next_month', [
    (datetime(2026, 12, 8, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC)),
    (datetime(2028, 2, 28, tzinfo=UTC), datetime(2028, 3, 1, tzinfo=UTC)),
    (datetime(2027, 4, 30, 23, 59, tzinfo=UTC), datetime(2027, 5, 1, tzinfo=UTC)),
])
def test_monthly_cap_defers_until_calendar_rollover(now, next_month):
    blobs = Blobs()
    blobs.put_versioned(LEDGER_BLOB, dict(month=now.strftime('%Y-%m'), send_count=120, POST=[], GET=[]), None)
    send, calls = delivery(blobs, [], now=now)
    assert send(EVENT) == DeliveryResult.PENDING
    first = blobs.audit()
    assert first['next_attempt_at'] == next_month.isoformat()
    resumed, calls = delivery(blobs, [], now=next_month - timedelta(microseconds=1))
    assert resumed(EVENT) == DeliveryResult.PENDING
    assert not calls
    resumed, calls = delivery(blobs, [{}], now=next_month)
    assert resumed(EVENT) == DeliveryResult.PENDING
    assert len(calls) == 1
    assert blobs.audit()['request_id'] == first['request_id']
    assert blobs.values[LEDGER_BLOB]['send_count'] == 1


def test_monthly_post_cap_does_not_block_original_operation_query():
    blobs = Blobs()
    send, _ = delivery(blobs, [URLError('uncertain')])
    assert send(EVENT) == DeliveryResult.PENDING
    ledger, etag = blobs.get_versioned(LEDGER_BLOB)
    ledger['send_count'] = 120
    blobs.put_versioned(LEDGER_BLOB, ledger, etag)
    resumed, calls = delivery(blobs, [{'status': 'Succeeded'}], now=NOW + timedelta(minutes=1))
    assert resumed(EVENT) == DeliveryResult.SEND_OPERATION_SUCCEEDED
    assert [call.method for call in calls] == ['GET']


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


class HealthyStatus:
    def get(self, name):
        node = name.removesuffix('.json')
        return dict(schema_version=1, node=node, role=DEFAULT_EXPECTED_ROLES[node],
                    sampled_at_utc=NOW.isoformat(), valid_for_seconds=VALID_FOR_SECONDS,
                    applications={unit: {'major_fault_codes': []} for unit in UNITS})


def queued_state(kinds=('FAULT', 'ESCALATION'), *, reported=False, blobs=None):
    blobs = blobs or Blobs()
    incident = dict(reported=reported, incident_id='queued-incident', pending=[],
                    healthy_samples=2, last_sampled_at=NOW.isoformat(), seen_codes=[], revision=0)
    for revision, kind in enumerate(kinds):
        incident['revision'] = revision
        enqueue(incident, 'demo-01', 'APPLICATION', kind, [], NOW, NOW)
    state = {}
    for node in DEFAULT_EXPECTED_ROLES:
        for channel in ('PUBLICATION', 'APPLICATION'):
            state[f'{node}/{channel}'] = dict(
                reported=False, incident_id=None, pending=[], healthy_samples=0,
                last_sampled_at=NOW.isoformat(), seen_codes=[], revision=0)
    state['demo-01/APPLICATION'] = incident
    blobs.put_versioned(STATE_BLOB, state, None)
    return blobs


def run_queue(state, send):
    return watch_once(HealthyStatus(), state, send, now=NOW, retain_pending=True)


@pytest.mark.parametrize('failure', ['400', 'Failed', 'Canceled', 'exhausted', 'expired'])
def test_terminal_head_retains_audit_and_advances_without_reporting(failure):
    state, emails = queued_state(), Blobs()
    event = state.values[STATE_BLOB]['demo-01/APPLICATION']['pending'][0]
    if failure == '400':
        send, calls = delivery(emails, [HTTPError('', 400, 'rejected', {}, None), {}])
    else:
        initial, _ = delivery(emails, [{}])
        assert not initial(event)
        if failure == 'exhausted':
            audit_name = next(name for name in emails.values if name != LEDGER_BLOB)
            emails.values[audit_name]['status_reads'] = 4
            responses = [{}]
        elif failure == 'expired':
            responses = [HTTPError('', 404, 'absent', {}, None), {}]
        else:
            responses = [{'status': failure}, {}]
        send, calls = delivery(emails, responses, now=NOW + timedelta(minutes=6))
    outcomes = run_queue(state, send)
    expected = 'DELIVERY_UNKNOWN' if failure in ('exhausted', 'expired') else 'FAILED'
    assert outcomes[0]['disposition'] == expected
    assert outcomes[0]['delivered'] is False
    incident = state.values[STATE_BLOB]['demo-01/APPLICATION']
    assert not incident['reported']
    assert [event['kind'] for event in incident['pending']] == ['ESCALATION']
    audit = emails.audit()
    assert audit['state'] == expected
    assert not audit['operation_succeeded'] and not audit['delivery_confirmed']
    assert calls[-1].method == 'POST'
    identity = deepcopy(audit)
    again, no_calls = delivery(emails, [], now=NOW + timedelta(hours=2))
    assert again(dict(event, event_id='renewed')) is DeliveryResult(expected)
    assert not no_calls
    assert emails.audit() == identity


def test_429_keeps_original_head_until_original_operation_succeeds():
    state, emails = queued_state(), Blobs()
    send, calls = delivery(emails, [HTTPError('', 429, 'quota', {}, None)])
    outcomes = run_queue(state, send)
    assert [item['disposition'] for item in outcomes] == ['PENDING']
    original = deepcopy(emails.audit())
    assert len(state.values[STATE_BLOB]['demo-01/APPLICATION']['pending']) == 2
    early, early_calls = delivery(emails, [], now=NOW + timedelta(minutes=30))
    run_queue(state, early)
    assert not early_calls
    resumed, requests = delivery(emails, [{'status': 'Succeeded'}, {}], now=NOW + timedelta(hours=1))
    outcomes = run_queue(state, resumed)
    assert outcomes[0]['delivered'] is True
    assert requests[0].method == 'GET'
    assert original['operation_id'] in requests[0].full_url
    assert calls[0].get_header('Operation-id') == original['operation_id']
    assert state.values[STATE_BLOB]['demo-01/APPLICATION']['reported']


def test_budget_denial_is_not_a_terminal_queue_disposition():
    state, emails = queued_state(), Blobs()
    emails.put_versioned(LEDGER_BLOB, dict(month='2026-12', send_count=120, POST=[], GET=[]), None)
    send, calls = delivery(emails, [])
    outcomes = run_queue(state, send)
    assert [item['disposition'] for item in outcomes] == ['PENDING']
    assert len(state.values[STATE_BLOB]['demo-01/APPLICATION']['pending']) == 2
    assert not calls


@pytest.mark.parametrize('interrupt', ['crash', 'etag'])
def test_terminal_audit_survives_interrupted_outbox_acknowledgement(interrupt):
    class InterruptedState(Blobs):
        armed = False

        def put_versioned(self, name, value, etag):
            if self.armed:
                self.armed = False
                if interrupt == 'crash':
                    raise KeyboardInterrupt
                # A concurrent write owns a newer version of the unchanged queue.
                self.etags[name] += 1
                raise HTTPError(name, 412, 'competing worker', {}, None)
            return super().put_versioned(name, value, etag)

    state = queued_state(blobs=InterruptedState())
    emails = Blobs()
    send, original = delivery(emails, [HTTPError('', 400, 'rejected', {}, None)])
    state.armed = True
    with pytest.raises(KeyboardInterrupt if interrupt == 'crash' else HTTPError):
        run_queue(state, send)
    audit = deepcopy(emails.audit())
    assert audit['state'] == 'FAILED'
    assert len(state.values[STATE_BLOB]['demo-01/APPLICATION']['pending']) == 2
    resumed, calls = delivery(emails, [{}], now=NOW + timedelta(minutes=1))
    outcomes = run_queue(state, resumed)
    assert outcomes[0]['disposition'] == 'FAILED'
    assert len(calls) == 1 and calls[0].method == 'POST'
    assert calls[0].get_header('Operation-id') != original[0].get_header('Operation-id')
    assert emails.audit() == audit
    assert not state.values[STATE_BLOB]['demo-01/APPLICATION']['reported']


@pytest.mark.parametrize('boundary', ['claim', 'budget', 'terminal'])
def test_email_etag_conflict_never_acknowledges_terminal_or_resends(boundary):
    class Conflict(Blobs):
        armed = True

        def put_versioned(self, name, value, etag):
            conflict = (boundary == 'claim' and name != LEDGER_BLOB and etag is None
                        or boundary == 'budget' and name == LEDGER_BLOB
                        or boundary == 'terminal' and value.get('state') == 'FAILED')
            if self.armed and conflict:
                self.armed = False
                raise HTTPError(name, 412, 'competing worker', {}, None)
            return super().put_versioned(name, value, etag)

    state, emails = queued_state(), Conflict()
    send, calls = delivery(emails, [HTTPError('', 400, 'rejected', {}, None)])
    outcomes = run_queue(state, send)
    assert outcomes[0]['disposition'] == 'PENDING'
    assert len(state.values[STATE_BLOB]['demo-01/APPLICATION']['pending']) == 2
    assert not state.values[STATE_BLOB]['demo-01/APPLICATION']['reported']
    assert len(calls) == (1 if boundary == 'terminal' else 0)
    if boundary == 'terminal':
        original = deepcopy(emails.audit())
        resumed, queries = delivery(emails, [{'status': 'Failed'}, {}], now=NOW + timedelta(minutes=1))
        run_queue(state, resumed)
        assert queries[0].method == 'GET'
        assert original['operation_id'] in queries[0].full_url
        assert len(state.values[STATE_BLOB]['demo-01/APPLICATION']['pending']) == 1


@pytest.mark.parametrize('reported', [False, True])
def test_terminal_recovery_does_not_discard_recurrent_fault(reported):
    state, emails = queued_state(('RECOVERY', 'FAULT'), reported=reported), Blobs()
    send, calls = delivery(emails, [HTTPError('', 400, 'rejected', {}, None), {}])
    outcomes = run_queue(state, send)
    assert [item['kind'] for item in outcomes] == ['RECOVERY', 'FAULT']
    assert [item['disposition'] for item in outcomes] == ['FAILED', 'PENDING']
    incident = state.values[STATE_BLOB]['demo-01/APPLICATION']
    assert incident['incident_id'] == 'queued-incident'
    assert not incident['reported']
    assert [event['kind'] for event in incident['pending']] == ['FAULT']
    resumed, _ = delivery(emails, [{'status': 'Succeeded'}], now=NOW + timedelta(minutes=1))
    run_queue(state, resumed)
    assert state.values[STATE_BLOB]['demo-01/APPLICATION']['reported']
    assert len(calls) == 2


def test_failed_fault_then_healthy_recovery_and_new_incident_progress():
    class Status(HealthyStatus):
        now = NOW
        fault = True

        def get(self, name):
            receipt = super().get(name)
            receipt['sampled_at_utc'] = self.now.isoformat()
            if self.fault and name == 'demo-01.json':
                receipt['applications']['binance']['major_fault_codes'] = ['READINESS_BLOCKED']
            return receipt

    status, state, emails = Status(), Blobs(), Blobs()
    responses = [HTTPError('', 400, 'rejected', {}, None), {}, {'status': 'Succeeded'},
                 {}, {'status': 'Succeeded'}]
    send, calls = delivery(emails, responses)
    send.clock = lambda: status.now

    def tick(minutes, fault):
        status.now = NOW + timedelta(minutes=minutes)
        status.fault = fault
        return watch_once(status, state, send, now=status.now, retain_pending=True)

    assert tick(0, True)[0]['disposition'] == 'FAILED'
    first_incident = state.values[STATE_BLOB]['demo-01/APPLICATION']['incident_id']
    assert not state.values[STATE_BLOB]['demo-01/APPLICATION']['reported']
    assert not tick(1, False)
    assert tick(2, False)[0]['kind'] == 'RECOVERY'
    assert tick(3, False)[0]['delivered']
    assert state.values[STATE_BLOB]['demo-01/APPLICATION']['incident_id'] is None
    tick(4, True)
    assert state.values[STATE_BLOB]['demo-01/APPLICATION']['incident_id'] != first_incident
    assert tick(5, True)[0]['delivered']
    assert [request.method for request in calls] == ['POST', 'POST', 'GET', 'POST', 'GET']
    assert len({request.get_header('Operation-id') for request in calls if request.method == 'POST'}) == 3


def test_terminal_escalation_preserves_prior_report_and_terminal_recovery_closes():
    state, emails = queued_state(('ESCALATION', 'RECOVERY'), reported=True), Blobs()
    send, _ = delivery(emails, [HTTPError('', 400, 'rejected', {}, None), {}])
    run_queue(state, send)
    assert state.values[STATE_BLOB]['demo-01/APPLICATION']['reported']
    resumed, _ = delivery(emails, [{'status': 'Canceled'}], now=NOW + timedelta(minutes=1))
    outcomes = run_queue(state, resumed)
    assert outcomes[0]['disposition'] == 'FAILED'
    incident = state.values[STATE_BLOB]['demo-01/APPLICATION']
    assert incident['incident_id'] is None and not incident['pending']
    assert not incident['reported']


def test_conditional_claim_conflict_does_not_send():
    class Conflict(Blobs):
        def put_versioned(self, name, value, etag):
            raise HTTPError(name, 412, 'competing worker', {}, None)
    send, calls = delivery(Conflict(), [])
    assert not send(EVENT)
    assert not calls
