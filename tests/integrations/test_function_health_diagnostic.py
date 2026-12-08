import base64
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
from pathlib import Path
from urllib.error import HTTPError
from email.message import Message

import pytest


PATH = Path(__file__).parents[2] / 'deploy/azure/app-health-watch/diagnostic.py'
spec = spec_from_file_location('health_diagnostic', PATH)
diagnostic = module_from_spec(spec)
spec.loader.exec_module(diagnostic)


class Response(BytesIO):
    status = 201

    def __init__(self, body=b'', *, status=201, etag='revision'):
        super().__init__(body)
        self.status = status
        self.headers = {'ETag': etag, 'x-ms-request-id': 'storage-request'}


def test_identity_receipt_does_not_expose_token():
    claims = dict(oid='function-object', tid='tenant', aud='https://storage.azure.com/', secret='excluded')
    token = 'header.' + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode() + '.signature'
    result = diagnostic.token_identity(token)
    assert result == dict(oid='function-object', tid='tenant', aud='https://storage.azure.com/', appid=None)
    assert token not in json.dumps(result)


def test_probes_are_isolated_conditional_and_require_exact_denials(monkeypatch):
    calls = []
    objects = {}

    class Store:
        def __init__(self, account, container, token):
            self.base_url = f'https://{account}.blob.core.windows.net/{container}'
            self.container = container

        def _request(self, name, method, value=None, *, condition=None):
            calls.append((self.container, name, method, condition))
            if self.container == diagnostic.PACKAGE_CONTAINER:
                return Response(b'package', status=200)
            if method == 'DELETE' or self.container == diagnostic.STATUS_CONTAINER:
                headers = Message()
                headers['x-ms-error-code'] = 'AuthorizationPermissionMismatch'
                headers['x-ms-request-id'] = 'denial-request'
                raise HTTPError(self.base_url, 403, 'Forbidden', headers, None)
            if method == 'PUT':
                objects[name] = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
                return Response()
            return Response(objects[name], status=200)

    monkeypatch.setattr(diagnostic, 'BlobStore', Store)
    monkeypatch.setattr(diagnostic, 'PACKAGE_SHA256', sha256(b'package').hexdigest())
    result = diagnostic.run_storage_probes('account', 'not-logged', 'unique-test')
    assert diagnostic.probes_verified(result)
    assert all(name == 'diagnostic-unique-test-permission.json'
               for container, name, _, _ in calls if container != diagnostic.PACKAGE_CONTAINER)
    assert not any(name in ('watch.json', 'demo-01.json', 'arm-01.json') for _, name, _, _ in calls)
    assert calls[1][3] == {'If-None-Match': '*'}
    assert calls[3][3] == {'If-Match': 'revision'}
    result['outbox_delete']['error_code'] = 'AuthenticationFailed'
    assert not diagnostic.probes_verified(result)


@pytest.mark.parametrize('status', [403, 409, 412, 500])
def test_failed_create_does_not_attempt_delete_or_update(monkeypatch, status):
    calls = []

    def probe(store, name, method, value=None, *, condition=None):
        calls.append((name, method))
        if method == 'GET':
            return dict(http_status=200, sha256=diagnostic.PACKAGE_SHA256)
        return dict(http_status=status)

    monkeypatch.setattr(diagnostic, 'storage_probe', probe)
    result = diagnostic.run_storage_probes('account', 'token', 'unique-test')
    assert len(calls) == 2
    assert not diagnostic.probes_verified(result)
