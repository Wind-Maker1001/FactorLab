from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.signal_account import signal_allocation
from factorlab.strategies.events import StrategyInputUnavailable
from factorlab.trading.storage import dumps


AT = datetime(2025, 1, 2, 21, tzinfo=timezone.utc)


def store_with(*snapshots):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE events (id TEXT PRIMARY KEY, payload TEXT)')
    prefix = 'financing-basis:' + sha256(b'account').hexdigest() + ':'
    for snapshot in snapshots:
        db.execute('INSERT INTO events VALUES (?,?)',
                   (prefix + snapshot['at'].isoformat(), dumps(snapshot)))
    return SimpleNamespace(db=db, allocation_basis=lambda *args: {
        'allocation_id': 'allocation', 'capital': Decimal(100)})


def snapshot(at=AT):
    return dict(at=at, account_id='account', snapshot_id=str(at),
                sleeves={'owner': {'cash': Decimal(80), 'holdings': {'ABC': Decimal(2)},
                                   'capital': (Decimal(10), 0, 0, False)}},
                official_equity=Decimal(100), maintenance_margin=Decimal(110),
                economic_fingerprint='same', confirmation_cut=0, capital_cut=0,
                corporate_ids=[], executions={}, marks={})


def test_exact_historical_state_and_risk():
    store = store_with(snapshot())
    result = signal_allocation(store, 'account', 'owner', AT)
    assert result == dict(allocation_id='allocation', currency='USD', capital=Decimal(110),
                          cash=Decimal(80), positions={'ABC': Decimal(2)},
                          nav_adjustment=Decimal(0), margin_call=True)
    result['positions']['ABC'] = 99
    assert signal_allocation(store, 'account', 'owner', AT)['positions']['ABC'] == 2


def test_bounded_unchanged_interval_uses_causal_risk():
    following = snapshot(AT + timedelta(hours=2))
    following['official_equity'] = Decimal(1000)
    result = signal_allocation(store_with(snapshot(), following), 'account', 'owner',
                               AT + timedelta(hours=1))
    assert result['margin_call'] is True


def test_later_backdated_settlement_does_not_remove_historical_liability():
    store = store_with(snapshot())
    base = dict(kind='ECONOMIC_CHARGE_RECORDED', account_id='account',
                journal_id='simulation-liability', charge_kind='FUNDING',
                obligation_id='liability', effective_at=AT, currency='USD',
                allocations=[('owner', Decimal(3))], evidence={})
    for identity, source, evidence in [
            ('simulation', 'SIMULATED', {}),
            ('actual', 'BROKER', {'cash_posted_at': AT + timedelta(days=1)})]:
        store.db.execute('INSERT INTO events VALUES (?,?)', (
            'economic-charge:' + identity, dumps(dict(base, source=source, evidence=evidence))))
    assert signal_allocation(store, 'account', 'owner', AT)['nav_adjustment'] == -3


def test_optional_microseconds_sort_chronologically():
    later = snapshot(AT + timedelta(microseconds=1))
    later['sleeves']['owner']['cash'] = Decimal(70)
    store = store_with(snapshot(), later)
    assert signal_allocation(store, 'account', 'owner', AT)['cash'] == 80
    assert signal_allocation(store, 'account', 'owner', later['at'])['cash'] == 70


def test_replay_value_error_becomes_input_unavailable(monkeypatch):
    def unavailable(*args):
        raise ValueError('missing historical economics')
    monkeypatch.setattr('factorlab.integrations.alpaca.signal_account.FinancingLifecycle._intervals',
                        unavailable)
    store = store_with(snapshot(), snapshot(AT + timedelta(hours=2)))
    with pytest.raises(StrategyInputUnavailable, match='missing historical economics'):
        signal_allocation(store, 'account', 'owner', AT + timedelta(hours=1))


@pytest.mark.parametrize('kind', ['missing', 'legacy', 'open_gap'])
def test_unprovable_history_fails(kind):
    first = snapshot()
    if kind == 'legacy':
        del first['official_equity']
    store = store_with(*([] if kind == 'missing' else [first]))
    with pytest.raises(StrategyInputUnavailable):
        signal_allocation(store, 'account', 'owner',
                          AT + timedelta(hours=1) if kind == 'open_gap' else AT)
