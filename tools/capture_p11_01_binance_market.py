"""Capture public official Demo rules and causal hourly warmup, without credentials."""
from datetime import datetime, timezone
import json
import urllib.parse
import urllib.request

BASE = 'https://demo-fapi.binance.com'


def get(path, **parameters):
    url = BASE + path + ('?' + urllib.parse.urlencode(parameters) if parameters else '')
    with urllib.request.urlopen(url, timeout=15) as response:
        return json.load(response)


def capture(symbols=('DOGEUSDT', 'XRPUSDT')):
    now = get('/fapi/v1/time')['serverTime']
    contracts = {v['symbol']:v for v in get('/fapi/v1/exchangeInfo')['symbols']}
    result = dict(observed_at=datetime.fromtimestamp(now/1000, timezone.utc).isoformat(),
        source='BINANCE_USDM_OFFICIAL_DEMO_PUBLIC_REST', symbols={})
    for symbol in symbols:
        contract = contracts[symbol]
        if contract['status'] != 'TRADING':
            raise ValueError('research symbol is not trading')
        rows = get('/fapi/v1/klines',symbol=symbol,interval='1h',limit=52)
        closed = [dict(opened_at=datetime.fromtimestamp(row[0]/1000,timezone.utc).isoformat(),
            closed_at=datetime.fromtimestamp((row[6]+1)/1000,timezone.utc).isoformat(),
            open=row[1],high=row[2],low=row[3],close=row[4],volume=row[5])
            for row in rows if row[6]+1 <= now][-50:]
        if len(closed) != 50 or any(a['closed_at'] != b['opened_at'] for a,b in zip(closed,closed[1:])):
            raise ValueError('50 consecutive completed hourly bars required')
        result['symbols'][symbol] = dict(contract=contract,closed_bars=closed,
            book=get('/fapi/v1/ticker/bookTicker',symbol=symbol),
            funding=get('/fapi/v1/fundingRate',symbol=symbol,limit=100))
    return result


if __name__ == '__main__':
    print(json.dumps(capture(),indent=2))
