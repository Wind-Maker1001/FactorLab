from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
import sqlite3

import pytest

from factorlab.integrations.binance_futures_trading import demo_instance_host as module
from factorlab.trading.storage import dumps, decode
from factorlab.trading.realtime import identity

@pytest.mark.parametrize('acknowledged,replay,other_binding,expected',[(False,False,False,1),(True,False,False,0),(True,True,False,1),(True,False,True,1),(True,False,'package',1)])
@pytest.mark.parametrize('state',['RUNNING','READY','WAITING_DATA','STRATEGY_FAILED'])
def test_collection_skips_only_exact_acknowledged_event(acknowledged,replay,other_binding,expected,state,monkeypatch):
    now=datetime(2026,12,3,15,0,30,tzinfo=timezone.utc)
    bar=SimpleNamespace(symbol='XRPUSDT',interval_seconds=60,closed_at=now-timedelta(seconds=30))
    event_id='bar:'+identity((60,bar.closed_at.isoformat(),['XRPUSDT']))
    db=sqlite3.connect(':memory:')
    db.execute('CREATE TABLE instance_dispatches(instance_id TEXT,version TEXT,watermark TEXT)')
    db.execute('CREATE TABLE demo_instance_inputs(instance_id TEXT,package_id TEXT,event_id TEXT,payload TEXT)')
    frozen={'original':'frozen-input'}
    db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',('one','package',event_id,dumps(frozen)))
    if acknowledged: db.execute('INSERT INTO instance_dispatches VALUES(?,?,?)',('other' if other_binding is True else 'one','other-package' if other_binding == 'package' else 'package',event_id))
    strategy=SimpleNamespace(spec=SimpleNamespace(data={'data_types':['closed_bar']},symbols=['XRPUSDT'],schedule={'kind':'interval','interval_seconds':60}))
    runtime=SimpleNamespace(strategy=strategy,package_id='package',store=SimpleNamespace(db=db))
    host=object.__new__(module.DemoInstanceHost)
    host.control=SimpleNamespace(desired=lambda:'RUNNING');host.runtime=object()
    host.instance_status={'one':{'state':state}}
    if state != 'RUNNING': expected=1
    host.freeze_bar=lambda value:value
    host.session=SimpleNamespace(_now=lambda:now)
    host.owner=SimpleNamespace(execution=SimpleNamespace(store=SimpleNamespace(db=db)),instances={'one':(runtime,None)})
    calls=[]
    host.deliver=lambda instance,event:calls.append((instance,event))
    monkeypatch.setattr(module,'durable_control_state',lambda _:None)
    host.closed_bar(bar,replay_acknowledged=replay)
    assert calls==[('one',frozen)]*expected
    assert decode(json.loads(db.execute('SELECT payload FROM demo_instance_inputs').fetchone()[0]))==frozen
    db.close()

