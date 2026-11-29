"""Synthetic imposed financing scenarios, independent of strategy signals."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.financing import (
    DEFAULT_COST_RULES, FinancingLifecycle, OfficialCostCollector,
)
from factorlab.trading.capital_apportionment import exact_sum
from factorlab.trading.equity_financing import EconomicCharges
from factorlab.trading.portfolio_execution import PortfolioStore


START = datetime(2026, 1, 1, tzinfo=timezone.utc)
OWNERS = tuple(f'owner-{i}' for i in range(1, 9))
WEIGHTS = {owner: D(i) for i, owner in enumerate(OWNERS, 1)}


class Adapter:
    def __init__(self):
        self.receipts = []

    def read_account_activities(self, *, after):
        return self.receipts


@pytest.fixture
def store(tmp_path):
    result = PortfolioStore(tmp_path / 'eight.db')
    result.db.execute('INSERT INTO capital_accounts VALUES (?,?,?,?,?)',
                      ('account', 'USD', '8000', '0', 'SHARED_SAME_DIRECTION'))
    for owner in OWNERS:
        result.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                          ('account', owner, owner, '1000', '1000'))
    yield result
    result.close()


def test_eight_owner_partitioned_settlement_historical_weights_and_restart(store, tmp_path):
    charges = EconomicCharges(store)

    def estimate(identity, weights, at=START):
        return charges.record(account_id='account', charge_id='estimate-' + identity,
            obligation_id=identity, kind='FINANCING_INTEREST', source='SIMULATED',
            amount=D('3.60'), currency='USD', instrument_id='ACCOUNT',
            effective_at=at, attribution_at=at, owner_weights=weights,
            evidence={'source': 'synthetic model', 'ownership': 'synthetic interval ledger'})

    first = estimate('portion-1', WEIGHTS)
    estimate('portion-2', WEIGHTS)
    assert [amount for _, amount in first['allocations']] == [D(i) / 10 for i in range(1, 9)]
    assert all(store.cash('account', owner) == 1000 for owner in OWNERS)
    adapter = Adapter()
    bases = {}

    def collector(target):
        return OfficialCostCollector(EconomicCharges(target), adapter, account_id='account',
            start=START, overlap=timedelta(days=7), rules=DEFAULT_COST_RULES,
            historical_basis=lambda receipt, _: bases.get(receipt['id']))

    receipts = collector(store)
    adapter.receipts = [dict(id='late', activity_type='INT', net_amount='-3.96'),
                        dict(id='unknown', activity_type='FEE', net_amount='-5')]
    pending = receipts.tick(through=START + timedelta(days=1))
    assert pending['pending'] == ('late',)
    assert pending['unclassified'] == ('unknown',)
    assert not pending['actual']
    # A later imposed quantity/ownership basis cannot rewrite the original interval.
    changed = {OWNERS[0]: D(3), OWNERS[-1]: D(1)}
    estimate('later', changed, START + timedelta(days=1))
    bases['late'] = dict(obligation_id='portion-1', currency='USD', instrument_id='ACCOUNT',
        effective_at=START, owner_weights=WEIGHTS,
        ownership_evidence='synthetic original historical ownership',
        confirmation_evidence='synthetic posted statement')
    adapter.receipts = []
    store.close()
    restored = PortfolioStore(tmp_path / 'eight.db')
    try:
        receipts = collector(restored)
        settled = receipts.tick(through=START + timedelta(days=2))
        assert len(settled['actual']) == 1
        assert settled['actual'][0]['owner_weights'] == WEIGHTS
        assert settled['unclassified'] == ('unknown',)
        actual_cash = {owner: restored.cash('account', owner) for owner in OWNERS}
        assert exact_sum(actual_cash.values()) == D('7996.04')
        remaining = EconomicCharges(restored)
        assert exact_sum(a.amount for owner in OWNERS
                         for a in remaining.adjustments('account', owner)) == D('-7.20')
        assert remaining.events('account')[0] == first
        adapter.receipts = [dict(id='late', activity_type='INT', net_amount='-3.96')]
        assert not receipts.tick(through=START + timedelta(days=3))['actual']
        assert {owner: restored.cash('account', owner) for owner in OWNERS} == actual_cash
        # Replaying an old model record must not reinstate a settled estimate.
        original = remaining.events('account')[0]
        assert remaining.record(**{key: original[key] for key in (
            'account_id', 'charge_id', 'obligation_id', 'source', 'amount', 'currency',
            'instrument_id', 'effective_at', 'owner_weights', 'attribution_at', 'evidence')},
            kind=original['charge_kind']) == original
        assert exact_sum(a.amount for owner in OWNERS
                         for a in remaining.adjustments('account', owner)) == D('-7.20')
        for identity, weights in (('portion-2', WEIGHTS), ('later', changed)):
            bases[identity] = dict(obligation_id=identity, currency='USD', instrument_id='ACCOUNT',
                effective_at=START if identity == 'portion-2' else START + timedelta(days=1),
                owner_weights=weights, ownership_evidence='synthetic original interval',
                confirmation_evidence='synthetic posted statement')
        adapter.receipts = [dict(id=identity, activity_type='INT', net_amount='-3.60')
                            for identity in ('portion-2', 'later')]
        complete = receipts.tick(through=START + timedelta(days=4))
        assert len(complete['actual']) == 2
        assert all(exact_sum(amount for _, amount in event['allocations']) == event['amount']
                   for event in complete['actual'])
        assert not any(remaining.adjustments('account', owner) for owner in OWNERS)
        assert exact_sum(restored.cash('account', owner) for owner in OWNERS) == D('7988.84')
        assert not receipts.tick(through=START + timedelta(days=4))['actual']
    finally:
        restored.close()


def test_eight_owner_funding_and_shared_short_borrow_use_historical_basis(store):
    for owner, weight in WEIGHTS.items():
        store.db.execute('UPDATE portfolio_allocations SET initial_cash=? WHERE strategy=?',
                          (str(-100 * weight), owner))
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                          ('account', 'AAPL', owner, str(-weight), str(-weight), '100'))
        store.db.execute('INSERT INTO portfolio_claims VALUES (?,?,?,?,?,?)',
                          ('account', 'MSFT', owner, str(weight), str(weight), '50'))
    model = dict(annual_rate='0.365', rate_evidence='synthetic configured rate',
                 day_count='ACT/365F', settlement_quantum='0.01')
    configuration = dict(currency='USD', activity_start=START.isoformat(), lookback_days=7,
                         funding=model, borrow=model)
    lifecycle = FinancingLifecycle(store, Adapter(), 'account', configuration)
    observed = SimpleNamespace(account_id='account', positions=(
        SimpleNamespace(instrument_id='AAPL', mark_price=D(100)),
        SimpleNamespace(instrument_id='MSFT', mark_price=D(50))))
    lifecycle.tick(observed, START)
    observed.positions = (SimpleNamespace(instrument_id='AAPL', mark_price=D(200)),)
    result = lifecycle.tick(observed, START + timedelta(days=1))
    assert not result['pending_intervals']
    events = {event['charge_kind']: event for event in result['simulated']}
    assert set(events) == {'BORROW_FEE', 'FINANCING_INTEREST'}
    for event in events.values():
        assert event['amount'] == D('3.60')
        assert event['owner_weights'] == {owner: 100 * weight for owner, weight in WEIGHTS.items()}
    assert events['BORROW_FEE']['instrument_id'] == 'AAPL'
    assert all(store.cash('account', owner) == -100 * weight for owner, weight in WEIGHTS.items())
    assert exact_sum(a.amount for owner in OWNERS
                     for a in lifecycle.charges.adjustments('account', owner)) == D('-7.20')


@pytest.mark.parametrize('capital_injection', [D(0), D(100)])
@pytest.mark.parametrize('split', [0, 1, 2])
def test_executed_eight_owner_history_financing_and_partial_settlement(tmp_path, monkeypatch, capital_injection, split):
    """Imposed synthetic orders, not strategy signals, through the real executor."""
    import importlib.util
    from pathlib import Path

    from factorlab.trading.capital import CapitalPolicyMode
    from factorlab.trading.capital_management import CapitalManagement
    from factorlab.trading.portfolio_execution import PortfolioExecutor
    from factorlab.trading.portfolio_risk import EquityMarginPolicy, PortfolioRiskLimits

    source = Path(__file__).parents[1] / 'integrations' / 'test_alpaca_signed_execution.py'
    spec = importlib.util.spec_from_file_location('eight_owner_offline_broker', source)
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    now = harness.NOW
    broker = harness.OfflineMarginBroker()
    if capital_injection:
        # Unallocated broker liquidity is not additional strategy risk budget.
        broker.cash += D(5000)
    path = tmp_path / 'executed-eight.db'
    store = PortfolioStore(path)
    adapter = Adapter()
    try:
        executor = PortfolioExecutor(broker, store, quote_currency='USD', clock=lambda: harness.NOW)
        store.capital_policy.configure(account_id='paper', currency='USD', budget=D(10000),
            fee_rate=D(0), mode=CapitalPolicyMode.SHARED_SAME_DIRECTION)
        policy = EquityMarginPolicy(D(2000), D(1500), D(1500), D('.5'), D('1.5'),
            D('.25'), D('.3'), allow_short=True, max_buying_power=D(2000))
        for owner in OWNERS:
            executor.allocate(account_id='paper', strategy_id=owner, allocation_id=owner,
                capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
            store.capital_policy.bind(account_id='paper', strategy_id=owner,
                                     instance_id=owner, allocation_id=owner)
        if capital_injection:
            executor.allocate(account_id='paper', strategy_id='cash-donor', allocation_id='cash-donor',
                capital=D(1000), initial_cash=D(1000), official_equity=D(10000))
            store.capital_policy.bind(account_id='paper', strategy_id='cash-donor',
                instance_id='cash-donor', allocation_id='cash-donor')
        executor.configure_portfolio_risk('paper', PortfolioRiskLimits(
            equity_margin=dict.fromkeys(OWNERS, policy)))
        transfer = CapitalManagement(executor).change(account_id='paper', event_id='synthetic-transfer',
            source=OWNERS[0], destination=OWNERS[1], amount=D(20))
        assert transfer.applied == D(20)

        def execute(owner, identity, deltas):
            plan = executor.create(account_id='paper', strategy_id=owner, strategy_version='synthetic',
                trading_session='2026-11-24', rebalance_id=identity, weights={}, quantity_deltas=deltas,
                owned_symbols=['SPY', 'IWM'], now=harness.NOW)
            for _ in range(3):
                result = harness.run(executor, plan)
            assert result.phase == 'COMPLETE', result.reasons
            return plan

        for i, owner in enumerate(OWNERS):
            execute(owner, 'opening-' + owner, {'SPY': D(140 + i), 'IWM': -D(i + 1)})
        assert broker.positions['IWM'] == -D(36)
        assert all(store.cash('paper', owner) < 0 for owner in OWNERS)
        model = dict(annual_rate='0.365', rate_evidence='synthetic explicit rate',
                     day_count='ACT/365F', settlement_quantum='0.01')
        configuration = dict(currency='USD', activity_start=now.isoformat(), lookback_days=7,
                             funding=model, borrow=model)
        lifecycle = FinancingLifecycle(store, adapter, 'paper', configuration)
        first = lifecycle.tick(broker.read_account(), now)
        original_cash = {owner: store.cash('paper', owner) for owner in OWNERS}
        monkeypatch.setattr(harness, 'NOW', now + timedelta(hours=12))
        execute(OWNERS[-1], 'partial-short-close', {'IWM': D(4)})
        assert store.holdings('paper', OWNERS[-1])['IWM'] == D(-4)
        if capital_injection:
            injected = CapitalManagement(executor).change(account_id='paper', event_id='midday-injection',
                source='cash-donor', destination=OWNERS[-1], amount=capital_injection)
            assert injected.applied == capital_injection
        if split:
            for index in range(split):
                for owner in OWNERS:
                    broker.positions['IWM'] += store.holdings('paper', owner)['IWM']
                    executor.record_corporate_action(account_id='paper', strategy_id=owner,
                        event_id=f'official-split-{index}', symbol='IWM', quantity_ratio=D(2), basis_ratio=D(1),
                        cash_flow=D(0), effective_at=harness.NOW + timedelta(hours=1),
                        evidence={'announcement': f'synthetic-two-for-one-{index}', 'activity': 'synthetic-SSP'})
            from dataclasses import replace
            read_account = broker.read_account
            broker.read_account = lambda: replace(read_account(), positions=tuple(
                replace(position, mark_price=D(10) / (D(2) ** split)) if position.instrument_id == 'IWM' else position
                for position in read_account().positions))
        monkeypatch.setattr(harness, 'NOW', now + timedelta(days=1))
        result = lifecycle.tick(broker.read_account(), harness.NOW)
        assert not result['pending_intervals']
        funding = [e for e in result['simulated'] if e['charge_kind'] == 'FINANCING_INTEREST']
        borrow = [e for e in result['simulated'] if e['charge_kind'] == 'BORROW_FEE']
        assert len(funding) == len(borrow) == (3 if split else 2)
        if split:
            assert borrow[-1]['owner_weights'] == borrow[-2]['owner_weights']
        assert funding[0]['owner_weights'] == {o: -v for o, v in original_cash.items()}
        assert funding[1]['owner_weights'][OWNERS[-1]] == -original_cash[OWNERS[-1]] + D(40) - capital_injection
        assert borrow[0]['owner_weights'] == {o: D(10 * (i + 1)) for i, o in enumerate(OWNERS)}
        assert borrow[1]['owner_weights'][OWNERS[-1]] == D(40)
        assert all(e['amount'] > 0 for e in funding + borrow)
        assert funding[0]['evidence']['accrual']['end'] - funding[0]['evidence']['accrual']['start'] == timedelta(hours=12)
        # Each actual receipt settles one existing interval obligation, leaving the other outstanding.
        configuration['receipt_mappings'] = {'portion-one': dict(charge_id=funding[0]['charge_id'],
            effective_at=funding[0]['effective_at'].isoformat())}
        adapter.receipts = [dict(id='portion-one', activity_type='INT', net_amount='-0.19', status='executed'),
                            dict(id='unattributed', activity_type='INT', net_amount='-2', status='executed')]
        before_cash = {o: store.cash('paper', o) for o in OWNERS}
        actual = lifecycle.tick(broker.read_account(), harness.NOW)
        assert len(actual['actual']) == 1
        assert actual['pending'] == ('unattributed',)
        assert exact_sum(store.cash('paper', o) - before_cash[o] for o in OWNERS) == D('-0.19')
        outstanding = lifecycle.charges.adjustments('paper', OWNERS[0])
        assert len(outstanding) == (5 if split else 3)
        store.close()
        store = PortfolioStore(path)
        lifecycle = FinancingLifecycle(store, adapter, 'paper', configuration)
        restarted = lifecycle.tick(broker.read_account(), harness.NOW)
        assert not restarted['actual'] and not restarted['simulated']
        assert restarted['pending'] == ('unattributed',)
        assert lifecycle.charges.adjustments('paper', OWNERS[0]) == outstanding
        assert first['snapshot_id'] == lifecycle._snapshots()[0]['snapshot_id']
    finally:
        store.close()
