"""Public mainnet GET acquisition with raw receipts and explicit qualifications."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import pandas as pd
from factorlab.integrations.binance.client import PublicClient
from factorlab.integrations.binance.market import bars, completeness, funding, mark, paginate

STEP = 3_600_000
SYMBOLS = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'NVDAUSDT')


def save(path, value):
    path.write_text(json.dumps(value, indent=2, default=str) + '\n', encoding='utf-8')


def error(dataset, exc):
    return dict(dataset=dataset, type=type(exc).__name__, reason=str(exc), detail=traceback.format_exc())


class RecordingClient:
    """Keep successful pages for partial normalization after acquisition failure."""
    def __init__(self, client):
        self.client, self.rows = client, []

    def get(self, *args, **kwargs):
        page = self.client.get(*args, **kwargs)
        if isinstance(page, list):
            self.rows.extend(page)
        return page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    source = args.output / 'binance_public_mainnet'
    source.mkdir()
    receipts = source / 'receipts'
    receipts.mkdir()
    client = PublicClient(retries=0, timeout=30, max_requests=400, max_seconds=1800)
    now = pd.Timestamp(datetime.now(timezone.utc)).floor('ms')
    start = int((now.floor('h') - pd.DateOffset(years=3)).timestamp() * 1000)
    report = dict(local_started_utc=now.isoformat(), requested_start_utc=pd.Timestamp(start, unit='ms', tz='UTC').isoformat(),
                  python=sys.executable, python_version=sys.version, symbols={},
                  source='https://fapi.binance.com/fapi/v1/',
                  rules_scope='CURRENT_SNAPSHOT_ONLY; historical execution is a conditional assumption, not historical rule verification',
                  oos_scope='NOT_FRESH_INDEPENDENT_OOS; acquisition does not establish unseen strategy evaluation',
                  boundaries=['NO_LIVE_MONEY', 'PIT_UNVERIFIED', 'FORMAL_ADMISSION_BLOCKED'])
    contracts, official_time = {}, None
    try:
        exchange = client.get('exchangeInfo', archive=receipts)
        save(source / 'exchange_info.json', exchange)
        contracts = {row['symbol']: row for row in exchange['symbols']}
        if exchange.get('serverTime', 0) > 0:
            official_time = int(exchange['serverTime'])
    except Exception as exc:
        report['exchange_info_error'] = error('exchangeInfo', exc)
    for symbol in SYMBOLS:
        destination = source / symbol
        destination.mkdir()
        result = dict(errors=[], current_rules_available=symbol in contracts, historical_rules_verified=False,
                      fresh_independent_oos=False)
        report['symbols'][symbol] = result
        contract = contracts.get(symbol)
        if contract is not None:
            save(destination / 'current_rules.json', contract)
            result.update(onboard_time=contract['onboardDate'],
                          onboard_utc=pd.Timestamp(contract['onboardDate'], unit='ms', tz='UTC').isoformat(),
                          contract_type=contract['contractType'], current_status=contract['status'])
        else:
            result['rules_reason'] = 'symbol absent from current exchangeInfo or snapshot unavailable'
        cutoff = min(int(now.timestamp() * 1000), official_time or int(now.timestamp() * 1000))
        result['cutoff_basis'] = 'local UTC and exchangeInfo serverTime' if official_time else 'local UTC; official clock unavailable'
        try:
            premium = client.get('premiumIndex', {'symbol': symbol}, archive=receipts)
            save(destination / 'premium_index.json', premium)
            mark(premium, symbol).to_parquet(destination / 'mark_snapshot.parquet', index=False)
            cutoff = min(int(now.timestamp() * 1000), int(premium['time']))
            result['official_snapshot_utc'] = pd.Timestamp(premium['time'], unit='ms', tz='UTC').isoformat()
            result['cutoff_basis'] = 'minimum of local UTC and official premiumIndex time'
        except Exception as exc:
            result['errors'].append(error('premiumIndex', exc))
        end = cutoff // STEP * STEP
        result['end_exclusive_utc'] = pd.Timestamp(end, unit='ms', tz='UTC').isoformat()
        for endpoint, filename in [('klines', 'bars_1h'), ('fundingRate', 'funding')]:
            recording, succeeded = RecordingClient(client), False
            try:
                paginate(recording, endpoint, symbol=symbol, start=start, end=end, archive=receipts,
                         interval='1h' if endpoint == 'klines' else None)
                succeeded = True
            except Exception as exc:
                result['errors'].append(error(endpoint, exc))
            try:
                frame = (bars(recording.rows, start, end, STEP, cutoff) if endpoint == 'klines'
                         else funding(recording.rows, symbol, start, end))
                frame.to_parquet(destination / (filename + '.parquet'), index=False)
                info = dict(rows=len(frame), pagination_finished=succeeded,
                            schema={key: str(value) for key, value in frame.dtypes.items()})
                if len(frame):
                    column = 'open_time' if endpoint == 'klines' else 'funding_time'
                    info.update(first_utc=frame[column].min().isoformat(), last_utc=frame[column].max().isoformat())
                if endpoint == 'klines' and contract is not None:
                    info['coverage'] = completeness(frame, start, end, STEP, cutoff, int(contract['onboardDate']))
                    info['full_three_year_window'] = bool(succeeded and info['coverage']['complete'] and int(contract['onboardDate']) <= start)
                if endpoint == 'fundingRate':
                    info['mark_price_nonnull_rows'] = int(frame.mark_price.notna().sum())
                    info['coverage'] = 'OBSERVED_EVENTS_ONLY; NO_ASSUMED_SCHEDULE; NO_FILL'
                if contract is not None and len(frame):
                    column = 'open_time' if endpoint == 'klines' else 'funding_time'
                    info['records_before_current_onboard'] = int((frame[column].astype('int64') // 1_000_000 < int(contract['onboardDate'])).sum())
                    if info['records_before_current_onboard']:
                        result['errors'].append(dict(dataset=filename, type='IdentityChronologyReviewRequired',
                                                     reason='Official historical records precede current exchangeInfo onboardDate; retained without rewriting identity history'))
                result[filename] = info
            except Exception as exc:
                result['errors'].append(error(filename + '_normalization', exc))
        result['research_data_eligible'] = bool(result.get('bars_1h', {}).get('rows', 0) and result.get('funding', {}).get('rows', 0)
                                                and result['current_rules_available'] and not result['errors']
                                                and result.get('bars_1h', {}).get('coverage', {}).get('complete', False))
        save(destination / 'qualification.json', result)
        save(source / 'qualification_manifest.json', report)
        print(json.dumps({'symbol': symbol, **result}, default=str), flush=True)
    report.update(local_finished_utc=datetime.now(timezone.utc).isoformat(), http_attempts=client.attempts,
                  http_status_counts=client.status_counts)
    save(source / 'qualification_manifest.json', report)
    print(json.dumps({'output': str(args.output), 'http_attempts': client.attempts, 'http_status_counts': client.status_counts}), flush=True)


if __name__ == '__main__':
    main()
