"""Persisted Binance USD-M order and trade receipt associations."""
from decimal import Decimal
import json

from factorlab.errors import DataQualityError
from factorlab.trading.storage import dumps

ZERO = Decimal(0)


def receipt_mapping(adapter):
    """Return persisted order/query/trade associations, never inferred trades."""
    latest = {}
    for client_id, observed_at, payload in adapter.db.execute(
            'SELECT client_id,observed_at,payload FROM futures_receipts ORDER BY rowid'):
        latest[client_id] = dict(observed_at=observed_at, **json.loads(payload))
    mapping = []
    for client_id, receipt in latest.items():
        order, trades = receipt['order'], receipt['trades']
        quantity = sum((Decimal(t['qty']) for t in trades), ZERO)
        quote = sum((Decimal(t['quoteQty']) for t in trades), ZERO)
        fee = sum((Decimal(t['commission']) for t in trades), ZERO)
        snapshot = adapter.order(client_id)
        if (order['clientOrderId'] != client_id or str(order['orderId']) != snapshot.exchange_order_id
                or any(str(t['orderId']) != str(order['orderId']) or t['symbol'] != order['symbol']
                       or t['commissionAsset'] != 'USDT' for t in trades)
                or len({t['id'] for t in trades}) != len(trades)
                or quantity != Decimal(order['executedQty']) or quote != Decimal(order['cumQuote'])
                or quantity != snapshot.cumulative_filled_quantity or fee != snapshot.cumulative_fee):
            raise DataQualityError('persisted actual receipt differs from confirmed order')
        mapping.append(dict(client_order_id=client_id, order_id=str(order['orderId']),
            intent=json.loads(dumps(snapshot.intent)), observed_at=receipt['observed_at'],
            receipt_source=receipt.get('source', 'UNCLASSIFIED_LEGACY'), order_query=order,
            trades=trades, trade_ids=[t['id'] for t in trades], trade_quantity_sum=quantity,
            trade_quote_sum=quote, actual_fee=fee, fee_asset='USDT' if trades else None))
    return mapping

