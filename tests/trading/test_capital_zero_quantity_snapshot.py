"""Flat journal claims require no official mark in margin capital snapshots."""
from contextlib import closing
from dataclasses import replace
from decimal import Decimal as D
import sqlite3

import pytest

from factorlab.integrations.ledger_replication import BatchReceiver, EventAdmission
from factorlab.integrations.ledger_replay import AccountEventWriter, AccountReplay, DomainReplay, SnapshotPosition
from factorlab.trading.capital_management import CapitalManagement, reduce_capital_event
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from factorlab.trading.portfolio_risk import PortfolioRiskLimits
from test_dynamic_capital import CashBroker, funded
from test_equity_margin_risk import policy
from test_portfolio_execution import NOW
from factorlab.trading.contracts import Market


class EquityBroker(CashBroker):
    def read_account(self):
        return replace(super().read_account(), market=Market.ALPACA_US_EQUITY)


def prepare(store, quantities):
    broker = EquityBroker(cash=D(1000), positions=quantities)
    executor = PortfolioExecutor(broker, store, clock=lambda: NOW)
    store.portfolio_risk.configure('paper', PortfolioRiskLimits(equity_margin={'A': policy()}), {})
    executor.create(account_id='paper', strategy_id='A', strategy_version='1',
        trading_session='snapshot', rebalance_id='partial-holdings', weights={},
        owned_symbols=tuple(quantities), now=NOW, quantity_deltas={})
    for symbol, quantity in quantities.items():
        store.db.execute('UPDATE portfolio_claims SET quantity=?,initial_quantity=?,entry_price=? '
                         'WHERE account=? AND strategy=? AND symbol=?',
                         (str(quantity), str(quantity), '10', 'paper', 'A', symbol))
    return executor


def assert_snapshots(executor, quantities):
    gross = sum((abs(q) * D(10) for q in quantities.values()), D(0))
    occupied = sum((abs(q) * D(10) * (D('.5') if q > 0 else D('1.5'))
                    for q in quantities.values()), D(0))
    risk = executor.capital_policy.risk_snapshot(executor, 'paper', official_equity=D(1000))
    assert risk.reconciled
    sleeve = next(s for s in risk.strategies if s.capital.strategy_id == 'A')
    assert sleeve.complete
    assert sleeve.occupied == occupied
    assert sleeve.remaining_budget == min(D(2000) - gross, D(1000) - occupied)
    capital = executor.capital.snapshot('paper')
    managed = next(s for s in capital.strategies if s.strategy_id == 'A')
    assert managed.occupied == occupied
    assert managed.withdrawable is not None
    return capital


@pytest.mark.parametrize('quantities', [
    {'AAPL': D(2), 'MSFT': D(0), 'JPM': D(0)},
    {'AAPL': D(0), 'MSFT': D(0), 'JPM': D(0)},
    {'AAPL': D(2), 'MSFT': D(-3), 'JPM': D(0)},
])
def test_margin_snapshot_ignores_unmarked_zero_claims(tmp_path, quantities):
    path = tmp_path / 'capital.db'
    funded(path)
    with closing(PortfolioStore(path)) as store:
        assert_snapshots(prepare(store, quantities), quantities)


def test_margin_snapshot_after_offsite_capital_recovery(tmp_path):
    path = tmp_path / 'source.db'
    restored_path = tmp_path / 'restored.db'
    quantities = {'AAPL': D(2), 'MSFT': D(-3), 'JPM': D(0)}
    funded(path)
    baseline = SnapshotPosition('paper', 'g1', 0, None)
    with closing(BatchReceiver(tmp_path / 'offsite', stream='paper', generation='g1')) as receiver:
        with closing(PortfolioStore(path)) as store, closing(sqlite3.connect(tmp_path / 'admission.db')) as journal:
            executor = prepare(store, quantities)
            with closing(sqlite3.connect(restored_path)) as snapshot:
                store.db.backup(snapshot)
            def acknowledge(payload):
                receiver.accept(payload)
                return receiver.cursor()
            writer = AccountEventWriter(
                EventAdmission(journal, stream='paper', generation='g1', send=acknowledge),
                AccountReplay({'portfolio': DomainReplay(store.db, reduce_capital_event, baseline=baseline)},
                              baseline=baseline))
            manager = CapitalManagement(executor, event_writer=writer)
            result = manager.change(account_id='paper', event_id='transfer', source='A', destination='B', amount=D(10))
            assert result.status == 'COMPLETE'
            expected = assert_snapshots(executor, quantities)
        with closing(PortfolioStore(restored_path)) as store:
            AccountReplay({'portfolio': DomainReplay(store.db, reduce_capital_event, baseline=baseline)},
                          baseline=baseline).catch_up(receiver)
            executor = PortfolioExecutor(EquityBroker(cash=D(1000), positions=quantities), store, clock=lambda: NOW)
            assert assert_snapshots(executor, quantities) == expected
