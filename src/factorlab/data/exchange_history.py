"""Receipt-backed, bounded perpetual history. Windows are UTC [start, end)."""
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4
from urllib.parse import quote, urlencode
import re
from factorlab.integrations.binance.client import PublicClient, _write_json
import pandas as pd
from factorlab.integrations.binance.market import BAR_COLUMNS, FUNDING_COLUMNS, deduplicate

HOUR = 3600000
HOSTS = dict(okx='https://www.okx.com', gate='https://api.gateio.ws', bitget='https://api.bitget.com')


class ExchangePublicClient(PublicClient):
    """Use the existing bounded receipt transport for allowlisted venue GETs."""

    source = 'MULTI_EXCHANGE_PUBLIC'

    def _request_url(self, endpoint, params, cache):
        allowed = {
            'https://www.okx.com/api/v5/market/history-candles',
            'https://www.okx.com/api/v5/public/funding-rate-history',
            'https://www.okx.com/api/v5/public/instruments',
            'https://www.okx.com/api/v5/public/open-interest',
            'https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history',
            'https://api.bitget.com/api/v2/mix/market/history-candles',
            'https://api.bitget.com/api/v2/mix/market/history-fund-rate',
            'https://api.bitget.com/api/v2/mix/market/open-interest',
            'https://api.bitget.com/api/v2/mix/market/contracts',
        }
        gate = re.fullmatch(r'https://api\.gateio\.ws/api/v4/futures/(usdt|btc)/(candlesticks|funding_rate|contract_stats|contracts(?:/[A-Z0-9_]+)?)', endpoint)
        if endpoint not in allowed and gate is None:
            raise ValueError('only allowlisted public exchange endpoints are supported')
        return endpoint + ('?' + urlencode(sorted(params.items())) if params else '')


@dataclass(frozen=True)
class Contract:
    venue: str
    symbol: str
    base_asset: str
    quote_asset: str
    settle_asset: str
    linear: bool
    contract_size: str
    contract_size_currency: str
    listing_time: int | None = None
    product_type: str = 'USDT-FUTURES'

    def __post_init__(self):
        if self.venue not in HOSTS or not self.symbol or Decimal(self.contract_size) <= 0:
            raise ValueError('invalid explicit contract')
        if self.contract_size_currency != (self.base_asset if self.linear else self.quote_asset):
            raise ValueError('contract multiplier currency disagrees with linear/inverse identity')

    @property
    def instrument_id(self):
        return self.venue.upper() + '__' + quote(self.symbol, safe='-_')


def _request(c, dataset, cursor, start):
    bars = dataset == 'bars_1h'
    if c.venue == 'okx':
        path = '/api/v5/' + ('market/history-candles' if bars else 'public/funding-rate-history')
        params = dict(instId=c.symbol, after=str(cursor), before=str(start - 1), limit='100')
        if bars:
            params['bar'] = '1H'
    elif c.venue == 'gate':
        path = f'/api/v4/futures/{c.settle_asset.lower()}/' + ('candlesticks' if bars else 'funding_rate')
        params = {'contract': c.symbol, 'from': start // 1000, 'to': (cursor - 1) // 1000}
        params.update(dict(interval='1h') if bars else dict(limit=1000))
    else:
        path = '/api/v2/mix/market/' + ('history-candles' if bars else 'history-fund-rate')
        params = dict(symbol=c.symbol, productType=c.product_type)
        params.update(dict(granularity='1H', endTime=str(cursor), limit='200') if bars else dict(pageSize='100', pageNo=cursor))
    return HOSTS[c.venue] + path, params


def _rows(c, payload):
    if c.venue == 'gate':
        if not isinstance(payload, list):
            raise ValueError('Gate history requires an array')
        return payload
    if str(payload['code']) not in {'0', '00000'}:
        raise ValueError(f'{c.venue} API error: {payload}')
    return payload['data']


def _time(c, dataset, row):
    if c.venue == 'gate':
        return int(row['t']) * 1000
    return int(row[0] if dataset == 'bars_1h' else row['fundingTime'])


def normalize(c, dataset, rows, start, end, cutoff):
    records = []
    for r in rows:
        t = _time(c, dataset, r)
        if not max(start, c.listing_time or start) <= t < end:
            continue
        if dataset == 'funding':
            if c.venue == 'bitget' and r['symbol'] != c.symbol:
                raise ValueError('funding response contract differs')
            if c.venue == 'okx' and r.get('instId', c.symbol) != c.symbol:
                raise ValueError('funding response contract differs')
            rate = str(r['r'] if c.venue == 'gate' else r['fundingRate'])
            if not Decimal(rate).is_finite():
                raise ValueError('nonfinite funding')
            records.append([t, rate, None, None])
            continue
        if t % HOUR:
            raise ValueError('non UTC hourly candle')
        if t + HOUR > cutoff or (c.venue == 'okx' and str(r[8]) != '1'):
            continue
        if c.venue == 'gate':
            o, h, low, close = (str(r[k]) for k in ('o', 'h', 'l', 'c'))
            size = Decimal(str(r['v'])) * Decimal(c.contract_size)
            base = str(size) if c.linear else None
            turnover = str(r['sum']) if r.get('sum') is not None else (str(size) if not c.linear else None)
        else:
            o, h, low, close = map(str, r[1:5])
            if c.venue == 'okx':
                base = str(r[6]) if c.linear else None
                turnover = str(r[7]) if c.linear else str(Decimal(str(r[5])) * Decimal(c.contract_size))
            else:
                base, turnover = str(r[5]), str(r[6])
        prices = list(map(Decimal, (o, h, low, close)))
        if not all(v.is_finite() and v > 0 for v in prices) or not prices[2] <= min(prices[0], prices[3]) <= max(prices[0], prices[3]) <= prices[1]:
            raise ValueError('invalid OHLC')
        for value in (base, turnover):
            if value is not None and (not Decimal(value).is_finite() or Decimal(value) < 0):
                raise ValueError('invalid volume')
        records.append([t, t + HOUR - 1, o, h, low, close, base, turnover, None, None, None])
    columns = BAR_COLUMNS if dataset == 'bars_1h' else FUNDING_COLUMNS
    frame = pd.DataFrame(records, columns=columns)
    times = ['open_time', 'close_time'] if dataset == 'bars_1h' else ['funding_time']
    for key in times:
        frame[key] = pd.to_datetime(frame[key], unit='ms', utc=True)
    for key in set(columns) - set(times) - {'trade_count'}:
        frame[key] = frame[key].astype('string')
    if dataset == 'bars_1h':
        frame['trade_count'] = frame.trade_count.astype('Int64')
    return deduplicate(frame, [columns[0]])


def collect_history(client, contract, dataset, start, end, *, archive, max_pages, state_path, now=None):
    """Stage accumulated rows before advancing the atomic continuation pointer.

    A crash before version publication reopens the same staged rows. Completed
    pagination is not proof of gap-free observations or lifetime coverage.
    """
    c = contract
    cutoff = pd.Timestamp.now(tz='UTC').value // 1000000 if now is None else now
    if dataset not in {'bars_1h', 'funding'} or start < 0 or start >= end or start % HOUR or end % HOUR or end > cutoff // HOUR * HOUR or max_pages < 1:
        raise ValueError('require bounded completed UTC hours and positive page budget')
    path = Path(state_path)
    identity = dict(contract=asdict(c), dataset=dataset, start=start, end=end)
    state = json.loads(path.read_text()) if path.exists() else dict(identity=identity, cursor=1 if c.venue == 'bitget' and dataset == 'funding' else end, status='partial', pages=0, coverage=[], rows=0)
    if state['identity'] != identity:
        raise ValueError('continuation identity differs')
    output = []
    try:
        if c.venue == 'bitget' and dataset == 'funding' and state['cursor'] > 1 and state['status'] not in {'completed', 'no_data'}:
            # Relative pages can shift between invocations. Validate the head before resuming.
            endpoint, params = _request(c, dataset, 1, start)
            head = _rows(c, client.get(endpoint, params, archive=archive, cache=False))
            signature = json.dumps(head, sort_keys=True)
            if signature != state.get('head_identity'):
                state['cursor'] = 1
            state['head_identity'] = signature
        for _ in range(max_pages):
            if state['status'] in {'completed', 'no_data'}:
                break
            cursor = state['cursor']
            lower = max(start, cursor - (1000 if dataset == 'funding' else 1999) * HOUR) if c.venue == 'gate' else start
            endpoint, params = _request(c, dataset, cursor, lower)
            page = _rows(c, client.get(endpoint, params, archive=archive,
                cache=not (c.venue == 'bitget' and dataset == 'funding')))
            if c.venue == 'bitget' and dataset == 'funding' and cursor == 1:
                state['head_identity'] = json.dumps(page, sort_keys=True)
            times = [_time(c, dataset, row) for row in page]
            frame = normalize(c, dataset, page, start, end, cutoff)
            output.extend(page)
            if c.venue == 'bitget' and dataset == 'funding':
                finished, next_cursor = not page or min(times) <= start, cursor + 1
            elif c.venue == 'gate':
                next_cursor = min(times) if dataset == 'funding' and len(page) >= 1000 else lower
                finished = next_cursor <= start
            else:
                next_cursor = min(times) if page else start
                finished = next_cursor <= start
            if not finished and next_cursor == cursor:
                raise ValueError('pagination did not advance')
            state.update(cursor=next_cursor, pages=state['pages'] + 1, rows=state['rows'] + len(frame), status='partial')
            if finished:
                state['status'] = 'completed' if state['rows'] else 'no_data'
                state['coverage'] = [[max(start, c.listing_time or start), end]] if end > (c.listing_time or start) else []
            state.pop('error', None)
        result = normalize(c, dataset, output, start, end, cutoff)
        if state.get('batch_path'):
            prior = pd.read_parquet(path.parent / state['batch_path'])
            result = deduplicate(pd.concat([prior, result], ignore_index=True),
                                 ['open_time' if dataset == 'bars_1h' else 'funding_time'])
    except Exception as exc:
        # Persist the invocation's initial cursor so receipt replay recovers all
        # rows when an exception prevents the caller from publishing this batch.
        original = json.loads(path.read_text()) if path.exists() else dict(identity=identity, cursor=1 if c.venue == 'bitget' and dataset == 'funding' else end, pages=0, rows=0, coverage=[])
        original.update(status='failed', error=str(exc))
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(path, original)
        raise
    path.parent.mkdir(parents=True, exist_ok=True)
    batch = path.with_name(path.name + '.' + uuid4().hex + '.parquet')
    result.to_parquet(batch, index=False)
    state['batch_path'] = batch.name
    _write_json(path, state)
    return result, state


def discover_contract(client, venue, symbol, *, archive):
    """Read current contract specifications; these are not historical rule evidence."""
    if venue == 'okx':
        endpoint = HOSTS[venue] + '/api/v5/public/instruments'
        params = dict(instType='SWAP', instId=symbol)
    elif venue == 'gate':
        endpoint = HOSTS[venue] + '/api/v4/futures/usdt/contracts/' + quote(symbol, safe='_')
        params = {}
    elif venue == 'bitget':
        endpoint = HOSTS[venue] + '/api/v2/mix/market/contracts'
        params = dict(symbol=symbol, productType='USDT-FUTURES')
    else:
        raise ValueError('unsupported exchange')
    payload = client.get(endpoint, params, archive=archive, cache=False)
    if venue == 'gate':
        if payload['name'] != symbol:
            raise ValueError('contract identity differs')
        base, quote_asset = symbol.rsplit('_', 1)
        c = Contract(venue, symbol, base, quote_asset, 'USDT', True,
                     str(payload['quanto_multiplier']), base,
                     int(payload['create_time']) * 1000 if payload.get('create_time') else None)
    else:
        if str(payload['code']) not in {'0', '00000'}:
            raise ValueError(f'{venue} API error: {payload}')
        rows = payload['data']
        key = 'instId' if venue == 'okx' else 'symbol'
        row, = [row for row in rows if row[key] == symbol]
        if venue == 'okx':
            base, quote_asset, _ = symbol.split('-')
            c = Contract(venue, symbol, base, quote_asset, row['settleCcy'],
                         row['ctType'] == 'linear', str(row['ctVal']), row['ctValCcy'],
                         int(row['listTime']) if row.get('listTime') else None)
        else:
            # Bitget candle quantities are native base units, not sizeMultiplier lots.
            c = Contract(venue, symbol, row['baseCoin'], row['quoteCoin'], 'USDT', True,
                         '1', row['baseCoin'], int(row['launchTime']) if row.get('launchTime') else None)
    return c, dict(endpoint=endpoint, params=params, rules_time='CURRENT_SNAPSHOT_ONLY')


def probe_open_interest(client, contract, *, archive):
    """One receipt-backed request; snapshot availability is not historical coverage."""
    c = contract
    if c.venue == 'okx':
        path, params = '/api/v5/public/open-interest', dict(instType='SWAP', instId=c.symbol)
    elif c.venue == 'gate':
        path, params = f'/api/v4/futures/{c.settle_asset.lower()}/contract_stats', dict(contract=c.symbol, interval='1h', limit=1)
    else:
        path, params = '/api/v2/mix/market/open-interest', dict(symbol=c.symbol, productType=c.product_type)
    endpoint = HOSTS[c.venue] + path
    payload = client.get(endpoint, params, archive=archive, cache=True)
    rows = _rows(c, payload)
    return dict(instrument_id=c.instrument_id, endpoint=endpoint, params=params, status='available' if rows else 'no_data', historical=c.venue == 'gate', response_json_bytes=len(json.dumps(payload, separators=(',', ':')).encode()), byte_measure='decoded JSON reencoded; wire bytes belong to client receipts', pit_status='UNVERIFIED')
