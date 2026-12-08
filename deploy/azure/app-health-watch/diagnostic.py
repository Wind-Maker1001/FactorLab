"""Isolated Function-identity storage acceptance probes."""

import base64
from hashlib import sha256
import json
from urllib.error import HTTPError

from factorlab.integrations.app_health import BlobStore, STATUS_CONTAINER, WATCH_CONTAINER


PACKAGE_CONTAINER = 'factorlab-health-packages'
PACKAGE_NAME = 'watcher-diagnostic-v1.zip'
PACKAGE_SHA256 = '3386057b6ebebb661e99314c7219c07e41c06ea4a37931463dd21a399bfc3870'


def token_identity(token):
    """Expose non-secret claims only; Storage validates the bearer token."""
    claims = json.loads(base64.urlsafe_b64decode(token.split('.')[1] + '==='))
    return {key: claims.get(key) for key in ('oid', 'tid', 'aud', 'appid')}


def storage_probe(store, name, method, value=None, *, condition=None):
    resource = f'{store.base_url}/{name}'
    try:
        with store._request(name, method, value, condition=condition) as response:
            result = dict(resource=resource, method=method, http_status=response.status,
                          request_id=response.headers.get('x-ms-request-id'),
                          etag=response.headers.get('ETag'))
            if method == 'GET':
                digest = sha256()
                for chunk in iter(lambda: response.read(65536), b''):
                    digest.update(chunk)
                result['sha256'] = digest.hexdigest()
            return result
    except HTTPError as error:
        return dict(resource=resource, method=method, http_status=error.code,
                    error_code=error.headers.get('x-ms-error-code'),
                    request_id=error.headers.get('x-ms-request-id'))


def run_storage_probes(account, token, test_id):
    name = f'diagnostic-{test_id}-permission.json'
    outbox = BlobStore(account, WATCH_CONTAINER, token)
    package = storage_probe(BlobStore(account, PACKAGE_CONTAINER, token), PACKAGE_NAME, 'GET')
    package['verified'] = package.get('sha256') == PACKAGE_SHA256 and package['http_status'] == 200
    payload = dict(test_id=test_id, revision=1, purpose='isolated-permission-probe')
    create = storage_probe(outbox, name, 'PUT', payload, condition={'If-None-Match': '*'})
    results = dict(package=package, outbox_create=create)
    if create['http_status'] != 201:
        return results
    read = storage_probe(outbox, name, 'GET')
    expected = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode()
    read['verified'] = read.get('sha256') == sha256(expected).hexdigest() and read['http_status'] == 200
    results['outbox_read'] = read
    if not read['verified']:
        return results
    payload['revision'] = 2
    update = storage_probe(outbox, name, 'PUT', payload, condition={'If-Match': read['etag']})
    results['outbox_update'] = update
    if update['http_status'] != 201:
        return results
    updated = storage_probe(outbox, name, 'GET')
    expected = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode()
    updated['verified'] = updated.get('sha256') == sha256(expected).hexdigest() and updated['http_status'] == 200
    results['outbox_updated_read'] = updated
    results['outbox_delete'] = storage_probe(outbox, name, 'DELETE')
    results['status_write'] = storage_probe(
        BlobStore(account, STATUS_CONTAINER, token), name, 'PUT', payload,
        condition={'If-None-Match': '*'})
    return results


def probes_verified(probes):
    denied = ('outbox_delete', 'status_write')
    return (probes['package']['verified']
            and probes.get('outbox_read', {}).get('verified', False)
            and probes.get('outbox_updated_read', {}).get('verified', False)
            and probes.get('outbox_create', {}).get('http_status') == 201
            and probes.get('outbox_update', {}).get('http_status') == 201
            and all(probes.get(name, {}).get('http_status') == 403
                    and probes[name].get('error_code') == 'AuthorizationPermissionMismatch'
                    for name in denied))
