"""TCA projection of existing Funding Carry execution captures."""
import csv
from datetime import datetime
from decimal import Decimal as D
import json
from pathlib import Path

from factorlab.trading.contracts import Market, OrderEvent, OrderIntent, OrderStatus, OrderType, Side
from .core import Benchmark, Context, Observation, analyze_order


def analyze_funding_capture(capture, *, max_orders_bytes=32 * 1024 * 1024):
    """Match admitted wallet intents to fill rows, not unsubmitted target demand.

    reference_price is the replay's execution reference, not a historical signal
    decision price. Precision/participation shortfall is retained separately.
    """
    capture = Path(capture)
    path = capture / 'orders.json'
    if path.stat().st_size > max_orders_bytes:
        raise ValueError('capture intent file exceeds byte budget')
    orders = json.loads(path.read_text(encoding='utf-8'))
    with (capture / 'fills.csv').open(encoding='utf-8', newline='') as stream:
        for ordinal, (raw, fill) in enumerate(zip(orders, csv.DictReader(stream), strict=True)):
            intent = OrderIntent(Market(raw['market']), raw['instrument_id'], Side(raw['side']),
                                 OrderType(raw['order_type']), D(raw['quantity']),
                                 None if raw['limit_price'] is None else D(raw['limit_price']),
                                 raw['client_order_id'], raw['time_in_force'], raw['position_side'], raw['reduce_only'])
            if (intent.instrument_id != fill['symbol'] or intent.side.value != fill['side'] or
                    intent.quantity != D(fill['quantity'])):
                raise ValueError('capture fill does not match original intent')
            at = datetime.fromisoformat(fill['timestamp'])
            event = OrderEvent(intent.client_order_id, None, OrderStatus.FILLED, intent.quantity,
                               D(fill['price']), at, 'funding-carry-replay', f'capture-fill:{ordinal}', D(fill['fee']))
            context = Context('funding-replay-account', 'funding-carry', None, 'USDT', 'HISTORICAL_REPLAY',
                              'existing-funding-capture', fill_history_complete=True, arrival=Benchmark(D(fill['reference_price']), at,
                              'multi_mechanism_execution:execution_reference'))
            result = analyze_order(intent, [Observation(event)], context)
            result['unsubmitted_target_shortfall_quantity'] = D(fill['unfilled'])
            result['replay_reason'] = fill['reason']
            yield result
