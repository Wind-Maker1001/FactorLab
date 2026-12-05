from datetime import datetime, timezone
from decimal import Decimal as D

from factorlab.trading import FundingEvent, OrderEvent, OrderStatus
from factorlab.trading.storage import PaperStore


def test_event_readers_preserve_full_history_order_without_decoding_metadata(tmp_path, monkeypatch):
    from factorlab.trading import storage

    at = datetime(2026, 12, 5, tzinfo=timezone.utc)
    orders = [OrderEvent('original', '123', status, D(quantity), None, at,
                        'EXCHANGE', f'order-{index}')
              for index, (status, quantity) in enumerate(
                  [(OrderStatus.SUBMITTED, '0'), (OrderStatus.CANCELED, '0')])]
    funding = FundingEvent('account', '456', 'BTCUSDT', 'USDT', 'FUNDING_FEE',
                           D('-0.01'), at, 'EXCHANGE', 'funding-456')
    path = tmp_path / 'journal.sqlite'
    store = PaperStore(path)
    try:
        store.record_metadata('before', {'unrelated': ['large'] * 1000})
        store.record_metadata(orders[0].event_id, orders[0])
        store.record_metadata('between', {'unrelated': ['large'] * 1000})
        store.record_metadata(funding.event_id, funding)
        store.record_metadata(orders[1].event_id, orders[1])
    finally:
        store.close()

    store = PaperStore(path)
    decode = storage.decode

    def selected_only(value):
        assert not (isinstance(value, dict) and 'map' in value
                    and any(key == 'unrelated' for key, _ in value['map']))
        return decode(value)

    monkeypatch.setattr(storage, 'decode', selected_only)
    try:
        assert list(store.order_events()) == [(2, orders[0]), (5, orders[1])]
        assert list(store.funding_events()) == [(4, funding)]
    finally:
        store.close()
