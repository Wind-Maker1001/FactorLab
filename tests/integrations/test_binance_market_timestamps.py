from decimal import Decimal

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance.market import _iso, _normalize, _records, bars


@pytest.mark.parametrize('milliseconds,expected', [
    (0, '1970-01-01T00:00:00+00:00'),
    (1, '1970-01-01T00:00:00.001000+00:00'),
    (-1, '1969-12-31T23:59:59.999000+00:00'),
    (1793577600000, '2026-11-02T00:00:00+00:00'),
])
def test_iso_preserves_utc_millisecond_conversion(milliseconds, expected):
    assert _iso(milliseconds) == expected


def test_normalize_preserves_decimal_precision_and_bar_availability():
    price = '123.1234567890123456789012345678'
    raw = [[0, price, price, price, price, '2.000000000000000001',
            59999, '246.2469135780246913578024691356', 2, '1', price, '0']]
    record, = _normalize(raw, 0, 60000, '1m', 60000)
    assert record['open_time'] == _iso(0)
    assert record['close_time'] == _iso(59999)
    assert record['available_at'] == _iso(60000)
    assert record['price'] == Decimal(price)
    assert record['volume'] == Decimal('2.000000000000000001')
    assert record['trade_count'] == 2
    assert record['completed_bar'] is True

    frame = bars(raw, 0, 60000, 60000, 60000)
    with pytest.raises(DataQualityError, match='bucket not complete at 1970-01-01'):
        _records(frame, 0, 60000, '1m', 59999)
    frame.loc[0, 'low'] = '0'
    with pytest.raises(DataQualityError, match='invalid 1m OHLCV at 1970-01-01'):
        _records(frame, 0, 60000, '1m', 60000)
