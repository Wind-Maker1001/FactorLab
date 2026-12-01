from decimal import Decimal as D
import json

import pytest

from factorlab.trading.ledger_reducers import reduce_portfolio_event
from tests.trading.test_futures_signed_portfolio import engine


def test_budget_amendment_preserves_economics_and_identity(tmp_path):
    exchange, store, executor = engine(tmp_path)
    try:
        policy = store.capital_policy
        before = store.allocation('demo', 'alpha')
        original = store.db.execute('SELECT currency,fee_rate,mode FROM capital_accounts').fetchone()
        policy.amend_budget(account_id='demo', event_id='increase', expected_budget=D(1000), budget=D(1010))
        policy.amend_budget(account_id='demo', event_id='increase', expected_budget=D(1000), budget=D(1010))
        assert store.db.execute('SELECT budget FROM capital_accounts').fetchone()[0] == '1010'
        assert store.db.execute('SELECT currency,fee_rate,mode FROM capital_accounts').fetchone() == original
        assert store.allocation('demo', 'alpha') == before
        assert exchange.wallet == D(1000)
        assert store.db.execute('SELECT COUNT(*) FROM capital_balances').fetchone()[0] == 0
        with pytest.raises(ValueError, match='identity conflicts'):
            policy.amend_budget(account_id='demo', event_id='increase', expected_budget=D(1000), budget=D(1020))
        with pytest.raises(ValueError, match='predecessor'):
            policy.amend_budget(account_id='demo', event_id='stale', expected_budget=D(1000), budget=D(1020))
        with pytest.raises(ValueError, match='increased budget'):
            policy.amend_budget(account_id='demo', event_id='too-small', expected_budget=D(1010), budget=D(99))
    finally:
        store.close()


def test_owner_processes_budget_command_without_changing_allocations(tmp_path):
    from factorlab.trading.capital_cli import enqueue, process_command, command_result
    from factorlab.trading.capital_management import CapitalManagement
    _, store, executor = engine(tmp_path)
    try:
        enqueue(store, 'demo', 'authorized-budget', dict(action='amend_budget', event_id='raise',
            expected_budget=D(1000), budget=D(1010)))
        process_command(CapitalManagement(executor), 'demo')
        assert command_result(store, 'demo', 'authorized-budget')['status'] == 'COMPLETE'
        assert store.db.execute('SELECT budget FROM capital_accounts').fetchone()[0] == '1010'
        assert store.allocated_capital('demo') == D(100)
    finally:
        store.close()


def test_budget_amendment_is_admitted_before_posting_and_replays(tmp_path):
    _, store, executor = engine(tmp_path)
    class Writer:
        def resume(self):
            pass
        def submit(self, event, *, committed_at):
            assert store.db.execute('SELECT budget FROM capital_accounts').fetchone()[0] == '1000'
            assert event['targets'] == ['portfolio']
            assert committed_at
            with store.transaction():
                reduce_portfolio_event(store.db, event)
            self.event = event
    writer = Writer()
    try:
        executor.capital_policy.amend_budget(account_id='demo', event_id='journal',
            expected_budget=D(1000), budget=D(1010), event_writer=writer)
        assert store.db.execute('SELECT budget FROM capital_accounts').fetchone()[0] == '1010'
        from factorlab.trading.storage import decode
        metadata = decode(json.loads(writer.event['metadata']))
        assert metadata == {'account_id': 'demo', 'previous_budget': '1000', 'budget': '1010'}
        assert store.allocation('demo', 'alpha')['capital'] == D(100)
    finally:
        store.close()
