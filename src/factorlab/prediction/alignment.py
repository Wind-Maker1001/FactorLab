"""Acquire thematic counterparts without asserting cross-platform equivalence."""
from dataclasses import asdict
import json
from pathlib import Path

from factorlab.data.evidence import json_bytes
from .client import Client, TRANSPORTS, AccessError
from . import kalshi, polymarket
from .schema import FeeSchedule
from .store import Store


def run(root):
    root = Path(root)
    client = Client(root, transport=TRANSPORTS['powershell'])
    store = Store(root)
    evidence = json.loads((root/'capabilities.json').read_text(encoding='utf-8'))
    catalog = json.loads((root/'series_catalog.json').read_text(encoding='utf-8'))
    wanted = [s for s in catalog['series'] if s['ticker'] in {'RATECUTS', 'PRESPARTY', 'PRES', 'DEM NOM', 'KXPRESPARTY'}
              or s['title'].lower() in {'2028 presidential election winner', 'democratic presidential nominee', 'republican presidential nominee'}]
    wanted += [s for s in catalog['series'] if s['ticker'] == 'KXDEM2028']
    try:
        with store.run({'study': 'thematic-counterparts', 'series': [s['ticker'] for s in wanted]}):
            for series in wanted[:10]:
                data, source = client.get('kalshi', '/markets', {'series_ticker': series['ticker'], 'limit': 100})
                store.page(r for m in data['markets'] for r in kalshi.metadata(m, source))
                (root/('series_'+series['ticker']+'.json')).write_bytes(json_bytes({'series': series}))
            receipts = [json.loads(line) for line in (root/'requests.jsonl').read_text(encoding='utf-8').splitlines()]
            for path in (root/('series_'+ticker+'.json') for ticker in ['KXFED','KXCPI','KXGDP','KXBTC','KXETH']):
                series = json.loads(path.read_text(encoding='utf-8'))['series']
                for c in store.records(platform='kalshi', kind='Contract'):
                    if c['contract_id'].startswith(series['ticker']+'-'):
                        # Series fee evidence is an observed current schedule, not a historical effective date.
                        from .schema import Source
                        receipt = next(r for r in receipts if r['url'].endswith('/series/'+series['ticker']) and r['status']==200)
                        source = Source(platform='kalshi', endpoint=receipt['url'], raw_sha256=receipt['raw_sha256'], received_at=receipt['received_at'])
                        store.page([FeeSchedule(source=source, contract_id=c['contract_id'],
                            parameters={k:series[k] for k in ['fee_type','fee_multiplier'] if k in series},
                            formula=None, effective_at=None)])
            contracts = [c for c in store.records(platform='polymarket', kind='Contract') if c['event_id']=='51456']
            for c in contracts[:3]:
                try:
                    data, source = client.get('data', '/v2/trades', {'condition': c['condition_id'], 'limit': 100})
                    store.page(polymarket.trades(data, source, c['contract_id']))
                    evidence.append({'capability':'polymarket_filtered_v2_trades','status':'VERIFIED','source':asdict(source)})
                except AccessError as exc:
                    evidence.append({'capability':'polymarket_filtered_v2_trades','status':'UNAVAILABLE','receipt':exc.receipt})
    finally:
        (root/'capabilities.json').write_bytes(json_bytes(evidence))
        store.export(root/'normalized.jsonl')
        store.close()


if __name__ == '__main__':
    import sys
    run(sys.argv[1])
