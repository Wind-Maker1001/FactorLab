"""Prepare an explicitly retrospective three-stock historical research panel.

Yahoo quote OHLC is used without adjclose scaling. Nasdaq supplies dividend
ex/payment dates; CompaniesMarketCap split tables exclude in-window splits.
This fixed surviving sample is not a point-in-time universe.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

import exchange_calendars as xcals
import pandas as pd


SYMBOLS = ('MSFT', 'COST', 'PEP')


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def prepare(prices, dividends, splits, output):
    source = load(prices / 'source.json')
    dividend_receipts = {r['symbol']: r for r in load(dividends / 'receipts.json')
                         if r['kind'] == 'dividends'}
    split_receipts = {r['symbol']: r for r in load(splits / 'receipts.json')}
    calendar = xcals.get_calendar('XNYS', start='2018-01-01', end='2026-02-01')
    schedule = calendar.schedule
    sessions = [dict(date=day.strftime('%Y-%m-%d'), open=row.open.isoformat(),
                     close=row.close.isoformat()) for day, row in schedule.iterrows()]
    clocks = {r['date']: r for r in sessions}
    hashes = {'price_source_receipt': sha256((prices / 'source.json').read_bytes()).hexdigest()}
    bars, securities, actions = [], [], []
    dates_by_symbol = {}
    benchmark = []
    for symbol in (*SYMBOLS, 'SPY'):
        raw_path = prices / 'raw' / (symbol + '.json')
        raw = raw_path.read_bytes()
        digest = sha256(raw).hexdigest()
        if digest != source['symbols'][symbol]['sha256']:
            raise ValueError('original Yahoo receipt mismatch: ' + symbol)
        hashes['yahoo_' + symbol] = digest
        chart = json.loads(raw)['chart']['result'][0]
        quote = chart['indicators']['quote'][0]
        dates = [datetime.fromtimestamp(t, timezone.utc).date().isoformat() for t in chart['timestamp']]
        dates_by_symbol[symbol] = dates
        for i, date in enumerate(dates):
            values = {name: quote[name][i] for name in ('open', 'high', 'low', 'close', 'volume')}
            if any(value is None for value in values.values()):
                raise ValueError('missing original bar: ' + symbol + ':' + date)
            if symbol == 'SPY':
                benchmark.append(dict(date=date, benchmark_nav=values['close'] / quote['close'][0]))
            else:
                bars.append(dict(date=date, instrument_id=symbol,
                    raw_open=values['open'], raw_high=values['high'], raw_low=values['low'],
                    raw_close=values['close'], volume=values['volume'], halted=False,
                    available_at=source['retrieved_utc'], replay_available_at=clocks[date]['close']))
        if symbol == 'SPY':
            continue
        meta = chart['meta']
        listed = datetime.fromtimestamp(meta['firstTradeDate'], timezone.utc).date().isoformat()
        securities.append(dict(instrument_id=symbol, symbol=symbol, market='US', exchange='XNAS',
            asset_class='equity', currency='USD', security_type='common_stock',
            listing_date=listed, delisting_date=None, valid_from=listed, valid_to=None,
            available_at=source['retrieved_utc'], replay_available_at='2018-01-01T00:00:00Z',
            source_identity='YAHOO:' + symbol + ':' + str(meta['firstTradeDate']),
            evidence='EX_POST_YAHOO_METADATA:' + digest))
        split = split_receipts[symbol]
        if split['status'] != '200' or split['exit_code']:
            raise ValueError('split history retrieval failed: ' + symbol)
        split_raw = (splits / symbol / 'response.html').read_bytes()
        split_digest = sha256(split_raw).hexdigest()
        text = ' '.join(re.sub('<[^>]+>', ' ', split_raw.decode('utf-8')).split())
        match = re.search(r'The most recent stock split occurred on ([A-Za-z]+) (\d+)(?:st|nd|rd|th), (\d{4})', text)
        if not match:
            raise ValueError('explicit latest split history missing: ' + symbol)
        latest = datetime.strptime(' '.join(match.groups()), '%B %d %Y').date().isoformat()
        if latest >= dates[0]:
            raise ValueError('in-window split requires raw-price reconstruction: ' + symbol)
        hashes['split_history_' + symbol] = split_digest
        receipt = dividend_receipts[symbol]
        if receipt['http_status'] != '200' or receipt['exit_code']:
            raise ValueError('dividend retrieval failed: ' + symbol)
        dividend_raw = (dividends / receipt['file']).read_bytes()
        if sha256(dividend_raw).hexdigest() != receipt['sha256']:
            raise ValueError('dividend receipt mismatch: ' + symbol)
        hashes['nasdaq_dividends_' + symbol] = receipt['sha256']
        rows = json.loads(dividend_raw)['data']['dividends']['rows']
        if not rows:
            raise ValueError('dividend history is unavailable: ' + symbol)
        selected = []
        for row in rows:
            effective = datetime.strptime(row['exOrEffDate'], '%m/%d/%Y').date().isoformat()
            if not dates[0] <= effective <= dates[-1]:
                continue
            if row['type'] != 'Cash' or row['currency'] != 'USD':
                raise ValueError('unsupported dividend: ' + symbol + ':' + effective)
            pay = datetime.strptime(row['paymentDate'], '%m/%d/%Y').date().isoformat()
            amount = float(row['amount'].replace('$', '').replace(',', ''))
            selected.append(effective)
            actions.append(dict(event_id=symbol + ':dividend:' + effective,
                instrument_id=symbol, kind='cash_dividend', effective_date=effective,
                available_at=receipt['retrieved_at'], replay_available_at=clocks[effective]['open'],
                ratio=1., cash_per_share=amount, pay_date=pay, target_id=None,
                evidence='NASDAQ_DIVIDEND_HISTORY:' + receipt['sha256']))
        if len(selected) < 4 * 8:
            raise ValueError('incomplete eight-year quarterly dividend coverage: ' + symbol)
    dates = dates_by_symbol['SPY']
    if any(value != dates for value in dates_by_symbol.values()):
        raise ValueError('historical symbols have different sessions')
    expected = [s['date'] for s in sessions if dates[0] <= s['date'] <= dates[-1]]
    if dates != expected:
        raise ValueError('original bars do not cover the formal calendar')
    calendar_id = 'XNYS_EXCHANGE_CALENDARS_' + xcals.__version__
    values = dict(bars=bars, securities=securities, benchmark=benchmark, reference_observations={},
        calendar=dict(market='US', timezone='America/New_York', version=calendar_id, sessions=sessions),
        fees=dict(version='RESEARCH_ASSUMED_2BPS_V1', periods=[dict(start=dates[0],
            end=sessions[-1]['date'], commission_per_share=0., minimum=0., buy_bps=2.,
            sell_bps=2., sell_per_share=0., sell_maximum=0.)]),
        actions=dict(version='NASDAQ_DIVIDENDS_CMC_SPLITS_RETROSPECTIVE_V1',
            coverage_start=dates[0], coverage_end=dates[-1], instrument_ids=list(SYMBOLS), events=actions),
        historical_provenance=dict(schema_version=1, source_id='yahoo-nasdaq-cmc-fixed-three-2018-2025',
            data_version='retrospective-v1', clock_policy='EX_POST_SESSION_RECONSTRUCTION',
            universe_policy='FIXED_RETROSPECTIVE_SAMPLE', independent_prospective=False,
            source_receipts=hashes),
        definition=dict(schema_version=1, package_id='0' * 64, market='us_equity', symbols=list(SYMBOLS),
            window=dict(start=dates[61] + 'T00:00:00Z', end=dates[-1] + 'T23:59:00Z',
                        warmup_start=dates[0] + 'T00:00:00Z'),
            account=dict(initial_cash=100000., currency='USD'),
            execution=dict(schedule='previous_close_next_open', gross_cap=.8),
            evaluation=dict(benchmark='benchmark', periods_per_year=252, risk_free_rate=0.),
            data=dict(source_kind='HISTORICAL_REUSE',
                      source_id='yahoo-nasdaq-cmc-fixed-three-2018-2025', data_version='retrospective-v1'),
            output_level='standard'))
    output.mkdir(parents=True, exist_ok=False)
    for name, value in values.items():
        (output / (name + '.json')).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps(dict(sessions=len(dates), symbols=list(SYMBOLS), actions=len(actions),
                         calendar_id=calendar_id, benchmark='SPY unadjusted price return; no distributions',
                         universe='FIXED_RETROSPECTIVE_SAMPLE', independent_prospective=False)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('prices', 'dividends', 'splits', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    prepare(**vars(parser.parse_args()))
