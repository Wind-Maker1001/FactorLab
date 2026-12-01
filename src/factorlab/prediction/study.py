"""Bounded representative PM-01 acquisition, configured independently of returns."""
from collections import defaultdict
from dataclasses import asdict
import json
from pathlib import Path

from factorlab.data.evidence import json_bytes
from .client import AccessError, Client, TRANSPORTS
from . import collect, kalshi, polymarket
from .store import Store


def run(root, transport='powershell'):
    root = Path(root)
    client = Client(root, transport=TRANSPORTS[transport], max_requests=600)
    store = Store(root)
    evidence = []

    def probe(label, host, path, params=None):
        try:
            data, source = client.get(host, path, params)
            evidence.append({'capability': label, 'status': 'VERIFIED', 'source': asdict(source)})
            return data, source
        except AccessError as exc:
            state = 'AUTH_REQUIRED' if exc.status == 401 else 'ACCESS_RESTRICTED' if exc.status in {403, 451} else 'UNAVAILABLE'
            evidence.append({'capability': label, 'status': state, 'receipt': exc.receipt})
            return None, None

    try:
        with store.run({'study': 'pm-01-representative', 'selection': 'event families, not price returns'}):
            # Metadata-only first: freeze the event families before fetching historical prices.
            groups = defaultdict(list)
            for contract in store.records(platform='polymarket', kind='Contract'):
                if contract['event_id'] in {'51456', '30829', '33228'} or contract['contract_id'] == '573656':
                    groups[contract['event_id']].append(contract)
            (root / 'study_selection.json').write_bytes(json_bytes(dict(groups)))
            # Targeted Kalshi series avoid the sports-heavy most-recent listing.
            for series in ['KXFED', 'KXCPI', 'KXGDP', 'KXBTC', 'KXETH']:
                data, source = probe('kalshi_series_' + series, 'kalshi', '/series/' + series)
                if data:
                    (root / ('series_' + series + '.json')).write_bytes(json_bytes(data))
                data, source = probe('kalshi_series_markets_' + series, 'kalshi', '/markets',
                                     {'series_ticker': series, 'limit': 100, 'status': 'open'})
                if data:
                    store.page(r for m in data['markets'] for r in kalshi.metadata(m, source))
            selected_poly = [v for values in groups.values() for v in values]
            selected_kalshi = []
            for contract in store.records(platform='kalshi', kind='Contract'):
                if any(contract['contract_id'].startswith(s + '-') for s in ['KXFED', 'KXCPI', 'KXGDP', 'KXBTC', 'KXETH']):
                    selected_kalshi.append(contract)
            # Samples: a complete Fed-count event, plus two independent presidential candidates.
            historical_poly = groups['51456'] + groups['30829'][:2] + groups['33228']
            for contract in historical_poly:
                for outcome in contract['outcomes'][:1]:
                    data, source = probe('polymarket_price_history', 'clob', '/prices-history',
                        {'market': outcome['token_id'], 'interval': 'max', 'fidelity': 60})
                    if data:
                        store.page(polymarket.history(data, source, contract['contract_id'], outcome['token_id']))
            for contract in selected_kalshi[:6]:
                data, source = probe('kalshi_trade_history', 'kalshi', '/markets/trades',
                                     {'ticker': contract['contract_id'], 'limit': 100})
                if data:
                    store.page(kalshi.trades(data, source))
            for platform, provider, contracts in [
                ('polymarket', polymarket.Provider(client), groups['51456'][:3] + groups['30829'][:2]),
                ('kalshi', kalshi.Provider(client), selected_kalshi[:6])]:
                if contracts:
                    collect.observe(provider, store, contracts=contracts, rounds=2, interval=2)
                    # Re-entering the collector records the unobserved restart interval.
                    collect.observe(provider, store, contracts=contracts, rounds=1, interval=2)
            for label, host, path, params in [
                ('kalshi_historical_cutoff', 'kalshi', '/historical/cutoff', None),
                ('kalshi_historical_markets', 'kalshi', '/historical/markets', {'limit': 100}),
                ('kalshi_historical_trades', 'kalshi', '/historical/trades', {'limit': 100}),
                ('kalshi_events', 'kalshi', '/events', {'limit': 100, 'with_nested_markets': 'true'}),
                ('kalshi_fee_changes', 'kalshi', '/series/fee_changes', None),
                ('kalshi_invalid_depth', 'kalshi', '/markets/INVALID-PM01/orderbook', {'depth': 101}),
                ('polymarket_closed', 'gamma', '/markets', {'closed': 'true', 'limit': 100}),
                ('polymarket_events', 'gamma', '/events', {'limit': 100}),
                ('polymarket_series', 'gamma', '/series', {'limit': 100}),
                ('polymarket_public_trades', 'data', '/trades', {'limit': 100}),
                ('polymarket_invalid_token', 'clob', '/book', {'token_id': 'invalid-pm01'}),
            ]:
                data, source = probe(label, host, path, params)
                if data is None:
                    continue
                if label == 'kalshi_historical_markets':
                    store.page(r for m in data['markets'] for r in kalshi.metadata(m, source))
                elif label == 'polymarket_closed':
                    store.page(r for m in data for r in polymarket.metadata(m, source))
                elif label == 'kalshi_historical_trades':
                    store.page(kalshi.trades(data, source))
            first = next(iter(groups['51456']), None)
            if first:
                probe('polymarket_fee_rate', 'clob', '/fee-rate', {'token_id': first['outcomes'][0]['token_id']})
    finally:
        (root / 'capabilities.json').write_bytes(json_bytes(evidence))
        store.export(root / 'normalized.jsonl')
        store.close()


if __name__ == '__main__':
    import sys
    run(sys.argv[1])
