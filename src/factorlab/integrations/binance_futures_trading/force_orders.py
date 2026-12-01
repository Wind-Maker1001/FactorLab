"""Bounded force-order evidence acquisition with durable inclusive coverage."""
from contextlib import nullcontext
from dataclasses import asdict
import json

from factorlab.trading.realtime import identity
from factorlab.trading.storage import dumps
from factorlab.errors import DataQualityError
from factorlab.integrations.binance.market import symbol_name
from .account import instant
from .intervention import ExchangeInterventionFact


KINDS = ('LIQUIDATION', 'ADL')


def force_order_fact(account_id, kind, row):
    if kind not in KINDS or not isinstance(row, dict):
        raise DataQualityError('invalid force-order evidence')
    symbol = symbol_name(row.get('symbol'))
    for key in ('orderId', 'time', 'updateTime'):
        if type(row.get(key)) is not int or row[key] < (1 if key == 'orderId' else 0):
            raise DataQualityError('invalid force-order ' + key)
    if row['updateTime'] < row['time']:
        raise DataQualityError('force-order update precedes creation')
    client_id = row.get('clientOrderId')
    if client_id is not None and not isinstance(client_id, str):
        raise DataQualityError('invalid force-order client identity')
    return ExchangeInterventionFact(
        account_id=account_id,
        event_id='binance-force-order:' + identity((account_id, symbol, str(row['orderId']),
                                                   str(row['updateTime']))),
        symbol=symbol, exchange_order_id=str(row['orderId']), event_time=instant(row['time']),
        kind=kind, source='/fapi/v1/forceOrders', order_client_id=client_id,
        income_tran_id=None, income_type=None, trade_id=None, asset=None, amount=None,
        evidence=(('autoCloseType', kind), ('raw', json.dumps(row, sort_keys=True,
                   separators=(',', ':'), allow_nan=False))))


def collect_force_orders(adapter, *, start_ms, end_ms, symbol=None, max_requests=256, refresh=False):
    """Acquire both categories; completed leaves survive failures and process restart.

    Coverage is only the explicit inclusive interval, not an all-history claim.
    Saturated milliseconds and request-budget exhaustion fail without covering that leaf.
    """
    if (type(start_ms) is not int or type(end_ms) is not int
            or not 0 <= start_ms <= end_ms or type(max_requests) is not int or max_requests < 1):
        raise DataQualityError('invalid force-order acquisition bounds')
    symbol = None if symbol is None else symbol_name(symbol)
    adapter._validate_network_identity()
    db = adapter.db
    db.execute('CREATE TABLE IF NOT EXISTS futures_force_order_coverage ('
               'kind TEXT NOT NULL, symbol TEXT NOT NULL, start_ms INTEGER NOT NULL, '
               'end_ms INTEGER NOT NULL, PRIMARY KEY(kind,symbol,start_ms,end_ms))')
    requests = 0
    for kind in KINDS:
        covered = db.execute('SELECT start_ms,end_ms FROM futures_force_order_coverage '
                             'WHERE kind=? AND symbol=? ORDER BY start_ms,end_ms',
                             (kind, symbol or '')).fetchall()
        pending = []
        cursor = start_ms
        for left, right in (() if refresh else covered):
            if right < cursor or left > end_ms:
                continue
            if left > cursor:
                pending.append((cursor, left - 1))
            cursor = max(cursor, right + 1)
        if cursor <= end_ms:
            pending.append((cursor, end_ms))
        while pending:
            left, right = pending.pop()
            if requests >= max_requests:
                raise DataQualityError('force-order request budget exhausted')
            params = dict(autoCloseType=kind, startTime=left, endTime=right, limit=100)
            if symbol is not None:
                params['symbol'] = symbol
            rows = adapter.client.request('GET', '/fapi/v1/forceOrders', params)
            requests += 1
            if not isinstance(rows, list) or len(rows) > 100:
                raise DataQualityError('invalid force-order response')
            facts = []
            for row in rows:
                fact = force_order_fact(adapter.account_id, kind, row)
                if not left <= row['time'] <= right or (symbol is not None and fact.symbol != symbol):
                    raise DataQualityError('force-order response outside requested scope')
                facts.append(fact)
            if len(rows) == 100:
                if left == right:
                    raise DataQualityError('force-order millisecond saturated; coverage unproven')
                middle = (left + right) // 2
                pending.extend(((middle + 1, right), (left, middle)))
                continue
            context = nullcontext() if db.in_transaction else adapter.store.transaction()
            with context:
                for fact in facts:
                    payload = dumps(asdict(fact))
                    saved = db.execute('SELECT payload FROM futures_interventions WHERE id=?',
                                       (fact.event_id,)).fetchone()
                    if saved is not None and saved[0] != payload:
                        raise DataQualityError('exchange intervention identity conflict')
                    db.execute('INSERT OR IGNORE INTO futures_interventions VALUES(?,?,?)',
                               (fact.event_id, fact.event_time.isoformat(), payload))
                db.execute('INSERT OR IGNORE INTO futures_force_order_coverage VALUES(?,?,?,?)',
                           (kind, symbol or '', left, right))
    return dict(start_ms=start_ms, end_ms=end_ms, symbol=symbol, complete=True, requests=requests)
