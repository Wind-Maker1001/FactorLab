from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from factorlab.strategies.confirmation_replay import ConfirmationReplayIndex
from factorlab.strategies.decision_runtime import InstanceDecisionRuntime
from factorlab.strategies.identity import content_identity
from factorlab.strategies.protocol import V2
from factorlab.trading import OrderStatus
from factorlab.trading.realtime import PersistenceConflict
from factorlab.trading.storage import decode, dumps
from test_strategy_protocol_v2 import spec


AT = datetime(2026, 11, 29, 21, 27, 20, tzinfo=timezone.utc)


def observation(source, event_id):
    report = dict(client_order_id='original', exchange_order_id='exchange',
        status=OrderStatus.FILLED, cumulative_filled_quantity=D(104),
        fill_price=D('.05722'), cumulative_fee=D('.00119017'),
        cumulative_filled_notional=None, event_time=AT, source=source, event_id=event_id)
    return dict(protocol=V2, binding=dict(market='ALPACA_US_EQUITY', account_id='paper',
        strategy_id='portfolio', instance_id='one', allocation_id='allocation'),
        event_id=event_id, event_time=AT, data_type='order_event', account={}, allocation={},
        symbols={'AAPL': dict(watermark=event_id, history={}, observations={'order_event':
            dict(observed_at=AT, effective_at=AT, source=source, payload=report)})})


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute('CREATE TABLE IF NOT EXISTS instance_decisions ('
            'instance_id TEXT, version TEXT, watermark TEXT, result TEXT)')
        self.instance_id = 'one'
        self.checkpoint = {'inventory': '104', 'reverse_order': 'original-reverse'}

    @contextmanager
    def transaction(self):
        with self.db:
            yield

    def binding(self):
        return observation('rest', 'x')['binding']

    def decision(self, package, event_id, input_identity):
        row = self.db.execute('SELECT result FROM instance_decisions WHERE '
            'instance_id=? AND version=? AND watermark=?', ('one', package, event_id)).fetchone()
        if row is None:
            return None
        result = decode(json.loads(row[0]))
        assert result['input_identity'] == input_identity
        return result

    def commit_decision(self, package, event_id, input_identity, decision, *, event,
                        expected_checkpoint, expected_watermark, model):
        assert expected_checkpoint == self.checkpoint
        result = dict(binding=self.binding(), package_id=package, event_id=event_id,
            input_identity=input_identity, event=event, decision=decision)
        self.db.execute('INSERT INTO instance_decisions VALUES(?,?,?,?)',
                        ('one', package, event_id, dumps(result)))
        return result

    def pending(self):
        return None

    def activation_callback(self):
        return None

    def outstanding(self, package):
        return []

    def snapshot(self):
        return dict(active='package', checkpoint=self.checkpoint, watermark='recovery')

    def acknowledge(self, receipt):
        pass


@pytest.mark.parametrize('defect', [None, 'quantity', 'price', 'fee', 'exchange', 'symbol'])
def test_original_terminal_proof_survives_restart_and_rejects_changed_economics(tmp_path, defect):
    store = Store(tmp_path/'journal.sqlite3')
    original = observation('binance-rest-recovery', 'recovery')
    store.commit_decision('package', 'recovery', content_identity(original),
        dict(kind='orders', state=store.checkpoint), event=original,
        expected_checkpoint=store.checkpoint, expected_watermark=None, model=None)
    event = observation('binance-rest', 'rest')
    report = event['symbols']['AAPL']['observations']['order_event']['payload']
    if defect == 'quantity':
        report['cumulative_filled_quantity'] = D(103)
    elif defect == 'price':
        report['fill_price'] = D('.05723')
    elif defect == 'fee':
        report['cumulative_fee'] = D(0)
    elif defect == 'exchange':
        report['exchange_order_id'] = 'another'
    elif defect == 'symbol':
        event['symbols']['MSFT'] = event['symbols'].pop('AAPL')
    index = ConfirmationReplayIndex(store)
    if defect is not None:
        with pytest.raises(PersistenceConflict, match='terminal order confirmation changed'):
            index.replay_of(store, 'package', event)
    else:
        proof = index.replay_of(store, 'package', event)
        assert proof['event_id'] == 'recovery'
        store.db.close()
        store = Store(tmp_path/'journal.sqlite3')
        assert ConfirmationReplayIndex(store).replay_of(store, 'package', event) == proof
        runtime = object.__new__(InstanceDecisionRuntime)
        runtime.store = store
        runtime.package_id = 'package'
        runtime.strategy = SimpleNamespace(spec=spec('orders', data=dict(
            data_types=['order_event'], history_limit=1, historical_observations=False)),
            binding={}, decide=Mock(side_effect=AssertionError('duplicate strategy invocation')))
        runtime.adapter = SimpleNamespace(execute=Mock())
        receipt = runtime.decide(event, replay_of=proof)
        assert receipt['decision']['state'] == store.checkpoint
        assert not receipt['decision']['orders'] and not receipt['decision']['cancellations']
        runtime.strategy.decide.assert_not_called()
        assert runtime.decide(event, replay_of=proof) == receipt
        assert runtime.adapter.execute.call_count == 1
        forged = deepcopy(proof)
        forged['event_id'] = 'uncommitted'
        with pytest.raises(ValueError, match='committed equivalent'):
            runtime.decide(observation('rest', 'another-rest'), replay_of=forged)
    store.db.close()
