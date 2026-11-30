"""Historical financing state is structured journal data, not strategy metadata."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as S

import pytest

from factorlab.integrations.alpaca.financing import FinancingLifecycle
from factorlab.trading.contracts import OrderEvent, OrderStatus, Side
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import decode, dumps


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Adapter:
    receipts = ()

    def read_account_activities(self, *, after):
        return self.receipts


def test_large_execution_snapshot_capture_replay_restart_and_receipt(tmp_path, monkeypatch):
    path = tmp_path / 'financing.db'
    store = PortfolioStore(path)
    try:
        store.db.execute('INSERT INTO capital_accounts VALUES (?,?,?,?,?)',
                         ('account', 'USD', '1000', '0', 'EXCLUSIVE'))
        store.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                         ('account', 'owner', 'allocation', '1000', '-1000'))
        cash, quantity = [D('-1000')], [D(80)]

        def order(identity, filled, notional):
            intent = S(client_order_id=identity, instrument_id='AAPL', side=Side.BUY)
            snapshot = S(intent=intent, cumulative_filled_quantity=D(filled), cumulative_fee=D(0))
            return ('owner', {'record': S(snapshot=snapshot), 'filled_notional': D(notional)})

        orders = [order(f'historical-executed-order-{i:04}', 1, 100) for i in range(80)]

        def projections(target):
            monkeypatch.setattr(target, 'cash', lambda *_, **__: cash[0] + target.cash_flow('account', 'owner'))
            monkeypatch.setattr(target, 'holdings', lambda *_: {'AAPL': quantity[0]})
            monkeypatch.setattr(target, 'account_orders', lambda *_: orders)

        projections(store)
        adapter = Adapter()
        configuration = dict(currency='USD', activity_start=START.isoformat(), lookback_days=7,
            funding=dict(annual_rate='0.365', rate_evidence='synthetic model',
                         day_count='ACT/365F', settlement_quantum='0.01'))
        account = S(account_id='account', positions=())
        lifecycle = FinancingLifecycle(store, adapter, 'account', configuration)
        initial = lifecycle.tick(account, START)
        raw = store.event_payload(initial['snapshot_id'])
        assert len(raw.encode('utf-8')) > 8192
        original = decode(json.loads(raw))
        assert len(original['executions']) == 80
        assert lifecycle.tick(account, START)['snapshot_id'] == initial['snapshot_id']
        with pytest.raises(ValueError, match='metadata too large'):
            store.record_metadata('oversized-strategy-metadata', {'text': 'x' * 8193})
        with pytest.raises(RuntimeError, match='rollback'):
            with store.transaction():
                lifecycle._record_snapshot(dict(original, snapshot_id='rolled-back-snapshot'))
                raise RuntimeError('rollback')
        assert store.event_payload('rolled-back-snapshot') is None
        with pytest.raises(ValueError, match='identity reused'):
            lifecycle._record_snapshot(dict(original, marks={'AAPL': D(1)}))
        store.max_events = store.db.execute('SELECT count(*) FROM events').fetchone()[0]
        assert lifecycle._record_snapshot(original) is False
        with pytest.raises(ValueError, match='storage budget exhausted'):
            lifecycle._record_snapshot(dict(original, snapshot_id='over-budget'))
        store.max_events = None
        cash[0], quantity[0] = D('-2000'), D(90)
        orders.append(order('new-order', 10, 1000))
        confirmation = OrderEvent('new-order', 'official-order', OrderStatus.FILLED,
            D(10), D(100), START + timedelta(hours=12), 'BROKER', 'fill-new',
            cumulative_filled_notional=D(1000))
        store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)',
                         ('account', confirmation.event_id, dumps(confirmation)))
        result = lifecycle.tick(account, START + timedelta(days=1))
        assert not result['pending_intervals']
        assert [event['amount'] for event in result['simulated']] == [D('0.50'), D('1.00')]
        replay_id = result['simulated'][1]['evidence']['principal']['snapshot_id']
        assert replay_id.startswith('financing-replay:')
        assert len(store.event_payload(replay_id).encode('utf-8')) > 8192
        store.close()
        store = PortfolioStore(path)
        projections(store)
        assert store.event_payload(initial['snapshot_id']) == raw
        configuration['receipt_mappings'] = {'receipt': dict(snapshot_id=replay_id,
            effective_at=(START + timedelta(hours=12)).isoformat(),
            instrument_id='ACCOUNT', obligation_id='official-separate-liability')}
        adapter.receipts = [dict(id='receipt', activity_type='INT', net_amount='-1.23',
                                status='executed')]
        lifecycle = FinancingLifecycle(store, adapter, 'account', configuration)
        settled = lifecycle.tick(account, START + timedelta(days=1))
        assert not settled['simulated']
        assert settled['actual'][0]['owner_weights'] == {'owner': D(2000)}
        assert settled['actual'][0]['amount'] == D('1.23')
        assert store.cash_flow('account', 'owner') == D('-1.23')
        store.close()
        store = PortfolioStore(path)
        projections(store)
        lifecycle = FinancingLifecycle(store, adapter, 'account', configuration)
        repeated = lifecycle.tick(account, START + timedelta(days=1))
        assert not repeated['actual'] and not repeated['simulated']
        assert store.cash_flow('account', 'owner') == D('-1.23')
        cash[0] -= D(1)
        with pytest.raises(ValueError, match='identity reused'):
            lifecycle.tick(account, START + timedelta(days=1))
    finally:
        store.close()
