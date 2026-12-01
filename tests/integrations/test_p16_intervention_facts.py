from dataclasses import FrozenInstanceError
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance_futures_trading.adapter import FuturesAdapter
from factorlab.integrations.binance_futures_trading.intervention import insurance_clear_fact


def test_insurance_income_is_durable_independent_evidence_not_inferred_fill():
    row = dict(symbol='BTCUSDT', incomeType='INSURANCE_CLEAR', income='-1.25',
               asset='USDT', time=1700000000000, tranId=123, tradeId='456', info='insurance')
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE futures_interventions(id TEXT PRIMARY KEY,event_time TEXT,payload TEXT)')
        adapter = FuturesAdapter.__new__(FuturesAdapter)
        adapter.db, adapter.account_id = db, 'demo-account'
        adapter.store = SimpleNamespace(transaction=lambda: db)
        adapter._record_intervention_income([row, row, dict(row, incomeType='FUNDING_FEE')])
        facts = adapter.exchange_intervention_facts()
        assert len(facts) == 1
        fact = facts[0]
        assert fact == insurance_clear_fact('demo-account', row)
        assert fact.kind == fact.income_type == 'INSURANCE_CLEAR'
        assert fact.exchange_order_id is fact.order_client_id is None
        assert fact.income_tran_id == '123'
        assert fact.trade_id == '456'
        assert fact.source == '/fapi/v1/income'
        with pytest.raises(FrozenInstanceError):
            fact.kind = 'ADL'
        with pytest.raises(DataQualityError, match='identity conflict'):
            adapter._record_intervention_income([dict(row, income='-2')])
        assert adapter.exchange_intervention_facts() == facts
        with pytest.raises(ValueError, match='INSURANCE_CLEAR'):
            insurance_clear_fact('demo-account', dict(row, incomeType='FUNDING_FEE'))
