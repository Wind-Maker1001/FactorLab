"""Freeze a legacy supplemental chunk, then resume it in another process/runtime."""
import sys
sys.path.insert(0, sys.argv[1])
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from time import monotonic
from types import SimpleNamespace
from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.trading.storage import dumps, decode

root = Path(sys.argv[2])
mode = sys.argv[3]
start = datetime(2026, 12, 1, tzinfo=timezone.utc)
end = start + timedelta(hours=1)
event = dict(event_id='warmup:legacy', event_time=end+timedelta(hours=1), historical=True)
db = sqlite3.connect(root / 'legacy.sqlite3')
if mode == 'freeze':
    db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
    db.execute('CREATE TABLE demo_strategy_observations(symbol,kind,observed_at,payload)')
    observation = dict(observed_at=end, effective_at=start+timedelta(minutes=30),
                       source='official', payload=dict(funding_rate='0.001'))
    db.execute('INSERT INTO demo_strategy_observations VALUES(?,?,?,?)',
               ('A','funding_forecast',end.isoformat(),dumps(observation)))
store = SimpleNamespace(db=db, transaction=lambda:db)
runtime = SimpleNamespace(package_id='unchanged', strategy=SimpleNamespace(spec=SimpleNamespace(
    symbols=['A'],data=dict(data_types=['closed_bar','funding_forecast'], history_limit=1))))
calls = []
def deliver(_, value):
    frozen = db.execute('SELECT payload FROM demo_instance_inputs WHERE event_id=?',
                        (value['event_id'],)).fetchone()
    if mode == 'freeze':
        with db:
            db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
                       ('one','unchanged',value['event_id'],dumps(value)))
        (root/'frozen-event.json').write_text(dumps(value))
        raise InterruptedError('process interrupted after durable input, before progress')
    assert frozen is not None
    assert dumps(value) == frozen[0] == (root/'frozen-event.json').read_text()
    calls.append(value)
    return {}
host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(store=store)),
                       instance_status={},deliver=deliver)
warmup = DemoHistoryWarmup(host)
if mode == 'freeze':
    with db:
        db.execute('INSERT INTO demo_history_warmup_batches VALUES(?,?,?,?,?,?,?)',
                   ('one','unchanged',event['event_id'],dumps(event),1,0,0))
    try:
        warmup._supplemental('one',runtime,event,start,end,monotonic()+5)
    except InterruptedError:
        pass
    else:
        raise AssertionError('legacy chunk not frozen')
else:
    before = db.execute('SELECT payload FROM demo_history_warmup_batches').fetchone()[0]
    assert 'warmup_forecast_time_basis' not in decode(json.loads(before))
    assert warmup._supplemental('one',runtime,event,start,end,monotonic()+5)
    assert len(calls) == 1
    assert warmup._supplemental('one',runtime,event,start,end,monotonic()+5)
    assert len(calls) == 1
    assert db.execute('SELECT payload FROM demo_history_warmup_batches').fetchone()[0] == before
    print('legacy chunk identical across process/runtime restart; duplicate delivery absent')
db.close()
