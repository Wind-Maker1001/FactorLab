from contextlib import closing
from dataclasses import replace
import json

import pytest

from factorlab.trading.storage import PaperStore, decode, dumps
from factorlab.strategies.grid_execution import _fingerprint
from tests.research.test_grid_paper import setup, observe, submit
from tests.trading.test_paper_control import controller, intent, NOW
from factorlab.trading.paper import Quote
from decimal import Decimal as D


def test_migrate_complete_snapshot_reopen_and_sql_projection(tmp_path):
    path = tmp_path / 'paper.sqlite'
    control = controller(path)
    control.submit(intent('old'))
    expected = control.store.load()
    control.store.close()
    with closing(PaperStore(path, continuous_capacity=True)) as store:
        assert dumps(store.load()) == dumps(expected)
        raw = store.db.execute('SELECT version,payload FROM snapshot WHERE id=1').fetchone()
        assert dumps(decode(json.loads(raw[1]))) == dumps(expected)
    with closing(PaperStore(path)) as store:
        assert store.continuous_capacity
        assert dumps(store.load()) == dumps(expected)


def test_incremental_changes_rollback_delete_and_reorder(tmp_path):
    path = tmp_path / 'paper.sqlite'
    control = controller()
    control.submit(intent('first'))
    control.submit(intent('second'))
    state = control.store.load()
    control.store.close()
    with closing(PaperStore(path, continuous_capacity=True)) as store:
        store.save(state)
        original = dumps(store.load())
        before = store.db.total_changes
        store.save(state)
        # An unchanged history writes only the hot snapshot row.
        assert store.db.total_changes - before == 1
        with pytest.raises(RuntimeError, match='rollback'):
            with store.transaction():
                changed = store.load()
                del changed.orders['first']
                changed.cash['USD'] += D(1)
                store.save(changed)
                store.record_metadata('rolled-back', {'value': 1})
                raise RuntimeError('rollback')
        assert dumps(store.load()) == original
        assert store.event_payload('rolled-back') is None
        changed = store.load()
        changed.orders = dict(reversed(tuple(changed.orders.items())))
        store.save(changed)
        assert tuple(store.load().orders) == ('second', 'first')
        del changed.orders['first']
        del changed.confirmations['first']
        store.save(changed)
    with closing(PaperStore(path)) as store:
        assert tuple(store.load().orders) == ('second',)
        assert tuple(store.load().confirmations) == ('second',)


def test_sql_update_and_other_store_invalidate_cached_projection(tmp_path):
    path = tmp_path / 'paper.sqlite'
    control = controller()
    control.submit(intent('one'))
    state = control.store.load()
    control.store.close()
    with closing(PaperStore(path, continuous_capacity=True)) as first:
        first.save(state)
        with closing(PaperStore(path)) as second:
            changed = second.load()
            changed.orders['one'] = replace(changed.orders['one'], reservation_price=D(123))
            changed.cash['USD'] += D(1)
            second.save(changed)
            assert dumps(first.load()) == dumps(changed)
            changed.quotes['TEST'] = Quote('TEST', D(124), NOW)
            first.db.execute('UPDATE snapshot SET payload=? WHERE id=1', (dumps(changed),))
            assert dumps(second.load()) == dumps(changed)
            assert dumps(first.load()) == dumps(changed)


def test_save_without_reload_replaces_other_connections_history(tmp_path):
    path = tmp_path / 'paper.sqlite'
    control = controller()
    control.submit(intent('one'))
    original = control.store.load()
    control.store.close()
    with closing(PaperStore(path, continuous_capacity=True)) as first:
        first.save(original)
        with closing(PaperStore(path)) as second:
            changed = second.load()
            changed.orders['one'] = replace(changed.orders['one'], reservation_price=D(123))
            changed.orders['other'] = changed.orders['one']
            second.save(changed)
            first.save(original)
            assert dumps(first.load()) == dumps(original)
            assert dumps(second.load()) == dumps(original)


def test_load_keeps_core_and_history_in_one_read_snapshot(tmp_path):
    path = tmp_path / 'paper.sqlite'
    control = controller()
    control.submit(intent('one'))
    original = control.store.load()
    control.store.close()
    with closing(PaperStore(path, continuous_capacity=True, research_wal=True)) as first:
        first.save(original)
        with closing(PaperStore(path)) as second:
            changed = second.load()
            changed.cash['USD'] += D(10)
            changed.orders['one'] = replace(changed.orders['one'], reservation_price=D(123))
            first._cached_state = None

            def interleave(statement):
                if statement.startswith('SELECT kind,identity,ordinal,payload'):
                    second.save(changed)

            first.db.set_trace_callback(interleave)
            assert dumps(first.load()) == dumps(original)
            first.db.set_trace_callback(None)
            assert dumps(first.load()) == dumps(changed)


def test_open_bounded_store_can_save_after_another_connection_migrates(tmp_path):
    path = tmp_path / 'paper.sqlite'
    control = controller(path)
    control.submit(intent('one'))
    original = control.store.load()
    with closing(PaperStore(path, continuous_capacity=True)) as migrated:
        original.cash['USD'] += D(10)
        control.store.save(original)
        assert dumps(migrated.load()) == dumps(original)
    control.store.close()


def test_schema_migration_and_records_roll_back_together(tmp_path, monkeypatch):
    path = tmp_path / 'paper.sqlite'
    control = controller(path)
    control.submit(intent('one'))
    expected = dumps(control.store.load())
    control.store.close()
    original = PaperStore._save_incremental

    def fail(self, state):
        original(self, state)
        raise RuntimeError('migration interrupted')

    with monkeypatch.context() as local:
        local.setattr(PaperStore, '_save_incremental', fail)
        with pytest.raises(RuntimeError, match='migration interrupted'):
            PaperStore(path, continuous_capacity=True)
    with closing(PaperStore(path)) as store:
        assert not store.continuous_capacity
        assert store.event_payload('paper-store:continuous-capacity') is None
        assert dumps(store.load()) == expected


def test_version_four_checkpoint_restores_and_upgrades_on_command(tmp_path):
    path = tmp_path / 'grid.sqlite'
    grid, control, clock = setup(path)
    observe(grid, control, clock, 0, 100)
    submit(grid, control)
    with control.store.transaction():
        state = control.store.load()
        saved = state.runtime['grid_execution']
        payload = saved['checkpoint']
        payload['version'] = 4
        payload['authority'] = grid._authority(state, control.store.event_cursor(), legacy=True)
        saved['revision'] = _fingerprint(payload)
        control.store.save(state)
    control.store.close()
    restored, control, clock = setup(path)
    restored.restore(control)
    assert restored.delivery == grid.delivery
    restored.reconcile_paper(control, delivery=restored.delivery + 1)
    assert control.store.load().runtime['grid_execution']['checkpoint']['version'] == 5
    control.store.close()


def test_authority_pages_track_middle_tail_deletion_and_reordering(tmp_path):
    grid, control, clock = setup(tmp_path / 'grid.sqlite')
    observe(grid, control, clock, 0, 100)
    key = submit(grid, control)
    state = control.store.load()
    record, confirmation = state.orders[key], state.confirmations[key]
    state.orders = {f'order-{i}': record for i in range(130)}
    state.confirmations = {key: confirmation for key in state.orders}
    cursor = control.store.event_cursor()
    original = grid._authority(state, cursor)
    for changed_key in ('order-63', 'order-64', 'order-129'):
        changed = dict(state.orders)
        changed[changed_key] = replace(record, reservation_price=D(123))
        state.orders = changed
        altered = grid._authority(state, cursor)
        assert altered != original
        grid._authority_order_cache.clear()
        grid._authority_pages.clear()
        assert grid._authority(state, cursor) == altered
        state.orders[changed_key] = record
        assert grid._authority(state, cursor) == original
    state.orders = dict(reversed(tuple(state.orders.items())))
    reordered = grid._authority(state, cursor)
    assert reordered != original
    del state.orders['order-64']
    deleted = grid._authority(state, cursor)
    assert deleted != reordered
    grid._authority_order_cache.clear()
    grid._authority_pages.clear()
    assert grid._authority(state, cursor) == deleted
    control.store.close()


def test_cached_authority_still_rejects_changed_historical_order(tmp_path):
    path = tmp_path / 'grid.sqlite'
    grid, control, clock = setup(path)
    observe(grid, control, clock, 0, 100)
    key = submit(grid, control)
    grid.fill_paper(control, key, D(2), D(90), delivery=grid.delivery + 1)
    with control.store.transaction():
        state = control.store.load()
        state.orders[key] = replace(state.orders[key], reservation_price=D(99))
        control.store.save(state)
    with pytest.raises(ValueError, match='authority reconciliation'):
        observe(grid, control, clock, 1, 100)
    control.store.close()
