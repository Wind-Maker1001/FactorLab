"""Watch the two published health blobs from outside the FactorLab VMs."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from .app_health import NODES, UNITS, VALID_FOR_SECONDS


EVENT_TTL = timedelta(minutes=10)
STATE_BLOB = 'watch.json'
MAJOR_CODES = frozenset({
    'HEARTBEAT_MISSING', 'HEARTBEAT_NOT_CURRENT', 'HEALTH_RECEIPT_UNREADABLE',
    'MARKET_STALE', 'MARKET_STREAM_UNAVAILABLE', 'READINESS_BLOCKED',
    'RECONCILIATION_UNCONFIRMED', 'RISK_BLOCKED', 'SERVICE_UNAVAILABLE',
    'STANDBY_STATE_UNEXPECTED', 'TRADE_STREAM_UNAVAILABLE',
})


def observations(node, receipt, now):
    """Return freshness and application fault codes; expired data has no app verdict."""
    if receipt is None:
        return None, ['STATUS_MISSING'], None
    try:
        sampled_at = datetime.fromisoformat(receipt['sampled_at_utc'])
        age = (now - sampled_at).total_seconds()
        if (receipt['schema_version'] != 1 or receipt['node'] != node
                or receipt['valid_for_seconds'] != VALID_FOR_SECONDS
                or receipt['role'] not in ('PRIMARY', 'STANDBY')
                or sampled_at.utcoffset() != timedelta(0) or age < -30):
            return None, ['STATUS_INVALID'], None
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


def next_event(incident, node, channel, codes, sampled_at, now):
    """Keep a pending transition until acknowledged, obsolete, or expired."""
    if codes is None:
        incident['first_healthy_at'] = None
        return None

    firing = bool(codes)
    if firing or not incident['reported']:
        incident['first_healthy_at'] = None
    if firing == incident['reported']:
        incident['pending'] = None
        if not firing:
            incident['incident_id'] = None
        return None

    if not firing:
        first = incident['first_healthy_at']
        if first is None or sampled_at < datetime.fromisoformat(first):
            incident['first_healthy_at'] = sampled_at.isoformat()
            return None
        if sampled_at == datetime.fromisoformat(first):
            return None

    pending = incident['pending']
    kind = 'FAULT' if firing else 'RECOVERY'
    if (pending is not None and pending['kind'] == kind
            and now < datetime.fromisoformat(pending['expires_at_utc'])):
        return pending
    if incident['incident_id'] is None:
        incident['incident_id'] = str(uuid4())
    incident['pending'] = pending = dict(
        schema_version=1, source='factorlab-app-health', event_id=str(uuid4()),
        incident_id=incident['incident_id'],
        node=node, channel=channel, kind=kind, fault_codes=codes,
        status_blob=f'{node}.json',
        sampled_at_utc=None if sampled_at is None else sampled_at.isoformat(),
        created_at_utc=now.isoformat(), expires_at_utc=(now + EVENT_TTL).isoformat(),
    )
    return pending


def watch_once(status_blobs, state_blobs, deliver, *, now=None):
    """Persist the outbox before delivery and acknowledge each accepted event."""
    if now is None:
        now = datetime.now(UTC)
    state = state_blobs.get(STATE_BLOB)
    if state is None:
        state = {}
    previous = deepcopy(state)
    pending = []
    for node in NODES:
        try:
            receipt = status_blobs.get(f'{node}.json')
        except ValueError:
            receipt = {}
        sampled_at, publication_codes, application_codes = observations(node, receipt, now)
        for channel, codes in (('PUBLICATION', publication_codes), ('APPLICATION', application_codes)):
            key = f'{node}/{channel}'
            incident = state.setdefault(key, dict(reported=False, incident_id=None,
                                                  pending=None, first_healthy_at=None))
            event = next_event(incident, node, channel, codes, sampled_at, now)
            if event is not None:
                pending.append((incident, event))

    if state != previous:
        state_blobs.put(STATE_BLOB, state)

    outcomes = []
    for incident, event in pending:
        delivered = deliver(event)
        outcomes.append(dict(event_id=event['event_id'], node=event['node'],
                             kind=event['kind'], channel=event['channel'], delivered=delivered))
        if delivered:
            firing = event['kind'] == 'FAULT'
            if not firing:
                incident['incident_id'] = None
            incident.update(reported=firing, pending=None, first_healthy_at=None)
            state_blobs.put(STATE_BLOB, state)
    return outcomes
