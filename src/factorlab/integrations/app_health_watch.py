"""Watch the two published health blobs from outside the FactorLab VMs."""

from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from enum import Enum
from http.client import HTTPException
from types import MappingProxyType
from uuid import uuid4

from .app_health import UNITS, VALID_FOR_SECONDS


EVENT_TTL = timedelta(minutes=10)
STATE_BLOB = 'watch.json'
DEFAULT_EXPECTED_ROLES = MappingProxyType({'demo-01': 'PRIMARY', 'arm-01': 'STANDBY'})
MAJOR_CODES = frozenset({
    'HEARTBEAT_MISSING', 'HEARTBEAT_NOT_CURRENT', 'HEALTH_RECEIPT_UNREADABLE',
    'MARKET_STALE', 'MARKET_STREAM_UNAVAILABLE', 'PROTECTION_STOP', 'READINESS_BLOCKED',
    'RECONCILIATION_UNCONFIRMED', 'RECONCILE_REQUIRED', 'RISK_BLOCKED', 'SERVICE_UNAVAILABLE',
    'STANDBY_STATE_UNEXPECTED', 'TRADE_STREAM_UNAVAILABLE',
})


class DeliveryResult(Enum):
    """Queue disposition, independent of recipient-delivery confirmation."""

    PENDING = 'PENDING'
    SEND_OPERATION_SUCCEEDED = 'SEND_OPERATION_SUCCEEDED'
    FAILED = 'FAILED'
    DELIVERY_UNKNOWN = 'DELIVERY_UNKNOWN'

    def __bool__(self):
        return self is DeliveryResult.SEND_OPERATION_SUCCEEDED


def observations(node, receipt, now, *, expected_roles=DEFAULT_EXPECTED_ROLES):
    """Return freshness and application fault codes; expired data has no app verdict."""
    if receipt is None:
        return None, ['STATUS_MISSING'], None
    expected_role = expected_roles[node]
    try:
        sampled_at = datetime.fromisoformat(receipt['sampled_at_utc'])
        age = (now - sampled_at).total_seconds()
        if (receipt['schema_version'] != 1 or receipt['node'] != node
                or receipt['valid_for_seconds'] != VALID_FOR_SECONDS
                or sampled_at.utcoffset() != timedelta(0) or age < -30):
            return None, ['STATUS_INVALID'], None
        if receipt['role'] != expected_role:
            return None, ['STATUS_ROLE_MISMATCH'], None
        if age >= VALID_FOR_SECONDS:
            return sampled_at, ['STATUS_EXPIRED'], None
        faults = []
        for app in UNITS:
            codes = receipt['applications'][app]['major_fault_codes']
            if not isinstance(codes, list) or any(code not in MAJOR_CODES for code in codes):
                return None, ['STATUS_INVALID'], None
            faults.extend(f'{app.upper()}_{code}' for code in codes)
    except (KeyError, TypeError, ValueError):
        return None, ['STATUS_INVALID'], None
    return sampled_at, [], sorted(set(faults))


def renew_delivery(event, now):
    event.update(event_id=str(uuid4()), created_at_utc=now.isoformat(),
                 expires_at_utc=(now + EVENT_TTL).isoformat())


def enqueue(incident, node, channel, kind, codes, sampled_at, now):
    event = dict(
        schema_version=1, source='factorlab-app-health', incident_id=incident['incident_id'],
        revision=incident['revision'],
        node=node, channel=channel, kind=kind, fault_codes=codes,
        status_blob=f'{node}.json',
        sampled_at_utc=None if sampled_at is None else sampled_at.isoformat(),
    )
    if channel == 'PUBLICATION' and kind == 'FAULT':
        event['application_health'] = 'UNKNOWN'
    renew_delivery(event, now)
    incident['pending'].append(event)


def close_incident(incident):
    incident.update(incident_id=None, reported=False, healthy_samples=0, seen_codes=[], revision=0)


def observe_incident(incident, node, channel, codes, sampled_at, now, *, retain_pending=False):
    """Apply new evidence and indicate whether the pending events can be sent."""
    if codes is None:
        incident['healthy_samples'] = 0
        return False

    pending = incident['pending']
    recovering = (bool(pending) and pending[-1]['kind'] == 'RECOVERY') if retain_pending else any(
        event['kind'] == 'RECOVERY' for event in pending)

    if channel == 'APPLICATION' or not codes:
        last = incident['last_sampled_at']
        if last is not None:
            last_sampled_at = datetime.fromisoformat(last)
            if sampled_at < last_sampled_at:
                return False
            if sampled_at == last_sampled_at:
                if recovering:
                    return not codes and incident['healthy_samples'] == 2
                return bool(codes)
        incident['last_sampled_at'] = sampled_at.isoformat()

    if codes:
        incident['healthy_samples'] = 0
        if recovering and retain_pending:
            incident['revision'] += 1
            incident['seen_codes'] = codes
            enqueue(incident, node, channel, 'FAULT', codes, sampled_at, now)
            return True
        if recovering:
            pending[:] = [event for event in pending if event['kind'] != 'RECOVERY']
        if incident['incident_id'] is None:
            incident['incident_id'] = str(uuid4())
            incident['seen_codes'] = codes
            enqueue(incident, node, channel, 'FAULT', codes, sampled_at, now)
        elif channel == 'APPLICATION' and set(codes).difference(incident['seen_codes']):
            incident['seen_codes'] = sorted(set(incident['seen_codes']).union(codes))
            incident['revision'] += 1
            enqueue(incident, node, channel, 'ESCALATION', codes, sampled_at, now)
        return True

    if incident['incident_id'] is None:
        return False
    if incident['healthy_samples'] == 0:
        incident['healthy_samples'] = 1
        return False

    incident['healthy_samples'] = 2
    if not recovering:
        incident['revision'] += 1
        enqueue(incident, node, channel, 'RECOVERY', codes, sampled_at, now)
    return True


def watch_once(status_blobs, state_blobs, deliver, *, now=None,
               expected_roles=DEFAULT_EXPECTED_ROLES, retain_pending=False):
    """Persist the outbox before delivery and acknowledge each accepted event."""
    if (not isinstance(expected_roles, Mapping) or expected_roles.keys() != DEFAULT_EXPECTED_ROLES.keys()
            or any(role not in ('PRIMARY', 'STANDBY') for role in expected_roles.values())):
        raise ValueError('expected roles must assign PRIMARY or STANDBY to demo-01 and arm-01')
    if now is None:
        now = datetime.now(UTC)
    state, etag = state_blobs.get_versioned(STATE_BLOB)
    if state is None:
        state = {}
    previous = deepcopy(state)

    def persist():
        nonlocal etag
        etag = state_blobs.put_versioned(STATE_BLOB, state, etag)
    ready = []
    for node in expected_roles:
        try:
            receipt = status_blobs.get(f'{node}.json')
        except (OSError, HTTPException):
            sampled_at, publication_codes, application_codes = None, ['STATUS_READ_UNAVAILABLE'], None
        except ValueError:
            sampled_at, publication_codes, application_codes = None, ['STATUS_INVALID'], None
        else:
            sampled_at, publication_codes, application_codes = observations(
                node, receipt, now, expected_roles=expected_roles,
            )
        for channel, codes in (('PUBLICATION', publication_codes), ('APPLICATION', application_codes)):
            key = f'{node}/{channel}'
            incident = state.setdefault(key, dict(
                reported=False, incident_id=None, pending=[], healthy_samples=0,
                last_sampled_at=None, seen_codes=[], revision=0,
            ))
            observed_ready = observe_incident(incident, node, channel, codes, sampled_at, now,
                                              retain_pending=retain_pending)
            if observed_ready or (retain_pending and incident['pending']):
                ready.append(incident)

    if state != previous:
        persist()

    outcomes = []
    for incident in ready:
        pending = incident['pending']
        while pending:
            event = pending[0]
            if event['kind'] == 'RECOVERY' and not incident['reported'] and not retain_pending:
                pending.clear()
                close_incident(incident)
                persist()
                break
            if not retain_pending and now >= datetime.fromisoformat(event['expires_at_utc']):
                recovery_confirmed = (incident['healthy_samples'] == 2
                                      and any(item['kind'] == 'RECOVERY' for item in pending))
                if event['kind'] != 'RECOVERY' and recovery_confirmed:
                    pending.pop(0)
                    persist()
                    continue
                renew_delivery(event, now)
                persist()
            result = deliver(event)
            delivered = bool(result)
            terminal = isinstance(result, DeliveryResult) and result is not DeliveryResult.PENDING
            outcomes.append(dict(event_id=event['event_id'], node=event['node'],
                                 kind=event['kind'], channel=event['channel'], delivered=delivered,
                                 disposition=result.value if isinstance(result, DeliveryResult) else (
                                     'SEND_OPERATION_SUCCEEDED' if delivered else 'PENDING')))
            if not delivered and not terminal:
                break
            pending.pop(0)
            if event['kind'] == 'RECOVERY':
                if retain_pending and pending:
                    incident['reported'] = False
                else:
                    close_incident(incident)
            elif delivered:
                incident['reported'] = True
            persist()
    return outcomes
