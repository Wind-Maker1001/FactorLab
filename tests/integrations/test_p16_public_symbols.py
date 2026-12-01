from datetime import datetime, timezone

import pytest

from factorlab.integrations.binance_futures_trading.market import parse, strategy_stream_url, URL


def test_public_trade_and_mark_parser_bind_explicit_symbol():
    received = datetime.fromtimestamp(2, timezone.utc)
    trade = dict(s='BTCUSDT', e='aggTrade', T=1000, E=1500, p='100', q='2', a=7)
    parsed = parse(trade, received, symbol='BTCUSDT')
    assert parsed['symbol'] == 'BTCUSDT'
    assert parsed['sequence'] == 7
    assert parsed['size'] == '2'
    mark = parse(dict(s='ETHUSDT', e='markPriceUpdate', E=1500, p='20'),
                 received, symbol='ETHUSDT')
    assert mark['symbol'] == 'ETHUSDT'
    assert mark['kind'] == 'mark'
    with pytest.raises(ValueError, match='unexpected futures symbol'):
        parse(trade, received, symbol='ETHUSDT')


def test_stream_url_binds_all_streams_without_changing_legacy_default():
    assert strategy_stream_url(3600) == URL + '/nvdausdt@kline_1h'
    assert strategy_stream_url(3600, symbol='BTCUSDT') == (
        'wss://fstream.binance.com/market/stream?streams='
        'btcusdt@aggTrade/btcusdt@markPrice@1s/btcusdt@kline_1h')
    with pytest.raises(ValueError):
        strategy_stream_url(3600, symbol='BTCUSDT/ethusdt')
