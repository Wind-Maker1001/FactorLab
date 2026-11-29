from datetime import datetime, timezone
from decimal import Decimal as D, localcontext

import pytest

from factorlab.trading.capital_apportionment import exact_sum
from factorlab.trading.equity_financing import EconomicCharges
from factorlab.trading.ledger_reducers import reduce_portfolio_event
from factorlab.trading.portfolio_execution import PortfolioStore


NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    store = PortfolioStore(tmp_path / 'charges.db')
    store.db.execute('INSERT INTO capital_accounts VALUES (?,?,?,?,?)',
                     ('account', 'USD', '1000', '0', 'EXCLUSIVE'))
    for owner in ('A', 'B', 'C'):
        store.db.execute('INSERT INTO portfolio_allocations VALUES (?,?,?,?,?)',
                         ('account', owner, owner, '100', '100'))
    yield store
    store.close()


def charge(**changes):
    values = dict(account_id='account', charge_id='estimate', obligation_id='liability',
                  kind='BORROW_FEE', source='SIMULATED', amount=D('0.01'), currency='USD',
                  instrument_id='AAPL', effective_at=NOW, attribution_at=NOW,
                  owner_weights={'A': D(1), 'B': D(1), 'C': D(1)},
                  evidence={'source': 'explicit model receipt', 'ownership': 'historical lots receipt'})
    return values | changes


def test_initialization_preserves_surrounding_transaction_rollback(store):
    with pytest.raises(RuntimeError, match='abort admission'):
        with store.transaction():
            store.db.execute("UPDATE capital_accounts SET budget='900' WHERE account='account'")
            EconomicCharges(store)
            raise RuntimeError('abort admission')
    assert store.db.execute(
        "SELECT budget FROM capital_accounts WHERE account='account'").fetchone()[0] == '1000'


def test_simulated_cost_is_adjustment_actual_replaces_and_debits_once(store):
    charges = EconomicCharges(store)
    simulated = charges.record(**charge())
    assert exact_sum(a.amount for owner in 'ABC' for a in charges.adjustments('account', owner)) == D('-0.01')
    assert store.cash('account', 'A') == D(100)
    actual = charge(charge_id='broker-77', source='BROKER', amount=D('0.02'),
                    owner_weights={'B': D(1)}, evidence={'source': 'broker 77', 'ownership': 'lots 12'})
    recorded = charges.record(**actual)
    assert charges.record(**actual) == recorded
    assert charges.record(**charge()) == simulated
    assert all(not charges.adjustments('account', owner) for owner in 'ABC')
    assert store.cash('account', 'A') == D(100)
    assert store.cash('account', 'B') == D('99.98')
    assert len(charges.events('account')) == 2


@pytest.mark.parametrize('changes', [dict(amount=D('0.02')), dict(evidence={'source': 'changed', 'ownership': 'lots'})])
def test_reused_identity_conflicts(store, changes):
    charges = EconomicCharges(store)
    charges.record(**charge())
    with pytest.raises(ValueError, match='identity conflict'):
        charges.record(**charge(**changes))


def test_obligation_deduplication_matching_and_late_simulation(store):
    charges = EconomicCharges(store)
    charges.record(**charge(charge_id='actual', source='BROKER'))
    with pytest.raises(ValueError, match='already has this source'):
        charges.record(**charge(charge_id='actual-again', source='BROKER'))
    with pytest.raises(ValueError, match='matching conflict'):
        charges.record(**charge(currency='USD', instrument_id='MSFT'))
    charges.record(**charge())
    assert not charges.adjustments('account', 'A')


def test_replay_original_allocations_and_simulated_journal(store):
    charges = EconomicCharges(store)
    simulated = charges.record(**charge())
    actual = charges.record(**charge(charge_id='actual', source='BROKER'))
    store.db.execute('DELETE FROM events WHERE id LIKE ?', ('economic-charge:%',))
    store.db.execute('DELETE FROM portfolio_corporate_actions')
    store.db.execute("UPDATE portfolio_claims SET quantity='999'")
    with store.transaction():
        reduce_portfolio_event(store.db, simulated)
        reduce_portfolio_event(store.db, actual)
        reduce_portfolio_event(store.db, actual)
    assert exact_sum(store.cash_flow('account', owner) for owner in 'ABC') == D('-0.01')
    assert charges.events('account') == (simulated, actual)
    assert not charges.adjustments('account', 'A')


def test_admission_failure_does_not_post_before_ack_and_retry_replays(store):
    class Writer:
        fail = True

        def resume(self):
            pass

        def submit(self, event, *, committed_at):
            assert not store.db.in_transaction
            if self.fail:
                raise TimeoutError('lost admission acknowledgement')
            with store.transaction():
                reduce_portfolio_event(store.db, event)

    writer = Writer()
    charges = EconomicCharges(store, event_writer=writer)
    with pytest.raises(TimeoutError):
        charges.record(**charge(source='BROKER'))
    assert store.cash('account', 'A') == D(100)
    assert not charges.events('account')
    writer.fail = False
    charges.record(**charge(source='BROKER'))
    assert exact_sum(store.cash_flow('account', owner) for owner in 'ABC') == D('-0.01')


def test_apportion_conserves_beyond_decimal_context(store):
    charges = EconomicCharges(store)
    amount = D('123456789012345678901234567890.123456789')
    with localcontext() as context:
        context.prec = 6
        event = charges.record(**charge(amount=amount))
        assert exact_sum(value for _, value in event['allocations']) == amount


@pytest.mark.parametrize('changes', [
    dict(source='ASSUMED'), dict(kind='COMMISSION'), dict(amount=D('-1')),
    dict(evidence={}), dict(owner_weights={}), dict(owner_weights={'unknown': D(1)}),
    dict(currency='EUR'), dict(attribution_at=datetime(2026, 1, 3, tzinfo=timezone.utc)),
])
def test_explicit_evidence_and_settlement_inputs_required(store, changes):
    with pytest.raises(ValueError):
        EconomicCharges(store).record(**charge(**changes))
    assert not EconomicCharges(store).events('account')


def accrual(**changes):
    from datetime import timedelta
    return dict(account_id='account', charge_id='accrual', obligation_id='interest-day',
                kind='FINANCING_INTEREST', principal=D('10000'), annual_rate=D('0.036'),
                start=NOW, end=NOW + timedelta(days=1, hours=12), day_count='ACT/360',
                settlement_quantum=D('0.00000001'), currency='USD', instrument_id='USD',
                owner_weights={'A': D(1), 'B': D(2)},
                evidence={'source': 'simulation policy', 'ownership': 'interval holdings',
                          'rate': 'explicit model rate 2026-01-02',
                          'principal': 'debit balance interval receipt'}) | changes


@pytest.mark.parametrize('kind', ['FINANCING_INTEREST', 'BORROW_FEE'])
def test_explicit_interval_accrual_and_idempotence(store, kind):
    charges = EconomicCharges(store)
    with localcontext() as context:
        context.prec = 3
        event = charges.accrue(**accrual(kind=kind))
    assert event['amount'] == D('1.5')
    assert event == charges.accrue(**accrual(kind=kind))
    assert event['evidence']['accrual']['annual_rate'] == D('0.036')
    assert exact_sum(value for _, value in event['allocations']) == D('1.5')
    assert store.cash('account', 'A') == D(100)
    with pytest.raises(ValueError, match='identity conflict'):
        charges.accrue(**accrual(kind=kind, annual_rate=D('0.04')))


@pytest.mark.parametrize('changes', [dict(evidence={'source': 'model', 'ownership': 'lots'}),
    dict(day_count='ASSUMED'), dict(annual_rate=D('-0.01')), dict(kind='SHORT_DIVIDEND'),
    dict(settlement_quantum=D('0.03')), dict(end=NOW)])
def test_accrual_requires_rate_principal_and_calculation_contract(store, changes):
    with pytest.raises(ValueError):
        EconomicCharges(store).accrue(**accrual(**changes))


def test_explicit_alpaca_receipt_attribution_not_generic_fee_inference(store):
    from factorlab.integrations.alpaca.financing import attribute_activity
    charges = EconomicCharges(store)
    args = dict(account_id='account', receipt={'id': 'official-1', 'activity_type': 'FEE',
                'net_amount': '-2.50', 'symbol': 'AAPL'}, obligation_id='borrow-1',
                kind='BORROW_FEE', currency='USD', instrument_id='AAPL', effective_at=NOW,
                owner_weights={'A': D(1)}, ownership_evidence='historical short lots',
                semantic_evidence='official statement identifies stock borrow charge',
                confirmation_evidence='official posted statement row')
    with pytest.raises(ValueError, match='classification'):
        attribute_activity(charges, **(args | {'semantic_evidence': None}))
    event = attribute_activity(charges, **args)
    assert event['amount'] == D('2.50')
    assert attribute_activity(charges, **args) == event
    assert store.cash('account', 'A') == D('97.50')
    with pytest.raises(ValueError, match='identity conflict'):
        attribute_activity(charges, **(args | {'receipt': args['receipt'] | {'net_amount': '-3'}}))
