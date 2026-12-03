from decimal import Decimal
import sqlite3

import pytest

from factorlab.trading import Market
from factorlab.trading.storage import PaperStore, dumps
from factorlab.trading.contracts import OrderIntent, Side, OrderType
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.integrations.binance_futures_trading.demo_grid_context import native_orders as project

class Store(PaperStore):
    def __init__(self, path):
        super().__init__(path)
        self.db.execute('CREATE TABLE IF NOT EXISTS demo_instance_outbox(id TEXT PRIMARY KEY,payload TEXT,completed INTEGER DEFAULT 0)')

binding = dict(account_id='DEMO:test', instance_id='one', allocation_id='allocation', market='BINANCE_USDM', strategy_id='grid')
def intent(client):
    return OrderIntent(Market.BINANCE_USDM, 'XRPUSDT', Side.BUY, OrderType.LIMIT, Decimal('6.3'), Decimal('0.8'), client)
def append(store, key, *, owner=binding, package='package', native='native', client='actual'):
    payload = dict(receipt=dict(binding=owner, package_id=package,
        decision=dict(kind='orders', orders=[intent(native)])), intents=[intent(client)])
    store.db.execute('INSERT INTO demo_instance_outbox(id,payload) VALUES(?,?)', (key,dumps(payload)))
    store.db.commit()

def test_incremental_reopen_and_completion_update(tmp_path):
    path=tmp_path/'controller.sqlite'; store=Store(path)
    append(store,'first')
    assert project(store,binding,'package') == {'native':'actual'}
    store.db.execute('UPDATE demo_instance_outbox SET completed=1'); store.db.commit()
    store.db.close(); store=Store(path)
    append(store,'second',native='next',client='next-actual')
    assert project(store,dict(reversed(list(binding.items()))),'package') == {'native':'actual','next':'next-actual'}
    traced=[]; store.db.set_trace_callback(traced.append)
    assert project(store,binding,'package') == {'native':'actual','next':'next-actual'}
    assert any('WHERE rowid>2' in sql for sql in traced)
    store.close()

def test_full_binding_and_package_isolation(tmp_path):
    store=Store(tmp_path/'controller.sqlite')
    append(store,'first')
    append(store,'other',owner=dict(binding,allocation_id='other'),client='other')
    append(store,'version',package='other',client='version')
    assert project(store,binding,'package') == {'native':'actual'}
    assert project(store,dict(binding,allocation_id='other'),'package') == {'native':'other'}
    assert project(store,binding,'other') == {'native':'version'}
    store.close()

def test_conflict_rolls_back_mapping_and_cursor(tmp_path):
    store=Store(tmp_path/'controller.sqlite'); append(store,'first')
    project(store,binding,'package')
    append(store,'valid',native='next',client='next')
    append(store,'conflict',client='different')
    with pytest.raises(SafetyBlocked,match='multiple account orders'):
        project(store,binding,'package')
    assert store.db.execute('SELECT position FROM demo_native_order_cursor').fetchone()==(1,)
    assert store.db.execute('SELECT count(*) FROM demo_native_order_projection').fetchone()==(1,)
    store.close()

def test_sqlite_backup_restore_preserves_history_and_projection(tmp_path):
    store=Store(tmp_path/'controller.sqlite')
    append(store,'first')
    original=list(store.db.execute('SELECT rowid,id,payload,completed FROM demo_instance_outbox'))
    assert project(store,binding,'package') == {'native':'actual'}
    assert list(store.db.execute('SELECT rowid,id,payload,completed FROM demo_instance_outbox')) == original
    restored_path=tmp_path/'restored.sqlite'
    with sqlite3.connect(restored_path) as target:
        store.db.backup(target)
    store.db.close()
    restored=Store(restored_path)
    assert project(restored,binding,'package') == {'native':'actual'}
    append(restored,'second',native='next',client='next-actual')
    assert project(restored,binding,'package') == {'native':'actual','next':'next-actual'}
    assert list(restored.db.execute('SELECT rowid,id,payload,completed FROM demo_instance_outbox WHERE rowid=1')) == original
    restored.db.execute('DROP TABLE demo_native_order_projection')
    restored.db.execute('DROP TABLE demo_native_order_cursor')
    assert project(restored,binding,'package') == {'native':'actual','next':'next-actual'}
    restored.db.close()

