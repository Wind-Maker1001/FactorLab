from types import SimpleNamespace

import pytest

from factorlab.integrations.alpaca.strategy_execution import AlpacaDecisionExecution
from factorlab.integrations.alpaca.strategy_instances import StrategyInstances


@pytest.mark.parametrize('unmaterialized_receipt', [False, True])
def test_risk_deferral_retains_unmaterialized_receipts_and_capital_reservations(
        monkeypatch, unmaterialized_receipt):
    host = StrategyInstances.__new__(StrategyInstances)
    host.native = {}
    host.store = SimpleNamespace(
        unprepared_buy_owners=lambda account, *, include_blocked_reductions: (
            {'alpha'} if include_blocked_reductions else set()),
        plan=lambda identity: None)
    host.views = {'alpha': SimpleNamespace(
        binding=lambda: {'account_id': 'paper'},
        snapshot=lambda: {'active': 'package'},
        outstanding=lambda active: [{'receipt': 'next'}] if unmaterialized_receipt else [])}
    monkeypatch.setattr(AlpacaDecisionExecution, 'plan_id', staticmethod(lambda receipt: 'next-plan'))
    assert host.pending_commitments('paper') == {'alpha': None}
    assert host.pending_commitments('paper', include_blocked_reductions=False) == (
        {'alpha': None} if unmaterialized_receipt else {})
