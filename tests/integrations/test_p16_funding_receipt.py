from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_strategy_context import DemoStrategyContext
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked


@pytest.mark.parametrize('kind', ['funding_settlement', 'funding_forecast'])
def test_legacy_funding_provenance_enriches_without_weakening_fact_conflicts(kind):
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    old = dict(funding_rate=Decimal('.0001'), mark_price=Decimal('100'))
    new = dict(old, source_endpoint='/fapi/v1/fundingRate', settlement_time=now, income_type=None) if kind == 'funding_settlement' else dict(
        old, source_endpoint='/fapi/v1/premiumIndex', index_price=Decimal('99'),
        exchange_observed_at=now, next_settlement_at=now + timedelta(hours=8))
    with sqlite3.connect(':memory:') as db:
        context = DemoStrategyContext(SimpleNamespace(db=db, transaction=lambda: db))
        values = dict(event_id='one', observed_at=now, effective_at=now,
                      source='BINANCE_USDM_DEMO_REST', payload=old)
        assert context.observe('BTCUSDT', kind, **values)
        assert not context.observe('BTCUSDT', kind, **dict(values, payload=new))
        assert not context.observe('BTCUSDT', kind, **values)
        stored = context.history('BTCUSDT', kind, at=now, history_limit=1)[0][1]
        assert stored['payload'] == new
        with pytest.raises(SafetyBlocked, match='identity conflict'):
            context.observe('BTCUSDT', kind, **dict(values,
                payload=dict(new, source_endpoint='/wrong-endpoint')))


@pytest.mark.parametrize('legacy', [False, True])
def test_funding_receipt_preserves_first_actual_acquisition_without_identity_conflict(legacy):
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with sqlite3.connect(':memory:') as db:
        context = DemoStrategyContext(SimpleNamespace(db=db, transaction=lambda: db))
        values = dict(event_id='BTCUSDT:1', observed_at=now,
            effective_at=now - timedelta(hours=8), source='BINANCE_USDM_DEMO_REST',
            payload=dict(funding_rate=Decimal('.0001'), mark_price=Decimal('100'),
                         source_endpoint='/fapi/v1/fundingRate', income_type=None))
        if not legacy:
            values['received_at'] = now
        assert context.observe('BTCUSDT', 'funding_settlement', **values)
        later = now + timedelta(seconds=1)
        assert not context.observe('BTCUSDT', 'funding_settlement',
            **dict(values, observed_at=later, received_at=later))
        stored = context.history('BTCUSDT', 'funding_settlement', at=later, history_limit=1)[0][1]
        assert stored['received_at'] == (later if legacy else now)
        assert stored['observed_at'] == now
        assert stored['effective_at'] == now - timedelta(hours=8)
        assert stored['payload']['income_type'] is None
        with pytest.raises(SafetyBlocked, match='identity conflict'):
            context.observe('BTCUSDT', 'funding_settlement', **dict(values,
                observed_at=later, received_at=later,
                payload=dict(values['payload'], funding_rate=Decimal('.0002'))))
