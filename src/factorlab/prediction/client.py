"""Bounded, credential-free GET access to official public data hosts."""
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urlencode

from factorlab.data.evidence import archive_bytes, json_bytes, utc_now
from factorlab.integrations.binance.client import urllib_transport, powershell_transport
from .schema import Source

HOSTS = {
    'gamma': 'https://gamma-api.polymarket.com',
    'clob': 'https://clob.polymarket.com',
    'data': 'https://data-api.polymarket.com',
    'kalshi': 'https://api.elections.kalshi.com/trade-api/v2',
    'poly_docs': 'https://docs.polymarket.com',
    'kalshi_docs': 'https://docs.kalshi.com',
}


class AccessError(RuntimeError):
    def __init__(self, status, url, receipt):
        self.status, self.url, self.receipt = status, url, receipt
        super().__init__(f'public GET {status}: {url}')


class Client:
    def __init__(self, root, *, transport=urllib_transport, timeout=20, max_requests=1000):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.transport, self.timeout = transport, timeout
        self.max_requests, self.requests = max_requests, 0

    def get(self, host, path, params=None, *, text=False):
        if not path.startswith('/') or '?' in path or '#' in path:
            raise ValueError('endpoint path must be absolute and exclude query/fragment')
        if self.requests >= self.max_requests:
            raise RuntimeError('HTTP request budget exhausted')
        url = HOSTS[host] + path
        if params:
            url += '?' + urlencode(sorted((k, v) for k, v in params.items() if v is not None))
        self.requests += 1
        started = time.monotonic()
        platform = 'kalshi' if host.startswith('kalshi') else 'polymarket'
        try:
            response = self.transport(url, self.timeout)
        except OSError as exc:
            receipt = {'url': url, 'status': 'NETWORK_ERROR', 'received_at': utc_now(),
                       'error': str(exc), 'elapsed_seconds': time.monotonic() - started}
            self._receipt(receipt)
            raise AccessError('NETWORK_ERROR', url, receipt) from exc
        received = utc_now()
        artifact = archive_bytes(response.body, self.root / 'raw', platform, url, received)
        receipt = {'url': url, 'status': response.status, 'received_at': received,
                   'elapsed_seconds': time.monotonic() - started,
                   'raw_sha256': artifact.sha256, 'raw_path': 'raw/' + Path(artifact.path).name,
                   'headers': response.headers}
        self._receipt(receipt)
        if response.status != 200:
            raise AccessError(response.status, url, receipt)
        source = Source(platform=platform, endpoint=url, raw_sha256=artifact.sha256, received_at=received)
        return (response.body.decode('utf-8') if text else json.loads(response.body)), source

    def _receipt(self, value):
        with (self.root / 'requests.jsonl').open('ab') as stream:
            stream.write(json_bytes(value))


def at(source, *, event_at=None, platform_at=None):
    return replace(source, event_at=event_at, platform_at=platform_at)


TRANSPORTS = {'urllib': urllib_transport, 'powershell': powershell_transport}
