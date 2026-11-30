"""Polymarket Gamma metadata and token-denominated CLOB public data."""
from decimal import Decimal
import json

from factorlab.data.evidence import json_bytes, sha256
from .client import at
from .schema import (Contract, Event, FeeSchedule, Level, OrderBookSnapshot,
                     Outcome, PriceObservation, ResolutionRule, Settlement, Trade, timestamp)


def array(value):
    return json.loads(value) if isinstance(value, str) else value


def metadata(market, source):
    m = market
    if m.get('version', 'v1') != 'v1':
        raise ValueError('unsupported Polymarket protocol version: verify collateral and token semantics first')
    s = at(source, platform_at=timestamp(m.get('updatedAt')))
    labels = array(m.get('outcomes', []))
    tokens = array(m.get('clobTokenIds', []))
    if tokens and len(labels) != len(tokens):
        raise ValueError('outcome/token cardinality mismatch')
    outcomes = tuple(Outcome(label=label, token_id=str(tokens[i]) if tokens else None,
                      side=label.upper() if label.upper() in {'YES', 'NO'} else None)
                     for i, label in enumerate(labels))
    events = m.get('events', [])
    categories = tuple(t.get('label', t.get('slug', '')) for e in events for t in e.get('tags', []))
    status = 'closed' if m.get('closed') else 'active' if m.get('active') else 'inactive'
    yield Contract(source=s, contract_id=str(m['id']), event_id=str(events[0]['id']) if events else None,
        condition_id=m.get('conditionId'), question=m['question'], outcomes=outcomes, status=status,
        created_at=timestamp(m.get('createdAt')), closes_at=timestamp(m.get('endDate')),
        currency='USDC', native_price_unit='payout_fraction',
        tick_size=Decimal(str(m['orderPriceMinTickSize'])) if 'orderPriceMinTickSize' in m else None,
        quantity_step=None, categories=categories,
        minimum_order_size=Decimal(str(m['orderMinSize'])) if 'orderMinSize' in m else None,
        resolution_metadata={k: m[k] for k in ('umaResolutionStatus', 'umaResolutionStatuses',
            'fallbackResolutionType', 'resolutionMechanism', 'negRisk', 'version') if k in m})
    rule = {'text': m.get('description', ''), 'resolution_source': m.get('resolutionSource')}
    yield ResolutionRule(source=s, contract_id=str(m['id']), version=sha256(json_bytes(rule)),
                         text=rule['text'], secondary_text=None, resolution_source=rule['resolution_source'])
    if 'feeSchedule' in m:
        yield FeeSchedule(source=s, contract_id=str(m['id']), parameters=m['feeSchedule'],
                          formula=None, effective_at=None)
    for e in events:
        series = e.get('series', [])
        yield Event(source=s, event_id=str(e['id']), title=e['title'],
            series_id=str(series[0]['id']) if series else None,
            categories=tuple(t.get('label', t.get('slug', '')) for t in e.get('tags', [])),
            status='closed' if e.get('closed') else 'active' if e.get('active') else 'inactive',
            created_at=timestamp(e.get('createdAt')), closes_at=timestamp(e.get('endDate')))
    if m.get('closed'):
        yield Settlement(source=s, contract_id=str(m['id']), result=None,
            status=m.get('umaResolutionStatus') or 'closed_unconfirmed',
            settled_at=None, payout=None)


def book(data, source, contract_id, outcome, token_id, *, observation='rest'):
    levels = tuple(Level(outcome=outcome, token_id=token_id, side=side,
                         price=Decimal(v['price']), quantity=Decimal(v['size']))
                   for side, key in [('bid', 'bids'), ('ask', 'asks')] for v in data[key])
    return OrderBookSnapshot(source=at(source, platform_at=timestamp(data.get('timestamp'), unit='ms')),
        contract_id=contract_id, token_id=token_id, currency='USDC',
        native_price_unit='payout_fraction', levels=levels, sequence=None, observation=observation)


def history(data, source, contract_id, token_id):
    for point in data['history']:
        yield PriceObservation(source=at(source, event_at=timestamp(point['t'], unit='s')),
            contract_id=contract_id, token_id=token_id, price=Decimal(str(point['p'])),
            price_type='clob_price_history_unspecified', currency='USDC')


def trades(data, source, contract_id):
    for t in data['data']:
        yield Trade(source=at(source, event_at=timestamp(t['timestamp'], unit='s')),
            trade_id='content:' + sha256(json_bytes(t)), contract_id=contract_id,
            token_id=t['token_id'], outcome=t.get('outcome'), price=Decimal(str(t['price'])),
            quantity=Decimal(str(t['size'])), aggressor_side=t.get('side'), currency='USDC')


class Provider:
    platform = 'polymarket'

    def __init__(self, client):
        self.client = client

    def markets(self, *, offset=0, limit=100, closed=False):
        data, source = self.client.get('gamma', '/markets',
            {'limit': limit, 'offset': offset, 'closed': str(closed).lower()})
        return data, source, offset + len(data) if len(data) == limit else None

    def orderbook(self, contract, outcome):
        data, source = self.client.get('clob', '/book', {'token_id': outcome['token_id']})
        return book(data, source, contract['contract_id'], outcome['label'], outcome['token_id'])

    def trades(self, contract, *, cursor=None, limit=100):
        data, source = self.client.get('data', '/v2/trades',
            {'condition': contract['condition_id'], 'cursor': cursor, 'limit': limit})
        return trades(data, source, contract['contract_id']), data['pagination'].get('next_cursor')

    def prices(self, contract, outcome):
        data, source = self.client.get('clob', '/prices-history',
            {'market': outcome['token_id'], 'interval': 'max', 'fidelity': 60})
        return history(data, source, contract['contract_id'], outcome['token_id'])
