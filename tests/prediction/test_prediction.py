from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path

import pytest

from factorlab.prediction import kalshi, polymarket
from factorlab.prediction.client import AccessError, Client
from factorlab.prediction.schema import Book, OrderBookDelta, Source, timestamp
from factorlab.prediction.store import Store
from factorlab.prediction.stream import decode
from factorlab.integrations.binance.client import Response


@pytest.fixture
def source():
    return Source(platform='kalshi', endpoint='https://example.test/public', raw_sha256='a'*64,
                  received_at='2026-12-01T00:00:00+00:00')


def test_kalshi_complement_and_fractional_quantities(source):
    snapshot = kalshi.book({'orderbook_fp': {'yes_dollars': [['0.1234', '1.55']],
                                            'no_dollars': [['0.7654', '3.21']]}}, source, 'KX')
    yes_ask = next(v for v in snapshot.levels if v.outcome == 'Yes' and v.side == 'ask')
    assert (yes_ask.price, yes_ask.quantity, yes_ask.derived) == (Decimal('.2346'), Decimal('3.21'), True)
    assert snapshot.source.platform_at is None


def test_polymarket_token_mapping_and_rule_version(source):
    m = {'id': '1', 'question': 'Q', 'description': 'Original — rule', 'outcomes': '["No","Yes"]',
         'clobTokenIds': '["n","y"]', 'active': True, 'closed': False}
    records = list(polymarket.metadata(m, replace(source, platform='polymarket')))
    assert records[0].outcomes[0].token_id == 'n'
    assert records[0].outcomes[0].side == 'NO'
    changed = list(polymarket.metadata({**m, 'description': 'Revised rule'}, source))
    assert records[1].version != changed[1].version
    with pytest.raises(ValueError, match='cardinality'):
        list(polymarket.metadata({**m, 'clobTokenIds': '["x"]'}, source))


def test_ticks_are_piecewise_not_a_single_minimum(source):
    m = {'ticker': 'K', 'title': 'Q', 'status': 'active', 'price_ranges': [
        {'start': '0', 'end': '.1', 'step': '.001'}, {'start': '.1', 'end': '.9', 'step': '.01'}]}
    c = next(kalshi.metadata(m, source))
    assert c.tick_size is None
    assert c.price_ranges == tuple(m['price_ranges'])


def test_public_v2_trade_is_not_a_complemented_yes_price(source):
    trade = next(polymarket.trades({'data': [{'timestamp': 1000, 'token_id': 'no-token',
        'outcome': 'No', 'price': '0.2345', 'size': '1.55', 'side': 'BUY',
        'transaction_hash': '0xabc'}]}, replace(source, platform='polymarket'), 'C'))
    assert trade.outcome == 'No'
    assert trade.price == Decimal('.2345')
    assert trade.quantity == Decimal('1.55')
    assert trade.trade_id.startswith('content:')
    assert trade.source.event_at == '1970-01-01T00:16:40+00:00'


def test_unsupported_collateral_is_not_assumed_usdc(source):
    with pytest.raises(ValueError, match='protocol version'):
        list(polymarket.metadata({'version': 'v2'}, source))


def test_timestamp_does_not_guess_naive_timezone():
    assert timestamp('1000', unit='ms') == '1970-01-01T00:00:01+00:00'
    assert timestamp('2026-12-01T02:00:00+02:00') == '2026-12-01T00:00:00+00:00'
    with pytest.raises(ValueError, match='timezone'):
        timestamp('2026-12-01T00:00:00')


def test_sequence_gap_and_zero_removal(source):
    snapshot = replace(kalshi.book({'orderbook_fp': {'yes_dollars': [['.2', '5']], 'no_dollars': []}}, source, 'K'), sequence=10)
    book = Book(snapshot)
    delta = OrderBookDelta(source=source, contract_id='K', token_id=None, outcome='Yes', side='bid',
                          price=Decimal('.2'), quantity=Decimal(0), operation='set', sequence=11, currency='USD')
    book.apply(delta)
    assert not book.levels
    with pytest.raises(ValueError, match='sequence gap'):
        book.apply(replace(delta, sequence=13))


def test_stream_absolute_level_updates(source):
    event = {'event_type': 'price_change', 'timestamp': '1000', 'price_changes': [
        {'asset_id': 'token', 'side': 'SELL', 'price': '.23', 'size': '0'}]}
    delta = next(decode(event, source, {'token': ('contract', 'Yes')}))
    assert (delta.operation, delta.side, delta.quantity) == ('set', 'ask', Decimal(0))


def test_store_atomic_checkpoint_and_semantic_dedup(tmp_path, source):
    store = Store(tmp_path)
    record = next(kalshi.metadata({'ticker': 'K', 'title': 'Q', 'status': 'active'}, source))
    store.page([record], checkpoint='page', value={'cursor': 'a'})
    store.page([replace(record, source=replace(source, received_at='2026-12-02T00:00:00+00:00'))])
    assert store.duplicates == 1
    def broken_page():
        yield replace(record, question='changed')
        raise RuntimeError('interrupted page')
    with pytest.raises(RuntimeError):
        store.page(broken_page(), checkpoint='page', value={'cursor': 'b'})
    store.close()
    reopened = Store(tmp_path)
    assert reopened.checkpoint('page') == {'cursor': 'a'}
    assert len(list(reopened.records())) == 1
    reopened.close()


def test_http_error_receipt_and_request_budget(tmp_path):
    client = Client(tmp_path, transport=lambda *_: Response(401, {}, b'{"error":"auth"}'), max_requests=1)
    with pytest.raises(AccessError) as exc:
        client.get('kalshi', '/markets')
    assert exc.value.status == 401
    assert len(list((tmp_path/'raw').glob('*.bin'))) == 1
    with pytest.raises(RuntimeError, match='budget'):
        client.get('kalshi', '/markets')


def test_actual_response_fixtures():
    root = Path(__file__).parent / 'fixtures'
    manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    for item in manifest:
        data = json.loads((root/item['file']).read_text(encoding='utf-8'))
        source = Source(**item['source'])
        if item['file'].endswith('_book.json'):
            snapshot = (kalshi.book(data, source, item['contract_id']) if source.platform == 'kalshi'
                        else polymarket.book(data, source, item['contract_id'], item['outcome'], item['token_id']))
            assert snapshot.levels
            assert all(Decimal(0) <= level.price <= Decimal(1) and level.quantity > 0 for level in snapshot.levels)
        else:
            normalize = polymarket.metadata if source.platform == 'polymarket' else kalshi.metadata
            records = list(normalize(data, source))
            assert records[0].contract_id == str(data.get('id', data.get('ticker')))
            assert records[1].text == data.get('description', data.get('rules_primary', ''))


def test_page_failure_rolls_back_records_and_cursor(tmp_path, source):
    store = Store(tmp_path)
    record = next(kalshi.metadata({'ticker': 'K', 'title': 'Q', 'status': 'active'}, source))
    def interrupted_page():
        yield record
        raise ValueError('incomplete source page')
    with pytest.raises(ValueError):
        store.page(interrupted_page(), checkpoint='page', value='next')
    assert store.checkpoint('page') is None
    assert list(store.records()) == []
    store.close()


def test_paginated_metadata_restarts_from_committed_cursor(tmp_path, source):
    from factorlab.prediction.collect import metadata
    class Provider:
        platform = 'kalshi'
        def __init__(self):
            self.calls = []
        def markets(self, *, cursor, **kwargs):
            self.calls.append(cursor)
            return [{'ticker': 'K'+str(cursor), 'title': 'Q', 'status': 'active'}], source, 'next' if cursor is None else None
    store = Store(tmp_path)
    provider = Provider()
    metadata(provider, store, pages=1, status='open')
    metadata(provider, store, pages=1, status='open')
    metadata(provider, store, pages=1, status='open')
    assert provider.calls == [None, 'next']
    assert len(list(store.records(kind='Contract'))) == 2
    store.close()
