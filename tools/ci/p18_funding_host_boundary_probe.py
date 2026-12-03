"""Compare a Funding Carry historical host boundary in explicitly selected source trees."""
import argparse
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source-root', type=Path, required=True)
inputs = parser.add_mutually_exclusive_group(required=True)
inputs.add_argument('--config', type=Path)
inputs.add_argument('--package-manifest', type=Path)
parser.add_argument('--output-dir', type=Path, required=True)
args = parser.parse_args()
args.output_dir.mkdir(parents=True, exist_ok=False)
sys.path.insert(0, str(args.source_root.resolve()))
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import sqlite3
from types import SimpleNamespace
from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
from factorlab.strategies.funding_carry_runtime import FundingCarryStrategy
from factorlab.trading.storage import dumps
from factorlab.trading.strategy import ClosedBar

if args.package_manifest is not None:
    manifest = json.loads(args.package_manifest.read_text())
    configuration = manifest['configuration']
    package_id = manifest['package_id']
else:
    configuration = dict(account_id='demo', research_config=json.loads(args.config.read_text()),
                         execution_budget_usdt='1000')
    package_id = 'fixed-package'
strategy = FundingCarryStrategy(**configuration)
account_id = configuration['account_id']
start = datetime(2026, 12, 1, tzinfo=timezone.utc)
end = start + timedelta(hours=24)
db = sqlite3.connect(':memory:')
db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
db.execute('CREATE TABLE demo_strategy_observations(symbol,kind,observed_at,payload)')
for symbol in strategy.spec.symbols:
    for index in range(24):
        opened = start + timedelta(hours=index)
        bar = ClosedBar(symbol, opened, opened + timedelta(hours=1),
                        *[Decimal('100')]*4, Decimal('10'), 3600, SOURCE,
                        quote_volume=Decimal('10000000'))
        db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                   (symbol, 3600, bar.closed_at.isoformat(), dumps(asdict(bar))))
    settlement = dict(observed_at=end, effective_at=start+timedelta(hours=8), source=SOURCE,
        payload=dict(event_id=symbol+':settlement', funding_rate=Decimal('.001'), mark_price=Decimal('100')))
    db.execute('INSERT INTO demo_strategy_observations VALUES(?,?,?,?)',
               (symbol, 'funding_settlement', end.isoformat(), dumps(settlement)))
events, decisions, checkpoint = [], [], [{}]
def deliver(_, event):
    decision = strategy.decide(event, checkpoint[0])
    assert not decision.targets and not decision.orders and not decision.cancellations
    checkpoint[0] = decision.state
    events.append(event)
    decisions.append(asdict(decision))
    return {}
runtime = SimpleNamespace(package_id=package_id, strategy=strategy,
                          store=SimpleNamespace(binding=lambda: {'account_id':account_id}))
host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(
    store=SimpleNamespace(db=db, transaction=lambda:db))),
    session=SimpleNamespace(_now=lambda:end+timedelta(seconds=5), status=lambda:{}),
    instance_status={}, _allocation=lambda *_:{}, deliver=deliver)
warmup = DemoHistoryWarmup(host)
warmup.funding_ready.update(strategy.spec.symbols)
db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?,?)',
           ('one',package_id,start.isoformat(),end.isoformat(),start.isoformat()))
for _ in range(10):
    if warmup.ready('one', runtime):
        break
    warmup.step('one', runtime)
assert warmup.ready('one', runtime)
(args.output_dir / 'host-boundary.json').write_text(
    dumps(dict(package_id=package_id, configuration=configuration,
               events=events, decisions=decisions, checkpoint=checkpoint[0])))
db.close()
print(json.dumps(dict(events=len(events),decisions=len(decisions),symbols=len(strategy.spec.symbols))))
