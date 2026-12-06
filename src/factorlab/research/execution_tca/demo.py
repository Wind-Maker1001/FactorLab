"""Decision benchmark lineage from the existing Demo decision outbox."""
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import tempfile

from factorlab.trading.storage import decode
from .core import Benchmark
from .store import analyze_store, check_row_budget, readonly


class _DecisionIndex:
    def __init__(self, db):
        self.db = db

    def get(self, identity, default):
        row = self.db.execute('SELECT allocation,decision_at,price,price_at,source,lineage FROM decisions WHERE id=?',
                              (identity,)).fetchone()
        if row is None:
            return default
        from datetime import datetime
        allocation, decision_at, price, price_at, source, lineage = row
        return replace(default, allocation=allocation,
                       decision_at=datetime.fromisoformat(decision_at),
                       decision=Benchmark(Decimal(price), datetime.fromisoformat(price_at), source + ':' + lineage))


def analyze_demo(controller_path, portfolio_path, context, *, max_outbox_bytes=8 * 1024 * 1024):
    """Use only benchmarks carried by the order's original closed-bar decision.

    A bar event time is the strategy's declared decision benchmark time, not the
    CPU signal-completion time. No submission/arrival latency is inferred from it.
    """
    with readonly(controller_path) as source, tempfile.TemporaryDirectory(prefix='factorlab-tca-decision-') as directory:
        with closing(sqlite3.connect(str(Path(directory) / 'decisions.sqlite'))) as index:
            index.execute('CREATE TABLE decisions (id TEXT PRIMARY KEY,allocation TEXT,decision_at TEXT,'
                          'price TEXT,price_at TEXT,source TEXT,lineage TEXT)')
            check_row_budget(source, 'demo_instance_outbox', max_outbox_bytes)
            for payload, in source.execute('SELECT payload FROM demo_instance_outbox ORDER BY rowid'):
                item = decode(json.loads(payload))
                receipt = item['receipt']
                event = receipt['event']
                for intent in item['intents']:
                    observations = event['symbols'][intent.instrument_id]['observations']
                    bar = observations.get('closed_bar')
                    if bar is None:
                        continue
                    price_at = bar['effective_at']
                    decision_at = event['event_time']
                    # Observed-at belongs to the frozen input protocol. Never use
                    # a later snapshot quote or the order's reservation price.
                    if price_at > decision_at or bar['observed_at'] > decision_at:
                        continue
                    index.execute('INSERT INTO decisions VALUES(?,?,?,?,?,?,?)',
                                  (intent.client_order_id, receipt['binding']['allocation_id'],
                                   decision_at.isoformat(), str(bar['payload']['close']), price_at.isoformat(),
                                   bar['source'], receipt['input_identity']))
            index.commit()
            yield from analyze_store(portfolio_path, context, contexts=_DecisionIndex(index))
