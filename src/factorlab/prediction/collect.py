"""Finite collection jobs; checkpoints commit only after an entire page normalizes."""
import time

from factorlab.data.evidence import utc_now
from . import kalshi, polymarket
from .client import AccessError


def metadata(provider, store, *, pages, status, limit=100, series=None, refresh=False):
    key = f'metadata:{provider.platform}:{status}:{series}'
    checkpoint = None if refresh else store.checkpoint(key)
    if checkpoint and checkpoint['complete']:
        return
    position = checkpoint['position'] if checkpoint else (0 if provider.platform == 'polymarket' else None)
    for _ in range(pages):
        if provider.platform == 'polymarket':
            rows, source, next_position = provider.markets(offset=position, limit=limit, closed=status == 'closed')
            normalize = polymarket.metadata
        else:
            rows, source, next_position = provider.markets(cursor=position, limit=limit,
                status=status, series_ticker=series, historical=status == 'historical')
            normalize = kalshi.metadata
        store.page((record for row in rows for record in normalize(row, source)),
                   checkpoint=key, value={'position': next_position, 'complete': next_position is None})
        print(f'{provider.platform} {status}: {len(rows)} markets, next={next_position}', flush=True)
        if next_position is None:
            break
        if next_position == position:
            raise ValueError('pagination cursor did not advance')
        position = next_position


def observe(provider, store, *, contracts, rounds, interval):
    selected = list(contracts)
    prior = store.checkpoint('observation:' + provider.platform)
    if prior:
        store.gap(provider.platform, None, prior['received_at'], utc_now(), 'collector_restart_unobserved_interval')
    for iteration in range(rounds):
        for contract in selected:
            outcomes = contract['outcomes'] if provider.platform == 'polymarket' else [None]
            for outcome in outcomes:
                start = utc_now()
                try:
                    snapshot = provider.orderbook(contract, outcome)
                except AccessError as exc:
                    store.gap(provider.platform, contract['contract_id'], start, utc_now(), str(exc))
                    if exc.status in {401, 403, 451}:
                        raise
                    continue
                store.page([snapshot], checkpoint='observation:' + provider.platform,
                           value={'received_at': snapshot.source.received_at})
        if iteration + 1 < rounds:
            # This is the requested collection cadence, not process-status polling.
            time.sleep(interval)


def history(provider, store, *, contracts, pages=2, trades=False):
    for contract in contracts:
        if provider.platform == 'polymarket' and not trades:
            for outcome in contract['outcomes']:
                store.page(provider.prices(contract, outcome))
        else:
            key = 'trades:' + provider.platform + ':' + contract['contract_id']
            cursor = store.checkpoint(key)
            if cursor and cursor['complete']:
                continue
            position = cursor['position'] if cursor else None
            for _ in range(pages):
                if provider.platform == 'polymarket':
                    records, next_position = provider.trades(contract, cursor=position)
                else:
                    records, next_position = provider.trades(ticker=contract['contract_id'], cursor=position)
                store.page(records, checkpoint=key, value={'position': next_position, 'complete': next_position is None})
                if next_position is None:
                    break
                if position == next_position:
                    raise ValueError('trade cursor did not advance')
                position = next_position
