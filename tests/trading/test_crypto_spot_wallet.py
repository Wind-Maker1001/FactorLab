from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

from factorlab.errors import DataQualityError
from factorlab.trading.contracts import FundingEvent, Market, OrderIntent, OrderType, Side
from factorlab.trading.control import RiskLimits, RiskRejected, TradingController
from factorlab.trading.paper import Instrument, PaperBroker, Quote
from factorlab.trading.storage import PaperStore


NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)


@contextmanager
def wallet(market=Market.BINANCE_SPOT, account='spot', cash='1000'):
    broker = PaperBroker(market, account, (Instrument('BTCUSDT', 'USDT'),), {'USDT': D(cash)})
    store = PaperStore(':memory:')
    control = TradingController(broker, store,
        limits=RiskLimits(D('10000'), D('10000'), D('20000'), 100, 100), clock=lambda: NOW)
    control.quote(Quote('BTCUSDT', D('100'), NOW))
    try:
        yield control
    finally:
        store.close()


def order(key, side, quantity):
    return OrderIntent(Market.BINANCE_SPOT, 'BTCUSDT', side, OrderType.MARKET,
                       D(quantity), None, key)


def equity(control):
    account = control.account()
    return sum((a.total for a in account.assets), D(0)) + sum(
        (p.quantity * p.mark_price for p in account.positions), D(0))


def test_spot_partial_purchase_sale_principal_fees_and_inventory():
    with wallet() as c:
        c.submit(order('buy', Side.BUY, '2'))
        assert c.account().assets[0].reserved == D('200.2')
        c.fill('buy', D('0.5'))
        assert c.account().assets[0].total == D('949.95')
        assert c.account().assets[0].reserved == D('150.15')
        c.cancel('buy')
        assert c.account().assets[0].reserved == 0
        c.quote(Quote('BTCUSDT', D('120'), NOW))
        assert equity(c) == D('1009.95')
        c.submit(order('sell', Side.SELL, '0.5'))
        c.fill('sell', D('0.5'))
        assert c.account().assets[0].total == D('1009.89')
        assert not c.account().positions


def test_spot_cannot_spend_beyond_cash_including_fees():
    with wallet() as c:
        with pytest.raises(RiskRejected):
            c.submit(order('unfunded', Side.BUY, '10'))
        assert c.account().assets[0].total == D('1000')
        assert not c.account().positions


def test_spot_fill_cannot_create_borrowed_inventory():
    with wallet() as c:
        # Broker boundary must reject this even if a caller bypasses admission.
        with pytest.raises(ValueError, match='does not support short sales'):
            c.broker._account_fill(order('naked', Side.SELL, '1'), D(1), D(100), D('.1'))
        assert c.account().assets[0].total == D('1000')
        assert not c.account().positions


def test_spot_rejects_funding_without_changing_cash_or_journal():
    with wallet() as c:
        event = FundingEvent('spot', '1', 'BTCUSDT', 'USDT', 'FUNDING_FEE',
                             D('2'), NOW, 'test', 'funding:1')
        cursor = c.store.event_cursor()
        with pytest.raises(DataQualityError, match='spot has no perpetual funding'):
            c.broker.apply_funding(event)
        assert c.account().assets[0].total == D('1000')
        assert c.store.event_cursor() == cursor
        assert not c.broker.state.funding_events


def test_prefunded_wallets_keep_collateral_separate_and_count_all_capital():
    with wallet(cash='600') as spot, wallet(Market.BINANCE_USDM, 'perp', '400') as perp:
        spot.submit(order('spot-buy', Side.BUY, '2'))
        spot.fill('spot-buy', D(2))
        short = OrderIntent(Market.BINANCE_USDM, 'BTCUSDT', Side.SELL,
                            OrderType.MARKET, D(2), None, 'hedge')
        perp.submit(short)
        perp.fill('hedge', D(2))
        assert spot.account().assets[0].total == D('399.8')
        assert spot.account().assets[0].reserved == 0
        assert perp.account().assets[0].total == D('399.8')
        assert perp.account().assets[0].reserved == D('200')
        # Capital basis is 600 + 400, not one wallet or the hedge notional.
        combined = equity(spot) + sum(a.total for a in perp.account().assets)
        assert combined == D('999.6')
        assert (combined / D('1000') - 1) == D('-.0004')
