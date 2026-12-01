"""Kalshi fixed-point dollar prices and complementary YES/NO bid books."""
from decimal import Decimal

from factorlab.data.evidence import json_bytes, sha256
from .client import at
from .schema import (Contract, Level, OrderBookSnapshot, Outcome, ResolutionRule,
                     Settlement, Trade, timestamp)


def metadata(m, source):
    s = at(source, platform_at=timestamp(m.get('updated_time')))
    # A piecewise tick schedule cannot be represented by one minimum tick.
    ranges = m.get('price_ranges', [])
    steps = {Decimal(v['step']) for v in ranges}
    yield Contract(source=s, contract_id=m['ticker'], event_id=m.get('event_ticker'),
        condition_id=None, question=m['title'],
        outcomes=(Outcome(label='Yes', token_id=None, side='YES'), Outcome(label='No', token_id=None, side='NO')),
        status=m['status'], created_at=timestamp(m.get('created_time')),
        closes_at=timestamp(m.get('close_time')), currency='USD', native_price_unit='dollars_fixed_point',
        tick_size=next(iter(steps)) if len(steps) == 1 else None, quantity_step=None,
        price_ranges=tuple(ranges), resolution_metadata={k: m[k] for k in
            ('settlement_bounds_type', 'settlement_timer_seconds', 'early_close_condition',
             'expiration_value', 'strike_type', 'floor_strike', 'cap_strike', 'custom_strike') if k in m})
    rule = {'text': m.get('rules_primary', ''), 'secondary_text': m.get('rules_secondary'),
            'resolution_source': None}
    yield ResolutionRule(source=s, contract_id=m['ticker'], version=sha256(json_bytes(rule)), **rule)
    if m.get('result') or m['status'] in {'settled', 'finalized', 'determined'}:
        result = m.get('result') or None
        yield Settlement(source=s, contract_id=m['ticker'], result=result, status=m['status'],
            settled_at=timestamp(m.get('settlement_ts')),
            payout=Decimal(1 if result == 'yes' else 0) if result in {'yes', 'no'} else None)


def book(data, source, contract_id, *, observation='rest'):
    b = data['orderbook_fp']
    levels = []
    for outcome, key in [('Yes', 'yes_dollars'), ('No', 'no_dollars')]:
        for price, quantity in b[key] or []:
            p, q = Decimal(price), Decimal(quantity)
            levels.append(Level(outcome=outcome, token_id=None, side='bid', price=p, quantity=q))
            levels.append(Level(outcome='No' if outcome == 'Yes' else 'Yes', token_id=None,
                                side='ask', price=Decimal(1)-p, quantity=q, derived=True))
    return OrderBookSnapshot(source=source, contract_id=contract_id, token_id=None, currency='USD',
        native_price_unit='dollars_fixed_point', levels=tuple(levels), sequence=None, observation=observation)


def trades(data, source):
    for t in data['trades']:
        yield Trade(source=at(source, event_at=timestamp(t['created_time'])),
            trade_id=t['trade_id'], contract_id=t['ticker'], token_id=None,
            outcome='Yes', price=Decimal(t['yes_price_dollars']), quantity=Decimal(t['count_fp']),
            aggressor_side=t.get('taker_book_side'), currency='USD')


class Provider:
    platform = 'kalshi'

    def __init__(self, client):
        self.client = client

    def markets(self, *, cursor=None, limit=100, status='open', series_ticker=None, historical=False):
        data, source = self.client.get('kalshi', '/historical/markets' if historical else '/markets',
            {'limit': limit, 'cursor': cursor, 'status': None if historical else status,
             'series_ticker': series_ticker, 'mve_filter': None if historical else 'exclude'})
        return data['markets'], source, data.get('cursor') or None

    def orderbook(self, contract, outcome=None):
        data, source = self.client.get('kalshi', '/markets/' + contract['contract_id'] + '/orderbook')
        return book(data, source, contract['contract_id'])

    def trades(self, *, ticker=None, cursor=None, historical=False):
        data, source = self.client.get('kalshi', '/historical/trades' if historical else '/markets/trades',
            {'ticker': ticker, 'cursor': cursor, 'limit': 100})
        return trades(data, source), data.get('cursor') or None
