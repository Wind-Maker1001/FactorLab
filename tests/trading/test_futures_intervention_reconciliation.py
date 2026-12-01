from dataclasses import asdict, replace
from decimal import Decimal as D

import pytest

from factorlab.integrations.binance_futures_trading.intervention import ExchangeInterventionFact
from factorlab.trading.portfolio_execution import PortfolioExecutor, PortfolioStore
from test_futures_signed_portfolio import NOW, advance, engine, plan


@pytest.mark.parametrize('kind', ['LIQUIDATION', 'ADL', 'INSURANCE_CLEAR', None])
def test_external_reduction_retains_evidence_without_synthetic_fill(tmp_path, kind):
    exchange, store, executor = engine(tmp_path)
    opening = plan(executor, {'A': D('-.5')})
    advance(executor, opening)
    advance(executor, opening)
    cash = store.cash('demo', 'alpha', reserve=False)
    fact = ExchangeInterventionFact(
        account_id='demo', event_id='external:1', symbol='A', exchange_order_id='9001',
        event_time=NOW, kind=kind or 'ADL', source='/fapi/v1/forceOrders',
        order_client_id='exchange-generated', income_tran_id=None, income_type=None,
        trade_id=None, asset=None, amount=None, evidence=(('orderId', '9001'),))
    if kind == 'INSURANCE_CLEAR':
        fact = replace(fact, exchange_order_id=None, order_client_id=None,
                       source='/fapi/v1/income', income_tran_id='17',
                       income_type=kind, asset='USDT', amount=D('-1'),
                       evidence=(('tranId', '17'),))
    foreign_account = replace(fact, account_id='other', event_id='foreign-account')
    foreign_symbol = replace(fact, symbol='B', event_id='foreign-symbol')
    exchange.exchange_intervention_facts = lambda: (
        ((fact,) if kind else ()) + (foreign_account, foreign_symbol))
    exchange.positions['A'] = D(-2)
    closing = plan(executor, {'A': D(0)}, 'close-after-external-change')
    try:
        result = advance(executor, closing)
        assert result.reasons['A'] == 'POSITION_OWNERSHIP_MISMATCH'
        raw_evidence = [['tranId', '17']] if kind == 'INSURANCE_CLEAR' else [['orderId', '9001']]
        expected = [dict(asdict(fact), evidence=raw_evidence)] if kind else []
        assert store.plan(closing)['position_intervention_evidence']['A'] == expected
        assert len(exchange.posts) == 1
        assert store.holdings('demo', 'alpha')['A'] == D(-5)
        assert store.cash('demo', 'alpha', reserve=False) == cash
        store.close()
        store = PortfolioStore(tmp_path / 'futures.sqlite')
        executor = PortfolioExecutor(exchange, store, quote_currency='USDT', clock=lambda: exchange.now)
        assert store.plan(closing)['position_intervention_evidence']['A'] == expected
        assert advance(executor, closing).reasons['A'] == 'POSITION_OWNERSHIP_MISMATCH'
        assert store.plan(closing)['position_intervention_evidence']['A'] == expected
        assert len(exchange.posts) == 1
        assert store.holdings('demo', 'alpha')['A'] == D(-5)
        assert store.cash('demo', 'alpha', reserve=False) == cash
    finally:
        store.close()
