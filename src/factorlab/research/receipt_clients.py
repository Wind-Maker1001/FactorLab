"""Successful request replay and page recording for research collectors."""
import json
from pathlib import Path


class ArchivedClient:
    """Re-normalize saved successful responses without making HTTP requests."""
    def __init__(self, root):
        self.root = Path(root)
        self.responses = {}
        self.attempts, self.status_counts = 0, {}
        for path in (self.root / 'requests').glob('*.json'):
            receipt = json.loads(path.read_text(encoding='utf-8'))
            if receipt['status'] == 200:
                key = (receipt['endpoint'], json.dumps(receipt['params'], sort_keys=True))
                self.responses[key] = receipt

    def get(self, endpoint, params=None, **_):
        key = (endpoint, json.dumps(dict(params or {}), sort_keys=True))
        if key not in self.responses:
            raise ValueError(f'No archived successful response for {key}; no HTTP attempted')
        receipt = self.responses[key]
        return json.loads((self.root / receipt['raw_path']).read_bytes())


class RecordingClient:
    """Keep successful pages for partial normalization after acquisition failure."""
    def __init__(self, client):
        self.client, self.rows = client, []

    def get(self, *args, **kwargs):
        page = self.client.get(*args, **kwargs)
        if isinstance(page, list):
            self.rows.extend(page)
        return page

