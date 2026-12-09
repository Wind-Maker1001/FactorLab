from factorlab.integrations.alpaca import models as alpaca_maintenance
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

from factorlab.trading.contracts import Market, OrderIntent, OrderType, Side
from factorlab.trading.paper import Instrument, PaperBroker, Quote, InsufficientCollateral
from factorlab.trading.portfolio_risk import EquityMarginPolicy
from factorlab.trading.storage import PaperStore, dumps
from factorlab.trading.control import TradingController, RiskLimits, RiskRejected

LIMITS = RiskLimits(D(100000), D(100000), D(100000), 100)

NOW = datetime(2026, 11, 11, tzinfo=timezone.utc)
POLICY = EquityMarginPolicy(D(100000), D(100000), D(100000), D('.5'), D('1.5'),
                            D('.25'), D('.3'), allow_short=True)


def test_margin_requires_explicit_broker_calculations():
    with pytest.raises(ValueError, match='explicit broker maintenance'):
        PaperBroker(Market.ALPACA_US_EQUITY, 'test', (Instrument('TEST', 'USD'),),
                    {'USD': D(1000)}, equity_margin=POLICY)


def test_paper_uses_injected_maintenance_without_alpaca_price_floors():
    class Maintenance:
        @staticmethod
        def maintenance_rate(price, *, short, asset_requirement):
            return D('.4')

        @staticmethod
        def opening_maintenance_per_share(price, *, short, asset_requirement):
            return price * D('.6')

    b = PaperBroker(Market.ALPACA_US_EQUITY, 'test', (Instrument('TEST', 'USD'),),
                    {'USD': D(1000)}, fee_rate=D(0), equity_margin=POLICY,
                    equity_maintenance=Maintenance())
    b.clock = lambda: NOW
    b.record_event = lambda event: True
    b.set_quote(Quote('TEST', D(2), NOW))
    b.submit_order(OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                              OrderType.MARKET, D(10), None, 'custom', time_in_force='DAY'))
    b.fill('custom', D(10))
    assert b.read_account().maintenance_margin == D(8)


def broker(*, policy=POLICY, fee='0'):
    b = PaperBroker(Market.ALPACA_US_EQUITY, 'test', (Instrument('TEST', 'USD'),),
                    {'USD': D(1000)}, fee_rate=D(fee), equity_maintenance=alpaca_maintenance, equity_margin=policy)
    b.clock = lambda: NOW
    b.record_event = lambda event: True
    b.set_quote(Quote('TEST', D(100), NOW))
    return b


def trade(b, key, side, quantity, price=None):
    b.submit_order(OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', side,
                              OrderType.MARKET, D(quantity), None, key))
    return b.fill(key, D(quantity), None if price is None else D(price))


def test_dynamic_account_policy_tracks_equity_without_initial_capital_clamp():
    dynamic = replace(POLICY, max_gross_exposure=None, max_initial_margin=None,
                      max_maintenance_margin=None, max_gross_nav_ratio=D('1.85'))
    b = broker(policy=dynamic)
    trade(b, 'long', Side.BUY, '15')
    b.set_quote(Quote('TEST', D(200), NOW))
    candidate = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                            OrderType.MARKET, D(5), None, 'more')
    assert b.read_account().official_equity == D(2500)
    assert b.margin_policy_reason(candidate, D(200)) is None
    b.set_quote(Quote('TEST', D(80), NOW))
    assert b.margin_policy_reason(candidate, D(80)) == 'EQUITY_POLICY_GROSS_LIMIT'


def test_financed_long_keeps_actual_cash_and_dynamic_nav():
    b = broker()
    trade(b, 'long', Side.BUY, '15')
    a = b.read_account()
    assert a.assets[0].total == a.official_cash == D(-500)
    assert a.official_equity == D(1000)
    assert a.initial_margin == D(750)
    assert a.maintenance_margin == D(450)
    assert a.buying_power == D(500)
    b.set_quote(Quote('TEST', D(80), NOW))
    a = b.read_account()
    assert a.official_equity == D(700)
    assert a.initial_margin == D(600)
    assert a.buying_power == D(200)


def test_short_proceeds_are_not_free_buying_power_and_cross_zero_books_fees():
    b = broker(fee='.001')
    trade(b, 'short', Side.SELL, '4')
    a = b.read_account()
    assert a.official_cash == D('1399.6')
    assert a.official_equity == D('999.6')
    assert a.initial_margin == D(600)
    assert a.buying_power == D('799.2')
    trade(b, 'cross', Side.BUY, '6', '90')
    a = b.read_account()
    assert a.positions[0].quantity == D(2)
    assert a.positions[0].entry_price == D(90)
    assert a.official_cash == D('859.06')
    assert a.official_equity == D('1059.06')
    assert b.state.orders['cross'].snapshot.cumulative_fee == D('.54')


def test_pending_margin_reservations_and_exclusion():
    b = broker()
    order = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                        OrderType.MARKET, D(4), None, 'pending')
    b.submit_order(order)
    assert b.read_account().official_available == D(400)
    assert b.read_account(exclude_order_id='pending').official_available == D(1000)
    b.fill('pending', D(2))
    assert b.read_account().official_available == D(400)
    b.cancel_order('pending')
    assert b.read_account().official_available == D(700)


def test_margin_and_fee_event_persistence(tmp_path):
    b = broker(fee='.001')
    event = trade(b, 'short', Side.SELL, '4')
    with_store = PaperStore(tmp_path / 'margin.sqlite')
    with with_store.transaction():
        with_store.save(b.state)
    assert with_store._dumps_paper_state(b.state) == dumps(b.state)
    with_store.close()
    reopened = PaperStore(tmp_path / 'margin.sqlite')
    b.state = reopened.load()
    assert b.state.equity_margin == POLICY
    assert b.state.confirmations['short'] == event
    assert b.read_account().official_cash == D('1399.6')
    reopened.close()


def test_default_cash_equity_still_rejects_short():
    b = broker(policy=None)
    with pytest.raises(ValueError, match='short sales'):
        trade(b, 'short', Side.SELL, '1')


def test_margin_fill_rejects_over_capacity():
    b = broker()
    with pytest.raises(InsufficientCollateral):
        trade(b, 'large', Side.BUY, '21')


def test_controller_short_transaction_replay_restart_and_margin_rollback(tmp_path):
    path = tmp_path / 'controller.sqlite'
    b = broker(fee='.001')
    store = PaperStore(path)
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                         OrderType.MARKET, D(4), None, 'short')
    control.submit(intent)
    event = control.fill('short', D(4))
    assert control.replay(event) is False
    assert b.read_account().official_cash == D('1399.6')
    excessive = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                            OrderType.MARKET, D(4), None, 'excessive')
    with pytest.raises(RiskRejected, match='INSUFFICIENT_BALANCE'):
        control.submit(excessive)
    assert 'excessive' not in b.state.orders
    store.close()
    restored = broker(fee='.001')
    reopened = PaperStore(path)
    control = TradingController(restored, reopened, limits=LIMITS, clock=lambda: NOW)
    control.reconcile()
    assert restored.read_account().official_cash == D('1399.6')
    assert restored.read_account().initial_margin == D(600)
    assert restored.state.equity_margin == POLICY
    reopened.close()


def test_controller_financed_long_and_failed_fill_roll_back(tmp_path):
    b = broker()
    store = PaperStore(tmp_path / 'rollback.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                         OrderType.MARKET, D(15), None, 'long')
    control.submit(intent)
    with pytest.raises(InsufficientCollateral):
        control.fill('long', D(15), D(200))
    assert b.state.cash['USD'] == D(1000)
    assert b.state.orders['long'].snapshot.cumulative_filled_quantity == D(0)
    control.fill('long', D(15))
    assert b.read_account().official_cash == D(-500)
    store.close()


def test_maintenance_deficit_is_markable_and_reducing_close_executes(tmp_path):
    b = broker(fee='.001')
    store = PaperStore(tmp_path / 'deficit.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    control.quote(Quote('TEST', D(2), NOW))
    short = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                        OrderType.MARKET, D(300), None, 'short')
    control.submit(short)
    control.fill('short', D(300))
    control.quote(Quote('TEST', D('.5'), NOW))
    before = b.read_account()
    assert before.initial_margin == D(225)
    assert before.maintenance_margin == D(750)
    assert before.official_available == D('699.4')
    control.quote(Quote('TEST', D(5), NOW))
    before = control.reconcile()
    assert before.reconciled is True
    assert before.official_available < 0
    close = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                        OrderType.MARKET, D(100), None, 'close')
    control.submit(close)
    control.fill('close', D(100))
    assert b.read_account().official_available > before.official_available
    assert b.read_account().official_available < 0
    assert b.read_account().positions[0].quantity == D(-200)
    store.close()


@pytest.mark.parametrize('side,cash_flow', [(Side.BUY, D(8)), (Side.SELL, D(-8))])
def test_confirmed_corporate_split_and_dividend_persist_once(tmp_path, side, cash_flow):
    path = tmp_path / 'corporate.sqlite'
    b = broker()
    store = PaperStore(path)
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', side,
                         OrderType.MARKET, D(4), None, 'trade')
    control.submit(intent)
    control.fill('trade', D(4))
    initial = b.read_account()
    split = dict(event_id='split', symbol='TEST', quantity_ratio=D(2),
                 basis_ratio=D(1), cash_flow=D(0), evidence={'source': 'confirmed split'})
    dividend = dict(event_id='dividend', symbol='TEST', quantity_ratio=D(1),
                    basis_ratio=D(1), cash_flow=cash_flow, evidence={'source': 'confirmed dividend'})
    assert control.record_corporate_action(**split) is True
    assert control.record_corporate_action(**dividend) is True
    assert control.record_corporate_action(**split) is False
    a = b.read_account()
    assert a.positions[0].quantity == initial.positions[0].quantity * 2
    assert a.positions[0].entry_price == D(50)
    assert a.positions[0].mark_price == D(50)
    assert a.official_cash == initial.official_cash + cash_flow
    assert a.official_equity == initial.official_equity + cash_flow
    assert b.state.orders['trade'].snapshot.cumulative_filled_quantity == D(4)
    assert store.event_payload('paper:corporate:split') is not None
    store.close()
    reopened = PaperStore(path)
    b = broker()
    control = TradingController(b, reopened, limits=LIMITS, clock=lambda: NOW)
    assert control.record_corporate_action(**dividend) is False
    control.reconcile()
    assert control.record_corporate_action(**split) is False
    assert b.read_account().official_cash == initial.official_cash + cash_flow
    with pytest.raises(ValueError, match='different payload'):
        control.record_corporate_action(**dict(dividend, cash_flow=cash_flow + 1))
    assert b.read_account().official_cash == initial.official_cash + cash_flow
    reopened.close()


def test_corporate_action_pending_order_failure_rolls_back_journal_and_account(tmp_path):
    b = broker()
    store = PaperStore(tmp_path / 'pending-action.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                         OrderType.MARKET, D(4), None, 'pending')
    control.submit(intent)
    control.fill('pending', D(2))
    terms = dict(event_id='split', symbol='TEST', quantity_ratio=D(2), basis_ratio=D('.8'),
                 cash_flow=D(3), evidence={'source': 'confirmed terms'})
    with pytest.raises(ValueError, match='active orders'):
        control.record_corporate_action(**terms)
    assert store.event_payload('paper:corporate:split') is None
    assert b.state.positions['TEST'].quantity == D(2)
    assert b.state.cash['USD'] == D(800)
    control.cancel('pending')
    assert control.record_corporate_action(**terms) is True
    assert b.state.positions['TEST'].quantity == D(4)
    assert b.state.positions['TEST'].entry_price == D(40)
    assert b.state.cash['USD'] == D(803)
    store.close()


def test_short_maintenance_reuses_per_share_floor():
    b = broker()
    b.set_quote(Quote('TEST', D(2), NOW))
    trade(b, 'short', Side.SELL, '10')
    assert b.read_account().maintenance_margin == D(25)


@pytest.mark.parametrize('reserve', ['0', '.25'])
def test_corrected_short_collateral_proceeds_liability_and_maintenance(reserve):
    from dataclasses import replace
    policy = replace(POLICY, initial_margin_basis='broker_equity', short_reserve_rate=D(reserve))
    b = broker(policy=policy)
    b.state.cash['USD'] = D(2000)
    b.set_quote(Quote('TEST', D(10), NOW))
    trade(b, 'short', Side.SELL, '100')
    a = b.read_account()
    assert a.official_cash == D(3000)
    assert a.positions[0].quantity * a.positions[0].mark_price == D(-1000)
    assert a.official_equity == D(2000)
    assert a.initial_margin == a.maintenance_margin == D(500)
    assert a.official_available == D(1500) - D(reserve) * 1000
    assert b.restricted_short_proceeds() == D(1000)
    b.set_quote(Quote('TEST', D(15), NOW))
    assert b.restricted_short_proceeds() == D(1000)
    assert b.read_account().official_equity == D(1500)
    trade(b, 'cover', Side.BUY, '40')
    assert b.restricted_short_proceeds() == D(600)
    assert b.read_account().official_cash == D(2400)


def test_corrected_partial_fill_cancel_restart_and_real_short_rise_call(tmp_path):
    from dataclasses import replace
    policy = replace(POLICY, initial_margin_basis='broker_equity')
    b = broker(policy=policy)
    b.state.cash['USD'] = D(2000)
    store = PaperStore(tmp_path / 'corrected.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    control.quote(Quote('TEST', D(10), NOW))
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                         OrderType.MARKET, D(200), None, 'short')
    control.submit(intent)
    control.fill('short', D(100))
    assert b.read_account().official_available == D(1000)
    control.cancel('short')
    assert b.read_account().official_available == D(1500)
    store.close()
    restored = broker(policy=policy)
    reopened = PaperStore(tmp_path / 'corrected.sqlite')
    control = TradingController(restored, reopened, limits=LIMITS, clock=lambda: NOW)
    assert restored.restricted_short_proceeds() == D(1000)
    control.reconcile()
    control.quote(Quote('TEST', D(25), NOW))
    account = restored.read_account()
    assert account.official_equity == D(500)
    assert account.maintenance_margin == D(750)
    assert account.official_available < 0
    close = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                        OrderType.MARKET, D(100), None, 'cover')
    control.submit(close)
    control.fill('cover', D(100))
    assert restored.restricted_short_proceeds() == 0
    assert restored.read_account().official_equity == D(500)
    reopened.close()


@pytest.mark.parametrize('side,requirement,expected', [
    (Side.SELL, None, '500'), (Side.BUY, D('.75'), '750'),
])
def test_paper_maintenance_is_ratio_and_retains_instrument_special_rate(side, requirement, expected):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    b.state.cash['USD'] = D(2000)
    b.state.instruments['TEST'] = Instrument('TEST', 'USD', maintenance_requirement=requirement)
    b.set_quote(Quote('TEST', D(10), NOW))
    trade(b, 'position', side, '100')
    a = b.read_account()
    assert a.maintenance_requirements == {'TEST': D('.3') if side is Side.SELL else D('.75')}
    assert a.maintenance_margin == D(expected)
    assert a.official_equity == D(2000)


@pytest.mark.parametrize('price,expected', [('2.49', '1'), ('2.50', '.5'), ('6', '.5'), ('6.01', '.3')])
def test_long_low_price_maintenance_boundaries(price, expected):
    from dataclasses import replace
    from factorlab.integrations.alpaca.models import maintenance_rate
    assert maintenance_rate(D(price), short=False, asset_requirement=D(25)) == D(expected)
    assert maintenance_rate(D(price), short=False, asset_requirement=D(120)) == D('1.2')
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    b.state.cash['USD'] = D(2000)
    b.set_quote(Quote('TEST', D(price), NOW))
    trade(b, 'long', Side.BUY, '100')
    assert b.read_account().maintenance_margin == D(price) * 100 * D(expected)


def test_subminimum_account_pending_longs_cannot_finance_combined_holdings(tmp_path):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    store = PaperStore(tmp_path / 'pending-minimum.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    for key in ('first', 'second'):
        intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                             OrderType.MARKET, D(6), None, key)
        if key == 'first':
            control.submit(intent)
        else:
            with pytest.raises(RiskRejected, match='MINIMUM_MARGIN_EQUITY'):
                control.submit(intent)
    control.fill('first', D(6))
    extra = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                        OrderType.MARKET, D(5), None, 'extra')
    with pytest.raises(RiskRejected, match='MINIMUM_MARGIN_EQUITY'):
        control.submit(extra)
    store.close()


def test_corrected_minimum_equity_and_unshortable_asset(tmp_path):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    store = PaperStore(tmp_path / 'minimum.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                         OrderType.MARKET, D(1), None, 'short')
    with pytest.raises(RiskRejected, match='MINIMUM_MARGIN_EQUITY'):
        control.submit(intent)
    b.state.cash['USD'] = D(2000)
    b.state.instruments['TEST'] = Instrument('TEST', 'USD', shortable=False)
    with store.transaction():
        store.save(b.state)
    with pytest.raises(RiskRejected, match='NOT_SHORTABLE'):
        control.submit(intent)
    store.close()


@pytest.mark.parametrize('changes,reason', [
    ({'max_gross_exposure': D(100)}, 'GROSS'),
    ({'max_initial_margin': D(50)}, 'INITIAL_MARGIN'),
    ({'max_maintenance_margin': D(30)}, 'MAINTENANCE_MARGIN'),
    ({'max_effective_gross_exposure': D(100)}, 'EFFECTIVE_GROSS'),
    ({'max_long_symbol_weight': D('.05')}, 'LONG_SYMBOL_WEIGHT'),
    ({'max_buying_power': D(100)}, 'BUYING_POWER'),
])
def test_paper_controller_enforces_projected_policy_ceilings(tmp_path, changes, reason):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity', **changes))
    b.state.cash['USD'] = D(2000)
    store = PaperStore(tmp_path / 'ceilings.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                         OrderType.MARKET, D(2), None, 'oversized')
    with pytest.raises(RiskRejected, match=reason):
        control.submit(intent)
    assert not b.state.orders
    store.close()


def test_subminimum_pending_buy_cannot_collateralize_short_sale(tmp_path):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    store = PaperStore(tmp_path / 'opposing.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    buy = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                      OrderType.MARKET, D(10), None, 'buy')
    sell = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                       OrderType.MARKET, D(10), None, 'sell')
    control.submit(buy)
    with pytest.raises(RiskRejected, match='MINIMUM_MARGIN_EQUITY'):
        control.submit(sell)
    assert 'sell' not in b.state.orders
    # An order admitted before equity declines must also be checked at execution.
    b.state.cash['USD'] = D(2000)
    with store.transaction():
        store.save(b.state)
    control.submit(sell)
    b.state.cash['USD'] = D(1000)
    with store.transaction():
        store.save(b.state)
    with pytest.raises(InsufficientCollateral, match='MINIMUM_MARGIN_EQUITY'):
        control.fill('sell', D(10))
    assert b.state.cash['USD'] == D(1000)
    assert not b.state.positions
    control.fill('buy', D(10))
    control.fill('sell', D(10))
    assert not b.state.positions
    assert b.state.cash['USD'] == D(1000)
    store.close()


def test_subminimum_financed_actual_fill_rolls_back(tmp_path):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    store = PaperStore(tmp_path / 'fill-minimum.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                         OrderType.MARKET, D(10), None, 'cash-long')
    control.submit(intent)
    with pytest.raises(InsufficientCollateral, match='MINIMUM_MARGIN_EQUITY'):
        control.fill('cash-long', D(10), D(110))
    assert b.state.cash['USD'] == D(1000)
    assert not b.state.positions
    control.fill('cash-long', D(10), D(100))
    assert b.state.cash['USD'] == 0
    store.close()


def test_crosszero_cash_funded_long_below_minimum_executes(tmp_path):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    b.state.cash['USD'] = D(2000)
    store = PaperStore(tmp_path / 'crosszero-minimum.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    short = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.SELL,
                        OrderType.MARKET, D(10), None, 'short')
    control.submit(short)
    control.fill('short', D(10))
    control.quote(Quote('TEST', D(150), NOW))
    buy = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                      OrderType.MARKET, D(20), None, 'cross')
    control.submit(buy)
    control.fill('cross', D(20))
    assert b.state.cash['USD'] == 0
    assert b.state.positions['TEST'].quantity == D(10)
    assert b.read_account().official_equity == D(1500)
    store.close()


def test_low_price_better_limit_fill_reserves_maintenance_discontinuity(tmp_path):
    from dataclasses import replace
    b = broker(policy=replace(POLICY, initial_margin_basis='broker_equity'))
    b.state.cash['USD'] = D(2000)
    store = PaperStore(tmp_path / 'price-boundary.sqlite')
    control = TradingController(b, store, limits=LIMITS, clock=lambda: NOW)
    control.quote(Quote('TEST', D('2.49'), NOW))
    intent = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
                         OrderType.LIMIT, D(1000), D('2.50'), 'low')
    with pytest.raises(RiskRejected, match='INSUFFICIENT_BALANCE'):
        control.submit(intent)
    assert not b.state.orders
    store.close()
