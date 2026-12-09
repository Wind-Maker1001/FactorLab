"""Research-only FIFO attribution of authoritative long-only Paper fills."""
import csv
from datetime import datetime
import json
from pathlib import Path

from factorlab.trading.storage import PaperStore


from factorlab.trading.fifo import D, ZERO, _economics, attribute_events


def attribution(directory):
    """Return Decimal-valued ``summary``, FIFO ``matches`` and BUY-fill ``lots``.

    A lot is one authoritative BUY fill, not an order or a matched fragment.
    Only fully consumed lots untouched by RISK_EXIT count as grid_cycles.
    Normal-sell portions of incomplete/contaminated lots remain in normal_sell
    economics, but never enter completed_cycle economics. Slippage is embedded
    in fill prices: reference_gross - fees - slippage equals net.
    Funding is not booked or inferred. Endowed inventory is not a BUY cycle.
    """
    directory = Path(directory)
    result = json.loads((directory/'result.json').read_text(encoding='utf-8'))
    with (directory/'trades.csv').open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    with (directory/'daily.csv').open(newline='', encoding='utf-8') as stream:
        daily = list(csv.DictReader(stream))
    closes = {datetime.fromisoformat(row['date']): D(row['close']) for row in daily}
    store = PaperStore(directory/'paper.sqlite')
    try:
        events = [event for _, event in store.order_events() if event.fill_price is not None]
        funding = [event for _, event in store.funding_events()] if hasattr(store, 'funding_events') else []
        state = store.load()
    finally:
        store.close()
    return attribute_events(result, rows, closes, events, state, funding_events=funding or None)


