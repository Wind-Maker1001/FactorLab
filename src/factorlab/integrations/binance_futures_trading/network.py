"""Fixed-host Demo network boundary requiring a process-local capability."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import time
import re
from typing import Callable
from urllib.parse import parse_qs
from urllib.request import build_opener

from .protocol import Environment, SafetyBlocked, SignedRequest, READ_PATHS, WRITE_PATHS, credential_account_id, _request_http, ReadTransportError, transport_failure_category
from factorlab.integrations.binance.client import Response
from factorlab.trading.contracts import utc


class DemoWriteRefused(SafetyBlocked):
    """The durable guard refused admission before the transport attempted HTTP."""


@dataclass(frozen=True, kw_only=True)
class DemoExecutionPlan:
    account_id: str
    order_types: frozenset[str]
    max_quantity: Decimal
    max_notional: Decimal
    max_orders: int
    max_open_orders: int
    max_seconds: int
    max_loss: Decimal
    max_margin: Decimal
    expires_at: datetime
    client_id_prefix: str
    cleanup: str
    recovery: str
    environment: Environment = Environment.DEMO
    symbol: str = 'NVDAUSDT'
    quote_policy: 'BoundedQuotePolicy | None' = None

    def __post_init__(self):
        import re
        if self.quote_policy is not None:
            from .bounded_quote import BoundedQuotePolicy
            if type(self.quote_policy) is not BoundedQuotePolicy:
                raise ValueError('validated bounded quote policy required')
            policy = self.quote_policy
            if self.max_orders != 1 or self.max_open_orders != 1:
                raise ValueError('bounded execution requires one order and one open order')
            if (self.order_types != frozenset({'LIMIT'}) or policy.account_id != self.account_id or policy.symbol != self.symbol
                    or policy.quantity > self.max_quantity or policy.max_notional > self.max_notional
                    or policy.max_funds > self.max_margin or policy.expires_at > self.expires_at
                    or not policy.client_order_id.startswith(self.client_id_prefix)):
                raise ValueError('bounded quote exceeds execution plan')
        utc(self.expires_at)
        if self.environment is not Environment.DEMO or not re.fullmatch(r'[A-Z0-9]{2,30}USDT', self.symbol):
            raise ValueError('Demo USDT symbol plan required')
        if not self.account_id.startswith('DEMO:FactorLab-Demo:'):
            raise ValueError('Demo credential-bound account required')
        if type(self.order_types) is not frozenset or not self.order_types or not self.order_types <= {'MARKET', 'LIMIT'}:
            raise ValueError('explicit MARKET/LIMIT order types required')
        for value in (self.max_quantity, self.max_notional, self.max_loss, self.max_margin):
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise ValueError('positive Decimal limits required')
        for value in (self.max_orders, self.max_open_orders, self.max_seconds):
            if type(value) is not int or value <= 0:
                raise ValueError('positive integer limits required')
        if self.max_open_orders > self.max_orders:
            raise ValueError('open-order bound exceeds total-order bound')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,20}', self.client_id_prefix):
            raise ValueError('explicit unique client ID prefix required')
        if self.cleanup != 'CANCEL_KNOWN_THEN_STOP' or self.recovery != 'GET_RECONCILE_NO_RESUBMIT':
            raise ValueError('explicit cleanup and recovery policy required')

    def to_json(self):
        from .bounded_quote import canonical_json
        return canonical_json(self)

    @classmethod
    def from_json(cls, text):
        import json
        from .bounded_quote import BoundedQuotePolicy
        values = json.loads(text)
        values['environment'] = Environment(tuple(values['environment']))
        values['order_types'] = frozenset(values['order_types'])
        for key in ('max_quantity', 'max_notional', 'max_loss', 'max_margin'):
            values[key] = Decimal(values[key])
        values['expires_at'] = datetime.fromisoformat(values['expires_at'])
        if values['quote_policy'] is not None:
            values['quote_policy'] = BoundedQuotePolicy.from_json(json.dumps(values['quote_policy']))
        return cls(**values)

    @property
    def digest(self):
        import hashlib
        return hashlib.sha256(self.to_json().encode()).hexdigest()


class DemoNetworkAuthorization:
    """Process-local capability constructed from a validated execution plan.

    Persistent runtimes mint fresh capabilities after account reconciliation;
    capabilities themselves are never serialized or revived after revocation.
    """
    def __init__(self, plan, *, cancellation_ids=()):
        self.cancellation_ids = frozenset(cancellation_ids)
        if type(plan) is not DemoExecutionPlan:
            raise ValueError('validated execution plan required')
        self._plan = plan
        self.started = time.monotonic()
        self.revoked = False

    @property
    def plan(self):
        return self._plan

    def __reduce__(self):
        raise TypeError('network authorization cannot be serialized')

    def active(self):
        return (not self.revoked and datetime.now(timezone.utc) < self.plan.expires_at
                and time.monotonic() - self.started < self.plan.max_seconds)

    def revoke(self):
        self.revoked = True


@dataclass(frozen=True, kw_only=True)
class DemoNetworkTransport:
    authorization: DemoNetworkAuthorization | None = field(default=None, repr=False)
    write_guard: Callable[[str, dict, DemoExecutionPlan], None] | None = field(
        default=None, repr=False, compare=False)
    observe_response: Callable[[SignedRequest, Response | None], None] | None = field(
        default=None, repr=False, compare=False)
    authorizations: dict = field(default_factory=dict, repr=False, compare=False)
    environment: Environment = field(default=Environment.DEMO, init=False)
    _admission: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self):
        if self.authorization is not None and type(self.authorization) is not DemoNetworkAuthorization:
            raise SafetyBlocked('independent Demo network authorization required')

    @property
    def host(self):
        return 'https://demo-fapi.binance.com'

    def authorization_for(self, symbol, client_id):
        key = client_id if client_id is not None else ('configuration', symbol)
        authorization = self.authorizations.get(key, self.authorization)
        if (type(authorization) is not DemoNetworkAuthorization
                or authorization.plan.symbol != symbol or not authorization.active()):
            raise SafetyBlocked('active symbol-bound Demo authorization required')
        return authorization

    def permitted(self):
        return ((type(self.authorization) is DemoNetworkAuthorization and self.authorization.active())
                or any(type(a) is DemoNetworkAuthorization and a.active() for a in self.authorizations.values()))

    def __call__(self, request, timeout):
        if request.environment is not Environment.DEMO:
            raise SafetyBlocked('Demo network environment mismatch')
        if request.headers:
            key = request.headers.get('X-MBX-APIKEY', '')
            if self.authorization is not None:
                expected = credential_account_id(Environment.DEMO, key)
                if expected != self.authorization.plan.account_id:
                    raise SafetyBlocked('Demo credential account mismatch')
        if request.method == 'GET':
            if request.path == '/fapi/v1/order':
                params = parse_qs(request.query)
                client_ids = params.get('origClientOrderId', [])
                exchange_ids = params.get('orderId', [])
                valid_identity = (len(client_ids) == 1 and bool(client_ids[0]) and not exchange_ids
                    or len(exchange_ids) == 1 and not client_ids
                    and re.fullmatch(r'[1-9][0-9]*', exchange_ids[0]))
                if (len(params.get('symbol', [])) != 1
                        or not re.fullmatch(r'[A-Z0-9]{2,30}USDT', params['symbol'][0])
                        or not valid_identity):
                    raise SafetyBlocked('recovery requires Demo symbol and one original order identity')
            if request.path not in READ_PATHS:
                raise SafetyBlocked('read endpoint not allowlisted')
        else:
            admission = self._admission.pop('request', None)
            if not self.permitted() or (request.method, request.path) not in WRITE_PATHS:
                raise SafetyBlocked('Demo network writes disabled')
            if admission is None:
                raise SafetyBlocked('shared risk and durable order admission required')
            method, params, account_id = admission
            client_id = params.get('newClientOrderId', params.get('origClientOrderId'))
            authorization = self.authorization_for(params['symbol'], client_id)
            if credential_account_id(Environment.DEMO, request.headers.get('X-MBX-APIKEY', '')) != authorization.plan.account_id:
                raise SafetyBlocked('Demo credential account mismatch')
            actual = parse_qs(request.query, keep_blank_values=True, strict_parsing=True)
            for key in ('timestamp', 'recvWindow', 'signature'):
                if len(actual.pop(key, ())) != 1:
                    raise SafetyBlocked('signed request required')
            if (method != request.method or account_id != authorization.plan.account_id
                    or actual != {k: [str(v)] for k, v in params.items()}):
                raise SafetyBlocked('approved order request mismatch')
            policy = authorization.plan.quote_policy
            if policy is not None:
                if policy.expires_at <= datetime.now(timezone.utc):
                    raise SafetyBlocked('bounded policy expired at dispatch')
                identity_key = 'newClientOrderId' if request.method == 'POST' else 'origClientOrderId'
                if actual.get(identity_key) != [policy.client_order_id]:
                    raise SafetyBlocked('bounded exact dispatch identity mismatch')
            if request.method == 'POST' and policy is not None:
                guard = self._admission.pop('bounded_guard', None)
                if guard is None:
                    raise SafetyBlocked('bounded dispatch observation required')
                guard()
                if not self.permitted():
                    raise SafetyBlocked('Demo authorization expired at dispatch')
            if self.write_guard is not None:
                try:
                    self.write_guard(method, dict(params), authorization.plan)
                except SafetyBlocked as error:
                    raise DemoWriteRefused(str(error)) from None
                if not self.permitted():
                    raise DemoWriteRefused('Demo authorization expired at dispatch')
        response = None
        try:
            response = _request_http(self.host, request, timeout, opener=build_opener)
        except OSError as error:
            raise ReadTransportError(transport_failure_category(error)) from None
        finally:
            if self.observe_response is not None:
                self.observe_response(request, response)
        return response


def demo_network_permitted(client):
    return (type(client.transport) is DemoNetworkTransport and client.environment is Environment.DEMO
            and client.credentials is not None and client.credentials.environment is Environment.DEMO
            and client.transport.permitted())
