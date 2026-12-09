"""Durable, managed-identity ACS email delivery for health transitions."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from hashlib import sha256
from http.client import HTTPException
import json
from urllib.error import HTTPError
from urllib.request import Request
from uuid import uuid4

from .app_health import direct_https, managed_identity_token
from .app_health_watch import DeliveryResult


API_VERSION = '2025-09-01'
ACS_RESOURCE = 'https://communication.azure.com'
REPEATABILITY_WINDOW = timedelta(minutes=5)
MAX_POSTS = 2
MAX_STATUS_READS = 4
MONTHLY_SEND_CAP = 120
LEDGER_BLOB = 'email/budget.json'


class EmailDelivery:
    """Return a queue disposition and retain independent audit blobs.

    Operation success is not a recipient-delivery receipt. Concurrent workers use
    conditional Blob writes before each external operation; uncertain sends never
    acquire a new request identity automatically.
    """

    def __init__(self, blobs, endpoint, sender, recipient, *,
                 token=managed_identity_token, open_url=direct_https, clock=None):
        self.blobs = blobs
        self.endpoint = endpoint.rstrip('/')
        self.sender = sender
        self.recipient = recipient
        self.token = token
        self.open_url = open_url
        self.clock = clock or (lambda: datetime.now(UTC))

    def _request(self, method, operation_id, *, record=None, token=None):
        path = '/emails:send' if method == 'POST' else f'/emails/operations/{operation_id}'
        headers = {'Authorization': f'Bearer {self.token(ACS_RESOURCE) if token is None else token}'}
        data = None
        if record is not None:
            headers.update({
                'Content-Type': 'application/json',
                'Operation-Id': operation_id,
                'Repeatability-Request-Id': record['request_id'],
                'Repeatability-First-Sent': record['first_sent'],
            })
            data = record['request_body'].encode('utf-8')
        request = Request(f'{self.endpoint}{path}?api-version={API_VERSION}',
                          data=data, headers=headers, method=method)
        with self.open_url(request, timeout=10) as response:
            body = response.read()
            return json.loads(body) if body else {}

    def _reserve(self, now, method):
        ledger, etag = self.blobs.get_versioned(LEDGER_BLOB)
        month = now.strftime('%Y-%m')
        if ledger is None:
            ledger = {'month': month, 'send_count': 0, 'POST': [], 'GET': []}
        if ledger['month'] != month:
            ledger.update(month=month, send_count=0)
        cutoff = now - timedelta(hours=1)
        times = [value for value in ledger[method] if datetime.fromisoformat(value) > cutoff]
        minute = [value for value in times if datetime.fromisoformat(value) > now - timedelta(minutes=1)]
        hour_limit, minute_limit = (10, 5) if method == 'POST' else (20, 10)
        if method == 'POST' and ledger['send_count'] >= MONTHLY_SEND_CAP:
            return datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=UTC)
        if len(times) >= hour_limit or len(minute) >= minute_limit:
            return now + timedelta(hours=1)
        ledger[method] = times + [now.isoformat()]
        if method == 'POST':
            ledger['send_count'] += 1
        self.blobs.put_versioned(LEDGER_BLOB, ledger, etag)
        return None

    def __call__(self, event):
        try:
            return self._deliver(event)
        except HTTPError as error:
            if error.code == 412:
                # A competing invocation owns the conditional claim.
                return DeliveryResult.PENDING
            raise

    def _deliver(self, event):
        now = self.clock()
        key = f"{event['incident_id']}/{event['kind']}/{event['revision']}"
        name = f'email/{sha256(key.encode()).hexdigest()}.json'
        record, etag = self.blobs.get_versioned(name)
        if record is None:
            body = json.dumps({
                'senderAddress': self.sender,
                'recipients': {'to': [{'address': self.recipient}]},
                'content': {
                    'subject': f"FactorLab {event['kind']} {event['node']} {event['channel']}",
                    'plainText': json.dumps(event, sort_keys=True, ensure_ascii=True),
                },
            }, separators=(',', ':'), ensure_ascii=True)
            record = dict(transition_key=key, event=event.copy(), request_body=body,
                          operation_id=str(uuid4()), request_id=str(uuid4()),
                          first_sent=None, state='PENDING', post_attempts=0,
                          status_reads=0, next_attempt_at=now.isoformat(),
                          provider_accepted=False, operation_succeeded=False,
                          delivery_confirmed=False)
            etag = self.blobs.put_versioned(name, record, None)
        if record['operation_succeeded'] or record['state'] in ('DELIVERY_UNKNOWN', 'FAILED'):
            return self._outcome(record)
        if now < datetime.fromisoformat(record['next_attempt_at']):
            return DeliveryResult.PENDING

        def persist():
            nonlocal etag
            etag = self.blobs.put_versioned(name, record, etag)

        # A persisted SENDING claim may have reached ACS even without a response.
        method = 'POST' if record['first_sent'] is None else 'GET'
        if method == 'GET' and record['status_reads'] >= MAX_STATUS_READS:
            record['state'] = 'DELIVERY_UNKNOWN'
            persist()
            return self._outcome(record)
        retry_at = self._reserve(now, method)
        if retry_at is not None:
            record['next_attempt_at'] = retry_at.isoformat()
            persist()
            return self._outcome(record)
        if method == 'POST':
            record.update(first_sent=format_datetime(now, usegmt=True),
                          first_sent_utc=now.isoformat(), state='SENDING')
            record['post_attempts'] += 1
        else:
            record['status_reads'] += 1
        record['next_attempt_at'] = (now + timedelta(minutes=1)).isoformat()
        persist()
        try:
            result = self._request(method, record['operation_id'],
                                   record=record if method == 'POST' else None)
        except HTTPError as error:
            record['last_http_status'] = error.code
            if method == 'GET' and error.code == 404:
                first = datetime.fromisoformat(record['first_sent_utc'])
                if now - first >= REPEATABILITY_WINDOW or record['post_attempts'] >= MAX_POSTS:
                    record['state'] = 'DELIVERY_UNKNOWN'
                elif self._reserve(now, 'POST') is None:
                    record['post_attempts'] += 1
                    record['state'] = 'SENDING'
                    persist()
                    return self._repeat(name, record, etag)
            elif error.code in (408, 409, 429) or error.code >= 500:
                record['state'] = 'SENDING' if method == 'POST' else record['state']
                record['next_attempt_at'] = (now + timedelta(hours=1)).isoformat()
            elif method == 'GET':
                record['state'] = 'DELIVERY_UNKNOWN'
            else:
                record['state'] = 'FAILED'
            persist()
            return self._outcome(record)
        except (OSError, HTTPException):
            record['last_error'] = 'TRANSPORT_UNCERTAIN'
            persist()
            return self._outcome(record)
        return self._result(name, record, etag, method, result)

    def _repeat(self, name, record, etag):
        token = self.token(ACS_RESOURCE)
        if self.clock() - datetime.fromisoformat(record['first_sent_utc']) >= REPEATABILITY_WINDOW:
            record['state'] = 'DELIVERY_UNKNOWN'
            self.blobs.put_versioned(name, record, etag)
            return self._outcome(record)
        try:
            result = self._request('POST', record['operation_id'], record=record, token=token)
        except HTTPError as error:
            record['last_http_status'] = error.code
            if error.code == 412:
                record['state'] = 'DELIVERY_UNKNOWN'
            elif error.code not in (408, 409, 429) and error.code < 500:
                record['state'] = 'FAILED'
        except (OSError, HTTPException):
            record['last_error'] = 'TRANSPORT_UNCERTAIN'
        else:
            return self._result(name, record, etag, 'POST', result)
        self.blobs.put_versioned(name, record, etag)
        return self._outcome(record)

    def _result(self, name, record, etag, method, result):
        if method == 'POST':
            record.update(provider_accepted=True, state='PROVIDER_ACCEPTED')
        else:
            record['provider_status'] = result['status']
            if result['status'] == 'Succeeded':
                record.update(provider_accepted=True, operation_succeeded=True,
                              state='SEND_OPERATION_SUCCEEDED')
            elif result['status'] in ('Failed', 'Canceled'):
                record['state'] = 'FAILED'
        self.blobs.put_versioned(name, record, etag)
        return self._outcome(record)

    @staticmethod
    def _outcome(record):
        if record['operation_succeeded']:
            return DeliveryResult.SEND_OPERATION_SUCCEEDED
        if record['state'] in ('FAILED', 'DELIVERY_UNKNOWN'):
            return DeliveryResult(record['state'])
        return DeliveryResult.PENDING
