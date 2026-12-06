"""SEC GET acquisition using the existing receipt transport and shared rate budget."""
import json
import os
from pathlib import Path
import re
import time
from urllib.request import Request, build_opener
from urllib.error import HTTPError

from factorlab.data.publication import publication_lock
from factorlab.integrations.binance.client import PublicClient, Response, _NoRedirect


class SECPublicClient(PublicClient):
    source = 'SEC_EDGAR'
    retry_statuses = PublicClient.retry_statuses | {403}

    def __init__(self, *, budget_root, **kwargs):
        identity = os.environ['SEC_USER_AGENT'].strip()
        if not identity or '@' not in identity:
            raise ValueError('SEC_USER_AGENT requires a contact-bearing identity')
        root = Path(budget_root)
        root.mkdir(parents=True, exist_ok=True)

        def transport(url, timeout):
            # One shared lock covers the rate reservation across all local workers.
            with publication_lock(root.resolve(), 'sec-rate'):
                state = root / 'sec-rate.json'
                previous = json.loads(state.read_text())['last_request'] if state.exists() else 0
                delay = previous + 0.2 - time.time()
                if delay > 0:
                    time.sleep(delay)
                state.write_text(json.dumps(dict(last_request=time.time())))
            request = Request(url, headers={'User-Agent': identity,
                                           'Accept-Encoding': 'identity'}, method='GET')
            try:
                with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
                    return Response(response.status, dict(response.headers), response.read())
            except HTTPError as exc:
                return Response(exc.code, dict(exc.headers), exc.read())

        super().__init__(transport=transport, retries=3, backoff=2, **kwargs)

    def _decode(self, body, endpoint):
        if endpoint.endswith(('.txt', '.xml')):
            return body
        from decimal import Decimal
        return json.loads(body, parse_float=Decimal)

    def _request_url(self, endpoint, params, cache):
        if params or not re.fullmatch(
                r'https://(?:data\.sec\.gov/(?:api/xbrl/companyfacts/CIK\d{10}\.json|submissions/CIK\d{10}(?:-submissions-\d+)?\.json)'
                r'|www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/(?:\d{10}-\d{2}-\d{6}\.txt|[A-Za-z0-9._-]+\.xml))', endpoint):
            raise ValueError('only allowlisted SEC financial disclosure GETs are supported')
        return endpoint
