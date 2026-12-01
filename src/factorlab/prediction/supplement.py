"""Additional official endpoints discovered during the initial public-data survey."""
from dataclasses import asdict
import json
from pathlib import Path

from factorlab.data.evidence import json_bytes
from .client import Client, TRANSPORTS, AccessError
from .schema import Event, FeeSchedule, Source, Trade, timestamp
from .client import at
from .store import Store


def run(root):
    root = Path(root)
    client = Client(root, transport=TRANSPORTS['powershell'])
    store = Store(root)
    evidence = json.loads((root/'capabilities.json').read_text(encoding='utf-8'))
    try:
        with store.run({'study': 'official-v2-and-series-supplement'}):
            for label, host, path, params in [
                ('polymarket_v2_trades', 'data', '/v2/trades', {'limit': 100}),
                ('kalshi_events', 'kalshi', '/events', {'limit': 100, 'with_nested_markets': 'true'}),
                ('kalshi_fee_changes', 'kalshi', '/series/fee_changes', None),
                ('kalshi_series_catalog', 'kalshi', '/series', None),
            ]:
                try:
                    data, source = client.get(host, path, params)
                    evidence.append({'capability': label, 'status': 'VERIFIED', 'source': asdict(source)})
                except AccessError as exc:
                    evidence.append({'capability': label, 'status': 'AUTH_REQUIRED' if exc.status == 401 else 'UNAVAILABLE', 'receipt': exc.receipt})
                    continue
                if label == 'kalshi_events':
                    store.page(Event(source=source, event_id=e['event_ticker'], title=e['title'],
                        series_id=e.get('series_ticker'), categories=(e['category'],) if e.get('category') else (),
                        status=None, created_at=None, closes_at=None) for e in data['events'])
                elif label == 'polymarket_v2_trades':
                    (root/'public_trade_sample.json').write_bytes(json_bytes(data))
                elif label == 'kalshi_series_catalog':
                    (root/'series_catalog.json').write_bytes(json_bytes(data))
                elif label == 'kalshi_fee_changes':
                    (root/'kalshi_fee_changes.json').write_bytes(json_bytes(data))
    finally:
        (root/'capabilities.json').write_bytes(json_bytes(evidence))
        store.export(root/'normalized.jsonl')
        store.close()


if __name__ == '__main__':
    import sys
    run(sys.argv[1])
