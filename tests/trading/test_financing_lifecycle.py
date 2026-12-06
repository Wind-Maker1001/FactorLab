from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.financing import FinancingLifecycle, OfficialCostCollector
from factorlab.trading.equity_financing import EconomicCharges
from factorlab.trading.portfolio_execution import PortfolioStore


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Adapter:
    def __init__(self):
        self.receipts = []
        self.after = []

    def read_account_activities(self, *, after):
        self.after.append(after)
        return self.receipts


@pytest.fixture
def store(tmp_path):
    result = PortfolioStore(tmp_path / 'financing.db')
    result.db.execute('INSERT INTO capital_accounts VALUES (?,?,?,?,?)',
                      ('account', 'USD', '1000', '0', 'EXCLUSIVE'))
    result.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                      ('account', 'A', 'allocation', '1000', '-1000'))
    yield result
    result.close()


def config():
    return {'currency': 'USD', 'activity_start': START.isoformat(), 'lookback_days': 7,
            'funding': {'annual_rate': '0.365', 'rate_evidence': 'configured model v1',
                        'day_count': 'ACT/365F', 'settlement_quantum': '0.01'}}


def account():
    return SimpleNamespace(account_id='account', positions=())


def test_automatic_simulation_restart_and_actual_replacement(store):
    adapter = Adapter()
    configuration = config()
    lifecycle = FinancingLifecycle(store, adapter, 'account', configuration)
    assert not lifecycle.tick(account(), START)['simulated']
    tomorrow = START + timedelta(days=1)
    result = lifecycle.tick(account(), tomorrow)
    assert result['simulated'][0]['amount'] == D('1')
    assert store.cash('account', 'A') == D('-1000')
    assert lifecycle.charges.adjustments('account', 'A')[0].amount == D('-1')
    restored = FinancingLifecycle(store, adapter, 'account', configuration)
    assert not restored.tick(account(), tomorrow)['simulated']
    event = result['simulated'][0]
    configuration['receipt_mappings'] = {'receipt': {
        'charge_id': event['charge_id'], 'effective_at': tomorrow.isoformat()}}
    adapter.receipts = [{'id': 'receipt', 'activity_type': 'INT', 'net_amount': '-1.23',
                         'status': 'executed'}]
    settled = restored.tick(account(), tomorrow)
    assert settled['actual'][0]['amount'] == D('1.23')
    assert store.cash('account', 'A') == D('-1001.23')
    assert not lifecycle.charges.adjustments('account', 'A')


def test_untimed_corporate_cash_keeps_history_pending(store):
    from factorlab.trading.storage import dumps
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    action = dict(id='undated', symbol='AAPL', quantity_ratio=D(1), basis_ratio=D(1),
                  cash_flow=D(10), after_event_id=None, evidence={'activity': 'synthetic'})
    store.db.execute('INSERT INTO portfolio_corporate_actions VALUES (?,?,?,?)',
                     ('account', 'A', action['id'], dumps(action)))
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert not result['simulated']
    assert result['pending_intervals'][0]['reason'] == 'HISTORICAL_EXECUTION_OR_CAPITAL_BOUNDARY_REQUIRED'


def test_preupgrade_snapshot_retry_preserves_original_payload(store):
    import json
    from factorlab.trading.storage import decode, dumps
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    first = lifecycle.tick(account(), START)
    identity = first['snapshot_id']
    original = decode(json.loads(store.event_payload(identity)))
    original.pop('capital_cut')
    original.pop('corporate_ids')
    store.db.execute('UPDATE events SET payload=? WHERE id=?', (dumps(original), identity))
    assert not lifecycle.tick(account(), START)['simulated']
    assert store.event_payload(identity) == dumps(original)


def test_late_settlement_cash_boundary_does_not_backdate_obligation(store):
    adapter, configuration = Adapter(), config()
    lifecycle = FinancingLifecycle(store, adapter, 'account', configuration)
    lifecycle.tick(account(), START)
    day1, day2, day3 = (START + timedelta(days=i) for i in (1, 2, 3))
    charge = lifecycle.tick(account(), day1)['simulated'][0]
    configuration['receipt_mappings'] = {'late': dict(charge_id=charge['charge_id'],
        effective_at=day1.isoformat())}
    adapter.receipts = [dict(id='late', activity_type='INT', net_amount='-1.2', status='executed')]
    settled = lifecycle.tick(account(), day2)
    assert settled['actual'][0]['effective_at'] == day1
    assert settled['actual'][0]['evidence']['cash_posted_at'] == day2
    result = FinancingLifecycle(store, adapter, 'account', configuration).tick(account(), day3)
    assert not result['pending_intervals']
    assert result['simulated'][0]['owner_weights'] == {'A': D('1001.2')}
    assert store.cash('account', 'A') == D('-1001.2')


def test_changed_principal_keeps_interval_pending_and_raw_fees_unclassified(store):
    adapter = Adapter()
    lifecycle = FinancingLifecycle(store, adapter, 'account', config())
    lifecycle.tick(account(), START)
    store.db.execute("UPDATE portfolio_allocations SET initial_cash='-500' WHERE strategy='A'")
    adapter.receipts = [{'id': 'unknown', 'activity_type': 'FEE', 'net_amount': '-2'}]
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert result['unclassified'] == ('unknown',)
    assert not result['simulated']
    assert result['pending_intervals'][0]['reason'] == 'HISTORICAL_EXECUTION_OR_CAPITAL_BOUNDARY_REQUIRED'
    adapter.receipts = []
    assert lifecycle.tick(account(), START + timedelta(days=2))['unclassified'] == ('unknown',)


def test_subcent_ticks_accumulate_rounding_carry(store):
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    for minute in range(1, 11):
        result = lifecycle.tick(account(), START + timedelta(minutes=minute))
    assert sum((event['amount'] for event in lifecycle.charges.events('account')), D(0)) == D('0.01')


def test_missing_borrow_mark_survives_restart_and_evidence_books_once(store):
    store.db.execute("UPDATE portfolio_allocations SET initial_cash='1000'")
    store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                     ('account', 'AAPL', 'A', '-10', '-10', '100'))
    configuration = config()
    configuration['borrow'] = configuration.pop('funding')
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', configuration)
    first = lifecycle.tick(account(), START)
    tomorrow = START + timedelta(days=1)
    pending = lifecycle.tick(account(), tomorrow)
    assert not pending['simulated']
    assert pending['pending_intervals'][0]['reason'] == 'HISTORICAL_BORROW_MARK_REQUIRED'
    assert store.db.execute('SELECT count(*) FROM financing_observations WHERE done=0').fetchone()[0] == 1
    configuration['historical_marks'] = {first['snapshot_id']: {'AAPL': dict(
        price='100', observed_at=START.isoformat(), source='archived official snapshot')}}
    restored = FinancingLifecycle(store, Adapter(), 'account', configuration)
    resolved = restored.tick(account(), tomorrow)
    assert len(resolved['simulated']) == 1
    assert resolved['simulated'][0]['amount'] == D('1')
    assert resolved['simulated'][0]['evidence']['principal']['historical_mark']['source'] == 'archived official snapshot'
    assert not restored.tick(account(), tomorrow)['simulated']
    assert store.db.execute('SELECT count(*) FROM financing_observations WHERE done=0').fetchone()[0] == 0
    assert store.cash('account', 'A') == D('1000')


def test_borrow_uses_signed_historical_sleeve_and_previous_mark(store):
    store.db.execute("UPDATE portfolio_allocations SET initial_cash='1000'")
    store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                     ('account', 'AAPL', 'A', '-10', '-10', '100'))
    configuration = config()
    configuration.pop('funding')
    configuration['borrow'] = {'annual_rate': '0.365', 'rate_evidence': 'borrow model v1',
                               'day_count': 'ACT/365F', 'settlement_quantum': '0.01'}
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', configuration)
    observed = account()
    observed.positions = (SimpleNamespace(instrument_id='AAPL', mark_price=D('100')),)
    lifecycle.tick(observed, START)
    observed.positions = (SimpleNamespace(instrument_id='AAPL', mark_price=D('200')),)
    result = lifecycle.tick(observed, START + timedelta(days=1))
    assert result['simulated'][0]['charge_kind'] == 'BORROW_FEE'
    assert result['simulated'][0]['amount'] == D('1')
    assert result['simulated'][0]['owner_weights'] == {'A': D('1000')}


def test_pending_official_receipt_replays_after_cursor_advance(store):
    adapter = Adapter()
    configuration = config()
    lifecycle = FinancingLifecycle(store, adapter, 'account', configuration)
    initial = lifecycle.tick(account(), START)
    adapter.receipts = [{'id': 'late', 'activity_type': 'INT', 'net_amount': '-1',
                         'status': 'pending'}]
    assert lifecycle.tick(account(), START + timedelta(days=1))['pending'] == ('late',)
    configuration['receipt_mappings'] = {'late': {
        'snapshot_id': initial['snapshot_id'], 'effective_at': START.isoformat(),
        'instrument_id': 'ACCOUNT', 'obligation_id': 'actual-liability'}}
    adapter.receipts[0]['status'] = 'executed'
    result = FinancingLifecycle(store, adapter, 'account', configuration).tick(
        account(), START + timedelta(days=2))
    assert result['actual'][0]['amount'] == D('1')
    adapter.receipts = []
    restored = FinancingLifecycle(store, adapter, 'account', configuration)
    restored.tick(account(), START + timedelta(days=3))
    assert store.cash('account', 'A') == D('-1001')


@pytest.mark.parametrize('side', ['BUY', 'SELL'])
@pytest.mark.parametrize('unconfirmed_field', [None, 'quantity', 'fee', 'notional'])
def test_zero_structure_history_requires_complete_execution_economics(store, monkeypatch, side, unconfirmed_field):
    from factorlab.trading.contracts import Side
    from factorlab.trading.storage import dumps

    holdings, orders = [{}], []
    monkeypatch.setattr(store, 'holdings', lambda *_: holdings[0])
    monkeypatch.setattr(store, 'account_orders', lambda *_: orders)
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    first = lifecycle.tick(account(), START)
    identity = first['snapshot_id']
    import json
    from factorlab.trading.storage import decode
    original = decode(json.loads(store.event_payload(identity)))
    original.pop('capital_cut')
    original.pop('corporate_ids')
    store.db.execute('UPDATE events SET payload=? WHERE id=?', (dumps(original), identity))
    archived = store.event_payload(identity)
    holdings[0] = {'AAPL': D(0), 'F': D(0)}
    intent = SimpleNamespace(client_order_id='zero', instrument_id='F', side=Side[side])
    snapshot = SimpleNamespace(intent=intent, cumulative_filled_quantity=D(0), cumulative_fee=D(0))
    order = {'record': SimpleNamespace(snapshot=snapshot), 'filled_notional': D(0)}
    if unconfirmed_field == 'quantity':
        snapshot.cumulative_filled_quantity = D(1)
    elif unconfirmed_field == 'fee':
        snapshot.cumulative_fee = D('.01')
    elif unconfirmed_field == 'notional':
        order['filled_notional'] = D(1)
    orders.append(('A', order))
    tomorrow = START + timedelta(days=1)
    result = lifecycle.tick(account(), tomorrow)
    if unconfirmed_field is None:
        assert not result['pending_intervals']
        assert [charge['amount'] for charge in result['simulated']] == [D(1)]
        assert not lifecycle.tick(account(), tomorrow)['simulated']
    else:
        assert result['pending_intervals']
        assert not result['simulated']
    assert store.event_payload(identity) == archived
    assert store.cash('account', 'A') == D('-1000')


def test_execution_chronology_splits_offline_interval(store, monkeypatch):
    from factorlab.trading.contracts import OrderEvent, OrderStatus, Side
    from factorlab.trading.storage import dumps

    observed_cash, holdings, orders = [D('-1000')], [{}], []
    monkeypatch.setattr(store, 'cash', lambda *_, **__: observed_cash[0])
    monkeypatch.setattr(store, 'holdings', lambda *_: holdings[0])
    monkeypatch.setattr(store, 'account_orders', lambda *_: orders)
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    observed_cash[0], holdings[0] = D('-2000'), {'AAPL': D('10')}
    intent = SimpleNamespace(client_order_id='order', instrument_id='AAPL', side=Side.BUY)
    snapshot = SimpleNamespace(intent=intent, cumulative_filled_quantity=D('10'), cumulative_fee=D(0))
    orders.append(('A', {'record': SimpleNamespace(snapshot=snapshot), 'filled_notional': D('1000')}))
    event = OrderEvent('order', 'official-order', OrderStatus.FILLED, D('10'), D('100'),
                       START + timedelta(hours=12), 'BROKER', 'fill-1', cumulative_filled_notional=D('1000'))
    store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('account', event.event_id, dumps(event)))
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert not result['pending_intervals']
    assert [event['amount'] for event in result['simulated']] == [D('0.50'), D('1.00')]
    assert result['simulated'][1]['evidence']['principal']['snapshot_id'].startswith('financing-replay:')


def test_cumulative_execution_activities_split_economics_not_observation_time(store, monkeypatch):
    from factorlab.trading.contracts import OrderEvent, OrderExecution, OrderStatus, Side
    from factorlab.trading.storage import dumps

    cash, holdings, orders = [D('-1000')], [{}], []
    monkeypatch.setattr(store, 'cash', lambda *_, **__: cash[0])
    monkeypatch.setattr(store, 'holdings', lambda *_: holdings[0])
    monkeypatch.setattr(store, 'account_orders', lambda *_: orders)
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    cash[0], holdings[0] = D('-2000'), {'AAPL': D(10)}
    intent = SimpleNamespace(client_order_id='order', instrument_id='AAPL', side=Side.BUY)
    snapshot = SimpleNamespace(intent=intent, cumulative_filled_quantity=D(10), cumulative_fee=D(0))
    orders.append(('A', {'record': SimpleNamespace(snapshot=snapshot), 'filled_notional': D(1000)}))
    activities = (OrderExecution('night', D(5), D(500), START + timedelta(hours=6)),
                  OrderExecution('day', D(5), D(500), START + timedelta(hours=18)))
    for identity in ('observed', 'repeated-cancel'):
        event = OrderEvent('order', 'official-order', OrderStatus.CANCELED, D(10), D(100),
            START + timedelta(hours=23), 'BROKER', identity, cumulative_filled_notional=D(1000),
            execution_activities=activities)
        store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)', ('account', identity, dumps(event)))
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert not result['pending_intervals']
    assert [charge['amount'] for charge in result['simulated']] == [D('.25'), D('.75'), D('.50')]
    assert not FinancingLifecycle(store, Adapter(), 'account', config()).tick(
        account(), START + timedelta(days=1))['simulated']


@pytest.mark.parametrize('status', ['PARTIALLY_FILLED', 'CANCELED'])
@pytest.mark.parametrize('fee', [D(0), D(1)])
def test_zero_economic_ack_after_fill_preserves_replay_boundary(store, monkeypatch, status, fee):
    from factorlab.trading.contracts import OrderEvent, OrderStatus, Side
    from factorlab.trading.storage import dumps

    cash, holdings, orders = [D('-1000')], [{}], []
    monkeypatch.setattr(store, 'cash', lambda *_, **__: cash[0])
    monkeypatch.setattr(store, 'holdings', lambda *_: holdings[0])
    monkeypatch.setattr(store, 'account_orders', lambda *_: orders)
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    cash[0], holdings[0] = D('-2000') - fee, {'AAPL': D('10')}
    intent = SimpleNamespace(client_order_id='order', instrument_id='AAPL', side=Side.BUY)
    snapshot = SimpleNamespace(intent=intent, cumulative_filled_quantity=D('10'), cumulative_fee=fee)
    orders.append(('A', {'record': SimpleNamespace(snapshot=snapshot), 'filled_notional': D('1000')}))
    for identity, hour, order_status in [('fill', 6, OrderStatus.PARTIALLY_FILLED),
                                          ('ack', 12, OrderStatus[status])]:
        event = OrderEvent('order', 'official-order', order_status, D('10'), D('100'),
            START + timedelta(hours=hour), 'BROKER', identity,
            cumulative_fee=fee if identity == 'ack' else D(0),
            cumulative_filled_notional=D('1000'))
        store.db.execute('INSERT INTO portfolio_confirmations VALUES (?,?,?)',
                         ('account', identity, dumps(event)))
    result = lifecycle.tick(account(), START + timedelta(days=1))
    assert not result['pending_intervals']
    assert sum((event['amount'] for event in result['simulated']), D(0)) == D('1.75')
    assert not FinancingLifecycle(store, Adapter(), 'account', config()).tick(
        account(), START + timedelta(days=1))['simulated']


def test_completed_history_is_not_replayed_and_corporate_rules_are_disjoint(store, monkeypatch):
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', config())
    lifecycle.tick(account(), START)
    lifecycle.tick(account(), START + timedelta(days=1))
    def unexpected(*_):
        raise AssertionError('completed observation replayed')
    monkeypatch.setattr(lifecycle, '_intervals', unexpected)
    assert not lifecycle.tick(account(), START + timedelta(days=1))['simulated']
    assert store.db.execute('SELECT count(*) FROM economic_schedule_pending').fetchone()[0] == 0
    with pytest.raises(ValueError, match='already owned'):
        OfficialCostCollector(lifecycle.charges, Adapter(), account_id='account',
            start=START, overlap=timedelta(days=1), historical_basis=lambda *_: None,
            rules=[{'activity_type': 'DIV', 'match': {}, 'kind': 'SHORT_DIVIDEND', 'evidence': 'contract'}])


def test_generic_fee_rule_is_rejected(store):
    with pytest.raises(ValueError, match='generic FEE'):
        OfficialCostCollector(EconomicCharges(store), Adapter(), account_id='account',
            start=START, overlap=timedelta(days=1), historical_basis=lambda *_: None,
            rules=[{'activity_type': 'FEE', 'match': {}, 'kind': 'BORROW_FEE',
                    'evidence': 'not enough'}])
