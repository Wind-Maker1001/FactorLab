"""Isolated notification fixtures using the real durable watcher and ACS adapter."""

from hashlib import sha256

from factorlab.integrations.app_health import UNITS, VALID_FOR_SECONDS
from factorlab.integrations.app_health_email import EmailDelivery
from factorlab.integrations.app_health_watch import DEFAULT_EXPECTED_ROLES, watch_once


class IsolatedOutbox:
    def __init__(self, blobs, test_id):
        self.blobs = blobs
        self.prefix = f'email-acceptance/{test_id}/'

    def get_versioned(self, name):
        return self.blobs.get_versioned(self.prefix + name)

    def put_versioned(self, name, value, etag):
        return self.blobs.put_versioned(self.prefix + name, value, etag)


class FixtureStatus:
    def __init__(self, now, fault):
        self.now = now
        self.fault = fault

    def get(self, name):
        node = name.removesuffix('.json')
        applications = {unit: {'major_fault_codes': []} for unit in UNITS}
        if self.fault and node == 'demo-01':
            applications['binance']['major_fault_codes'] = ['READINESS_BLOCKED']
        return dict(schema_version=1, node=node, role=DEFAULT_EXPECTED_ROLES[node],
                    valid_for_seconds=VALID_FOR_SECONDS, sampled_at_utc=self.now.isoformat(),
                    applications=applications)


def run_acceptance(blobs, test_id, stage, now, endpoint, sender, recipient):
    isolated = IsolatedOutbox(blobs, test_id)
    # The quota/budget ledger is global even for isolated fixture events.
    class AuditStore:
        def get_versioned(self, name):
            return (blobs if name == 'email/budget.json' else isolated).get_versioned(name)

        def put_versioned(self, name, value, etag):
            return (blobs if name == 'email/budget.json' else isolated).put_versioned(name, value, etag)

    audit_store = AuditStore()
    send = EmailDelivery(audit_store, endpoint, sender, recipient)
    audit = []

    def deliver(event):
        accepted = send(event)
        key = f"{event['incident_id']}/{event['kind']}/{event['revision']}"
        name = f'email/{sha256(key.encode()).hexdigest()}.json'
        record, _ = audit_store.get_versioned(name)
        audit.append({key: record[key] for key in (
            'transition_key', 'operation_id', 'request_id', 'first_sent', 'state',
            'post_attempts', 'status_reads', 'provider_accepted', 'operation_succeeded',
            'delivery_confirmed',
        )} | {'last_http_status': record.get('last_http_status')})
        return accepted

    outcomes = watch_once(FixtureStatus(now, stage == 'fault'), isolated, deliver,
                          now=now, retain_pending=True)
    return dict(test_id=test_id, stage=stage, events=outcomes, send_audit=audit,
                production_status_modified=False, production_outbox_modified=False)
