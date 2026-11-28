"""GET-only Alpaca Paper capability evidence; never constructs an execution adapter."""
import argparse
from datetime import datetime, timezone
import json

from factorlab.integrations.alpaca.http import AlpacaConfig, PaperHTTP


def collect(http, symbols):
    requests = []

    def get(path, **kwargs):
        requests.append(path)
        return http.request('GET', path, **kwargs)

    fields = ('status', 'currency', 'equity', 'cash', 'buying_power', 'regt_buying_power',
        'daytrading_buying_power', 'non_marginable_buying_power', 'initial_margin',
        'maintenance_margin', 'last_equity', 'multiplier', 'shorting_enabled',
        'pattern_day_trader', 'trading_blocked', 'account_blocked', 'trade_suspended_by_user',
        'transfers_blocked', 'long_market_value', 'short_market_value')
    account = get('/v2/account')
    asset_fields = ('symbol', 'class', 'status', 'tradable', 'fractionable', 'marginable',
        'shortable', 'easy_to_borrow', 'borrow_status', 'maintenance_margin_requirement')
    assets = []
    for symbol in symbols:
        row = get('/v2/assets/' + symbol)
        assets.append({key: row[key] for key in asset_fields if key in row})
    positions = get('/v2/positions')
    orders = get('/v2/orders', params={'status': 'open', 'limit': 500})
    return dict(evidence_kind='OFFICIAL_PAPER_GET_ONLY', observed_at=datetime.now(timezone.utc).isoformat(),
        account={key: account[key] for key in fields if key in account}, assets=assets,
        positions=[{key: row[key] for key in ('symbol', 'side', 'qty', 'qty_available',
            'avg_entry_price', 'current_price', 'market_value', 'unrealized_pl') if key in row}
            for row in positions],
        open_orders=[{key: row[key] for key in ('symbol', 'side', 'qty', 'filled_qty', 'status')
                      if key in row} for row in orders], clock=get('/v2/clock'),
        request_count=len(requests), methods={'GET': len(requests)},
        order_writes=0, account_writes=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--credential-file', required=True)
    parser.add_argument('--symbols', nargs='+', default=['SPY', 'IWM', 'TQQQ'])
    args = parser.parse_args()
    import re
    if any(re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,14}', symbol) is None for symbol in args.symbols):
        parser.error('US equity symbols required')
    print(json.dumps(collect(PaperHTTP(AlpacaConfig.from_file(args.credential_file)), args.symbols), indent=2))
