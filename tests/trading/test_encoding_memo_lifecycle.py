from contextlib import closing
from dataclasses import replace
from decimal import Decimal

import pytest

from factorlab.trading.contracts import FundingEvent
from factorlab.trading.storage import PaperStore, dumps
from tests.trading.test_paper_control import controller, intent, NOW


def test_encoding_memos_release_retired_identities_without_losing_state(tmp_path):
    control = controller()
    control.submit(intent('seed'))
    state = control.store.load()
    order, event = state.orders['seed'], state.confirmations['seed']
    control.store.close()
    funding = FundingEvent('paper', '1', 'TEST', 'USD', 'FUNDING_FEE', Decimal('-.1'),
                           NOW, 'fixture', 'funding-1', metadata={'received': 1})
    path = tmp_path / 'paper.sqlite'
    with closing(PaperStore(path)) as store:
        for index in range(300):
            key = str(index)
            state.orders = {key: order}
            state.confirmations = {key: event}
            state.funding_events = {key: funding}
            funding.metadata['received'] = index
            store.save(state)
            assert store._dumps_paper_state(state) == dumps(state)
            assert set(store._encoded_orders_json) == {key}
            assert set(store._encoded_confirmations_json) == {key}
            assert set(store._encoded_funding_json) == {key}
        expected = dumps(state)
    with closing(PaperStore(path)) as store:
        assert dumps(store.load()) == expected


def test_failed_transaction_invalidates_only_recomputable_memos_and_reloads_bookkeeping(tmp_path):
    control = controller()
    control.submit(intent('seed'))
    state = control.store.load()
    control.store.close()
    with closing(PaperStore(tmp_path / 'paper.sqlite', continuous_capacity=True)) as store:
        store.save(state)
        original = dumps(store.load())
        store._dumps_paper_state(state)
        assert store._encoded_orders_json
        with pytest.raises(RuntimeError, match='abort'):
            with store.transaction():
                state.orders['seed'] = replace(state.orders['seed'], reservation_price=Decimal(123))
                store.save(state)
                store._dumps_paper_state(state)
                raise RuntimeError('abort')
        assert store._encoded_orders_json == {}
        assert store._encoded_confirmations_json == {}
        assert store._encoded_funding_json == {}
        assert dumps(store.load()) == original
        assert store._record_cache['orders']
